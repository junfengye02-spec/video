"""Exercise the episode worker up to plan review with a local text-only gateway."""

import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.billing.models import GenerationJob
from server.app.projects.models import EpisodeCharge, EpisodeItem
from server.app.tasks.models import TaskItem
from server.tests.test_api import _fake_storyboard_result, create_app
from server.tests.test_episode_runs import payload, wait_run
from server.tests.test_script_completion import response, suggestion

COMPLETER = "gpt-5.5-mini"
CLEANER = "cleaner"
DIRECTOR = "gpt-5.5"
SCRIPT = "站台上，一名乘客挥手。\n【待补】"
ADDITION = "列车前灯穿过薄雾。"
COMPLETED = SCRIPT.replace("【待补】", ADDITION)
DRAFT = "荒漠中，一名旅人发现一口古井。"


@pytest.fixture
def worker(tmp_path):
    app = create_app(db_path=tmp_path / "db.sqlite", projects_root=tmp_path / "projects")
    api = app.state.fake_newapi
    execute_fake = api.execute_quoted
    calls = []
    findings = [suggestion(line=2, addition=ADDITION)]

    def execute(kind, alias, request, quote):
        assert kind == "text" and request.path == "/v1/chat/completions"
        user_message = json.loads(request.content)["messages"][1]["content"]
        calls.append((request.model, user_message))
        execution = execute_fake(kind, alias, request, quote)
        if request.model == COMPLETER:
            content = response(*findings)
        else:
            assert request.model in {CLEANER, DIRECTOR}
            result = (
                {"marks": [[1, "场景", "站台"]]}
                if request.model == CLEANER else _fake_storyboard_result()
            )
            content = json.dumps({"choices": [
                {"message": {"content": json.dumps(result)}}
            ]}).encode()
        return replace(
            execution,
            response=httpx.Response(200, headers=execution.response.headers, content=content),
        )

    api.execute_quoted = execute
    with TestClient(app) as client:
        yield client, calls, findings
        assert all(kind == "text" for kind, _ in api.execute_calls)


def _review(client, **changes):
    body = payload(auto=False, references=False, cleanup_model=CLEANER, **changes)
    path = "/api/episode-runs"
    start = client.post(path, json=body)
    assert start.status_code == 202, start.text
    run_id = start.json()["id"]
    run = wait_run(client, run_id, {"review", "attention"})
    assert run["status"] == "review", run
    replay = client.post(path, json=body)
    assert replay.status_code == 202 and replay.json()["id"] == run_id
    other_model = {**body, "completion_model": DIRECTOR}
    assert client.post(path, json=other_model).status_code == 409
    return run


def _assert_downstream(calls, script):
    assert [model for model, _ in calls] == [CLEANER, DIRECTOR]
    lines = [[n, text] for n, text in enumerate(script.splitlines(), 1)]
    assert json.loads(calls[0][1]) == lines
    brief = calls[1][1].split("Brief: ", 1)[1].splitlines()[0]
    assert json.loads(brief) == lines


def test_episode_worker_applies_only_selected_script_before_cleanup_and_director(worker):
    client, calls, _ = worker
    run = _review(
        client,
        episodes=[
            {"title": "第一集", "script": DRAFT, "selected": False},
            {"title": "第二集", "script": SCRIPT, "context": "清晨，站台外有雾。"},
        ],
        completion_model=COMPLETER,
        script_info={"cast": "乘客是铁路职工。", "outline": "乘客在清晨离开故乡。"},
    )
    assert [episode["stage"] for episode in run["episodes"]] == ["draft", "review"]
    assert run["episodes"][0]["project_id"] is None
    active = run["episodes"][1]
    assert active["cleanup_status"] == "complete"
    assert active["completion_status"] == "applied"
    assert "original_script" not in active
    project = client.get("/api/projects/" + active["project_id"]).json()
    assert project["creative_workflow"]["phase"] == "plan_review"
    assert project["series_bible"]["project_brief"] == COMPLETED
    assert len(client.get("/api/projects").json()["projects"]) == 1
    assert len(calls) == 3 and calls[0][0] == COMPLETER
    material = json.loads(calls[0][1])
    assert material["episode"] == 2
    assert material["cast"] == "乘客是铁路职工。"
    assert material["episode_context"] == "清晨，站台外有雾。"
    assert material["lines"] == [[1, "站台上，一名乘客挥手。"], [2, "【待补】"]]
    assert all(DRAFT not in message for _, message in calls)
    _assert_downstream(calls[1:], COMPLETED)
    with client.app.state.task_worker.session_factory() as db:
        draft, selected = db.scalars(
            select(EpisodeItem).where(EpisodeItem.run_id == run["id"]).order_by(EpisodeItem.position)
        )
        assert draft.script == DRAFT and not draft.task_id
        assert "completion_status" not in draft.details
        assert selected.script == COMPLETED
        assert selected.details["original_script"] == SCRIPT
        assert selected.details["completion_status"] == "applied"
        task = db.scalars(select(TaskItem)).one()
        assert task.input_snapshot["completion_model"] == COMPLETER
        assert task.input_snapshot["prompt"] == SCRIPT
        jobs = list(db.scalars(
            select(GenerationJob).join(EpisodeCharge).where(EpisodeCharge.run_id == run["id"])
        ))
        assert sorted(job.operation for job in jobs) == [
            "script_cleanup", "script_completion", "storyboard_generation",
        ]
        assert all(job.status == "billed" and job.project_id == selected.project_id for job in jobs)
        job_ids = {job.operation: job.id for job in jobs}
        assert task.billing_job_id == task.settlement_key == job_ids["storyboard_generation"]
        assert task.result_snapshot["completion_job_id"] == job_ids["script_completion"]
        assert task.result_snapshot["cleanup_job_id"] == job_ids["script_cleanup"]
        assert run["held_units"] == 0 and run["spent_units"] > 0


@pytest.mark.parametrize("mode", ["unchanged", "reviewed", "legacy"])
def test_complete_or_reviewed_scripts_keep_original_body(worker, mode):
    client, calls, findings = worker
    episode = {"title": "夜车", "script": COMPLETED}
    opts = {} if mode == "legacy" else {"completion_model": COMPLETER}
    if mode == "reviewed":
        episode["completion_reviewed"] = True
    if mode == "unchanged":
        findings.clear()
    run = _review(client, episodes=[episode], **opts)
    if mode == "unchanged":
        assert len(calls) == 3 and calls[0][0] == COMPLETER
        calls = calls[1:]
    _assert_downstream(calls, COMPLETED)
    with client.app.state.task_worker.session_factory() as db:
        row = db.scalars(select(EpisodeItem).where(EpisodeItem.run_id == run["id"])).one()
        assert row.script == COMPLETED and "original_script" not in row.details
        if mode == "unchanged":
            assert row.details["completion_status"] == "unchanged"
        else:
            task = db.scalars(select(TaskItem)).one()
            assert not task.input_snapshot.get("completion_model")
            if mode == "reviewed":
                assert row.details["completion_reviewed"] is True
        jobs = list(db.scalars(select(GenerationJob.operation)))
        assert jobs.count("script_completion") == int(mode == "unchanged")


@pytest.mark.parametrize("available", [True, False])
def test_unavailable_or_invalid_completion_never_changes_director_input(worker, available):
    client, calls, findings = worker
    # A proposed episode boundary invalidates the entire candidate, not just that line.
    findings.append(suggestion(line=1, addition="第三集"))
    run = _review(
        client,
        episodes=[{"title": "夜车", "script": SCRIPT}],
        completion_model=COMPLETER if available else "missing-text-model",
    )
    episode = run["episodes"][0]
    assert episode["completion_status"] == "skipped"
    assert episode["cleanup_status"] == "complete"
    if available:
        assert calls[0][0] == COMPLETER
        calls = calls[1:]
    _assert_downstream(calls, SCRIPT)
    with client.app.state.task_worker.session_factory() as db:
        row = db.scalars(select(EpisodeItem).where(EpisodeItem.run_id == run["id"])).one()
        assert row.script == SCRIPT and "original_script" not in row.details
        jobs = list(db.scalars(select(GenerationJob)))
        assert sorted(j.operation for j in jobs if j.status == "billed") == [
            "script_cleanup", "storyboard_generation",
        ]
