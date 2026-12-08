"""Add deleted_at column to files for recycle bin

Revision ID: 20260601_file_deleted_at
Create Date: 2026-06-01

Changes:
- Add deleted_at column (nullable DateTime with index) to files
"""

from alembic import op
import sqlalchemy as sa


revision = "20260601_file_deleted_at"
down_revision = "20260601_batch_soft_del"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "files",
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "idx_files_deleted_at",
        "files",
        ["deleted_at"],
    )


def downgrade():
    op.drop_index("idx_files_deleted_at", table_name="files")
    op.drop_column("files", "deleted_at")
