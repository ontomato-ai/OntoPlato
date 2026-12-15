"""会话绑定 Agent 平面专家（`conversation_sessions.agent_key`）。

方案落点：`docs/ai-harness-redesign/2026-09-19-多Agent与用户自建专家及SkillHub完整方案.md`
§6.1（Agent 是一等配置对象）/ §14.0 P0 ④（会话绑定），以及 §13.3「不破坏的既有不变量」。

- 列含义：该会话绑定的专家键（`builtin:ontology-modeling` / `builtin:general-office`，
  后续扩展为用户自建 agent 键）。**历史会话为 NULL = 未绑定**，运行时回落默认线
  （本体建模），行为与现状完全一致——这是"零功能回退"的落点，不要给历史行回填默认值。
- 为什么不改 `profile_key`：`profile_key` 参与 `checkpoint_ns`（`{profile_key}:harness_unified_v2`），
  换掉它会让所有历史会话的 checkpoint 命名空间变化、续接断链。
- P1 引入 `ai_agents` 表后，本列继续作为"会话 → 专家"的绑定引用/快照，不需要重命名。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260925_conversation_agent_key"
down_revision = "20260921_external_smartqa_domains"
branch_labels = None
depends_on = None

_TABLE = "conversation_sessions"
_COLUMN = "agent_key"
_INDEX = "ix_conversation_sessions_agent_key"


def _has_column(bind, table: str, column: str) -> bool:
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return any(item.get("name") == column for item in inspector.get_columns(table))


def _has_index(bind, table: str, index: str) -> bool:
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return any(item.get("name") == index for item in inspector.get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_column(bind, _TABLE, _COLUMN):
        op.add_column(
            _TABLE,
            sa.Column(_COLUMN, sa.String(length=64), nullable=True),
        )
    if not _has_index(bind, _TABLE, _INDEX):
        op.create_index(_INDEX, _TABLE, [_COLUMN])


def downgrade() -> None:
    bind = op.get_bind()
    if _has_index(bind, _TABLE, _INDEX):
        op.drop_index(_INDEX, table_name=_TABLE)
    if _has_column(bind, _TABLE, _COLUMN):
        op.drop_column(_TABLE, _COLUMN)
