"""Cross-import continuity uses verified media from the same account and script."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.app.assets.models import MediaAsset, MediaAssetProjectLink
from server.app.projects.models import EpisodeItem, EpisodeRun, ProjectRecord
from server.app.projects.shared_assets import import_catalog, reuse_import_references
from server.tests.test_api import (
    TEST_USER,
    _create_project_with_fake_generator,
    _wait_project_task,
    create_app,
)
from server.tests.test_episode_runs import payload, wait_run

SCRIPT = "雨夜，Lin 在巷口捡起一封信。"
TITLE = "夜信 · 第 1 集"
CONTEXT = "故事发生在盛夏。"
INFO = {"cast": "Lin 是调查员。", "outline": "一封来自明天的信。", "notes": ""}
OPTIONS = {"style": "冷色雨夜", "ratio": "9:16", "script_info": INFO}


def _episode(db, pid, *, previous):
    run = EpisodeRun(
        id=("a" if previous else "b") * 32, owner_user_id=TEST_USER.id,
        idempotency_key=f"import-{pid}", fingerprint="c" * 64,
        options={**OPTIONS, "references": True, "reuse_import_assets": not previous},
        status="paused",
    )
    db.add(run)
    db.flush()
    row = EpisodeItem(
        project_id=pid, run_id=run.id, position=0, title=TITLE,
        script=SCRIPT + "\n远处传来钟声。" if previous else SCRIPT,
        stage="videos" if previous else "review",
        details={"script_context": CONTEXT, **({"original_script": SCRIPT} if previous else {})},
    )
    db.add(row)
    db.commit()
    return run, row


def _project(client, label, *, previous):
    pid = _create_project_with_fake_generator(client)["project"]["id"]
    store = client.app.state.store
    library = store.read_asset_library(pid)
    record = next(a for a in library if a["label"] == label)
    if previous:
        response = client.post(f"/api/projects/{pid}/images/generate", json={
            "label": label, "kind": record["kind"], "prompt": record["prompt"],
            "resource_ids": [record["id"]],
        })
        assert response.status_code == 202, response.text
        _wait_project_task(client, pid, response.json()["task_id"], {"complete"})
        library = store.read_asset_library(pid)
        record = next(a for a in library if a["label"] == label)
        record["description"] = "旧项目的定妆说明"
    else:
        record["prompt"] = "保留原造型，新导演使用另一种构图。"
    if record["kind"] == "character":
        record.update(character_id="c1", look_id="red-coat")
    store.write_asset_library(pid, library)
    run, row = _episode(client.app.state.test_db, pid, previous=previous)
    return SimpleNamespace(pid=pid, library=library, record=record, run=run, row=row)


@pytest.fixture
def client(tmp_path):
    app = create_app(db_path=tmp_path / "db", projects_root=tmp_path / "projects")
    with TestClient(app) as session:
        yield session
        assert all(kind in ("text", "image") for kind, _ in app.state.fake_newapi.execute_calls)


@pytest.fixture
def pair(client):
    old = _project(client, "Lin", previous=True)
    new = _project(client, "Lin", previous=False)
    app = client.app
    db, store = app.state.test_db, app.state.store
    args = (db, store, new.run.id, new.pid)
    before = list(app.state.fake_newapi.execute_calls)
    yield old, new, args
    assert app.state.fake_newapi.execute_calls == before


@pytest.mark.parametrize("completed", [True, False])
def test_exact_identity_survives_new_resource_ids_and_generated_prompt_changes(pair, completed):
    old, new, args = pair
    db, store, _, _ = args
    if completed:
        old.run.status = old.row.stage = "complete"
        db.commit()
    old.record.update(id="old-id", version=3)
    store.write_asset_library(old.pid, old.library)
    assert import_catalog(*args) == [{
        "id": "old-id", "kind": "character", "label": "Lin",
        "character_id": "c1", "look_id": "red-coat", "description": "旧项目的定妆说明",
    }]
    assert reuse_import_references(*args) == [new.record["id"]]
    assert reuse_import_references(*args) == []
    bound = next(a for a in store.read_asset_library(new.pid) if a["label"] == "Lin")
    assert bound["status"] == "ready" and bound["version"] == 2
    assert bound["shot_ids"] == new.record["shot_ids"]
    assert bound["media_asset_id"] == old.record["media_asset_id"]
    link = db.get(MediaAssetProjectLink, (bound["media_asset_id"], new.pid))
    assert link.storage_path == bound["reference_images"][0]
    original = store.project_dir(old.pid) / old.record["reference_images"][0]
    local = store.project_dir(new.pid) / link.storage_path
    assert local.read_bytes() == original.read_bytes() and not local.samefile(original)
    assert store.read_asset_library(old.pid) == old.library


def test_requires_opt_in_same_import_identity_and_ownership_at_every_level(pair):
    old, new, args = pair
    db, store, _, _ = args
    other = "f" * 32
    assert import_catalog(*args)
    source = db.get(MediaAsset, old.record["media_asset_id"])
    for obj, field, replacement in [
        (new.run, "options", {**new.run.options, "reuse_import_assets": False}),
        (old.run, "options", {**old.run.options, "style": "水彩"}),
        (old.run, "options", {**old.run.options, "ratio": "16:9"}),
        (old.run, "options", {**old.run.options, "script_info": {**INFO, "cast": "陌生人"}}),
        (old.row, "details", {**old.row.details, "script_context": "冬夜"}),
        (old.row, "details", {**old.row.details, "original_script": "另一份剧本"}),
        (old.row, "title", "另一部戏 · 第 1 集"),
        (old.row, "position", 1),
        (old.row, "stage", "images"),
        (old.run, "status", "running"),
        (old.run, "owner_user_id", other),
        (db.get(ProjectRecord, old.pid), "owner_user_id", other),
        (db.get(ProjectRecord, new.pid), "owner_user_id", other),
        (source, "owner_user_id", other),
        (source, "status", "stale"),
    ]:
        original = getattr(obj, field)
        setattr(obj, field, replacement)
        db.flush()
        assert import_catalog(*args) == [], (field, replacement)
        assert reuse_import_references(*args) == [], (field, replacement)
        setattr(obj, field, original)
        db.flush()
    assert import_catalog(db, store, old.run.id, new.pid) == []
    assert store.read_asset_library(new.pid) == new.library


def test_exclude_review_tail_invalid_records_missing_files_and_symlinks(pair):
    old, new, args = pair
    _, store, _, _ = args
    frozen = dict(old.record)
    for changes in [
        {"reference_purpose": "review"}, {"needs_review": True},
        {"source_type": "video_frame"}, {"status": "stale"}, {"version": 1},
        {"look_id": None}, {"character_id": None}, {"generation_job_id": "d" * 32},
        {"prompt": "与真实来源不同的提示词"}, {"reference_images": ["assets/images/unrelated.png"]},
    ]:
        old.record.clear()
        old.record.update(frozen, **changes)
        store.write_asset_library(old.pid, old.library)
        assert import_catalog(*args) == [], changes
        assert reuse_import_references(*args) == [], changes
    old.record.clear()
    old.record.update(frozen)
    store.write_asset_library(old.pid, old.library)
    original = store.project_dir(old.pid) / old.record["reference_images"][0]
    backup = original.rename(original.with_suffix(".backup"))
    assert import_catalog(*args) == [] and reuse_import_references(*args) == []
    original.symlink_to(backup)
    assert import_catalog(*args) == [] and reuse_import_references(*args) == []
    assert store.read_asset_library(new.pid) == new.library


def test_no_rebinding_changed_looks_modified_targets_or_existing_references(pair):
    old, new, args = pair
    _, store, _, _ = args
    frozen = dict(new.record)
    for changes in [
        {"character_id": "other"}, {"look_id": "uniform"}, {"label": "Lin · 少年"},
        {"kind": "prop"}, {"version": 2}, {"reference_purpose": "review"},
        {"needs_review": True}, {"reference_images": ["assets/images/own.png"]},
    ]:
        new.record.clear()
        new.record.update(frozen, **changes)
        store.write_asset_library(new.pid, new.library)
        assert reuse_import_references(*args) == [], changes
        assert store.read_asset_library(new.pid) == new.library


def test_duplicate_identity_in_either_project_prevents_guessing(pair):
    old, new, args = pair
    _, store, _, _ = args
    for project in [old, new]:
        duplicate = {**project.record, "id": "second-copy"}
        store.write_asset_library(project.pid, [*project.library, duplicate])
        assert reuse_import_references(*args) == []
        store.write_asset_library(project.pid, project.library)


@pytest.mark.parametrize("label", ["rainy alley", "envelope"])
def test_director_only_receives_public_reference_fields_and_worker_reuses_media(client, label):
    old = _project(client, label, previous=True)
    app = client.app
    api = app.state.fake_newapi
    execute_fake = api.execute_quoted
    calls = []

    def director_only(kind, alias, request, quote):
        assert kind == "text" and request.path == "/v1/chat/completions"
        calls.append(json.loads(request.content)["messages"][1]["content"])
        return execute_fake(kind, alias, request, quote)

    api.execute_quoted = director_only
    response = client.post("/api/episode-runs", json=payload(
        episodes=[{"title": TITLE, "script": SCRIPT, "context": CONTEXT}],
        reuse_import_assets=True, auto=False, **OPTIONS,
    ))
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"], {"review", "attention"})
    assert run["status"] == "review", run
    assert len(calls) == 1
    context = json.loads(calls[0].split("本集可见的已确认设定：", 1)[1].splitlines()[0])
    assert context["imported_assets"] == [{
        "id": old.record["id"], "kind": old.record["kind"], "label": label,
        "description": old.record["description"],
    }]
    episode = run["episodes"][0]
    assert episode["reused_assets"] == [old.record["id"]]
    assets = app.state.store.read_asset_library(episode["project_id"])
    bound = next(a for a in assets if a["label"] == label)
    assert bound["media_asset_id"] == old.record["media_asset_id"]
    assert app.state.test_db.get(EpisodeRun, old.run.id).status == "paused"
