import json
from dataclasses import replace

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.auth.dependencies import require_csrf, require_user
from server.app.auth.models import AdminAuditLog
from server.app.projects.models import EpisodeRun
from server.tests.test_api import TEST_USER, create_app
from server.tests.test_episode_runs import payload, wait_run


def _as_admin(app):
    admin = replace(TEST_USER, role="admin")
    app.dependency_overrides[require_user] = lambda: admin
    app.dependency_overrides[require_csrf] = lambda: admin


def test_publish_uses_admin_csrf_cas_and_immutable_versions(tmp_path):
    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    with TestClient(app) as c:
        path = "/api/episode-templates/09"
        initial = c.get("/api/episode-templates").json()
        assert initial["can_manage"] is False
        old = initial["templates"][8]
        change = {"expected_version": "1.0", "body": old["body"] + "\n仅新批次启用。"}
        assert c.post(path, json=change).status_code == 403
        assert c.get(path).status_code == 403
        _as_admin(app)

        def invalid_csrf():
            raise HTTPException(403, "Invalid CSRF token")

        app.dependency_overrides[require_csrf] = invalid_csrf
        assert c.post(path, json=change).status_code == 403
        _as_admin(app)
        assert c.post(path, json={**change, "body": "   "}).status_code == 422
        assert (
            c.post(path, json={**change, "delivery": "不要返回 JSON"}).status_code
            == 422
        )
        assert c.post("/api/episode-templates/01", json=change).status_code == 422
        published = c.post(path, json=change)
        assert published.status_code == 200, published.text
        assert published.json()["version"] == "1.1"
        assert c.post(path, json=change).status_code == 409
        result = c.post(
            path, json={"expected_version": "1.1", "restore_version": "1.0"}
        )
        assert result.json()["body"] == old["body"]
        assert result.json()["version"] == "1.2"
        assert [item["version"] for item in c.get(path).json()["versions"]] == [
            "1.2",
            "1.1",
            "1.0",
        ]
        assert len(list(app.state.test_db.scalars(select(AdminAuditLog)))) == 2
        assert app.state.fake_newapi.execute_calls == []


def test_batch_reloads_original_prompt_after_rollback_and_restart(
    tmp_path, monkeypatch
):
    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    _as_admin(app)
    observed = []
    fake = app.state.fake_newapi
    execute = fake.execute_quoted

    def capture(kind, token_alias, request, quote_id):
        observed.append(json.loads(request.content)["messages"][0]["content"])
        return execute(kind, token_alias, request, quote_id)

    monkeypatch.setattr(fake, "execute_quoted", capture)
    path = "/api/episode-templates/09"
    marker = "仅新批次保留的分镜注释。"
    # Before worker startup, freeze the run at 1.1. Publish the rollback as 1.2.
    c = TestClient(app)
    assert (
        c.post(path, json={"body": marker, "expected_version": "1.0"}).status_code
        == 200
    )
    run = c.post("/api/episode-runs", json=payload()).json()
    assert (
        app.state.test_db.get(EpisodeRun, run["id"]).options["template_versions"]["09"]
        == "1.1"
    )
    assert (
        c.post(
            path, json={"restore_version": "1.0", "expected_version": "1.1"}
        ).status_code
        == 200
    )
    with TestClient(app) as c:
        first = wait_run(c, run["id"], {"review", "attention"})
        assert first["status"] == "review", first
        assert first["episodes"][0]["templates"]["09"] == "1.1"
        new = c.post(
            "/api/episode-runs", json=payload(idempotency_key="different-batch")
        ).json()
        second = wait_run(c, new["id"], {"review", "attention"})
        assert second["episodes"][0]["templates"]["09"] == "1.2"
    assert len(observed) == 2
    assert marker in observed[0] and marker not in observed[1]


def test_adaptation_preview_and_submit_use_same_cache_version(tmp_path, monkeypatch):
    from server.app import main
    from server.app.lianjing import instructions

    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    _as_admin(app)
    monkeypatch.setattr(main, "build_generation_plan", lambda: instructions(13, 14, 16))
    marker = "保留原始光线"
    with TestClient(app) as c:
        db = app.state.test_db
        path = "/api/episode-templates/14"
        assert c.post(path, json={"body": marker, "expected_version": "1.0"}).is_success
        preview, snapshot = main._build_versioned_plan(db)
        assert marker in preview
        assert c.post(
            path, json={"restore_version": "1.0", "expected_version": "1.1"}
        ).is_success
        assert main._build_versioned_plan(db, snapshot)[0] == preview
        assert marker not in main._build_versioned_plan(db)[0]
        assert app.state.fake_newapi.execute_calls == []
