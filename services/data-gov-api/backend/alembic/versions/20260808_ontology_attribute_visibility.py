"""Persist ontology attribute publication visibility as a boolean behavior flag."""

from alembic import op


revision = "20260808_ontology_attribute_visibility"
down_revision = "20260806_field_mapping_dispositions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE ontology_attributes
        ADD COLUMN IF NOT EXISTS enabled BOOLEAN NOT NULL DEFAULT TRUE
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE ontology_attributes DROP COLUMN IF EXISTS enabled"
    )
