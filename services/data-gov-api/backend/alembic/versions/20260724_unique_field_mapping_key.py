"""enforce one canonical field mapping row per mapping key

Revision ID: 20260724_unique_mapping_key
Revises: 20260724_llm_validation_policy
Create Date: 2026-07-24 12:30:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260724_unique_mapping_key"
down_revision = "20260724_llm_validation_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        WITH ranked AS (
            SELECT
                id,
                row_number() OVER (
                    PARTITION BY ontology_id, mapping_key
                    ORDER BY
                        CASE lower(coalesce(status, ''))
                            WHEN 'published' THEN 0
                            WHEN 'ready' THEN 1
                            WHEN 'confirmed' THEN 2
                            WHEN 'mapped' THEN 3
                            WHEN 'draft' THEN 4
                            ELSE 5
                        END,
                        CASE WHEN entity_id IS NOT NULL AND attribute_id IS NOT NULL THEN 0 ELSE 1 END,
                        updated_at DESC NULLS LAST,
                        id DESC
                ) AS row_no
            FROM ontology_field_mappings
            WHERE mapping_key IS NOT NULL
              AND btrim(mapping_key) <> ''
        )
        DELETE FROM ontology_field_mappings AS mapping
        USING ranked
        WHERE mapping.id = ranked.id
          AND ranked.row_no > 1
        """
    )
    op.create_index(
        "uq_ontology_field_mappings_mapping_key",
        "ontology_field_mappings",
        ["ontology_id", "mapping_key"],
        unique=True,
        postgresql_where=sa.text("mapping_key IS NOT NULL AND btrim(mapping_key) <> ''"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_ontology_field_mappings_mapping_key",
        table_name="ontology_field_mappings",
    )
