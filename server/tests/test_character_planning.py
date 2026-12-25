import json
from types import SimpleNamespace

from server.app.character_planning import is_character_sheet
from server.app.lianjing import template_versions
from server.app.lianjing.versions import using_templates
from server.app.storyboard_generator import (
    _parse_billed_storyboard_response,
    prepare_storyboard_request,
)


def plan(assets, refs, shared=None, characters=None):
    data = {
        "series_bible": {
            "characters": [
                {
                    "id": "c1",
                    "name": "阿宁",
                    "aliases": ["店主"],
                    "visual_lock": "短黑发，灰棉衣，具体五官待提供",
                }
            ],
            "assets": assets,
        },
        "storyboard": {
            "shots": [
                {
                    "id": f"s{i}",
                    "prompt": "她转身。",
                    "characters": characters or ["店主"],
                    "asset_ids": [ref],
                    "source_paragraphs": [1],
                }
                for i, ref in enumerate(refs, 1)
            ]
        },
    }
    raw = json.dumps({"choices": [{"message": {"content": json.dumps(data)}}]}).encode()
    return _parse_billed_storyboard_response(
        raw,
        script="店主转身。",
        title="门",
        project_type="single_video",
        narrative_beats=None,
        shared_bible=shared,
    )


def test_same_character_to_one_sheet_and_no_layout_in_visual_lock():
    result = plan(
        [
            {
                "id": "c1_main",
                "label": "阿宁可见造型",
                "kind": "character",
                "prompt": "单人正面全身定妆主图，长发，红裙，待提供",
            },
            {
                "id": "character-c1",
                "label": "店主",
                "kind": "character",
                "prompt": "另一个版本",
            },
        ],
        ["c1_main", "character-c1"],
    )
    bible = result["series_bible"]
    assert len(bible["characters"]) == 1
    assert len(bible["assets"]) == 1
    asset = bible["assets"][0]
    assert asset["id"] == "c1_main" and asset["shot_ids"] == ["s1", "s2"]
    assert "店主" in asset["aliases"]
    assert is_character_sheet(asset["prompt"])
    for word in ("正面", "侧面", "背面", "面部特写", "四十五度", "短黑发", "灰棉衣"):
        assert word in asset["prompt"]
    for word in ("红裙", "待提供", "单人正面全身"):
        assert word not in asset["prompt"]
    lock = bible["characters"][0]["visual_lock"]
    assert "五视图" not in lock and "待提供" not in lock
    for shot in result["storyboard"]["shots"]:
        assert shot["characters"] == ["c1"]
        assert shot["asset_ids"] == shot["history"][0]["asset_ids"] == ["c1_main"]


def test_distinct_costumes_are_not_merged_or_cross_bound():
    assets = [
        {"id": "c1_main", "label": "阿宁", "kind": "character", "prompt": "灰棉衣"},
        {
            "id": "wedding",
            "character_id": "c1",
            "label": "阿宁（婚服）",
            "kind": "character",
            "prompt": "红色婚服",
        },
    ]
    result = plan(assets, ["c1_main", "wedding"])
    sheets = result["series_bible"]["assets"]
    assert len(sheets) == 2
    assert "红色婚服" in sheets[1]["prompt"]
    assert [s["asset_ids"] for s in result["storyboard"]["shots"]] == [
        ["c1_main"],
        ["wedding"],
    ]
    assert [s["shot_ids"] for s in sheets] == [["s1"], ["s2"]]


def test_new_default_and_old_frozen_character_reference():
    db = SimpleNamespace(execute=lambda query: [])

    def system():
        req = prepare_storyboard_request(
            title="门", prompt="开门", model="fake", script_ratio="9:16"
        )
        return json.loads(req.content)["messages"][0]["content"]

    with using_templates(db):
        assert template_versions(6)["06"] == "1.0.1"
        assert "五视图" in system() and "只有审核板要求多视图" not in system()
        assert is_character_sheet(
            plan([], ["c1"])["series_bible"]["assets"][0]["prompt"]
        )
    with using_templates(db, {"06": "1.0"}):
        assert "只有审核板要求多视图" in system()
        assert not is_character_sheet(
            plan([], ["c1"])["series_bible"]["assets"][0]["prompt"]
        )


def test_named_looks_without_default_share_identity_not_wardrobe():
    assets = [
        {
            "id": "a",
            "character_id": "c1",
            "look_id": "Look_A",
            "kind": "character",
            "label": "阿宁",
            "prompt": "亚麻套装，手工银胸针，浅色草帽，绑带鞋跟",
        },
        {
            "id": "b",
            "character_id": "c1",
            "look_id": "Look_B",
            "kind": "character",
            "label": "阿宁",
            "prompt": "丝绸礼服，花边头纱，珐琅首饰，珍珠耳坠",
        },
    ]
    result = plan(assets, ["b", "a"])
    sheets = result["series_bible"]["assets"]
    assert len(sheets) == 2
    assert [a["look_id"] for a in sheets] == ["Look_A", "Look_B"]
    assert [a["shot_ids"] for a in sheets] == [["s2"], ["s1"]]
    assert [s["asset_ids"] for s in result["storyboard"]["shots"]] == [["b"], ["a"]]
    for a in sheets:
        assert is_character_sheet(a["prompt"])
        assert "短黑发" in a["prompt"] and "灰棉衣" not in a["prompt"]
    assert all(c in sheets[0]["prompt"] for c in ["亚麻套装", "银胸针", "草帽", "鞋跟"])
    assert all(c in sheets[1]["prompt"] for c in ["丝绸礼服", "头纱", "首饰", "耳坠"])
    assert "草帽" not in sheets[1]["prompt"] and "头纱" not in sheets[0]["prompt"]


def test_shared_approved_character_lock_and_alias():
    shared = {
        "characters": [
            {"id": "c1", "name": "阿宁", "visual_lock": "雀斑，铜色卷发，深色衬衫"}
        ]
    }
    a = {
        "id": "c1_main",
        "label": "店主",
        "kind": "character",
        "prompt": "不应取代服装，红裙",
        "aliases": ["阿宁"],
    }
    result = plan([a], ["c1_main"], shared)
    asset = result["series_bible"]["assets"][0]
    assert "铜色卷发" in asset["prompt"] and "红裙" not in asset["prompt"]
    assert "店主" in asset["aliases"]
    assert (
        shared["characters"][0]["visual_lock"]
        == result["series_bible"]["characters"][0]["visual_lock"]
    )


def test_character_patch_history_rollback_and_freeze(tmp_path):
    from fastapi.testclient import TestClient

    from server.app.lianjing import character_sheets_enabled
    from server.tests.test_api import create_app
    from server.tests.test_episode_template_admin import _as_admin

    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    _as_admin(app)
    with TestClient(app) as c:
        endpoint = "/api/episode-templates/06"
        versions = c.get(endpoint).json()["versions"]
        assert [v["version"] for v in versions] == ["1.0.1", "1.0"]
        custom = c.post(
            endpoint, json={"expected_version": "1.0.1", "body": "自定义单人主图。"}
        )
        assert custom.json()["version"] == "1.1"
        db = app.state.test_db
        with using_templates(db):
            assert not character_sheets_enabled()
        with using_templates(db, {"06": "1.0.1"}):
            assert character_sheets_enabled()
        for previous, restore, expected in [
            ("1.1", "1.0", False),
            ("1.2", "1.0.1", True),
        ]:
            assert c.post(
                endpoint,
                json={"expected_version": previous, "restore_version": restore},
            ).is_success
            with using_templates(db):
                assert character_sheets_enabled() is expected
        with using_templates(db, {}):
            assert not character_sheets_enabled()
        assert not app.state.fake_newapi.execute_calls


def test_automatic_image_request_is_one_wide_sheet_per_look(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from server.app.wallet.service import InsufficientBalance
    from server.tests import test_api
    from server.tests.test_episode_runs import payload, wait_run
    from server.tests.test_generation_units import _v2_app

    app = _v2_app(tmp_path)
    proposal = {
        "series_bible": {
            "characters": [{"id": "c1", "name": "阿宁", "visual_lock": "齐耳发，细眉"}],
            "assets": [
                {
                    "kind": "character",
                    "id": asset_id,
                    "label": "阿宁",
                    "character_id": "c1",
                    "look_id": asset_id,
                    "prompt": costume,
                }
                for asset_id, costume in (("work", "银色胸针"), ("wedding", "白色头纱"))
            ],
        },
        "storyboard": {
            "shots": [
                {
                    "id": "s" + aid,
                    "prompt": "她转身",
                    "characters": ["c1"],
                    "asset_ids": [aid],
                    "source_paragraphs": [1],
                    "recommended_duration_seconds": 3,
                }
                for aid in ("work", "wedding")
            ]
        },
    }
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: proposal)
    newapi = app.state.fake_newapi
    quote = newapi.quote
    captured = []

    def intercept(kind, request, token_alias=None):
        if kind == "image":
            captured.append(json.loads(request.content))
            raise InsufficientBalance()
        assert kind == "text"
        return quote(kind, request, token_alias)

    monkeypatch.setattr(newapi, "quote", intercept)
    with TestClient(app) as c:
        start = c.post(
            "/api/episode-runs",
            json=payload(auto=True, references=True, review_requests=True),
        )
        assert start.is_success, start.text
        run = wait_run(c, start.json()["id"], {"attention", "requests"})
        assert run["episodes"][0]["stage"] == "images", run
        assert len(captured) == 2, run
        assert all(
            req["size"] == "1536x1024"
            and req["n"] == 1
            and is_character_sheet(req["prompt"])
            for req in captured
        )
        assert sum("银色胸针" in req["prompt"] for req in captured) == 1
        assert sum("白色头纱" in req["prompt"] for req in captured) == 1
        assert all(kind == "text" for kind, _ in newapi.execute_calls)


def test_look_alias_and_explicit_character_reference():
    assets = [
        {
            "id": "a",
            "kind": "character",
            "label": "阿宁",
            "look_id": "work",
            "prompt": "工作服",
        },
        {
            "id": "b",
            "kind": "character",
            "label": "阿宁",
            "look_id": "formal",
            "prompt": "短黑发穿丝绸礼服",
            "aliases": ["店主晚宴装"],
        },
    ]
    result = plan(assets, ["店主晚宴装", "work"])
    assert [s["asset_ids"] for s in result["storyboard"]["shots"]] == [["b"], ["a"]]
    assert "丝绸礼服" in result["series_bible"]["assets"][1]["prompt"]
    shot = plan(assets, [""], characters=["店主晚宴装"])["storyboard"]["shots"][0]
    assert shot["characters"] == ["c1"]
    assert shot["asset_ids"] == ["b"]


def test_matching_identity_and_look_required_for_shared_sheet_reuse():
    asset = {
        "id": "b",
        "character_id": "c1",
        "kind": "character",
        "label": "阿宁",
        "look_id": "formal",
        "prompt": "丝绸礼服",
    }
    sheet = plan([asset], ["b"])["series_bible"]["assets"][0]
    for key in ["character_id", "look_id"]:
        wrong = {**sheet, "id": "foreign", key: "foreign", "prompt": "串用服装"}
        resolved = plan([asset], ["b"], {"assets": [wrong]})["series_bible"]["assets"][
            0
        ]
        assert resolved["id"] == "b"
        assert "串用服装" not in resolved["prompt"]
    same = plan([asset], ["b"], {"assets": [sheet]})["series_bible"]["assets"][0]
    assert same["prompt"] == sheet["prompt"]
    assert all(
        word in same["prompt"]
        for word in (
            "左侧 2/3",
            "右侧 1/3",
            "三等宽",
            "上下等高",
            "发际线",
            "下巴",
            "中性表情",
        )
    )


def test_costume_continues_in_scene_but_two_named_looks_are_not_silently_resolved():
    from server.app.character_planning import bind_looks

    assets = [
        {"kind": "character", "character_id": "c", "id": key, "look_id": key,
         "shot_ids": ["s3"]}
        for key in ("office", "gala")
    ]
    shots = [
        {"id": sid, "scene_id": "hall", "characters": ["c"], "asset_ids": refs}
        for sid, refs in (("s1", ["gala"]), ("s2", []), ("s3", []))
    ]
    bind_looks({"assets": assets}, shots)
    assert assets[0]["shot_ids"] == ["s3"]
    assert assets[1]["shot_ids"] == ["s1", "s2", "s3"]
