from copy import deepcopy

from server.app.lianjing import (
    require_versions, script_instructions, storyboard_versions, template_versions,
)
from server.app.lianjing.versions import using_templates
from server.app.staging_review import complete_handoffs, review_staging


def test_legacy_snapshot_remains_replayable():
    frozen = template_versions(*range(1, 19))
    with using_templates(None, frozen):
        require_versions(frozen)
        assert "21" not in storyboard_versions("9:16")
        assert "line_id" not in script_instructions("9:16")
    assert "21" in storyboard_versions("9:16")


def _stage(**fields):
    return {"visible_characters": ["阿兰"], "opening_characters": ["阿兰"], **fields}


def test_only_known_facts_carry_across_same_scene_and_new_camera():
    a = dict(id="a", scene_id="room", staging=_stage(
        end_state="阿兰站定", positions={"阿兰": "画面左"}, props_out={"信": "阿兰右手"}))
    b = dict(id="b", scene_id="room", props=["信"], staging=_stage(),
             continuity={"boundary": "cut_or_reverse"})
    locked = {**deepcopy(b), "id": "keep", "locked": True}
    locked["staging"]["end_state"] = "阿兰停在窗前"
    c = {**deepcopy(b), "id": "outside", "scene_id": "street"}
    d = {**deepcopy(b), "id": "later", "continuity": {"boundary": "scene_first_shot"}}
    shots = [a, locked, b, c, d]
    complete_handoffs(shots, "")
    assert b["staging"]["props_in"] == {"信": "阿兰右手"}
    assert b["staging"]["positions"] == {"阿兰": "画面左"}
    assert b["staging"]["start_state"] == "阿兰停在窗前"
    assert locked["staging"] == _stage(end_state="阿兰停在窗前")
    for shot in [c, d]:
        assert not shot["staging"].get("props_in")
        assert not shot["staging"].get("start_state")
    snapshot = deepcopy(shots)
    complete_handoffs(shots, "")
    assert snapshot == shots
    assert not review_staging("", shots)


def test_conflicting_cues_need_review_and_made_up_movement_does_not_silence_review():
    a = dict(id="a", scene_id="room", staging=_stage(
        positions={"阿兰": "左"}, props_out={"信": "右手"}))
    b = dict(id="b", scene_id="room", source_paragraphs=[1], staging=_stage(
        positions={"阿兰": "右"}, props_in={"信": "左手"}, move_evidence="她走到右边"))
    complete_handoffs([a, b], "她站在原地")
    assert b["staging"]["props_in"]["信"] == "左手"
    assert {i["code"] for i in review_staging("她站在原地", [a,b])} == {"axis_change", "prop_handoff"}
    b["staging"]["move_evidence"] = "她走到右边"
    complete_handoffs([a, b], "她走到右边")
    assert [i["code"] for i in review_staging("她走到右边", [a,b])] == ["prop_handoff"]


def test_split_line_must_reconstruct_exactly_and_speaker_cannot_be_muted():
    def shot(sid, text):
        return dict(id=sid, staging=_stage(), source_paragraphs=[1], dialogue=[dict(
            line_id="1.1", speaker="阿兰", text=text, voice_kind="onscreen")])
    script = "阿兰：你等我，我就回来。"
    shots = [shot("a", "你等我，"), shot("b", "我就回来。")]
    assert not review_staging(script, shots)
    shots[1]["dialogue"][0].update(text="我回来。", silent_characters=["阿兰"])
    assert {i["code"] for i in review_staging(script, shots)} == {"line_coverage", "speaker_silenced"}


def test_reaction_shot_does_not_acquire_foreground_of_previous_camera():
    a = dict(id="a", scene_id="l4", staging=_stage(
        end_state="左手捂鼻", positions={"阿兰": "左前景肩线"}))
    b = dict(id="b", scene_id="l4", staging=_stage(
        visible_characters=["小顾", "阿兰"], opening_characters=["小顾", "阿兰"]))
    c = dict(id="c", scene_id="l5", staging=_stage(
        visible_characters=[], opening_characters=[], props_in={"车": "门口"}))
    complete_handoffs([a,b,c], "")
    assert "阿兰" in b["staging"]["start_state"]
    assert b["staging"]["positions"] == {"阿兰": "画面左"}
    assert c["staging"]["start_state"] == "车→门口"
