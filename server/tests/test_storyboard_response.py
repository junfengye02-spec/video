import json

import pytest

from server.app.storyboard_generator import _parse_billed_storyboard_response


def parse(content, finish="stop", **opts):
    envelope = {"choices": [{"finish_reason": finish, "message": {"content": content}}]}
    return _parse_billed_storyboard_response(
        json.dumps(envelope).encode(),
        title="站台",
        project_type="single_video",
        narrative_beats=None,
        **opts,
    )


def test_structured_plan_drops_untrusted_execution_state():
    secret = "/private/assets/hidden.png"
    plan = {
        "seriesBible": {
            "characters": {"c1": {"name": "林", "referenceImages": [secret]}},
            "assets": {
                "props": [
                    {
                        "id": "bag",
                        "label": "包",
                        "prompt": "蓝色",
                        "reviewPrompt": "三视图",
                        "referenceImages": [secret],
                    }
                ]
            },
        },
        "storyBoard": {
            "outputPath": secret,
            "shots": [
                {
                    "id": "../bad",
                    "sceneId": "night",
                    "videoPrompt": "转身",
                    "characters": [{"name": "林"}],
                    "props": [{"name": "包"}],
                    "sourceParagraphs": [1],
                    "assetIds": [secret],
                    "outputPath": secret,
                    "downloadUrl": secret,
                    "history": [secret],
                    "continuity": {"firstFrame": secret, "unknown": secret},
                }
            ],
        },
    }
    text = json.dumps({"result": plan})
    result = parse(
        [
            {"type": "text", "text": text[:30]},
            {"type": "output_text", "text": text[30:]},
        ],
        script="雨夜",
    )
    assert secret not in json.dumps(result)
    shot = result["storyboard"]["shots"][0]
    assert shot["id"] == "s1" and shot["scene_id"] == "night"
    assert shot["characters"] == ["c1"]
    assert shot["source_paragraphs"] == [1]
    assert "bag" in shot["asset_ids"]
    assert result["series_bible"]["assets"][0]["review_prompt"] == "三视图"


@pytest.mark.parametrize(
    "content,finish",
    [
        ('{"storyboard":{"shots":[{"prompt":"PRIVATE"}]}}', "length"),
        ('{"storyboard":{"shots":[{"prompt":"PRIVATE"}]}', "stop"),
        ('{"storyboard":{"shots":[]}}', "stop"),
        ('{"shots":[{"prompt":"PRIVATE"}]} {"extra":true}', "stop"),
    ],
)
def test_truncated_or_ambiguous_responses_never_publish_partial_plan(
    content, finish, caplog
):
    with pytest.raises(ValueError):
        parse(content, finish)
    assert "PRIVATE" not in caplog.text
    assert "stage=parse" in caplog.text


def test_minimal_patch_requires_explicit_safe_identity():
    patch = {"storyboard": {"shots": [{"id": "s4", "recommended_duration_seconds": 4}]}}
    assert (
        parse(patch, revision="script_repair")["storyboard"]["shots"][0]["id"] == "s4"
    )
    patch["storyboard"]["shots"][0]["id"] = "../s4"
    with pytest.raises(ValueError):
        parse(patch, revision="script_repair")


def test_explicit_no_charge_settlement_cannot_replay():
    from types import SimpleNamespace

    from server.app.billing.execution import ProviderResultUnavailable
    from server.app.storyboard_generator import (
        generate_short_drama_storyboard_billed_result,
    )

    settled = SimpleNamespace(
        user_id="user",
        project_id="project",
        chargeable=True,
        capability="text",
        operation="storyboard_generation",
        status="failed_no_charge",
    )
    db = SimpleNamespace(execute=lambda query: [], get=lambda model, key: settled)
    with pytest.raises(ProviderResultUnavailable):
        generate_short_drama_storyboard_billed_result(
            db=db,
            newapi=None,
            settings=None,
            media_store=SimpleNamespace(inspect_staged_artifact=None),
            user_id="user",
            project_id="project",
            title="雨夜",
            prompt="一把伞",
            model="fake",
            settlement_key="a" * 32,
        )


def test_double_encoded_result_preserves_multi_shot_direction_fields():
    shots = [
        {"id": "s1", "prompt": "雨夜", "sourceParagraphs": [1], "canEndUnit": False},
        {
            "id": "s2",
            "prompt": "出站",
            "sourceParagraphs": [2],
            "dialogue": [
                {"speaker": "甲", "text": "走", "startSeconds": 0, "endSeconds": 1}
            ],
        },
    ]
    result = parse(json.dumps(json.dumps({"shots": shots})), script="雨夜。\n甲：“走”")
    assert result["storyboard"]["shots"][0]["can_end_unit"] is False
    assert result["storyboard"]["shots"][1]["dialogue"][0]["end_seconds"] == 1
    assert result["storyboard"]["review_issues"] == []
