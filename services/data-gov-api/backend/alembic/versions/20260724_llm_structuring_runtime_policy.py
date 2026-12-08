"""make LLM structuring runtime policy system-owned

Revision ID: 20260724_llm_runtime_policy
Revises: 20260723_remove_cleaning
Create Date: 2026-07-24 01:55:00.000000
"""

from alembic import op


revision = "20260724_llm_runtime_policy"
down_revision = "20260723_remove_cleaning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE ontology_field_mappings
        SET raw_payload = jsonb_set(
            COALESCE(raw_payload::jsonb, '{}'::jsonb),
            '{semantic_extraction_profile,extraction_policy}',
            COALESCE(
                raw_payload::jsonb #> '{semantic_extraction_profile,extraction_policy}',
                '{}'::jsonb
            ) - 'json_schema_required' - 'temperature',
            true
        )::json
        WHERE jsonb_typeof(
            raw_payload::jsonb #> '{semantic_extraction_profile,extraction_policy}'
        ) = 'object'
          AND (
            raw_payload::jsonb #> '{semantic_extraction_profile,extraction_policy}'
          ) ?| ARRAY['json_schema_required', 'temperature']
        """
    )
    op.execute(
        """
        UPDATE ontology_mapping_rule_nodes
        SET params = jsonb_set(
            COALESCE(params::jsonb, '{}'::jsonb),
            '{extraction_policy}',
            COALESCE(params::jsonb -> 'extraction_policy', '{}'::jsonb)
                - 'json_schema_required'
                - 'temperature',
            true
        )::json
        WHERE node_subtype = 'llm_structuring'
          AND jsonb_typeof(params::jsonb -> 'extraction_policy') = 'object'
          AND (params::jsonb -> 'extraction_policy')
                ?| ARRAY['json_schema_required', 'temperature']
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
                                        '{extraction_policy}',
                                        (
                                            COALESCE(step.value -> 'extraction_policy', '{}'::jsonb)
                                            - 'json_schema_required'
                                            - 'temperature'
                                        ) || jsonb_build_object(
                                            'json_schema_required', true,
                                            'temperature', 0
                                        ),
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
        "20260724_llm_runtime_policy is irreversible because model-provided "
        "runtime policy values are outside the canonical mapping contract"
    )
