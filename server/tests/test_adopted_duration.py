from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.app import main
from server.app.rendering import (
    compile_legacy_edit_timeline,
    compile_render_plan_from_timeline,
)
from server.tests import test_api
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_unit_timeline import _probe, _unit_inputs
from server.tests.test_generation_units import _project, _v2_app


@pytest.mark.parametrize(
    "total,status",
    [(30, "requests"), (33, "requests"), (33.1, "attention"), (29, "attention")],
)
def test_auto_target_compares_adopted_seconds_not_the_four_paid_calls(
    tmp_path, monkeypatch, total, status
):
    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    for i, shot in enumerate(sample["storyboard"]["shots"]):
        seconds = total / 4
        shot.update(
            scene_id=f"scene-{i}",
            recommended_duration_seconds=seconds,
            duration_range_seconds=[seconds, seconds],
            source_paragraphs=[1],
        )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs",
            json=payload(
                auto=True,
                review_requests=True,
                references=False,
                duration_policy="target",
                duration_seconds=30,
            ),
        )
        assert start.status_code == 202, start.text
        result = wait_run(client, start.json()["id"], {"attention", "requests"})
        row = result["episodes"][0]
        assert row["requested_seconds"] == 40
        assert row["timeline_seconds"] == total
        assert result["status"] == status, row
        if status == "attention":
            assert "确认" in row["error"] and f"{abs(total - 30):g} 秒" in row["error"]
        assert not any(
            call[0] == "video" for call in app.state.fake_newapi.execute_calls
        )


def test_director_ignores_an_old_brief_target_but_legacy_projects_use_it(
    tmp_path, monkeypatch
):
    app = _v2_app(tmp_path)
    with TestClient(app) as client:
        pid, board = _project(app, client)
        store = app.state.store
        workflow = store.read_artifact(pid, "creative_workflow.json")
        workflow["brief"] = {"duration_seconds": 30}
        workflow["duration_policy"] = "director"
        board["duration_policy"] = "director"
        store.write_artifact(pid, "creative_workflow.json", workflow)
        store.write_artifact(pid, "episode_storyboard.json", board)
        preview = client.post(
            f"/api/projects/{pid}/generation-plan/preview",
            json={
                "shot_ids": [s["id"] for s in board["shots"]],
                "video_model": "omni_flash-10s",
            },
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()["target_duration_seconds"] is None
        assert main._creative_target_duration({"brief": workflow["brief"]}) == 30
        assert (
            main._production_output_spec(workflow, board, None)[
                "target_duration_seconds"
            ]
            is None
        )


def test_snapshot_uses_adopted_length_and_falls_back_for_legacy_units(
    tmp_path, monkeypatch
):
    app = _v2_app(tmp_path)
    with TestClient(app) as client:
        pid, board = _project(app, client)
        active = [
            SimpleNamespace(
                id=f"u{i}", source_duration_seconds=15, timeline_duration_seconds=d
            )
            for i, d in enumerate([4, 11, None])
        ]
        monkeypatch.setattr(
            main,
            "_generation_unit_render_state",
            lambda **kwargs: {
                "active_units": active,
                "covered_shot_ids": [s["id"] for s in board["shots"]],
                "blockers": [],
            },
        )
        response = client.get(f"/api/projects/{pid}")
        assert response.status_code == 200, response.text
        assert response.json()["production"]["output"]["duration_seconds"] == 30


@pytest.mark.parametrize(
    "first,fps", [(4.02, 30), (4.01, 30), (4.025, 24), (4.015, 24)]
)
def test_strict_fractional_cuts_use_cumulative_frame_boundaries(
    tmp_path, monkeypatch, first, fps
):
    board, manifest, edits = _unit_inputs(tmp_path)
    board["duration_policy"] = "strict"
    for asset, seconds in zip(
        manifest["assets"], [first, first, 30 - 2 * first], strict=True
    ):
        asset["metadata"]["timeline_duration_seconds"] = seconds

    def probe(path):
        return {**_probe(path), "duration_seconds": 25, "fps": 30}

    timeline = compile_legacy_edit_timeline(
        project_id="strict",
        project_dir=tmp_path,
        storyboard=board,
        asset_manifest=manifest,
        edit_decisions=edits,
        output={"width": 720, "height": 1280, "fps": fps},
        media_probe=probe,
    )
    primary = next(t for t in timeline.tracks if t.role == "primary")
    assert [item.type for item in primary.items] == ["clip"] * 3
    assert timeline.total_duration().value == 30 * fps
    monkeypatch.setattr("server.app.rendering.timeline_compiler.probe_media", probe)
    plan = compile_render_plan_from_timeline(timeline=timeline, project_dir=tmp_path)
    assert plan.total_duration_seconds == 30
    assert all(clip.playback_rate == 1 for clip in plan.clips)
