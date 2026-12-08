"""enforce project and datasource timestamp integrity

Revision ID: 20260723_project_timestamp_integrity
Revises: 20260722_reference_facts_only
Create Date: 2026-07-23 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260723_project_timestamp_integrity"
down_revision = "20260722_reference_facts_only"
branch_labels = None
depends_on = None


def _backfill_and_require_timestamps(table_name: str) -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE {table_name}
            SET created_at = COALESCE(created_at, updated_at, CURRENT_TIMESTAMP),
                updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
            WHERE created_at IS NULL OR updated_at IS NULL
            """
        )
    )
    for column_name in ("created_at", "updated_at"):
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.DateTime(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        )


def upgrade() -> None:
    _backfill_and_require_timestamps("projects")
    _backfill_and_require_timestamps("data_sources")


def downgrade() -> None:
    for table_name in ("data_sources", "projects"):
        for column_name in ("updated_at", "created_at"):
            op.alter_column(
                table_name,
                column_name,
                existing_type=sa.DateTime(),
                nullable=True,
                server_default=None,
            )
