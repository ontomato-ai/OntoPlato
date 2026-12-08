"""Store isolated project compatibility runs.

Revision ID: 20261201_project_compatibility
Revises: 20261129_relation_identity
"""
from alembic import op
import sqlalchemy as sa

revision = "20261201_project_compatibility"
down_revision = "20261129_relation_identity"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "project_compatibility_runs",
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("contract", sa.String(160), primary_key=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("result", sa.JSON()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_project_compatibility_queue", "project_compatibility_runs", ["contract", "status", "priority", "updated_at"])


def downgrade():
    op.drop_table("project_compatibility_runs")
