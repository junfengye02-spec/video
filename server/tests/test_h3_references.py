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


def test_h3_per_call_fixed_15_retains_wire_model_and_carry_budget(tmp_path):
    import json
    import pytest
    from server.app.openmontage_runner import VideoModelInputError, prepare_video_generation_request
    from server.app.video_catalog import H3_PER_CALL_MODEL
    from server.app.video_model_profiles import OperationRule, VideoModelDurationConfiguration

    model = "MiniMax H3 30s 按次"
    assert H3_PER_CALL_MODEL == model
    cfg = VideoModelDurationConfiguration(
        provider="newapi", model_id=model, version=2, call_duration_seconds=15,
        operation_rules={"image_to_video": OperationRule(
            call_duration_seconds=15, verification_status="verified",
            supports_start_frame=True, max_reference_images=7,
        )},
    )
    profile = video_model_profile(model, "image_to_video", duration_configuration=cfg)
    assert profile.fixed_duration_seconds == 15 and profile.supports_start_frame
    args = _example(tmp_path, relay=True)
    args["generation_unit"].update(
        model_id=model, requested_duration_seconds=15, profile=profile.model_dump()
    )
    assets = args["series_bible"]["assets"]
    for i in range(3):
        aid = f"prop{i}"
        Image.new("RGB", (64, 64), (10, i, 90)).save(tmp_path / f"{aid}.png")
        assets.append(dict(id=aid, label=aid, kind="prop", shot_ids=["a"], reference_images=[aid+".png"]))
    preview = preview_generation_unit_request(**args)
    assert preview["status"] == "waiting_dependency"
    assert [v["role"] for v in preview["images"]] == ["start_frame", "character", "character"] + ["prop"] * 4
    assert preview["text_reference_ids"] == ["hall"] and "hall" in preview["prompt"]
    assert bind_episode_references([dict(id="u", shots=["a","b"])], [preview],
                                   args["source_shots"], assets, required=True) is None
    args["source_shots"][0]["continuity"] = {
        "mode": "carry", "inherit_previous_tail": True, "inherited_first_frame_asset_id": "prior",
        "first_frame": {"asset_id": "prior", "status": "ready", "source": "inherited"},
    }
    selector, request = _unit_request_inputs(**args)
    assert request == preview
    options = dict(model=model, size="720x1280", seconds=15, prompt=request["prompt"])
    payload = json.loads(prepare_video_generation_request(
        **options, images=selector["encoded_images"]).content)
    assert payload["model"] == model and payload["seconds"] == "15"
    assert len(payload["input_reference"]) == 7
    with pytest.raises(VideoModelInputError, match="7"):
        prepare_video_generation_request(**options, images=["test"] * 8)


def test_lumen_stitch_uses_16_second_units_with_same_scene_relay():
    from server.app.video_model_profiles import build_generation_plan, model_profiles
    from server.tests.test_script_pacing import shot

    model = "lumen-h3-30s-stitch"
    profiles = {p.operation: p for p in model_profiles([model])}
    assert set(profiles) == {"text_to_video", "image_to_video"}
    for p in profiles.values():
        assert p.duration_mode == "fixed" and p.fixed_duration_seconds == 16
        assert p.supports_multi_shot_prompt and p.max_reference_images == 9
        assert p.supports_start_frame == (p.operation == "image_to_video")
        assert not p.supports_end_frame
    shots = [shot(i, n) for i, n in enumerate([6, 10, 5, 11], 1)]
    plan = build_generation_plan(storyboard={"duration_policy": "director", "shots": shots}, model_id=model)
    assert plan.can_generate
    first, second = plan.generation_units
    assert first.requested_duration_seconds == second.requested_duration_seconds == 16
    assert first.shot_ids == ["s1", "s2"] and second.shot_ids == ["s3", "s4"]
    assert second.predecessor_unit_id == first.id
    from server.app.h3_prompt import build_h3_prompt
    prompt = build_h3_prompt(
        compiled_prompt="雨夜。\n---\n原文", generation_unit=first.model_dump(),
        source_shots=shots[:2], assets={}, image_rows=[],
    )
    left, right = prompt.split("\n---\n")
    assert "0至6秒" in left and "6至16秒" in right
    assert "<Picture" not in prompt


def test_lumen_stitch_keeps_exact_alias_and_orders_picture_tags(tmp_path):
    import json
    import pytest
    from server.app.openmontage_runner import VideoModelInputError, prepare_video_generation_request

    model = "lumen-h3-30s-stitch"
    args = _example(tmp_path, relay=True)
    args["generation_unit"].update(
        model_id=model, requested_duration_seconds=16,
        profile=video_model_profile(model, "image_to_video").model_dump(),
    )
    preview = preview_generation_unit_request(**args)
    assert preview["status"] == "waiting_dependency"
    assert [row["asset_id"] for row in preview["images"]][:3] == [None, "Lin", "Li"]
    first, second = preview["prompt"].split("\n---\n")
    assert "<Picture 2>为Lin" in first and "承接前段末帧" in second
    for i in range(1, len(preview["images"]) + 1):
        assert f"<Picture {i}>" in first and f"<Picture {i}>" in second
    args["source_shots"][0]["continuity"] = {
        "mode": "carry", "inherit_previous_tail": True, "inherited_first_frame_asset_id": "prior",
        "first_frame": {"asset_id": "prior", "status": "ready", "source": "inherited"},
    }
    selector, request = _unit_request_inputs(**args)
    assert request == preview
    opts = dict(model=model, size="720x1280", prompt=request["prompt"])
    raw = prepare_video_generation_request(**opts, seconds=16, images=selector["encoded_images"])
    body = json.loads(raw.content)
    assert raw.path == "/v1/videos" and body["model"] == model and body["seconds"] == "16"
    assert body["size"] == "720x1280" and body["aspect_ratio"] == "9:16"
    assert body["images"] == selector["encoded_images"]
    text_only = json.loads(prepare_video_generation_request(**opts, seconds=16).content)
    assert text_only["seconds"] == "16" and "images" not in text_only
    for invalid in (15, 16.5, 31):
        with pytest.raises(VideoModelInputError):
            prepare_video_generation_request(**opts, seconds=invalid)
    with pytest.raises(VideoModelInputError):
        prepare_video_generation_request(**opts, seconds=16, images=["x"] * 10)


def test_directed_h3_uses_actual_tail_and_subject_slots_and_unique_speech(tmp_path):
    args = _example(tmp_path, relay=True)
    first = args["source_shots"][0]
    first.update(
        recommended_duration_seconds=3,
        staging={"visible_characters": ["Lin", "Li"], "positions": {"Li": "画面右"},
                 "gaze": {"Lin": "Li"}, "props_out": {"信": "Lin左手"}},
        dialogue=[{"speaker": "Lin", "line_id": "2.1", "voice_kind": "onscreen",
                   "silent_characters": ["Li"], "text": "我来交信。", "source": "native",
                   "start_seconds": 0, "end_seconds": 2}],
    )
    preview = preview_generation_unit_request(**args)
    prompt = preview["prompt"]
    assert "<Subject 1> as <Picture 2>" in prompt and "<Subject 2> as <Picture 3>" in prompt
    assert "首帧严格承接<Picture 1>" in prompt and "Li听此句时闭嘴" in prompt
    assert "<d>[Chinese]我来交信。</d>" in prompt and prompt.count("我来交信。") == 1
    assert "Lin→Li" in prompt and "信→Lin左手" in prompt
    first["continuity"] = {"boundary": "cut_or_reverse"}
    args["generation_unit"]["operation"] = "text_to_video"
    preview = preview_generation_unit_request(**args)
    assert preview["status"] == "waiting_dependency"
    assert "独立起幅" in preview["prompt"] and "首帧严格承接" not in preview["prompt"]
    assert "<Subject 1> as <Picture 1>" in preview["prompt"]


def test_same_sheet_cannot_describe_two_people(tmp_path):
    args = _example(tmp_path)
    args["source_shots"][0]["staging"] = {"visible_characters": ["Lin","Li"]}
    (tmp_path / "Lin.png").write_bytes((tmp_path / "Li.png").read_bytes())
    preview = preview_generation_unit_request(**args)
    assert preview["error"] == "duplicate_character_reference"


def test_lumen_square_preview_matches_locked_tier_without_resizing_delivery(tmp_path):
    import json
    from server.app.openmontage_runner import VIDEO_OUTPUT_SIZES, prepare_video_generation_request

    args = _example(tmp_path)
    model = "lumen-h3-30s-stitch"
    args.update(project_aspect_ratio="1:1")
    args["generation_unit"].update(model_id=model, requested_duration_seconds=16)
    preview = preview_generation_unit_request(**args)
    assert preview["size"] == "720x720"
    for size in ("720x720", "1080x1080"):
        wire = prepare_video_generation_request(model=model, size=size, prompt="a\n---\nb", seconds=16)
        body = json.loads(wire.content)
        assert body["size"] == "720x720" and body["aspect_ratio"] == "1:1"
    assert VIDEO_OUTPUT_SIZES["1:1"] == (1080, 1080)
