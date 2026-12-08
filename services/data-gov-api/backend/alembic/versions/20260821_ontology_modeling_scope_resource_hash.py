"""Use a bounded hash for active modeling-scope rule identity."""

from alembic import op
import sqlalchemy as sa


revision = "20260821_modeling_scope_resource_hash"
down_revision = "20260821_ontology_modeling_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    op.add_column(
        "ontology_modeling_scope_rules",
        sa.Column("resource_hash", sa.String(length=64), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE ontology_modeling_scope_rules "
            "SET resource_hash = encode(digest(resource_key, 'sha256'), 'hex')"
        )
    )
    op.alter_column(
        "ontology_modeling_scope_rules",
        "resource_hash",
        existing_type=sa.String(length=64),
        nullable=False,
    )
    op.drop_index(
        "uq_ontology_modeling_scope_active_resource",
        table_name="ontology_modeling_scope_rules",
    )
    op.alter_column(
        "ontology_modeling_scope_rules",
        "resource_key",
        existing_type=sa.String(length=768),
        type_=sa.Text(),
        existing_nullable=False,
    )
    op.create_index(
        "uq_ontology_modeling_scope_active_resource",
        "ontology_modeling_scope_rules",
        ["project_id", "resource_hash"],
        unique=True,
        postgresql_where=sa.text("stale_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_ontology_modeling_scope_active_resource",
        table_name="ontology_modeling_scope_rules",
    )
    op.alter_column(
        "ontology_modeling_scope_rules",
        "resource_key",
        existing_type=sa.Text(),
        type_=sa.String(length=768),
        existing_nullable=False,
    )
    op.create_index(
        "uq_ontology_modeling_scope_active_resource",
        "ontology_modeling_scope_rules",
        ["project_id", "resource_key"],
        unique=True,
        postgresql_where=sa.text("stale_at IS NULL"),
    )
    op.drop_column("ontology_modeling_scope_rules", "resource_hash")
