import time

from fastapi.testclient import TestClient

from server.tests.test_api import create_app


def payload(**changes):
    return {
        "idempotency_key": "same-start-click",
        "episodes": [{"title": "夜车", "script": "站台上，一名乘客挥手。"}],
        "style": "雨夜",
        "text_model": "gpt-5.5",
        "video_model": "omni_flash-10s",
        "image_model": "gpt-image-2",
        "auto": False,
        "budget_units": 100_000_000,
        **changes,
    }


def wait_run(client, run_id, states):
    for _ in range(160):
        result = client.get(f"/api/episode-runs/{run_id}").json()
        if result["status"] in states:
            return result
        time.sleep(0.1)
    raise AssertionError(result)


def test_review_run_continues_without_browser_and_deduplicates(tmp_path):
    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    with TestClient(app) as client:
        response = client.post("/api/episode-runs", json=payload())
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        assert client.post("/api/episode-runs", json=payload()).json()["id"] == run_id
        assert (
            client.post("/api/episode-runs", json=payload(style="新设定")).status_code
            == 409
        )
        run = wait_run(client, run_id, {"review", "attention"})
        assert run["status"] == "review", run
        episode = run["episodes"][0]
        project = client.get("/api/projects/" + episode["project_id"]).json()
        assert project["creative_workflow"]["phase"] == "plan_review"
        assert project["series_bible"]["project_brief"] == "站台上，一名乘客挥手。"
        assert len(client.get("/api/projects").json()["projects"]) == 1
        assert client.get("/api/episode-runs").json()["runs"][0]["id"] == run_id
        assert (
            client.post(f"/api/episode-runs/{run_id}/cancel").json()["status"]
            == "cancelled"
        )


def test_budget_blocks_provider_before_first_request(tmp_path):
    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    with TestClient(app) as client:
        run = client.post("/api/episode-runs", json=payload(budget_units=1)).json()
        result = wait_run(client, run["id"], {"attention", "review"})
        assert result["status"] == "attention", result
        assert result["spent_units"] == result["held_units"] == 0
        assert not app.state.fake_newapi.execute_calls


def test_run_reopens_after_application_restart_and_respects_ownership(tmp_path):
    from server.app.auth.dependencies import CurrentUser, require_csrf, require_user

    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    with TestClient(app) as client:
        initial = client.post(
            "/api/episode-runs",
            json=payload(
                episodes=[{"title": f"夜车 {i}", "script": "站台。"} for i in range(3)]
            ),
        ).json()
        url = "/api/episode-runs/" + initial["id"]
        assert client.post(url + "/pause").json()["status"] == "paused"
    with TestClient(app) as client:
        assert client.get(url).json()["status"] == "paused"
        assert client.post(url + "/resume").status_code == 200
        result = wait_run(client, initial["id"], {"review", "attention"})
        assert result["status"] == "review", result
        assert len({r["project_id"] for r in result["episodes"]}) == 3
        other = CurrentUser(id="f" * 32, email="other@example.org", role="user")
        app.dependency_overrides[require_csrf] = app.dependency_overrides[
            require_user
        ] = lambda: other
        assert client.get(url).status_code == 404
        assert client.post(url + "/cancel").status_code == 404
        assert client.get("/api/episode-runs").json()["runs"] == []


def test_automatic_run_reaches_video_queue(tmp_path, monkeypatch):
    from server.tests import test_api
    from server.tests.test_generation_units import _v2_app

    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    for i, shot in enumerate(sample["storyboard"]["shots"]):
        shot.update(
            scene_id=f"scene-{i}", recommended_duration_seconds=4, source_paragraphs=[1]
        )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    with TestClient(app) as client:
        run = client.post(
            "/api/episode-runs",
            json=payload(auto=True, references=False, allow_longer=True),
        )
        assert run.status_code == 202, run.text
        url = "/api/episode-runs/" + run.json()["id"]
        for _ in range(125):
            result = client.get(url).json()
            episode = result["episodes"][0]
            if episode["stage"] == "videos" and episode["task_id"]:
                break
            if episode["error"]:
                break
            time.sleep(0.1)
        assert episode["stage"] == "videos" and episode["task_id"], episode
        assert episode["units"]


def test_request_checkpoint_holds_all_episodes_before_video_purchase(
    tmp_path, monkeypatch
):
    from server.tests import test_api
    from server.tests.test_generation_units import _v2_app

    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    sample["storyboard"]["shots"] = sample["storyboard"]["shots"][:1]
    sample["storyboard"]["shots"][0].update(
        scene_id="one",
        source_paragraphs=[1],
        recommended_duration_seconds=4,
        duration_range_seconds=[4, 4],
    )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs",
            json=payload(
                auto=True,
                concurrency=1,
                review_requests=True,
                references=False,
                episodes=[{"title": i, "script": "站台。"} for i in ("夜车", "末班车")],
            ),
        )
        assert start.status_code == 202, start.text
        run_id = start.json()["id"]
        run = wait_run(client, run_id, {"requests", "attention"})
        assert run["status"] == "requests", run
        for e in run["episodes"]:
            assert e["stage"] == "requests"
            assert e["timeline_seconds"] == 4
            url = f"/api/projects/{e['project_id']}/generation-plan/{e['plan_id']}/requests"
            assert client.get(url).json()["requests"][0]["status"] == "ready"
        assert not any(
            call[0] == "video" for call in app.state.fake_newapi.execute_calls
        )
        assert client.post(f"/api/episode-runs/{run_id}/confirm").status_code == 200
        assert client.post(f"/api/episode-runs/{run_id}/confirm").status_code == 409


def test_history_groups_all_projects_in_one_query_and_keeps_legacy_titles(tmp_path):
    from sqlalchemy import event

    from server.app.projects.models import EpisodeItem, EpisodeRun
    from server.tests.test_api import TEST_USER

    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    db = app.state.test_db
    for index in range(51):
        run_id = f"{index:032x}"
        db.add(
            EpisodeRun(
                id=run_id,
                owner_user_id=TEST_USER.id,
                idempotency_key=run_id,
                fingerprint="f" * 64,
                options={},
                status="review",
            )
        )
        db.flush()
        for position in (1, 0):
            db.add(
                EpisodeItem(
                    project_id=f"{1000 + 2 * index + position:032x}",
                    run_id=run_id,
                    position=position,
                    title=f"旧剧 {index} · 第 {position + 1} 集",
                    script="对白",
                    stage="complete" if position == 0 else "review",
                )
            )
    db.commit()
    with TestClient(app) as client:
        body = payload(project_title="  长夜未央  ")
        start = client.post("/api/episode-runs", json=body)
        assert start.status_code == 202, start.text
        run_id = start.json()["id"]
        assert client.post("/api/episode-runs", json=body).json()["id"] == run_id
        client.post(f"/api/episode-runs/{run_id}/pause")
        queries = []

        # Scope the counter to this request's connection. The background worker
        # queries the same tables through separate sessions while the app runs.
        connection = db.connection()

        @event.listens_for(connection, "before_cursor_execute")
        def record(_connection, _cursor, sql, *_):
            if sql.lstrip().startswith("SELECT") and "episode_items" in sql:
                queries.append(" ".join(sql.split()))

        try:
            runs = client.get("/api/episode-runs").json()["runs"]
        finally:
            event.remove(connection, "before_cursor_execute", record)
        assert len(runs) == 52
        assert len(queries) == 1
        assert "FROM episode_runs JOIN episode_items" in queries[0]
        by_id = {r["id"]: r for r in runs}
        assert by_id[run_id]["title"] == "长夜未央"
        old = by_id["0" * 32]
        assert old["title"] == "旧剧 0"
        assert old["episode_count"] == 2 and old["completed_count"] == 1
        assert old["project_ids"] == [f"{1000:032x}", f"{1001:032x}"]
        assert old["created_at"] and old["updated_at"]


def test_selected_episodes_keep_drafts_and_resume_in_same_project(tmp_path):
    from sqlalchemy import select

    from server.app.auth.dependencies import CurrentUser, require_csrf
    from server.app.projects.models import EpisodeItem, EpisodeRun
    from server.tests.test_generation_units import _v2_app

    app = _v2_app(tmp_path)
    body = payload(
        episodes=[
            {"title": f"剧 · 第 {n} 集", "script": "车站。", "selected": False}
            for n in range(1, 4)
        ]
    )
    with TestClient(app) as client:
        assert client.post("/api/episode-runs", json=body).status_code == 422
        body["episodes"][1]["selected"] = True
        response = client.post("/api/episode-runs", json=body)
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        route = f"/api/episode-runs/{run_id}/episodes"
        assert client.post(f"{route}/0/start").status_code == 409
        result = wait_run(client, run_id, {"review", "attention"})
        assert [item["stage"] for item in result["episodes"]] == [
            "draft",
            "review",
            "draft",
        ]
        assert [item["project_id"] is None for item in result["episodes"]] == [
            True,
            False,
            True,
        ]
        assert len(client.get("/api/projects").json()["projects"]) == 1
        grouped = client.get("/api/episode-runs").json()["runs"][0]
        assert grouped["episode_count"] == 3
        assert grouped["project_ids"] == [result["episodes"][1]["project_id"]]
        db = app.state.test_db
        run = db.get(EpisodeRun, run_id)
        run.status = "complete"
        selected = db.scalar(
            select(EpisodeItem).where(
                EpisodeItem.run_id == run_id, EpisodeItem.position == 1
            )
        )
        selected.stage = "complete"
        db.commit()
        db.expunge_all()
        original = app.dependency_overrides[require_csrf]
        app.dependency_overrides[require_csrf] = lambda: CurrentUser(
            id="f" * 32,
            email="other@example.org",
            role="user",
        )
        assert client.post(f"{route}/0/start").status_code == 404
        app.dependency_overrides[require_csrf] = original
        assert client.post(f"{route}/-1/start").status_code == 404
        assert client.post(f"{route}/1/start").status_code == 409
        again = client.post(f"{route}/0/start")
        assert again.status_code == 202, again.text
        assert again.json()["id"] == run_id
        assert not again.json()["auto"]
        assert again.json()["budget_units"] == result["budget_units"]
        assert again.json()["spent_units"] == result["spent_units"]
        assert client.post(f"{route}/0/start").status_code == 409
        assert client.post(f"{route}/2/start").status_code == 409
        continued = wait_run(client, run_id, {"review", "attention"})
        assert [item["stage"] for item in continued["episodes"]] == [
            "review",
            "complete",
            "draft",
        ]


def test_concurrent_episodes_wait_for_matching_reference_then_reuse(
    tmp_path, monkeypatch
):
    from threading import Event

    from server.tests import test_api
    from server.tests.test_generation_units import _v2_app

    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    sample["storyboard"]["shots"] = sample["storyboard"]["shots"][:1]
    sample["storyboard"]["shots"][0].update(
        scene_id="one",
        source_paragraphs=[1],
        recommended_duration_seconds=4,
        duration_range_seconds=[4, 4],
    )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    submit = app.state.fake_newapi.execute_quoted
    release = Event()

    def delay_image(kind, *args, **kwargs):
        if kind == "image":
            assert release.wait(15)
        return submit(kind, *args, **kwargs)

    monkeypatch.setattr(app.state.fake_newapi, "execute_quoted", delay_image)
    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs",
            json=payload(
                auto=True,
                concurrency=2,
                review_requests=True,
                episodes=[
                    {"title": i, "script": "Lin 站台。"} for i in ("夜车", "末班车")
                ],
            ),
        )
        assert start.status_code == 202, start.text
        run_id = start.json()["id"]
        try:
            for _ in range(120):
                run = client.get(f"/api/episode-runs/{run_id}").json()
                first, second = run["episodes"]
                if second.get("waiting_assets") or (
                    second["stage"] == "images" and second["task_id"]
                ):
                    break
                time.sleep(0.1)
            assert first["task_id"] and not second["task_id"], run
            waiting = second["waiting_assets"]
        finally:
            release.set()
        run = wait_run(client, run_id, {"requests", "attention"})
        assert run["status"] == "requests", run
        assert set(waiting) <= set(run["episodes"][1]["reused_assets"])
        assert "waiting_assets" not in run["episodes"][1]


def test_concurrent_draft_starts_only_activate_one_episode(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from server.app.db.session import get_db
    from server.app.projects.models import EpisodeItem, EpisodeRun
    from server.tests.test_generation_units import _v2_app

    app = _v2_app(tmp_path)
    # No lifespan here, so the background worker cannot consume the winning row.
    client = TestClient(app)
    body = payload(
        episodes=[
            {"title": str(n), "script": "车站。", "selected": n == 0} for n in range(3)
        ]
    )
    run_id = client.post("/api/episode-runs", json=body).json()["id"]
    db = app.state.test_db
    db.get(EpisodeRun, run_id).status = "complete"
    db.scalar(select(EpisodeItem).where(EpisodeItem.position == 0)).stage = "complete"
    db.commit()
    gate = Barrier(2)

    def independent_session():
        with Session(app.state.test_db_engine, expire_on_commit=False) as session:
            gate.wait(timeout=5)
            yield session

    app.dependency_overrides[get_db] = independent_session

    def start(position):
        return client.post(
            f"/api/episode-runs/{run_id}/episodes/{position}/start"
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(start, [1, 2])) == [202, 409]
    assert sorted(db.scalars(select(EpisodeItem.stage))) == [
        "complete",
        "draft",
        "queued",
    ]
    client.close()


def test_priority_preserves_first_selected_and_running_slots(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy.orm import Session

    from server.app.auth.dependencies import CurrentUser, require_csrf
    from server.app.db.session import get_db

    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    client = TestClient(app)
    run_id = client.post(
        "/api/episode-runs",
        json=payload(
            concurrency=2,
            episodes=[
                {"title": str(i), "script": "车站。", "selected": i != 0}
                for i in range(6)
            ],
        ),
    ).json()["id"]
    url = f"/api/episode-runs/{run_id}"
    route = f"{url}/episodes"
    original = app.dependency_overrides[require_csrf]
    app.dependency_overrides[require_csrf] = lambda: CurrentUser(
        id="f" * 32,
        email="other@example.org",
        role="user",
    )
    assert client.post(f"{route}/4/prioritize").status_code == 404
    app.dependency_overrides[require_csrf] = original
    assert client.post(f"{route}/0/prioritize").status_code == 409
    assert client.post(f"{route}/6/prioritize").status_code == 404
    gate = Barrier(2)
    default_session = app.dependency_overrides[get_db]

    def independent_session():
        with Session(app.state.test_db_engine, expire_on_commit=False) as session:
            gate.wait(timeout=5)
            yield session

    app.dependency_overrides[get_db] = independent_session

    def prioritize(index):
        result = client.post(f"{route}/{index}/prioritize")
        assert result.status_code == 202, result.text
        assert result.json()["episodes"][index]["priority"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(prioritize, [4, 5]))
    app.dependency_overrides[get_db] = default_session
    client.close()
    with TestClient(app) as client:
        for _ in range(30):
            rows = client.get(url).json()["episodes"]
            if rows[4]["stage"] == "planning":
                break
            time.sleep(0.05)
        assert [r["stage"] for r in rows] == [
            "draft",
            "planning",
            "queued",
            "queued",
            "planning",
            "queued",
        ]
        assert not rows[4].get("priority") and rows[5]["priority"]
        assert client.post(f"{route}/4/prioritize").status_code == 409
        prioritize(3)
        assert [r["stage"] for r in client.get(url).json()["episodes"]] == [
            r["stage"] for r in rows
        ]
        assert client.post(f"{url}/cancel").status_code == 200
        assert client.post(f"{route}/2/prioritize").status_code == 409


def test_optional_budget_tracks_wallet_and_replays_omitted_defaults(tmp_path):
    from server.app.projects.models import EpisodeRun

    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    body = payload()
    body.pop("budget_units")
    with TestClient(app) as client:
        url = "/api/episode-runs"
        start = client.post(url, json=body)
        assert start.status_code == 202, start.text
        run_id = start.json()["id"]
        assert start.json()["budget_units"] is None
        assert (
            client.post(url, json={**body, "budget_units": None}).json()["id"] == run_id
        )
        assert client.post(url, json={**body, "budget_units": 99}).status_code == 409
        assert app.state.test_db.get(EpisodeRun, run_id).options["allow_longer"] is True
        result = wait_run(client, run_id, {"review", "attention"})
        assert result["status"] == "review"
        assert result["spent_units"] > 0 and result["held_units"] == 0
        assert result["budget_units"] is None


def test_legacy_duration_default_replay_preserves_opt_out(tmp_path):
    from server.app.projects.models import EpisodeRun

    app = create_app(db_path=tmp_path / "app.db", projects_root=tmp_path / "projects")
    client = TestClient(app)
    url = "/api/episode-runs"
    run_id = client.post(url, json=payload(allow_longer=False)).json()["id"]
    assert client.post(url, json=payload()).json()["id"] == run_id
    assert client.post(url, json=payload(allow_longer=True)).status_code == 409
    assert app.state.test_db.get(EpisodeRun, run_id).options["allow_longer"] is False
    client.close()


def test_duration_acceptance_default_does_not_override_strict_or_opt_out(
    tmp_path, monkeypatch
):
    from server.tests import test_api
    from server.tests.test_generation_units import _v2_app

    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    sample["storyboard"]["shots"] = sample["storyboard"]["shots"][:1]
    sample["storyboard"]["shots"][0].update(
        scene_id="one",
        source_paragraphs=[1],
        recommended_duration_seconds=9.5,
        duration_range_seconds=[9.5, 9.5],
    )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    with TestClient(app) as client:
        ids = []
        for key, options in (
            ("default-target", {"duration_policy": "target"}),
            ("strict-target", {"duration_policy": "strict"}),
            ("explicit-opt-out", {"duration_policy": "target", "allow_longer": False}),
        ):
            body = payload(
                idempotency_key=key,
                auto=True,
                review_requests=True,
                references=False,
                budget_units=None,
                duration_seconds=9,
                **options,
            )
            start = client.post("/api/episode-runs", json=body)
            assert start.status_code == 202, start.text
            ids.append(start.json()["id"])
        for index, run_id in enumerate(ids):
            run = wait_run(client, run_id, {"requests", "attention"})
            assert run["status"] == ("requests" if index == 0 else "attention"), run
            assert run["budget_units"] is None and run["spent_units"] > 0
            assert run["episodes"][0]["timeline_seconds"] == 9.5
        assert not any(
            call[0] == "video" for call in app.state.fake_newapi.execute_calls
        )
