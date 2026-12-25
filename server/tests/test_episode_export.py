import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from server.app.auth.dependencies import CurrentUser, require_user
from server.app.projects.models import (
    EpisodeCharge,
    EpisodeItem,
    EpisodeRun,
    ProjectRecord,
)
from server.app.wallet.models import WalletEntry
from server.tests.test_api import TEST_USER, create_app
from server.tests.test_wallet_service import make_child


@pytest.fixture
def delivery(tmp_path):
    app = create_app(
        db_path=tmp_path / "export.db", projects_root=tmp_path / "projects"
    )
    db, store = app.state.test_db, app.state.store
    run = EpisodeRun(
        id="b" * 32,
        owner_user_id=TEST_USER.id,
        idempotency_key="export-run",
        fingerprint="c" * 64,
        status="complete",
        options={
            "project_title": "夜车",
            "budget_units": 400,
            "template_versions": {"17": "2.0"},
        },
    )
    db.add(run)
    db.flush()
    for i in (3, 2, 1):
        pid = f"0000000000004000800000000000000{i}"
        db.add(
            EpisodeItem(
                project_id=pid,
                run_id=run.id,
                position=i - 1,
                title="../../night",
                script="private script",
                stage="draft" if i == 2 else "complete",
                details={"plan_id": "v1"},
            )
        )
        if i == 2:
            continue
        db.add(
            ProjectRecord(
                id=pid,
                owner_user_id=TEST_USER.id,
                title="夜车",
                mode="short_drama",
                project_type="single_video",
            )
        )
        final = store.project_dir(pid) / "renders/final.mp4"
        store.write_artifact(
            pid,
            "render_report.json",
            {"outputs": [{"path": str(final) if i == 3 else "renders/final.mp4"}]},
        )
        store.write_artifact(
            pid,
            "render_plan.json",
            {
                "project_id": pid,
                "storyboard_revision": "v3",
                "clips": [
                    {
                        "generation_unit_id": "unit-one",
                        "generation_unit_revision": 2,
                        "source_path": "private path",
                    }
                ],
            },
        )
        final.write_bytes(bytes([i]) * (1024 * 1024 + 7))
        if i == 1:
            final.with_suffix(".srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nHello\n"
            )
        if i == 3:
            (store.project_dir(pid) / "assets/subtitles.srt").write_text(
                "existing subtitle"
            )
    db.flush()
    job = make_child(
        user_id=TEST_USER.id,
        project_id="00000000000040008000000000000001",
        job_id="d" * 32,
        quote_id="quote",
    )
    db.add(job)
    db.flush()
    db.add(EpisodeCharge(job_id=job.id, run_id=run.id))
    db.add(
        WalletEntry(
            id="e" * 32,
            wallet_id="a" * 32,
            user_id=TEST_USER.id,
            amount_units=-42,
            balance_after_units=100,
            kind="consume",
            source_type="generation_job",
            source_id=job.id,
            idempotency_key="consumed",
        )
    )
    db.commit()
    with TestClient(app) as client:
        yield (
            client,
            run,
            f"/api/episode-runs/{run.id}/export",
            store.project_dir("00000000000040008000000000000001"),
        )


def test_export_includes_only_finished_episodes_and_closes_tempfile(
    delivery, monkeypatch
):
    from server.app.projects import episode_export

    client, run, url, _ = delivery
    files = []
    temporary = episode_export.TemporaryFile

    def track():
        files.append(temporary())
        return files[-1]

    monkeypatch.setattr(episode_export, "TemporaryFile", track)
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert int(response.headers["content-length"]) == len(response.content)
    assert files[0].closed
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "episode-001.mp4",
            "episode-001.srt",
            "episode-003.mp4",
            "episode-003.srt",
            "manifest.json",
            "review.json",
        ]
        assert archive.read("episode-003.mp4") == b"\x03" * (1024 * 1024 + 7)
        assert b"Hello" in archive.read("episode-001.srt")
        manifest = json.loads(archive.read("manifest.json"))
        assert b"private" not in archive.read("manifest.json")
        assert manifest["budget_units"] == 400 and manifest["spent_units"] == 42
        assert manifest["template_versions"] == run.options["template_versions"]
        assert [e["spent_units"] for e in manifest["episodes"]] == [42, 0]
        assert manifest["episodes"][0]["units"][0]["generation_unit_revision"] == 2
        assert all(
            e["verdict"] == "未核验"
            for e in json.loads(archive.read("review.json"))["episodes"]
        )
    assert not client.app.state.fake_newapi.execute_calls


def test_export_guards_run_and_child_ownership(delivery):
    client, run, url, _ = delivery
    db = client.app.state.test_db
    client.app.dependency_overrides[require_user] = lambda: CurrentUser(
        id="f" * 32, email="other@example.org", role="user"
    )
    assert client.get(url).status_code == 404
    client.app.dependency_overrides[require_user] = lambda: TEST_USER
    run.status = "paused"
    db.commit()
    assert client.get(url).status_code == 409
    run.status = "complete"
    db.get(ProjectRecord, "00000000000040008000000000000001").owner_user_id = "f" * 32
    db.commit()
    assert client.get(url).status_code == 409


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "symlink",
        "directory",
        "subtitle",
        "traversal",
        "hardlink",
        "artifact",
    ],
)
def test_export_rejects_unsafe_or_missing_file(delivery, case, tmp_path):
    client, _, url, root = delivery
    final = root / "renders/final.mp4"
    other = tmp_path / "external.mp4"
    other.write_bytes(b"private")
    if case == "missing":
        final.unlink()
    elif case == "symlink":
        final.unlink()
        final.symlink_to(other)
    elif case == "hardlink":
        final.unlink()
        final.hardlink_to(other)
    elif case == "directory":
        target = final.parent.rename(root / "other")
        final.parent.symlink_to(target, target_is_directory=True)
    elif case == "subtitle":
        final.with_suffix(".vtt").symlink_to(other)
    elif case == "artifact":
        report = root / "artifacts/render_report.json"
        report.symlink_to(report.rename(root / "other.json"))
    else:
        client.app.state.store.write_artifact(
            root.name,
            "render_report.json",
            {"outputs": [{"path": "renders/../renders/final.mp4"}]},
        )
    response = client.get(url)
    assert response.status_code == 409
    assert b"private" not in response.content


@pytest.mark.asyncio
async def test_disconnect_closes_archive():
    from server.app.projects.episode_export import _Download

    stream = BytesIO()
    stream.write(b"zip")
    response = _Download(stream, "d" * 32)

    async def disconnect(_message):
        raise RuntimeError("client disconnected")

    with pytest.raises(RuntimeError, match="client disconnected"):
        await response(
            {"type": "http", "asgi": {"spec_version": "2.4"}}, None, disconnect
        )
    assert stream.closed


def test_export_uncapped_run_keeps_actual_expense(delivery):
    client, run, url, _ = delivery
    run.options = {k: v for k, v in run.options.items() if k != "budget_units"}
    client.app.state.test_db.commit()
    with ZipFile(BytesIO(client.get(url).content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["budget_units"] is None
        assert manifest["spent_units"] == 42
