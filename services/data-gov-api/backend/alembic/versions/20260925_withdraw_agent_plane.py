"""撤回 Agent 平面（用户 2026-09-25 决定）：删掉专家表与相关会话列。

**为什么用新迁移而不是删旧迁移文件**：迁移是已应用的历史（本机栈库与测试库都已升到
`20260925_conversation_sandbox`），删文件会让这些库的 `alembic_version` 指向不存在的 revision。
所以保留历史、用本迁移把结构撤回：

- 删表 `ai_agent_versions` / `ai_agents`（用户自建专家平面整体撤回）；
- 删列 `conversation_sessions.agent_key`（会话绑定专家）/ `is_sandbox` / `agent_snapshot_override`
  （试运行沙盒挂在专家端点上，一并撤回）；会话历史数据本身不受影响。

保留的是**提示词分层**：`core.md`（基座）+ `domains/ontology_modeling.md`（领域包），
改由 `ContextAssembly.resolve_domain_prompt_key` 按**本次任务的 Skill / 入口**选择。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260925_withdraw_agent_plane"
down_revision = "20260925_conversation_sandbox"
branch_labels = None
depends_on = None


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _columns(bind, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if "ai_agent_versions" in tables:
        op.drop_table("ai_agent_versions")
    if "ai_agents" in tables:
        op.drop_table("ai_agents")
    if "conversation_sessions" in tables:
        existing = _columns(bind, "conversation_sessions")
        for column, index in (
            ("agent_snapshot_override", None),
            ("is_sandbox", "ix_conversation_sessions_is_sandbox"),
            ("agent_key", "ix_conversation_sessions_agent_key"),
        ):
            if column not in existing:
                continue
            if index:
                try:
                    op.drop_index(index, table_name="conversation_sessions")
                except Exception:  # noqa: BLE001 - 索引名在不同库上可能有差异
                    pass
            op.drop_column("conversation_sessions", column)


def downgrade() -> None:
    """可逆：把列加回来（表不重建——用户自建专家平面已撤回，不再需要）。"""

    bind = op.get_bind()
    if "conversation_sessions" not in _tables(bind):
        return
    existing = _columns(bind, "conversation_sessions")
    if "agent_key" not in existing:
        op.add_column(
            "conversation_sessions", sa.Column("agent_key", sa.String(length=64), nullable=True)
        )
        op.create_index("ix_conversation_sessions_agent_key", "conversation_sessions", ["agent_key"])
    if "is_sandbox" not in existing:
        op.add_column(
            "conversation_sessions",
            sa.Column("is_sandbox", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_index("ix_conversation_sessions_is_sandbox", "conversation_sessions", ["is_sandbox"])
    if "agent_snapshot_override" not in existing:
        op.add_column(
            "conversation_sessions", sa.Column("agent_snapshot_override", sa.JSON(), nullable=True)
        )
