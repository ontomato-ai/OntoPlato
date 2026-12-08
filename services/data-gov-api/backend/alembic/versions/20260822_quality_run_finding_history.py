"""Add immutable finding snapshots for each quality run."""

from alembic import op
import sqlalchemy as sa


revision = "20260822_quality_run_finding_history"
down_revision = "20260822_merge_quality_source_relationship_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quality_run_findings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("finding_id", sa.String(length=80), nullable=False),
        sa.Column("finding_snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["quality_runs.run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "finding_id", name="uq_quality_run_finding"),
    )
    op.create_index(
        "idx_quality_run_findings_run",
        "quality_run_findings",
        ["run_id", "id"],
    )


def downgrade() -> None:
    op.drop_index("idx_quality_run_findings_run", table_name="quality_run_findings")
    op.drop_table("quality_run_findings")
