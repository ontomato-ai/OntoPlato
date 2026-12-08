"""Add stage column to conversation_goals for modeling-stage projection."""

import sqlalchemy as sa
from alembic import op

revision = "20260910_add_goal_stage"
down_revision = "20260910_file_onboarding_template_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_goals",
        sa.Column("stage", sa.String(length=120), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversation_goals", "stage")
