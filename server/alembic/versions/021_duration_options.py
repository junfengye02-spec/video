"""Add optional duration rules without invalidating fixed-duration profiles."""

import sqlalchemy as sa
from alembic import op

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "video_model_duration_settings",
        sa.Column("duration_options", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("video_model_duration_settings", "duration_options")
