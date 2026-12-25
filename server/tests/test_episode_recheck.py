from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.app.auth.dependencies import require_csrf, require_user
from server.app.billing.lease import claim_reconciliation
from server.app.billing.models import BillingReconciliation
from server.app.db.session import get_db
from server.app.projects.episode_runs import configure_episode_runs
from server.app.projects.models import EpisodeItem, EpisodeRun
from server.app.tasks.models import TaskBatch
from server.tests import test_async_tasks as tasks

task_store = tasks.task_store


@pytest.mark.parametrize("signal", [
    "ProviderTaskNotFound: private token", "video_task_not_found", "video_submission_unconfirmed",
])
def test_recheck_only_reschedules_original_job_without_stealing_lease(task_store, signal):
    job_id = "a" * 32
    run_id = "e" * 32
    batch_id, _ = tasks._submit(task_store, tasks._request(
        task_type="generation_unit_video.generate",
        items=[{
            "idempotency_key": "unit", "input": {}, "model": "video-model",
            "settlement_key": job_id, "target_entity_type": "generation_unit",
            "target_entity_id": "unit-a", "target_entity_version": 1,
        }],
    ))
    tasks._add_video_billing_job(task_store, job_id=job_id, shot_id="s", operation="generation_unit:unit-a:v1")
    now = datetime.now(timezone.utc)
    with task_store() as db:
        batch = db.get(TaskBatch, batch_id)
        item = batch.items[0]
        item.billing_job_id = job_id
        batch.status = item.status = "waiting_provider"
        item.provider_wait_started_at = now - timedelta(minutes=3)
        db.add(BillingReconciliation(
            id="b" * 32, job_id=job_id, status="open", reason="provider_completion",
            next_retry_at=now + timedelta(minutes=4), last_error=signal, attempts=2,
        ))
        db.add(EpisodeRun(
            id=run_id, owner_user_id=tasks.ALICE.id, status="running",
            fingerprint="c" * 64, idempotency_key="start",
            options={"auto": True, "video_model": "video-model"},
        ))
        db.flush()
        db.add(EpisodeItem(
            project_id=tasks.PROJECT_ID, run_id=run_id, position=0,
            title="一", script="文", stage="videos", task_id=batch_id,
        ))
        db.commit()

    def database():
        with task_store() as db:
            yield db

    app = FastAPI()
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[require_user] = lambda: tasks.ALICE
    app.dependency_overrides[require_csrf] = lambda: tasks.BOB
    worker, advance = Mock(), Mock()
    configure_episode_runs(app, worker, advance, Mock(), Mock())
    client = TestClient(app)
    path = f"/api/episode-runs/{run_id}"
    action = f"{path}/episodes/{tasks.PROJECT_ID}"
    episode = client.get(path).json()["episodes"][0]
    assert episode["provider_wait"] == "unconfirmed"
    assert episode["provider_wait_seconds"] >= 179
    assert not episode.get("retryable_video")
    assert "private" not in str(episode)
    assert client.post(action + "/recheck").status_code == 404
    app.dependency_overrides[require_csrf] = lambda: tasks.ALICE
    assert client.post(action + "/retry-video", json={"retry_key": "0" * 64}).status_code == 409
    assert client.post(path + "/episodes/wrong/recheck").status_code == 404
    result = client.post(action + "/recheck")
    assert result.status_code == 202, result.text
    assert result.json()["episodes"][0]["provider_wait"] == "checking"
    with task_store() as db:
        claim = claim_reconciliation(db, job_id=job_id, reason="provider_completion")
        assert claim and claim.generation == 3
        assert claim.video_wait in ("video_task_not_found", "video_submission_unconfirmed")
    assert client.post(action + "/recheck").status_code == 202
    with task_store() as db:
        assert claim_reconciliation(db, job_id=job_id, reason="provider_completion") is None
        item = db.get(TaskBatch, batch_id).items[0]
        assert item.status == "waiting_provider" and item.billing_job_id == job_id
    worker.notify.assert_not_called()
    advance.assert_not_called()
