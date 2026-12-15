"""add cross-stage governance quality findings

Revision ID: 20260729_governance_quality
Revises: 20260729_artifact_protocol
Create Date: 2026-07-29 22:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260729_governance_quality"
down_revision = "20260729_artifact_protocol"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "governance_quality_findings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("finding_id", sa.String(length=80), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("datasource_id", sa.Integer(), nullable=True),
        sa.Column("ontology_id", sa.Integer(), nullable=True),
        sa.Column("detected_stage", sa.String(length=50), nullable=False),
        sa.Column("responsibility", sa.String(length=50), nullable=False),
        sa.Column("severity", sa.String(length=30), nullable=False),
        sa.Column("blocking", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("table_name", sa.String(length=255), nullable=True),
        sa.Column("field_name", sa.String(length=255), nullable=True),
        sa.Column("target_field", sa.String(length=255), nullable=True),
        sa.Column("row_number", sa.Integer(), nullable=True),
        sa.Column("sample_value", sa.JSON(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("cause", sa.Text(), nullable=True),
        sa.Column("downstream_impact", sa.Text(), nullable=True),
        sa.Column("recommendation", sa.Text(), nullable=True),
        sa.Column("source_type", sa.String(length=80), nullable=False),
        sa.Column("source_ref", sa.JSON(), nullable=False),
        sa.Column("first_detected_at", sa.DateTime(), nullable=False),
        sa.Column("last_detected_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("finding_id"),
    )
    op.create_index(
        "ix_governance_quality_findings_finding_id",
        "governance_quality_findings",
        ["finding_id"],
    )
    op.create_index(
        "ix_governance_quality_findings_detected_stage",
        "governance_quality_findings",
        ["detected_stage"],
    )
    op.create_index(
        "ix_governance_quality_findings_status",
        "governance_quality_findings",
        ["status"],
    )
    op.create_index(
        "idx_governance_quality_finding_scope",
        "governance_quality_findings",
        ["project_id", "datasource_id", "detected_stage", "status"],
    )
    op.create_index(
        "idx_governance_quality_finding_updated",
        "governance_quality_findings",
        ["project_id", "last_detected_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_governance_quality_finding_updated", table_name="governance_quality_findings")
    op.drop_index("idx_governance_quality_finding_scope", table_name="governance_quality_findings")
    op.drop_index("ix_governance_quality_findings_status", table_name="governance_quality_findings")
    op.drop_index("ix_governance_quality_findings_detected_stage", table_name="governance_quality_findings")
    op.drop_index("ix_governance_quality_findings_finding_id", table_name="governance_quality_findings")
    op.drop_table("governance_quality_findings")
