"""remove the retired ChildHarnessRun wrapper table

Revision ID: 20260718_remove_child_harness_runs
Revises: 20260717_ai_observability
Create Date: 2026-07-18 10:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260718_remove_child_harness_runs"
down_revision = "20260717_ai_observability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Alembic creates version_num as VARCHAR(32), while this repository uses
    # descriptive revision identifiers that can exceed that limit.
    op.alter_column(
        "alembic_version",
        "version_num",
        existing_type=sa.String(32),
        type_=sa.String(64),
        existing_nullable=False,
    )
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "child_harness_runs" in inspector.get_table_names():
        op.drop_table("child_harness_runs")


def downgrade() -> None:
    # The wrapper is intentionally retired; restoring it would reintroduce a
    # second runtime lifecycle outside ai_agent_runs.
    pass
