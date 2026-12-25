from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from server.app.billing.models import BillingReconciliation, GenerationJob
from server.app.billing.reconciliation import resume_reconcile_publish_job
from server.app.core.config import get_settings
from server.app.continuity_frames import TailFrameExtraction
from server.app.generation_units.models import VideoGenerationUnit
from server.app.generation_units.prompt import (
    compile_generation_unit_prompt,
    generation_unit_prompt_contract,
)
from server.app.generation_units.service import execution_key
from server.app.provider.newapi import UsageReceipt, VideoTaskStatus
from server.app.tasks.models import TaskDependency, TaskItem
from server.tests.test_api import _wait_project_task
from server.tests.test_generation_units import _fake_native_video_provider, _project, _v2_app


def test_prompt_contract_preserves_every_ordered_beat_and_shared_lock():
    unit = {
        "id": "unit-a",
        "revision": 2,
        "source_shot_ids": ["s1", "s2"],
        "prompt_segments": [
            {
                "shot_id": "s1",
                "beat_id": "b1",
                "prompt": "Lin raises the sealed letter.",
                "transition": "continuous",
            },
            {
                "shot_id": "s2",
                "beat_id": "b2",
                "prompt": "Chen reaches for it as Lin pulls away.",
                "transition": "match_cut",
            },
        ],
    }
    shots = [
        {
            "id": "s1",
            "characters": ["lin"],
            "asset_ids": ["letter"],
            "scene_id": "alley",
            "location": "rainy alley",
            "props": ["sealed letter"],
            "must_complete_action": True,
            "shot_language": {"shot_size": "close_up"},
        },
        {
            "id": "s2",
            "characters": ["lin", "chen"],
            "asset_ids": ["letter"],
            "scene_id": "alley",
            "location": "rainy alley",
            "props": ["sealed letter"],
            "must_preserve_emotion": True,
            "shot_language": {"camera_movement": "tracking_right"},
        },
    ]
    bible = {
        "style_lock": "rainy neon realism",
        "characters": [
            {"id": "lin", "name": "Lin", "visual_lock": "red coat"},
            {"id": "chen", "name": "Chen", "visual_lock": "silver glasses"},
        ],
        "assets": [
            {"id": "letter", "label": "sealed letter", "kind": "prop"}
        ],
    }

    contract = generation_unit_prompt_contract(unit, shots, series_bible=bible)
    prompt = compile_generation_unit_prompt(unit, shots, series_bible=bible)

    assert contract["source_shot_ids"] == ["s1", "s2"]
    assert contract["source_beat_ids"] == ["b1", "b2"]
    assert [segment["prompt"] for segment in contract["segments"]] == [
        "Lin raises the sealed letter.",
        "Chen reaches for it as Lin pulls away.",
    ]
    assert contract["shared_locks"]["style"] == "rainy neon realism"
    assert [item["id"] for item in contract["shared_locks"]["characters"]] == [
        "lin",
        "chen",
    ]
    assert prompt.index("Lin raises the sealed letter.") < prompt.index(
        "Chen reaches for it as Lin pulls away."
    )
    assert "complete this beat's action" in prompt
    assert "preserve the emotional state" in prompt
    assert "motivated match cut" in prompt
    assert "observable physical action in chronological order" in prompt
    assert "do not add subjects or props" in prompt


def _six_mergeable_shots(app, project_id: str, storyboard: dict) -> dict:
    shots = [deepcopy(shot) for shot in storyboard["shots"]]
    while len(shots) < 6:
        shots.append(deepcopy(shots[len(shots) % 2]))
    for index, shot in enumerate(shots[:6], start=1):
        shot["id"] = f"s{index}"
        shot["index"] = index
        shot["beat_id"] = f"beat-{index}"
        shot["beat"] = f"Beat {index}"
        shot["prompt"] = f"Frozen prompt segment {index}."
        shot["scene_id"] = "other" if index in {3, 4} else "shared-scene"
        shot["location"] = "shared location"
        shot["recommended_duration_seconds"] = 5
        shot["duration_range_seconds"] = [4, 6]
        shot["can_merge_with_next"] = index < 6
        shot["must_complete_action"] = False
        shot["must_preserve_emotion"] = False
        shot["continuity"] = {
            "mode": "cut",
            "inherit_previous_tail": False,
        }
    storyboard["shots"] = shots[:6]
    app.state.store.write_artifact(
        project_id, "episode_storyboard.json", storyboard
    )
    workflow = app.state.store.read_artifact(project_id, "creative_workflow.json")
    workflow["brief"] = {**workflow["brief"], "duration_seconds": 30}
    app.state.store.write_artifact(
        project_id, "creative_workflow.json", workflow
    )
    return storyboard


def _fake_tail_extractor(**kwargs) -> TailFrameExtraction:
    source = kwargs["video_path"]
    output_dir = kwargs["output_dir"]
    shot_id = kwargs["shot_id"]
    revision = kwargs["video_version"]
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"v{revision}-tail.png"
    Image.new("RGB", (16, 16), (50, 90, 130)).save(path)
    metadata_path = output_dir / f"v{revision}-tail.json"
    metadata_path.write_text("{}", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    return TailFrameExtraction(
        path=path,
        metadata_path=metadata_path,
        status="ready",
        shot_id=shot_id,
        video_version=revision,
        video_sha256=digest,
        sample_time_seconds=float(kwargs.get("out_point_seconds") or 10.0) - 0.1,
        duration_seconds=10.0,
        fps=30.0,
        width=720,
        height=1280,
        backtrack_frames=1,
        reused=False,
    )


def test_generation_unit_revision_publish_is_immutable(tmp_path):
    app = _v2_app(tmp_path)
    project_id = "11111111111141118111111111111111"
    destination = (
        app.state.store.project_dir(project_id)
        / "assets"
        / "video"
        / "units"
        / "unit-a"
        / "v1.mp4"
    )

    first_content = b"first revision media"
    with app.state.store.hidden_video_destination(
        project_id,
        "generation_unit:unit-a:v1",
        artifact_id="a" * 32,
    ) as staged:
        staged.temporary_path.write_bytes(first_content)
        first = staged.commit(
            sha256=hashlib.sha256(first_content).hexdigest(),
            source_reference="provider-task-a",
        )
    app.state.store.publish_staged_video(
        first.locator,
        destination,
        replace_existing=False,
    )

    conflicting_content = b"conflicting retry media"
    with app.state.store.hidden_video_destination(
        project_id,
        "generation_unit:unit-a:v1",
        artifact_id="b" * 32,
    ) as staged:
        staged.temporary_path.write_bytes(conflicting_content)
        conflicting = staged.commit(
            sha256=hashlib.sha256(conflicting_content).hexdigest(),
            source_reference="provider-task-b",
        )

    with pytest.raises(
        ValueError,
        match="Published video revision conflicts with existing media",
    ):
        app.state.store.publish_staged_video(
            conflicting.locator,
            destination,
            replace_existing=False,
        )

    assert destination.read_bytes() == first_content
    assert not list(destination.parent.glob(f".{destination.name}.*.publish"))


def test_six_shots_execute_as_three_units_with_one_job_request_and_asset_each(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "server.app.provider.video_recovery.probe_output",
        lambda path: {
            "file_size_bytes": path.stat().st_size,
            "video_width": 720,
            "video_height": 1280,
        },
    )
    monkeypatch.setattr(
        "server.app.generation_units.publication.extract_tail_frame",
        _fake_tail_extractor,
    )
    _fake_native_video_provider(monkeypatch)
    app = _v2_app(tmp_path)
    app.state.task_worker.max_concurrency = 1
    app.state.task_worker.retry_base_seconds = 0.01
    with TestClient(app) as client:
        project_id, storyboard = _project(app, client, mergeable=True)
        storyboard = _six_mergeable_shots(app, project_id, storyboard)
        before_jobs = app.state.test_db.scalar(select(func.count(GenerationJob.id)))
        preview = client.post(
            f"/api/projects/{project_id}/generation-plan/preview",
            json={
                "video_model": "omni_flash-10s",
                "operation": "text_to_video",
                "shot_ids": [shot["id"] for shot in storyboard["shots"]],
            },
        )
        assert preview.status_code == 200, preview.text
        plan = preview.json()
        assert [len(unit["source_shot_ids"]) for unit in plan["generation_units"]] == [
            2,
            2,
            2,
        ]
        unit_ids = [unit["id"] for unit in plan["generation_units"]]

        endpoint = f"/api/projects/{project_id}/generation-plan/{plan['id']}/requests"
        previews = client.get(endpoint)
        assert previews.status_code == 200, previews.text
        frozen = previews.json()["requests"]
        assert [row["unit_id"] for row in frozen] == unit_ids
        assert [row["status"] for row in frozen] == [
            "ready",
            "ready",
            "waiting_dependency",
        ]
        assert frozen[2]["images"][0]["role"] == "start_frame"
        assert "base64" not in previews.text and str(tmp_path) not in previews.text
        sent = []
        original = app.state.fake_newapi.execute_quoted

        def capture(kind, token_alias, request, quote_id):
            if kind == "video":
                sent.append(json.loads(request.content))
            return original(kind, token_alias, request, quote_id)

        app.state.fake_newapi.execute_quoted = capture
        submitted = client.post(
            f"/api/projects/{project_id}/generation-units/generate",
            json={
                "generation_plan_id": plan["id"],
                "generation_unit_ids": unit_ids,
                "idempotency_key": "six-shots-three-units",
            },
        )
        assert submitted.status_code == 202, submitted.text
        try:
            completed = _wait_project_task(
                client, project_id, submitted.json()["task_id"], {"complete"}
            )
        except AssertionError as exc:
            current = client.get(
                f"/api/projects/{project_id}/tasks/{submitted.json()['task_id']}"
            ).json()
            raise AssertionError(
                [
                    (
                        item["target_entity_id"],
                        item["status"],
                        item["error_code"],
                        item["error_message"],
                    )
                    for item in current["items"]
                ]
            ) from exc

        assert len(completed["items"]) == 3
        for row, body in zip(frozen, sent, strict=True):
            assert all(
                row[key] == body[key] for key in ("model", "size", "seconds", "prompt")
            )
            assert len(row["images"]) == len(body.get("images", []))
        assert len(
            [call for call in app.state.fake_newapi.execute_calls if call[0] == "video"]
        ) == 3
        assert (
            app.state.test_db.scalar(select(func.count(GenerationJob.id)))
            - before_jobs
            == 3
        )
        records = list(
            app.state.test_db.scalars(
                select(VideoGenerationUnit)
                .where(VideoGenerationUnit.project_id == project_id)
                .order_by(VideoGenerationUnit.created_at, VideoGenerationUnit.id)
            )
        )
        assert len(records) == 3
        assert all(record.status == "complete" and record.active for record in records)
        assert all(record.output_path and record.output_asset_id for record in records)
        assert all(
            (app.state.store.project_dir(project_id) / record.output_path).is_file()
            for record in records
        )

        items = list(
            app.state.test_db.scalars(
                select(TaskItem)
                .where(TaskItem.batch_id == submitted.json()["task_id"])
                .order_by(TaskItem.created_at, TaskItem.id)
            )
        )
        item_by_unit = {str(item.target_entity_id): item for item in items}
        dependencies = list(
            app.state.test_db.scalars(
                select(TaskDependency).where(
                    TaskDependency.batch_id == submitted.json()["task_id"]
                )
            )
        )
        assert {
            (dependency.depends_on_item_id, dependency.task_item_id)
            for dependency in dependencies
        } == {
            (item_by_unit[unit_ids[0]].id, item_by_unit[unit_ids[2]].id)
        }
        for unit_id in unit_ids[:2]:
            assert item_by_unit[unit_id].input_snapshot["dependency"] is None
        assert item_by_unit[unit_ids[2]].input_snapshot["dependency"] == {
            "previous_generation_unit_id": unit_ids[0],
            "previous_generation_unit_revision": 1,
            "inherit_previous_tail": True,
        }
        jobs = {
            job.id: job
            for job in app.state.test_db.scalars(
                select(GenerationJob).where(
                    GenerationJob.id.in_([item.billing_job_id for item in items])
                )
            )
        }
        records_by_id = {record.id: record for record in records}
        for item in items:
            record = records_by_id[str(item.target_entity_id)]
            expected_key = execution_key(
                project_id,
                record.id,
                record.revision,
                model_id=record.model_id,
                operation=record.operation,
            )
            assert item.generation_key == expected_key
            assert item.settlement_key == expected_key[:32]
            assert item.billing_job_id == item.settlement_key
            assert jobs[item.billing_job_id].operation == (
                f"generation_unit:{record.id}:v{record.revision}"
            )
            prompts = [
                shot["prompt"] for shot in item.input_snapshot["source_shots"]
            ]
            assert all(prompt in item.input_snapshot["compiled_prompt"] for prompt in prompts)

        manifest = app.state.store.read_artifact(project_id, "asset_manifest.json")
        unit_assets = [
            asset
            for asset in manifest["assets"]
            if isinstance(asset.get("metadata"), dict)
            and asset["metadata"].get("generation_unit_id")
            and asset["metadata"].get("active") is True
        ]
        assert len(unit_assets) == 3
        assert [len(asset["metadata"]["source_shot_ids"]) for asset in unit_assets] == [
            2,
            2,
            2,
        ]

        repeated = client.post(
            f"/api/projects/{project_id}/generation-units/generate",
            json={
                "generation_plan_id": plan["id"],
                "generation_unit_ids": unit_ids,
                "idempotency_key": "six-shots-three-units",
            },
        )
        assert repeated.status_code == 202
        assert repeated.json()["deduplicated"] is True
        assert len(
            [call for call in app.state.fake_newapi.execute_calls if call[0] == "video"]
        ) == 3


def test_failed_replacement_keeps_old_active_and_retry_reuses_billed_job(
    tmp_path, monkeypatch
):
    from server.app import main as main_module

    failing_revisions: set[int] = set()
    original_request = main_module._generation_unit_task_request

    def one_attempt_request(**kwargs):
        request = original_request(**kwargs)
        return request.model_copy(
            update={
                "items": [
                    item.model_copy(update={"max_attempts": 1})
                    for item in request.items
                ]
            }
        )

    def extract(**kwargs):
        if kwargs["video_version"] in failing_revisions:
            raise ValueError("synthetic tail extraction failure")
        return _fake_tail_extractor(**kwargs)

    monkeypatch.setattr(
        "server.app.provider.video_recovery.probe_output",
        lambda path: {
            "file_size_bytes": path.stat().st_size,
            "video_width": 720,
            "video_height": 1280,
        },
    )
    monkeypatch.setattr(
        "server.app.generation_units.publication.extract_tail_frame",
        extract,
    )
    monkeypatch.setattr(
        "server.app.main._generation_unit_task_request",
        one_attempt_request,
    )
    _fake_native_video_provider(monkeypatch)
    app = _v2_app(tmp_path)
    app.state.task_worker.max_concurrency = 1
    app.state.task_worker.retry_base_seconds = 0.01
    with TestClient(app) as client:
        project_id, storyboard = _project(app, client, mergeable=True)
        preview = client.post(
            f"/api/projects/{project_id}/generation-plan/preview",
            json={
                "video_model": "omni_flash-10s",
                "operation": "text_to_video",
                "shot_ids": [shot["id"] for shot in storyboard["shots"]],
            },
        ).json()
        unit_ids = [unit["id"] for unit in preview["generation_units"]]
        initial = client.post(
            f"/api/projects/{project_id}/generation-units/generate",
            json={
                "generation_plan_id": preview["id"],
                "generation_unit_ids": unit_ids,
                "idempotency_key": "replacement-initial",
            },
        )
        assert initial.status_code == 202, initial.text
        _wait_project_task(client, project_id, initial.json()["task_id"], {"complete"})

        replaced_id = unit_ids[-1]
        app.state.test_db.expire_all()
        old = app.state.test_db.get(
            VideoGenerationUnit, (project_id, replaced_id, 1)
        )
        assert old is not None and old.active and old.status == "complete"
        old_path = old.output_path
        calls_before_replacement = len(
            [call for call in app.state.fake_newapi.execute_calls if call[0] == "video"]
        )

        replacement_plan_response = client.post(
            f"/api/projects/{project_id}/generation-plan/preview",
            json={
                "video_model": "omni_flash-10s",
                "operation": "text_to_video",
                "shot_ids": [shot["id"] for shot in storyboard["shots"]],
                "regenerate_unit_ids": [replaced_id],
            },
        )
        assert replacement_plan_response.status_code == 200, replacement_plan_response.text
        replacement_plan = replacement_plan_response.json()
        planned = [
            unit
            for unit in replacement_plan["generation_units"]
            if unit["status"] == "planned"
        ]
        assert [(unit["id"], unit["revision"]) for unit in planned] == [
            (replaced_id, 2)
        ]

        failing_revisions.add(2)
        replacement = client.post(
            f"/api/projects/{project_id}/generation-units/generate",
            json={
                "generation_plan_id": replacement_plan["id"],
                "generation_unit_ids": [replaced_id],
                "idempotency_key": "replacement-v2",
            },
        )
        assert replacement.status_code == 202, replacement.text
        failed = _wait_project_task(
            client,
            project_id,
            replacement.json()["task_id"],
            {"failed", "partial_failure"},
        )
        replacement_item = app.state.test_db.get(TaskItem, failed["items"][0]["id"])
        assert replacement_item.input_snapshot["dependency"] == {
            "previous_generation_unit_id": unit_ids[-2],
            "previous_generation_unit_revision": 1,
            "inherit_previous_tail": True,
        }
        assert list(
            app.state.test_db.scalars(
                select(TaskDependency).where(
                    TaskDependency.batch_id == replacement.json()["task_id"]
                )
            )
        ) == []
        old = app.state.test_db.get(
            VideoGenerationUnit, (project_id, replaced_id, 1)
        )
        pending = app.state.test_db.get(
            VideoGenerationUnit, (project_id, replaced_id, 2)
        )
        assert old is not None and old.active and old.output_path == old_path
        assert pending is not None and not pending.active and pending.status == "failed"
        assert len(
            [call for call in app.state.fake_newapi.execute_calls if call[0] == "video"]
        ) == calls_before_replacement + 1

        billed_job_id = pending.billing_job_id
        assert billed_job_id is not None
        assert app.state.test_db.get(GenerationJob, billed_job_id).status == "billed"

        failing_revisions.clear()
        item = failed["items"][0]
        retried = client.post(
            f"/api/projects/{project_id}/tasks/{failed['id']}/items/{item['id']}/retry"
        )
        assert retried.status_code == 202, retried.text
        waiting = _wait_project_task(
            client, project_id, failed["id"], {"waiting_provider"}
        )
        app.state.test_db.expire_all()
        waiting = client.get(
            f"/api/projects/{project_id}/tasks/{failed['id']}"
        ).json()
        assert waiting["items"][0]["billing_job_id"] == billed_job_id
        with app.state.task_worker.session_factory() as recovery_db:
            reconciliation = recovery_db.scalar(
                select(BillingReconciliation).where(
                    BillingReconciliation.job_id == billed_job_id,
                    BillingReconciliation.status == "open",
                )
            )
            assert reconciliation is not None
            reconciliation.next_retry_at = datetime.now(timezone.utc) - timedelta(
                seconds=1
            )
            recovery_db.commit()
            assert resume_reconcile_publish_job(
                recovery_db,
                app.state.fake_newapi,
                billed_job_id,
                datetime.now(timezone.utc),
                settings=app.dependency_overrides[get_settings](),
                media_store=app.state.store,
                pending_delay_seconds=0,
            ) == "completed"
        app.state.task_worker.notify()
        try:
            completed = _wait_project_task(
                client, project_id, failed["id"], {"complete"}
            )
        except AssertionError as exc:
            current = client.get(
                f"/api/projects/{project_id}/tasks/{failed['id']}"
            ).json()
            raise AssertionError(
                [
                    (
                        value["status"],
                        value["attempt_count"],
                        value["max_attempts"],
                        value["error_code"],
                    )
                    for value in current["items"]
                ]
            ) from exc

        app.state.test_db.expire_all()
        old = app.state.test_db.get(
            VideoGenerationUnit, (project_id, replaced_id, 1)
        )
        current = app.state.test_db.get(
            VideoGenerationUnit, (project_id, replaced_id, 2)
        )
        assert old is not None and old.active is False and old.output_path == old_path
        assert current is not None and current.active and current.status == "complete"
        assert current.billing_job_id == billed_job_id
        from server.app.generation_units.publication import publish_generation_unit_video_result

        assert publish_generation_unit_video_result(
            app.state.test_db, old.billing_job_id, app.state.store
        )
        app.state.test_db.expire_all()
        assert not old.active and current.active
        assert completed["items"][0]["billing_job_id"] == billed_job_id
        assert len(
            [call for call in app.state.fake_newapi.execute_calls if call[0] == "video"]
        ) == calls_before_replacement + 1


def test_refunded_generation_unit_retry_starts_a_fresh_provider_execution(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "server.app.provider.video_recovery.probe_output",
        lambda path: {
            "file_size_bytes": path.stat().st_size,
            "video_width": 720,
            "video_height": 1280,
        },
    )
    monkeypatch.setattr(
        "server.app.generation_units.publication.extract_tail_frame",
        _fake_tail_extractor,
    )
    _fake_native_video_provider(monkeypatch)
    app = _v2_app(tmp_path)
    app.state.task_worker.max_concurrency = 1
    app.state.task_worker.retry_base_seconds = 0.01

    failed_reference: list[str | None] = [None]
    original_execute = app.state.fake_newapi.execute_quoted
    original_receipt = app.state.fake_newapi.get_task_receipt

    def execute_quoted(kind, token_alias, request, quote_id):
        result = original_execute(kind, token_alias, request, quote_id)
        if kind == "video" and failed_reference[0] is None:
            failed_reference[0] = result.reference_id
        return result

    def get_video_task(token_alias, task_id):
        del token_alias
        if task_id == failed_reference[0]:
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
        return VideoTaskStatus(id=task_id, status="completed")

    def get_task_receipt(kind, token_alias, task_id):
        if task_id != failed_reference[0]:
            return original_receipt(kind, token_alias, task_id)
        return UsageReceipt(
            reference_type="task",
            reference_id=task_id,
            status="refunded",
            model="omni_flash-10s",
            quota=500_000,
            refunded_quota=500_000,
            quota_per_unit=Decimal("500000"),
            pricing_version="sha256:test-pricing",
            cost_currency="USD",
            cost_amount_micro=0,
            settled_at=int(datetime.now(timezone.utc).timestamp()),
        )

    monkeypatch.setattr(app.state.fake_newapi, "execute_quoted", execute_quoted)
    monkeypatch.setattr(app.state.fake_newapi, "get_video_task", get_video_task)
    monkeypatch.setattr(app.state.fake_newapi, "get_task_receipt", get_task_receipt)

    with TestClient(app) as client:
        project_id, storyboard = _project(app, client, mergeable=True)
        preview = client.post(
            f"/api/projects/{project_id}/generation-plan/preview",
            json={
                "video_model": "omni_flash-10s",
                "operation": "text_to_video",
                "shot_ids": [shot["id"] for shot in storyboard["shots"]],
            },
        )
        assert preview.status_code == 200, preview.text
        plan = preview.json()
        unit_ids = [unit["id"] for unit in plan["generation_units"]]
        unit_id = unit_ids[0]
        submitted = client.post(
            f"/api/projects/{project_id}/generation-units/generate",
            json={
                "generation_plan_id": plan["id"],
                "generation_unit_ids": unit_ids,
                "idempotency_key": "refunded-generation-unit",
            },
        )
        assert submitted.status_code == 202, submitted.text
        batch_id = submitted.json()["task_id"]
        failed = _wait_project_task(
            client,
            project_id,
            batch_id,
            {"failed", "partial_failure"},
        )
        assert failed_reference[0] is not None
        assert len(
            [call for call in app.state.fake_newapi.execute_calls if call[0] == "video"]
        ) == 1

        app.state.test_db.expire_all()
        item_id = failed["items"][0]["id"]
        item = app.state.test_db.get(TaskItem, item_id)
        unit = app.state.test_db.get(VideoGenerationUnit, (project_id, unit_id, 1))
        assert item is not None and unit is not None
        old_job_id = unit.billing_job_id
        assert old_job_id is not None
        assert item.billing_job_id == old_job_id
        old_generation_key = item.generation_key
        old_job = app.state.test_db.get(GenerationJob, old_job_id)
        assert old_job is not None
        assert old_job.status == "failed_no_charge"
        assert old_job.provider_reference_id == failed_reference[0]
        assert unit.status == "failed" and unit.billing_job_id == old_job_id

        item.attempt_count = 10
        item.max_attempts = 10
        item.retryable = False
        app.state.test_db.commit()

        retried = client.post(
            f"/api/projects/{project_id}/tasks/{batch_id}/items/{item_id}/retry"
        )
        assert retried.status_code == 202, retried.text
        completed = _wait_project_task(client, project_id, batch_id, {"complete"})

        app.state.test_db.expire_all()
        current_item = app.state.test_db.get(TaskItem, item_id)
        current_unit = app.state.test_db.get(
            VideoGenerationUnit, (project_id, unit_id, 1)
        )
        immutable_old_job = app.state.test_db.get(GenerationJob, old_job_id)
        assert current_item is not None and current_unit is not None
        assert immutable_old_job is not None
        assert len(
            [call for call in app.state.fake_newapi.execute_calls if call[0] == "video"]
        ) == len(unit_ids) + 1
        assert immutable_old_job.status == "failed_no_charge"
        assert immutable_old_job.provider_reference_id == failed_reference[0]
        assert current_item.generation_key != old_generation_key
        assert current_item.billing_job_id != old_job_id
        assert current_item.attempt_count == 1
        current_items = list(
            app.state.test_db.scalars(
                select(TaskItem)
                .where(TaskItem.batch_id == batch_id)
                .order_by(TaskItem.position)
            )
        )
        assert completed["status"] == "complete"
        assert all(stored.status == "complete" for stored in current_items)
        assert current_unit.status == "complete" and current_unit.active
        assert current_unit.billing_job_id == current_item.billing_job_id
        assert current_unit.diagnostics_json["execution_retries"][0][
            "billing_job_id"
        ] == old_job_id
        new_job = app.state.test_db.get(GenerationJob, current_item.billing_job_id)
        assert new_job is not None and new_job.status == "billed"


def test_reference_only_channel_blocks_inherited_frame_before_charge(
    tmp_path, monkeypatch
):
    from server.app.auth.dependencies import CurrentUser, require_user

    monkeypatch.setattr(
        "server.app.openmontage_runner._newapi_provider_contracts",
        lambda model: [{"supports": {"reference_to_video": True}}],
    )
    app = _v2_app(tmp_path)
    with TestClient(app) as client:
        project_id, storyboard = _project(app, client, mergeable=True)
        storyboard = _six_mergeable_shots(app, project_id, storyboard)
        prefix = f"/api/projects/{project_id}"
        plan = client.post(
            f"{prefix}/generation-plan/preview",
            json={
                "video_model": "omni_flash-10s",
                "operation": "text_to_video",
                "shot_ids": [shot["id"] for shot in storyboard["shots"]],
            },
        ).json()
        endpoint = f"{prefix}/generation-plan/{plan['id']}/requests"
        requests = client.get(endpoint).json()["requests"]
        assert requests[-1]["error"] == "video_frame_contract_unsupported"
        denied = client.post(
            f"{prefix}/generation-units/generate",
            json={
                "generation_plan_id": plan["id"],
                "generation_unit_ids": [
                    unit["id"] for unit in plan["generation_units"]
                ],
                "idempotency_key": "cannot-downgrade",
            },
        )
        assert denied.status_code == 409
        assert not [c for c in app.state.fake_newapi.execute_calls if c[0] == "video"]
        app.dependency_overrides[require_user] = lambda: CurrentUser(
            id="f" * 32,
            email="other@example.org",
            role="user",
        )
        assert client.get(endpoint).status_code == 404


def test_verified_frame_and_prop_references_have_explicit_order_and_missing_guard(
    tmp_path,
):
    from server.app.openmontage_runner import preview_generation_unit_request

    path = tmp_path / "prop.png"
    Image.new("RGB", (8, 8), (210, 35, 10)).save(path)
    arguments = dict(
        project_dir=tmp_path,
        generation_unit={
            "id": "C",
            "revision": 1,
            "model_id": "fake-verified",
            "operation": "image_to_video",
            "requested_duration_seconds": 10,
            "predecessor_unit_id": "B",
            "profile": {
                "verification_status": "verified",
                "supports_start_frame": True,
                "max_reference_images": 2,
            },
        },
        source_shots=[{"id": "s1", "asset_ids": ["box"]}],
        compiled_prompt="保留图2的铁盒外观。",
        series_bible={
            "assets": [
                {
                    "id": "box",
                    "kind": "prop",
                    "required": True,
                    "label": "铁盒",
                    "reference_images": [path.name],
                },
            ]
        },
        project_aspect_ratio="16:9",
    )
    preview = preview_generation_unit_request(**arguments)
    assert preview["status"] == "waiting_dependency"
    assert [image["role"] for image in preview["images"]] == ["start_frame", "prop"]
    assert preview["images"][1]["asset_id"] == "box"
    assert (
        preview["images"][1]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    )
    assert preview["prompt"].count(arguments["compiled_prompt"]) == 1
    assert preview["size"] == "1280x720"
    arguments["compiled_prompt"] = "保留图3的铁盒外观。"
    assert (
        preview_generation_unit_request(**arguments)["error"]
        == "reference_image_index_invalid"
    )
    arguments["compiled_prompt"] = "保留铁盒外观。"
    path.unlink()
    assert (
        preview_generation_unit_request(**arguments)["error"]
        == "reference_image_missing"
    )


def test_predecessor_slot_with_an_explicit_end_frame_is_not_last_frame_only(tmp_path):
    from server.app.openmontage_runner import preview_generation_unit_request

    path = tmp_path / "end.png"
    Image.new("RGB", (8, 8), (160, 125, 45)).save(path)
    summary = preview_generation_unit_request(
        project_dir=tmp_path,
        generation_unit={
            "id": "C",
            "revision": 1,
            "model_id": "fake-verified",
            "operation": "first_last_frame_to_video",
            "requested_duration_seconds": 10,
            "predecessor_unit_id": "B",
            "profile": {
                "verification_status": "verified",
                "supports_start_frame": True,
                "supports_end_frame": True,
                "max_reference_images": 2,
            },
        },
        source_shots=[{"id": "s1", "continuity": {"last_frame_asset_id": "end"}}],
        compiled_prompt="Continue the movement.",
        series_bible={"assets": [{"id": "end", "reference_images": [path.name]}]},
        project_aspect_ratio="16:9",
    )
    assert summary["status"] == "waiting_dependency"
    assert [image["role"] for image in summary["images"]] == [
        "start_frame",
        "end_frame",
    ]


@pytest.mark.parametrize("model", ["Dreamina Seedance 2.6 flash", "muse-video-2.0", "MiniMax H3"])
def test_automatic_episode_plans_start_frame_relay(tmp_path, monkeypatch, model):
    from server.tests import test_api
    from server.tests.test_episode_runs import payload, wait_run

    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    sample["storyboard"]["shots"] = sample["storyboard"]["shots"][:2]
    for i, shot in enumerate(sample["storyboard"]["shots"]):
        shot.update(
            scene_id="platform",
            source_paragraphs=[1],
            recommended_duration_seconds=4 + i,
            duration_range_seconds=[4 + i, 4 + i],
            can_merge_with_next=False,
            continuity={
                "mode": "carry" if i else "cut",
                "inherit_previous_tail": bool(i),
            },
        )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs",
            json=payload(
                auto=True,
                references=False,
                review_requests=True,
                video_model=model,
            ),
        )
        assert start.status_code == 202, start.text
        run = wait_run(client, start.json()["id"], {"requests", "attention"})
        episode = run["episodes"][0]
        assert run["status"] == "requests", episode
        first, second = episode["units"]
        assert second["predecessor"] == first["id"]
        assert episode["requested_seconds"] == episode["timeline_seconds"] == 9
        url = f"/api/projects/{episode['project_id']}/generation-plan/{episode['plan_id']}/requests"
        initial, relay = client.get(url).json()["requests"]
        assert initial["status"] == "ready"
        assert relay["status"] == "waiting_dependency"
        assert relay["operation"] == "image_to_video"
        assert relay["images"][0]["role"] == "start_frame"
        assert not any(
            call[0] == "video" for call in app.state.fake_newapi.execute_calls
        )


def test_muse_relay_keeps_the_actor_sheet_across_reverse_angles(tmp_path):
    import base64

    from server.app.openmontage_runner import (
        _unit_request_inputs,
        preview_generation_unit_request,
    )

    for index, name in enumerate(("actor", "hall", "tail", "unrelated")):
        Image.new("RGB", (8, 8), (index * 50, 30, 10)).save(tmp_path / f"{name}.png")

    unit = {
        "id": "next",
        "revision": 1,
        "model_id": "muse-video-2.0",
        "operation": "image_to_video",
        "requested_duration_seconds": 8,
        "predecessor_unit_id": "prior",
        "profile": {"supports_start_frame": True, "verification_status": None},
    }
    shots = [{"id": "s3", "asset_ids": ["hall"]}, {"id": "s4"}]
    args = dict(
        project_dir=tmp_path,
        generation_unit=unit,
        source_shots=shots,
        compiled_prompt="切反打，南絮抱臂。",
        series_bible={"assets": [
            {"id": "hall", "kind": "scene", "reference_images": ["hall.png"]},
            {"id": "actor", "kind": "character", "label": "南絮",
             "shot_ids": ["s4"], "reference_images": ["actor.png"]},
            {"id": "unrelated", "kind": "character", "shot_ids": ["s5"],
             "reference_images": ["unrelated.png"]},
            {"id": "tail", "kind": "scene", "reference_images": ["tail.png"]},
        ]},
        project_aspect_ratio="9:16",
    )
    preview = preview_generation_unit_request(**args)
    assert preview["status"] == "waiting_dependency"
    assert [i["asset_id"] for i in preview["images"]] == [None, "actor", "hall"]
    assert "Image 2: character (南絮)" in preview["prompt"]
    assert "reverse angles" in preview["prompt"]
    shots[0]["continuity"] = {
        "mode": "carry", "inherit_previous_tail": True,
        "inherited_first_frame_asset_id": "tail",
        "first_frame": {"asset_id": "tail", "status": "ready", "source": "inherited"},
    }
    selector, dispatched = _unit_request_inputs(**args)
    assert dispatched == preview
    assert [base64.b64decode(x.split(",", 1)[1]) for x in selector["encoded_images"]] == [
        (tmp_path / f"{name}.png").read_bytes() for name in ("tail", "actor", "hall")
    ]

    unit["profile"].update(verification_status="verified", max_reference_images=1)
    blocked = preview_generation_unit_request(**args)
    assert blocked["status"] == "blocked"
    assert blocked["error"] == "reference_image_missing"
    unit["profile"]["verification_status"] = "unsupported"
    assert preview_generation_unit_request(**args)["status"] == "blocked"


def test_muse_sends_separate_face_and_costume_only_for_recognized_sheets(tmp_path):
    import base64
    import io

    from PIL import ImageDraw

    from server.app.character_planning import SHEET_RULE
    from server.app.openmontage_runner import _unit_request_inputs
    from server.app.projects.request_images import preview_images

    directory = tmp_path / "assets" / "images"
    directory.mkdir(parents=True)
    path = directory / "actor.png"
    sheet = Image.new("RGB", (900, 600), "lightgrey")
    draw = ImageDraw.Draw(sheet)
    for x in (120, 315, 492):
        draw.rectangle((x - 43, 28, x + 43, 561), "red")
        draw.rectangle((x - 15, 102, x + 15, 359), "white")
    for y, color in ((150, "blue"), (450, "green")):
        draw.ellipse((634, y - 120, 866, y + 120), color)
        draw.rectangle((735, y - 10, 765, y + 10), "black")
    sheet.save(path)
    actor = {
        "id": "actor", "label": "南絮", "kind": "character",
        "prompt": SHEET_RULE + "\n南絮，红衣", "reference_images": ["assets/images/actor.png"],
    }
    unit = {
        "id": "next", "revision": 1, "model_id": "muse-video-2.0",
        "operation": "reference_to_video", "requested_duration_seconds": 8,
        "predecessor_unit_id": None,
        "profile": {"supports_start_frame": True, "verification_status": "verified"},
    }
    args = dict(
        project_dir=tmp_path, generation_unit=unit,
        source_shots=[{"id": "s1", "asset_ids": ["actor"]}],
        compiled_prompt="南絮抱臂。", series_bible={"assets": [actor]},
        project_aspect_ratio="9:16",
    )
    summary = _unit_request_inputs(**args, preview=True)[1]
    selector, dispatched = _unit_request_inputs(**args)
    assert dispatched == summary
    assert [im["view"] for im in summary["images"]] == ["face", "full_body"]
    attachments = [base64.b64decode(x.split(",", 1)[1]) for x in selector["encoded_images"]]
    for data, row in zip(attachments, summary["images"], strict=True):
        assert hashlib.sha256(data).hexdigest() == row["sha256"]
    face, body = (Image.open(io.BytesIO(data)) for data in attachments)
    assert face.getpixel((150, 100)) == (0, 0, 255)
    assert body.getpixel((90, 300)) == (255, 0, 0)
    preview_images("pid", tmp_path, [actor], [summary])
    assert [row["label"] for row in summary["images"]] == ["南絮 · 正脸", "南絮 · 全身"]
    unit["profile"]["max_reference_images"] = 1
    limited = _unit_request_inputs(**args)[1]
    assert [im["view"] for im in limited["images"]] == ["face"]
    actor["prompt"] = "用户上传的定妆照"
    original = _unit_request_inputs(**args)[1]
    assert original["images"][0]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    actor["prompt"] = SHEET_RULE
    Image.new("RGB", (900, 600), "white").save(path)
    assert "view" not in _unit_request_inputs(**args)[1]["images"][0]
