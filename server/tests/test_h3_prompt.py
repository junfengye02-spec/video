from copy import deepcopy

from server.app.generation_units.prompt import compile_generation_unit_prompt
from server.app.h3_prompt import build_h3_prompt


def proposal():
    shots = [
        {
            "id": "s14",
            "prompt": "雨中，顾晴撑起伞。",
            "characters": ["c1"],
            "asset_ids": ["a"],
            "location": "石桥",
            "recommended_duration_seconds": 5.5,
        },
        {
            "id": "s15",
            "prompt": "反打，阿桥故作轻松地向她招手。",
            "characters": ["c2"],
            "asset_ids": ["b"],
            "props": ["牛皮袋"],
            "recommended_duration_seconds": 5.5,
            "dialogue": [
                {
                    "speaker": "阿桥",
                    "text": "我回来了。",
                    "start_seconds": 0.8,
                    "end_seconds": 3.1,
                }
            ],
        },
    ]
    assets = {
        "a": {
            "id": "a",
            "kind": "character",
            "label": "顾晴",
            "character_id": "c1",
            "prompt": "角色五视图参考：不要把这段排版发给视频",
        },
        "b": {"id": "b", "kind": "character", "label": "阿桥", "character_id": "c2"},
        "bridge": {"id": "bridge", "kind": "scene", "label": "石桥"},
        "mail": {"id": "mail", "kind": "prop", "label": "牛皮袋"},
    }
    bible = {
        "style_lock": "水墨横屏，无配乐。",
        "characters": [
            {"id": "c1", "name": "顾晴", "visual_lock": "短发，戴铜耳环。"},
            {"id": "c2", "name": "阿桥", "visual_lock": "灰色风衣。"},
        ],
        "assets": list(assets.values()),
    }
    unit = {
        "id": "unit-099",
        "source_shot_ids": ["s14", "s15"],
        "requested_duration_seconds": 11,
        "prompt_segments": [
            {
                "id": "segment-" + s["id"],
                "prompt": s["prompt"],
                "source_shot_id": s["id"],
                "start_state": "Established state before " + s["id"],
                "transition": "cut",
            }
            for s in shots
        ],
    }
    images = [
        {"image_index": i, "role": assets[k]["kind"], "asset_id": k}
        for i, k in enumerate(["b", "a", "bridge", "mail"], 1)
    ]
    return {
        "compiled_prompt": compile_generation_unit_prompt(
            unit, shots, series_bible=bible
        ),
        "generation_unit": unit,
        "source_shots": shots,
        "image_rows": images,
        "assets": assets,
    }


def test_h3_orders_real_images_shots_and_absolute_dialogue():
    data = proposal()
    original = deepcopy(data)
    text = build_h3_prompt(**data)
    assert data == original
    for expected in (
        "图1为阿桥",
        "图2为顾晴",
        "图3为石桥",
        "图4为牛皮袋",
        "戴铜耳环",
        "同一人",
        "分屏",
        "水墨横屏",
        "无配乐",
        "6.3至8.6秒",
        "阿桥",
        "故作轻松",
    ):
        assert expected in text
    assert (
        text.index("0至5.5秒")
        < text.index("撑起伞")
        < text.index("5.5至11秒")
        < text.index("切")
        < text.index("招手")
    )
    assert text.count("我回来了。") == 1
    for item in (
        "Shared",
        "Established",
        "CONTRACT",
        "segment-",
        "unit-",
        "s14",
        "s15",
        "不要把这段",
        "c1",
        "c2",
    ):
        assert item not in text


def test_h3_first_frame_relay_custom_edits_and_trim():
    d = proposal()
    d["image_rows"] = [
        {"role": "start_frame", "image_index": 1, "asset_id": None},
        {"role": "character", "image_index": 2, "asset_id": "b"},
    ]
    d["generation_unit"].update(
        requested_duration_seconds=12, predecessor_unit_id="unit-42"
    )
    edit = "只用纸片剪影表现雨丝。" * 120 + "最后伞落在石阶。"
    d["compiled_prompt"] = (
        compile_generation_unit_prompt(d["generation_unit"], d["source_shots"])
        + "\n"
        + edit
    )
    text = build_h3_prompt(**d)
    assert "首帧" in text and "承接图1" in text and "图2为阿桥" in text
    assert "图3" not in text and "11至12秒" in text
    assert edit in text and "unit-42" not in text


def test_h3_preserves_explicit_single_take_and_never_speaks_a_dub_track():
    d = proposal()
    d["image_rows"] = []
    d["generation_unit"]["prompt_segments"][1].update(
        transition="continuous",
        action_progress="压低肩膀",
        end_state="闭眼",
        continuity_requirements=["伞面保持朝东"],
    )
    d["source_shots"][1]["dialogue"][0]["source"] = "dub"
    d["compiled_prompt"] = "一镜到底，只听雨声。"
    text = build_h3_prompt(**d)
    assert "一镜到底，只听雨声。" in text
    assert "我回来了。" not in text and "配音" in text
    assert "图1" not in text and "切到" not in text
    for word in ("牛皮袋", "压低肩膀", "闭眼", "伞面保持朝东"):
        assert word in text


def test_user_edited_shot_direction_overrides_stale_copy_and_preserves_lens():
    d = proposal()
    first = d["source_shots"][0]
    first.update(
        prompt="顾晴摘下帽子，低声说：“你来啦。”",
        history=[{"source": "prompt_edit"}],
        shot_language={
            "shot_size": "close_up",
            "lens_mm": 85,
            "camera_movement": "dolly_in",
        },
        dialogue=[{"speaker": "c1", "text": "你来啦。"}],
    )
    text = build_h3_prompt(**d)
    assert first["prompt"] in text and "撑起伞" not in text
    assert text.count("你来啦。") == 1
    assert "85mm" in text and "特写" in text and "推近" in text


def test_legacy_single_shot_minimal_no_images_or_duration_metadata():
    text = build_h3_prompt(
        compiled_prompt="雨中独白",
        generation_unit={"requested_duration_seconds": 8},
        source_shots=[
            {
                "id": "s4",
                "prompt": "雨中独白",
                "dialogue": [
                    {"speaker": "旁白", "text": "初夏。", "direction": "轻声"}
                ],
            }
        ],
        image_rows=[],
        assets={},
    )
    assert (
        "0至8秒" in text
        and "旁白" in text
        and "轻声" in text
        and text.count("初夏。") == 1
    )
    assert "图1" not in text
