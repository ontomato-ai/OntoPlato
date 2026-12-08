"""Candidate object actions/functions derived from business flows."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260833_knowledge_object_actions"
down_revision = "20260832_knowledge_flow_participants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_object_actions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("object_id", sa.Integer(), sa.ForeignKey("knowledge_objects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False, server_default=sa.text("'function'::character varying")),
        sa.Column("definition", sa.Text(), nullable=True),
        sa.Column("source_summary", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default=sa.text("'0'::double precision")),
    )
    op.create_index(
        "idx_knowledge_object_actions_object",
        "knowledge_object_actions",
        ["object_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_knowledge_object_actions_object", table_name="knowledge_object_actions")
    op.drop_table("knowledge_object_actions")
