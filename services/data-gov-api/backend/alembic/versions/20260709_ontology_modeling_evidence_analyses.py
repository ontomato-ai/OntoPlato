"""add ontology modeling evidence analyses

Revision ID: 20260709_ontology_modeling_evidence_analyses
Revises: 20260707_analytics_semantics
Create Date: 2026-07-09 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260709_ontology_modeling_evidence_analyses"
down_revision = "20260707_analytics_semantics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_modeling_evidence_analyses",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("ontology_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("analysis_type", sa.String(length=80), nullable=True),
        sa.Column("drive_mode", sa.String(length=80), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("analysis_payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("evidence_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("commit_blockers", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_by_agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_ontology_evidence_analyses_project",
        "ontology_modeling_evidence_analyses",
        ["project_id", "ontology_id"],
    )
    op.create_index(
        "idx_ontology_evidence_analyses_conversation",
        "ontology_modeling_evidence_analyses",
        ["conversation_id"],
    )
    op.create_index(
        "idx_ontology_evidence_analyses_type",
        "ontology_modeling_evidence_analyses",
        ["analysis_type"],
    )


def downgrade() -> None:
    op.drop_index("idx_ontology_evidence_analyses_type", table_name="ontology_modeling_evidence_analyses")
    op.drop_index("idx_ontology_evidence_analyses_conversation", table_name="ontology_modeling_evidence_analyses")
    op.drop_index("idx_ontology_evidence_analyses_project", table_name="ontology_modeling_evidence_analyses")
    op.drop_table("ontology_modeling_evidence_analyses")
