"""Add conversation_timeline_events table

Revision ID: 20260601_timeline_events
Create Date: 2026-06-01

Changes:
- Add conversation_timeline_events table for structured TimelineItem storage
- Replace compressed TraceEvent storage with full structured event data
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260601_timeline_events"
down_revision = "20260601_file_deleted_at"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "conversation_timeline_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("conversation_id", sa.String(length=100), nullable=False),
        sa.Column("message_id", sa.String(length=100), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=120), nullable=False),
        sa.Column("event_data", sa.JSON(), nullable=False),
        sa.Column("visibility", sa.String(length=20), nullable=False, server_default="user_safe"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.PrimaryKeyConstraint("id"),
    )

    # 创建索引
    op.create_index(
        "idx_timeline_events_conv_seq",
        "conversation_timeline_events",
        ["conversation_id", "sequence"],
    )
    op.create_index(
        "idx_timeline_events_msg_seq",
        "conversation_timeline_events",
        ["message_id", "sequence"],
    )
    op.create_index(
        "idx_timeline_events_type",
        "conversation_timeline_events",
        ["event_type"],
    )
    op.create_index(
        "conversation_timeline_events_conversation_id_idx",
        "conversation_timeline_events",
        ["conversation_id"],
    )
    op.create_index(
        "conversation_timeline_events_message_id_idx",
        "conversation_timeline_events",
        ["message_id"],
    )
    op.create_index(
        "conversation_timeline_events_visibility_idx",
        "conversation_timeline_events",
        ["visibility"],
    )


def downgrade():
    op.drop_index("conversation_timeline_events_visibility_idx", table_name="conversation_timeline_events")
    op.drop_index("conversation_timeline_events_message_id_idx", table_name="conversation_timeline_events")
    op.drop_index("conversation_timeline_events_conversation_id_idx", table_name="conversation_timeline_events")
    op.drop_index("idx_timeline_events_type", table_name="conversation_timeline_events")
    op.drop_index("idx_timeline_events_msg_seq", table_name="conversation_timeline_events")
    op.drop_index("idx_timeline_events_conv_seq", table_name="conversation_timeline_events")
    op.drop_table("conversation_timeline_events")
