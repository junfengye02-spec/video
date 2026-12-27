from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import replace
from typing import Any

from sqlalchemy.orm import Session

from server.app.billing.execution import (
    PaymentRequiredQuote,
    ProviderPricingUnstable,
    ProviderResultPending,
    ProviderResultUnavailable,
)
from server.app.billing.service import ProviderPricingUnavailable
from server.app.lianjing import repair_ids, storyboard_versions, template_versions
from server.app.lianjing.versions import using_templates
from server.app.projects.models import EpisodeItem, EpisodeRun
from server.app.projects.repository import ProjectRepository
from server.app.provider.newapi import (
    InvalidNewApiResponse,
    NewApiCallError,
    NewApiQuoteUnavailable,
    NewApiRateLimited,
)
from server.app.script_cleanup_billing import billed_cleanup
from server.app.script_completion_billing import billed_completion
from server.app.storage import WorkbenchStore
from server.app.storyboard_generator import (
    generate_short_drama_storyboard_billed_result,
)
from server.app.tasks.script_repair import plan_token
from server.app.tasks.worker import (
    PermanentTaskError,
    RetryableTaskError,
    TaskAwaitingPayment,
    TaskExecutionContext,
    TaskExecutionResult,
    TaskWaitingProvider,
)
from server.app.wallet.service import InsufficientBalance

STORYBOARD_PLAN_TASK_TYPE = "storyboard.plan"


def execute_storyboard_plan(
    context: TaskExecutionContext,
    *,
    session_factory: Callable[[], Session],
    media_store: WorkbenchStore,
    settings_factory: Callable[[], Any],
    newapi_context: Callable[[Any], AbstractContextManager[Any]],
) -> TaskExecutionResult:
    payload = context.input_snapshot
    frozen = payload.get("template_versions")
    context.report_progress(5)
    try:
        with session_factory() as db, using_templates(db, frozen or {}):
            repair = payload.get("repair")
            expected = (
                template_versions(*repair_ids())
                if repair
                else storyboard_versions(payload.get("script_ratio"), completion=bool(payload.get("completion_model")))
            )
            if frozen is not None and frozen != expected:
                raise ValueError("Frozen storyboard templates unavailable")
            project = ProjectRepository(db).require_owned_for_read(
                context.project_id, context.owner_user_id
            )
            if repair:
                item = db.get(EpisodeItem, context.project_id)
                run = db.get(EpisodeRun, item.run_id) if item else None
                if (
                    not run
                    or run.owner_user_id != context.owner_user_id
                    or run.status != "running"
                    or not run.options.get("auto")
                    or not run.options.get("auto_repair")
                    or item.stage != "review"
                    or plan_token(media_store, context.project_id)
                    != repair["plan_token"]
                ):
                    raise PermanentTaskError(
                        "script_repair_stale", "方案已变化，停止自动修订"
                    )
            settings = settings_factory()
            with newapi_context(settings) as newapi:
                shared = payload.get("shared_bible")
                cleanup_metadata = {}
                completion_metadata = {}
                script = str(payload["prompt"])
                if payload.get("completion_model") and payload.get("script_ratio") and not repair:
                    script, completion_metadata = billed_completion(
                        db=db, newapi=newapi, settings=settings, media_store=media_store,
                        context=context,
                    )
                    context.report_progress(12)
                if payload.get("cleanup_model") and payload.get("script_ratio") and not repair:
                    cleanup, cleanup_metadata = billed_cleanup(
                        db=db,
                        newapi=newapi,
                        settings=settings,
                        media_store=media_store,
                        context=replace(context, input_snapshot={**payload, "prompt": script}),
                    )
                    context.report_progress(20)
                    if cleanup is not None:
                        shared = {**(shared or {}), "cleanup": cleanup}
                generated = generate_short_drama_storyboard_billed_result(
                    db=db,
                    newapi=newapi,
                    settings=settings,
                    media_store=media_store,
                    user_id=context.owner_user_id,
                    project_id=context.project_id,
                    title=project.title,
                    prompt=script,
                    model=str(payload["text_model"]),
                    shot_count=payload.get("shot_count"),
                    shared_bible=shared,
                    script_ratio=payload.get("script_ratio"),
                    revision="script_repair" if repair else False,
                    project_type=str(payload["project_type"]),
                    narrative_beats=payload.get("narrative_beats"),
                    billing_job_id=context.billing_job_id,
                    settlement_key=context.settlement_key,
                )
    except PaymentRequiredQuote as exc:
        raise TaskAwaitingPayment(exc.job_id) from None
    except InsufficientBalance:
        raise TaskAwaitingPayment() from None
    except ProviderResultPending as exc:
        raise TaskWaitingProvider(
            exc.job_id or context.billing_job_id or context.settlement_key
        ) from None
    except (NewApiQuoteUnavailable, NewApiRateLimited) as exc:
        # The queue releases the worker during backoff. A normal three-attempt
        # plan waits 5s and 15s, then stops until an explicit manual retry.
        raise RetryableTaskError(
            "storyboard_gateway_unavailable",
            "导演文本服务暂时不可用，请稍后重试。",
            retry_delay_seconds=min(60, 5 * 3 ** max(0, context.attempt_count - 1)),
        ) from exc
    except (ProviderPricingUnstable, ProviderPricingUnavailable, NewApiCallError) as exc:
        # Manual recovery is offered only after checking that no provider
        # job was reserved. Configuration errors must never loop on their own.
        raise PermanentTaskError(
            "storyboard_quote_rejected", "导演模型询价失败，请检查模型权限和计费配置。"
        ) from exc
    except (
        ProviderResultUnavailable,
        InvalidNewApiResponse,
        ValueError,
    ) as exc:
        raise PermanentTaskError(
            "storyboard_generation_failed", "导演规划未完成，请检查模型及剧本设置。"
        ) from exc

    if payload.get("script_ratio"):
        if completion_metadata:
            generated.value["storyboard"]["template_versions"] = expected
        bible = generated.value["series_bible"]
        rules = bible.get("visual_rules")
        bible["visual_rules"] = {
            **(rules if isinstance(rules, dict) else {"style": str(rules or "")}),
            "aspect_ratio": payload["script_ratio"],
        }
    context.report_progress(85)
    return TaskExecutionResult(
        {
            **cleanup_metadata,
            **completion_metadata,
            "billing_job_id": generated.job_id,
            "plan": generated.value,
            "request_fingerprint": str(payload["request_fingerprint"]),
        }
    )
