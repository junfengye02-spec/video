"""Optional script cleanup has its own charge and never owns the director task."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from server.app import script_cleanup
from server.app.billing.execution import (
    PaymentRequiredQuote,
    ProviderPricingUnstable,
    ProviderResultPending,
    ProviderResultUnavailable,
    StagedProviderResult,
    execute_billed_provider_call,
    finalize_billed_sync_result,
)
from server.app.billing.lease import ReconciliationClaimLost
from server.app.billing.models import GenerationJob
from server.app.billing.service import InvalidBillingState, ProviderPricingUnavailable
from server.app.provider.newapi import NewApiError
from server.app.storage import WorkbenchStore
from server.app.tasks.service import ACTIVE_BILLING_JOB_STATUSES
from server.app.tasks.worker import PermanentTaskError, TaskExecutionContext
from server.app.wallet.service import InsufficientBalance

_OPERATION = "script_cleanup"
_ROUTE = "/v1/chat/completions"


def billed_cleanup(
    *,
    db: Session,
    newapi,
    settings,
    media_store: WorkbenchStore,
    context: TaskExecutionContext,
) -> tuple[dict | None, dict[str, Any]]:
    payload = context.input_snapshot
    model = payload["cleanup_model"]
    script = payload["prompt"]
    # Manual director retries may rotate settlement_key, but not the task item.
    job_id = uuid.uuid5(
        uuid.NAMESPACE_URL, f"openmontage:script_cleanup:{context.item_id}"
    ).hex
    if job_id in (context.billing_job_id, context.settlement_key):
        raise PermanentTaskError("task_billing_job_invalid", "清洗与导演账单不能共用")

    def owned_job():
        job = db.get(GenerationJob, job_id, populate_existing=True)
        if job is not None and (
            job.user_id != context.owner_user_id
            or job.project_id != context.project_id
            or job.parent_job_id is not None
            or not job.chargeable
            or job.capability != "text"
            or job.operation != _OPERATION
            or job.model != model
            or job.provider_method != "POST"
            or job.provider_route != _ROUTE
        ):
            raise PermanentTaskError("task_billing_job_invalid", "清洗账单与任务不匹配")
        return job

    job = owned_job()
    metadata = {"cleanup_job_id": job_id, "cleanup_status": "complete"}
    if job is None and (
        context.billing_job_id or db.get(GenerationJob, context.settlement_key)
    ):
        # A director payment replay must not start an extra upstream call.
        return None, {"cleanup_status": "fallback"}

    try:
        if job is None:
            request = script_cleanup.prepare_cleanup_request(script, model)
            if (request.method, request.path, request.model) != ("POST", _ROUTE, model):
                raise ValueError("Unexpected cleanup request")
            call = execute_billed_provider_call(
                db=db,
                newapi=newapi,
                settings=settings,
                artifact_inspector=media_store.inspect_staged_artifact,
                user_id=context.owner_user_id,
                project_id=context.project_id,
                parent_job_id=None,
                capability="text",
                operation=_OPERATION,
                request=request,
                job_id=job_id,
            )

            def persist_hidden(child_id, response):
                value = script_cleanup.parse_cleanup_response(response.content, script)
                artifact = media_store.stage_sync_result(
                    project_id=context.project_id,
                    job_id=child_id,
                    operation=_OPERATION,
                    capability="text",
                    source_reference=call.execution.reference_id,
                    content=response.content,
                )
                return StagedProviderResult(artifact.locator, artifact.sha256, value)

            staged = finalize_billed_sync_result(
                db=db,
                newapi=newapi,
                settings=settings,
                artifact_inspector=media_store.inspect_staged_artifact,
                context=call,
                persist_hidden=persist_hidden,
            )
            return staged.value, metadata
        if job.status == "billed" and job.result_visible:
            if (
                job.result_locator
                != f"workbench-hidden-sync:{context.project_id}:{job_id}"
            ):
                raise ValueError("Unexpected cleanup artifact")
            content = media_store.read_staged_sync_result(job.result_locator)
            return script_cleanup.parse_cleanup_response(content, script), metadata
    except (PaymentRequiredQuote, InsufficientBalance):
        db.rollback()
        job = owned_job()
        return None, {
            "cleanup_job_id": job.id if job else None,
            "cleanup_status": "awaiting_payment",
        }
    except (
        NewApiError,
        ProviderPricingUnavailable,
        ProviderPricingUnstable,
        ProviderResultPending,
        ProviderResultUnavailable,
        ReconciliationClaimLost,
        InvalidBillingState,
        OSError,
        ValueError,
    ):
        # Leave a submitted call's hold and reconciliation intact. Never bind
        # this optional job to the director's payment or waiting-provider state.
        db.rollback()
        job = owned_job()

    status = "fallback"
    if job and job.status in {"payment_required", "payment_required_quote"}:
        status = "awaiting_payment"
    elif job and job.status in ACTIVE_BILLING_JOB_STATUSES:
        status = "pending"
    return None, {"cleanup_job_id": job.id if job else None, "cleanup_status": status}
