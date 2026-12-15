"""Bridge the historical source relationship specs revision.

The live v3.1.2 deployment was upgraded from the data-sync plugin branch,
which used ``20260828_source_relationship_specs`` as its Alembic head.  That
branch added a temporary ``relation_spec`` column to
``source_relationship_facts``; the current contract stores source metadata in
``origin_metadata`` instead.  Keep the historical revision addressable so an
upgrade can continue, preserve any populated specs in the managed metadata
column, and retire the incompatible column deterministically.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic import op
import sqlalchemy as sa


revision = "20260828_source_relationship_specs"
down_revision = "20260827_mapping_rule_fingerprint_index_contract"
branch_labels = None
depends_on = None


TABLE_NAME = "source_relationship_facts"
LEGACY_COLUMN = "relation_spec"
LEGACY_TOMBSTONE_TABLE = "ontology_relationship_tombstones"

# The production database was created from the historical data-sync plugin
# branch.  That branch stopped at the legacy revision before the current
# v3.1.3 control-plane migrations were merged.  These are the current-chain
# migrations that must be replayed once, in dependency order, for that one
# legacy shape.  Each sentinel makes the bridge safe for a partially repaired
# database and avoids rerunning an already-present revision's DDL.
_BACKFILL_STEPS = (
    ("20260812_ontology_versioning_and_generation.py", ("table", "ontology_revisions")),
    ("20260812_ontology_versioning_indexes.py", ("index", "idx_ontology_revisions_ontology_created")),
    ("20260812_ontology_release_manifest.py", ("column", "ontology_versions.semantic_revision_id")),
    ("20260812_external_ontology_sync.py", ("table", "external_ontology_sync_states")),
    ("20260812_ontology_release_candidates.py", ("table", "ontology_release_candidates")),
    ("20260813_api_source_sync.py", ("table", "datasource_secrets")),
    ("20260813_ontology_data_preview_snapshots.py", ("table", "ontology_data_preview_snapshots")),
    ("20260813_ontology_release_kind_semantics.py", ("column", "ontology_versions.release_kind")),
    ("20260813_api_source_checkpoint_batch.py", ("column", "api_source_checkpoints.committed_batch_id")),
    ("20260814_ontology_release_validation.py", ("table", "ontology_release_validation_snapshots")),
    ("20260814_release_validation_index_contract.py", ("index", "ix_ontology_release_validation_snapshots_quality_status")),
    ("20260820_api_source_provider_identity.py", ("column", "api_source_resource_bindings.provider_key")),
    ("20260820_ontology_capabilities.py", ("table", "ontology_actions")),
    ("20260820_user_api_provider_definitions.py", ("table", "api_provider_definitions")),
    ("20260820_ontology_function_code_versions.py", ("table", "ontology_function_versions")),
    ("20260820_function_version_hash_lifecycle.py", ("index", "idx_ontology_function_versions_hash")),
    ("20260820_ontology_manager_control_plane.py", ("table", "ontology_application_bindings")),
    ("20260820_schema_index_contract.py", ("index", "ix_ontology_application_bindings_ontology_version_id")),
    ("20260821_ontology_capability_draft_jobs.py", ("table", "ontology_capability_draft_generation_jobs")),
    ("20260821_project_scheduled_ai_tasks.py", ("table", "scheduled_task_plans")),
    ("20260821_ontology_modeling_scope.py", ("table", "ontology_modeling_scope_states")),
    ("20260821_ontology_modeling_scope_resource_hash.py", ("column", "ontology_modeling_scope_rules.resource_hash")),
    ("20260821_api_source_onboarding.py", ("table", "api_source_onboarding_drafts")),
    ("20260822_source_change_contract.py", ("table", "source_data_revisions")),
    ("20260822_quality_execution_facts.py", ("table", "quality_runs")),
    ("20260822_quality_run_finding_history.py", ("table", "quality_run_findings")),
    ("20260822_quality_run_finding_snapshot_integrity.py", ("always", "")),
    ("20260822_ontology_capability_anchors.py", ("column", "ontology_actions.capability_anchor")),
    ("20260823_api_source_oauth.py", ("column", "api_source_onboarding_drafts.oauth_state")),
    ("20260824_analytics_semantics_metric_assets.py", ("constraint", "ck_analytics_semantic_asset_type")),
    ("20260824_field_mapping_review_candidates.py", ("table", "field_mapping_review_candidates")),
    ("20260824_source_data_batch_approval.py", ("column", "source_data_change_batches.approval_status")),
    ("20260824_ontology_relationship_lifecycle.py", ("column", "ontology_relationships.materialization_mode")),
    ("20260825_ontology_distribution.py", ("table", "ontology_distribution_subscriptions")),
    ("20260825_source_change_hardening.py", ("column", "source_data_change_batches.impact_payload")),
    ("20260826_mapping_rule_source_binding.py", ("column", "ontology_mapping_rule_versions.schema_snapshot_id")),
    ("20260826_ontology_namespace_harness_draft_rename.py", ("always", "")),
    ("20260827_mapping_rule_fingerprint_index_contract.py", ("index", "ix_ontology_mapping_rule_versions_policy_revision")),
)


def _columns() -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(TABLE_NAME):
        raise RuntimeError(
            "Cannot bridge 20260828_source_relationship_specs: "
            f"missing table {TABLE_NAME}"
        )
    return {str(column["name"]) for column in inspector.get_columns(TABLE_NAME)}


def _table_exists(table_name: str) -> bool:
    return bool(sa.inspect(op.get_bind()).has_table(table_name))


def _sentinel_exists(kind: str, value: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if kind == "always":
        return False
    if kind == "table":
        return bool(inspector.has_table(value))
    if kind == "index":
        return any(
            value == str(index.get("name"))
            for table_name in inspector.get_table_names(schema="public")
            for index in inspector.get_indexes(table_name, schema="public")
        )
    if kind == "column":
        table_name, column_name = value.split(".", 1)
        return column_name in {
            str(column["name"])
            for column in inspector.get_columns(table_name, schema="public")
        }
    if kind == "constraint":
        result = bind.execute(
            sa.text(
                """
                SELECT 1
                FROM pg_constraint
                WHERE conname = :name
                LIMIT 1
                """
            ),
            {"name": value},
        )
        return result.scalar() is not None
    raise RuntimeError(f"Unknown legacy bridge sentinel kind: {kind}")


def _run_migration_upgrade(filename: str) -> None:
    path = Path(__file__).with_name(filename)
    spec = spec_from_file_location(f"_legacy_bridge_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load legacy bridge migration: {filename}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    upgrade = getattr(module, "upgrade", None)
    if not callable(upgrade):
        raise RuntimeError(f"Legacy bridge migration has no upgrade(): {filename}")
    upgrade()


def _backfill_current_chain() -> None:
    for filename, (kind, value) in _BACKFILL_STEPS:
        if _sentinel_exists(kind, value):
            continue
        _run_migration_upgrade(filename)


def upgrade() -> None:
    columns = _columns()
    if LEGACY_COLUMN not in columns:
        return

    _backfill_current_chain()

    # Preserve the old normalized join contract inside a column that remains
    # part of the current ORM/schema contract before dropping the retired
    # physical column.  JSONB handles both object and scalar JSON values.
    op.execute(
        sa.text(
            f"""
            UPDATE {TABLE_NAME}
            SET origin_metadata = (
                COALESCE(origin_metadata::jsonb, '{{}}'::jsonb)
                || jsonb_build_object('legacy_relation_spec', relation_spec::jsonb)
            )::json
            WHERE relation_spec IS NOT NULL
            """
        )
    )
    op.drop_column(TABLE_NAME, LEGACY_COLUMN)
    if _table_exists(LEGACY_TOMBSTONE_TABLE):
        # The current application has no reader/model for this historical
        # audit table and strict schema inspection rejects unmanaged public
        # tables.  The deploy workflow creates a dedicated pg_dump before this
        # migration in addition to the full database backup.
        op.drop_table(LEGACY_TOMBSTONE_TABLE)


def downgrade() -> None:
    columns = _columns()
    if LEGACY_COLUMN not in columns:
        op.add_column(TABLE_NAME, sa.Column(LEGACY_COLUMN, sa.JSON(), nullable=True))
        op.execute(
            sa.text(
                f"""
                UPDATE {TABLE_NAME}
                SET relation_spec = (origin_metadata::jsonb -> 'legacy_relation_spec')::json
                WHERE origin_metadata IS NOT NULL
                  AND origin_metadata::jsonb ? 'legacy_relation_spec'
                """
            )
        )
        op.execute(
            sa.text(
                f"""
                UPDATE {TABLE_NAME}
                SET origin_metadata = (origin_metadata::jsonb - 'legacy_relation_spec')::json
                WHERE origin_metadata IS NOT NULL
                  AND origin_metadata::jsonb ? 'legacy_relation_spec'
                """
            )
        )

    if not _table_exists(LEGACY_TOMBSTONE_TABLE):
        op.create_table(
            LEGACY_TOMBSTONE_TABLE,
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("project_id", sa.Integer(), nullable=False),
            sa.Column("ontology_id", sa.Integer(), nullable=False),
            sa.Column("canonical_identity", sa.String(length=500), nullable=False),
            sa.Column("relationship_key", sa.String(length=200), nullable=False),
            sa.Column("deleted_reason", sa.Text(), nullable=True),
            sa.Column("evidence_refs", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "ontology_id",
                "canonical_identity",
                name="uq_ontology_relationship_tombstone_identity",
            ),
        )
        op.create_index(
            "idx_ontology_relationship_tombstones_project",
            LEGACY_TOMBSTONE_TABLE,
            ["project_id", "ontology_id"],
        )
