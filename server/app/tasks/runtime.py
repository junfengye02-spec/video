from __future__ import annotations

from collections.abc import Callable, Iterator

from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from server.app.core.config import get_settings
from server.app.db.session import SessionLocal, get_db
from server.app.events import EventBus
from server.app.tasks.worker import TaskWorker


def configure_task_runtime(
    app: FastAPI,
    events: EventBus,
    *,
    max_concurrency: int | None = None,
) -> TaskWorker:
    initial_limit = (
        get_settings().task_max_concurrency
        if max_concurrency is None
        else max_concurrency
    )
    worker = TaskWorker(
        SessionLocal,
        events,
        max_concurrency=initial_limit,
    )
    app.state.task_worker = worker

    def startup() -> None:
        settings = app.dependency_overrides.get(get_settings, get_settings)()
        if max_concurrency is None and worker.max_concurrency == initial_limit:
            worker.max_concurrency = settings.task_max_concurrency
        worker.video_limits = settings.video_concurrency_limits
        worker.session_factory = _session_factory_for_app(app)
        worker.start()

    def shutdown() -> None:
        app.state.task_worker_stopped_cleanly = worker.stop(timeout=30)

    app.router.add_event_handler("startup", startup)
    app.router.add_event_handler("shutdown", shutdown)
    return worker


def _session_factory_for_app(app: FastAPI) -> Callable[[], Session]:
    configured = getattr(app.state, "task_session_factory", None)
    if configured is not None:
        return configured
    override = app.dependency_overrides.get(get_db)
    if override is None:
        return SessionLocal
    supplied = override()
    if isinstance(supplied, Session):
        bind = supplied.get_bind()
    elif isinstance(supplied, Iterator):
        try:
            yielded = next(supplied)
            if not isinstance(yielded, Session):
                raise RuntimeError(
                    "Task worker requires a SQLAlchemy Session dependency"
                )
            bind = yielded.get_bind()
        finally:
            close = getattr(supplied, "close", None)
            if close is not None:
                close()
    else:
        raise RuntimeError("Task worker requires a SQLAlchemy Session dependency")
    return sessionmaker(bind=bind, expire_on_commit=False)
