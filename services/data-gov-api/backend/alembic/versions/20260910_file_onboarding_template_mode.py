"""Add mode column to file_onboarding_jobs for deterministic template ingestion."""

import sqlalchemy as sa
from alembic import op

revision = "20260910_file_onboarding_template_mode"
down_revision = "20260907_conversation_goal_and_queue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "file_onboarding_jobs",
        sa.Column(
            "mode",
            sa.String(20),
            nullable=False,
            server_default="ai_assisted",
        ),
    )


def downgrade() -> None:
    op.drop_column("file_onboarding_jobs", "mode")
