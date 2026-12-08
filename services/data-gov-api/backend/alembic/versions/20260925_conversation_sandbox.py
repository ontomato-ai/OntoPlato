"""试运行沙盒会话（方案 §11.3「可真实对话一轮，默认不落库」）。

- `is_sandbox`：沙盒会话不出现在常规会话列表里，跑完即丢；
- `agent_snapshot_override`：沙盒按**编辑器当前草稿**（或指定历史版本）的装配运行，
  而不是已发布版本——否则"改完还没发布"试不出来。

两列都可空/带默认值，历史会话行为不变（零回退）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260925_conversation_sandbox"
down_revision = "20260925_agent_skill_keys_nullable"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "conversation_sessions" not in sa.inspect(bind).get_table_names():
        return
    existing = _columns(bind, "conversation_sessions")
    if "is_sandbox" not in existing:
        op.add_column(
            "conversation_sessions",
            sa.Column("is_sandbox", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_index(
            "ix_conversation_sessions_is_sandbox",
            "conversation_sessions",
            ["is_sandbox"],
        )
    if "agent_snapshot_override" not in existing:
        op.add_column(
            "conversation_sessions",
            sa.Column("agent_snapshot_override", sa.JSON(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "conversation_sessions" not in sa.inspect(bind).get_table_names():
        return
    existing = _columns(bind, "conversation_sessions")
    if "agent_snapshot_override" in existing:
        op.drop_column("conversation_sessions", "agent_snapshot_override")
    if "is_sandbox" in existing:
        op.drop_index("ix_conversation_sessions_is_sandbox", table_name="conversation_sessions")
        op.drop_column("conversation_sessions", "is_sandbox")
