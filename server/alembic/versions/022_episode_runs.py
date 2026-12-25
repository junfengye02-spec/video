"""Persist episode production runs and reserved project ids."""
import sqlalchemy as sa
from alembic import op

revision = "022"
down_revision = "021"
branch_labels = None
depends_on = None


def timestamps():
    return [sa.Column(key, sa.DateTime(), nullable=False) for key in ("created_at", "updated_at")]


def upgrade():
    op.create_table(
        "episode_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("owner_user_id", sa.String(32), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("lease", sa.String(32)),
        sa.Column("lease_until", sa.DateTime()),
        *timestamps(),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_episode_run_start"),
    )
    op.create_index("ix_episode_run_schedule", "episode_runs", ["status", "lease_until"])
    op.create_table(
        "episode_items",
        sa.Column("project_id", sa.String(32), primary_key=True),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("episode_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("script", sa.Text(), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("task_id", sa.String(32)),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("error", sa.String(300)),
        *timestamps(),
        sa.UniqueConstraint("run_id", "position", name="uq_episode_position"),
    )

    op.create_table(
        "episode_charges",
        sa.Column("job_id", sa.String(32), sa.ForeignKey("generation_jobs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("episode_runs.id", ondelete="CASCADE"), nullable=False),
    )
    op.create_index("ix_episode_charges_run_id", "episode_charges", ["run_id"])


def downgrade():
    op.drop_table("episode_charges")
    op.drop_table("episode_items")
    op.drop_table("episode_runs")
