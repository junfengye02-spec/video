import base64
import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app.assets.models import MediaAsset
from server.app.generation_units.models import VideoGenerationUnit
from server.app.rendering.probe import probe_media
from server.app.video_model_profiles import DurationOptions
from server.app.video_model_settings.service import VideoModelDurationService
from server.tests import test_api
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_units import _v2_app
from tools.base_tool import resolve_command_path


def test_automatic_episode_renders_adopted_ranges_and_reuses_original_tasks(
    tmp_path, monkeypatch
):
    ffmpeg = resolve_command_path("ffmpeg")
    if not ffmpeg or not resolve_command_path("ffprobe"):
        pytest.skip("Requires ffmpeg and ffprobe")
    source = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=180x320:r=24:d=10",
            "-vf",
            "drawbox=color=red:t=fill:enable='gte(t,4)'",
            "-c:v",
            "libx264",
            "-an",
            str(source),
        ],
        check=True,
        timeout=20,
    )

    def download(alias, task_id, destination, *, progress_callback=None, **kwargs):
        destination.write_bytes(source.read_bytes())
        if progress_callback:
            progress_callback()
        return source.stat().st_size

    app = _v2_app(tmp_path)
    monkeypatch.setattr(app.state.fake_newapi, "download_video_content", download)
    sample = test_api._fake_storyboard_result()
    shots = sample["storyboard"]["shots"][:2]
    sample["storyboard"]["shots"] = shots
    for index, shot in enumerate(shots):
        shot.update(
            scene_id=f"scene-{index}",
            recommended_duration_seconds=4,
            duration_range_seconds=[4, 4],
            source_paragraphs=[1],
            continuity={"mode": "cut", "inherit_previous_tail": False},
        )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)

    with TestClient(app) as client:
        request = payload(
            auto=True,
            references=False,
            duration_policy="strict",
            duration_seconds=8,
            episodes=[
                {"title": "夜车", "script": "雨夜的车站。"},
                {"title": "晨光", "script": "火车抵达。", "selected": False},
            ],
        )
        start = client.post("/api/episode-runs", json=request)
        assert start.status_code == 202, start.text
        run = wait_run(client, start.json()["id"], {"complete", "attention"})
        assert run["status"] == "complete", run
        episode, draft = run["episodes"]
        assert draft["stage"] == "draft"
        assert episode["timeline_seconds"] == 8
        assert episode["requested_seconds"] == 20
        assert all(not unit["predecessor"] for unit in episode["units"])
        pid = episode["project_id"]
        project = client.get(f"/api/projects/{pid}").json()
        final = app.state.store.project_dir(pid) / Path(project["final_path"])
        assert probe_media(final)["duration_seconds"] == pytest.approx(8, abs=0.05)
        # Each source turns red at four seconds. A global eight-second trim
        # would leave the first clip's red surplus in place of the second clip.
        pixel = subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                "6",
                "-i",
                str(final),
                "-frames:v",
                "1",
                "-vf",
                "scale=1:1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ],
            timeout=15,
        )
        assert pixel[2] > 200 and pixel[0] < 50
        assert 0 < run["spent_units"] <= run["budget_units"] and not run["held_units"]
        assert client.post("/api/episode-runs", json=request).json()["id"] == run["id"]
        assert (
            len(
                [
                    kind
                    for kind, _ in app.state.fake_newapi.execute_calls
                    if kind == "video"
                ]
            )
            == 2
        )

        store, db = app.state.store, app.state.test_db
        last = store.read_artifact(pid, "render_plan.json")["clips"][-1]
        unit = db.get(
            VideoGenerationUnit,
            (pid, last["generation_unit_id"], last["generation_unit_revision"]),
        )
        tail = unit.diagnostics_json["tail_frame"]
        assert tail["out_point_seconds"] == 4
        frame = store.project_dir(pid) / tail["path"]
        original = frame.read_bytes()
        route = (
            f"/api/episode-runs/{run['id']}/episodes/1/start?inherit_previous_tail=true"
        )

        assert client.post(route).status_code == 409  # Unverified start frame mode.
        VideoModelDurationService(db).update(
            provider="newapi",
            model_id=request["video_model"],
            call_duration_seconds=10,
            options=DurationOptions(
                operation_rules={
                    "image_to_video": {
                        "call_duration_seconds": 10,
                        "verification_status": "verified",
                        "supports_start_frame": True,
                        "max_reference_images": 8,
                    },
                }
            ),
            expected_version=1,
            updated_by=test_api.TEST_USER.id,
            reason="relay fixture",
        )
        db.commit()
        for path in (frame, store.project_dir(pid) / unit.output_path):
            data = path.read_bytes()
            path.write_bytes(b"corrupt")
            try:
                assert client.post(route).status_code == 409
            finally:
                path.write_bytes(data)
        asset = db.get(MediaAsset, tail["asset_id"])
        owner = asset.owner_user_id
        asset.owner_user_id = "f" * 32
        db.commit()
        assert client.post(route).status_code == 409
        asset.owner_user_id = owner
        db.commit()
        requests = []
        execute = app.state.fake_newapi.execute_quoted

        def capture(kind, token_alias, request, quote_id):
            if kind == "video":
                requests.append(json.loads(request.content))
            return execute(kind, token_alias, request, quote_id)

        monkeypatch.setattr(app.state.fake_newapi, "execute_quoted", capture)
        again = client.post(route)
        assert again.status_code == 202, again.text
        assert again.json()["episodes"][1]["previous_tail_asset_id"] == tail["asset_id"]
        result = wait_run(client, run["id"], {"complete", "attention"})
        assert result["status"] == "complete", result
        second = result["episodes"][1]
        board = store.read_artifact(second["project_id"], "episode_storyboard.json")
        assert (
            board["shots"][0]["continuity"]["first_frame"]["asset_id"]
            == tail["asset_id"]
        )
        assert len(requests) == 2
        images = [r["images"][0] for r in requests if r.get("images")]
        assert len(images) == 1
        assert base64.b64decode(images[0].split(",", 1)[1]) == original
