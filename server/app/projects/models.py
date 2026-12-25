from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from server.app.db.base import Base, TimestampMixin


class ProjectRecord(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_user_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("users.id"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    project_type: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (
        Index("ix_projects_owner_user_id", "owner_user_id"),
    )


class EpisodeRun(TimestampMixin, Base):
    __tablename__ = "episode_runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    fingerprint: Mapped[str] = mapped_column(String(64))
    options: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24))
    lease: Mapped[str | None] = mapped_column(String(32))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_episode_run_start"),
        Index("ix_episode_run_schedule", "status", "lease_until"),
    )


class EpisodeItem(TimestampMixin, Base):
    __tablename__ = "episode_items"
    # Reserved before draft creation so a crash after its commit can be resumed.
    project_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("episode_runs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(255))
    script: Mapped[str] = mapped_column(Text)
    stage: Mapped[str] = mapped_column(String(32))
    task_id: Mapped[str | None] = mapped_column(String(32))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(String(300))
    __table_args__ = (
        UniqueConstraint("run_id", "position", name="uq_episode_position"),
    )


class EpisodeCharge(Base):
    __tablename__ = "episode_charges"
    job_id: Mapped[str] = mapped_column(ForeignKey("generation_jobs.id", ondelete="CASCADE"), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("episode_runs.id", ondelete="CASCADE"), index=True)
