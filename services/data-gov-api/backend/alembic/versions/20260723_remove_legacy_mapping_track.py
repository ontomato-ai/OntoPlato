"""remove the retired cleaning/fusion mapping track

Revision ID: 20260723_remove_legacy_mapping_track
Revises: 20260723_project_timestamp_integrity
Create Date: 2026-07-23 00:00:01.000000
"""

from alembic import op


revision = "20260723_remove_legacy_mapping_track"
down_revision = "20260723_project_timestamp_integrity"
branch_labels = None
depends_on = None


_RETIRED_TABLES = (
    "cleaning_rule_reviews",
    "cleaning_pending_items",
    "cleaning_dry_runs",
    "cleaning_exception_items",
    "fusion_transform_steps",
    "fusion_id_strategies",
    "cleaning_artifacts",
    "cleaning_reports_v2",
    "cleaning_execution_tasks",
    "cleaning_rule_drafts",
    "cleaning_sessions",
    "cleaning_rules",
    "cleaning_tasks",
)


def _remove_retired_mapping_json(table_name: str, column_name: str) -> None:
    op.execute(
        f"""
        WITH top_cleaned AS (
            SELECT
                id,
                COALESCE({column_name}::jsonb, '{{}}'::jsonb)
                    - 'mapping_definitions'
                    - 'mappingDefinitions'
                    - 'field_mappings'
                    - 'fieldMappings' AS payload
            FROM {table_name}
        ), classes_cleaned AS (
            SELECT
                id,
                CASE
                    WHEN jsonb_typeof(payload -> 'classes') = 'array' THEN
                        jsonb_set(
                            payload,
                            '{{classes}}',
                            COALESCE((
                                SELECT jsonb_agg(
                                    CASE
                                        WHEN jsonb_typeof(class_item.value) = 'object' THEN
                                            (
                                                class_item.value
                                                - 'field_mappings'
                                                - 'fieldMappings'
                                            ) || CASE
                                                WHEN jsonb_typeof(class_item.value -> 'attributes') = 'array' THEN
                                                    jsonb_build_object(
                                                        'attributes',
                                                        COALESCE((
                                                            SELECT jsonb_agg(
                                                                attribute_item.value
                                                                - 'mapped_from'
                                                                - 'mappedFrom'
                                                            )
                                                            FROM jsonb_array_elements(class_item.value -> 'attributes') AS attribute_item(value)
                                                        ), '[]'::jsonb)
                                                    )
                                                ELSE '{{}}'::jsonb
                                            END
                                        ELSE class_item.value
                                    END
                                )
                                FROM jsonb_array_elements(payload -> 'classes') AS class_item(value)
                            ), '[]'::jsonb),
                            true
                        )
                    ELSE payload
                END AS payload
            FROM top_cleaned
        ), relationships_cleaned AS (
            SELECT
                id,
                CASE
                    WHEN jsonb_typeof(payload -> 'relationships') = 'array' THEN
                        jsonb_set(
                            payload,
                            '{{relationships}}',
                            COALESCE((
                                SELECT jsonb_agg(
                                    relationship_item.value
                                    - 'field_mappings'
                                    - 'fieldMappings'
                                )
                                FROM jsonb_array_elements(payload -> 'relationships') AS relationship_item(value)
                            ), '[]'::jsonb),
                            true
                        )
                    ELSE payload
                END AS payload
            FROM classes_cleaned
        ), relations_cleaned AS (
            SELECT
                id,
                CASE
                    WHEN jsonb_typeof(payload -> 'relations') = 'array' THEN
                        jsonb_set(
                            payload,
                            '{{relations}}',
                            COALESCE((
                                SELECT jsonb_agg(
                                    relationship_item.value
                                    - 'field_mappings'
                                    - 'fieldMappings'
                                )
                                FROM jsonb_array_elements(payload -> 'relations') AS relationship_item(value)
                            ), '[]'::jsonb),
                            true
                        )
                    ELSE payload
                END AS payload
            FROM relationships_cleaned
        )
        UPDATE {table_name} AS target
        SET {column_name} = cleaned.payload::json
        FROM relations_cleaned AS cleaned
        WHERE target.id = cleaned.id
          AND COALESCE(target.{column_name}::jsonb, '{{}}'::jsonb) IS DISTINCT FROM cleaned.payload
        """
    )


def upgrade() -> None:
    op.execute(
        "DELETE FROM permissions WHERE code = 'cleaning.rule.execute'"
    )
    op.execute("ALTER TABLE api_clients DROP COLUMN IF EXISTS etl_quota_monthly")
    op.execute("ALTER TABLE api_clients DROP COLUMN IF EXISTS etl_usage")
    op.execute(
        """
        UPDATE ontology_field_mappings
        SET raw_payload = (
            COALESCE(raw_payload::jsonb, '{}'::jsonb)
            - 'execution_mapping'
            - 'transform_rule'
        )::json
        WHERE COALESCE(raw_payload::jsonb, '{}'::jsonb)
            ?| ARRAY['execution_mapping', 'transform_rule']
        """
    )
    _remove_retired_mapping_json("ontology_models", "model_json")
    _remove_retired_mapping_json("ontology_versions", "model_snapshot")
    op.execute("ALTER TABLE ontology_field_mappings DROP COLUMN IF EXISTS transform_rule")
    for table_name in _RETIRED_TABLES:
        op.execute(f'DROP TABLE IF EXISTS "{table_name}" CASCADE')


def downgrade() -> None:
    raise RuntimeError(
        "20260723_remove_legacy_mapping_track is irreversible because the retired "
        "Cleaning/Fusion tables are not part of the current product contract"
    )
