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
