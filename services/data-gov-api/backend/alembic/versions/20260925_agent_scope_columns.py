"""专家 Agent 的工具声明字段补全（按"层 + 域"声明 + 显式白名单可为空）。

问题（真机暴露）：内置线的工具声明是**层/域口径**（`allowed_tool_layers` + 域黑名单，
`tool_keys=NULL`=全量），而 `ai_agents.tool_keys` 是不可空 JSON：从内置专家 fork 出来的
草稿把"全量"退化成了 `[]`（= 一个工具都不声明），试运行沙盒里 `effective=0 / trimmed=160`。

本迁移补齐声明字段并放开 `tool_keys`，让"fork 内置专家"能**原样保留**其声明语义：

- `tool_keys` 可空：NULL = 全量；非空 = 显式白名单（用户自建 agent 的常态）
- `allowed_tool_layers` / `extra_allowed_tool_keys` / `denied_tool_domain_prefixes` /
  `denied_tool_keys` / `denied_tool_key_patterns`：与 `AgentProfile` 同形
"""

from alembic import op
import sqlalchemy as sa


revision = "20260925_agent_scope_columns"
down_revision = "20260925_ai_agents"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "ai_agents" not in sa.inspect(bind).get_table_names():
        return
    existing = _columns(bind, "ai_agents")
    if "allowed_tool_layers" not in existing:
        op.add_column("ai_agents", sa.Column("allowed_tool_layers", sa.JSON(), nullable=True))
    for column in (
        "extra_allowed_tool_keys",
        "denied_tool_domain_prefixes",
        "denied_tool_keys",
        "denied_tool_key_patterns",
    ):
        if column not in existing:
            op.add_column(
                "ai_agents",
                sa.Column(column, sa.JSON(), nullable=False, server_default="[]"),
            )
    if "tool_keys" in existing:
        op.alter_column("ai_agents", "tool_keys", existing_type=sa.JSON(), nullable=True)


def downgrade() -> None:
    bind = op.get_bind()
    if "ai_agents" not in sa.inspect(bind).get_table_names():
        return
    existing = _columns(bind, "ai_agents")
    if "tool_keys" in existing:
        op.alter_column(
            "ai_agents",
            "tool_keys",
            existing_type=sa.JSON(),
            nullable=False,
            postgresql_using="COALESCE(tool_keys, '[]'::json)",
        )
    for column in (
        "allowed_tool_layers",
        "extra_allowed_tool_keys",
        "denied_tool_domain_prefixes",
        "denied_tool_keys",
        "denied_tool_key_patterns",
    ):
        if column in existing:
            op.drop_column("ai_agents", column)
