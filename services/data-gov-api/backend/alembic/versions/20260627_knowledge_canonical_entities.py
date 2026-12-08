"""add knowledge canonical entities

Revision ID: 20260627_knowledge_canonical_entities
Revises: 20260627_ontology_question_references
Create Date: 2026-06-27 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260627_knowledge_canonical_entities"
down_revision = "20260627_ontology_question_references"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_canonical_entities",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("canonical_name", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("aliases_json", sa.JSON(), nullable=True),
        sa.Column("merged_asset_ids_json", sa.JSON(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("merge_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "entity_type", "canonical_name", name="uq_knowledge_canonical_entity_name"),
    )
    op.create_index("ix_knowledge_canonical_entities_project_id", "knowledge_canonical_entities", ["project_id"])
    op.create_index("ix_knowledge_canonical_entities_entity_type", "knowledge_canonical_entities", ["entity_type"])
    op.create_index("ix_knowledge_canonical_entities_canonical_name", "knowledge_canonical_entities", ["canonical_name"])
    op.create_index("idx_knowledge_canonical_entity_scope", "knowledge_canonical_entities", ["project_id", "entity_type"])


def downgrade() -> None:
    op.drop_index("idx_knowledge_canonical_entity_scope", table_name="knowledge_canonical_entities")
    op.drop_index("ix_knowledge_canonical_entities_canonical_name", table_name="knowledge_canonical_entities")
    op.drop_index("ix_knowledge_canonical_entities_entity_type", table_name="knowledge_canonical_entities")
    op.drop_index("ix_knowledge_canonical_entities_project_id", table_name="knowledge_canonical_entities")
    op.drop_table("knowledge_canonical_entities")
