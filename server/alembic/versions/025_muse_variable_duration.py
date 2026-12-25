"""Upgrade only the initial fixed 15-second muse-video-2.0 configuration."""

import sqlalchemy as sa
from alembic import op

revision = "025"
down_revision = "024"
branch_labels = None
depends_on = None

_settings = sa.table(
    "video_model_duration_settings",
    sa.column("provider", sa.String),
    sa.column("model_id", sa.String),
    sa.column("version", sa.Integer),
    sa.column("call_duration_seconds", sa.Float),
    sa.column("duration_options", sa.JSON),
)
_range = {
    "duration_mode": "flexible",
    "min_duration_seconds": 4,
    "max_duration_seconds": 15,
    "step_duration_seconds": 1,
    "operation_rules": {},
}


def _change(version: int, new_version: int) -> None:
    connection = op.get_bind()
    where = sa.and_(
        _settings.c.provider == "newapi",
        _settings.c.model_id == "muse-video-2.0",
        _settings.c.version == version,
        _settings.c.call_duration_seconds == 15,
    )
    row = connection.execute(
        sa.select(_settings.c.duration_options).where(where)
    ).one_or_none()
    if row is None:
        return
    options = row.duration_options
    if version == 1:
        if options is not None and not (
            isinstance(options, dict)
            and options.get("duration_mode", "fixed") == "fixed"
            and not any(v for k, v in options.items() if k != "duration_mode")
        ):
            return
        replacement = _range
    else:
        if options != _range:
            return
        replacement = sa.null()
    connection.execute(
        _settings.update()
        .where(where)
        .values(version=new_version, duration_options=replacement)
    )


def upgrade() -> None:
    _change(1, 2)


def downgrade() -> None:
    _change(2, 1)
