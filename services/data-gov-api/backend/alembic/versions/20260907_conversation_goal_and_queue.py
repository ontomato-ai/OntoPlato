"""Add conversation goal and queue tables for human-in-the-loop modeling."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260907_conversation_goal_and_queue"
down_revision = "20260904_seed_all_rbac_permissions"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _json_default(value: str) -> sa.TextClause:
    return sa.text(f"'{value}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "conversation_goals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("goal_id", sa.String(100), nullable=False),
        sa.Column(
            "conversation_id",
            sa.String(100),
            sa.ForeignKey("conversation_sessions.conversation_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("phase", sa.String(30), nullable=False, server_default="active"),
        sa.Column("blocked_reason", sa.Text(), nullable=True),
        sa.Column("max_goal_rounds", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("rounds_started", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_conversation_goals_goal_id", "conversation_goals", ["goal_id"], unique=True)
    op.create_index("ix_conversation_goals_conversation_id", "conversation_goals", ["conversation_id"], unique=True)
    op.create_index("ix_conversation_goals_phase", "conversation_goals", ["phase"])

    op.create_table(
        "conversation_queue_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("queue_item_id", sa.String(100), nullable=False),
        sa.Column(
            "conversation_id",
            sa.String(100),
            sa.ForeignKey("conversation_sessions.conversation_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("attachments", JSONB, nullable=False, server_default=_json_default("[]")),
        sa.Column("execution_context", JSONB, nullable=True),
        sa.Column("placement", sa.String(20), nullable=False, server_default="queued"),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_conversation_queue_items_queue_item_id", "conversation_queue_items", ["queue_item_id"], unique=True)
    op.create_index("ix_conversation_queue_items_conversation_id", "conversation_queue_items", ["conversation_id"])
    op.create_index("ix_conversation_queue_items_placement", "conversation_queue_items", ["placement"])


def downgrade() -> None:
    op.drop_table("conversation_queue_items")
    op.drop_table("conversation_goals")
