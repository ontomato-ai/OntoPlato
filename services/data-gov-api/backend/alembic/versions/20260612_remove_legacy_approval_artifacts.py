"""Remove legacy approval artifacts.

Revision ID: 20260612_remove_legacy_approval
Revises: 20260612_structured_ontology_fact_source
Create Date: 2026-06-12
"""

from alembic import context, op
import sqlalchemy as sa


revision = "20260612_remove_legacy_approval"
down_revision = "20260612_structured_ontology_fact_source"
branch_labels = None
depends_on = None


def _has_table(inspector, table_name: str) -> bool:
    return table_name in inspector.get_table_names()


def _has_column(inspector, table_name: str, column_name: str) -> bool:
    if not _has_table(inspector, table_name):
        return False
    return any(column["name"] == column_name for column in inspector.get_columns(table_name))


def _drop_column_if_exists(inspector, table_name: str, column_name: str) -> None:
    if _has_column(inspector, table_name, column_name):
        op.drop_column(table_name, column_name)


def _drop_table_if_exists(inspector, table_name: str) -> None:
    if _has_table(inspector, table_name):
        op.drop_table(table_name)


def upgrade() -> None:
    if context.is_offline_mode():
        for column_name in ("approval_status", "approval_request_id", "required_approval"):
            op.execute(f"ALTER TABLE IF EXISTS release_batches DROP COLUMN IF EXISTS {column_name};")
        op.execute("ALTER TABLE IF EXISTS authorization_envelopes DROP COLUMN IF EXISTS approval_thresholds;")
        op.execute("ALTER TABLE IF EXISTS module_execution_records DROP COLUMN IF EXISTS requires_approval;")
        op.execute("DROP TABLE IF EXISTS approval_requests;")
        op.execute("DROP TABLE IF EXISTS approval_rules;")
        return

    bind = op.get_bind()
    inspector = sa.inspect(bind)

    for column_name in ("approval_status", "approval_request_id", "required_approval"):
        _drop_column_if_exists(inspector, "release_batches", column_name)

    _drop_column_if_exists(inspector, "authorization_envelopes", "approval_thresholds")
    _drop_column_if_exists(inspector, "module_execution_records", "requires_approval")

    _drop_table_if_exists(inspector, "approval_requests")
    _drop_table_if_exists(inspector, "approval_rules")


def downgrade() -> None:
    pass
