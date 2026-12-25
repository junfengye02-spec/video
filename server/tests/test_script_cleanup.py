import json

import pytest

from server.app.script_cleanup import parse_cleanup_response, prepare_cleanup_request
from server.app.script_preparation import director_context
from server.app.storyboard_generator import prepare_storyboard_request


def _response(marks):
    return json.dumps({"choices": [{"message": {"content": json.dumps({"marks": marks})}}]}).encode()


def test_annotations_reference_original_lines_without_rewriting_or_changing_speakers():
    script = "夜 外 码头\n\n小林：走吧。\n门牌上写着小方"
    req = prepare_cleanup_request(script, "gpt-6.3-astra")
    assert req.path == "/v1/chat/completions"
    lines = json.loads(json.loads(req.content)["messages"][1]["content"])
    assert lines[1] == [2, "小林：走吧。"]
    assert parse_cleanup_response(_response([
        [1, "场景", "码头"], [2, "对白", "小方"], [1, "场景", "码头"],
        [True, "场景", "码头"], [2, "对白", "小林"], [3, "画面字", "小方"],
        [2, "场景", "码头"], [3, "更改", "台词"], [5, "对白", ""],
    ]), script) == {"marks": [[1, "场景", "码头"], [2, "对白", "小林"], [3, "画面字", "小方"]]}


@pytest.mark.parametrize("bad", [b"{}", b"not json", b'{"choices":[]}', _response([[0, "对白", ""]]),
                                 b'{"choices":[{"finish_reason":"length"}]}'])
def test_invalid_cleanup_is_recoverable(bad):
    with pytest.raises(ValueError):
        parse_cleanup_response(bad, "雨中")


def test_separate_bible_and_numbered_body():
    options = dict(style="", duration_policy="director", duration_seconds=None, script_info={"outline": "未来的故事"})
    shared = director_context({"assets": []}, options, 2, "小林是船员")
    req = prepare_storyboard_request(title="码头", prompt="起雾。\n\n小林：走吧。",
                                     model="director", script_ratio="9:16", shared_bible=shared)
    user = json.loads(req.content)["messages"][1]["content"]
    context, brief = user.split("Brief: ")
    assert "小林是船员" in context and "未来的故事" in context
    assert json.loads(brief.splitlines()[0]) == [[1, "起雾。"], [2, "小林：走吧。"]]


@pytest.mark.parametrize(("policy", "end", "cap", "expected"), [
    ("director", 26, 28, 26), ("director", 26, 25, 25), ("director", 28, 28, 25),
    ("target", 26, 28, 25), ("strict", 26, 28, 25),
])
def test_only_cover_small_speech_overruns_within_the_directors_range(policy, end, cap, expected):
    from server.app.script_preparation import fit_dialogue_tail

    shot = {"recommended_duration_seconds": 25, "duration_range_seconds": [22, cap],
            "dialogue": [{"start_seconds": 24, "end_seconds": end}]}
    fit_dialogue_tail([shot], {"source_guide": True, "duration_policy": policy})
    assert shot["recommended_duration_seconds"] == expected
    assert shot["dialogue"][0]["end_seconds"] == end
