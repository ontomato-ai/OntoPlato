"""add ontology question references

Revision ID: 20260627_ontology_question_references
Revises: 20260624_ontology_knowledge_references
Create Date: 2026-06-27 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260627_ontology_question_references"
down_revision = "20260624_ontology_knowledge_references"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_question_references",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("ontology_id", sa.BigInteger(), nullable=False),
        sa.Column("question_id", sa.BigInteger(), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_key", sa.String(length=255), nullable=False),
        sa.Column("support_role", sa.String(length=64), nullable=False),
        sa.Column("validation_status", sa.String(length=32), nullable=False),
        sa.Column("missing_reason", sa.Text(), nullable=True),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["question_id"], ["business_questions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "ontology_id",
            "question_id",
            "target_type",
            "target_key",
            "support_role",
            name="uq_ontology_question_reference_target",
        ),
    )
    op.create_index("ix_ontology_question_references_project_id", "ontology_question_references", ["project_id"])
    op.create_index("ix_ontology_question_references_ontology_id", "ontology_question_references", ["ontology_id"])
    op.create_index("ix_ontology_question_references_question_id", "ontology_question_references", ["question_id"])
    op.create_index("ix_ontology_question_references_target_type", "ontology_question_references", ["target_type"])
    op.create_index("ix_ontology_question_references_target_key", "ontology_question_references", ["target_key"])
    op.create_index("ix_ontology_question_references_validation_status", "ontology_question_references", ["validation_status"])
    op.create_index("ix_oqr_project_ontology", "ontology_question_references", ["project_id", "ontology_id"])
    op.create_index("ix_oqr_question", "ontology_question_references", ["question_id"])
    op.create_index("ix_oqr_target", "ontology_question_references", ["target_type", "target_key"])


def downgrade() -> None:
    op.drop_index("ix_oqr_target", table_name="ontology_question_references")
    op.drop_index("ix_oqr_question", table_name="ontology_question_references")
    op.drop_index("ix_oqr_project_ontology", table_name="ontology_question_references")
    op.drop_index("ix_ontology_question_references_validation_status", table_name="ontology_question_references")
    op.drop_index("ix_ontology_question_references_target_key", table_name="ontology_question_references")
    op.drop_index("ix_ontology_question_references_target_type", table_name="ontology_question_references")
    op.drop_index("ix_ontology_question_references_question_id", table_name="ontology_question_references")
    op.drop_index("ix_ontology_question_references_ontology_id", table_name="ontology_question_references")
    op.drop_index("ix_ontology_question_references_project_id", table_name="ontology_question_references")
    op.drop_table("ontology_question_references")
