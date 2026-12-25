from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from server.app.auth.dependencies import CurrentUser, require_csrf, require_user
from server.app.auth.models import AdminAuditLog
from server.app.provider.dependencies import get_newapi_client
from server.app.provider.newapi import NewApiCallError
from server.app.script_cleanup_settings import get_cleanup_settings
from server.tests.test_api import create_app
from server.tests.test_generation_units_migrations import _run_alembic

PATH = "/api/script-cleanup/settings"
DEFAULT = {"enabled": True, "model": "gpt-6.3-astra"}


class Catalog:
    offline = False

    def list_models(self, kind):
        assert kind == "text"
        if self.offline:
            raise NewApiCallError("private gateway details")
        return [DEFAULT["model"], "director"]


def test_cleanup_settings_permissions_persistence_and_catalog(tmp_path):
    app = create_app(
        db_path=tmp_path / "settings.db", projects_root=tmp_path / "projects"
    )
    engine = app.state.test_db_engine
    catalog = Catalog()
    user = CurrentUser(id="a" * 32, email="admin@example.org", role="user")

    def denied():
        raise HTTPException(401)

    app.dependency_overrides[get_newapi_client] = lambda: catalog
    app.dependency_overrides[require_user] = denied
    new = {"enabled": True, "model": "director"}
    with TestClient(app) as client:
        assert client.get(PATH).status_code == 401
        app.dependency_overrides[require_user] = lambda: user
        assert client.get(PATH).json() == DEFAULT
        app.dependency_overrides[require_csrf] = lambda: user
        assert client.put(PATH, json=new).status_code == 403
        user = CurrentUser(id=user.id, email=user.email, role="admin")
        app.dependency_overrides[require_csrf] = denied
        assert client.put(PATH, json=new).status_code == 401
        app.dependency_overrides[require_csrf] = lambda: user
        assert client.put(PATH, json={**new, "model": "video-model"}).status_code == 422
        assert client.put(PATH, json={**new, "enabled": "false"}).status_code == 422
        assert client.put(PATH, json=new).json() == new
        with Session(engine) as db:
            settings = get_cleanup_settings(db)
            assert settings.enabled and settings.model == "director"
            audit = db.scalar(select(AdminAuditLog))
            assert audit.admin_user_id == user.id
            assert "director" in audit.after_json
        catalog.offline = True
        response = client.put(PATH, json=DEFAULT)
        assert response.status_code == 503 and "private" not in response.text
        assert client.get(PATH).json() == new
        disabled = {**new, "enabled": False}
        assert client.put(PATH, json=disabled).json() == disabled
        assert client.get(PATH).json() == disabled
    app.state.test_db.close()
    engine.dispose()


def test_cleanup_settings_migration_round_trip(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'settings.sqlite3'}"
    _run_alembic(url, "upgrade", "024")
    engine = create_engine(url)
    try:
        assert inspect(engine).has_table("script_cleanup_settings")
        with Session(engine) as db:
            assert get_cleanup_settings(db).model_dump() == DEFAULT
        _run_alembic(url, "downgrade", "023")
        assert not inspect(engine).has_table("script_cleanup_settings")
    finally:
        engine.dispose()
