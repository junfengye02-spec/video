"""Episode video recovery. Polling an existing job never authorizes a new one."""

import hashlib
from datetime import timezone

from fastapi import HTTPException
from sqlalchemy import select, update

from server.app.billing.lease import VIDEO_RECHECK_PREFIX, VIDEO_UNCONFIRMED, VIDEO_TASK_MISSING, database_now
from server.app.billing.models import BillingReconciliation, GenerationJob
from server.app.tasks.models import TaskBatch, TaskItem
from server.app.tasks.service import GENERATION_UNIT_VIDEO_TASK_TYPE, TaskService



def _waiting(batch_ids, owner):
    return (
        select(
            TaskItem.batch_id,
            TaskItem.provider_wait_started_at,
            BillingReconciliation.id,
            BillingReconciliation.last_error,
        )
        .join(TaskBatch, TaskBatch.id == TaskItem.batch_id)
        .join(GenerationJob, GenerationJob.id == TaskItem.billing_job_id)
        .join(BillingReconciliation, BillingReconciliation.job_id == GenerationJob.id)
        .where(
            TaskItem.batch_id.in_(batch_ids),
            TaskItem.status == "waiting_provider",
            TaskBatch.owner_user_id == owner,
            GenerationJob.user_id == owner,
            GenerationJob.project_id == TaskBatch.project_id,
            GenerationJob.capability == "video",
            GenerationJob.chargeable.is_(True),
            BillingReconciliation.status == "open",
            BillingReconciliation.reason.in_(("provider_completion", "reference_recovery", "receipt_pending")),
            BillingReconciliation.last_error.is_not(None),
        )
    )


def waiting_states(db, batch_ids, owner):
    # Only diagnostic codes leave the billing layer. Do not return provider
    # details, token aliases or task IDs to an episode dashboard.
    states = {}
    now = database_now(db)
    for batch_id, started, _, error in db.execute(_waiting(batch_ids, owner)):
        state = states.setdefault(batch_id, {"provider_wait": "checking"})
        if not error.startswith(VIDEO_RECHECK_PREFIX):
            state["provider_wait"] = "unconfirmed"
        if started:
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            state["provider_wait_seconds"] = max(
                state.get("provider_wait_seconds", 0), int((now - started).total_seconds())
            )
    return states


def request_recheck(db, batch):
    # A claim clears the error or marks it as being checked. CAS on the old error as well as the
    # open row prevents a click from shortening a live worker's lease.
    now = database_now(db)
    for _, _, row_id, error in db.execute(_waiting([batch.id], batch.owner_user_id)).all():
        if error.startswith(VIDEO_RECHECK_PREFIX):
            continue
        # Retain the ambiguous submission marker through manual checks.
        code = VIDEO_TASK_MISSING if error.startswith(("ProviderTaskNotFound", VIDEO_TASK_MISSING)) else VIDEO_UNCONFIRMED
        db.execute(
            update(BillingReconciliation)
            .where(
                BillingReconciliation.id == row_id,
                BillingReconciliation.status == "open",
                BillingReconciliation.last_error == error,
            )
            .values(next_retry_at=now, last_error=VIDEO_RECHECK_PREFIX + code)
        )


def retry_candidates(db, batch, *, lock=False):
    """Offer only failed roots for which a new execution is provably safe."""
    if batch.task_type != GENERATION_UNIT_VIDEO_TASK_TYPE or batch.status not in (
        "failed", "partial_failure"
    ):
        return [], None
    service = TaskService(db)
    query = (
        select(TaskItem)
        .where(TaskItem.batch_id == batch.id, TaskItem.status == "failed")
        .order_by(TaskItem.position)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    items = [
        item for item in db.scalars(query)
        if service.can_retry_uncharged_unit(batch, item, lock=lock)
    ]
    if not items:
        return [], None
    # A stale double click must not retry a later failure of the same item.
    fingerprint = "|".join(f"{item.id}:{item.generation_key}" for item in items)
    return items, hashlib.sha256(fingerprint.encode()).hexdigest()


def retry_failed_units(db, run, episode, batch, retry_key):
    if not episode.error or run.status not in ("attention", "running"):
        raise HTTPException(409, "该集当前不可重试，请刷新后检查进度")
    items, key = retry_candidates(db, batch, lock=True)
    if not items or key != retry_key:
        raise HTTPException(409, "失败单元已变化，请刷新后核对")
    service = TaskService(db)
    for item in items:
        service.retry_owned_item(
            batch_id=batch.id, item_id=item.id, owner_user_id=run.owner_user_id,
            project_id=episode.project_id, commit=False,
        )
    episode.error = None
    run.status = "running"
