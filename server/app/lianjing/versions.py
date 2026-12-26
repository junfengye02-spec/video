"""Append-only prompt history. No mutable default is shared between workers."""

from contextlib import contextmanager
from functools import wraps

from sqlalchemy import Integer, String, Text, func, select, tuple_
from sqlalchemy.orm import Mapped, mapped_column

from server.app.db.base import Base, TimestampMixin
from server.app.lianjing import _active, _staging, builtin, template_versions


class TemplateRevision(TimestampMixin, Base):
    __tablename__ = "episode_template_revisions"
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    author: Mapped[str] = mapped_column(String(32))
    restored_from: Mapped[str | None] = mapped_column(String(32))

    @property
    def version(self):
        return f"1.{self.revision}"


def current_versions(db):
    versions = {f"{n:02}": builtin(n)["version"] for n in range(1, 23)}
    for n, rev in db.execute(
        select(TemplateRevision.number, func.max(TemplateRevision.revision)).group_by(
            TemplateRevision.number
        )
    ):
        versions[f"{n:02}"] = f"1.{rev}"
    return versions


@contextmanager
def using_templates(db, frozen=None):
    """Rehydrate exactly the requested revisions. Empty snapshots use built-in v1.0."""
    if frozen is None and _active.get() is not None:
        yield
        return
    versions = current_versions(db) if frozen is None else frozen
    wanted = [
        (int(number), int(version[2:]))
        for number, version in versions.items()
        if version not in ("1.0", builtin(int(number))["version"])
    ]
    overrides = (
        {6: builtin(6, original=True)} if versions.get("06", "1.0") == "1.0" else {}
    )
    if wanted:
        query = select(TemplateRevision).where(
            tuple_(TemplateRevision.number, TemplateRevision.revision).in_(wanted)
        )
        for row in db.scalars(query):
            overrides[row.number] = {
                **builtin(row.number),
                "version": row.version,
                "body": row.body,
            }
    staging_token = _staging.set("21" in versions or "22" in versions)
    token = _active.set(overrides)
    try:
        if any(template_versions(int(n)).get(n) != v for n, v in versions.items()):
            raise ValueError("冻结的提示词版本不可用。")
        yield
    finally:
        _active.reset(token)
        _staging.reset(staging_token)


def published_templates(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with using_templates(kwargs["db"]):
            return fn(*args, **kwargs)

    return wrapped
