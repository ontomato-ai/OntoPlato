"""add ontology knowledge references

Revision ID: 20260624_ontology_knowledge_references
Revises: 20260623_mapping_rule_canvas_structured_source
Create Date: 2026-06-24 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260624_ontology_knowledge_references"
down_revision = "20260623_mapping_rule_canvas_structured_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_knowledge_references",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("ontology_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_type", sa.String(length=32), nullable=False),
        sa.Column("knowledge_id", sa.Integer(), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_key", sa.String(length=255), nullable=False),
        sa.Column("reference_role", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "ontology_id",
            "knowledge_type",
            "knowledge_id",
            "target_type",
            "target_key",
            "reference_role",
            name="uq_ontology_knowledge_reference_target",
        ),
    )
    op.create_index("ix_ontology_knowledge_references_project_id", "ontology_knowledge_references", ["project_id"])
    op.create_index("ix_ontology_knowledge_references_ontology_id", "ontology_knowledge_references", ["ontology_id"])
    op.create_index("ix_ontology_knowledge_references_knowledge_type", "ontology_knowledge_references", ["knowledge_type"])
    op.create_index("ix_ontology_knowledge_references_knowledge_id", "ontology_knowledge_references", ["knowledge_id"])
    op.create_index("ix_ontology_knowledge_references_target_type", "ontology_knowledge_references", ["target_type"])
    op.create_index("ix_ontology_knowledge_references_target_key", "ontology_knowledge_references", ["target_key"])
    op.create_index("ix_ontology_knowledge_references_status", "ontology_knowledge_references", ["status"])
    op.create_index("idx_ontology_knowledge_ref_scope", "ontology_knowledge_references", ["project_id", "ontology_id"])
    op.create_index("idx_ontology_knowledge_ref_knowledge", "ontology_knowledge_references", ["knowledge_type", "knowledge_id"])
    op.create_index("idx_ontology_knowledge_ref_target", "ontology_knowledge_references", ["target_type", "target_key"])


def downgrade() -> None:
    op.drop_index("idx_ontology_knowledge_ref_target", table_name="ontology_knowledge_references")
    op.drop_index("idx_ontology_knowledge_ref_knowledge", table_name="ontology_knowledge_references")
    op.drop_index("idx_ontology_knowledge_ref_scope", table_name="ontology_knowledge_references")
    op.drop_index("ix_ontology_knowledge_references_status", table_name="ontology_knowledge_references")
    op.drop_index("ix_ontology_knowledge_references_target_key", table_name="ontology_knowledge_references")
    op.drop_index("ix_ontology_knowledge_references_target_type", table_name="ontology_knowledge_references")
    op.drop_index("ix_ontology_knowledge_references_knowledge_id", table_name="ontology_knowledge_references")
    op.drop_index("ix_ontology_knowledge_references_knowledge_type", table_name="ontology_knowledge_references")
    op.drop_index("ix_ontology_knowledge_references_ontology_id", table_name="ontology_knowledge_references")
    op.drop_index("ix_ontology_knowledge_references_project_id", table_name="ontology_knowledge_references")
    op.drop_table("ontology_knowledge_references")
