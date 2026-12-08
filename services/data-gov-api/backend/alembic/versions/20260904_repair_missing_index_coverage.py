"""Repair index coverage drift between models and migrations.

The source-change / CDC / quality-execution models gained ``index=True``
single-column indexes and one unique partial index (``idx_dr_ds_table_key``)
after their original table migrations were written, but no migration created
them.  A fresh database gets them via ``Base.metadata.create_all``, while an
upgraded database only runs the Alembic graph, so ``assert_database_schema_current``
reports them as missing index coverage.  Create them here so the upgrade path
reaches the same physical contract as a fresh baseline.

Revision ID: 20260904_repair_missing_index_coverage
Revises: 20260839_relationship_recognition_runs
Create Date: 2026-09-04
"""

import sqlalchemy as sa
from alembic import op

revision = "20260904_repair_missing_index_coverage"
down_revision = "20260839_relationship_recognition_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 幂等化（2026-09-04 修复）：这些索引在模型里声明为 index=True，很多存量库
    # 建表时（Base.metadata.create_all 或原迁移）已经带上同名索引；直接 CREATE INDEX
    # 会报 DuplicateTable。统一用 IF NOT EXISTS，避免升级存量库时卡在已存在的索引上。
    # Single-column indexes declared via ``index=True`` in the models.
    op.create_index(
        "ix_api_source_onboarding_drafts_expires_at",
        "api_source_onboarding_drafts",
        ["expires_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_cdc_events_processing_status",
        "cdc_events",
        ["processing_status"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_cdc_events_origin",
        "cdc_events",
        ["origin"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_datasource_rows_row_state",
        "datasource_rows",
        ["row_state"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_quality_check_runs_status",
        "quality_check_runs",
        ["status"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_quality_runs_status",
        "quality_runs",
        ["status"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_quality_runs_created_at",
        "quality_runs",
        ["created_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_schema_changes_snapshot_before_id",
        "schema_changes",
        ["snapshot_before_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_schema_changes_snapshot_after_id",
        "schema_changes",
        ["snapshot_after_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_schema_snapshots_resource_ref",
        "schema_snapshots",
        ["resource_ref"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_schema_snapshots_parent_snapshot_id",
        "schema_snapshots",
        ["parent_snapshot_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_source_data_change_batches_datasource_id",
        "source_data_change_batches",
        ["datasource_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_source_data_change_batches_project_id",
        "source_data_change_batches",
        ["project_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_source_data_change_batches_created_at",
        "source_data_change_batches",
        ["created_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_source_data_revisions_datasource_id",
        "source_data_revisions",
        ["datasource_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_source_data_revisions_project_id",
        "source_data_revisions",
        ["project_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_source_data_revisions_created_at",
        "source_data_revisions",
        ["created_at"],
        if_not_exists=True,
    )
    # Unique partial index for the active-row business key of datasource_rows.
    op.create_index(
        "idx_dr_ds_table_key",
        "datasource_rows",
        ["datasource_id", "table_name", "row_key"],
        unique=True,
        postgresql_where=sa.text("row_state <> 'deleted'"),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("idx_dr_ds_table_key", table_name="datasource_rows")
    op.drop_index(
        "ix_source_data_revisions_created_at",
        table_name="source_data_revisions",
    )
    op.drop_index(
        "ix_source_data_revisions_project_id",
        table_name="source_data_revisions",
    )
    op.drop_index(
        "ix_source_data_revisions_datasource_id",
        table_name="source_data_revisions",
    )
    op.drop_index(
        "ix_source_data_change_batches_created_at",
        table_name="source_data_change_batches",
    )
    op.drop_index(
        "ix_source_data_change_batches_project_id",
        table_name="source_data_change_batches",
    )
    op.drop_index(
        "ix_source_data_change_batches_datasource_id",
        table_name="source_data_change_batches",
    )
    op.drop_index(
        "ix_schema_snapshots_parent_snapshot_id",
        table_name="schema_snapshots",
    )
    op.drop_index(
        "ix_schema_snapshots_resource_ref",
        table_name="schema_snapshots",
    )
    op.drop_index(
        "ix_schema_changes_snapshot_after_id",
        table_name="schema_changes",
    )
    op.drop_index(
        "ix_schema_changes_snapshot_before_id",
        table_name="schema_changes",
    )
    op.drop_index("ix_quality_runs_created_at", table_name="quality_runs")
    op.drop_index("ix_quality_runs_status", table_name="quality_runs")
    op.drop_index("ix_quality_check_runs_status", table_name="quality_check_runs")
    op.drop_index("ix_datasource_rows_row_state", table_name="datasource_rows")
    op.drop_index("ix_cdc_events_origin", table_name="cdc_events")
    op.drop_index("ix_cdc_events_processing_status", table_name="cdc_events")
    op.drop_index(
        "ix_api_source_onboarding_drafts_expires_at",
        table_name="api_source_onboarding_drafts",
    )
