from fastapi.testclient import TestClient

from server.app.auth.dependencies import CurrentUser, require_csrf
from server.app.projects.models import EpisodeItem, EpisodeRun
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_units import _v2_app


def test_continue_selected_drafts_atomically_without_restarting_delivered_episodes(
    tmp_path,
):
    app = _v2_app(tmp_path)
    with TestClient(app) as client:
        body = payload(
            episodes=[
                {"title": f"第 {n} 集", "script": "站台。", "selected": n == 1}
                for n in range(1, 5)
            ]
        )
        run_id = client.post("/api/episode-runs", json=body).json()["id"]
        first = wait_run(client, run_id, {"review", "attention"})
        assert first["status"] == "review"
        pid = first["episodes"][0]["project_id"]
        db = app.state.test_db
        db.get(EpisodeItem, pid).stage = "complete"
        db.get(EpisodeRun, run_id).status = "complete"
        db.commit()
        path = f"/api/episode-runs/{run_id}/episodes/start"
        original = app.dependency_overrides[require_csrf]
        app.dependency_overrides[require_csrf] = lambda: CurrentUser(
            id="f" * 32, email="other@example.org", role="user"
        )
        assert client.post(path, json={"positions": [1, 3]}).status_code == 404
        app.dependency_overrides[require_csrf] = original
        for positions in ([], [1, 0], [1, 1], [2, 4], [-1], [True]):
            assert client.post(path, json={"positions": positions}).status_code in (
                404,
                409,
                422,
            )
        response = client.post(path, json={"positions": [1, 3]})
        assert response.status_code == 202, response.text
        assert client.post(path, json={"positions": [1, 3]}).status_code == 409
        result = wait_run(client, run_id, {"review", "attention"})
        assert [e["stage"] for e in result["episodes"]] == [
            "complete",
            "review",
            "draft",
            "review",
        ]
        assert result["episodes"][0]["project_id"] == pid
        assert result["budget_units"] == first["budget_units"]


def test_append_only_drafts_does_not_resume_other_work(tmp_path):
    # No worker. Inspect the exact set queued at commit.
    for status in ("running", "attention", "paused", "requests", "review", "cancelled"):
        (tmp_path / status).mkdir()
        app = _v2_app(tmp_path / status)
        client = TestClient(app)
        body = payload(auto=True, episodes=[
            {"title": f"第 {n} 集", "script": "车站。", "selected": n == 1}
            for n in range(1, 51)
        ])
        run_id = client.post("/api/episode-runs", json=body).json()["id"]
        db = app.state.test_db
        run = db.get(EpisodeRun, run_id)
        run.status = status
        first = db.query(EpisodeItem).filter_by(run_id=run_id, position=0).one()
        first.stage = "planning"
        if status == "attention":
            first.error = "原规划失败"
        db.commit()
        route = f"/api/episode-runs/{run_id}/episodes"
        path = f"{route}/start?append=true"
        assert client.post(path, json={"positions": [0, 1]}).status_code == 409
        response = client.post(path, json={"positions": list(range(1, 50))})
        if status == "cancelled":
            assert response.status_code == 409
        else:
            assert response.status_code == 202, response.text
            data = response.json()
            assert data["status"] == ("paused" if status == "paused" else "running")
            assert data["episodes"][0]["error"] == first.error
            assert [e["stage"] for e in data["episodes"]] == ["planning"] + ["queued"] * 49
            assert client.post(f"{route}/2/start?append=true").status_code == 409
        client.close()


def test_retry_truncated_director_plan_after_workbench_model_change(tmp_path):
    import json
    from dataclasses import replace

    import httpx

    app = _v2_app(tmp_path)
    api = app.state.fake_newapi
    upstream = api.execute_quoted
    calls = []

    def execute(kind, alias, request, quote):
        assert kind == "text"
        calls.append(request.model)
        execution = upstream(kind, alias, request, quote)
        if request.model == "cleaner":
            result = {"message": {"content": '{"marks":[[1,"场景","站台"]]}'}}
        elif len(calls) == 2:
            assert json.loads(request.content)["max_completion_tokens"] > 20000
            result = {"finish_reason": "length", "message": {"content": '{"storyboard":'}}
        else:
            return execution
        return replace(execution, response=httpx.Response(200, json={"choices": [result]}))

    api.execute_quoted = execute
    with TestClient(app) as client:
        data = payload(text_model="gpt-6.3-astra", cleanup_model="cleaner")
        run_id = client.post("/api/episode-runs", json=data).json()["id"]
        first = wait_run(client, run_id, {"review", "attention"})
        assert first["status"] == "attention", first
        episode = first["episodes"][0]
        pid = episode["project_id"]
        assert episode["plan_retry_key"] and "未扣费" in episode["error"]
        blocked = client.post(f"/api/projects/{pid}/storyboard/plan/tasks",
                              json={"prompt": "车站。", "text_model": "gpt-5.5"})
        assert blocked.status_code == 409
        store = app.state.store
        workflow = store.read_artifact(pid, "creative_workflow.json")
        assert workflow["text_model"] == "gpt-6.3-astra"
        workflow["text_model"] = "gpt-5.5"
        store.write_artifact(pid, "creative_workflow.json", workflow)
        path = f"/api/episode-runs/{run_id}/episodes/{pid}/retry-plan"
        assert client.post(path, json={"retry_key": "0" * 64}).status_code == 409
        body = {"retry_key": episode["plan_retry_key"]}
        response = client.post(path, json=body)
        assert response.status_code == 202, response.text
        assert client.post(path, json=body).status_code == 409
        finished = wait_run(client, run_id, {"review", "attention"})
        assert finished["status"] == "review", finished
        assert finished["episodes"][0]["cleanup_status"] == "complete"
        assert calls == ["cleaner", "gpt-6.3-astra", "gpt-6.3-astra"]


def test_single_append_advances_while_original_plan_stays_failed(tmp_path):
    from dataclasses import replace

    import httpx

    app = _v2_app(tmp_path)
    api = app.state.fake_newapi
    upstream = api.execute_quoted
    calls = []

    def execute(kind, alias, request, quote):
        assert kind == "text"
        calls.append(request.model)
        execution = upstream(kind, alias, request, quote)
        if len(calls) == 1:
            response = {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]}
            return replace(execution, response=httpx.Response(200, json=response))
        return execution

    api.execute_quoted = execute
    with TestClient(app) as client:
        data = payload(concurrency=1, episodes=[
            {"title": str(n), "script": "站台。", "selected": n == 0}
            for n in range(3)
        ])
        run_id = client.post("/api/episode-runs", json=data).json()["id"]
        first = wait_run(client, run_id, {"attention", "review"})["episodes"][0]
        key = first["plan_retry_key"]
        path = f"/api/episode-runs/{run_id}/episodes/2/start?append=true"
        assert client.post(path).status_code == 202
        finished = wait_run(client, run_id, {"attention", "review"})
        failed, untouched, added = finished["episodes"]
        assert failed["plan_retry_key"] == key and failed["task_id"] == first["task_id"]
        assert untouched["stage"] == "draft"
        assert added["stage"] == "review" and not added["error"]
        assert len(calls) == 2


def test_draft_waits_for_explicit_episode_start(tmp_path):
    from server.app.projects.episode_runs import RunInput, stage_run
    from server.tests.test_api import TEST_USER

    app = _v2_app(tmp_path)
    with TestClient(app) as client:
        db = app.state.test_db
        run_id = stage_run(db, TEST_USER.id, RunInput(**payload()), draft=True, fingerprint="a" * 64).id
        db.commit()
        path = f"/api/episode-runs/{run_id}"
        history = client.get("/api/episode-runs").json()["runs"]
        assert history[0]["status"] == "draft" and not history[0]["project_ids"]
        assert client.post(f"{path}/resume").status_code == 409
        before = client.get(path).json()
        assert before["status"] == "draft" and before["spent_units"] == before["held_units"] == 0
        assert before["episodes"][0]["stage"] == "draft"
        assert before["episodes"][0]["task_id"] is None
        assert not client.get("/api/projects").json()["projects"]
        start = f"{path}/episodes/start?append=true"
        assert client.post(start, json={"positions": [0]}).status_code == 202
        assert client.post(start, json={"positions": [0]}).status_code == 409
        assert wait_run(client, run_id, {"review", "attention"})["status"] == "review"
