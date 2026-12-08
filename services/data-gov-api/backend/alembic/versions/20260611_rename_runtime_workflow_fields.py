"""Rename AI runtime workflow columns to runtime columns.

Revision ID: 20260611_rename_runtime_workflow_fields
Revises: 20260611_remove_intent_runtime_branch
Create Date: 2026-06-11
"""

from alembic import op


revision = "20260611_rename_runtime_workflow_fields"
down_revision = "20260611_remove_intent_runtime_branch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("idx_execution_context_workflow", table_name="execution_context_snapshots")
    op.alter_column("execution_context_snapshots", "workflow_id", new_column_name="runtime_id")
    op.alter_column("execution_context_snapshots", "workflow_type", new_column_name="runtime_type")
    op.create_index(
        "idx_execution_context_runtime",
        "execution_context_snapshots",
        ["runtime_id", "runtime_type"],
        unique=False,
    )

    op.alter_column("module_execution_records", "workflow_type", new_column_name="runtime_type")


def downgrade() -> None:
    op.alter_column("module_execution_records", "runtime_type", new_column_name="workflow_type")

    op.drop_index("idx_execution_context_runtime", table_name="execution_context_snapshots")
    op.alter_column("execution_context_snapshots", "runtime_type", new_column_name="workflow_type")
    op.alter_column("execution_context_snapshots", "runtime_id", new_column_name="workflow_id")
    op.create_index(
        "idx_execution_context_workflow",
        "execution_context_snapshots",
        ["workflow_id", "workflow_type"],
        unique=False,
    )
