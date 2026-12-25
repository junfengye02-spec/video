"""H3 previews and outgoing requests use identical sheets and image ordering."""

import base64
import hashlib
import io

from PIL import Image

from server.app.openmontage_runner import (
    _unit_request_inputs,
    preview_generation_unit_request,
)
from server.app.projects.request_images import bind_episode_references
from server.app.video_model_profiles import video_model_profile


def _example(root, *, relay=False):
    assets = []
    for i, (key, role) in enumerate([
        ("hall", "scene"), ("letter", "prop"), ("Lin", "character"),
        ("Li", "character"), ("prior", "scene"), ("other", "character"),
    ]):
        name = f"{key}.png"
        Image.new("RGB", (1536, 1024), (20 * i, 80, 40)).save(root / name)
        assets.append({
            "id": key, "kind": role, "reference_images": [name], "label": key,
            "shot_ids": ["b"] if key == "Li" else [],
        })
    shots = [
        {"id": "a", "asset_ids": ["hall", "letter", "Lin"], "prompt": "Lin turns."},
        {"id": "b", "prompt": "Li waves."},
    ]
    unit = {
        "id": "u", "revision": 1, "requested_duration_seconds": 8,
        "model_id": "MiniMax H3", "operation": "image_to_video" if relay else "text_to_video",
        "predecessor_unit_id": "pre" if relay else None,
    }
    return dict(
        generation_unit=unit, source_shots=shots, project_dir=root,
        series_bible={"assets": assets}, compiled_prompt="黄昏的大厅", project_aspect_ratio="9:16",
    )


def test_h3_preview_selects_whole_sheets_and_preserves_prop_in_text(tmp_path):
    args = _example(tmp_path)
    selector, result = _unit_request_inputs(**args)
    assert result == preview_generation_unit_request(**args)
    assert result["status"] == "ready"
    assert [row["asset_id"] for row in result["images"]] == ["Lin", "Li", "hall"]
    assert result["text_reference_ids"] == ["letter"]
    assert "letter" in result["prompt"] and "黄昏的大厅" in result["prompt"]
    for uri, row in zip(selector["encoded_images"], result["images"], strict=True):
        assert uri.startswith("data:image/jpeg;base64,")
        raw = base64.b64decode(uri.split(",")[1])
        assert hashlib.sha256(raw).hexdigest() == row["sha256"]
        assert Image.open(io.BytesIO(raw)).size == (1536, 1024)
    units = [{"id": "u", "shots": ["a", "b"]}]
    assets = args["series_bible"]["assets"]
    assert not bind_episode_references(units, [result], args["source_shots"], assets, required=True)
    assets[1]["required"] = True
    assert bind_episode_references(units, [result], args["source_shots"], assets, required=True)
    updated = preview_generation_unit_request(**args)
    assert [row["asset_id"] for row in updated["images"]] == ["Lin", "Li", "letter"]


def test_h3_relay_reserves_tail_then_both_actors_even_with_reverse_links(tmp_path):
    args = _example(tmp_path, relay=True)
    preview = preview_generation_unit_request(**args)
    assert preview["status"] == "waiting_dependency"
    assert [row["asset_id"] for row in preview["images"]] == [None, "Lin", "Li"]
    assert "图1" in preview["prompt"] and "图2为Lin" in preview["prompt"]
    args["source_shots"][0]["continuity"] = {
        "mode": "carry", "inherit_previous_tail": True,
        "inherited_first_frame_asset_id": "prior",
        "first_frame": {"asset_id": "prior", "status": "ready", "source": "inherited"},
    }
    selector, dispatched = _unit_request_inputs(**args)
    assert dispatched == preview
    assert base64.b64decode(selector["encoded_images"][0].split(",")[1]) == (
        tmp_path / "prior.png"
    ).read_bytes()
    args["generation_unit"]["profile"] = dict(
        verification_status="verified", supports_start_frame=True, max_reference_images=2
    )
    assert preview_generation_unit_request(**args)["error"] == "reference_image_missing"


def test_h3_profile_is_scoped_to_the_variable_duration_model():
    h3 = video_model_profile("MiniMax H3", "image_to_video")
    assert (h3.min_duration_seconds, h3.max_duration_seconds, h3.step_duration_seconds) == (4, 15, 1)
    assert h3.supports_start_frame and not h3.supports_end_frame
    for other in ("MiniMax H3 30s 按次", "Minimax-H3-768p-933-10s", "Minimax-H3-768p-933-15s"):
        assert not video_model_profile(other, "image_to_video").supports_start_frame


def test_more_than_three_character_looks_keep_priority_until_provider_limit(tmp_path):
    args = _example(tmp_path)
    assets = args["series_bible"]["assets"]
    for i in range(8):
        name = f"guest{i}"
        Image.new("RGB", (32, 32), (i, 20, 90)).save(tmp_path / f"{name}.png")
        assets.append({"id": name, "label": name, "kind": "character",
                       "shot_ids": ["b"], "reference_images": [f"{name}.png"]})
    blocked = preview_generation_unit_request(**args)
    assert blocked["error"] == "reference_image_missing"
    assets.pop()
    preview = preview_generation_unit_request(**args)
    assert preview["status"] == "ready"
    assert len(preview["images"]) == 9
    assert all(row["role"] == "character" for row in preview["images"])
