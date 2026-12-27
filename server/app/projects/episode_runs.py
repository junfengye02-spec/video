"""Durable orchestration. Each stage submits work to the normal, billed task queue."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from pydantic import Field, model_validator
from sqlalchemy import inspect, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.app.auth.dependencies import CurrentUser, require_csrf, require_user
from server.app.auth.models import User
from server.app.billing.models import GenerationJob
from server.app.db.session import get_db
from server.app.lianjing import require_versions
from server.app.lianjing.versions import current_versions, using_templates
from server.app.models import CredentialFreeRequest
from server.app.projects.episode_export import export_episodes
from server.app.projects import asset_retry
from server.app.projects.models import EpisodeItem, EpisodeRun
from server.app.projects.shared_assets import previous_episode_tail
from server.app.projects.repository import ProjectRepository
from server.app.tasks import script_repair
from server.app.projects.video_wait import (
    request_recheck, retry_candidates, retry_failed_units, waiting_states,
)
from server.app.tasks.models import TaskBatch, TaskItem
from server.app.tasks.service import VIDEO_TASK_TYPES, TaskConflict, TaskService, _is_uncharged_storyboard
from server.app.video_model_profiles import video_model_profile

log = logging.getLogger(__name__)

Current = Annotated[CurrentUser, Depends(require_csrf)]
Reader = Annotated[CurrentUser, Depends(require_user)]
Database = Annotated[Session, Depends(get_db)]


class EpisodeRetry(CredentialFreeRequest):
    retry_key: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReviewRelease(CredentialFreeRequest):
    review_token: str = Field(pattern=r"^[0-9a-f]{64}$")


class ConfirmEpisode(CredentialFreeRequest):
    plan_id: str = Field(min_length=1, max_length=128)


class ScriptInfo(CredentialFreeRequest):
    cast: str = Field(default="", max_length=12000)
    outline: str = Field(default="", max_length=12000)
    notes: str = Field(default="", max_length=6000)


class EpisodeInput(CredentialFreeRequest):
    context: str = Field(default="", max_length=6000)
    selected: bool = True
    completion_reviewed: bool = False
    title: str = Field(min_length=1, max_length=255)
    script: str = Field(min_length=1, max_length=10000)


class ContinueEpisodes(CredentialFreeRequest):
    positions: list[Annotated[int, Field(strict=True, ge=0, lt=300)]] = Field(min_length=1, max_length=300)


class RegroupInput(CredentialFreeRequest):
    plan_id: str = Field(min_length=1, max_length=128)
    force_cut_after: list[str] = Field(default_factory=list, max_length=99)
    force_merge_after: list[str] = Field(default_factory=list, max_length=99)


class RunInput(CredentialFreeRequest):
    script_info: ScriptInfo | None = None
    reuse_import_assets: bool = False
    completion_model: str | None = Field(default=None, min_length=1, max_length=200)
    cleanup_model: str | None = Field(default=None, min_length=1, max_length=200)
    project_title: str | None = Field(default=None, max_length=255)
    idempotency_key: str = Field(min_length=8, max_length=128)
    episodes: list[EpisodeInput] = Field(min_length=1, max_length=300)
    style: str = Field(default="", max_length=3000)
    ratio: Literal["9:16", "16:9", "1:1", "4:3"] = "9:16"
    duration_policy: Literal["director", "target", "strict"] = "director"
    duration_seconds: int | None = Field(default=None, ge=1, le=7200)
    text_model: str = Field(min_length=1, max_length=200)
    image_model: str = Field(min_length=1, max_length=200)
    video_model: str = Field(min_length=1, max_length=200)
    concurrency: int = Field(default=2, ge=1, le=8)
    budget_units: int | None = Field(default=None, gt=0, le=10**12, strict=True)
    auto: bool
    review_requests: bool = False
    references: bool = True
    allow_longer: bool = True

    @model_validator(mode="after")
    def validate_script(self):
        if self.completion_model is not None:
            self.completion_model = self.completion_model.strip()
            if not self.completion_model:
                raise ValueError("Blank completion model")
        if self.cleanup_model is not None:
            self.cleanup_model = self.cleanup_model.strip()
            if not self.cleanup_model:
                raise ValueError("Blank cleanup model")
        if self.project_title is not None:
            self.project_title = self.project_title.strip() or None
        if not any(e.selected for e in self.episodes):
            raise ValueError("至少选择一集进行制作")
        if any(not e.script.strip() or not e.title.strip() for e in self.episodes):
            raise ValueError("Blank episode")
        if (self.duration_policy == "director") != (self.duration_seconds is None):
            raise ValueError("Duration policy does not match target")
        if any(not m.strip() for m in (self.text_model, self.image_model, self.video_model)):
            raise ValueError("Blank model")
        return self


def _items(run_id):
    return select(EpisodeItem).where(EpisodeItem.run_id == run_id).order_by(EpisodeItem.position)


def _owned(db, owner, run_id, *, lock=False):
    query = select(EpisodeRun).where(EpisodeRun.id == run_id, EpisodeRun.owner_user_id == owner)
    run = db.scalar(query.with_for_update() if lock else query)
    if run is None:
        raise HTTPException(404, "Batch not found")
    return run


def _plan_retry(db, task):
    if not task or task.task_type != "storyboard.plan" or task.status != "failed":
        return None, None
    item = db.scalar(select(TaskItem).where(TaskItem.batch_id == task.id, TaskItem.position == 0))
    if not item or item.status != "failed" or item.attempt_count >= 10:
        return None, None
    if item.billing_job_id is None:
        key = TaskService(db).unsubmitted_plan_retry_key(item)
        return (item, key) if key else (None, None)
    job = db.get(GenerationJob, item.billing_job_id)
    if not _is_uncharged_storyboard(item, job) or job.result_visible:
        return None, None
    return item, hashlib.sha256(f"{item.id}:{job.id}".encode()).hexdigest()


def _review_state(store, run, row):
    """Only an explicit release of this exact plan can move a manual review on."""
    if (store is None or row.stage != "review" or row.task_id
            or run.status not in ("review", "attention", "running", "requests")):
        return {}
    if run.options["auto"] and not row.error:
        return {}
    pid = row.project_id
    try:
        workflow = store.read_artifact(pid, "creative_workflow.json") or {}
        board = store.read_artifact(pid, "episode_storyboard.json") or {}
        approved = workflow.get("phase") == "approved"
        if (not board.get("shots") or workflow.get("phase") not in ("approved", "plan_review")
                or workflow.get("revision_session")
                or any(s.get("status") == "changes_requested"
                       for s in workflow.get("plan_sections", {}).values())
                or (not approved and (row.error or any(
                    script_repair.blocking(i) for i in board.get("review_issues", [])
                )))):
            return {}
        token = script_repair.fingerprint([
            run.id, pid, run.options, workflow, board,
            store.read_artifact(pid, "series_bible.json"),
            store.read_artifact(pid, "asset_library.json"),
        ])
        return {"review_approved": approved, "review_token": token}
    except (HTTPException, OSError, ValueError, KeyError):
        # Incomplete legacy workspaces can still be opened for manual review.
        return {}


def _response(db, run, *, store=None, only=None):
    from server.app.wallet.service import episode_run_cost
    rows = [only] if only is not None else list(db.scalars(_items(run.id)))
    tasks = {t.id: t for t in db.scalars(select(TaskBatch).where(
        TaskBatch.owner_user_id == run.owner_user_id,
        TaskBatch.id.in_([row.task_id for row in rows if row.task_id]),
    ))}
    video_tasks = [t.id for t in tasks.values() if t.task_type in VIDEO_TASK_TYPES]
    waits = waiting_states(db, video_tasks, run.owner_user_id) if video_tasks else {}
    readings = {}
    if video_tasks:
        for batch_id, position, progress in db.execute(
            select(TaskItem.batch_id, TaskItem.position, TaskItem.result_snapshot["provider_progress"].as_integer())
            .where(TaskItem.batch_id.in_(video_tasks), TaskItem.status.in_(("running", "waiting_provider")))
            .order_by(TaskItem.position)
        ):
            if type(progress) is int and 0 <= progress <= 100:
                readings.setdefault(batch_id, []).append({"position": position, "progress": progress})
    episodes = []
    for row in rows:
        task = tasks.get(row.task_id)
        if task and task.project_id != row.project_id:
            task = None
        recovery = _review_state(store, run, row)
        error = row.error
        if row.stage == "images" and row.error and task:
            recovery = asset_retry.describe(db, task)
            if run.status not in ("attention", "running"):
                recovery.pop("asset_retry_key", None)
            if recovery.get("asset_failures"):
                failures = recovery["asset_failures"]
                error = f"「{failures[0]['label']}」{failures[0]['reason']}" if len(failures) == 1 else f"{len(failures)} 张参考图未完成"
        if row.stage == "planning" and row.error and run.status in ("attention", "running"):
            plan, key = _plan_retry(db, task)
            if key:
                recovery["plan_retry_key"] = key
                if plan.billing_job_id:
                    error = "分镜规划未返回可用结果，本次规划未扣费。可沿用原剧本和模型重试。"
                elif plan.error_code in {"storyboard_quote_rejected", "provider_pricing_unavailable"}:
                    error = "导演模型询价未通过，本次规划未扣费。请检查模型权限和计费配置后重试。"
                else:
                    error = "导演文本服务暂时不可用，分镜请求尚未提交，本次规划未扣费。可稍后重试。"
        if task and row.stage == "videos":
            recovery = waits.get(task.id, {})
            if row.error and not recovery and run.status in ("attention", "running"):
                _, key = retry_candidates(db, task)
                if key:
                    recovery = {"retryable_video": True, "video_retry_key": key}
        episodes.append({
            "title": row.title, "project_id": None if row.stage in ("draft", "queued") else row.project_id,
            "stage": row.stage, "error": (
                "视频生成失败，已确认失败单元未扣费，可单独重试。"
                if recovery.get("retryable_video") else error
            ), "task_id": row.task_id,
            **recovery,
            "completed": task.completed_items if task else 0, "total": task.total_items if task else 0,
            "task_status": task.status if task else None,
            **{k: v for k, v in row.details.items() if k not in ("script_context", "original_script")},
            **({"provider_progress": readings.get(task.id, [])} if task and row.stage == "videos" else {}),
        })
    state = {"id": run.id, "status": run.status, "auto": run.options["auto"],
             "review_requests": run.options.get("review_requests", False),
             "video_model": run.options["video_model"]}
    if only is not None:
        return {**state, "position": only.position, "episode": episodes[0]}
    held, spent = episode_run_cost(db, run.id)
    return {**state, "episodes": episodes, "spent_units": spent, "held_units": held,
            "budget_units": run.options.get("budget_units"), "created_at": run.created_at}


def stage_run(db, owner_id, payload: RunInput, *, draft: bool, fingerprint: str):
    """Reserve script and episode IDs. A draft has no work eligible for dispatch."""
    run = EpisodeRun(id=uuid.uuid4().hex, owner_user_id=owner_id,
                     idempotency_key=payload.idempotency_key, fingerprint=fingerprint,
                     options={**payload.model_dump(exclude={"episodes", "idempotency_key"}),
                              "auto_repair": payload.auto,
                              "template_versions": current_versions(db)},
                     status="draft" if draft else "running")
    db.add(run)
    db.flush()
    for index, episode in enumerate(payload.episodes):
        db.add(EpisodeItem(project_id=uuid.uuid4().hex, run_id=run.id,
                           position=index, stage="queued" if episode.selected and not draft else "draft",
                           title=episode.title, script=episode.script,
                           details={
                               **({"script_context": episode.context} if episode.context else {}),
                               **({"completion_reviewed": True} if episode.completion_reviewed else {}),
                           }))
    return run


def configure_episode_runs(app, worker, advance, preflight, restore_plan, *, approve=None):
    wake, stop = threading.Event(), threading.Event()

    def view(db, run):
        return _response(db, run, store=getattr(app.state, "store", None))

    @app.post("/api/episode-runs", status_code=202)
    def start(payload: RunInput, current: Current, db: Database):
        # Preserve the original start key for clients that omit the new title.
        inputs = payload.model_dump(exclude={"project_title"} if payload.project_title is None else set())
        if not payload.reuse_import_assets:
            inputs.pop("reuse_import_assets")
        if not payload.completion_model:
            inputs.pop("completion_model")
        if not payload.cleanup_model:
            inputs.pop("cleanup_model")
        if not payload.script_info:
            inputs.pop("script_info")
        for episode in inputs["episodes"]:
            if not episode["completion_reviewed"]:
                episode.pop("completion_reviewed")
            if not episode["context"]:
                episode.pop("context")
            if episode["selected"]:
                episode.pop("selected")
        fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        find = select(EpisodeRun).where(EpisodeRun.owner_user_id == current.id,
                                        EpisodeRun.idempotency_key == payload.idempotency_key)
        run = db.scalar(find)
        if run is None:
            if payload.auto:
                preflight(db)
            try:
                run = stage_run(db, current.id, payload, draft=False, fingerprint=fingerprint)
                db.commit()
            except IntegrityError:
                db.rollback()
                run = db.scalar(find)
                if run is None:
                    raise
        # A retry of an older request may have relied on the former False default.
        if "allow_longer" not in payload.model_fields_set and run.options.get("allow_longer") is False:
            inputs["allow_longer"] = False
            fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        if run.fingerprint != fingerprint:
            raise HTTPException(409, "Start key already used for a different script or configuration")
        wake.set()
        return view(db, run)

    @app.get("/api/episode-runs")
    def history(current: Reader, db: Database):
        rows = db.execute(
            select(
                EpisodeRun.id, EpisodeRun.status, EpisodeRun.created_at, EpisodeRun.updated_at,
                EpisodeRun.options["project_title"].as_string().label("project_title"),
                EpisodeItem.title, EpisodeItem.stage, EpisodeItem.project_id,
            )
            .join(EpisodeItem, EpisodeItem.run_id == EpisodeRun.id)
            .where(EpisodeRun.owner_user_id == current.id)
            .order_by(EpisodeRun.created_at.desc(), EpisodeRun.id, EpisodeItem.position)
        )
        runs = {}
        for row in rows:
            if row.id not in runs:
                runs[row.id] = {
                    "id": row.id,
                    "title": row.project_title or re.sub(r"\s*·\s*第\s*1\s*集\s*$", "", row.title) or row.title,
                    "status": row.status,
                    "created_at": row.created_at,
                    "updated_at": row.updated_at,
                    "episode_count": 0,
                    "completed_count": 0,
                    "project_ids": [],
                }
            item = runs[row.id]
            item["episode_count"] += 1
            item["completed_count"] += int(row.stage == "complete")
            if row.stage != "draft":
                item["project_ids"].append(row.project_id)
            # Older workbenches saved approval in the workflow without changing
            # the batch. Show that distinction without releasing any work.
            if row.status == row.stage == "review" and item.get("review_approved", True):
                try:
                    workflow = app.state.store.read_artifact(row.project_id, "creative_workflow.json")
                    item["review_approved"] = isinstance(workflow, dict) and workflow.get("phase") == "approved"
                except (OSError, ValueError, HTTPException):
                    item["review_approved"] = False
        return {"runs": list(runs.values())}

    @app.get("/api/episode-runs/{run_id}/export")
    def export(run_id: str, current: Reader, db: Database):
        return export_episodes(db, app.state.store, _owned(db, current.id, run_id))

    @app.get("/api/episode-runs/{run_id}")
    def detail(run_id: str, current: Reader, db: Database):
        return view(db, _owned(db, current.id, run_id))

    @app.get("/api/projects/{project_id}/episode-progress")
    def episode_progress(project_id: str, current: Reader, db: Database):
        entry = db.execute(select(EpisodeRun, EpisodeItem).join(
            EpisodeItem, EpisodeItem.run_id == EpisodeRun.id
        ).where(EpisodeItem.project_id == project_id, EpisodeRun.owner_user_id == current.id,
                EpisodeItem.stage.not_in(("draft", "queued")))).first()
        if not entry:
            return None
        run, row = entry
        return _response(db, run, store=app.state.store, only=row)

    @app.post("/api/episode-runs/{run_id}/episodes/{project_id}/continue-review", status_code=202)
    def continue_review(run_id: str, project_id: str, payload: ReviewRelease, current: Current, db: Database):
        run = _owned(db, current.id, run_id, lock=True)
        row = db.scalar(_items(run_id).where(EpisodeItem.project_id == project_id).with_for_update())
        if row is None:
            raise HTTPException(404, "Episode not found")
        project = ProjectRepository(db).require_owned_for_update(project_id, current.id)
        store = app.state.store
        store.assert_project_available(project_id)
        if approve is None or _review_state(store, run, row).get("review_token") != payload.review_token:
            raise HTTPException(409, "本集方案或审核状态已变化，请刷新后核对")
        preflight(db)
        frozen = run.options.get("template_versions")
        with using_templates(db, frozen or {}):
            require_versions(frozen)
            # The approval journal commits the row and workflow together. Do
            # not switch the batch to auto or waive pre-video confirmation.
            row.stage = "images" if run.options["references"] else "preview"
            row.error = None
            run.status = "running"
            approve(project_id, project, store, db, auto=True)
            db.commit()
        wake.set()
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/episodes/{project_id}/confirm-video", status_code=202)
    def confirm_episode(run_id: str, project_id: str, payload: ConfirmEpisode, current: Current, db: Database):
        run = _owned(db, current.id, run_id, lock=True)
        row = db.scalar(_items(run_id).where(EpisodeItem.project_id == project_id).with_for_update())
        if row is None:
            raise HTTPException(404, "Episode not found")
        if (run.status not in ("requests", "attention", "running") or row.stage != "requests"
                or row.task_id or row.error or row.details.get("plan_id") != payload.plan_id):
            raise HTTPException(409, "本集待确认的视频方案已变化，请刷新后核对")
        preflight(db)
        row.stage = "videos"
        run.status = "running"
        db.commit()
        wake.set()
        return view(db, run)

    def video_batch(db, owner, run_id, project_id):
        run = _owned(db, owner, run_id, lock=True)
        episode = db.scalar(_items(run_id).where(
            EpisodeItem.project_id == project_id
        ).with_for_update())
        if not episode:
            raise HTTPException(404, "Episode not found")
        batch = db.scalar(select(TaskBatch).where(
            TaskBatch.id == episode.task_id, TaskBatch.owner_user_id == owner,
            TaskBatch.project_id == project_id, TaskBatch.task_type.in_(VIDEO_TASK_TYPES),
        ))
        if run.status in ("complete", "cancelled") or episode.stage != "videos" or not batch:
            raise HTTPException(409, "该集当前没有待处理的视频任务")
        return run, episode, batch

    @app.post("/api/episode-runs/{run_id}/episodes/{project_id}/recheck", status_code=202)
    def recheck(run_id: str, project_id: str, current: Current, db: Database):
        run, _, batch = video_batch(db, current.id, run_id, project_id)
        request_recheck(db, batch)
        db.commit()
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/episodes/{project_id}/retry-plan", status_code=202)
    def retry_plan(run_id: str, project_id: str, payload: EpisodeRetry, current: Current, db: Database):
        run = _owned(db, current.id, run_id, lock=True)
        row = db.scalar(_items(run_id).where(EpisodeItem.project_id == project_id).with_for_update())
        if not row:
            raise HTTPException(404, "Episode not found")
        if run.status not in ("running", "attention") or row.stage != "planning" or not row.error:
            raise HTTPException(409, "本集当前没有可重试的规划")
        task = db.scalar(select(TaskBatch).where(
            TaskBatch.id == row.task_id, TaskBatch.project_id == project_id,
            TaskBatch.owner_user_id == current.id,
        ).with_for_update())
        item, key = _plan_retry(db, task)
        if not item or key != payload.retry_key:
            raise HTTPException(409, "规划状态已变化，请刷新后再试")
        if run.options["auto"]:
            preflight(db)
        try:
            TaskService(db).retry_owned_item(
                batch_id=task.id, item_id=item.id, owner_user_id=current.id,
                project_id=project_id, commit=False,
                unsubmitted_plan_key=key if item.billing_job_id is None else None,
            )
        except TaskConflict:
            db.rollback()
            raise HTTPException(409, "规划状态已变化，请刷新后再试") from None
        # Reuse the original item, including its cleanup receipt and frozen series context.
        row.error = None
        run.status = "running"
        restore_plan(db, row, item.input_snapshot)
        db.commit()
        worker.notify()
        wake.set()
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/episodes/{project_id}/retry-assets", status_code=202)
    def retry_assets(run_id: str, project_id: str, payload: EpisodeRetry, current: Current, db: Database):
        run = _owned(db, current.id, run_id, lock=True)
        row = db.scalar(_items(run_id).where(EpisodeItem.project_id == project_id).with_for_update())
        if not row:
            raise HTTPException(404, "Episode not found")
        if run.status not in ("running", "attention") or row.stage != "images" or not row.error:
            raise HTTPException(409, "本集当前没有可重试的参考图")
        preflight(db)
        try:
            asset_retry.recover(db, app.state.store, run, row, key=payload.retry_key)
            db.commit()
        except HTTPException:
            db.rollback()
            raise
        worker.notify()
        wake.set()
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/episodes/{project_id}/retry-video", status_code=202)
    def retry_video(run_id: str, project_id: str, payload: EpisodeRetry, current: Current, db: Database):
        run, episode, batch = video_batch(db, current.id, run_id, project_id)
        preflight(db)
        try:
            retry_failed_units(db, run, episode, batch, payload.retry_key)
            db.commit()
        except TaskConflict:
            db.rollback()
            raise HTTPException(409, "任务状态已变化，请刷新后重试") from None
        worker.notify()
        wake.set()
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/episodes/{position}/prioritize", status_code=202)
    def prioritize_episode(run_id: str, position: int, current: Current, db: Database):
        run = _owned(db, current.id, run_id, lock=True)
        episode = db.scalar(_items(run_id).where(EpisodeItem.position == position))
        if not episode:
            raise HTTPException(404, "Episode not found")
        changed = db.execute(
            update(EpisodeItem).where(
                EpisodeItem.project_id == episode.project_id,
                EpisodeItem.stage == "queued", EpisodeItem.task_id.is_(None), EpisodeItem.error.is_(None),
                select(EpisodeRun.id).where(
                    EpisodeRun.id == run_id, EpisodeRun.owner_user_id == current.id,
                    EpisodeRun.status.in_(("running", "paused")),
                ).exists(),
            ).values(details={**episode.details, "priority": True})
        )
        if not changed.rowcount:
            raise HTTPException(409, "仅可优先安排已选且尚未开始的分集")
        db.commit()
        wake.set()
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/episodes/{position}/start", status_code=202)
    def start_episode(
        run_id: str, position: int,
        current: Current, db: Database, inherit_previous_tail: bool = False, append: bool = False,
    ):
        return activate_drafts(run_id, [position], current, db, inherit_previous_tail, append)

    @app.post("/api/episode-runs/{run_id}/episodes/start", status_code=202)
    def start_episodes(run_id: str, payload: ContinueEpisodes, current: Current, db: Database, append: bool = False):
        return activate_drafts(run_id, payload.positions, current, db, False, append)

    def activate_drafts(run_id, positions, current, db, inherit_previous_tail, append):
        run = _owned(db, current.id, run_id, lock=True)
        episodes = list(db.scalars(_items(run_id).where(EpisodeItem.position.in_(positions))))
        if len(episodes) != len(positions):
            raise HTTPException(404, "Episode not found")
        # Existing clients may only continue a finished selection. Appending
        # explicitly targets drafts without resuming any paused or failed work.
        allowed = {"draft", "complete"}
        if append:
            allowed.update({"running", "attention", "review", "requests", "paused"})
        if run.status not in allowed or any(row.stage != "draft" for row in episodes):
            raise HTTPException(409, "只能启动待制作的分集，请刷新后重试")
        preflight(db)
        if inherit_previous_tail:
            episode = episodes[0]
            profile = video_model_profile(run.options["video_model"], "image_to_video", db=db)
            if profile.verification_status != "verified" or not profile.supports_start_frame:
                raise HTTPException(409, "当前模型未验证首帧输入，无法接力")
            asset, _ = previous_episode_tail(db, app.state.store, run, episode)
            episode.details = {**episode.details, "previous_tail_asset_id": asset.id}
        # The conditional write also fences competing starts on SQLite, where
        # SELECT FOR UPDATE cannot lock the parent row.
        claim = update(EpisodeRun).where(
            EpisodeRun.id == run_id, EpisodeRun.owner_user_id == current.id,
            EpisodeRun.status == run.status,
        )
        if run.status in ("draft", "complete"):
            claim = claim.where(~select(EpisodeItem.project_id).where(
                EpisodeItem.run_id == run_id, EpisodeItem.stage.not_in(("complete", "draft")),
            ).exists())
        next_status = "paused" if run.status == "paused" else "running"
        claimed = db.execute(claim.values(status=next_status).execution_options(synchronize_session=False))
        if not claimed.rowcount:
            raise HTTPException(409, "制作状态已变化，请刷新后重试")
        changed = db.execute(update(EpisodeItem).where(
            EpisodeItem.run_id == run_id, EpisodeItem.position.in_(positions),
            EpisodeItem.stage == "draft",
        ).values(stage="queued").execution_options(synchronize_session="fetch"))
        if changed.rowcount != len(positions):
            db.rollback()
            raise HTTPException(409, "待制作集已变更，请刷新后再提交")
        db.commit()
        db.refresh(run)
        wake.set()
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/episodes/{position}/regroup")
    def regroup(run_id: str, position: int, payload: RegroupInput, current: Current, db: Database):
        run = _owned(db, current.id, run_id, lock=True)
        if run.status not in ("requests", "attention") or not run.options.get("review_requests"):
            raise HTTPException(409, "只可调整尚未确认的视频请求")
        row = db.scalar(_items(run_id).where(EpisodeItem.position == position))
        if not row:
            raise HTTPException(404, "Episode not found")
        if row.stage != "requests" or row.task_id or row.details.get("plan_id") != payload.plan_id:
            raise HTTPException(409, "方案已更新或已提交，请先刷新")
        preflight(db)
        frozen = run.options.get("template_versions")
        # Preview can commit ledger backfill. Never attach a tentative edit to the live row.
        candidate = EpisodeItem(
            project_id=row.project_id, run_id=run_id, position=position, stage="preview",
            details={**row.details, "manual_groups": payload.model_dump(exclude={"plan_id"})},
        )
        with using_templates(db, frozen or {}):
            require_versions(frozen)
            advance(db, run, candidate)
        if candidate.stage != "requests" or candidate.error:
            raise HTTPException(409, candidate.error or "无法应用当前分组")
        changed = db.execute(update(EpisodeItem).where(
            EpisodeItem.run_id == run_id, EpisodeItem.position == position,
            EpisodeItem.stage == "requests", EpisodeItem.task_id.is_(None),
            EpisodeItem.details["plan_id"].as_string() == payload.plan_id,
            select(EpisodeRun.id).where(
                EpisodeRun.id == run_id, EpisodeRun.owner_user_id == current.id,
                EpisodeRun.status.in_(("requests", "attention")),
            ).exists(),
        ).values(details=candidate.details).execution_options(synchronize_session=False))
        if not changed.rowcount:
            raise HTTPException(409, "方案已更新或已提交，请先刷新")
        db.commit()
        db.refresh(row)
        return view(db, run)

    @app.post("/api/episode-runs/{run_id}/{action}")
    def control(run_id: str, action: Literal["pause", "resume", "cancel", "review", "auto", "confirm"],
                current: Current, db: Database, expected_plans: list[str] | None = None):
        run = _owned(db, current.id, run_id, lock=True)
        if run.status == "draft":
            raise HTTPException(409, "请先选择分集开始制作")
        if run.status in ("complete", "cancelled"):
            raise HTTPException(409, "Batch is closed")
        if action == "confirm":
            pending = list(db.scalars(_items(run_id).where(
                EpisodeItem.stage == "requests"
            ).with_for_update().execution_options(populate_existing=True)))
            if run.status not in ("requests", "attention") or not pending:
                raise HTTPException(409, "没有待确认的视频请求")
            check_snapshot = expected_plans is not None or any("manual_groups" in r.details for r in pending)
            if check_snapshot and expected_plans != [r.details.get("plan_id") for r in pending]:
                raise HTTPException(409, "待审方案已变化，请刷新核对后再确认")
            preflight(db)
            for item in pending:
                changed = db.execute(update(EpisodeItem).where(
                    EpisodeItem.project_id == item.project_id, EpisodeItem.stage == "requests",
                    EpisodeItem.details["plan_id"].as_string() == item.details["plan_id"],
                ).values(stage="videos").execution_options(synchronize_session=False))
                if not changed.rowcount:
                    db.rollback()
                    raise HTTPException(409, "待审方案已变化，请刷新核对后再确认")
                db.expire(item)
            run.status = "running"
        if action in ("review", "auto"):
            if action == "auto":
                preflight(db)
            run.options = {**run.options, "auto": action == "auto"}
        if action == "cancel":
            run.status = "cancelled"
            TaskService(db).cancel_pending_episode_tasks(run.id)
        elif action == "pause":
            run.status = "paused"
        elif action in ("resume", "auto"):
            # Reconcile the original tasks. Never manufacture a replacement paid attempt.
            db.execute(update(EpisodeItem).where(EpisodeItem.run_id == run.id).values(error=None))
            run.status = "running"
        db.commit()
        wake.set()
        return view(db, run)

    def tick(run_id):
        token = uuid.uuid4().hex
        now = datetime.now(timezone.utc).replace(tzinfo=None)  # noqa: UP017
        with worker.session_factory() as db:
            claimed = db.execute(update(EpisodeRun).where(
                EpisodeRun.id == run_id, EpisodeRun.status == "running",
                or_(EpisodeRun.lease_until.is_(None), EpisodeRun.lease_until < now),
            ).values(lease=token, lease_until=now + timedelta(minutes=10)))
            db.commit()
            if not claimed.rowcount:
                return
            run = db.get(EpisodeRun, run_id)
            rows = list(db.scalars(_items(run_id)))
            active = [r for r in rows if r.stage not in ("draft", "complete", "queued", "requests") and not r.error
                      and (r.stage != "review" or run.options["auto"])]
            queued = [r for r in rows if r.stage == "queued" and not r.error]
            # Only fill free slots. Keep the first selected episode as the
            # series-bible source, then preserve episode order within each tier.
            first = next((r for r in rows if r.stage != "draft" and not r.error), None)
            queued.sort(key=lambda r: (r is not first, not r.details.get("priority")))
            ids = [r.project_id for r in (active + queued)[:run.options["concurrency"]]]
        for pid in ids:
            with worker.session_factory() as db:
                run = db.get(EpisodeRun, run_id)
                if run.lease != token or run.status != "running" or stop.is_set():
                    break
                row = db.get(EpisodeItem, pid)
                try:
                    user = db.get(User, run.owner_user_id)
                    if user is None or user.status != "active":
                        raise HTTPException(403, "Account unavailable")
                    frozen = run.options.get("template_versions")
                    with using_templates(db, frozen or {}):
                        require_versions(frozen)
                        advance(db, run, row)
                        if row.stage != "queued" and row.details.get("priority"):
                            row.details = {k: v for k, v in row.details.items() if k != "priority"}
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    detail = exc.detail if isinstance(exc, HTTPException) else None
                    if isinstance(detail, dict):
                        detail = detail.get("message") or detail.get("code")
                    if not detail:
                        log.exception("Failed episode step %s", pid)
                    row.error = str(detail or "步骤执行失败，请查看工作台")[:300]
                    db.commit()
        with worker.session_factory() as db:
            run = db.scalar(select(EpisodeRun).where(EpisodeRun.id == run_id,
                                                      EpisodeRun.lease == token).with_for_update())
            if not run:
                return
            rows = list(db.scalars(_items(run_id)))
            if run.status == "running" and all(
                r.error or r.stage in ("draft", "complete", "requests") or (r.stage == "review" and not run.options["auto"])
                for r in rows
            ):
                run.status = ("attention" if any(r.error for r in rows) else
                              "requests" if any(r.stage == "requests" for r in rows) else
                              "review" if any(r.stage == "review" for r in rows) else "complete")
            run.lease = run.lease_until = None
            db.commit()

    def loop():
        while not stop.is_set():
            try:
                with worker.session_factory() as db:
                    ids = list(db.scalars(select(EpisodeRun.id).where(
                        EpisodeRun.status == "running").order_by(EpisodeRun.updated_at)))
                for run_id in ids:
                    if stop.is_set():
                        return
                    tick(run_id)
            except Exception:
                log.exception("Could not advance episode runs")
            wake.wait(1)
            wake.clear()

    def startup():
        with worker.session_factory() as db:
            if not inspect(db.get_bind()).has_table("episode_runs"):
                return
        stop.clear()
        app.state.episode_thread = threading.Thread(target=loop, name="episode-runs", daemon=True)
        app.state.episode_thread.start()

    def shutdown():
        stop.set()
        wake.set()
        if hasattr(app.state, "episode_thread"):
            app.state.episode_thread.join(timeout=30)

    app.router.add_event_handler("startup", startup)
    app.router.add_event_handler("shutdown", shutdown)
