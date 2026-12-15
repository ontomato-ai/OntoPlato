"""Add is_favorite column to project_members

Revision ID: 20260530_project_member_favorite
Create Date: 2026-05-30
"""

from alembic import op
import sqlalchemy as sa


revision = "20260530_project_member_favorite"
down_revision = "20260529_pub_logs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "project_members",
        sa.Column("is_favorite", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade():
    op.drop_column("project_members", "is_favorite")
