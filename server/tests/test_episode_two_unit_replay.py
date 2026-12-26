"""Exercise the ordinary episode worker, publication and renderer with a local fake gateway."""

import base64
import hashlib
import io
import json
import subprocess
import time
from dataclasses import replace
from itertools import count

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from server.tests import test_api
from server.tests.test_episode_runs import payload
from server.tests.test_generation_units import _v2_app
from tools.base_tool import resolve_command_path


def _storyboard():
    sample = test_api._fake_storyboard_result()
    sample["series_bible"]["characters"] = sample["series_bible"]["characters"][:1]
    shots = sample["storyboard"]["shots"][:3]
    for i, (shot, duration) in enumerate(zip(shots, (1.75, 1.75, 4), strict=True)):
        shot.update(
            scene_id="platform",
            source_paragraphs=[1],
            recommended_duration_seconds=duration,
            duration_range_seconds=[duration, duration],
            can_merge_with_next=i == 0,
            must_complete_action=False,
            must_preserve_emotion=False,
            continuity={
                "mode": "carry" if i else "cut",
                "inherit_previous_tail": bool(i),
            },
            characters=["c1"],
            location="platform",
            props=[],
            prompt=("Lin in a red coat arrives.", "Lin raises a hand.", "Lin waves.")[
                i
            ],
        )
    sample["storyboard"]["shots"] = shots
    return sample


def _fake_media(monkeypatch, provider, ffmpeg):
    submit = provider.execute_quoted
    videos = {}
    shades = count(10, 40)

    def execute(kind, token_alias, request, quote_id):
        result = submit(kind, token_alias, request, quote_id)
        if kind == "video":
            videos[result.reference_id] = json.loads(request.content)
        if kind == "image":
            # Return different bytes for each asset so a misplaced scene reference fails.
            content = result.response.json()
            for item in content["data"]:
                buffer = io.BytesIO()
                Image.new("RGB", (32, 32), (50, 70, next(shades))).save(buffer, "PNG")
                item["b64_json"] = base64.b64encode(buffer.getvalue()).decode()
            result = replace(
                result,
                response=httpx.Response(
                    200,
                    headers={"X-Oneapi-Request-Id": result.reference_id},
                    json=content,
                ),
            )
        return result

    def download(
        token_alias, task_id, destination, *, fallback_url=None, progress_callback=None
    ):
        # The first 4s source is red, then green just before the 3.5s cut,
        # with magenta padding. Only the provider's source files are synthesized.
        first = task_id == next(iter(videos))
        color = "red" if first else "blue"
        filters = (
            (
                "drawbox=color=lime:t=fill:enable='gte(t,3)',"
                "drawbox=color=magenta:t=fill:enable='gte(t,3.5)'"
            )
            if first
            else "null"
        )
        subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c={color}:s=180x320:r=24:d={videos[task_id]['seconds']}",
                "-vf",
                filters,
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-f",
                "mp4",
                str(destination),
            ],
            check=True,
            timeout=20,
        )
        if progress_callback:
            progress_callback()
        return destination.stat().st_size

    monkeypatch.setattr(provider, "execute_quoted", execute)
    monkeypatch.setattr(provider, "download_video_content", download)
    return videos


@pytest.mark.parametrize("model", ["muse-video-2.0", "MiniMax H3"])
def test_auto_episode_binds_relay_and_character_before_composing(tmp_path, monkeypatch, model):
    ffmpeg = resolve_command_path("ffmpeg")
    ffprobe = resolve_command_path("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("Requires local ffmpeg and ffprobe")
    app = _v2_app(tmp_path)
    board = _storyboard()
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: board)
    videos = _fake_media(monkeypatch, app.state.fake_newapi, ffmpeg)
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
                video_model=model,
            ),
        )
        assert start.status_code == 202, start.text
        url = "/api/episode-runs/" + start.json()["id"]
        deadline = time.monotonic() + 75
        while True:
            run = client.get(url).json()
            episode = run["episodes"][0]
            if (
                run["status"] != "running"
                or episode["error"]
                or time.monotonic() > deadline
            ):
                break
            time.sleep(0.15)
        assert run["status"] == "complete", json.dumps(episode, ensure_ascii=False)
        units = episode["units"]
        assert [u["shots"] for u in units] == [["s1", "s2"], ["s3"]]
        assert units[1]["predecessor"] == units[0]["id"]
        assert episode["timeline_seconds"] == 7.5
        assert episode["requested_seconds"] == 8
        assert [request["model"] for request in videos.values()] == [model] * 2
        pid = episode["project_id"]
        store = app.state.store
        root = store.project_dir(pid)
        execution = store.read_artifact(pid, "generation_execution.json")
        first = next(
            u for u in execution["generation_units"] if u["id"] == units[0]["id"]
        )
        tail = first["diagnostics"]["tail_frame"]
        assert tail["out_point_seconds"] == 3.5
        second = list(videos.values())[1]
        key = "input_reference" if model == "MiniMax H3" else "images"
        images = [base64.b64decode(img.split(",", 1)[1]) for img in second[key]]
        assert hashlib.sha256(images[0]).hexdigest() == tail["frame_sha256"]
        with Image.open(io.BytesIO(images[0])) as frame:
            assert frame.convert("RGB").getpixel((0, 0))[1] > 220
        assets = {a["id"]: a for a in store.read_asset_library(pid)}
        character = next(
            a
            for a in assets.values()
            if a["kind"] == "character" and a["label"] == "Lin"
        )
        assert character["id"] in units[1]["reference_ids"]
        assert len(set(units[1]["reference_ids"])) >= 2
        expected = [
            (root / assets[aid]["reference_images"][0]).read_bytes()
            for aid in units[1]["reference_ids"]
        ]
        assert len(set(expected)) == len(expected)
        if model == "MiniMax H3":
            from server.app.h3_references import h3_image

            assert "首帧严格承接<Picture 1>" in second["prompt"]
            assert "<Subject 1> as <Picture 2>为Lin" in second["prompt"]
            assert "<Subject 1> as <Picture 1>" not in second["prompt"]
            assert "GENERATION UNIT CONTRACT" not in second["prompt"]
            assert "images" not in second and second["seconds"] == "4"
            expected = [
                h3_image(data, "image/png", assets[aid]["kind"])[0]
                for aid, data in zip(units[1]["reference_ids"], expected, strict=True)
            ]
        assert images[1:] == expected
        project = client.get(f"/api/projects/{pid}").json()
        assert project["render_report"]["outputs"][0]["shot_ids"] == ["s1", "s2", "s3"]
        assert project["final_path"]
        final = root / project["final_path"]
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
        for moment, channel in ((1, 0), (3.25, 1), (3.6, 2), (7, 2)):
            pixel = subprocess.check_output(
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-ss",
                    str(moment),
                    "-i",
                    str(final),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=1:1",
                    "-pix_fmt",
                    "rgb24",
                    "-f",
                    "rawvideo",
                    "-",
                ],
                timeout=10,
            )
            assert pixel[channel] > 220 and sum(pixel) - pixel[channel] < 40
