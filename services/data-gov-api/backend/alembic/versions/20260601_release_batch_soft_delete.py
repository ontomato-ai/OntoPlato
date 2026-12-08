"""Add deleted_at column to release_batches for soft delete

Revision ID: 20260601_release_batch_soft_delete
Create Date: 2026-06-01

Changes:
- Add deleted_at column (nullable DateTime with index) to release_batches
"""

from alembic import op
import sqlalchemy as sa


revision = "20260601_batch_soft_del"
down_revision = "20260530_schema_change_status"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "release_batches",
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "idx_release_batches_deleted_at",
        "release_batches",
        ["deleted_at"],
    )


def downgrade():
    op.drop_index("idx_release_batches_deleted_at", table_name="release_batches")
    op.drop_column("release_batches", "deleted_at")
