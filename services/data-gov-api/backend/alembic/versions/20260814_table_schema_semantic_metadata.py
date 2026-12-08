"""Persist auditable table-level semantic evidence metadata."""

from alembic import op
import sqlalchemy as sa


revision = "20260814_table_schema_semantic_metadata"
down_revision = "20260811_repair_mapping_validation_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "table_schemas",
        sa.Column(
            "semantic_metadata",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("table_schemas", "semantic_metadata")
