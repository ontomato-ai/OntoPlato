"""Fix: file_type VARCHAR(50) → VARCHAR(255) — 修复 xlsx 等长 MIME 类型写入报错

value too long for type character varying(50):
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' (71 chars)

Revision ID: 20260528_fix_file_type_length
Create Date: 2026-05-28
"""

from alembic import op

revision = "20260528_fix_file_type_length"
down_revision = "20260529_p0_3_core_tables"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE files ALTER COLUMN file_type TYPE VARCHAR(255)")


def downgrade():
    op.execute("ALTER TABLE files ALTER COLUMN file_type TYPE VARCHAR(50)")
