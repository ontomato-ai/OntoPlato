"""Add project-scoped source relationship analysis run records."""

from alembic import op
import sqlalchemy as sa


revision = "20260828_source_relationship_analysis_runs"
down_revision = "20260828_legacy_v313_schema_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_relationship_analysis_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("datasource_ids", sa.JSON(), nullable=False),
        sa.Column("table_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("truncated_table_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("truncated_column_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("input_char_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("relationship_candidate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("unresolved_candidate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=40), server_default="completed", nullable=False),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("session_id", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_source_rel_analysis_project_created",
        "source_relationship_analysis_runs",
        ["project_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_source_rel_analysis_project_created",
        table_name="source_relationship_analysis_runs",
    )
    op.drop_table("source_relationship_analysis_runs")
