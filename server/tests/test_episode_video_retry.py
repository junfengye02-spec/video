"""Retry a refunded second clip through the episode API, retaining the paid first clip."""

import base64
import hashlib
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.billing.models import CostReceipt, GenerationJob
from server.app.provider.newapi import VideoTaskStatus
from server.app.wallet.models import WalletEntry, WalletHold
from server.tests import test_api
from server.tests.test_episode_runs import payload
from server.tests.test_episode_two_unit_replay import _fake_media, _storyboard
from server.tests.test_generation_units import _v2_app
from tools.base_tool import resolve_command_path


def _refund_second_request(monkeypatch, provider, videos):
    get_task = provider.get_video_task
    get_receipt = provider.get_task_receipt

    def failed(task_id):
        return len(videos) >= 2 and task_id == list(videos)[1]

    def status(token_alias, task_id):
        if not failed(task_id):
            return get_task(token_alias, task_id)
        return VideoTaskStatus.model_validate(
            {
                "id": task_id,
                "status": "failed",
                "error": {
                    "code": "upstream_error",
                    "message": "video generation timed out",
                },
            }
        )

    def receipt(kind, token_alias, task_id):
        original = get_receipt(kind, token_alias, task_id)
        if not failed(task_id):
            return original
        return original.model_copy(
            update={
                "status": "refunded",
                "quota": 0,  # H3 reports the remaining balance after a full refund.
                "refunded_quota": original.quota,
                "cost_amount_micro": 0,
            }
        )

    monkeypatch.setattr(provider, "get_video_task", status)
    monkeypatch.setattr(provider, "get_task_receipt", receipt)


def _wait_for_run(client, url, expected):
    deadline = time.monotonic() + 75
    while True:
        run = client.get(url).json()
        if run["status"] != "running" or time.monotonic() >= deadline:
            assert run["status"] == expected, run
            return run
        time.sleep(0.15)


def _video_bills(app, pid):
    with app.state.task_worker.session_factory() as db:
        return {
            reference: (job, status, receipt, hold)
            for reference, job, status, receipt, hold in db.execute(
                select(
                    GenerationJob.provider_reference_id,
                    GenerationJob.id,
                    GenerationJob.status,
                    CostReceipt.status,
                    WalletHold.status,
                )
                .outerjoin(CostReceipt, CostReceipt.job_id == GenerationJob.id)
                .outerjoin(WalletHold, WalletHold.job_id == GenerationJob.id)
                .where(
                    GenerationJob.project_id == pid,
                    GenerationJob.capability == "video",
                    GenerationJob.chargeable.is_(True),
                )
            )
        }


def test_retry_refunded_second_video_reuses_paid_predecessor(tmp_path, monkeypatch):
    ffmpeg = resolve_command_path("ffmpeg")
    ffprobe = resolve_command_path("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("Requires local ffmpeg and ffprobe")
    app = _v2_app(tmp_path)
    board = _storyboard()
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: board)
    provider = app.state.fake_newapi
    videos = _fake_media(monkeypatch, provider, ffmpeg)
    _refund_second_request(monkeypatch, provider, videos)

    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs",
            json=payload(
                episodes=[
                    {
                        "title": "Wave",
                        "script": "Lin comes to the platform, raises a hand and waves.",
                    }
                ],
                auto=True,
                references=True,
                video_model="muse-video-2.0",
            ),
        )
        assert start.status_code == 202, start.text
        url = "/api/episode-runs/" + start.json()["id"]
        paused = _wait_for_run(client, url, "attention")
        episode = paused["episodes"][0]
        assert episode["task_status"] == "partial_failure", episode
        assert episode["completed"] == 1 and episode["total"] == 2
        pid = episode["project_id"]
        batch = f"/api/projects/{pid}/tasks/{episode['task_id']}"
        first, failed = client.get(batch).json()["items"]
        assert first["status"] == "complete"
        assert failed["error_code"] == "failed_no_charge"
        first_ref, failed_ref = videos
        bills = _video_bills(app, pid)
        assert bills == {
            first_ref: (first["billing_job_id"], "billed", "settled", "captured"),
            failed_ref: (
                failed["billing_job_id"],
                "failed_no_charge",
                "refunded",
                "released",
            ),
        }
        assert episode["retryable_video"] is True
        assert episode["video_retry_key"]
        retry = f"{url}/episodes/{pid}/retry-video"
        body = {"retry_key": episode["video_retry_key"]}
        # Existing installations may contain a no-charge job with incomplete
        # refund evidence. A stale retry key must not bypass the receipt check.
        with app.state.task_worker.session_factory() as db:
            receipt = db.scalar(select(CostReceipt).where(
                CostReceipt.job_id == failed["billing_job_id"]
            ))
            original = receipt.refunded_quota
            receipt.refunded_quota = original - 1
            db.commit()
            assert client.post(retry, json=body).status_code == 409
            assert len(videos) == 2
            receipt.refunded_quota = original
            db.commit()
        accepted = client.post(retry, json=body)
        assert accepted.status_code == 202, accepted.text
        assert client.post(retry, json=body).status_code == 409

        done = _wait_for_run(client, url, "complete")
        assert done["held_units"] == 0
        completed = client.get(batch).json()
        assert completed["status"] == "complete"
        retained, retried = completed["items"]
        for key in (
            "id",
            "generation_key",
            "billing_job_id",
            "attempt_count",
            "result",
        ):
            assert retained[key] == first[key]
        assert retried["id"] == failed["id"]
        assert retried["generation_key"] != failed["generation_key"]
        assert retried["billing_job_id"] != failed["billing_job_id"]
        assert len(videos) == 3
        retry_ref = list(videos)[2]
        assert _video_bills(app, pid) == {
            **bills,
            retry_ref: (retried["billing_job_id"], "billed", "settled", "captured"),
        }
        # Expense growth must equal exactly one new video charge.
        with app.state.task_worker.session_factory() as db:
            charges = list(
                db.execute(
                    select(WalletEntry.source_id, WalletEntry.amount_units).where(
                        WalletEntry.source_type == "generation_job",
                        WalletEntry.kind == "consume",
                        WalletEntry.source_id.in_(
                            [
                                item["billing_job_id"]
                                for item in (first, failed, retried)
                            ]
                        ),
                    )
                )
            )
        assert len(charges) == 2
        assert set(dict(charges)) == {
            first["billing_job_id"],
            retried["billing_job_id"],
        }
        retry_cost = -dict(charges)[retried["billing_job_id"]]
        assert done["spent_units"] - paused["spent_units"] == retry_cost > 0
        assert videos[retry_ref]["images"] == videos[failed_ref]["images"]
        execution = app.state.store.read_artifact(pid, "generation_execution.json")
        previous = next(
            u
            for u in execution["generation_units"]
            if u["id"] == episode["units"][0]["id"]
        )
        frame = base64.b64decode(videos[retry_ref]["images"][0].split(",", 1)[1])
        assert (
            hashlib.sha256(frame).hexdigest()
            == previous["diagnostics"]["tail_frame"]["frame_sha256"]
        )

        project = client.get(f"/api/projects/{pid}").json()
        assert project["render_report"]["outputs"][0]["shot_ids"] == ["s1", "s2", "s3"]
        final = app.state.store.project_dir(pid) / project["final_path"]
        seconds = subprocess.check_output(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(final),
            ],
            timeout=10,
        )
        assert float(seconds) == pytest.approx(7.5, abs=1 / 30)
