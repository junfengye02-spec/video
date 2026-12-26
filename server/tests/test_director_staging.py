"""Only local parsing, no transport, credentials, image or video jobs."""

import json

import pytest

from server.app.director_staging import script_lines
from server.app.lianjing.versions import using_templates
from server.app.storyboard_generator import (
    _parse_billed_storyboard_response,
    _parse_json_object,
    prepare_storyboard_request,
)

CONTEXT = {"source_guide": True, "pacing_version": 1, "duration_policy": "director", "max_unit_seconds": 16}


def _shot(paragraph, *lines, **fields):
    return {
        "scene_id": "studio", "round_id": "r1", "prompt": "隔桌对话。",
        "characters": ["su", "wang"], "source_paragraphs": [paragraph],
        "recommended_duration_seconds": 4, "duration_range_seconds": [3, 5],
        "dialogue": [{"line_id": line, "start_seconds": i, "end_seconds": i + 1}
                     if isinstance(line, str) else line for i, line in enumerate(lines)],
        **fields,
    }


def _parse(script, *shots, context=CONTEXT):
    body = {
        "series_bible": {"characters": [{"id": "su", "name": "苏念"}, {"id": "wang", "name": "王老板"}]},
        "storyboard": {"shots": shots},
    }
    envelope = {"choices": [{"message": {"content": json.dumps(body)}}]}
    return _parse_billed_storyboard_response(
        json.dumps(envelope).encode(), title="来信", project_type="single_video",
        script=script, shared_bible=context, narrative_beats=None,
    )["storyboard"]


def test_round_anchors_and_original_bound_dialogue_survive_history():
    board = _parse(
        "苏念：好。\n王老板：好。",
        _shot(1, dict(line_id="1.1", speaker="王老板", text="换一句。", start_seconds=0, end_seconds=1,
                      silent_characters=["苏念"]),
              staging=dict(positions={"su": "左", "wang": "右"}, gaze={"苏念": "王老板"},
                           props_out={"信封": "桌中央"}, start_state="苏念右手拿信", end_state="信封落桌",
                           opening_characters=["苏念"], file="untrusted.png")),
        _shot(2, "2.1", continuity={"mode": "carry", "boundary": "cut_or_reverse"}),
        _shot(2),
    )
    first, second, silent = board["shots"]
    assert first["round_id"] == second["round_id"] == "r1"
    assert first["staging"]["positions"] == {"苏念": "左", "王老板": "右"}
    assert first["staging"]["opening_characters"] == ["苏念"]
    assert first["staging"]["visible_characters"] == ["苏念", "王老板"]
    assert first["staging"]["props_out"] == {"信封": "桌中央"}
    assert "file" not in first["staging"]
    assert first["dialogue"][0]["speaker"] == "苏念"
    assert first["dialogue"][0]["text"] == "好。"
    assert first["dialogue"][0]["silent_characters"] == ["王老板"]
    assert second["dialogue"][0]["silent_characters"] == ["苏念"]
    assert second["staging"]["start_state"] == "信封落桌"
    assert second["staging"]["positions"] == first["staging"]["positions"]
    assert not second["continuity"]["inherit_previous_tail"]
    assert silent["staging"]["silent_characters"] == ["苏念", "王老板"]
    for shot in board["shots"]:
        assert shot["history"][0]["staging"] == shot["staging"]
        assert shot["history"][0]["dialogue"] == shot["dialogue"]


def test_sharing_line_across_listener_cutaway_keeps_order_and_original_speaker():
    board = _parse(
        "苏念：别走，请留下。",
        _shot(1, dict(line_id="1.1", text="别走，", start_seconds=0, end_seconds=1)),
        _shot(1, dict(line_id="1.1", text="请留下。", start_seconds=0, end_seconds=1), characters=["wang"]),
    )
    lines = [s["dialogue"][0] for s in board["shots"]]
    assert "".join(line["text"] for line in lines) == "别走，请留下。"
    assert lines[1]["speaker"] == "苏念" and lines[1]["voice_kind"] == "offscreen"
    assert lines[1]["source"] == "native" and lines[1]["silent_characters"] == ["王老板"]
    assert not board["review_issues"]


def test_narration_and_inner_monologue_do_not_move_lips():
    script = "旁白：后来。\n苏念（心声）：糟了。\n王老板（VO）：等等。"
    shots = _parse(script, *[_shot(i, f"{i}.1") for i in range(1, 4)])["shots"]
    lines = [s["dialogue"][0] for s in shots]
    assert [line["voice_kind"] for line in lines] == ["narration", "inner", "offscreen"]
    assert all(line["silent_characters"] == ["苏念", "王老板"] and line["source"] == "native" for line in lines)


def test_numbered_quotes_are_distinct_and_legacy_snapshots_keep_legacy_schema():
    script = "“好。”苏念点头，“好。”"
    assert [row[0] for row in script_lines(script)] == ["1.1", "1.2"]

    def messages():
        request = prepare_storyboard_request(
            title="来信", prompt=script, model="director", script_ratio="9:16", shared_bible=CONTEXT,
        )
        return [m["content"] for m in json.loads(request.content)["messages"]]

    new, new_user = messages()
    assert "line_id" in new and '"script_lines"' in new_user
    assert "script_lines" not in CONTEXT
    assert "保留原生发声" in new and "VO、OS 标为 dub" not in new
    with using_templates(None, {f"{n:02}": "1.0" for n in range(1, 19)}):
        old, old_user = messages()
        assert '"script_lines"' not in old_user
        assert "VO、OS 标为 dub" in old
        assert '"speaker":"","text":""' in old and '"line_id"' not in old
        board = _parse("苏念：好。", _shot(1, {"speaker": "苏念", "text": "好。"}))
        assert "staging" not in board["shots"][0]


def test_nonexistent_line_reference_cannot_create_speech_from_other_source():
    with pytest.raises(ValueError, match="invalid result"):
        _parse("门牌上写着“请勿打扰”。", _shot(1, "1.1"))
    with pytest.raises(ValueError, match="invalid result"):
        _parse("苏念：好。", _shot(1, {"line_id": 1.10}))


def test_simultaneous_speakers_are_not_marked_as_silent():
    first, second = (dict(line_id=key, start_seconds=0, end_seconds=1) for key in ["1.1", "2.1"])
    shot = _parse("苏念（齐声）：啊！\n王老板（齐声）：呀！", _shot(1, first, second))["shots"][0]
    assert shot["source_paragraphs"] == [1, 2]
    assert all(not l["silent_characters"] for l in shot["dialogue"])
    assert not shot["staging"]["silent_characters"]


def test_only_repeated_close_between_staging_and_empty_dialogue_is_recoverable():
    shots = [
        {"id": sid, "scene_id": "l1", "prompt": '纸上写着 }},"dialogue":[]}',
         "staging": {"end_state": "手放桌上"}, "dialogue": []}
        for sid in ["s1", "s2", "s3"]
    ]
    plan = {"storyboard": {"shots": shots}}
    valid = json.dumps(plan, ensure_ascii=False)
    broken = valid.replace('}, "dialogue": []', '}}, "dialogue": []')
    assert _parse_json_object(broken) == plan
    for invalid in (
        broken[:-2], broken + ' {}',
        broken.replace('"staging"', '"continuity"'),
        broken.replace('"staging"', '"dialogue": [], "staging"'),
        broken.replace('"dialogue": []', '"dialogue": [{"line_id":"1.1"}]'),
    ):
        with pytest.raises(ValueError):
            _parse_json_object(invalid)
    with using_templates(None, {f"{n:02}": "1.0" for n in range(1, 19)}):
        with pytest.raises(ValueError):
            _parse_json_object(broken)


def test_known_visual_quote_does_not_consume_speech_hint_or_renumber_following_quote():
    script = "宴会主题叫“夜色”，苏念说“撤退。”\nRose：走。"
    marks = [[1, "术语", "夜色"], [1, "对白", "苏念"]]
    assert script_lines(script, dict(marks=marks)) == [
        ["1.2", "苏念", "onscreen", "撤退。"],
        ["2.1", "Rose", "onscreen", "走。"],
    ]


def test_retimed_long_line_spans_one_round_and_closes_prop_action_only_once():
    text = "现在我把事情经过告诉你，一切发生在那个上午。"
    board = _parse(
        "苏念：" + text,
        _shot(1, dict(line_id="1.1", start_seconds=0, end_seconds=5.5),
              recommended_duration_seconds=6, duration_range_seconds=[5.5, 6.5],
              staging=dict(start_state="持信", end_state="松手", props_in={"信封": "右手"},
                           props_out={"信封": "桌上"})),
        context={**CONTEXT, "max_unit_seconds": 4},
    )
    first, last = board["shots"]
    assert first["round_id"] == last["round_id"] == "r1"
    assert first["staging"]["start_state"] == "持信"
    assert first["staging"]["props_out"] == {}
    assert last["staging"]["props_out"] == {"信封": "桌上"}
    assert last["continuity"]["boundary"] == "same_angle_continue"
    assert last["continuity"]["inherit_previous_tail"]
    assert all(s["dialogue"][0]["line_id"] == "1.1" for s in board["shots"])
    assert "".join(s["dialogue"][0]["text"] for s in board["shots"]) == text
    assert not board["review_issues"]


def test_explicit_postproduction_voice_track_survives_script_line_binding():
    line = dict(line_id="1.1", start_seconds=0, end_seconds=1, source="dub")
    board = _parse("苏念（心声）：糟了。", _shot(1, line))
    bound = board["shots"][0]["dialogue"][0]
    assert bound["source"] == "dub" and bound["voice_kind"] == "inner"
    assert bound["text"] == "糟了。" and bound["silent_characters"] == ["苏念", "王老板"]

    onscreen = _parse("苏念：好了。", _shot(1, line))["shots"][0]["dialogue"][0]
    assert onscreen["source"] == "dub" and onscreen["voice_kind"] == "onscreen"
    assert onscreen["silent_characters"] == ["王老板"]
