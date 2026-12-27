"""Manual approval, one selected episode and no automatic media dispatch on read."""

import pytest
from fastapi.testclient import TestClient

from server.app.auth.dependencies import CurrentUser, require_csrf, require_user
from server.tests import test_api
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_units import _v2_app


@pytest.fixture
def review(tmp_path, monkeypatch):
    app = _v2_app(tmp_path)
    sample = test_api._fake_storyboard_result()
    sample["storyboard"]["shots"] = sample["storyboard"]["shots"][:1]
    sample["storyboard"]["shots"][0].update(
        scene_id="one", source_paragraphs=[1],
        recommended_duration_seconds=4, duration_range_seconds=[4, 4],
    )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    with TestClient(app) as client:
        initial = client.post("/api/episode-runs", json=payload(
            auto=False, review_requests=True, references=False,
            episodes=[
                {"title": f"第{i + 1}集", "script": "站台。", "selected": i == 0}
                for i in range(60)
            ],
        ))
        assert initial.status_code == 202, initial.text
        run_id = initial.json()["id"]
        run = wait_run(client, run_id, {"review", "attention"})
        assert run["status"] == "review"
        assert len(run["episodes"][0]["review_token"]) == 64
        yield app, client, run
        assert all(c[0] == "text" for c in app.state.fake_newapi.execute_calls)


@pytest.mark.parametrize("already_approved", [False, True])
def test_release_one_plan_preserves_other_drafts_and_second_gate(review, already_approved):
    app, client, run = review
    pid = run["episodes"][0]["project_id"]
    rid = run["id"]
    path = f"/api/projects/{pid}"
    url = f"/api/episode-runs/{rid}/episodes/{pid}"
    before = client.get(path + "/episode-progress").json()
    assert before["position"] == 0
    assert "episodes" not in before and before["episode"]["review_approved"] is False
    token = before["episode"]["review_token"]
    if already_approved:
        sections = client.get(path).json()["creative_workflow"]["plan_sections"]
        for name, section in sections.items():
            assert client.patch(path + "/creative-plan/sections/" + name, json={
                "status": "approved", "revision": section["revision"],
            }).status_code == 200
        assert client.post(path + "/storyboard/approve").status_code == 200
        assert client.post(url + "/continue-review", json={"review_token": token}).status_code == 409
        state = client.get(path + "/episode-progress").json()
        assert state["status"] == "review"
        assert state["episode"]["review_approved"]
        assert client.get("/api/episode-runs").json()["runs"][0]["review_approved"] is True
        token = state["episode"]["review_token"]
    released = client.post(url + "/continue-review", json={"review_token": token})
    assert released.status_code == 202, released.text
    assert client.post(url + "/continue-review", json={"review_token": token}).status_code == 409
    state = wait_run(client, rid, {"requests", "attention"})
    assert state["status"] == "requests", state["episodes"][0]
    assert not state["auto"] and state["review_requests"]
    assert state["episodes"][0]["stage"] == "requests"
    assert [r["stage"] for r in state["episodes"][1:]] == ["draft"] * 59
    assert client.get(path).json()["creative_workflow"]["phase"] == "approved"
    assert client.post(url + "/confirm-video", json={"plan_id": "old"}).status_code == 409
    assert client.get(path + "/episode-progress").json()["episode"]["stage"] == "requests"


def test_stale_and_cross_owner_release_do_not_advance(review):
    app, client, run = review
    pid = run["episodes"][0]["project_id"]
    url = f"/api/episode-runs/{run['id']}/episodes/{pid}/continue-review"
    body = {"review_token": run["episodes"][0]["review_token"]}
    assert client.post(url, json={"review_token": "a" * 64}).status_code == 409
    assert client.get(f"/api/episode-runs/{run['id']}").json()["status"] == "review"
    assert client.post(f"/api/episode-runs/{run['id']}/pause").status_code == 200
    assert client.post(url, json=body).status_code == 409
    other = CurrentUser(id="f" * 32, email="other@example.org", role="user")
    app.dependency_overrides[require_user] = app.dependency_overrides[require_csrf] = lambda: other
    assert client.get(f"/api/projects/{pid}/episode-progress").status_code == 404
    assert client.post(url, json=body).status_code == 404


def test_confirm_from_workbench_only_releases_displayed_episode(tmp_path):
    from server.app.projects.models import EpisodeItem, EpisodeRun
    from server.app.auth.models import User
    from sqlalchemy import select

    app = _v2_app(tmp_path)
    # No lifespan or scheduler, only the two guarded DB transitions.
    client = TestClient(app)
    db = app.state.test_db
    owner = db.scalar(select(User.id))
    rid = "e" * 32
    db.add(EpisodeRun(id=rid, owner_user_id=owner, status="requests", fingerprint="e" * 64,
                      idempotency_key="manual-confirm",
                      options={"auto": False, "video_model": "test", "review_requests": True}))
    db.flush()
    for i in range(2):
        db.add(EpisodeItem(project_id=str(i) * 32, run_id=rid, position=i, title="夜车", script="站台。",
                           stage="requests", details={"plan_id": f"p{i}"}))
    db.commit()
    url = f"/api/episode-runs/{rid}/episodes/{'0' * 32}/confirm-video"
    assert client.post(url, json={"plan_id": "p1"}).status_code == 409
    released = client.post(url, json={"plan_id": "p0"})
    assert released.status_code == 202, released.text
    assert [e["stage"] for e in released.json()["episodes"]] == ["videos", "requests"]
    assert client.post(url, json={"plan_id": "p0"}).status_code == 409
    assert not app.state.fake_newapi.execute_calls
