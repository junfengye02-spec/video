import pytest

from server.app.consistency import review_script
from server.app.tasks.script_repair import _targets, blocking


def shot(sid, paragraph, *lines):
    return {
        "id": sid,
        "source_paragraphs": [paragraph],
        "dialogue": [{"speaker": speaker, "text": text} for speaker, text in lines],
    }


@pytest.mark.parametrize(
    "text",
    [
        "（特写）玻璃掉地，“啪”一声裂开。",
        "音效：“砰！”",
        "门牌上写着“请勿打扰”。",
        "▲印章背面露出“冬至”两个小字。",
        "△ （特写）一叠泛白的“旧照”散落在地。",
        "屏幕显示时间：12:30。",
        "字幕：三年后",
        "她接过“黑鸟”的代号，想起第一次“告别”的地方。",
        "根据“按时完成”的标准评比。",
        "人物：小齐、阿元",
        "场景：礼堂",
    ],
)
def test_non_speech_does_not_gate_production(text):
    assert not review_script(text, [shot("a", 1)])


def test_metadata_stops_at_body_and_wrong_speaker_cannot_satisfy_line():
    script = "【出场人物及背景】\n甲：校工，代号“雨”。\n【剧本正文】\n\n甲（紧张，抱起孩子）：快走！"
    shots = [shot(str(i), i) for i in range(1, 4)] + [shot("s", 4, ("乙", "快走！"))]
    issues = review_script(script, shots)
    assert {i["code"] for i in issues} == {"dialogue_speaker_mismatch"}
    assert all(blocking(i) for i in issues)
    assert not _targets(script, shots, issues)
    shots[-1]["dialogue"] = []
    issues = review_script(script, shots)
    assert len(issues) == 1 and issues[0]["code"] == "missing_dialogue"
    assert "第 4 段" in issues[0]["message"] and "快走！" in issues[0]["message"]
    assert not _targets(script, shots, issues)


@pytest.mark.parametrize(
    ("tag", "speaker"),
    [
        ("阿青（OS）", "阿青（心声）"),
        ("阿青VO", "阿青"),
        ("旁白", "VO"),
        ("【旁白】", "旁白"),
        ("阿青（内心独白）", "阿青"),
        ("小王 (焦急)", "小王"),
    ],
)
def test_voice_and_split_text(tag, speaker):
    source = tag + ": 走吧，我们回家。"
    shots = [shot("a", 1, (speaker, "走吧，")), shot("b", 1, (speaker, "我们回家。"))]
    assert not review_script(source, shots)
    missing = review_script(source, shots[:1])
    assert len(missing) == 1 and "我们回家。" in missing[0]["message"]
    assert any(
        i["code"] == "dialogue_mismatch" for i in review_script(source, shots[::-1])
    )


def test_ambiguous_quote_stays_blocking_and_never_guesses_speaker():
    for text in ("“还有人吗？”", "她迟疑了，“你来过？”", "她说“再见”的时候，门开了。"):
        shots = [shot("a", 1)]
        issues = review_script(text, shots)
        assert len(issues) == 1 and blocking(issues[0])
        assert "引文待复核" in issues[0]["message"]
        assert not _targets(text, shots, issues)


def test_only_explicit_single_owner_can_restore_exact_text():
    script = "小齐：请进。"
    shots = [shot("a", 1, ("小齐", "请出去。"))]
    assert _targets(script, shots, review_script(script, shots)) == {
        "a": {"exact": "请进。"}
    }
    shots.append(shot("b", 1))
    assert not _targets(script, shots, review_script(script, shots))


def test_prose_before_a_quote_is_not_a_speaker_and_cannot_be_auto_repaired():
    text = "阿简点点头：“我来。”"
    assert not review_script(text, [shot("a", 1, ("阿简", "我来。"))])
    missing = review_script(text, [shot("a", 1)])
    assert len(missing) == 1 and "引文待复核" in missing[0]["message"]


def test_direct_inner_voice_and_free_narration_are_distinct():
    script = "小齐心想：别出声。\n真有人追上来了吗？"
    shots = [
        shot("a", 1, ("小齐（心声）", "别出声。")),
        shot("b", 2, ("小齐（心声）", "真有人追上来了吗？")),
    ]
    assert not review_script(script, shots)
    shots[0]["dialogue"].clear()
    assert [i["code"] for i in review_script(script, shots)] == ["missing_dialogue"]
    shots[1]["dialogue"][0]["text"] = "真有人追上来了？"
    assert "dialogue_mismatch" in {i["code"] for i in review_script(script, shots)}


def test_excluded_sign_and_sfx_cannot_be_promoted_to_spoken_words():
    for script in ("音效：“咚”", "悬挂的“咚”字样", "人物：咚"):
        shots = [shot("a", 1, ("甲", "咚"))]
        assert [i["code"] for i in review_script(script, shots)] == [
            "dialogue_mismatch"
        ]


def test_repeated_quote_with_two_consecutive_fragments_is_not_double_counted():
    text = "“等我！”他回头，“马上回来！”"
    shots = [
        shot("a", 1, ("甲", "等我！"), ("甲", "马上")),
        shot("b", 1, ("甲", "回来！")),
    ]
    assert not review_script(text, shots)
    shots.append(shot("c", 1, ("甲", "等我！")))
    assert [i["code"] for i in review_script(text, shots)] == ["dialogue_mismatch"]
