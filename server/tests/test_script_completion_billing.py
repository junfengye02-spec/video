"""Real local reservations and storage with a fake text-only gateway."""

import json
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.billing.models import GenerationJob
from server.app.provider.newapi import NewApiCallError
from server.app.script_completion_billing import billed_completion
from server.app.tasks.worker import PermanentTaskError
from server.tests import test_billing_e2e as billing
from server.tests.test_script_completion import response, suggestion

e2e = billing.e2e
SCRIPT = "第二集：来客\n甲：谁？\n【待补】\n乙："
ADDED = "第二集：来客\n甲：谁？\n门外传来叩门声。\n乙：是我。"


@pytest.fixture
def completion(e2e, monkeypatch):
    monkeypatch.setattr(billing, "NOW", datetime.now(billing.NOW.tzinfo))
    api = e2e.newapi
    api.set_receipt(e2e.receipt(
        reference_type="request", reference_id=billing.request_id(1), model="editor",
    ))
    api.list_models = Mock(return_value=["editor", "director"])
    execute_fake = api.execute_quoted
    reply = SimpleNamespace(content=response(suggestion(), suggestion(4, "乙：是我。")))
    snapshot = {
        "prompt": SCRIPT, "completion_model": "editor", "text_model": "director",
        "script_ratio": "9:16", "shared_bible": {
            "episode": 2, "episode_context": "乙刚刚下班",
            "script_info": {"cast": "乙是甲的同事", "outline": "回家", "notes": "雨天"},
        },
    }

    def execute(kind, alias, request, quote):
        assert kind == "text" and request.model == "editor"
        assert request.method == "POST" and request.path == "/v1/chat/completions"
        reply.material = json.loads(json.loads(request.content)["messages"][1]["content"])
        return replace(execute_fake(kind, alias, request, quote),
                       response=httpx.Response(200, content=reply.content))

    api.execute_quoted = execute

    def run(**changes):
        defaults = dict(
            item_id="a" * 32, owner_user_id=billing.USER_ID, project_id=billing.PROJECT_ID,
            input_snapshot=snapshot, settlement_key="b" * 32, billing_job_id=None,
        )
        with Session(e2e.db.get_bind()) as db:
            return billed_completion(
                db=db, newapi=api, settings=e2e.settings, media_store=e2e.store,
                context=SimpleNamespace(**{**defaults, **changes}),
            )

    return SimpleNamespace(run=run, snapshot=snapshot, reply=reply, api=api)


def test_staged_edits_replayed_across_fresh_sessions_without_another_charge(completion, e2e):
    candidate, meta = completion.run()
    assert candidate == ADDED and completion.snapshot["prompt"] == SCRIPT
    job = e2e.db.scalars(select(GenerationJob)).one()
    assert job.status == "billed" and job.result_visible
    assert job.project_id == billing.PROJECT_ID
    assert (job.capability, job.operation, job.model) == ("text", "script_completion", "editor")
    assert meta == {"completion_status": "applied", "completion_job_id": job.id}
    payload = completion.reply.material
    assert payload["cast"] == "乙是甲的同事" and payload["episode_context"] == "乙刚刚下班"
    assert payload["outline"] == "回家" and payload["notes"] == "雨天"
    assert payload["first_body_line"] == 2 and payload["episode"] == 2
    assert payload["max_added_chars"] == 10000 - len(SCRIPT)
    assert "idempotency_key" not in payload
    for retry in ({"settlement_key": "e" * 32}, {"billing_job_id": "f" * 32}):
        assert completion.run(**retry) == (candidate, meta)
    assert len(completion.api.execute_calls) == 1
    assert e2e.count_entries(f"consume:{job.id}") == 1
    completion.api.list_models.assert_called_once_with("text")
    with pytest.raises(PermanentTaskError):
        completion.run(billing_job_id=job.id)
    with pytest.raises(PermanentTaskError):
        completion.run(project_id="c" * 32)
    with pytest.raises(PermanentTaskError):
        completion.run(input_snapshot={**completion.snapshot, "prompt": "第三集\n乙："})
    record = e2e.store.read_artifact(job.project_id, f".script-completion-{job.id}.json")
    assert set(record) == {"input", "status", "output"}
    assert len(completion.api.execute_calls) == 1


@pytest.mark.parametrize("finding", [
    suggestion(1, "不能补标题。"), suggestion(4, "甲：改成我。"),
    suggestion(3, "门一开。\n第三集 回忆"), suggestion(3, "【第三集】"),
    suggestion(3, "剧名：换片名"), suggestion(3, "换集\u2028---\n重来"),
    suggestion(3, "EPISODE 02"), suggestion(3, "字" * 10000), suggestion(3, "3-1 日外 码头"),
])
def test_reject_untrusted_automatic_edit_without_charging_or_resubmitting(completion, e2e, finding):
    completion.reply.content = response(finding)
    for _ in range(2):
        script, meta = completion.run()
        assert script == SCRIPT and meta["completion_status"] == "skipped"
    job = e2e.db.scalars(select(GenerationJob)).one()
    assert job.status.endswith("_no_charge") and not job.result_visible
    assert e2e.count_entries(f"consume:{job.id}") == 0
    assert len(completion.api.execute_calls) == 1


def test_late_receipt_cannot_change_director_or_cleanup_input(completion, e2e):
    receipt = completion.api.get_request_receipt
    completion.api.get_request_receipt = Mock(side_effect=NewApiCallError("offline"))
    original, meta = completion.run()
    assert original == SCRIPT and meta["completion_status"] == "skipped"
    job_id = meta["completion_job_id"]
    completion.api.get_request_receipt = receipt
    e2e.force_due(job_id)
    assert billing.reconcile_due_jobs(
        e2e.db, completion.api, billing.NOW, 1, settings=e2e.settings, media_store=e2e.store,
    ) == 1
    assert e2e.count_entries(f"consume:{job_id}") == 1
    assert completion.run() == (original, meta)
    assert len(completion.api.execute_calls) == 1


def test_complete_script_not_duplicated(completion):
    completion.reply.content = response()
    result = completion.run()
    assert result[0] == SCRIPT and result[1]["completion_status"] == "unchanged"
    assert completion.run() == result and len(completion.api.execute_calls) == 1


@pytest.mark.parametrize("reason", ["wrong_model", "balance", "replay", "repair", "full", "offline"])
def test_skip_without_a_provider_reservation(completion, e2e, reason):
    kwargs = {}
    if reason == "wrong_model":
        completion.snapshot["completion_model"] = "video-model"
    elif reason == "balance":
        e2e.db.get(billing.WalletAccount, billing.WALLET_ID).balance_units = 0
        e2e.db.commit()
    elif reason == "replay":
        kwargs["billing_job_id"] = "d" * 32
    elif reason == "repair":
        completion.snapshot["repair"] = {"attempt": 1}
    elif reason == "full":
        completion.snapshot["prompt"] = "字" * 10000
    else:
        completion.api.list_models.side_effect = NewApiCallError("offline")
    assert completion.run(**kwargs) == (completion.snapshot["prompt"], {"completion_status": "skipped"})
    assert not completion.api.execute_calls and not e2e.db.scalar(select(GenerationJob))


def test_crash_after_settlement_resumes_from_hidden_receipt(completion, e2e, monkeypatch):
    from server.app import script_completion_billing

    with monkeypatch.context() as patch:
        patch.setattr(script_completion_billing, "_freeze", Mock(side_effect=OSError("interrupted")))
        with pytest.raises(OSError):
            completion.run()
    job = e2e.db.scalars(select(GenerationJob)).one()
    assert job.result_visible and job.status == "billed"
    assert completion.run() == (ADDED, {
        "completion_job_id": job.id, "completion_status": "applied",
    })
    assert len(completion.api.execute_calls) == e2e.count_entries(f"consume:{job.id}") == 1
    job.result_sha256 = "d" * 64
    e2e.db.commit()
    with pytest.raises(PermanentTaskError):
        completion.run()
    assert len(completion.api.execute_calls) == 1
