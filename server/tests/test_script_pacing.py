"""Offline director and unit planning checks. No media jobs."""

import json
from copy import deepcopy

import pytest

from server.app.consistency import review_board_script
from server.app.generation_units.prompt import compile_generation_unit_prompt
from server.app.script_pacing import (
    pacing_guide,
    prepare_first_pass,
    spoken_count,
    unit_timing_issues,
)
from server.app.script_preparation import director_context
from server.app.storyboard_generator import (
    _parse_billed_storyboard_response,
    prepare_storyboard_request,
)
from server.app.video_model_profiles import build_generation_plan


def context(policy="director"):
    return director_context(
        {},
        {
            "style": "",
            "duration_policy": policy,
            "duration_seconds": None if policy == "director" else 30,
        },
        0,
        None,
        max_unit_seconds=15,
    )


def shot(i, seconds, speech="", **extra):
    return dict(
        id=f"s{i}",
        index=i,
        scene_id="room",
        prompt="望向窗外，切对方反应。",
        source_paragraphs=[i],
        recommended_duration_seconds=seconds,
        duration_range_seconds=[seconds, seconds],
        can_merge_with_next=True,
        continuity={"mode": "carry", "inherit_previous_tail": True},
        dialogue=[
            {
                "speaker": "甲",
                "text": speech,
                "source": "native",
                "start_seconds": 0,
                "end_seconds": seconds,
            }
        ]
        if speech
        else [],
        **extra,
    )


def test_direction_and_duration_hints_are_sent_once():
    script = (
        "甲（语速平缓）：现在我们可以回家了吗？\n乙（急促）：现在我们可以回家了吗？"
    )
    windows = pacing_guide(script, None)
    assert windows[0][4] > windows[1][4] and windows[0][2] == 10
    options = context()
    req = prepare_storyboard_request(
        title="夜",
        prompt=script,
        model="director",
        script_ratio="9:16",
        shared_bible=options,
    )
    assert req.path == "/v1/chat/completions"
    system, user = json.loads(req.content)["messages"]
    assert "无默认镜数限制" in system["content"]
    assert (
        '"max_unit_seconds": 15' in user["content"]
        and '"speech_windows"' in user["content"]
    )
    assert "speech_windows" not in options


def test_preserves_original_speech_and_splits_only_at_punctuation():
    first = "他终于赶上了最后一班车。" * 3
    whole = first + "我们下个星期一起回家吧。" * 4
    script = "甲：" + whole
    scene = [shot(1, 15, first)]
    payload = json.dumps({"storyboard": {"shots": scene}}, ensure_ascii=False)
    result = _parse_billed_storyboard_response(
        json.dumps({"choices": [{"message": {"content": payload}}]}).encode(),
        title="静夜",
        project_type="single_video",
        script=script,
        narrative_beats=None,
        shared_bible=context(),
    )
    board = result["storyboard"]
    assert board["pacing_version"] == 1 and not review_board_script(script, board)
    shots = board["shots"]
    assert len(shots) == 2 and shots[0]["dialogue"][0]["text"].endswith("。")
    assert "".join(s["dialogue"][0]["text"] for s in shots) == whole
    assert all(0 < s["recommended_duration_seconds"] <= 15 for s in shots)
    assert all(s["history"][0]["dialogue"] == s["dialogue"] for s in shots)


def test_safe_retiming_keeps_the_original_words_and_preserves_gaps():
    long = "请你明天一早收拾好东西赶紧回家吧。"
    s = shot(1, 4, long)
    s["dialogue"][0].update(start_seconds=1, end_seconds=2)
    script = "甲：" + long
    (corrected,) = prepare_first_pass([s], script, context())
    line = corrected["dialogue"][0]
    assert line["text"] == long and line["start_seconds"] == 1
    assert 4 < spoken_count(long) / (line["end_seconds"] - 1) < 4.5
    assert corrected["recommended_duration_seconds"] - line[
        "end_seconds"
    ] == pytest.approx(2)


@pytest.mark.parametrize(
    "settings",
    [
        {"locked": True},
        {"measured_dialogue_seconds": 15},
        {"must_complete_action": True},
        {"must_preserve_emotion": True},
    ],
)
def test_preserves_protected_material_and_does_not_invent_breaks(settings):
    text = "风雨欲来。" * 16
    s = shot(1, 16, text, **settings)
    assert prepare_first_pass([deepcopy(s)], "甲：" + text, context()) == [s]
    assert unit_timing_issues([s], 15)[0]["code"] == "unit_duration"


def test_no_rewrite_of_ambiguous_or_strict_sources():
    text = "清晨早一点出发。"
    s = shot(1, 2, text)
    for policy in ("target", "strict"):
        assert prepare_first_pass(
            [deepcopy(s)], "甲：" + text + "快回家。", context(policy)
        ) == [s]
    assert prepare_first_pass([deepcopy(s)], "乙：" + text + "快回家。", context()) == [
        s
    ]
    long = shot(1, 16, "风" * 64)
    assert prepare_first_pass([deepcopy(long)], "甲：" + "风" * 64, context()) == [long]
    assert unit_timing_issues([shot(1, 10, can_end_unit=False), shot(2, 8)], 15)


def test_muse_packs_six_quick_shots_and_times_the_last_line_without_resetting_action():
    shots = [shot(i, 2) for i in range(1, 6)] + [shot(6, 2, "快走！")]
    board = {"duration_policy": "director", "shots": shots}
    plan = build_generation_plan(storyboard=board, model_id="muse-video-2.0")
    assert plan.can_generate
    (unit,) = plan.generation_units
    assert len(unit.shot_ids) == 6 and unit.requested_duration_seconds == 12
    text = compile_generation_unit_prompt(unit, shots)
    assert "10–12s" in text and "without a camera cut" not in text
    assert text.count("快走！") == 1 and "change of angle" in text


def test_director_uses_fixed_profile_even_when_model_name_says_30s():
    from server.app.video_catalog import H3_PER_CALL_MODEL
    from server.app.video_model_profiles import OperationRule, VideoModelDurationConfiguration, video_model_profile

    model = H3_PER_CALL_MODEL
    cfg = VideoModelDurationConfiguration(
        provider="newapi", model_id=model, version=2, call_duration_seconds=15,
        operation_rules={"image_to_video": OperationRule(
            call_duration_seconds=15, verification_status="verified",
            supports_start_frame=True, max_reference_images=7,
        )},
    )
    profiles = [video_model_profile(model, op, duration_configuration=cfg)
                for op in ("text_to_video", "image_to_video")]
    shared = director_context({}, dict(style="", duration_policy="director", duration_seconds=None,
                                       video_model=model), 0, None, 15, profiles=profiles)
    req = prepare_storyboard_request(title="夜", prompt="人物走进房间。", model="director",
                                     script_ratio="9:16", shared_bible=shared)
    system, user = json.loads(req.content)["messages"]
    assert "忽略模型名中的秒数" in system["content"]
    assert model in user["content"] and '"fixed_duration_seconds": 15' in user["content"]
    assert '"max_reference_images": 7' in user["content"] and '"supports_start_frame": true' in user["content"]
