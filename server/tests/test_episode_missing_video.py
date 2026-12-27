"""An ambiguous middle clip must be settled before a manual relay retry."""

from datetime import datetime, timedelta, timezone
import time

from fastapi.testclient import TestClient
import pytest

from server.app.billing.models import GenerationJob
from server.app.billing.reconciliation import resume_reconcile_publish_job
from server.app.core.config import get_settings
from server.app.provider.newapi import NewApiCallError, ProviderTaskNotFound, UsageQuoteStatus
from server.app.tasks.models import TaskItem
from server.app.tasks.service import TaskService
from server.tests import test_api
from server.tests import test_async_tasks as tasks
from server.tests.test_episode_runs import payload
from server.tests.test_episode_two_unit_replay import _fake_media, _storyboard
from server.tests.test_episode_video_retry import _video_bills, _wait_for_run
from server.tests.test_generation_units import _v2_app
from tools.base_tool import resolve_command_path

task_store = tasks.task_store


def test_failed_gateway_consumption_preserves_first_and_unblocks_last(tmp_path, monkeypatch):
    ffmpeg = resolve_command_path("ffmpeg")
    if not ffmpeg or not resolve_command_path("ffprobe"):
        pytest.skip("Requires local ffmpeg and ffprobe")
    app = _v2_app(tmp_path)
    board = _storyboard()
    for shot in board["storyboard"]["shots"]:
        shot.update(recommended_duration_seconds=8, duration_range_seconds=[8, 8], can_merge_with_next=False)
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: board)
    provider = app.state.fake_newapi
    videos = _fake_media(monkeypatch, provider, ffmpeg)
    post = provider.execute_quoted
    get_task = provider.get_video_task
    get_receipt = provider.get_task_receipt
    quote_state = "consuming"
    missing = {}

    def execute(kind, token, request, quote_id):
        result = post(kind, token, request, quote_id)
        if kind == "video" and len(videos) == 2:
            missing.update(quote_id=quote_id, reference_id=result.reference_id)
            raise NewApiCallError("502")
        return result

    def task(token, task_id):
        if task_id == missing.get("reference_id"):
            raise ProviderTaskNotFound("no task row")
        return get_task(token, task_id)

    def quote(kind, token, quote_id):
        assert kind == "video" and quote_id == missing["quote_id"]
        stamp = int(time.time())
        return UsageQuoteStatus(
            **missing, status=quote_state, reference_type="task",
            created_at=stamp, expires_at=stamp + 60, updated_at=stamp, consumed_at=stamp,
        )

    def receipt(kind, token, task_id):
        value = get_receipt(kind, token, task_id)
        if task_id == missing.get("reference_id"):
            assert quote_state == "failed"
            return value.model_copy(update={"status": "not_chargeable", "quota": 0, "cost_amount_micro": 0})
        return value

    monkeypatch.setattr(provider, "execute_quoted", execute)
    monkeypatch.setattr(provider, "get_video_task", task)
    monkeypatch.setattr(provider, "get_quote_status", quote, raising=False)
    monkeypatch.setattr(provider, "get_task_receipt", receipt)

    with TestClient(app) as client:
        factory = app.state.task_worker.session_factory
        start = client.post("/api/episode-runs", json=payload(
            episodes=[{"title": "Wave", "script": "Lin comes to the platform, raises a hand and waves."}],
            auto=True, references=True, video_model="muse-video-2.0",
        ))
        assert start.status_code == 202, start.text
        url = "/api/episode-runs/" + start.json()["id"]
        end = time.monotonic() + 45
        while time.monotonic() < end:
            run = client.get(url).json()
            episode = run["episodes"][0]
            if episode.get("provider_wait"):
                break
            assert not episode.get("error"), episode
            time.sleep(0.1)
        assert episode.get("provider_wait") == "unconfirmed", episode
        assert episode["completed"] == 1 and episode["total"] == 3
        pid = episode["project_id"]
        action = f"{url}/episodes/{pid}"
        batch_url = f"/api/projects/{pid}/tasks/{episode['task_id']}"
        first, second, third = client.get(batch_url).json()["items"]
        assert third["status"] == "waiting_dependency"
        job_id = second["billing_job_id"]
        with factory() as db:
            item = db.get(TaskItem, second["id"])
            item.provider_wait_started_at = datetime.now(timezone.utc) - timedelta(minutes=20)
            db.commit()

        def recheck():
            assert client.post(action + "/recheck").status_code == 202
            with factory() as db:
                return resume_reconcile_publish_job(
                    db, provider, job_id, datetime.now(timezone.utc),
                    settings=app.dependency_overrides[get_settings](), media_store=app.state.store,
                )

        assert recheck() == "pending"
        waiting = client.get(url).json()["episodes"][0]
        assert waiting["provider_wait_reason"] == "task_missing"
        assert waiting["provider_wait_positions"] == [1]
        assert waiting["provider_manual_review"] and waiting["provider_next_check_at"]
        assert missing["reference_id"] not in str(waiting)
        assert not waiting.get("retryable_video")
        assert _video_bills(app, pid)[missing["reference_id"]][-1] == "active"
        assert len(videos) == 2

        quote_state = "failed"
        assert recheck() == "completed"
        failed = _wait_for_run(client, url, "attention")["episodes"][0]
        assert _video_bills(app, pid)[missing["reference_id"]] == (
            job_id, "failed_no_charge", "not_chargeable", "released",
        )
        with factory() as db:
            # Simulate a crash after receipt and before task synchronization.
            item = db.get(TaskItem, second["id"])
            item.status = "waiting_provider"
            db.commit()
            TaskService(db).recover_orphaned("restart")
            assert db.get(TaskItem, second["id"]).status == "failed"
            assert db.get(GenerationJob, job_id).status == "failed_no_charge"
        assert len(videos) == 2
        body = {"retry_key": failed["video_retry_key"]}
        retry = client.post(action + "/retry-video", json=body)
        assert retry.status_code == 202, retry.text
        assert client.post(action + "/retry-video", json=body).status_code == 409
        _wait_for_run(client, url, "complete")
        kept, retried, resumed = client.get(batch_url).json()["items"]
        assert kept["billing_job_id"] == first["billing_job_id"]
        assert retried["billing_job_id"] != job_id
        assert resumed["id"] == third["id"] and resumed["status"] == "complete"
        assert len(videos) == 4


@pytest.mark.parametrize("state", ["failed_no_charge", "receipt_missing_no_charge", "receipt_pending"])
def test_restart_never_replays_a_reserved_unit(task_store, state):
    key = "d" * 32
    kind = "generation_unit_video.generate"
    batch, _ = tasks._submit(task_store, tasks._request(
        task_type=kind,
        items=[{
            "idempotency_key": "unit", "model": "video-model",
            "target_entity_type": "generation_unit", "target_entity_id": "unit-1",
            "target_entity_version": 1, "settlement_key": key,
            "generation_key": key * 2, "generation_revision": 1,
        }],
    ))
    with task_store() as db:
        assert TaskService(db).claim_next(
            worker_id="crashed", supported_task_types={kind}, lease_seconds=0
        )
    tasks._add_video_billing_job(
        task_store, job_id=key, shot_id="unused", operation="generation_unit:unit-1:v1"
    )
    with task_store() as db:
        db.get(GenerationJob, key).status = state
        db.commit()
        service = TaskService(db)
        service.recover_orphaned("new")
        assert service.claim_next(
            worker_id="new", supported_task_types={kind}, lease_seconds=30
        ) is None
        item = db.get(tasks.TaskBatch, batch).items[0]
        assert item.billing_job_id == key
        assert item.status == ("waiting_provider" if state == "receipt_pending" else "failed")
        assert item.attempt_count == 1
        assert not service.can_retry_uncharged_unit(item.batch, item, lock=False)
        with pytest.raises(tasks.TaskStateError):
            service.retry_owned_item(
                batch_id=batch, item_id=item.id, owner_user_id=tasks.ALICE.id,
                project_id=tasks.PROJECT_ID,
            )
