"""Update SchemaChange status model and add new columns

Revision ID: 20260530_schema_change_status
Create Date: 2026-05-30

Changes:
- Add acknowledged_at, acknowledged_by_name, resolved_at columns
- Update default status from 'pending' to 'detected'
"""

from alembic import op
import sqlalchemy as sa


revision = "20260530_schema_change_status"
down_revision = "20260530_project_member_favorite"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "schema_changes",
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "schema_changes",
        sa.Column("acknowledged_by_name", sa.String(200), nullable=True),
    )
    op.add_column(
        "schema_changes",
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
    )
    # Migrate existing data: 'rejected' → 'detected' (rejected is obsolete)
    op.execute(
        sa.text(
            "UPDATE schema_changes SET status = 'detected' WHERE status = 'pending'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE schema_changes SET status = 'resolved' WHERE status = 'completed'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE schema_changes SET resolved_at = processed_at WHERE status = 'resolved'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE schema_changes SET status = 'detected' WHERE status IN ('rejected', 'processing')"
        )
    )


def downgrade():
    op.drop_column("schema_changes", "resolved_at")
    op.drop_column("schema_changes", "acknowledged_by_name")
    op.drop_column("schema_changes", "acknowledged_at")
    # Revert data migration
    op.execute(
        sa.text(
            "UPDATE schema_changes SET status = 'pending' WHERE status = 'detected'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE schema_changes SET status = 'completed' WHERE status = 'resolved'"
        )
    )
