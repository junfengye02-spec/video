from copy import deepcopy

from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.projects.models import EpisodeItem
from server.tests import test_api
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_generation_units import _v2_app


def sample(durations):
    plan = test_api._fake_storyboard_result()
    shots = plan["storyboard"]["shots"][: len(durations)]
    for i, (shot, duration) in enumerate(zip(shots, durations, strict=True)):
        shot.update(
            scene_id=f"scene-{i}",
            source_paragraphs=[1],
            recommended_duration_seconds=duration,
            duration_range_seconds=[4, 4],
        )
    plan["storyboard"]["shots"] = shots
    return plan


def run_review(tmp_path, monkeypatch, plans, edit=None, resume=False, **opts):
    app = _v2_app(tmp_path)
    calls = []

    def generate():
        if edit and calls:
            with app.state.task_worker.session_factory() as db:
                edit(app.state.store, db.scalar(select(EpisodeItem.project_id)))
        calls.append(len(calls))
        return deepcopy(plans[min(len(calls) - 1, len(plans) - 1)])

    monkeypatch.setattr(test_api, "_fake_storyboard_result", generate)
    with TestClient(app) as client:
        start = client.post(
            "/api/episode-runs",
            json=payload(auto=True, references=False, review_requests=True, **opts),
        )
        assert start.status_code == 202, start.text
        run_id = start.json()["id"]
        run = wait_run(client, run_id, {"requests", "attention"})
        if resume:
            assert run["status"] == "attention"
            assert client.post(f"/api/episode-runs/{run_id}/resume").is_success
            run = wait_run(client, run_id, {"requests", "attention"})
        row = run["episodes"][0]
        project = client.get("/api/projects/" + row["project_id"]).json()
        assert len(calls) == len(plans), run
        assert len(app.state.fake_newapi.execute_calls) == len(plans)
        return run, project


def test_two_bounded_repairs_keep_clean_shot_and_script(tmp_path, monkeypatch):
    plans = [sample([6, 7, 4]), sample([4, 7, 2]), sample([1, 4, 1])]
    for plan in plans[1:]:
        for shot in plan["storyboard"]["shots"]:
            shot["prompt"] = "不得覆盖"
    run, project = run_review(tmp_path, monkeypatch, plans)
    row = run["episodes"][0]
    assert run["status"] == "requests", run
    assert row["repair_attempts"] == 2
    assert row["review_issues"] == []
    assert row["templates"]["18"] == "1.0"
    assert project["series_bible"]["project_brief"] == "站台上，一名乘客挥手。"
    shots = project["storyboard"]["shots"]
    assert [s["recommended_duration_seconds"] for s in shots] == [4, 4, 4]
    assert [s["version"] for s in shots] == [2, 2, 1]
    assert all("不得覆盖" not in s["prompt"] for s in shots)


def test_no_improvement_stops_without_second_purchase(tmp_path, monkeypatch):
    run, project = run_review(
        tmp_path, monkeypatch, [sample([7]), sample([8])], resume=True
    )
    assert run["status"] == "attention"
    assert run["episodes"][0]["repair_attempts"] == 1
    assert project["storyboard"]["shots"][0]["version"] == 1


def test_repair_honors_budget_and_resume_does_not_rebuy(tmp_path, monkeypatch):
    run, _ = run_review(
        tmp_path, monkeypatch, [sample([7])], budget_units=2_000_000, resume=True
    )
    assert run["episodes"][0]["task_status"] == "awaiting_payment"
    assert run["spent_units"] == 1_200_000


def test_stale_repair_preserves_manual_edits(tmp_path, monkeypatch):
    def edit(store, pid):
        board = store.read_artifact(pid, "episode_storyboard.json")
        board["shots"][0].update(locked=True, prompt="手工锁定")
        store.write_artifact(pid, "episode_storyboard.json", board)

    run, project = run_review(
        tmp_path, monkeypatch, [sample([7]), sample([4])], edit=edit
    )
    assert run["status"] == "attention"
    shot = project["storyboard"]["shots"][0]
    assert shot["prompt"] == "手工锁定"
    assert shot["recommended_duration_seconds"] == 7


def test_ambiguous_quote_requires_manual_review(tmp_path, monkeypatch):
    run, _ = run_review(
        tmp_path,
        monkeypatch,
        [sample([7])],
        episodes=[{"title": "夜车", "script": "站台上挂着“夜车”标牌。"}],
    )
    assert run["status"] == "attention"
    assert not run["episodes"][0].get("repair_attempts")


def test_unique_speaker_and_invalid_timing(tmp_path, monkeypatch):
    plans = [sample([4]), sample([4])]
    for plan, text, end in zip(plans, ["错误", "晚安"], [5, 2], strict=True):
        plan["storyboard"]["shots"][0]["dialogue"] = [
            {"speaker": "小林", "text": text, "start_seconds": 0, "end_seconds": end}
        ]
    run, project = run_review(
        tmp_path,
        monkeypatch,
        plans,
        episodes=[{"title": "夜车", "script": "小林：“晚安”"}],
    )
    assert run["status"] == "requests", run
    line = project["storyboard"]["shots"][0]["dialogue"][0]
    assert line["text"] == "晚安"
    assert line["end_seconds"] == 2


def test_failed_text_call_has_no_automatic_retry(tmp_path, monkeypatch):
    run, project = run_review(
        tmp_path,
        monkeypatch,
        [sample([7]), {"storyboard": {"shots": [None]}}],
        resume=True,
    )
    assert run["status"] == "attention"
    assert run["episodes"][0]["task_status"] == "failed"
    assert project["storyboard"]["shots"][0]["version"] == 1


def test_two_improvements_stop_when_third_issue_remains(tmp_path, monkeypatch):
    plans = [sample([5, 6, 7]), sample([4, 6, 7]), sample([4, 4, 7])]
    run, project = run_review(tmp_path, monkeypatch, plans, resume=True)
    row = run["episodes"][0]
    assert row["repair_attempts"] == 2
    assert len(row["review_issues"]) == 1
    assert project["creative_workflow"]["phase"] == "plan_review"


def test_review_only_never_buys_repair_even_if_switched_to_auto(tmp_path, monkeypatch):
    app = _v2_app(tmp_path)
    plan = sample([7])
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: deepcopy(plan))
    with TestClient(app) as client:
        start = client.post("/api/episode-runs", json=payload(auto=False))
        run_id = start.json()["id"]
        assert wait_run(client, run_id, {"review", "attention"})["status"] == "review"
        assert client.post(f"/api/episode-runs/{run_id}/auto").is_success
        run = wait_run(client, run_id, {"attention", "requests"})
        assert run["status"] == "attention"
        assert len(app.state.fake_newapi.execute_calls) == 1


def test_targeted_request_uses_repair_templates_without_full_plan_contract():
    import json

    from server.app.storyboard_generator import prepare_storyboard_request

    request = prepare_storyboard_request(
        title="夜车",
        prompt="仅核对 s3",
        model="fake",
        revision="script_repair",
    )
    system = json.loads(request.content)["messages"][0]["content"]
    assert "【18 " in system and "【10 " in system
    assert "Every character must include" not in system
    assert "start_seconds" in system and "end_seconds" in system
