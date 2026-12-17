"""`ai_agents.skill_keys` 放开为空：与 `tool_keys` 一样，NULL = 全量。

同一个坑的第二处：内置本体线的 `AgentProfile.skill_keys` 是 `None`（= 目录全量），
若镜像/回滚时用 `list(... or [])` 落成 `[]`，fork 或回滚后该专家会变成"不声明任何技能"。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260925_agent_skill_keys_nullable"
down_revision = "20260925_agent_scope_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "ai_agents" not in sa.inspect(bind).get_table_names():
        return
    columns = {column["name"]: column for column in sa.inspect(bind).get_columns("ai_agents")}
    skill_keys = columns.get("skill_keys")
    if skill_keys is not None and not skill_keys.get("nullable", True):
        op.alter_column("ai_agents", "skill_keys", existing_type=sa.JSON(), nullable=True)


def downgrade() -> None:
    bind = op.get_bind()
    if "ai_agents" not in sa.inspect(bind).get_table_names():
        return
    columns = {column["name"]: column for column in sa.inspect(bind).get_columns("ai_agents")}
    if "skill_keys" in columns:
        op.alter_column(
            "ai_agents",
            "skill_keys",
            existing_type=sa.JSON(),
            nullable=False,
            postgresql_using="COALESCE(skill_keys, '[]'::json)",
        )
