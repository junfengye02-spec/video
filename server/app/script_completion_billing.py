"""Optional per-episode completion. Freeze the exact input given to downstream jobs."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from typing import Any

from pydantic import Field
from sqlalchemy.orm import Session

from server.app import script_completion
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
from server.app.tasks.worker import PermanentTaskError, TaskExecutionContext
from server.app.wallet.service import InsufficientBalance

_OPERATION = "script_completion"
_ROUTE = "/v1/chat/completions"


class _EpisodeCompletion(script_completion.CompletionInput):
    episode_context: str = Field(default="", max_length=6000)


def _payload(snapshot, job_id):
    shared = snapshot.get("shared_bible") or {}
    info = shared.get("script_info") or {}
    script = snapshot["prompt"]
    lines = script.split("\n")
    first = next((i for i, line in enumerate(lines, 1) if line.strip()), 1)
    if script_completion._BOUNDARY.match(lines[first - 1].strip()):
        first += 1
    return _EpisodeCompletion(
        idempotency_key=job_id,
        model=snapshot["completion_model"],
        episode=shared.get("episode", 1),
        episode_context=shared.get("episode_context") or "",
        script=script,
        first_body_line=first,
        max_added_chars=10000 - len(script),
        cast=info.get("cast", ""),
        outline=info.get("outline", ""),
        notes=info.get("notes", ""),
    )


def _submit(db, newapi, settings, store, context, payload):
    request = script_completion._provider_request(payload)
    if (request.method, request.path, request.model) != ("POST", _ROUTE, payload.model):
        raise ValueError("Unexpected completion request")
    billing = dict(db=db, newapi=newapi, settings=settings,
                   artifact_inspector=store.inspect_staged_artifact)
    call = execute_billed_provider_call(
        **billing, user_id=context.owner_user_id, project_id=context.project_id,
        parent_job_id=None, capability="text", operation=_OPERATION,
        request=request, job_id=payload.idempotency_key,
    )

    def persist_hidden(child_id, response):
        candidate = script_completion._preview(response.content, payload).candidate
        artifact = store.stage_sync_result(
            project_id=context.project_id, job_id=child_id, operation=_OPERATION,
            capability="text", source_reference=call.execution.reference_id,
            content=response.content,
        )
        return StagedProviderResult(artifact.locator, artifact.sha256, candidate)

    return finalize_billed_sync_result(**billing, context=call, persist_hidden=persist_hidden).value


def _freeze(store, project, name, record):
    # An expired worker may still finish after its replacement. The first
    # decision wins, even if reconciliation publishes a late response.
    staged = store.write_artifact(project, f".{uuid.uuid4().hex}.tmp", record)
    try:
        os.link(staged, staged.with_name(name))
        return record
    except FileExistsError:
        return store.read_artifact(project, name)
    finally:
        staged.unlink(missing_ok=True)


def billed_completion(
    *,
    db: Session,
    newapi,
    settings,
    media_store: WorkbenchStore,
    context: TaskExecutionContext,
) -> tuple[str, dict[str, Any]]:
    snapshot = context.input_snapshot
    original = snapshot["prompt"]
    model = snapshot.get("completion_model")
    if not model or snapshot.get("repair"):
        return original, {"completion_status": "skipped"}

    # Settlement keys may change on manual retry. The immutable item does not.
    job_id = uuid.uuid5(uuid.NAMESPACE_URL, f"openmontage:script_completion:{context.item_id}").hex
    if job_id in (context.billing_job_id, context.settlement_key):
        raise PermanentTaskError("task_billing_job_invalid", "补全与导演账单不能共用")

    def owned_job():
        job = db.get(GenerationJob, job_id, populate_existing=True)
        if job is not None and (
            job.user_id != context.owner_user_id or job.project_id != context.project_id
            or job.parent_job_id is not None or not job.chargeable
            or job.capability != "text" or job.operation != _OPERATION or job.model != model
            or job.provider_method != "POST" or job.provider_route != _ROUTE
        ):
            raise PermanentTaskError("task_billing_job_invalid", "补全账单与任务不匹配")
        return job

    job = owned_job()
    name = f".script-completion-{job_id}.json"
    fingerprint = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    decision = media_store.read_artifact(context.project_id, name)
    if decision is not None and (
        not isinstance(decision, dict) or decision.get("input") != fingerprint
        or decision.get("status") not in ("applied", "unchanged", "skipped")
    ):
        raise PermanentTaskError("task_billing_job_invalid", "补全回执与本集原稿不匹配")
    candidate, status = original, "skipped"
    try:
        if not decision or decision["status"] == "applied":
            payload = _payload(snapshot, job_id)
            if job is not None and job.status == "billed" and job.result_visible:
                if job.result_locator != f"workbench-hidden-sync:{context.project_id}:{job_id}":
                    raise ValueError("Unexpected completion artifact")
                content = media_store.read_staged_sync_result(job.result_locator)
                if hashlib.sha256(content).hexdigest() != job.result_sha256:
                    raise ValueError("Completion receipt changed")
                candidate = script_completion._preview(content, payload).candidate
                status = "unchanged" if candidate == original else "applied"
            elif (
                not decision and job is None and not context.billing_job_id
                and not db.get(GenerationJob, context.settlement_key)
                and payload.max_added_chars and model in newapi.list_models("text")
            ):
                candidate = _submit(db, newapi, settings, media_store, context, payload)
                status = "unchanged" if candidate == original else "applied"
    except (
        PaymentRequiredQuote, InsufficientBalance, NewApiError, ProviderPricingUnavailable,
        ProviderPricingUnstable, ProviderResultPending, ProviderResultUnavailable,
        ReconciliationClaimLost, InvalidBillingState, OSError, ValueError,
    ):
        # The optional job keeps its own hold and reconciliation. Do not bind
        # it to director payment, provider polling or the cleanup reservation.
        db.rollback()

    if decision is None:
        decision = _freeze(media_store, context.project_id, name, {
            "input": fingerprint, "status": status,
            "output": hashlib.sha256(candidate.encode()).hexdigest(),
        })
    if decision["status"] in ("skipped", "unchanged"):
        candidate = original
    if (decision["input"] != fingerprint
            or decision.get("output") != hashlib.sha256(candidate.encode()).hexdigest()):
        raise PermanentTaskError("completion_replay_failed", "补全回执不一致，已停止以保护原稿")
    metadata = {"completion_status": decision["status"]}
    if owned_job() is not None:
        metadata["completion_job_id"] = job_id
    return candidate, metadata
