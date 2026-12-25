import json
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from server.app.billing.models import BillingReconciliation, GenerationJob
from server.app.projects.models import EpisodeItem, EpisodeRun
from server.app.provider.newapi import NewApiCallError
from server.app.tasks import storyboard_plans
from server.app.tasks.worker import PermanentTaskError, TaskExecutionContext
from server.tests import test_billing_e2e as billing
from server.tests.test_billing_e2e import PROJECT_ID, USER_ID

e2e = billing.e2e


@pytest.fixture
def queue(e2e, monkeypatch):
    monkeypatch.setattr(billing, "NOW", datetime.now(billing.NOW.tzinfo))
    api = e2e.newapi
    api.set_receipt(
        e2e.receipt(
            reference_type="request",
            reference_id=billing.request_id(1),
            model="cleaner",
        )
    )
    payload = {
        "prompt": "第一集\n雨夜。甲：开门。",
        "script_ratio": "9:16",
        "text_model": "director",
        "cleanup_model": "cleaner",
        "project_type": "single_video",
        "request_fingerprint": "f" * 64,
        "shared_bible": {"setting": "雨夜", "cleanup": {"source": "rules"}},
    }
    ctx = TaskExecutionContext(
        item_id="a" * 32,
        batch_id="b" * 32,
        owner_user_id=USER_ID,
        project_id=PROJECT_ID,
        task_type="storyboard.plan",
        input_snapshot=payload,
        reference_snapshot=[],
        model="director",
        project_version=1,
        snapshot_version=1,
        target_entity_type=None,
        target_entity_id=None,
        target_entity_version=None,
        attempt_count=1,
        billing_job_id=None,
        settlement_key="f" * 32,
        report_progress=lambda _: True,
    )
    upstream = api.execute_quoted
    message = {"content": '{"marks":[[2,"对白","甲"]]}'}

    def execute(*args):
        execution = upstream(*args)
        return replace(
            execution,
            response=httpx.Response(200, json={"choices": [{"message": message}]}),
        )

    api.execute_quoted = execute
    director = Mock(
        return_value=SimpleNamespace(
            job_id=ctx.settlement_key, value={"series_bible": {}}
        )
    )
    monkeypatch.setattr(
        storyboard_plans, "generate_short_drama_storyboard_billed_result", director
    )

    def run(**changes):
        return storyboard_plans.execute_storyboard_plan(
            replace(ctx, **changes),
            session_factory=sessionmaker(e2e.db.get_bind()),
            media_store=e2e.store,
            settings_factory=lambda: e2e.settings,
            newapi_context=lambda _: nullcontext(api),
        ).result

    return SimpleNamespace(
        run=run, ctx=ctx, api=api, director=director, message=message, db=e2e.db
    )


def test_cleanup_is_billed_once_across_director_retries(queue, e2e):
    result = queue.run()
    assert result["cleanup_status"] == "complete"
    assert result["billing_job_id"] == queue.ctx.settlement_key
    job = queue.db.scalars(select(GenerationJob)).one()
    assert job.id == result["cleanup_job_id"] != queue.ctx.settlement_key
    assert (job.operation, job.capability, job.model, job.status) == (
        "script_cleanup",
        "text",
        "cleaner",
        "billed",
    )
    assert queue.director.call_args.kwargs["shared_bible"] == {
        "setting": "雨夜",
        "cleanup": {"marks": [[2, "对白", "甲"]]},
    }
    assert queue.ctx.input_snapshot["shared_bible"]["cleanup"]["source"] == "rules"
    assert (
        queue.run(attempt_count=2, settlement_key="1" * 32)["cleanup_status"]
        == "complete"
    )
    assert queue.run(billing_job_id="2" * 32)["cleanup_status"] == "complete"
    assert queue.director.call_args.kwargs["billing_job_id"] == "2" * 32
    assert queue.api.execute_calls == [("text", "text-v1", job.quote_id)]
    assert e2e.count_entries(f"consume:{job.id}") == 1


def test_invalid_cleanup_retains_rules_and_does_not_resubmit(queue, e2e):
    queue.message["content"] = "invalid response"
    for _ in range(2):
        assert queue.run()["cleanup_status"] == "fallback"
        assert (
            queue.director.call_args.kwargs["shared_bible"]
            == queue.ctx.input_snapshot["shared_bible"]
        )
    job = queue.db.scalars(select(GenerationJob)).one()
    assert job.status.endswith("_no_charge")
    assert len(queue.api.execute_calls) == 1
    assert e2e.count_entries(f"consume:{job.id}") == 0


def test_pending_cleanup_keeps_reconciliation_separate(queue, e2e):
    receipt = queue.api.get_request_receipt
    queue.api.get_request_receipt = Mock(side_effect=NewApiCallError("offline"))
    for _ in range(2):
        result = queue.run()
        assert result["cleanup_status"] == "pending"
        assert queue.director.call_args.kwargs["billing_job_id"] is None
        assert (
            queue.director.call_args.kwargs["shared_bible"]
            == queue.ctx.input_snapshot["shared_bible"]
        )
    job = queue.db.scalars(select(GenerationJob)).one()
    assert job.result_staged and not job.result_visible
    assert len(queue.api.execute_calls) == 1
    assert (
        queue.db.scalar(
            select(BillingReconciliation).where(
                BillingReconciliation.job_id == job.id,
                BillingReconciliation.status == "open",
            )
        )
        is not None
    )
    queue.api.get_request_receipt = receipt
    e2e.force_due(job.id)
    assert (
        billing.reconcile_due_jobs(
            queue.db,
            queue.api,
            billing.NOW,
            1,
            settings=e2e.settings,
            media_store=e2e.store,
        )
        == 1
    )
    assert queue.run()["cleanup_status"] == "complete"
    assert e2e.count_entries(f"consume:{job.id}") == 1
    assert len(queue.api.execute_calls) == 1


@pytest.mark.parametrize("field", ["cleanup_model", "script_ratio"])
def test_cleanup_only_for_opted_in_script_tasks(queue, field):
    queue.ctx.input_snapshot.pop(field)
    assert "cleanup_status" not in queue.run()
    assert not queue.api.execute_calls


def test_director_payment_replay_never_creates_cleanup_charge(queue):
    payment_id = "2" * 32
    assert queue.run(billing_job_id=payment_id)["cleanup_status"] == "fallback"
    assert queue.director.call_args.kwargs["billing_job_id"] == payment_id
    assert not queue.api.execute_calls


@pytest.mark.parametrize("field", ["operation", "model", "provider_route"])
def test_mismatched_cleanup_billing_is_not_reused(queue, field):
    queue.run()
    job = queue.db.scalars(select(GenerationJob)).one()
    setattr(job, field, "another-value")
    queue.db.commit()
    with pytest.raises(PermanentTaskError):
        queue.run()
    assert len(queue.api.execute_calls) == queue.director.call_count == 1


def test_insufficient_cleanup_balance_preserves_rules_without_a_reservation(queue):
    wallet = queue.db.get(billing.WalletAccount, billing.WALLET_ID)
    wallet.balance_units = 0
    queue.db.commit()
    result = queue.run()
    assert result["cleanup_status"] == "awaiting_payment"
    assert result["cleanup_job_id"] is None
    assert not queue.api.execute_calls
    assert not queue.db.scalar(select(GenerationJob))
    assert queue.director.call_args.kwargs["billing_job_id"] is None
    assert (
        queue.director.call_args.kwargs["shared_bible"]
        == queue.ctx.input_snapshot["shared_bible"]
    )


def test_cleanup_rejects_director_payment_alias(queue):
    job_id = queue.run()["cleanup_job_id"]
    with pytest.raises(PermanentTaskError):
        queue.run(billing_job_id=job_id)
    assert len(queue.api.execute_calls) == queue.director.call_count == 1


def test_cleanup_job_is_bound_to_its_project(queue):
    queue.run()
    queue.db.add(
        billing.ProjectRecord(
            id="3" * 32,
            owner_user_id=USER_ID,
            title="other",
            mode="short_drama",
            project_type="single_video",
        )
    )
    queue.db.commit()
    with pytest.raises(PermanentTaskError):
        queue.run(project_id="3" * 32)
    assert len(queue.api.execute_calls) == queue.director.call_count == 1


def test_repair_cannot_trigger_a_second_cleanup(queue, monkeypatch):
    run = EpisodeRun(
        id="4" * 32,
        owner_user_id=USER_ID,
        idempotency_key="batch",
        fingerprint="5" * 64,
        options={"auto": True, "auto_repair": True},
        status="running",
    )
    queue.db.add(run)
    queue.db.flush()
    queue.db.add(
        EpisodeItem(
            project_id=PROJECT_ID,
            run_id=run.id,
            position=0,
            title="第一集",
            script=queue.ctx.input_snapshot["prompt"],
            stage="review",
        )
    )
    queue.db.commit()
    monkeypatch.setattr(storyboard_plans, "plan_token", lambda *_: "frozen")
    queue.ctx.input_snapshot["repair"] = {"plan_token": "frozen"}
    assert "cleanup_status" not in queue.run()
    assert queue.director.call_args.kwargs["revision"] == "script_repair"
    assert not queue.api.execute_calls


@pytest.mark.parametrize("valid", [True, False])
def test_review_exposes_cleanup_status_and_counts_independent_charges(tmp_path, valid):
    from fastapi.testclient import TestClient

    from server.app.projects.models import EpisodeCharge
    from server.app.tasks.models import TaskItem
    from server.tests.test_api import _fake_storyboard_result, create_app
    from server.tests.test_episode_runs import payload, wait_run

    app = create_app(
        db_path=tmp_path / "db.sqlite", projects_root=tmp_path / "projects"
    )
    api = app.state.fake_newapi
    upstream = api.execute_quoted

    def execute(kind, alias, request, quote):
        assert kind == "text"
        execution = upstream(kind, alias, request, quote)
        if request.model == "cleaner":
            labels = '{"marks":[[1,"场景","站台"]]}' if valid else "invalid"
        else:
            labels = json.dumps(_fake_storyboard_result())
        return replace(
            execution,
            response=httpx.Response(
                200, json={"choices": [{"message": {"content": labels}}]}
            ),
        )

    api.execute_quoted = execute
    with TestClient(app) as client:
        response = client.post(
            "/api/episode-runs", json=payload(cleanup_model="cleaner", auto=False)
        )
        assert response.status_code == 202, response.text
        run = wait_run(client, response.json()["id"], {"review", "attention"})
        assert run["status"] == "review", run
        assert run["episodes"][0]["cleanup_status"] == (
            "complete" if valid else "fallback"
        )
        assert run["held_units"] == 0
        with app.state.task_worker.session_factory() as db:
            jobs = {
                j.operation: j
                for j in db.scalars(
                    select(GenerationJob)
                    .join(EpisodeCharge)
                    .where(EpisodeCharge.run_id == run["id"])
                )
            }
            assert set(jobs) == {"storyboard_generation", "script_cleanup"}
            task = db.scalars(select(TaskItem)).one()
            director = jobs["storyboard_generation"]
            assert task.billing_job_id == task.settlement_key == director.id
            assert task.result_snapshot["cleanup_job_id"] == jobs["script_cleanup"].id
            assert director.status == "billed"
            assert (jobs["script_cleanup"].status == "billed") is valid
            entries = list(
                db.scalars(
                    select(billing.WalletEntry).where(
                        billing.WalletEntry.kind == "consume"
                    )
                )
            )
            assert len(entries) == (2 if valid else 1)
            assert (
                run["spent_units"] == -sum(entry.amount_units for entry in entries) > 0
            )
            assert {e.source_id for e in entries} == {
                j.id for j in jobs.values() if j.status == "billed"
            }
