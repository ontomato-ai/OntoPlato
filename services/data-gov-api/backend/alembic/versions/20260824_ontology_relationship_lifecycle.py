"""Add semantic/materialization lifecycle fields to ontology relationships."""

from alembic import op
import sqlalchemy as sa


revision = "20260824_ontology_relationship_lifecycle"
down_revision = "20260824_source_data_batch_approval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_relationships",
        sa.Column("materialization_mode", sa.String(24), nullable=True, server_default="source_backed"),
    )
    op.add_column(
        "ontology_relationships",
        sa.Column("materialization_status", sa.String(24), nullable=True, server_default="pending"),
    )
    op.add_column(
        "ontology_relationships",
        sa.Column("semantic_strength", sa.String(16), nullable=True, server_default="medium"),
    )
    op.add_column("ontology_relationships", sa.Column("decision_reason", sa.Text(), nullable=True))
    op.add_column("ontology_relationships", sa.Column("source_scope_hash", sa.String(128), nullable=True))
    op.add_column("ontology_relationships", sa.Column("schema_fingerprint", sa.String(128), nullable=True))
    # Explicit backfill keeps historical rows conservative: none of them may
    # be treated as semantic-only or publishable without a fresh validation.
    op.execute(
        "UPDATE ontology_relationships SET materialization_mode = 'source_backed' "
        "WHERE materialization_mode IS NULL"
    )
    op.execute(
        "UPDATE ontology_relationships SET materialization_status = 'pending' "
        "WHERE materialization_status IS NULL"
    )
    op.execute(
        "UPDATE ontology_relationships SET semantic_strength = 'medium' "
        "WHERE semantic_strength IS NULL"
    )
    op.alter_column("ontology_relationships", "materialization_mode", nullable=False, server_default="source_backed")
    op.alter_column("ontology_relationships", "materialization_status", nullable=False, server_default="pending")
    op.alter_column("ontology_relationships", "semantic_strength", nullable=False, server_default="medium")
    op.create_index(
        "idx_ontology_relationships_materialization",
        "ontology_relationships",
        ["project_id", "ontology_id", "materialization_mode", "materialization_status"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_ontology_relationships_materialization",
        table_name="ontology_relationships",
    )
    op.drop_column("ontology_relationships", "schema_fingerprint")
    op.drop_column("ontology_relationships", "source_scope_hash")
    op.drop_column("ontology_relationships", "decision_reason")
    op.drop_column("ontology_relationships", "semantic_strength")
    op.drop_column("ontology_relationships", "materialization_status")
    op.drop_column("ontology_relationships", "materialization_mode")
