import json

import pytest

from server.app import lianjing
from server.app.storyboard_generator import (
    generate_short_drama_storyboard,
    prepare_storyboard_request,
)


def test_versioned_templates_are_stage_scoped():
    assert len(lianjing.template_versions(*range(1, 23))) == 22
    for number in range(1, 23):
        template = lianjing.template(number)
        assert template["version"] == ("1.0.1" if number == 6 else "1.0")
        assert template["body"] and template["delivery"] and template["inputs"]
    raw = "  雨夜。\n\n林岚推门。  "
    request = prepare_storyboard_request(
        title="铁盒",
        model="fake",
        prompt=raw,
        script_ratio="16:9",
        shared_bible={"style_lock": "全剧冷色调"},
    )
    system, user = json.loads(request.content)["messages"]
    for number in (1, 3, 4, 5, 6, 7, 8, 9, 11, 12):
        assert system["content"].count(lianjing.template(number)["title"]) == 1
    for number in (2, 10, 13, 14, 15, 16, 17, 18):
        assert lianjing.template(number)["title"] not in system["content"]
    assert "**交付**" not in system["content"]
    assert raw in user["content"] and "全剧冷色调" in user["content"]


def _generate(monkeypatch, shots, **kwargs):
    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            result = {"storyboard": {"shots": shots}}
            return {"choices": [{"message": {"content": json.dumps(result)}}]}

    monkeypatch.setattr(
        "server.app.storyboard_generator.requests.post", lambda *a, **kw: Reply()
    )
    return generate_short_drama_storyboard(
        title="盒子",
        model="fake",
        base_url="https://fake.invalid",
        api_key="fake",
        **kwargs,
    )


def test_episode_shots_map_to_script_and_keep_directed_time(monkeypatch):
    lines = [
        "昨晚丢的东西，找回来了。",
        "那把钥匙，我没碰过。",
        "我说过，里面是钥匙吗？",
    ]
    script = "雨夜。\n" + "\n".join(f"“{line}”" for line in lines)
    beats = [
        {
            "id": f"b{i}",
            "index": i,
            "summary": "表演",
            "recommended_duration_seconds": d,
            "duration_range_seconds": [d, d],
        }
        for i, d in enumerate([4, 12, 5, 9], 1)
    ]
    shots = [
        {
            "beat_id": f"b{p}",
            "source_paragraphs": [p],
            "recommended_duration_seconds": d,
        }
        for p, d in zip([1, 2, 2, 2, 3, 3, 4, 4], [4, 3, 5, 4, 2, 3, 5, 4])
    ]
    for n, (index, speaker) in enumerate([(2, "林岚"), (5, "周成"), (6, "林岚")]):
        shots[index]["dialogue"] = [
            {"speaker": speaker, "text": lines[n], "source": "native"}
        ]
    plan = _generate(
        monkeypatch, shots, prompt=script, narrative_beats=beats, script_ratio="16:9"
    )
    result = plan["storyboard"]["shots"]
    assert len(result) == 8
    assert result[4]["recommended_duration_seconds"] == 2
    assert sum(s["recommended_duration_seconds"] for s in result) == 30
    assert [s["source_paragraphs"] for s in result] == [
        [1],
        [2],
        [2],
        [2],
        [3],
        [3],
        [4],
        [4],
    ]
    assert [d["text"] for s in result for d in s["dialogue"]] == lines
    assert plan["series_bible"]["project_brief"] == script
    assert plan["storyboard"]["review_issues"] == []


def test_unconfirmed_beat_cannot_displace_a_confirmed_one(monkeypatch):
    beat = {
        "id": "a",
        "index": 1,
        "summary": "表演",
        "recommended_duration_seconds": 3,
        "duration_range_seconds": [2, 4],
    }
    with pytest.raises(ValueError, match="beat"):
        _generate(
            monkeypatch, [{"beat_id": "b"}], prompt="雨夜", narrative_beats=[beat]
        )


def test_review_flags_missing_dialogue_and_nonexistent_paragraph(monkeypatch):
    shots = [{"source_paragraphs": [2], "recommended_duration_seconds": 2}]
    plan = _generate(monkeypatch, shots, prompt="林岚：“回来。”", script_ratio="9:16")
    issues = plan["storyboard"]["review_issues"]
    assert {i["code"] for i in issues} >= {"invalid_paragraph", "missing_dialogue"}
    assert issues[0]["shot_id"] == "s1"


def test_local_revision_preserves_approved_shot_and_keeps_prior_result():
    from server.app.storyboard_generator import merge_revised_storyboard

    first = {
        "id": "s1",
        "prompt": "推盒",
        "output_path": "a.mp4",
        "version": 3,
        "status": "complete",
    }
    second = {
        "id": "s2",
        "prompt": "推盒",
        "output_path": "b.mp4",
        "version": 1,
        "status": "complete",
        "source_paragraphs": [3],
        "recommended_duration_seconds": 2,
    }
    result = merge_revised_storyboard(
        {"shots": [first, second]}, {"shots": [{"id": "s2", "prompt": "退手"}]}, "now"
    )
    a, b = result["shots"]
    assert a == first
    assert b["version"] == 2 and b["output_path"] == "b.mp4"
    assert b["recommended_duration_seconds"] == 2
    assert b["source_paragraphs"] == [3]
    assert b["previous_outputs"][0]["output_path"] == "b.mp4"
    assert b["history"][-1]["prompt"] == "退手"
    assert second["prompt"] == "推盒"


def test_tail_evidence_does_not_verify_performance_or_audio():
    report = lianjing.assess_evidence(tail_observed=True)
    assert report["tail"] == "需复核"
    assert report["audio"] == report["video"] == report["verdict"] == "未核验"


def test_default_tail_handoff_stays_inside_one_scene(monkeypatch):
    plan = _generate(
        monkeypatch,
        [
            {"scene_id": "A"},
            {"scene_id": "B"},
            {"scene_id": "B"},
            {"scene_id": "C", "predecessor_shot_id": "s3"},
        ],
        prompt="A to B to C",
    )
    assert [s["continuity"]["mode"] for s in plan["storyboard"]["shots"]] == [
        "cut",
        "cut",
        "carry",
        "carry",
    ]


def test_template_library_is_read_only_and_requires_login(tmp_path):
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    from server.app.auth.dependencies import require_user
    from server.tests.test_api import TEST_USER, create_app

    app = create_app(db_path=tmp_path / "test.db", projects_root=tmp_path / "projects")

    def anonymous():
        raise HTTPException(401)

    app.dependency_overrides[require_user] = anonymous
    with TestClient(app) as client:
        assert client.get("/api/episode-templates").status_code == 401
        app.dependency_overrides[require_user] = lambda: TEST_USER
        templates = client.get("/api/episode-templates").json()["templates"]
        assert [t["id"] for t in templates] == [f"{n:02}" for n in range(1, 23)]
        assert all(t["body"] and t["purpose"] and t["delivery"] for t in templates)
        assert client.patch("/api/episode-templates", json={}).status_code == 405


def test_batch_does_not_silently_upgrade_frozen_templates():
    current = lianjing.template_versions(*range(1, 23))
    lianjing.require_versions(current)
    lianjing.require_versions(None)  # older plans
    with pytest.raises(ValueError):
        lianjing.require_versions({**current, "13": "0.9"})
    with pytest.raises(ValueError):
        lianjing.require_versions({"01": "1.0"})


def test_locked_shot_and_carry_target_are_not_rewritten():
    from server.app.consistency import evaluate_storyboard_consistency
    from server.app.storyboard_generator import merge_revised_storyboard

    shots = [
        {"id": "fixed", "prompt": "手按铁盒", "source_paragraphs": [1], "locked": True},
        {"id": "free", "prompt": "推盒", "source_paragraphs": [1], "version": 1},
        {
            "id": "next",
            "prompt": "反打",
            "source_paragraphs": [1],
            "predecessor_shot_id": "free",
        },
    ]
    board = merge_revised_storyboard(
        {"shots": shots, "review_issues": []},
        {
            "shots": [
                {"id": "fixed", "prompt": "开盒"},
                {"id": "free", "prompt": "退手"},
            ]
        },
        "now",
    )
    assert board["shots"][0] == shots[0] and board["shots"][2] == shots[2]
    report = evaluate_storyboard_consistency({"project_brief": "林岚推盒。"}, board)
    checks = {i["code"]: i for i in report["issues"]}
    assert "未核验" in checks["media_not_verified"]["message"]
    assert checks["revision_scope"]["shot_id"] == "free"
    assert "next" in checks["revision_scope"]["message"]


def test_invalid_ranges_and_repeated_dialogue_require_review(monkeypatch):
    line = {"speaker": "林岚", "text": "回来。", "source": "native"}
    result = _generate(
        monkeypatch,
        [
            {
                "source_paragraphs": [1],
                "recommended_duration_seconds": 2,
                "duration_range_seconds": [3, 4],
                "dialogue": [line, line],
            },
        ],
        prompt="林岚：“回来。”",
        script_ratio="9:16",
    )
    issues = {i["code"] for i in result["storyboard"]["review_issues"]}
    assert issues >= {"duration_out_of_range", "dialogue_mismatch"}


def test_locked_project_edits_are_rejected_without_provider_calls(tmp_path):
    from fastapi.testclient import TestClient

    from server.tests.test_api import _create_project_with_fake_generator, create_app

    app = create_app(db_path=tmp_path / "test.db", projects_root=tmp_path / "projects")
    with TestClient(app) as client:
        project = _create_project_with_fake_generator(client)
        pid = project["project"]["id"]
        store = app.state.store
        board = store.read_artifact(pid, "episode_storyboard.json")
        shot = board["shots"][0]
        shot["locked"] = True
        store.write_artifact(pid, "episode_storyboard.json", board)
        assets = store.read_asset_library(pid)
        asset = assets[0]
        asset["locked"] = True
        store.write_asset_library(pid, assets)
        calls = list(app.state.fake_newapi.execute_calls)
        for target, key in (("shots", shot["id"]), ("assets", asset["id"])):
            result = client.patch(
                f"/api/projects/{pid}/{target}/{key}", json={"prompt": "擅自改稿"}
            )
            assert result.status_code == 409, result.text
        assert store.read_artifact(pid, "episode_storyboard.json") == board
        assert store.read_asset_library(pid) == assets
        assert calls == app.state.fake_newapi.execute_calls


def test_shared_names_and_paths_cannot_overwrite_unrelated_episode_identity(
    monkeypatch,
):
    plan = _generate(
        monkeypatch,
        [{"characters": ["a"], "source_paragraphs": [1]}],
        prompt="A 回来。",
        script_ratio="16:9",
        shared_bible={
            "characters": [{"id": "a", "name": "X", "visual_lock": "未公开身份"}],
            "assets": [
                {
                    "id": "character-a",
                    "kind": "character",
                    "label": "X",
                    "reference_images": ["assets/images/old.png"],
                }
            ],
        },
    )
    bible = plan["series_bible"]
    assert bible["characters"][0]["name"] == "A"
    assert bible["assets"][0]["label"] == "A"
    assert bible["assets"][0]["reference_images"] == []


def test_planning_text_cannot_claim_user_locks_or_finished_media(monkeypatch):
    plan = _generate(
        monkeypatch,
        [
            {
                "id": "one",
                "locked": True,
                "status": "complete",
                "version": 5,
                "output_path": "assets/video/made-up.mp4",
                "output_url": "https://invalid.example",
                "source_duration_seconds": 55,
                "measured_dialogue_seconds": 15,
                "continuity": {
                    "first_frame": {"asset_id": "unseen"},
                    "last_frame_asset_id": "unseen",
                },
                "source_paragraphs": [1],
            }
        ],
        prompt="雨夜。",
        script_ratio="9:16",
    )
    shot = plan["storyboard"]["shots"][0]
    assert shot["output_path"] is None and shot["output_url"] is None
    assert shot["status"] == "ready" and not shot.get("locked") and shot["version"] == 1
    assert shot.get("source_duration_seconds") is None
    assert shot.get("measured_dialogue_seconds") is None
    assert shot["continuity"]["first_frame"] is None
    assert shot["continuity"]["last_frame_asset_id"] is None
