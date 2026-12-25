from fastapi.testclient import TestClient

from server.app.projects.models import EpisodeItem, EpisodeRun
from server.tests.test_api import (
    TEST_USER,
    _create_project_with_fake_generator,
    _wait_project_task,
    create_app,
)


def test_reuse_prior_episode_locks_and_verified_media(tmp_path):
    from server.app.projects.shared_assets import reuse_references, shared_bible

    app = create_app(db_path=tmp_path / "test.db", projects_root=tmp_path / "projects")
    db, store = app.state.test_db, app.state.store
    with TestClient(app) as client:
        first, second = [
            _create_project_with_fake_generator(client)["project"]["id"]
            for _ in range(2)
        ]
        run = EpisodeRun(
            id="a" * 32,
            owner_user_id=TEST_USER.id,
            idempotency_key="a",
            fingerprint="b" * 64,
            options={"budget_units": 100_000_000},
            status="review",
        )
        db.add(run)
        for i, pid in enumerate([first, second]):
            db.add(
                EpisodeItem(
                    project_id=pid,
                    run_id=run.id,
                    position=i,
                    title=f"ep{i}",
                    script="Lin waits.",
                    stage="review",
                )
            )
        db.commit()
        assert shared_bible(db, store, run.id, first) == {}
        shared = shared_bible(db, store, run.id, second)
        assert [c["name"] for c in shared["characters"]] == ["Lin"]
        assert "role" not in shared["characters"][0] and "worldview" not in shared
        target = next(
            a for a in store.read_asset_library(second) if a["label"] == "Lin"
        )
        leader = db.get(EpisodeItem, first)
        leader.stage = "images"
        db.commit()
        waiting = set()
        assert reuse_references(db, store, run.id, first, waiting=waiting) == []
        assert not waiting
        assert reuse_references(db, store, run.id, second, waiting=waiting) == []
        assert target["id"] in waiting
        leader.error = "生成失败"
        db.commit()
        waiting.clear()
        assert reuse_references(db, store, run.id, second, waiting=waiting) == []
        assert not waiting
        leader.error = None
        db.commit()
        accepted = client.post(
            f"/api/projects/{first}/images/generate",
            json={
                "prompt": target["prompt"],
                "label": target["label"],
                "kind": "character",
                "resource_ids": [target["id"]],
            },
        )
        assert accepted.status_code == 202, accepted.text
        _wait_project_task(client, first, accepted.json()["task_id"], {"complete"})
        before = len(app.state.fake_newapi.execute_calls)
        assert reuse_references(db, store, "f" * 32, second) == []
        source = store.read_asset_library(first)
        asset = next(a for a in source if a["id"] == target["id"])
        # Matching names, prompts and local resource IDs cannot override a
        # different role or costume in another episode.
        for key in ("character_id", "look_id"):
            original_key = asset.get(key)
            asset[key] = "another-id"
            store.write_asset_library(first, source)
            assert reuse_references(db, store, run.id, second) == []
            if original_key is None:
                del asset[key]
            else:
                asset[key] = original_key
        asset["version"] += 1
        store.write_asset_library(first, source)
        assert reuse_references(db, store, run.id, second) == []
        asset["version"] -= 1
        store.write_asset_library(first, source)
        original = store.project_dir(first) / asset["reference_images"][0]
        backup = original.rename(original.with_suffix(".backup"))
        assert reuse_references(db, store, run.id, second) == []
        original.symlink_to(backup)
        assert reuse_references(db, store, run.id, second) == []
        original.unlink()
        backup.rename(original)
        assert reuse_references(db, store, run.id, second) == [target["id"]]
        assert reuse_references(db, store, run.id, second) == []
        bound = next(
            a for a in store.read_asset_library(second) if a["id"] == target["id"]
        )
        assert (
            store.project_dir(second) / bound["reference_images"][0]
        ).read_bytes() == original.read_bytes()
        assert bound["shot_ids"] == target["shot_ids"]
        assert len(app.state.fake_newapi.execute_calls) == before
