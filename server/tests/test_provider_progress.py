from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from server.app.billing.models import GenerationJob
from server.app.billing.reconciliation import resume_reconcile_publish_job
from server.app.projects.episode_runs import _response
from server.app.projects.models import EpisodeItem, EpisodeRun
from server.app.provider.newapi import VideoTaskStatus
from server.app.provider.video_recovery import resume_billed_video_job
from server.app.tasks.models import TaskBatch
from server.tests import test_async_tasks as tasks

task_store = tasks.task_store
TASK_ID = "task_" + "f" * 32


@pytest.mark.parametrize(
    "raw, expected",
    [
        (40, 40),
        ("40%", 40),
        (" 40 ", 40),
        (0, 0),
        (100, 100),
        (40.5, 40),
        ("bad", None),
        (False, None),
        (-1, None),
        (101, None),
        ({}, None),
    ],
)
def test_progress_is_optional_and_never_changes_completion(raw, expected):
    task = VideoTaskStatus.model_validate(
        {"id": TASK_ID, "status": "completed", "progress": raw}
    )
    assert task.status == "completed"
    assert task.progress == expected


@pytest.mark.parametrize("state", ["running", "waiting_provider", "complete"])
def test_poll_exposes_real_progress_without_completing_unit(task_store, state):
    job_id = "a" * 32
    batch_id, _ = tasks._submit(
        task_store,
        tasks._request(
            task_type="generation_unit_video.generate",
            items=[
                {
                    "idempotency_key": "unit",
                    "input": {},
                    "model": "video-model",
                    "settlement_key": job_id,
                    "target_entity_type": "generation_unit",
                    "target_entity_id": "unit-a",
                    "target_entity_version": 1,
                }
            ],
        ),
    )
    tasks._add_video_billing_job(
        task_store, job_id=job_id, shot_id="s", operation="generation_unit:unit-a:v1"
    )
    with task_store() as db:
        job = db.get(GenerationJob, job_id)
        now = datetime.now(timezone.utc)
        job.reference_deadline = job.receipt_deadline = now + timedelta(minutes=5)
        job.provider_reference_type = "task"
        job.provider_reference_id = TASK_ID
        batch = db.get(TaskBatch, batch_id)
        item = batch.items[0]
        batch.status = item.status = state
        batch.progress = item.progress = 100 if state == "complete" else 5
        if state != "running":
            item.billing_job_id = job_id
        run = EpisodeRun(
            id="e" * 32,
            owner_user_id=tasks.ALICE.id,
            idempotency_key="start",
            fingerprint="0" * 64,
            options={"auto": True, "video_model": "video-model"},
            status="running",
        )
        db.add(run)
        db.flush()
        db.add(
            EpisodeItem(
                project_id=tasks.PROJECT_ID,
                run_id=run.id,
                position=0,
                title="一",
                script="文",
                stage="videos",
                task_id=batch.id,
            )
        )
        db.commit()
        assert not _response(db, run)["episodes"][0].get("provider_progress")
        client, store = Mock(), Mock()
        client.get_video_task.return_value = VideoTaskStatus(
            id=TASK_ID, status="in_progress", progress=40
        )
        store.deterministic_video_artifact.return_value = None
        if state == "waiting_provider":
            assert (
                resume_reconcile_publish_job(
                    db,
                    client,
                    job_id,
                    now,
                    settings=SimpleNamespace(),
                    media_store=store,
                )
                == "pending"
            )
            db.refresh(item)
            assert item.provider_poll_count == 1
        else:
            assert (
                resume_billed_video_job(
                    db, client, job_id, store, settings=SimpleNamespace()
                )
                == "pending"
            )
        client.download_video_content.assert_not_called()
        db.expire_all()
        assert item.status == state
        assert batch.progress == item.progress == (100 if state == "complete" else 40)
        episode = _response(db, run)["episodes"][0]
        if state == "complete":
            assert not episode.get("provider_progress")
        else:
            assert episode["provider_progress"] == [{"position": 0, "progress": 40}]
            assert episode["completed"] == 0 and episode["total"] == 1
            assert item.billing_job_id == (None if state == "running" else job_id)
            assert item.attempt_count == 0

            service = tasks.TaskService(db)
            service.record_video_progress(job_id, 0)
            assert (
                _response(db, run)["episodes"][0]["provider_progress"][0]["progress"]
                == 0
            )
            service.record_video_progress(job_id, 100)
            assert _response(db, run)["episodes"][0]["completed"] == 0
            assert item.status == state
            job.user_id = tasks.BOB.id
            db.commit()
            service.record_video_progress(job_id, 85)
            db.refresh(item)
            assert item.progress == 100
