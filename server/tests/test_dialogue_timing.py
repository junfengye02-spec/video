from copy import deepcopy

import pytest

from server.app.consistency import evaluate_storyboard_consistency, review_script
from server.app.tasks.script_repair import _targets, improve

LONG = "一二三四五六七八九十，十一。"


def line(text=LONG, start=0, end=2, speaker="甲"):
    return {
        "text": text,
        "speaker": speaker,
        "start_seconds": start,
        "end_seconds": end,
    }


def shot(*lines, **overrides):
    return dict(
        id="s",
        prompt="挥手",
        version=1,
        history=[],
        source_paragraphs=[1],
        recommended_duration_seconds=10,
        dialogue=list(lines),
        **overrides,
    )


def issues(script, item):
    return review_script(script, [item], pacing_version=1)


@pytest.mark.parametrize(
    ("count", "duration", "error"),
    [
        (9, 0.2, True),
        (9, 1.5, False),
        (6, 0.02, True),
        (10, 1, True),
        (12, 2, False),
        (14, 5, False),
        (14, 5.1, True),
    ],
)
def test_thresholds_and_version_gate(count, duration, error):
    text = "你" * count + "？！"
    script = "甲：" + text
    item = shot(line(text, 0, duration))
    assert not review_script(script, [item])
    assert [i["code"] for i in issues(script, item)] == (
        ["dialogue_speed"] if error else []
    )


def test_evaluation_keeps_gate_across_rechecks():
    script = "甲：" + LONG
    board = {"shots": [shot(line(end=1))], "review_issues": []}
    bible = {"project_brief": script}
    evaluate_storyboard_consistency(bible, board)
    assert board["review_issues"] == []
    board["pacing_version"] = 1
    evaluate_storyboard_consistency(bible, board)
    assert board["review_issues"][0]["code"] == "dialogue_speed"


@pytest.mark.parametrize(
    ("start", "end"),
    [(None, None), (None, 1), (1, None), (-1, 1), (1, 1), (3, 1), (0, 11)],
)
def test_missing_or_invalid_intervals(start, end):
    item = shot(line("走", start, end))
    assert [i["code"] for i in issues("甲：走", item)] == ["dialogue_time"]


def test_exception_is_scoped_to_the_quoted_phrase():
    script = f"（拖长）“{LONG}” 他看向窗外，“{LONG}”"
    item = shot(line(end=6), line(start=6, end=10))
    assert not issues(script, item)
    item["dialogue"][1]["end_seconds"] = 7
    assert [i["line_number"] for i in issues(script, item)] == [2]


def test_performance_notes_measured_audio_and_plain_delivery():
    item = shot(line(end=1))
    assert issues("甲（冷静）：" + LONG, item)
    assert not issues("甲（语速极快）：" + LONG, item)
    item["measured_dialogue_seconds"] = 1
    assert not issues("甲：" + LONG, item)
    item["dialogue"][0].update(start_seconds=None, end_seconds=None)
    assert not issues("甲：" + LONG, item)
    item["dialogue"][0].update(start_seconds=1, end_seconds=0.5)
    assert not _targets("甲：" + LONG, [item], issues("甲：" + LONG, item))


def test_overlap_and_order_with_explicit_exception():
    item = shot(line("等", 0, 2), line("好", 1, 3, "乙"))
    item["source_paragraphs"] = [1, 2]
    script = "甲：等\n乙：好"
    assert not review_script(script, [item])
    assert [i["code"] for i in issues(script, item)] == ["dialogue_overlap"]
    assert not issues("甲：等\n乙（同时说）：好", item)
    item["dialogue"][0].update(start_seconds=3, end_seconds=4)
    assert [i["code"] for i in issues(script, item)] == ["dialogue_order"]


def test_only_request_problem_line_retiming_and_reject_new_errors():
    script = f"“先走”“{LONG}”"
    item = shot(line("先走", 0, 1), line(start=1, end=2))
    board = {"pacing_version": 1, "shots": [item], "template_versions": {}}
    targets = _targets(script, [item], issues(script, item))
    assert targets == {"s": {"timing": [2]}}
    proposal = deepcopy(board)
    a, b = proposal["shots"][0]["dialogue"]
    a["end_seconds"] = 0.5
    b.update(start_seconds=1, end_seconds=3)
    changed = improve(script, board, proposal, targets)
    assert changed["review_issues"] == []
    assert changed["shots"][0]["dialogue"][0] == item["dialogue"][0]
    assert item["dialogue"][1]["end_seconds"] == 2
    b["start_seconds"] = 0.5
    assert improve(script, board, proposal, targets) is None
    b.update(start_seconds=1, text="改词")
    assert improve(script, board, proposal, targets) is None


def test_missing_timing_can_be_filled_but_cannot_use_a_measured_track():
    script = "甲：等"
    item = shot(line("等", None, None))
    board = {"shots": [item], "template_versions": {}, "pacing_version": 1}
    proposal = deepcopy(board)
    proposal["shots"][0]["dialogue"][0].update(start_seconds=0, end_seconds=0.5)
    targets = _targets(script, [item], issues(script, item))
    assert targets == {"s": {"timing": [1]}}
    assert improve(script, board, proposal, targets)["review_issues"] == []
    item["measured_dialogue_seconds"] = 1
    assert improve(script, board, proposal, targets) is None


def test_unit_limit_blocks_new_board_and_cannot_be_text_repaired():
    from server.app.consistency import review_board_script

    item = shot(line())
    script = "甲：" + LONG
    board = {"shots": [item], "max_unit_seconds": 5}
    assert not review_board_script(script, board)
    board["pacing_version"] = 1
    problems = review_board_script(script, board)
    assert [i["code"] for i in problems] == ["unit_duration"]
    assert not _targets(script, [item], problems)


def test_partial_repair_must_not_worsen_other_issues():
    script = f"“{LONG}”“{LONG}”"
    item = shot(line(end=1), line(start=1, end=2))
    board = {"shots": [item], "template_versions": {}, "pacing_version": 1}
    targets = _targets(script, [item], issues(script, item))
    proposal = deepcopy(board)
    a, b = proposal["shots"][0]["dialogue"]
    a.update(start_seconds=0, end_seconds=2)
    b.update(start_seconds=2, end_seconds=2.5)
    assert improve(script, board, proposal, targets) is None
    b["end_seconds"] = 4
    assert improve(script, board, proposal, targets)["review_issues"] == []


def test_legacy_interval_fix_does_not_force_new_pacing():
    script = "甲：" + LONG
    item = shot(line(start=2, end=1))
    board = {"shots": [item], "template_versions": {}}
    targets = _targets(script, [item], review_script(script, [item]))
    assert targets == {"s": {"timing": True}}
    proposal = deepcopy(board)
    proposal["shots"][0]["dialogue"][0].update(start_seconds=0, end_seconds=1)
    assert improve(script, board, proposal, targets)["review_issues"] == []


def test_spoken_imperative_is_not_a_performance_direction():
    text = "你不要打断我说话听明白了吗"
    problems = issues("甲：" + text, shot(line(text, end=1)))
    assert [i["code"] for i in problems] == ["dialogue_speed"]


def test_fixing_one_line_cannot_mask_worsening_another_overlap():
    script = "“一”“二”“三”"
    item = shot(line("一", 0, 2), line("二", 1.9, 3), line("三", 2.9, 4))
    board = {"shots": [item], "template_versions": {}, "pacing_version": 1}
    targets = _targets(script, [item], issues(script, item))
    proposal = deepcopy(board)
    _, second, third = proposal["shots"][0]["dialogue"]
    third["start_seconds"] = 3
    assert improve(script, board, proposal, targets) is not None
    second["start_seconds"] = 0.1
    assert improve(script, board, proposal, targets) is None
