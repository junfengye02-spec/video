"""Recover individual failed episode references without submitting a second batch."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select

from server.app.billing.models import CostReceipt, GenerationJob
from server.app.projects.models import EpisodeRun
from server.app.projects.repository import ProjectRepository
from server.app.tasks.models import TaskBatch, TaskItem
from server.app.tasks.service import (
    RESOURCE_IMAGE_TASK_TYPE, TaskConflict, TaskService, _is_uncharged_image,
)
from server.app.wallet.models import WalletEntry, WalletHold

_BACKOFF_SECONDS = (3, 10, 30)
_NEVER_SUBMITTED = {
    "provider_not_submitted_no_charge",
    "provider_pricing_unavailable_no_charge",
    "provider_pricing_unstable_no_charge",
    "provider_quote_rate_limited_no_charge",
}


@dataclass(frozen=True)
class Failure:
    item: TaskItem
    reason: str
    manual: bool = False
    automatic: bool = False
    pending: bool = False

    @property
    def label(self):
        return str(self.item.input_snapshot.get("label") or self.item.target_entity_id or "参考图")[:100]


def _failure(item, job, hold, receipt, consumed):
    if item.attempt_count >= 10:
        return Failure(item, "已达到重试次数上限")
    if (
        item.target_entity_type != "resource_asset" or not _is_uncharged_image(item, job)
        or job.result_staged or not hold or hold.user_id != job.user_id
        or hold.status != "released" or hold.captured_at or not hold.released_at or consumed
    ):
        return Failure(item, "未确认可安全重试，请核对任务和账单")
    reason = {
        "provider_result_missing_no_charge": "未取得可用图片",
        "provider_rejected_no_charge": "供应商拒绝请求",
        "provider_not_submitted_no_charge": "请求未提交",
        "provider_quote_rate_limited_no_charge": "供应商限流",
        "provider_pricing_unavailable_no_charge": "暂时无法获取报价",
    }.get(job.status, "出图失败")
    if receipt is None and job.status in _NEVER_SUBMITTED and not job.provider_reference_id:
        return Failure(item, reason, manual=True, automatic=True)
    if not receipt or receipt.status in {"pending", "refund_pending"}:
        return Failure(item, reason + "，供应商回执待确认", pending=True)
    equivalent_price = (
        receipt.status == "settled" and receipt.refunded_quota == 0
        and receipt.quota == job.quote_estimated_quota
        and receipt.cost_amount_micro == job.quote_estimated_provider_cost_micro
    )
    if (
        not job.provider_reference_id or job.provider_reference_type != "request"
        or receipt.reference_type != "request"
        or receipt.reference_id != job.provider_reference_id or receipt.model != job.model
        or not receipt.pricing_version or not receipt.settled_at
        or (receipt.pricing_version != job.quote_pricing_version and not equivalent_price)
        or receipt.quota_per_unit != job.quote_quota_per_unit
    ):
        return Failure(item, "供应商回执与请求不符，需核对")
    # A released user hold is not proof that the upstream request was free.
    if receipt.status == "settled" and receipt.refunded_quota == 0:
        return Failure(item, reason + "，原请求已由供应商结算", manual=True)
    no_charge = receipt.cost_amount_micro == 0 and (
        (receipt.status == "not_chargeable" and receipt.refunded_quota == 0)
        or (receipt.status == "refunded" and receipt.refunded_quota > 0
            and receipt.refunded_quota == job.quote_estimated_quota
            and receipt.quota in (0, job.quote_estimated_quota))
    )
    if not no_charge:
        return Failure(item, "退款未核实，需核对")
    return Failure(item, reason, manual=True, automatic=job.status != "provider_rejected_no_charge")


def failures(db, batch, *, lock=False):
    if not batch or batch.task_type != RESOURCE_IMAGE_TASK_TYPE or batch.status not in ("failed", "partial_failure"):
        return []
    query = (
        select(TaskItem, GenerationJob, WalletHold, CostReceipt, WalletEntry.id)
        .outerjoin(GenerationJob, GenerationJob.id == TaskItem.billing_job_id)
        .outerjoin(WalletHold, WalletHold.job_id == GenerationJob.id)
        .outerjoin(CostReceipt, CostReceipt.job_id == GenerationJob.id)
        .outerjoin(WalletEntry, WalletEntry.idempotency_key == "consume:" + GenerationJob.id)
        .where(TaskItem.batch_id == batch.id, TaskItem.status == "failed")
        .order_by(TaskItem.position)
    )
    if lock:
        query = query.with_for_update(of=TaskItem).execution_options(populate_existing=True)
    return [_failure(*row) for row in db.execute(query)]


def retry_key(items):
    if not items:
        return None
    identities = "|".join(f"{i.id}:{i.billing_job_id}" for i in items)
    return hashlib.sha256(identities.encode()).hexdigest()


def describe(db, batch):
    failed = failures(db, batch)
    if not failed:
        return {}
    eligible = [f.item for f in failed if f.manual]
    result = {"asset_failures": [
        {"label": f.label, "reason": f.reason, "retryable": f.manual} for f in failed
    ]}
    if eligible:
        result["asset_retry_key"] = retry_key(eligible)
    return result


def recover(db, store, run, episode, *, key=None):
    """Automatic calls come only from a running lease. User retries require a matching key."""
    automatic = key is None
    token = run.lease
    current = db.scalar(select(EpisodeRun).where(EpisodeRun.id == run.id)
                        .with_for_update().execution_options(populate_existing=True))
    if automatic and (current.status != "running" or current.lease != token):
        return
    batch = db.scalar(select(TaskBatch).where(
        TaskBatch.id == episode.task_id, TaskBatch.owner_user_id == run.owner_user_id,
        TaskBatch.project_id == episode.project_id,
    ).with_for_update().execution_options(populate_existing=True))
    if automatic and batch and batch.status not in {"failed", "partial_failure"}:
        return
    failed = failures(db, batch, lock=True)
    if automatic:
        items = [f.item for f in failed if f.automatic and f.item.attempt_count <= len(_BACKOFF_SECONDS)]
        if not items:
            # A final receipt can arrive after the image request has failed.
            if any(f.pending for f in failed) and batch.completed_at:
                age = datetime.now(timezone.utc) - batch.completed_at.replace(tzinfo=timezone.utc)
                if age < timedelta(seconds=90):
                    return
            episode.error = "参考图生成未完成，请检查失败资产"
            return
    else:
        items = [f.item for f in failed if f.manual]
        if not items or key != retry_key(items):
            raise HTTPException(409, "失败资产已变化，请刷新后再试")

    ProjectRepository(db).require_owned_for_update(episode.project_id, run.owner_user_id)
    store.assert_project_available(episode.project_id)
    assets = {a["id"]: a for a in store.read_asset_library(episode.project_id)}
    service = TaskService(db)
    for item in items:
        asset = assets.get(item.target_entity_id)
        if not asset or asset.get("reference_images") or (asset.get("version") or 1) != item.target_entity_version:
            raise HTTPException(409, "资产已更新，请核对最新参考图")
    for item in items:
        try:
            service.retry_owned_item(
                batch_id=batch.id, item_id=item.id, owner_user_id=run.owner_user_id,
                project_id=episode.project_id, commit=False,
            )
        except TaskConflict:
            raise HTTPException(409, "资产任务状态已变化，请刷新后再试") from None
        if automatic:
            delay = _BACKOFF_SECONDS[max(0, item.attempt_count - 1)]
            item.next_attempt_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
    episode.error = None
    run.status = "running"
