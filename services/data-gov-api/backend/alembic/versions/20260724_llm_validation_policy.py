"""remove noncanonical LLM structuring validation policy fields

Revision ID: 20260724_llm_validation_policy
Revises: 20260724_llm_runtime_policy
Create Date: 2026-07-24 07:15:00.000000
"""

from alembic import op


revision = "20260724_llm_validation_policy"
down_revision = "20260724_llm_runtime_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE ontology_field_mappings
        SET raw_payload = jsonb_set(
            raw_payload::jsonb,
            '{semantic_extraction_profile,validation_policy}',
            COALESCE((
                SELECT jsonb_object_agg(item.key, item.value)
                FROM jsonb_each(
                    raw_payload::jsonb #> '{semantic_extraction_profile,validation_policy}'
                ) AS item(key, value)
                WHERE item.key IN ('sample_required', 'min_confidence')
            ), '{}'::jsonb),
            true
        )::json
        WHERE jsonb_typeof(
            raw_payload::jsonb #> '{semantic_extraction_profile,validation_policy}'
        ) = 'object'
          AND EXISTS (
            SELECT 1
            FROM jsonb_object_keys(
                raw_payload::jsonb #> '{semantic_extraction_profile,validation_policy}'
            ) AS policy_key(key)
            WHERE policy_key.key NOT IN ('sample_required', 'min_confidence')
          )
        """
    )
    op.execute(
        """
        UPDATE ontology_mapping_rule_nodes
        SET params = jsonb_set(
            params::jsonb,
            '{validation_policy}',
            COALESCE((
                SELECT jsonb_object_agg(item.key, item.value)
                FROM jsonb_each(params::jsonb -> 'validation_policy') AS item(key, value)
                WHERE item.key IN ('sample_required', 'min_confidence')
            ), '{}'::jsonb),
            true
        )::json
        WHERE node_subtype = 'llm_structuring'
          AND jsonb_typeof(params::jsonb -> 'validation_policy') = 'object'
          AND EXISTS (
            SELECT 1
            FROM jsonb_object_keys(params::jsonb -> 'validation_policy') AS policy_key(key)
            WHERE policy_key.key NOT IN ('sample_required', 'min_confidence')
          )
        """
    )
    op.execute(
        """
        WITH rewritten AS (
            SELECT
                version.id,
                jsonb_set(
                    version.ir_snapshot::jsonb,
                    '{mapping_ir,execution_plan}',
                    COALESCE((
                        SELECT jsonb_agg(
                            CASE
                                WHEN step.value ->> 'type' = 'llm_structuring' THEN
                                    jsonb_set(
                                        step.value,
                                        '{validation_policy}',
                                        COALESCE((
                                            SELECT jsonb_object_agg(item.key, item.value)
                                            FROM jsonb_each(
                                                COALESCE(step.value -> 'validation_policy', '{}'::jsonb)
                                            ) AS item(key, value)
                                            WHERE item.key IN ('sample_required', 'min_confidence')
                                        ), '{}'::jsonb),
                                        true
                                    )
                                ELSE step.value
                            END
                            ORDER BY step.ordinality
                        )
                        FROM jsonb_array_elements(
                            version.ir_snapshot::jsonb #> '{mapping_ir,execution_plan}'
                        ) WITH ORDINALITY AS step(value, ordinality)
                    ), '[]'::jsonb),
                    true
                ) AS payload
            FROM ontology_mapping_rule_versions AS version
            WHERE jsonb_typeof(
                version.ir_snapshot::jsonb #> '{mapping_ir,execution_plan}'
            ) = 'array'
              AND EXISTS (
                SELECT 1
                FROM jsonb_array_elements(
                    version.ir_snapshot::jsonb #> '{mapping_ir,execution_plan}'
                ) AS step(value)
                WHERE step.value ->> 'type' = 'llm_structuring'
                  AND jsonb_typeof(step.value -> 'validation_policy') = 'object'
                  AND EXISTS (
                    SELECT 1
                    FROM jsonb_object_keys(step.value -> 'validation_policy') AS policy_key(key)
                    WHERE policy_key.key NOT IN ('sample_required', 'min_confidence')
                  )
              )
        )
        UPDATE ontology_mapping_rule_versions AS version
        SET ir_snapshot = rewritten.payload::json
        FROM rewritten
        WHERE version.id = rewritten.id
          AND version.ir_snapshot::jsonb IS DISTINCT FROM rewritten.payload
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "20260724_llm_validation_policy is irreversible because noncanonical "
        "validation policy fields are outside the current mapping contract"
    )
