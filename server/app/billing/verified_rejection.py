"""Settle one operator-audited rejected unit. No provider POST or task dispatch.

python -m server.app.billing.verified_rejection --job-id JOB [--apply] < evidence.json

The trusted input must be the gateway operator's audit record. Public receipts
alone cannot establish the association between a request and an uncreated task.
"""

from __future__ import annotations

import argparse
from datetime import timezone
import hashlib
import json
import re
import sys

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.assets.models import MediaAsset
from server.app.auth.models import AdminAuditLog
from server.app.billing.lease import (
    VIDEO_TASK_MISSING, claim_reconciliation, database_now, resolve_claim,
)
from server.app.billing.models import BillingReconciliation, CostReceipt, GenerationJob
from server.app.billing.money import provider_micro_to_charge_units
from server.app.billing.service import BillingService, _canonical_json, _receipt_payload
from server.app.generation_units.models import VideoGenerationUnit
from server.app.generation_units.publication import _intent_matches
from server.app.projects.models import ProjectRecord
from server.app.provider.newapi import (
    NewApiClient, ReceiptNotFound, UsageReceipt, _StrictNewApiModel,
    _validate_json_model, _validate_quote_id, _validate_request_id, _validate_task_id,
)
from server.app.tasks.models import TaskBatch, TaskItem
from server.app.tasks.service import TaskService, _matches_unit_job
from server.app.wallet.models import WalletAccount, WalletEntry, WalletHold


_MAX_BYTES = 16_384
_ACTION = "billing.verified_video_rejection"
_ACTOR = "system:verified-rejection"


class VerificationError(ValueError):
    """Fixed operator diagnostics only. Do not echo input or gateway details."""


def _require(ok, code):
    if not ok:
        raise VerificationError(code)


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Evidence(_StrictNewApiModel):
    quote_id: str
    request_id: str
    task_id: str
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    receipt: UsageReceipt

    @property
    def audit(self):
        return json.dumps({
            "evidence_sha256": self.evidence_sha256,
            "request_sha256": _digest(self.request_id),
            "submission_sha256": _digest(self.quote_id + ":" + self.task_id),
            "receipt_sha256": _digest(_canonical_json(_receipt_payload(self.receipt))),
        }, sort_keys=True)


def _parse(raw: bytes) -> Evidence:
    _require(0 < len(raw) <= _MAX_BYTES, "invalid_evidence_size")
    data = _validate_json_model(Evidence, raw)
    _validate_quote_id(data.quote_id)
    _validate_task_id(data.task_id)
    _validate_request_id(data.request_id)
    r = data.receipt
    _require(
        r.reference_type == "task" and r.reference_id == data.task_id
        and r.status == "not_chargeable" and r.settled_at
        and r.quota == r.refunded_quota == r.cost_amount_micro == 0,
        "invalid_zero_cost_receipt",
    )
    return data


def _quote_binding(job, data):
    r = data.receipt
    _require(
        job and job.chargeable and not job.parent_job_id
        and job.capability == job.token_kind == "video"
        and (job.provider_method, job.provider_route) == ("POST", "/v1/videos")
        and job.provider_reference_type == "task"
        and job.provider_reference_id == data.task_id and job.quote_id == data.quote_id
        and job.token_alias and job.model == r.model
        and job.quote_pricing_version == r.pricing_version
        and job.quote_quota_per_unit == r.quota_per_unit > 0
        and not (job.result_staged or job.result_visible or job.result_locator or job.result_sha256),
        "job_mismatch",
    )
    expiry = job.quote_expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return job.token_alias, int(expiry.timestamp())


def _verify_gateway(client, data, alias, expiry):
    quote = client.get_quote_status("video", alias, data.quote_id)
    _require(
        quote.quote_id == data.quote_id and quote.status == "failed"
        and quote.reference_type == "task" and quote.reference_id == data.task_id
        and quote.expires_at == expiry and quote.consumed_at
        and 0 < quote.created_at <= quote.consumed_at <= expiry,
        "gateway_rejection_unconfirmed",
    )
    try:
        existing = client.get_task_receipt("video", alias, data.task_id)
    except ReceiptNotFound:
        pass
    else:
        _require(existing == data.receipt, "conflicting_task_receipt")
    request = client.get_rejected_video_request_receipt(alias, data.request_id)
    _require(
        request.settled_at
        and quote.consumed_at <= request.settled_at <= data.receipt.settled_at == quote.updated_at
        and request == data.receipt.model_copy(update={
            "reference_type": "request", "reference_id": data.request_id,
            "settled_at": request.settled_at,
        }), "request_receipt_mismatch",
    )


def _lock(db, model, *conditions):
    return db.scalars(select(model).where(*conditions).with_for_update(nowait=True)).one_or_none()


def _verify_unit(db, job, store):
    item = _lock(db, TaskItem, TaskItem.billing_job_id == job.id)
    _require(
        item and item.status == "waiting_provider" and not item.claimed_by
        and item.lease_expires_at is None and item.generation_key
        and not (set(item.result_snapshot or {}) - {"provider_progress"}),
        "task_not_waiting",
    )
    batch = _lock(db, TaskBatch, TaskBatch.id == item.batch_id)
    _require(batch and _matches_unit_job(item, batch, job), "execution_mismatch")
    project = _lock(db, ProjectRecord, ProjectRecord.id == job.project_id)
    _require(project and project.owner_user_id == job.user_id, "owner_mismatch")
    unit = _lock(
        db, VideoGenerationUnit, VideoGenerationUnit.project_id == job.project_id,
        VideoGenerationUnit.id == item.target_entity_id,
        VideoGenerationUnit.revision == item.target_entity_version,
    )
    _require(
        unit and unit.task_item_id == item.id and unit.billing_job_id == job.id
        and unit.execution_key == item.generation_key and unit.model_id == job.model
        and unit.status == "waiting_provider" and not unit.active
        and not unit.output_asset_id and not unit.output_path,
        "unit_mismatch",
    )
    _require(
        db.scalar(select(MediaAsset.id).where(MediaAsset.generation_job_id == job.id)) is None
        and db.scalar(select(VideoGenerationUnit.id).where(
            VideoGenerationUnit.project_id == job.project_id,
            VideoGenerationUnit.id == unit.id,
            VideoGenerationUnit.revision > unit.revision,
        )) is None,
        "superseded_or_published",
    )
    store.assert_project_available(job.project_id)
    intent = store.read_video_generation_intent(job.project_id, job.id)
    hidden = store.project_dir(job.project_id) / "assets" / "video" / ".hidden"
    _require(
        _intent_matches(intent, unit)
        and not any(p.is_symlink() for p in (hidden.parent.parent, hidden.parent, hidden))
        and not any(p.exists() or p.is_symlink() for p in (
            hidden / job.id, hidden / f".{job.id}.partial",
        )), "unexpected_media_or_intent",
    )
    return item


def _verify_hold(db, job, hold):
    account = _lock(db, WalletAccount, WalletAccount.user_id == job.user_id)
    _require(
        hold and hold.user_id == job.user_id and hold.status == "active"
        and hold.captured_at is None and hold.released_at is None
        and hold.amount_units == provider_micro_to_charge_units(
            job.quote_estimated_provider_cost_micro, job.multiplier_bps
        )
        and account and account.held_units >= hold.amount_units
        and db.scalar(select(WalletEntry.id).where(
            WalletEntry.source_type == "generation_job",
            WalletEntry.source_id == job.id, WalletEntry.kind == "consume",
        )) is None,
        "hold_mismatch",
    )


def verify_rejection(*, engine, settings, store, client, job_id: str, raw: bytes, apply=False):
    _require(re.fullmatch(r"[0-9a-f]{32}", job_id), "invalid_job_id")
    data = _parse(raw)
    audit_id = _digest(_ACTION + ":" + data.request_id)[:32]
    # No locks or checked-out database connections while contacting the gateway.
    with Session(engine) as db:
        binding = _quote_binding(db.get(GenerationJob, job_id), data)
    _verify_gateway(client, data, *binding)

    # BillingService and TaskService commit their sessions. Keep all writes
    # inside a single external transaction, including audit and lease fencing.
    with engine.begin() as connection, Session(
        connection, expire_on_commit=False, join_transaction_mode="rollback_only"
    ) as db:
        job = _lock(db, GenerationJob, GenerationJob.id == job_id)
        _require(_quote_binding(job, data) == binding, "job_changed")
        _require(data.receipt.settled_at <= int(database_now(db).timestamp()), "future_receipt")
        audit = _lock(db, AdminAuditLog, AdminAuditLog.id == audit_id)
        receipt = _lock(db, CostReceipt, CostReceipt.job_id == job_id)
        hold = _lock(db, WalletHold, WalletHold.job_id == job_id)
        if audit:
            _require(
                audit.action == _ACTION and audit.admin_user_id == _ACTOR
                and audit.object_id == job_id and audit.after_json == data.audit
                and job.status == "failed_no_charge" and hold and hold.status == "released"
                and receipt and receipt.raw_canonical_json == _canonical_json(_receipt_payload(data.receipt)),
                "conflicting_audit",
            )
            return "already_applied"
        _require(job.status == "receipt_pending" and receipt is None, "job_not_pending")
        row = _lock(
            db, BillingReconciliation, BillingReconciliation.job_id == job_id,
            BillingReconciliation.status == "open",
        )
        _require(
            row and row.reason in {"provider_completion", "reference_recovery", "receipt_pending"}
            and row.last_error == VIDEO_TASK_MISSING,
            "active_claim_or_not_missing",
        )
        item = _verify_unit(db, job, store)
        _verify_hold(db, job, hold)
        if not apply:
            return "eligible"
        # Refuse a concurrent change or a transition to runnable work anywhere
        # in this batch, even if an unrelated dependency is now satisfied.
        query = select(TaskItem.id, TaskItem.status).where(TaskItem.batch_id == item.batch_id)
        before = dict(db.execute(query.with_for_update(nowait=True)).all())
        claim = claim_reconciliation(db, job_id=job_id, reason=row.reason, require_due=False)
        _require(claim and claim.row_id == row.id and claim.video_wait == VIDEO_TASK_MISSING, "claim_lost")
        db.add(AdminAuditLog(
            id=audit_id, admin_user_id=_ACTOR, action=_ACTION,
            object_type="generation_job", object_id=job_id, after_json=data.audit,
        ))
        BillingService(db, settings, store.inspect_staged_artifact).settle_job(
            job_id, data.receipt, claim=claim
        )
        _require(resolve_claim(db, claim), "claim_lost")
        changed = TaskService(db).fail_provider_wait(
            job_id, error_code="failed_no_charge",
            error_message="原视频订单已按零费用结案，冻结已释放，可手动重试。",
        )
        after = dict(db.execute(query).all())
        _require(
            changed == 1 and after.get(item.id) == "failed"
            and before.keys() == after.keys()
            and all(status == before[key] or (
                status == "failed" and before[key] in {"waiting_provider", "waiting_dependency"}
            ) for key, status in after.items()), "task_changed",
        )
    return "applied"


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        from server.app.db.session import engine, settings
        from server.app.settings import DEFAULT_PROJECTS_ROOT
        from server.app.storage import WorkbenchStore

        store = WorkbenchStore(projects_root=DEFAULT_PROJECTS_ROOT, recover_on_startup=False)
        with NewApiClient(settings) as client:
            status = verify_rejection(
                engine=engine, settings=settings, client=client, store=store, job_id=args.job_id,
                raw=sys.stdin.buffer.read(_MAX_BYTES + 1), apply=args.apply,
            )
    except Exception as exc:
        code = str(exc) if isinstance(exc, VerificationError) else type(exc).__name__
        print(json.dumps({"status": "refused", "code": code}), file=sys.stderr)
        return 1
    print(json.dumps({"status": status}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
