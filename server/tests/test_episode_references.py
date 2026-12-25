import base64
import json
import time

from fastapi.testclient import TestClient

from server.app.projects.request_images import bind_episode_references
from server.tests import test_api
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_units import _v2_app


def test_missing_attachment_is_not_silently_replaced_with_text_or_relay():
    shots = [{"id": "a", "asset_ids": ["actor"]}, {"id": "b"}]
    assets = [
        {"id": "actor", "label": "林岚"},
        {"id": "prop", "label": "铁盒", "shot_ids": ["b"]},
    ]
    units = [{"id": "u", "shots": ["a", "b"]}]
    requests = [
        {
            "unit_id": "u",
            "operation": "image_to_video",
            "images": [
                {"asset_id": None, "role": "start_frame"},
                {"asset_id": "actor", "sha256": "a"},
            ],
        }
    ]
    problem = bind_episode_references(units, requests, shots, assets, required=True)
    assert "铁盒" in problem
    assert units[0]["reference_ids"] == ["actor"]
    assert (
        bind_episode_references(units, requests, shots, assets, required=False) is None
    )
    requests[0]["images"].append({"asset_id": "prop", "sha256": "b"})
    assert (
        bind_episode_references(units, requests, shots, assets, required=True) is None
    )
    assets[0]["status"] = "stale"
    assert "林岚" in bind_episode_references(
        units, requests, shots, assets, required=True
    )


def test_asset_images_are_built_before_video_and_bound_per_unit(tmp_path, monkeypatch):
    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    shot = sample["storyboard"]["shots"][0]
    sample["storyboard"]["shots"] = [shot]
    shot.update(
        scene_id="alley",
        source_paragraphs=[1],
        recommended_duration_seconds=4,
        duration_range_seconds=[4, 4],
    )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    original = app.state.fake_newapi.execute_quoted
    requests = []

    def capture(kind, token_alias, request, quote_id):
        if kind == "video":
            requests.append(json.loads(request.content))
        return original(kind, token_alias, request, quote_id)

    monkeypatch.setattr(app.state.fake_newapi, "execute_quoted", capture)
    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs", json=payload(auto=True, review_requests=True)
        )
        run_id = start.json()["id"]
        result = wait_run(client, run_id, {"requests", "attention"})
        episode = result["episodes"][0]
        assert result["status"] == "requests", episode
        assert not requests
        pid = episode["project_id"]
        store = app.state.store
        assets = {a["id"]: a for a in store.read_asset_library(pid)}
        unit = episode["units"][0]
        assert unit["operation"] == "reference_to_video"
        assert set(unit["reference_ids"]) == {
            "character-c1",
            "scene-rainy-alley",
            "prop-envelope",
        }
        expected = [
            (store.project_dir(pid) / assets[key]["reference_images"][0]).read_bytes()
            for key in unit["reference_ids"]
        ]
        assert (
            client.post(
                f"/api/episode-runs/{run_id}/confirm", json=[episode["plan_id"]]
            ).status_code
            == 200
        )
        for _ in range(100):
            if requests:
                break
            time.sleep(0.1)
        assert len(requests) == 1
        assert [
            base64.b64decode(image.split(",", 1)[1]) for image in requests[0]["images"]
        ] == expected


def test_auto_reference_flow_cannot_fall_back_to_an_empty_text_request():
    units = [{"id": "u", "shots": ["s"]}]
    requests = [{"unit_id": "u", "operation": "text_to_video", "images": []}]
    shots = [{"id": "s"}]
    assert "未绑定" in bind_episode_references(units, requests, shots, [], required=True)
    assert bind_episode_references(units, requests, shots, [], required=False) is None
