"""Remove approval workflow labels from field-mapping facts.

Field mappings are source-to-target facts. Executability is represented by the
mapping-rule version and its validation evidence; a mapping row does not have
a draft or confirmed approval lifecycle. Only explicit ignored/unresolved
dispositions remain on the row.
"""

from alembic import op


revision = "20260806_field_mapping_dispositions"
down_revision = "20260806_repair_sync_view"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE ontology_field_mappings
        SET status = CASE
            WHEN lower(btrim(status)) IN ('ignored', 'rejected', 'waived', 'deleted')
                THEN 'ignored'
            WHEN lower(btrim(status)) IN ('unresolved', 'stale', 'invalidated')
                THEN 'unresolved'
            ELSE NULL
        END
        WHERE status IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE ontology_field_mappings
        SET raw_payload = (raw_payload::jsonb - 'status')::json
        WHERE raw_payload IS NOT NULL
          AND json_typeof(raw_payload) = 'object'
        """
    )
    op.create_check_constraint(
        "ck_ontology_field_mappings_disposition",
        "ontology_field_mappings",
        "status IS NULL OR status IN ('ignored', 'unresolved')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_ontology_field_mappings_disposition",
        "ontology_field_mappings",
        type_="check",
    )
