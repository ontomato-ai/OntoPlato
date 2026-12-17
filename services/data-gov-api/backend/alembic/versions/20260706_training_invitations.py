"""add training invitations

Revision ID: 20260706_training_invitations
Revises: 20260627_knowledge_canonical_entities
Create Date: 2026-07-06 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260706_training_invitations"
down_revision = "20260627_knowledge_canonical_entities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("source_type", sa.String(length=50), nullable=False, server_default="manual"))
    op.add_column("users", sa.Column("source_ref", sa.String(length=200), nullable=True))
    op.create_table(
        "training_invitations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("token_value", sa.String(length=255), nullable=True),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("default_role_code", sa.String(length=50), nullable=False, server_default="platform_user"),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default="50"),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_training_invitations_token_hash"),
    )
    op.create_index("ix_training_invitations_token_hash", "training_invitations", ["token_hash"])
    op.create_index("ix_training_invitations_department_id", "training_invitations", ["department_id"])
    op.create_index("ix_training_invitations_created_by", "training_invitations", ["created_by"])
    op.create_index("ix_training_invitations_is_active", "training_invitations", ["is_active"])
    op.create_index("idx_training_invitation_active", "training_invitations", ["is_active", "expires_at"])


def downgrade() -> None:
    op.drop_index("idx_training_invitation_active", table_name="training_invitations")
    op.drop_index("ix_training_invitations_is_active", table_name="training_invitations")
    op.drop_index("ix_training_invitations_created_by", table_name="training_invitations")
    op.drop_index("ix_training_invitations_department_id", table_name="training_invitations")
    op.drop_index("ix_training_invitations_token_hash", table_name="training_invitations")
    op.drop_table("training_invitations")
    op.drop_column("users", "source_ref")
    op.drop_column("users", "source_type")
