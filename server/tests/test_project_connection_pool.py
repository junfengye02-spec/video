"""Exercise bounded readers with actual SQLite checkouts and no external services."""

import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from server.app import main, openmontage_runner
from server.app.core.config import AppSettings, get_settings
from server.app.db.session import create_engine_and_session_factory, get_db
from server.tests.test_api import create_app


@asynccontextmanager
async def _project(tmp_path, *, pool_size):
    app = create_app(db_path=tmp_path / "workbench.db", projects_root=tmp_path / "projects")
    engine = create_engine(
        app.state.test_db_engine.url,
        pool_size=pool_size,
        max_overflow=0,
        pool_timeout=0.1,
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = app.dependency_overrides[get_settings]().model_copy(
        update={"database_pool_size": pool_size, "database_max_overflow": 0}
    )

    def database():
        with factory() as db:
            yield db

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = database
    try:
        async with httpx.AsyncClient(
            base_url="http://testserver", transport=httpx.ASGITransport(app=app)
        ) as client:
            draft = await client.post(
                "/api/projects", json={"title": "Readers", "project_type": "single_video"}
            )
            assert draft.status_code == 200, draft.text
            project_id = draft.json()["project"]["id"]
            yield app, client, project_id, engine
    finally:
        engine.dispose()
        app.state.test_db.close()
        app.state.test_db_engine.dispose()


@pytest.mark.asyncio
async def test_slow_range_requests_wait_before_checking_out_database(tmp_path, monkeypatch):
    async with _project(tmp_path, pool_size=3) as (app, client, pid, engine):
        media = app.state.store.project_dir(pid) / "assets/video/demo.mp4"
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"0123456789")
        original = main.FileResponse._handle_single_range
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_send(*args, **kwargs):
            started.set()
            await release.wait()
            return await original(*args, **kwargs)

        monkeypatch.setattr(main.FileResponse, "_handle_single_range", slow_send)
        readers = [
            asyncio.create_task(
                client.get(
                    f"/api/projects/{pid}/media/assets/video/demo.mp4",
                    headers={"Range": "bytes=2-5"},
                )
            )
            for _ in range(10)
        ]
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            # The stream retains its ownership lock, while another connection
            # remains available to the worker and a third serves the snapshot.
            with engine.connect():
                snapshot = await client.get(f"/api/projects/{pid}")
                assert snapshot.status_code == 200, snapshot.text
                assert engine.pool.checkedout() == 2
        finally:
            release.set()
            responses = await asyncio.wait_for(asyncio.gather(*readers), timeout=4)
        assert all(r.status_code == 206 and r.content == b"2345" for r in responses)
        assert engine.pool.checkedout() == 0


@pytest.mark.asyncio
async def test_sse_worker_can_start_with_a_single_connection(tmp_path):
    async with _project(tmp_path, pool_size=1) as (_, client, pid, engine):
        response = await client.post(
            f"/api/projects/{pid}/inspiration/chat",
            headers={"Accept": "text/event-stream"},
            json={"messages": [{"role": "user", "content": "A letter from tomorrow."}]},
        )
        assert "event: done" in response.text, response.text
        assert engine.pool.checkedout() == 0


@pytest.mark.asyncio
async def test_real_pool_timeout_is_retryable_and_does_not_leak_db_details(tmp_path):
    async with _project(tmp_path, pool_size=1) as (_, client, pid, engine):
        with engine.connect():
            response = await client.get(f"/api/projects/{pid}")
            assert response.status_code == 503
            assert response.headers["retry-after"] == "2"
            assert response.json() == {"code": "database_busy"}
        assert (await client.get(f"/api/projects/{pid}")).status_code == 200


@pytest.mark.asyncio
async def test_polling_probes_once_per_file_version_and_retries_failures(tmp_path, monkeypatch):
    async with _project(tmp_path, pool_size=2) as (app, client, pid, _):
        calls = []

        def probe(path):
            calls.append(path)
            if len(calls) == 1:
                raise OSError("file not ready")
            if path.read_bytes() == b"original":
                return {"video_width": 720, "video_height": 1280}
            return {"video_width": 1280, "video_height": 720}

        monkeypatch.setattr(openmontage_runner, "probe_media", probe)
        store = app.state.store
        media = store.project_dir(pid) / "assets/video/demo.mp4"
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"original")
        store.write_artifact(pid, "episode_storyboard.json", {"shots": [{
            "id": "s1", "index": 1, "status": "complete", "aspect_ratio": "9:16",
            "output_path": "assets/video/demo.mp4",
        }]})
        for expected_calls in (1, 2, 2):
            snapshot = await client.get(f"/api/projects/{pid}")
            assert snapshot.json()["production"]["shot_summary"]["reusable"] == 1
            assert len(calls) == expected_calls
        replacement = media.with_suffix(".new")
        replacement.write_bytes(b"replaced")
        replacement.replace(media)
        snapshot = await client.get(f"/api/projects/{pid}")
        assert snapshot.json()["production"]["shot_summary"]["reusable"] == 0
        assert len(calls) == 3


def test_postgres_checkout_limits_are_applied_without_opening_a_connection():
    settings = AppSettings(
        _env_file=None, environment="test", auth_hmac_secret="x" * 32,
        database_url="postgresql+psycopg://localhost/test",
        database_pool_size=7, database_max_overflow=0, database_pool_timeout_seconds=4,
    )
    engine, _ = create_engine_and_session_factory(settings)
    try:
        assert engine.pool.size() == 7
        assert engine.pool.timeout() == 4
        assert engine.pool.checkedout() == 0
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_async_writer_can_wait_for_a_range_stream_to_release_ownership(tmp_path, monkeypatch):
    import threading

    async with _project(tmp_path, pool_size=3) as (app, client, pid, engine):
        plan = (await client.get(f"/api/projects/{pid}")).json()["continuity_plan"]
        media = app.state.store.project_dir(pid) / "assets/video/demo.mp4"
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"0123456789")
        stream_started = asyncio.Event()
        release = asyncio.Event()
        finished = threading.Event()
        loop = asyncio.get_running_loop()
        send_range = main.FileResponse._handle_single_range
        lock = main.ProjectRepository.require_owned_for_update

        async def slow_send(*args, **kwargs):
            stream_started.set()
            await release.wait()
            return await send_range(*args, **kwargs)

        def wait_for_reader(*args, **kwargs):
            # Emulate PostgreSQL waiting for the reader's FOR SHARE to end.
            loop.call_soon_threadsafe(release.set)
            assert finished.wait(2), "synchronous FOR UPDATE blocked the reader's event loop"
            return lock(*args, **kwargs)

        monkeypatch.setattr(main.FileResponse, "_handle_single_range", slow_send)
        monkeypatch.setattr(main.ProjectRepository, "require_owned_for_update", wait_for_reader)
        reader = asyncio.create_task(
            client.get(
                f"/api/projects/{pid}/media/assets/video/demo.mp4",
                headers={"Range": "bytes=2-5"},
            )
        )
        reader.add_done_callback(lambda _: finished.set())
        try:
            await asyncio.wait_for(stream_started.wait(), timeout=2)
            writer = await client.patch(f"/api/projects/{pid}/continuity", json=plan)
            assert writer.status_code == 200, writer.text
        finally:
            release.set()
            assert (await reader).status_code == 206
        assert engine.pool.checkedout() == 0
