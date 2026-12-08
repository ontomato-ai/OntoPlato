"""Add embedding column to conversation_messages for semantic cross-session search."""

import sqlalchemy as sa
from alembic import op

revision = "20260912_conversation_message_embedding"
down_revision = "20260910_entity_name_uniqueness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column("embedding", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversation_messages", "embedding")
