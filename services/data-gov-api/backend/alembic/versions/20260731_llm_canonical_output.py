"""Remove retired confidence controls from persisted LLM mapping contracts.

Revision ID: 20260731_llm_canonical_output
Revises: 20260731_drop_analytics_sem_pkgs
"""

from alembic import op


revision = "20260731_llm_canonical_output"
down_revision = "20260731_drop_analytics_sem_pkgs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The runtime contract is value/evidence only. Rewrite persisted JSON once;
    # runtime code intentionally does not carry a compatibility reader.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pg_temp.strip_llm_confidence_contract(payload jsonb)
        RETURNS jsonb
        LANGUAGE plpgsql
        IMMUTABLE
        AS $$
        DECLARE
            result jsonb;
            item record;
        BEGIN
            IF payload IS NULL THEN
                RETURN NULL;
            END IF;
            CASE jsonb_typeof(payload)
                WHEN 'object' THEN
                    result := '{}'::jsonb;
                    FOR item IN
                        SELECT key, value
                        FROM jsonb_each(payload)
                        WHERE key NOT IN ('on_low_confidence', 'min_confidence')
                    LOOP
                        result := result || jsonb_build_object(
                            item.key,
                            pg_temp.strip_llm_confidence_contract(item.value)
                        );
                    END LOOP;
                    RETURN result;
                WHEN 'array' THEN
                    SELECT COALESCE(
                        jsonb_agg(
                            pg_temp.strip_llm_confidence_contract(element.value)
                            ORDER BY element.ordinality
                        ),
                        '[]'::jsonb
                    )
                    INTO result
                    FROM jsonb_array_elements(payload)
                    WITH ORDINALITY AS element(value, ordinality);
                    RETURN result;
                ELSE
                    RETURN payload;
            END CASE;
        END;
        $$
        """
    )
    op.execute(
        """
        UPDATE ontology_field_mappings
        SET raw_payload = pg_temp.strip_llm_confidence_contract(raw_payload::jsonb)::json
        WHERE jsonb_path_exists(raw_payload::jsonb, '$.**.on_low_confidence')
           OR jsonb_path_exists(raw_payload::jsonb, '$.**.min_confidence')
        """
    )
    op.execute(
        """
        UPDATE ontology_mapping_rule_nodes
        SET params = pg_temp.strip_llm_confidence_contract(params::jsonb)::json
        WHERE lower(coalesce(node_subtype, '')) = 'llm_structuring'
          AND (
              jsonb_path_exists(params::jsonb, '$.**.on_low_confidence')
              OR jsonb_path_exists(params::jsonb, '$.**.min_confidence')
          )
        """
    )
    op.execute(
        """
        UPDATE ontology_mapping_rule_versions
        SET ir_snapshot = pg_temp.strip_llm_confidence_contract(ir_snapshot::jsonb)::json
        WHERE jsonb_path_exists(ir_snapshot::jsonb, '$.**.on_low_confidence')
           OR jsonb_path_exists(ir_snapshot::jsonb, '$.**.min_confidence')
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "20260731_llm_canonical_output is irreversible because confidence is not part of the current contract"
    )
