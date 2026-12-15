"""reconcile the public schema with the current ORM contract

Revision ID: 20260724_schema_reconcile
Revises: 20260724_unique_mapping_key
Create Date: 2026-07-24 14:30:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260724_schema_reconcile"
down_revision = "20260724_unique_mapping_key"
branch_labels = None
depends_on = None


_RETIRED_COLUMNS = {
    "authorization_envelopes": ("allowed_tool_keys", "approval_thresholds"),
    "conversation_messages": ("token_usage",),
    "conversation_sessions": ("last_intent_type",),
    "execution_context_snapshots": ("intent_snapshot_id",),
    "knowledge_flows": ("status", "archive_note", "archive_reason", "archived_at", "archived_by"),
    "knowledge_object_attributes": ("status",),
    "knowledge_objects": ("status", "archive_note", "archive_reason", "archived_at", "archived_by"),
    "knowledge_relations": ("status", "archive_note", "archive_reason", "archived_at", "archived_by"),
    "knowledge_rules": ("status", "archive_note", "archive_reason", "archived_at", "archived_by"),
    "knowledge_terms": ("status", "archive_note", "archive_reason", "archived_at", "archived_by"),
    "module_execution_records": ("requires_approval", "route_type"),
    "project_members": ("role",),
    "users": ("role",),
}

_RETIRED_TABLES = (
    "data_scope_bindings",
    "data_policies",
    "masking_rules",
    "approval_requests",
    "approval_rules",
    "knowledge_archive_records",
    "knowledge_review_items",
    "license_activation_logs",
    "license_records",
    "system_versions",
    "upgrade_tasks",
    "vector_store",
    "workspace_execution_tasks",
)

_RETIRED_INDEXES = (
    "idx_execution_context_workflow",
    "ix_execution_context_snapshots_workflow_id",
    "ix_execution_context_snapshots_workflow_type",
    "ix_module_execution_records_workflow_type",
)

_REQUIRED_INDEXES = (
    ("ix_conversation_sessions_last_execution_status", "conversation_sessions", ("last_execution_status",)),
    ("ix_conversation_sessions_is_favorite", "conversation_sessions", ("is_favorite",)),
    ("ix_conversation_sessions_is_pinned", "conversation_sessions", ("is_pinned",)),
    ("ix_datasource_rows_datasource_id", "datasource_rows", ("datasource_id",)),
    ("ix_execution_context_snapshots_runtime_id", "execution_context_snapshots", ("runtime_id",)),
    ("ix_execution_context_snapshots_runtime_type", "execution_context_snapshots", ("runtime_type",)),
    ("idx_files_created", "files", ("created_at",)),
    ("ix_module_execution_records_runtime_type", "module_execution_records", ("runtime_type",)),
    ("idx_validation_reports_ontology", "ontology_validation_reports", ("ontology_id",)),
    ("idx_ontology_versions_ontology", "ontology_versions", ("ontology_id",)),
)


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return any(
        column["name"] == column_name
        for column in _inspector().get_columns(table_name)
    )


def _has_index(index_name: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM pg_indexes "
                "WHERE schemaname=current_schema() AND indexname=:index_name"
            ),
            {"index_name": index_name},
        ).scalar_one_or_none()
    )


def _set_not_null(table_name: str, column_name: str, fill_sql: str | None = None) -> None:
    if not _has_column(table_name, column_name):
        return
    if fill_sql is not None:
        op.execute(
            sa.text(
                f'UPDATE "{table_name}" SET "{column_name}"={fill_sql} '
                f'WHERE "{column_name}" IS NULL'
            )
        )
    op.alter_column(table_name, column_name, nullable=False)


def upgrade() -> None:
    for table_name, column_names in _RETIRED_COLUMNS.items():
        for column_name in column_names:
            if _has_column(table_name, column_name):
                op.drop_column(table_name, column_name)

    for index_name in _RETIRED_INDEXES:
        if _has_index(index_name):
            op.drop_index(index_name)

    _set_not_null("conversation_sessions", "is_pinned", "false")
    _set_not_null("conversation_sessions", "is_favorite", "false")
    _set_not_null("file_access_logs", "file_id")
    _set_not_null("files", "is_active", "true")
    _set_not_null("files", "version", "1")
    _set_not_null("ontology_decisions", "reasoning", "''")
    _set_not_null("ontology_validation_reports", "principle_results", "'[]'")
    _set_not_null("ontology_validation_reports", "quality_level", "'D'")
    _set_not_null("release_batches", "trigger_context", "'{}'")

    for index_name, table_name, column_names in _REQUIRED_INDEXES:
        if _has_table(table_name) and not _has_index(index_name):
            op.create_index(index_name, table_name, list(column_names))

    for table_name in _RETIRED_TABLES:
        if _has_table(table_name):
            op.drop_table(table_name)


def downgrade() -> None:
    raise RuntimeError("20260724_schema_reconcile is an irreversible cleanup migration")
