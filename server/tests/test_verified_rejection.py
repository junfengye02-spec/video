"""Container command tests. SQLite and mock HTTP only."""

from datetime import datetime, timezone
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from server.app.auth.models import AdminAuditLog
from server.app.billing import verified_rejection as cli
from server.app.billing.models import BillingReconciliation, BillingSetting, CostReceipt, GenerationJob
from server.app.billing.service import BillingService
from server.app.generation_units.models import VideoGenerationUnit
from server.app.provider.newapi import (
    NewApiClient, NewApiError, TokenScopedQuote, UsageQuote,
)
from server.app.storage import WorkbenchStore
from server.app.tasks.models import TaskBatch
from server.app.wallet.models import WalletAccount, WalletHold
from server.tests import test_async_tasks as tasks
from server.tests import test_newapi_client as api


task_store = tasks.task_store
rotated_settings = api.rotated_settings
JOB = "c" * 32
KEY = JOB * 2
UNIT = "unit-5"
PID = "11111111111141118111111111111111"


@pytest.fixture
def project_id(monkeypatch):
    monkeypatch.setattr(tasks, "PROJECT_ID", PID)


@pytest.fixture
def case(tmp_path, project_id, task_store, rotated_settings):
    store = WorkbenchStore(projects_root=tmp_path / "projects")
    store.project_dir(PID).mkdir()
    store.record_generation_unit_video_intent(
        project_id=PID, job_id=JOB, generation_unit_id=UNIT,
        generation_unit_revision=1, generation_key=KEY,
    )
    batch_id, _ = tasks._submit(task_store, tasks._request(
        task_type="generation_unit_video.generate", items=[{
            "idempotency_key": UNIT, "model": "video-model",
            "target_entity_type": "generation_unit", "target_entity_id": UNIT,
            "target_entity_version": 1, "settlement_key": JOB,
            "generation_key": KEY, "generation_revision": 1,
        }],
    ))
    now = int(time.time())
    expires = now + 60
    with task_store() as db:
        engine = db.get_bind()
        db.add_all([
            BillingSetting(id=1, multiplier_bps=10_000, version=0),
            WalletAccount(id="d" * 32, user_id=tasks.ALICE.id, held_units=0, balance_units=100_000_000),
        ])
        db.commit()
        service = BillingService(db, rotated_settings, store.inspect_staged_artifact)
        service.reserve_provider_call(
            user_id=tasks.ALICE.id, project_id=PID, job_id=JOB, parent_job_id=None,
            capability="video", operation=f"generation_unit:{UNIT}:v1", provider_method="POST",
            provider_route="/v1/videos", quote=TokenScopedQuote(
                token_alias="video-v1", quote=UsageQuote.model_validate({**api.QUOTE, "expires_at": expires})
            ),
        )
        service.bind_provider_reference(JOB, "task", api.TASK_ID)
        service.mark_receipt_pending(JOB)
        row = db.scalars(select(BillingReconciliation)).one()
        row.last_error = "video_task_not_found"
        row.next_retry_at = datetime.fromtimestamp(now + 300, timezone.utc)
        batch = db.get(TaskBatch, batch_id)
        item = batch.items[0]
        batch.status = item.status = "waiting_provider"
        item.billing_job_id = JOB
        db.add(VideoGenerationUnit(
            project_id=PID, id=UNIT, revision=1, plan_id="b" * 64,
            status="waiting_provider", active=False, source_shot_ids_json=["s1"],
            source_shot_versions_json={"s1": 1}, source_beat_ids_json=[],
            provider="newapi", model_id="video-model", operation="image_to_video",
            profile_revision="v1", profile_json={}, task_item_id=item.id,
            billing_job_id=JOB, execution_key=KEY,
        ))
        db.commit()

    receipt = dict(
        reference_type="task", reference_id=api.TASK_ID, status="not_chargeable",
        model="video-model", quota=0, refunded_quota=0, quota_per_unit=500000.5,
        pricing_version="sha256:pricing", cost_currency="USD", cost_amount_micro=0,
        settled_at=now - 1,
    )
    return SimpleNamespace(
        db=task_store, batch_id=batch_id, engine=engine, store=store, settings=rotated_settings,
        data=dict(quote_id=api.QUOTE_ID, task_id=api.TASK_ID, request_id=api.REQUEST_ID,
                  evidence_sha256="a" * 64, receipt=receipt),
        quote=dict(quote_id=api.QUOTE_ID, status="failed", reference_type="task",
                   reference_id=api.TASK_ID, created_at=now - 20, expires_at=expires,
                   consumed_at=now - 15, updated_at=now - 1),
        request=dict(receipt, reference_type="request", reference_id=api.REQUEST_ID, settled_at=now - 10),
        task=httpx.Response(404),
    )


def run(case, **kwargs):
    transport = api.SequenceTransport([
        httpx.Response(200, json=case.quote), case.task, httpx.Response(200, json=case.request),
    ])
    with NewApiClient(case.settings, transport=transport) as client:
        result = cli.verify_rejection(
            engine=case.engine, settings=case.settings, store=case.store, client=client,
            job_id=JOB, raw=json.dumps(case.data).encode(), **kwargs,
        )
    assert all(r.method == "GET" and r.headers["authorization"] == "Bearer old-video" for r in transport.requests)
    assert [r.url.path for r in transport.requests] == [
        "/api/usage/quote/" + api.QUOTE_ID, "/api/usage/receipt/task/" + api.TASK_ID,
        "/api/usage/receipt/request/" + api.REQUEST_ID,
    ]
    return result


def unchanged(case):
    with case.db() as db:
        assert db.get(GenerationJob, JOB).status == "receipt_pending"
        assert db.scalars(select(WalletHold.status)).one() == "active"
        assert db.scalars(select(BillingReconciliation.last_error)).one() == "video_task_not_found"
        assert db.scalars(select(WalletAccount.held_units)).one() > 0
        assert db.scalar(select(CostReceipt)) is None
        assert db.scalar(select(AdminAuditLog)) is None
        assert db.get(TaskBatch, case.batch_id).items[0].status == "waiting_provider"


@pytest.mark.parametrize("existing", [True, False])
def test_operator_rejection_is_dry_by_default_then_atomic_and_idempotent(case, existing):
    if existing:
        case.task = httpx.Response(200, json=case.data["receipt"])
    assert run(case) == "eligible"
    unchanged(case)
    assert run(case, apply=True) == "applied"
    assert run(case, apply=True) == "already_applied"
    case.data["evidence_sha256"] = "b" * 64
    with pytest.raises(cli.VerificationError):
        run(case, apply=True)
    with case.db() as db:
        assert db.get(GenerationJob, JOB).status == "failed_no_charge"
        assert db.scalars(select(WalletHold.status)).one() == "released"
        assert db.scalars(select(WalletAccount.held_units)).one() == 0
        assert db.scalars(select(WalletAccount.balance_units)).one() == 100_000_000
        assert db.scalars(select(BillingReconciliation.status)).one() == "resolved"
        assert db.scalars(select(CostReceipt.status)).one() == "not_chargeable"
        audit = db.scalars(select(AdminAuditLog)).one()
        assert "a" * 64 in audit.after_json and api.REQUEST_ID not in audit.after_json
        item = db.get(TaskBatch, case.batch_id).items[0]
        assert item.status == "failed" and item.generation_key == KEY and item.billing_job_id == JOB
        assert db.get(VideoGenerationUnit, (PID, UNIT, 1)).status == "failed"


@pytest.mark.parametrize("change", [
    {"status": "pending"}, {"reference_id": api.OTHER_REQUEST_ID}, {"model": "other"},
    {"cost_amount_micro": 1}, {"quota": 1}, {"refunded_quota": 1},
    {"pricing_version": "other"}, {"quota_per_unit": 5}, {"settled_at": 1},
])
def test_mismatched_or_unsettled_request_is_refused(case, change):
    case.request.update(change)
    with pytest.raises((cli.VerificationError, NewApiError)):
        run(case, apply=True)
    unchanged(case)


@pytest.mark.parametrize("change", ["wrong_task", "consuming", "missing_time", "future", "conflict", "outage"])
def test_conflicting_evidence_is_refused(case, change):
    if change == "wrong_task":
        case.quote["reference_id"] = api.OTHER_TASK_ID
    elif change == "consuming":
        case.quote["status"] = "consuming"
    elif change == "missing_time":
        case.quote["consumed_at"] = None
    elif change == "future":
        case.quote["updated_at"] = case.data["receipt"]["settled_at"] = int(time.time()) + 600
    elif change == "conflict":
        case.task = httpx.Response(200, json={**case.data["receipt"], "status": "pending"})
    else:
        case.task = httpx.Response(502)
    with pytest.raises((cli.VerificationError, NewApiError)):
        run(case, apply=True)
    unchanged(case)


def test_projection_failure_rolls_back_receipt_hold_and_audit(case, monkeypatch):
    monkeypatch.setattr(cli.TaskService, "fail_provider_wait", lambda *args, **kwargs: 0)
    with pytest.raises(cli.VerificationError, match="task_changed"):
        run(case, apply=True)
    unchanged(case)


@pytest.mark.parametrize("blocker", ["lease", "artifact", "takeover", "hold"])
def test_inflight_claim_existing_media_or_changed_execution_prevents_apply(case, blocker):
    with case.db() as db:
        if blocker == "lease":
            db.scalars(select(BillingReconciliation)).one().last_error = "video_recheck:video_task_not_found"
        elif blocker == "artifact":
            db.get(GenerationJob, JOB).result_staged = True
        elif blocker == "takeover":
            db.get(VideoGenerationUnit, (PID, UNIT, 1)).execution_key = "e" * 64
        else:
            db.scalars(select(WalletHold)).one().amount_units += 1
        db.commit()
    with pytest.raises(cli.VerificationError):
        run(case, apply=True)
    with case.db() as db:
        assert db.scalar(select(WalletHold.status)) == "active"
        assert db.scalar(select(CostReceipt)) is None


def test_cli_reads_stdin_only_and_reports_no_private_values(case, monkeypatch, capsys):
    import io
    import sys

    from server.app.db import session
    from server.app import settings

    transport = api.SequenceTransport([
        httpx.Response(200, json=case.quote), case.task, httpx.Response(200, json=case.request),
    ])
    monkeypatch.setattr(cli, "NewApiClient", lambda cfg: NewApiClient(cfg, transport=transport))
    monkeypatch.setattr(session, "engine", case.engine)
    monkeypatch.setattr(session, "settings", case.settings)
    monkeypatch.setattr(settings, "DEFAULT_PROJECTS_ROOT", case.store.projects_root)
    monkeypatch.setattr(sys, "argv", ["verified_rejection", "--job-id", JOB])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(case.data).encode())))
    assert cli.main() == 0
    assert capsys.readouterr().out == '{"status": "eligible"}\n'
    unchanged(case)

    case.data["evidence_sha256"] = "PRIVATE"
    monkeypatch.setattr(sys, "argv", ["verified_rejection", "--job-id", JOB, "--apply"])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(case.data).encode())))
    assert cli.main() == 1
    assert json.loads(capsys.readouterr().err) == {"status": "refused", "code": "ValidationError"}
    assert len(transport.requests) == 3
    unchanged(case)
