"""Offline quote errors and explicit retry of a single episode's failed plan."""

from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.billing.models import GenerationJob
from server.app.projects.episode_runs import _plan_retry
from server.app.provider.newapi import (
    NewApiCallError, NewApiClient, NewApiQuoteUnavailable, PreparedNewApiRequest,
)
from server.app.tasks.models import TaskBatch, TaskItem
from server.app.tasks.service import TaskService, TaskStateError
from server.tests import test_async_tasks as tasks
from server.tests import test_newapi_client as gateway
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_units import _v2_app

settings = gateway.settings
task_store = tasks.task_store


def _request():
    return PreparedNewApiRequest.json(
        "POST", "/v1/chat/completions", {"model": "director", "messages": []},
    )


@pytest.mark.parametrize("failure", [
    httpx.Response(503, text="sensitive response"), httpx.Response(502), httpx.Response(504),
    httpx.ConnectError("sensitive cause"), httpx.ReadTimeout("sensitive cause"),
])
def test_only_a_temporary_text_quote_failure_is_recoverable(settings, failure):
    transport = gateway.SequenceTransport([failure])
    with NewApiClient(settings, transport=transport) as api:
        with pytest.raises(NewApiQuoteUnavailable) as error:
            api.quote("text", _request())
    assert "sensitive" not in str(error.value)
    assert transport.requests[0].headers["X-OneAPI-Quote-Only"] == "1"


def test_permanent_quote_and_possible_submissions_are_not_reclassified(settings):
    transport = gateway.SequenceTransport([httpx.Response(403), httpx.Response(503)])
    with NewApiClient(settings, transport=transport) as api:
        with pytest.raises(NewApiCallError) as bad_token:
            api.quote("text", _request())
        with pytest.raises(NewApiCallError) as submitted:
            api.execute_quoted("text", "text-v1", _request(), gateway.QUOTE_ID)
    assert not isinstance(bad_token.value, NewApiQuoteUnavailable)
    assert not isinstance(submitted.value, NewApiQuoteUnavailable)


def test_failed_quote_retry_keeps_original_episode_only_and_fences_old_keys(tmp_path, monkeypatch):
    app = _v2_app(tmp_path)
    api = app.state.fake_newapi
    quote, fail = api.quote, TaskService.fail_claim
    delays = []

    def record_delay(service, *args, **kwargs):
        delays.append(kwargs["retry_delay_seconds"])
        return fail(service, *args, **{**kwargs, "retry_delay_seconds": 0})

    def unavailable(kind, request, *args, **kwargs):
        assert kind == "text" and request.model == "gpt-5.5"
        raise NewApiQuoteUnavailable("private gateway response")

    monkeypatch.setattr(TaskService, "fail_claim", record_delay)
    api.quote = unavailable
    with TestClient(app) as client:
        data = payload(episodes=[
            {"title": f"第 {i + 1} 集", "script": "站台上，一名乘客挥手。", "selected": i == 0}
            for i in range(50)
        ])
        run_id = client.post("/api/episode-runs", json=data).json()["id"]
        first = wait_run(client, run_id, {"attention"})["episodes"][0]
        assert delays[:2] == [5, 15] and len(delays) == 3
        assert "未扣费" in first["error"] and "private" not in first["error"]
        assert not api.execute_calls and first["plan_retry_key"]
        with app.state.task_worker.session_factory() as db:
            item = db.scalars(select(TaskItem)).one()
            assert item.attempt_count == item.max_attempts == 3 and item.retryable
            assert item.error_code == "storyboard_gateway_unavailable"
            assert item.billing_job_id is None and not db.scalar(select(GenerationJob))
            # Simulate a failed task written by a pre-upgrade worker.
            item.error_code = "storyboard_generation_failed"
            key = item.settlement_key
            db.commit()
        run = client.get(f"/api/episode-runs/{run_id}").json()
        assert run["status"] == "attention"
        retry = {"retry_key": run["episodes"][0]["plan_retry_key"]}
        url = f"/api/episode-runs/{run_id}/episodes/{first['project_id']}/retry-plan"
        assert client.post(url, json={"retry_key": "0" * 64}).status_code == 409
        assert client.post(url, json=retry).status_code == 202
        second = wait_run(client, run_id, {"attention"})["episodes"][0]
        assert len(delays) == 4 and second["plan_retry_key"] != retry["retry_key"]
        assert client.post(url, json=retry).status_code == 409
        api.quote = quote
        body = {"retry_key": second["plan_retry_key"]}
        assert client.post(url, json=body).status_code == 202
        assert client.post(url, json=body).status_code == 409
        result = wait_run(client, run_id, {"review", "attention"})
        assert [e["stage"] for e in result["episodes"]] == ["review"] + ["draft"] * 49
        assert len(api.execute_calls) == 1 and api.execute_calls[0][0] == "text"
        with app.state.task_worker.session_factory() as db:
            job = db.scalars(select(GenerationJob)).one()
            assert job.id == key and job.operation == "storyboard_generation"


@pytest.mark.parametrize("failure", [401, 403, "invalid_quote"])
def test_invalid_configuration_stops_and_allows_explicit_recovery(tmp_path, settings, failure):
    app = _v2_app(tmp_path)
    api = app.state.fake_newapi
    original = api.quote
    transport = gateway.SequenceTransport([
        httpx.Response(200 if failure == "invalid_quote" else failure, json={"private": "secret"})
    ])
    with NewApiClient(settings, transport=transport) as rejected, TestClient(app) as client:
        api.quote = rejected.quote
        run_id = client.post("/api/episode-runs", json=payload()).json()["id"]
        episode = wait_run(client, run_id, {"attention"})["episodes"][0]
        assert episode["plan_retry_key"] and "计费配置" in episode["error"]
        assert "secret" not in episode["error"] and len(transport.requests) == 1
        with app.state.task_worker.session_factory() as db:
            item = db.scalars(select(TaskItem)).one()
            assert item.retryable and item.attempt_count == 1 and item.status == "failed"
            assert item.next_attempt_at is None and item.billing_job_id is None
            assert not db.scalar(select(GenerationJob))
        assert not api.execute_calls
        api.quote = original
        url = f"/api/episode-runs/{run_id}/episodes/{episode['project_id']}/retry-plan"
        assert client.post(url, json={"retry_key": episode["plan_retry_key"]}).status_code == 202
        assert wait_run(client, run_id, {"review", "attention"})["status"] == "review"
        assert len(api.execute_calls) == 1 and api.execute_calls[0][0] == "text"


def _failed_plan(task_store):
    batch_id, _ = tasks._submit(task_store, tasks._request(
        task_type="storyboard.plan",
        items=[{"idempotency_key": "plan", "settlement_key": "e" * 32, "input": {}}],
    ))
    with task_store() as db:
        batch = db.get(TaskBatch, batch_id)
        item = batch.items[0]
        batch.status = item.status = "failed"
        item.attempt_count = item.max_attempts
        item.error_code = "storyboard_generation_failed"
        db.commit()
        assert _plan_retry(db, batch)[1]
    return batch_id


@pytest.mark.parametrize("changes", [
    {"error_code": "provider_generation_failed"}, {"retryable": False},
    {"provider_wait_started_at": datetime.now(timezone.utc)}, {"result_snapshot": {"plan": {}}},
    {"attempt_count": 10, "max_attempts": 10}, {"input_snapshot": {"repair": {"id": 1}}},
    {"settlement_key": "task:invalid"},
])
def test_no_unsubmitted_retry_when_not_proven(task_store, changes):
    batch_id = _failed_plan(task_store)
    with task_store() as db:
        batch = db.get(TaskBatch, batch_id)
        for key, value in changes.items():
            setattr(batch.items[0], key, value)
        db.commit()
        assert _plan_retry(db, batch) == (None, None)


@pytest.mark.parametrize("use_settlement_key", [True, False])
def test_reserved_job_appearing_before_click_prevents_unsubmitted_retry(task_store, use_settlement_key):
    batch_id = _failed_plan(task_store)
    with task_store() as db:
        item, key = _plan_retry(db, db.get(TaskBatch, batch_id))
        job_id = item.settlement_key if use_settlement_key else "d" * 32
    tasks._add_billing_parent_and_child(task_store, billing_child_id=job_id)
    with task_store() as db:
        job = db.get(GenerationJob, job_id)
        job.operation = "storyboard_generation"
        job.capability = "text"
        db.commit()
        assert _plan_retry(db, db.get(TaskBatch, batch_id)) == (None, None)
        with pytest.raises(TaskStateError):
            TaskService(db).retry_owned_item(
                batch_id=batch_id, item_id=item.id, owner_user_id=tasks.ALICE.id,
                project_id=tasks.PROJECT_ID, unsubmitted_plan_key=key,
            )


def test_post_reservation_gateway_failure_waits_for_original_receipt(task_store):
    _, job_id = tasks._add_billing_parent_and_child(task_store)
    batch_id, _ = tasks._submit(task_store, tasks._request(
        task_type="storyboard.plan",
        items=[{"idempotency_key": "plan", "settlement_key": job_id, "input": {}}],
    ))
    with task_store() as db:
        job = db.get(GenerationJob, job_id)
        job.capability, job.operation = "text", "storyboard_generation"
        job.provider_method, job.provider_route = "POST", "/v1/chat/completions"
        db.commit()
        service = TaskService(db)
        claim = service.claim_next(
            worker_id="test", supported_task_types={"storyboard.plan"}, lease_seconds=60,
        )
        assert service.fail_claim(
            claim.item_id, "test", claim.attempt_count,
            error_code="storyboard_gateway_unavailable", error_message="unavailable",
            retryable=True, retry_delay_seconds=5,
        )
        db.expire_all()
        item = db.get(TaskItem, claim.item_id)
        assert item.status == "waiting_provider" and item.billing_job_id == job_id
        assert item.next_attempt_at is None and not item.retryable
        assert _plan_retry(db, db.get(TaskBatch, batch_id)) == (None, None)


def test_concurrent_retries_admit_one_attempt_without_rotating_payment_key(task_store, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    batch_id = _failed_plan(task_store)
    with task_store() as db:
        item, key = _plan_retry(db, db.get(TaskBatch, batch_id))
    checked = Barrier(2)
    original = TaskService.unsubmitted_plan_retry_key

    def simultaneously(service, candidate):
        result = original(service, candidate)
        checked.wait(timeout=5)
        return result

    monkeypatch.setattr(TaskService, "unsubmitted_plan_retry_key", simultaneously)

    def retry():
        with task_store() as db:
            try:
                TaskService(db).retry_owned_item(
                    batch_id=batch_id, item_id=item.id, owner_user_id=tasks.ALICE.id,
                    project_id=tasks.PROJECT_ID, unsubmitted_plan_key=key,
                )
                return True
            except TaskStateError:
                return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(retry) for _ in range(2)]
        assert sorted(ticket.result() for ticket in outcomes) == [False, True]
    with task_store() as db:
        stored = db.get(TaskItem, item.id)
        assert stored.status == "queued" and stored.max_attempts == item.attempt_count + 1
        assert stored.settlement_key == item.settlement_key and stored.billing_job_id is None
