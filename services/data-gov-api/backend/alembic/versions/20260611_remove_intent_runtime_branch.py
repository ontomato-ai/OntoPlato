"""Remove legacy intent routing runtime artifacts.

Revision ID: 20260611_remove_intent_runtime_branch
Revises: 20260611_runtime_tool_keys
Create Date: 2026-06-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260611_remove_intent_runtime_branch"
down_revision = "20260611_runtime_tool_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("intent_snapshots")
    op.drop_column("conversation_sessions", "last_intent_type")
    op.drop_column("execution_context_snapshots", "intent_snapshot_id")
    op.drop_column("module_execution_records", "route_type")


def downgrade() -> None:
    op.add_column("module_execution_records", sa.Column("route_type", sa.String(length=32), nullable=True))
    op.add_column("execution_context_snapshots", sa.Column("intent_snapshot_id", sa.String(length=100), nullable=True))
    op.create_index(
        "ix_execution_context_snapshots_intent_snapshot_id",
        "execution_context_snapshots",
        ["intent_snapshot_id"],
    )
    op.add_column("conversation_sessions", sa.Column("last_intent_type", sa.String(length=100), nullable=True))
    op.create_index("ix_conversation_sessions_last_intent_type", "conversation_sessions", ["last_intent_type"])
    op.create_table(
        "intent_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("intent_snapshot_id", sa.String(length=100), nullable=False),
        sa.Column("conversation_pk_id", sa.Integer(), nullable=False),
        sa.Column("message_pk_id", sa.Integer(), nullable=False),
        sa.Column("intent_type", sa.String(length=100), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("requires_execution", sa.Boolean(), nullable=False),
        sa.Column("requires_skill", sa.Boolean(), nullable=False),
        sa.Column("requires_tool", sa.Boolean(), nullable=False),
        sa.Column("requires_human_confirmation", sa.Boolean(), nullable=False),
        sa.Column("target_stage", sa.String(length=100), nullable=True),
        sa.Column("target_entities", sa.JSON(), nullable=True),
        sa.Column("decision_summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["conversation_pk_id"], ["conversation_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_pk_id"], ["conversation_messages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_intent_snapshots_intent_snapshot_id", "intent_snapshots", ["intent_snapshot_id"], unique=True)
    op.create_index("idx_intent_snapshots_conv_status", "intent_snapshots", ["conversation_pk_id", "status"])
    op.create_index("idx_intent_snapshots_message", "intent_snapshots", ["message_pk_id"])
