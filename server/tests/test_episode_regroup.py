from fastapi.testclient import TestClient

from server.tests import test_api
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_units import _v2_app
from server.app.video_model_profiles import DurationOptions
from server.app.video_model_settings.service import VideoModelDurationService


def test_approved_regroup_requires_fresh_plan_and_cannot_spend(tmp_path, monkeypatch):
    app = _v2_app(tmp_path)
    db = app.state.test_db
    rule = dict(
        call_duration_seconds=10,
        verification_status="verified",
        max_narrative_beats_per_unit=3,
        supports_multi_shot_prompt=True,
        max_reference_images=8,
        duration_mode="flexible",
        min_duration_seconds=4,
        max_duration_seconds=10,
        step_duration_seconds=1,
    )
    VideoModelDurationService(db).update(
        provider="newapi",
        model_id="manual-video",
        call_duration_seconds=10,
        options=DurationOptions(
            operation_rules={
                "text_to_video": rule,
                "image_to_video": dict(**rule, supports_start_frame=True),
            }
        ),
        expected_version=0,
        updated_by=test_api.TEST_USER.id,
        reason="regroup fixture",
    )
    db.commit()
    sample = test_api._fake_storyboard_result()
    shots = sample["storyboard"]["shots"][:2]
    sample["storyboard"]["shots"] = shots
    for shot in shots:
        shot.update(
            scene_id="room",
            recommended_duration_seconds=4,
            source_paragraphs=[1],
            can_merge_with_next=True,
            can_end_unit=True,
            duration_range_seconds=[4, 4],
            must_complete_action=False,
            must_preserve_emotion=False,
            continuity={"mode": "cut", "inherit_previous_tail": False},
        )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs",
            json=payload(
                video_model="manual-video",
                auto=True,
                review_requests=True,
                references=False,
            ),
        )
        run_id = start.json()["id"]
        first = wait_run(client, run_id, {"requests", "attention"})
        assert first["status"] == "requests", first
        episode = first["episodes"][0]
        calls = len(app.state.fake_newapi.execute_calls)
        root = "/api/episode-runs/" + run_id
        path = root + "/episodes/0/regroup"
        merged = client.post(
            path,
            json={"plan_id": episode["plan_id"], "force_merge_after": [shots[0]["id"]]},
        )
        assert merged.status_code == 200, merged.text
        episode = merged.json()["episodes"][0]
        assert len(episode["units"]) == 1
        form = {"plan_id": episode["plan_id"], "force_cut_after": [shots[0]["id"]]}
        split = client.post(path, json=form)
        assert split.status_code == 200, split.text
        edited = split.json()["episodes"][0]
        assert len(edited["units"]) == 2 and edited["stage"] == "requests"
        assert edited["units"][1]["predecessor"] == edited["units"][0]["id"]
        assert client.post(path, json=form).status_code == 409
        conflict = dict(
            form, plan_id=edited["plan_id"], force_merge_after=form["force_cut_after"]
        )
        assert client.post(path, json=conflict).status_code == 409
        assert client.get(root).json()["episodes"][0]["plan_id"] == edited["plan_id"]
        merge = client.post(
            path,
            json={
                "plan_id": edited["plan_id"],
                "force_merge_after": form["force_cut_after"],
            },
        )
        assert merge.status_code == 200, merge.text
        assert len(merge.json()["episodes"][0]["units"]) == 1
        assert len(app.state.fake_newapi.execute_calls) == calls
        assert (
            client.post(root + "/confirm", json=[edited["plan_id"]]).status_code == 409
        )
        assert client.post(root + "/confirm").status_code == 409
        assert (
            client.post(
                root + "/confirm", json=[merge.json()["episodes"][0]["plan_id"]]
            ).status_code
            == 200
        )
        assert client.post(path, json=form).status_code == 409
