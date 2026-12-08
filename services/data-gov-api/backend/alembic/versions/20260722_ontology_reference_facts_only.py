"""remove ontology knowledge reference review status

Revision ID: 20260722_reference_facts_only
Revises: 20260721_external_namespace_bindings
Create Date: 2026-07-22 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260722_reference_facts_only"
down_revision = "20260721_external_namespace_bindings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A reference row now means the knowledge was actually used. Old non-confirmed
    # rows represented review decisions, not reference facts.
    op.execute(
        "DELETE FROM ontology_knowledge_references WHERE status <> 'confirmed'"
    )
    op.drop_index(
        "ix_ontology_knowledge_references_status",
        table_name="ontology_knowledge_references",
    )
    op.drop_column("ontology_knowledge_references", "status")


def downgrade() -> None:
    op.add_column(
        "ontology_knowledge_references",
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="confirmed",
        ),
    )
    op.create_index(
        "ix_ontology_knowledge_references_status",
        "ontology_knowledge_references",
        ["status"],
    )
