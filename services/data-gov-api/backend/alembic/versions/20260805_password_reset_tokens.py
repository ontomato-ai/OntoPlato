"""Add single-use password reset tokens.

Revision ID: 20260805_password_reset_tokens
Revises: 20260804_mapping_rule_no_draft_default
"""

from alembic import op
import sqlalchemy as sa


revision = "20260805_password_reset_tokens"
down_revision = "20260804_mapping_rule_no_draft_default"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "idx_password_reset_user_created",
        "password_reset_tokens",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_password_reset_expires",
        "password_reset_tokens",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_password_reset_expires", table_name="password_reset_tokens")
    op.drop_index("idx_password_reset_user_created", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")

