from __future__ import annotations

import importlib
import json
import os
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from server.app.auth.dependencies import CurrentUser, require_csrf, require_user
from server.app.auth.models import AdminAuditLog, User
from server.app.db.base import Base
from server.app.db.session import get_db
from server.app.main import create_app, get_newapi_client
from server.app.provider.newapi import NewApiCallError
from server.app.video_model_profiles import video_model_profile
from server.app.video_model_settings.models import VideoModelDurationSetting
from server.app.video_model_settings.service import (
    BOOTSTRAP_VIDEO_MODEL_DURATIONS,
    VideoModelDurationService,
    bootstrap_verified_duration_settings,
)

ADMIN = CurrentUser(
    id="duration-admin-0000000000000001",
    email="duration-admin@example.com",
    role="admin",
)
USER = CurrentUser(
    id="duration-user-00000000000000001",
    email="duration-user@example.com",
    role="user",
)


class FakeVideoCatalog:
    api_key = "must-never-leak"
    token_alias = "video-secret-alias"

    def __init__(self) -> None:
        self.fail = False
        self.models = ["omni_flash-10s", "provider-added-model"]

    def list_models(self, kind: str) -> list[str]:
        assert kind == "video"
        if self.fail:
            raise NewApiCallError("catalog secret must not leak")
        return list(self.models)

    def close(self) -> None:
        return None


@pytest.fixture
def duration_db():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        db.add_all(
            [
                User(
                    id=ADMIN.id,
                    email=ADMIN.email,
                    password_hash="hash",
                    role="admin",
                    status="active",
                ),
                User(
                    id=USER.id,
                    email=USER.email,
                    password_hash="hash",
                    role="user",
                    status="active",
                ),
            ]
        )
        bootstrap_verified_duration_settings(db)
        db.commit()
        yield db
    engine.dispose()


def _client(
    tmp_path,
    db: Session,
    catalog: FakeVideoCatalog,
    user: CurrentUser,
    *,
    csrf: bool = True,
) -> TestClient:
    app = create_app(
        db_path=tmp_path / f"workbench-{uuid.uuid4().hex}.db",
        projects_root=tmp_path / f"projects-{uuid.uuid4().hex}",
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_newapi_client] = lambda: catalog
    app.dependency_overrides[require_user] = lambda: user
    if csrf:
        app.dependency_overrides[require_csrf] = lambda: user
    else:
        app.dependency_overrides[require_csrf] = lambda: (_ for _ in ()).throw(
            HTTPException(status_code=403, detail="Invalid CSRF token")
        )
    return TestClient(app, raise_server_exceptions=False)


def test_migration_and_metadata_define_portable_constraints():
    migration = importlib.import_module(
        "server.alembic.versions.019_video_model_duration_settings"
    )

    assert migration.revision == "019"
    assert migration.down_revision == "018"
    assert all(
        "video-model" not in model_id
        for _, model_id, _ in migration._BOOTSTRAP_SETTINGS
    )
    assert set(migration._BOOTSTRAP_SETTINGS) == set(BOOTSTRAP_VIDEO_MODEL_DURATIONS)
    constraint_names = {
        constraint.name
        for constraint in VideoModelDurationSetting.__table__.constraints
    }
    assert constraint_names >= {
        "uq_video_model_duration_settings_provider_model",
        "ck_video_model_duration_settings_positive_duration",
        "ck_video_model_duration_settings_version",
    }


def test_sqlite_enforces_unique_positive_and_version_constraints(duration_db):
    duplicate = VideoModelDurationSetting(
        id=uuid.uuid4().hex,
        provider="newapi",
        model_id="omni_flash-10s",
        call_duration_seconds=10,
        version=1,
    )
    duration_db.add(duplicate)
    with pytest.raises(IntegrityError):
        duration_db.flush()
    duration_db.rollback()

    invalid = VideoModelDurationSetting(
        id=uuid.uuid4().hex,
        provider="newapi",
        model_id="invalid-duration",
        call_duration_seconds=0,
        version=0,
    )
    duration_db.add(invalid)
    with pytest.raises(IntegrityError):
        duration_db.flush()
    duration_db.rollback()


def test_admin_catalog_is_union_of_live_models_and_historical_settings(
    tmp_path, duration_db
):
    catalog = FakeVideoCatalog()
    with _client(tmp_path, duration_db, catalog, ADMIN) as client:
        response = client.get("/api/admin/video-model-duration-settings")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["catalog_refresh_status"] == "ok"
    models = {item["model_id"]: item for item in body["models"]}
    assert models["provider-added-model"]["configuration_status"] == "unconfigured"
    assert models["provider-added-model"]["catalog_status"] == "available"
    assert models["sora_v2"]["configuration_status"] == "configured"
    assert models["sora_v2"]["catalog_status"] == "missing_from_catalog"
    serialized = response.text
    assert catalog.api_key not in serialized
    assert catalog.token_alias not in serialized


def test_admin_read_and_write_require_admin_and_csrf(tmp_path, duration_db):
    catalog = FakeVideoCatalog()
    with _client(tmp_path, duration_db, catalog, USER) as client:
        read = client.get("/api/admin/video-model-duration-settings")
        write = client.put(
            "/api/admin/video-model-duration-settings/provider-added-model",
            json={
                "call_duration_seconds": 10,
                "expected_version": 0,
                "reason": "verified",
            },
        )
    with _client(tmp_path, duration_db, catalog, ADMIN, csrf=False) as client:
        no_csrf = client.put(
            "/api/admin/video-model-duration-settings/provider-added-model",
            json={
                "call_duration_seconds": 10,
                "expected_version": 0,
                "reason": "verified",
            },
        )

    assert read.status_code == 403
    assert write.status_code == 403
    assert no_csrf.status_code == 403


def test_new_model_update_immediately_creates_fixed_profile_and_audit(
    tmp_path, duration_db
):
    catalog = FakeVideoCatalog()
    with _client(tmp_path, duration_db, catalog, ADMIN) as client:
        response = client.put(
            "/api/admin/video-model-duration-settings/provider-added-model",
            json={
                "call_duration_seconds": 10,
                "expected_version": 0,
                "reason": "Provider duration verified from production output",
            },
        )
        user_catalog = client.get(
            "/api/generation/models", params={"capability": "video"}
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configuration_status"] == "configured"
    assert body["call_duration_seconds"] == 10
    assert body["version"] == 1
    assert user_catalog.status_code == 200, user_catalog.text
    effective = next(
        profile
        for profile in user_catalog.json()["profiles"]
        if profile["model_id"] == "provider-added-model"
    )
    assert effective["duration_mode"] == "fixed"
    assert effective["fixed_duration_seconds"] == 10
    assert effective["duration_configuration_status"] == "configured"
    profile = video_model_profile(
        "provider-added-model",
        "text_to_video",
        db=duration_db,
    )
    assert profile.duration_mode == "fixed"
    assert profile.fixed_duration_seconds == 10
    assert profile.duration_configuration_status == "configured"
    assert profile.contract_source == "admin_configuration"
    audit = duration_db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "video_model_duration.update"
        )
    )
    assert audit is not None
    assert audit.admin_user_id == ADMIN.id
    assert audit.before_json is None
    after = json.loads(audit.after_json)
    assert after["model_id"] == "provider-added-model"
    assert after["reason"] == "Provider duration verified from production output"
    assert after["profile_revision"] == profile.profile_revision


def test_update_changes_version_revision_and_rejects_stale_expected_version(
    tmp_path, duration_db
):
    catalog = FakeVideoCatalog()
    client = _client(tmp_path, duration_db, catalog, ADMIN)
    with client:
        created = client.put(
            "/api/admin/video-model-duration-settings/concurrent-model",
            json={
                "call_duration_seconds": 5,
                "expected_version": 0,
                "reason": "initial verification",
            },
        ).json()
        updated_response = client.put(
            "/api/admin/video-model-duration-settings/concurrent-model",
            json={
                "call_duration_seconds": 8,
                "expected_version": created["version"],
                "reason": "provider model upgraded",
            },
        )
        conflict = client.put(
            "/api/admin/video-model-duration-settings/concurrent-model",
            json={
                "call_duration_seconds": 99,
                "expected_version": created["version"],
                "reason": "stale browser tab",
            },
        )

    assert updated_response.status_code == 200, updated_response.text
    updated = updated_response.json()
    assert updated["version"] == 2
    assert updated["profile_revision"] != created["profile_revision"]
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {
        "code": "video_model_duration_version_conflict",
        "expected_version": 1,
        "current_version": 2,
    }
    persisted = VideoModelDurationService(duration_db).get(
        provider="newapi", model_id="concurrent-model"
    )
    assert persisted is not None
    assert persisted.call_duration_seconds == 8
    assert persisted.version == 2
    audits = duration_db.scalars(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "video_model_duration.update",
        )
    ).all()
    assert len(audits) == 2
    update_audit = next(audit for audit in audits if audit.before_json is not None)
    second_before = json.loads(update_audit.before_json)
    second_after = json.loads(update_audit.after_json)
    assert second_before["call_duration_seconds"] == 5
    assert second_after["call_duration_seconds"] == 8


@pytest.mark.parametrize("invalid", [0, -1, "NaN", "Infinity", "-Infinity"])
def test_write_rejects_non_finite_zero_and_negative_durations(
    tmp_path, duration_db, invalid
):
    with _client(tmp_path, duration_db, FakeVideoCatalog(), ADMIN) as client:
        response = client.put(
            "/api/admin/video-model-duration-settings/invalid-model",
            json={
                "call_duration_seconds": invalid,
                "expected_version": 0,
                "reason": "invalid value",
            },
        )

    assert response.status_code == 422
    assert (
        VideoModelDurationService(duration_db).get(
            provider="newapi", model_id="invalid-model"
        )
        is None
    )


def test_catalog_failure_returns_persisted_settings_without_deleting_them(
    tmp_path, duration_db
):
    catalog = FakeVideoCatalog()
    catalog.fail = True
    before = len(VideoModelDurationService(duration_db).list(provider="newapi"))
    with _client(tmp_path, duration_db, catalog, ADMIN) as client:
        response = client.get("/api/admin/video-model-duration-settings")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["catalog_refresh_status"] == "failed"
    assert body["catalog_error_code"] == "provider_model_catalog_unavailable"
    assert len(body["models"]) == before
    assert all(
        item["catalog_status"] == "missing_from_catalog" for item in body["models"]
    )
    assert len(VideoModelDurationService(duration_db).list(provider="newapi")) == before


def test_admin_can_delete_only_a_catalog_missing_setting(tmp_path, duration_db):
    catalog = FakeVideoCatalog()
    with _client(tmp_path, duration_db, catalog, ADMIN) as client:
        missing = VideoModelDurationService(duration_db).get(
            provider="newapi", model_id="sora_v2"
        )
        assert missing is not None
        deleted = client.request(
            "DELETE",
            "/api/admin/video-model-duration-settings/sora_v2",
            json={
                "expected_version": missing.version,
                "reason": "provider removed the model directory",
            },
        )

        available = VideoModelDurationService(duration_db).get(
            provider="newapi", model_id="omni_flash-10s"
        )
        assert available is not None
        rejected = client.request(
            "DELETE",
            "/api/admin/video-model-duration-settings/omni_flash-10s",
            json={
                "expected_version": available.version,
                "reason": "must not delete a live model",
            },
        )

    assert deleted.status_code == 204, deleted.text
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "video_model_still_in_catalog"
    assert (
        VideoModelDurationService(duration_db).get(
            provider="newapi", model_id="sora_v2"
        )
        is None
    )
    audit = duration_db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "video_model_duration.delete"
        )
    )
    assert audit is not None
    assert json.loads(audit.after_json)["reason"] == (
        "provider removed the model directory"
    )


def test_delete_requires_catalog_verification_and_matching_version(
    tmp_path, duration_db
):
    catalog = FakeVideoCatalog()
    missing = VideoModelDurationService(duration_db).get(
        provider="newapi", model_id="sora_v2"
    )
    assert missing is not None
    with _client(tmp_path, duration_db, catalog, ADMIN) as client:
        conflict = client.request(
            "DELETE",
            "/api/admin/video-model-duration-settings/sora_v2",
            json={"expected_version": missing.version + 1, "reason": "stale tab"},
        )
        catalog.fail = True
        unavailable = client.request(
            "DELETE",
            "/api/admin/video-model-duration-settings/sora_v2",
            json={"expected_version": missing.version, "reason": "catalog down"},
        )

    assert conflict.status_code == 409
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"]["code"] == (
        "provider_model_catalog_unavailable"
    )
    assert (
        VideoModelDurationService(duration_db).get(
            provider="newapi", model_id="sora_v2"
        )
        is not None
    )


POSTGRES_URL_ENV = "GENERATION_UNITS_ACCEPTANCE_DATABASE_URL"


@pytest.mark.skipif(
    not os.getenv(POSTGRES_URL_ENV),
    reason=f"set {POSTGRES_URL_ENV} to verify PostgreSQL constraints",
)
def test_postgres_constraints_and_optimistic_update_path():
    database_url = os.environ[POSTGRES_URL_ENV]
    assert "generation_units_acceptance" in database_url
    admin_engine = create_engine(database_url, isolation_level="AUTOCOMMIT")
    schema_name = f"video_model_duration_{uuid.uuid4().hex}"
    engine = None
    try:
        with admin_engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema_name}"')
        engine = create_engine(
            database_url,
            connect_args={"options": f"-csearch_path={schema_name}"},
        )
        Base.metadata.create_all(engine)
        with Session(engine, expire_on_commit=False) as db:
            db.add(
                User(
                    id=ADMIN.id,
                    email=ADMIN.email,
                    password_hash="hash",
                    role="admin",
                    status="active",
                )
            )
            bootstrap_verified_duration_settings(db)
            service = VideoModelDurationService(db)
            setting = service.update(
                provider="newapi",
                model_id="postgres-model",
                call_duration_seconds=10,
                expected_version=0,
                updated_by=ADMIN.id,
                reason="postgres verification",
            )
            db.commit()
            assert setting.version == 1
            assert (
                service.effective_profile(
                    "postgres-model", "text_to_video"
                ).fixed_duration_seconds
                == 10
            )
    finally:
        if engine is not None:
            engine.dispose()
        with admin_engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
        admin_engine.dispose()


def test_admin_range_and_discrete_duration_roundtrip(tmp_path, duration_db):
    path = "/api/admin/video-model-duration-settings/provider-added-model"
    with _client(tmp_path, duration_db, FakeVideoCatalog(), ADMIN) as client:
        for version, options in enumerate(
            [
                {
                    "duration_mode": "flexible",
                    "min_duration_seconds": 4,
                    "max_duration_seconds": 15,
                    "step_duration_seconds": 1,
                },
                {
                    "duration_mode": "supported_values",
                    "supported_duration_seconds": [5, 10],
                },
            ]
        ):
            response = client.put(
                path,
                json=dict(
                    call_duration_seconds=15,
                    expected_version=version,
                    reason="verified",
                    **options,
                ),
            )
            assert response.status_code == 200, response.text
            profile = video_model_profile(
                "provider-added-model", "text_to_video", db=duration_db
            )
            for key, value in options.items():
                assert getattr(profile, key) == response.json()[key] == value
        assert (
            client.put(
                path,
                json={
                    "call_duration_seconds": 15,
                    "expected_version": 2,
                    "reason": "invalid",
                    "duration_mode": "flexible",
                    "min_duration_seconds": 10,
                    "max_duration_seconds": 4,
                },
            ).status_code
            == 422
        )


def test_configured_modes_drive_scene_boundaries_and_ledger_schema(
    tmp_path, duration_db
):
    from schemas.artifacts import validate_artifact
    from server.app.video_model_profiles import build_generation_plan

    model = "provider-added-model"
    rule = {
        "duration_mode": "flexible",
        "call_duration_seconds": 15,
        "min_duration_seconds": 4,
        "max_duration_seconds": 15,
        "step_duration_seconds": 1,
    }
    operation = dict(
        **rule,
        verification_status="verified",
        max_narrative_beats_per_unit=4,
        supports_multi_shot_prompt=True,
        max_reference_images=4,
    )
    with _client(tmp_path, duration_db, FakeVideoCatalog(), ADMIN) as client:
        response = client.put(
            "/api/admin/video-model-duration-settings/" + model,
            json=dict(
                **rule,
                expected_version=0,
                reason="验证分模式设置",
                operation_rules={
                    "text_to_video": operation,
                    "image_to_video": dict(**operation, supports_start_frame=True),
                },
            ),
        )
        assert response.status_code == 200, response.text
        catalog = client.get(
            "/api/generation/models", params={"capability": "video"}
        ).json()
        assert {
            p["operation"] for p in catalog["profiles"] if p["model_id"] == model
        } == {"text_to_video", "image_to_video"}
    shots = [
        {
            "id": f"s{i}",
            "index": i,
            "scene_id": "渡口" if i == 1 else "值班室",
            "can_merge_with_next": True,
            "continuity": {
                "mode": "carry" if i == 5 else "cut",
                "inherit_previous_tail": i == 5,
            },
            "recommended_duration_seconds": d,
            "duration_range_seconds": [d, d],
            "prompt": action,
        }
        for i, (d, action) in enumerate(
            zip(
                [4, 3, 5, 4, 2, 3, 5, 4],
                [
                    "空泊位移向亮窗",
                    "进门",
                    "取盒",
                    "推盒",
                    "退手",
                    "辩白",
                    "反问",
                    "藏手",
                ],
                strict=True,
            ),
            1,
        )
    ]
    plan = build_generation_plan(
        storyboard={"shots": shots, "duration_policy": "strict"},
        target_duration_seconds=30,
        model_id=model,
        profile_resolver=VideoModelDurationService(duration_db).effective_profile,
    )
    validate_artifact("generation_plan", plan.model_dump(mode="json"))
    assert plan.can_generate
    a, b, c = plan.generation_units
    assert [u.requested_duration_seconds for u in (a, b, c)] == [4, 12, 14]
    assert c.source_shot_ids == ["s5", "s6", "s7", "s8"]
    assert c.predecessor_unit_id == b.id
    assert a.predecessor_unit_id is b.predecessor_unit_id is None

    from server.tests.test_api import TEST_USER
    from server.tests.test_generation_units import _project, _v2_app

    app = _v2_app(tmp_path)
    with TestClient(app) as client:
        project_id, storyboard = _project(app, client)
        for shot in shots:
            shot.update(
                episode_number=1,
                version=1,
                status="ready",
                beat=shot["prompt"],
                beat_id="beat-" + shot["id"],
            )
        storyboard.update(shots=shots, duration_policy="strict")
        store = app.state.store
        store.write_artifact(project_id, "episode_storyboard.json", storyboard)
        workflow = store.read_artifact(project_id, "creative_workflow.json")
        workflow["brief"] = {"duration_seconds": 30}
        store.write_artifact(project_id, "creative_workflow.json", workflow)
        from server.app.video_model_profiles import DurationOptions

        VideoModelDurationService(app.state.test_db).update(
            provider="newapi",
            model_id=model,
            expected_version=0,
            updated_by=TEST_USER.id,
            call_duration_seconds=15,
            options=DurationOptions(
                **{key: response.json()[key] for key in DurationOptions.model_fields}
            ),
            reason="验证请求预览",
        )
        app.state.test_db.commit()
        endpoint = f"/api/projects/{project_id}/generation-plan"
        preview = client.post(
            endpoint + "/preview",
            json={"video_model": model, "shot_ids": [shot["id"] for shot in shots]},
        )
        assert preview.status_code == 200, preview.text
        body = preview.json()
        validate_artifact("generation_plan", body)
        assert body["can_generate"], body["issues"]
        assert [
            unit["requested_duration_seconds"] for unit in body["generation_units"]
        ] == [4, 12, 14]
        assert "接力" in body["generation_units"][1]["group_reason"]
        assert "承接" in body["generation_units"][2]["group_reason"]
        requests = client.get(f"{endpoint}/{body['id']}/requests").json()["requests"]
        assert [request["status"] for request in requests] == [
            "ready",
            "ready",
            "waiting_dependency",
        ]
        assert [request["seconds"] for request in requests] == ["4", "12", "14"]
        assert requests[2]["predecessor_unit_id"] == requests[1]["unit_id"]
        assert "推盒" not in requests[2]["prompt"]
        assert requests[2]["prompt"].count("退手") == 1


def test_catalog_range_accepts_only_supported_admin_rules(tmp_path, duration_db):
    model = "Dreamina Seedance 2.6 flash"
    catalog = FakeVideoCatalog()
    catalog.models = [model]
    path = "/api/admin/video-model-duration-settings"
    with _client(tmp_path, duration_db, catalog, ADMIN) as client:
        baseline = client.get(path).json()["models"][0]
        assert baseline["version"] == 1
        assert baseline["duration_mode"] == "flexible"
        assert baseline["min_duration_seconds"] == 4
        assert baseline["max_duration_seconds"] == 30
        assert baseline["call_duration_seconds"] == 5
        rule = dict(
            duration_mode="flexible",
            call_duration_seconds=15,
            min_duration_seconds=4,
            max_duration_seconds=15,
            step_duration_seconds=1,
        )
        body = dict(
            **rule,
            expected_version=1,
            reason="verified",
            operation_rules={
                "image_to_video": dict(
                    call_duration_seconds=8,
                    verification_status="verified",
                    supports_start_frame=True,
                )
            },
        )
        route = path + "/" + model
        assert (
            client.put(route, json={**body, "step_duration_seconds": 0.5}).status_code
            == 422
        )
        response = client.put(route, json=body)
        assert response.status_code == 200, response.text
        assert response.json()["version"] == 2
        assert client.put(route, json=body).status_code == 409
        profile = video_model_profile(model, "text_to_video", db=duration_db)
        assert profile.max_duration_seconds == 15
        assert profile.contract_source == "admin_configuration"
        assert (
            video_model_profile(
                model, "image_to_video", db=duration_db
            ).fixed_duration_seconds
            == 8
        )
        assert profile.profile_revision != baseline["profile_revision"]


def test_catalog_duration_modes_and_transport_contracts():
    from server.app.openmontage_runner import (
        VideoModelInputError,
        prepare_video_generation_request,
    )

    def request(model, seconds, **kwargs):
        return json.loads(
            prepare_video_generation_request(
                model=model,
                seconds=seconds,
                size="720x1280",
                prompt="sample",
                aspect_ratio="9:16",
                **kwargs,
            ).content
        )

    h3 = "MiniMax H3 30s 按次"
    profile = video_model_profile(h3, "text_to_video")
    assert profile.duration_mode == "supported_values"
    assert profile.supported_duration_seconds[-3:] == [15, 20, 30]
    with pytest.raises(VideoModelInputError):
        request(h3, 16)
    assert request(h3, 20, images=["ref"])["input_reference"] == ["ref"]
    fixed = "Minimax-H3-768p-933-10s"
    assert video_model_profile(fixed, "text_to_video").fixed_duration_seconds == 10
    assert request(fixed, 10, images=["ref"]) == dict(
        model=fixed, prompt="sample", aspect_ratio="9:16", images=["ref"]
    )
    pair = request(
        "Dreamina Seedance 2.0",
        8,
        images=["same", "same"],
        operation="first_last_frame_to_video",
    )
    assert pair["mode"] == "first-last-frame"
    assert pair["input_reference"] == ["same", "same"]
    assert pair["seconds"] == "8"


def test_lumen_admin_changes_fixed_duration_for_both_operations(tmp_path, duration_db):
    from server.app.openmontage_runner import prepare_video_generation_request
    from server.app.video_catalog import LUMEN_H3_STITCH

    catalog = FakeVideoCatalog()
    catalog.models = [LUMEN_H3_STITCH]
    path = "/api/admin/video-model-duration-settings"
    with _client(tmp_path, duration_db, catalog, ADMIN) as client:
        base = client.get(path).json()["models"][0]
        assert base["duration_mode"] == "fixed" and base["call_duration_seconds"] == 16
        route = path + "/" + LUMEN_H3_STITCH
        body = dict(expected_version=base["version"], reason="Test fixed duration")
        for duration in [15, 16.5, 31]:
            assert client.put(route, json=dict(body, call_duration_seconds=duration)).status_code == 422
        for duration in [20, 30, 16]:
            result = client.put(route, json=dict(body, call_duration_seconds=duration))
            assert result.status_code == 200, result.text
            body["expected_version"] = result.json()["version"]
            for op in ("text_to_video", "image_to_video"):
                profile = video_model_profile(LUMEN_H3_STITCH, op, db=duration_db)
                assert profile.fixed_duration_seconds == duration
                assert profile.supports_start_frame == (op == "image_to_video")
                req = prepare_video_generation_request(
                    model=profile.model_id, seconds=profile.fixed_duration_seconds,
                    prompt="offline", size="720x1280", operation=op,
                )
                assert json.loads(req.content)["seconds"] == str(duration)
