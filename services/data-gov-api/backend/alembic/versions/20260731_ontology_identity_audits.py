"""Persist content-addressed full-data ontology identity audits.

Revision ID: 20260731_identity_audits
Revises: 20260731_llm_canonical_output
"""

from alembic import op
import sqlalchemy as sa


revision = "20260731_identity_audits"
down_revision = "20260731_llm_canonical_output"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_identity_audits",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("ontology_id", sa.Integer(), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("datasource_id", sa.Integer(), nullable=False),
        sa.Column("table_name", sa.String(length=255), nullable=False),
        sa.Column("source_revision", sa.String(length=64), nullable=False),
        sa.Column("audit_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("result_payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["ontology_entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("audit_fingerprint"),
    )
    op.create_index(
        "idx_ontology_identity_audits_scope",
        "ontology_identity_audits",
        ["project_id", "ontology_id", "entity_id"],
    )
    op.create_index(
        "idx_ontology_identity_audits_source",
        "ontology_identity_audits",
        ["datasource_id", "table_name", "source_revision"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_ontology_identity_audits_source",
        table_name="ontology_identity_audits",
    )
    op.drop_index(
        "idx_ontology_identity_audits_scope",
        table_name="ontology_identity_audits",
    )
    op.drop_table("ontology_identity_audits")
