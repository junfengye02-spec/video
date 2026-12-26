import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.billing.models import GenerationJob
from server.app.projects.models import ProjectRecord
from server.app.provider.newapi import QuotedExecutionResult
from server.app.script_completion import CompletionInput, _preview
from server.app.tasks.models import TaskBatch
from server.tests.test_api import create_app

URL = "/api/script-completion/preview"
INPUT = {
    "idempotency_key": "one-check",
    "model": "gpt-5.5",
    "episode": 2,
    "cast": "小羽：警官",
    "script": "第二集\n小羽：\n【待补】\n门开了。",
}


def response(*findings, finish="stop"):
    return json.dumps({"choices": [{
        "finish_reason": finish,
        "message": {"content": json.dumps({"findings": findings})},
    }]}).encode()


def suggestion(line=3, addition="门外传来叩门声。"):
    return {"line": line, "reason": "缺少开门动因", "addition": addition}


def test_text_only_preview_billed_once_no_user_projects_or_tasks(tmp_path):
    app = create_app(db_path=tmp_path / "db", projects_root=tmp_path / "projects")
    fake = app.state.fake_newapi
    provider = fake.execute_quoted

    def execute(kind, token_alias, request, quote_id):
        assert kind == "text"
        assert request.path == "/v1/chat/completions"
        messages = json.loads(request.content)["messages"]
        material = json.loads(messages[1]["content"])
        assert material["cast"] == INPUT["cast"]
        assert material["lines"][2] == [3, "【待补】"]
        assert "idempotency_key" not in material
        original = provider(kind, token_alias, request, quote_id)
        return QuotedExecutionResult(
            original.reference_type, original.reference_id,
            httpx.Response(200, headers=original.response.headers, content=response(suggestion())),
        )

    fake.execute_quoted = execute
    with TestClient(app) as client:
        wrong_model = client.post(URL, json={**INPUT, "model": "omni_flash-10s"})
        assert wrong_model.status_code == 422
        assert not fake.execute_calls
        result = client.post(URL, json=INPUT)
        assert result.status_code == 200, result.text
        assert result.json()["candidate"] == "第二集\n小羽：\n门外传来叩门声。\n门开了。"
        assert client.post(URL, json=INPUT).json() == result.json()
        assert len(fake.execute_calls) == 1
        assert all(kind == "text" for kind, _ in fake.list_model_calls)
        db = app.state.test_db
        job = db.scalars(select(GenerationJob)).one()
        assert job.capability == "text" and job.operation == "script_completion"
        assert job.result_visible
        assert db.scalar(select(TaskBatch)) is None
        assert client.get("/api/projects").json()["projects"] == []
        assert client.get(f"/api/projects/{job.project_id}").status_code == 404
        again = client.post(URL, json={**INPUT, "idempotency_key": "new-check"})
        assert again.status_code == 200
        assert len(fake.execute_calls) == 2
        assert len(db.scalars(select(ProjectRecord)).all()) == 1


def test_draft_preserves_original_lines_and_speaker_and_allows_no_changes():
    payload = CompletionInput(**INPUT)
    assert _preview(response(), payload).candidate == INPUT["script"]
    result = _preview(response(suggestion(4, "她退后一步。"), suggestion(2, "小羽：等一下！"),
                               suggestion(), suggestion(1, "")), payload)
    assert result.candidate == "第二集\n小羽：等一下！\n门外传来叩门声。\n门开了。\n她退后一步。"


def test_outline_can_expand_without_replacing_source():
    payload = CompletionInput(**{**INPUT, "outline_only": True, "script": "剧情大纲\n小羽开门。"})
    result = _preview(response(suggestion(2)), payload)
    assert result.candidate == "剧情大纲\n小羽开门。\n【剧本正文】\n门外传来叩门声。"
    with pytest.raises(ValueError):
        _preview(response(suggestion(1)), payload)
    trailing = payload.model_copy(update={"script": payload.script + "\n"})
    assert _preview(response(suggestion(2)), trailing).candidate.startswith(trailing.script)
    with pytest.raises(ValueError):
        _preview(response(suggestion(2), suggestion(3)), trailing)


@pytest.mark.parametrize("content", [
    response(suggestion(0)), response(suggestion(5)),
    response(suggestion(), suggestion()),
    response(suggestion(2, "她走了。\n第十集")),
    response(suggestion(2, "第二集：藏身处")),
    response(suggestion(2, "走吧\r---\r这里")),
    response(suggestion(), finish="length"),
])
def test_reject_untrustworthy_edits(content):
    with pytest.raises(ValueError):
        _preview(content, CompletionInput(**INPUT))


def test_failed_preview_never_applies_or_rebills_for_duplicate_requests(tmp_path):
    app = create_app(db_path=tmp_path / "db", projects_root=tmp_path / "projects")
    # The default fake returns unstructured text and cannot provide a valid draft.
    with TestClient(app) as client:
        for _ in range(2):
            result = client.post(URL, json=INPUT)
            assert result.status_code == 502
            assert result.json()["code"] == "provider_result_unavailable"
        assert len(app.state.fake_newapi.execute_calls) == 1
        job = app.state.test_db.scalars(select(GenerationJob)).one()
        assert job.status == "provider_result_missing_no_charge"
        assert not job.result_visible


def test_protect_cast_notes_and_body_size_before_billing():
    payload = CompletionInput(**{
        **INPUT, "script": "第二集\n【本集人物】\n小羽：警官\n【正文】\n待补",
        "first_body_line": 4, "max_added_chars": 4,
    })
    for finding in (suggestion(3, "叩门。"), suggestion(5, "门外传来叩门声。")):
        with pytest.raises(ValueError):
            _preview(response(finding), payload)
    assert _preview(response(suggestion(5, "叩门。")), payload).candidate == payload.script.replace("待补", "叩门。")
