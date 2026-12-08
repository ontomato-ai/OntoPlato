"""专家 Agent 表（`ai_agents` / `ai_agent_versions`）。

方案落点：`docs/ai-harness-redesign/2026-09-19-多Agent与用户自建专家及SkillHub完整方案.md`
§6.1 / §6.2 / §14.0 P0 ④。

- 平台内置专家由**代码事实源**（`services/ai_runtime/agent_profiles.py`）幂等镜像进本表
  （`builtin_key` 非空、`visibility=builtin`、只读），这样 Agent 编辑器的读面与运行时的
  版本 hash 用的是同一份数据；内置线仍以代码为准，DB 只是镜像 + 版本快照。
- 用户自建 agent（P1）写同一张表，`builtin_key` 为空。
- `conversation_sessions.agent_key` 已由 `20260925_conversation_agent_key` 引入，
  这里不再改会话表。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260925_ai_agents"
down_revision = "20260925_conversation_agent_key"
branch_labels = None
depends_on = None


def _has_table(bind, table: str) -> bool:
    return table in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_table(bind, "ai_agents"):
        op.create_table(
            "ai_agents",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("agent_key", sa.String(length=64), nullable=False),
            sa.Column("slug", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("icon", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("category", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("greeting", sa.Text(), nullable=False, server_default=""),
            sa.Column("suggested_questions", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("persona", sa.Text(), nullable=False, server_default=""),
            sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
            sa.Column("domain_pack_key", sa.String(length=120), nullable=True),
            sa.Column("skill_keys", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("tool_keys", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("model_profile", sa.String(length=64), nullable=False, server_default="default"),
            sa.Column("temperature", sa.Float(), nullable=True),
            sa.Column("max_steps", sa.Integer(), nullable=False, server_default="12"),
            sa.Column("allow_subagents", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("subagent_keys", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("memory_scope", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("knowledge_scope", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("visibility", sa.String(length=16), nullable=False, server_default="private"),
            sa.Column("builtin_key", sa.String(length=64), nullable=True),
            sa.Column("owner_user_id", sa.Integer(), nullable=True),
            sa.Column("project_id", sa.Integer(), nullable=True),
            sa.Column("tenant_id", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
            sa.Column("published_version_id", sa.Integer(), nullable=True),
            sa.Column("created_by", sa.Integer(), nullable=True),
            sa.Column("updated_by", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("agent_key", name="uq_ai_agents_agent_key"),
        )
        op.create_index("ix_ai_agents_agent_key", "ai_agents", ["agent_key"])
        op.create_index("ix_ai_agents_slug", "ai_agents", ["slug"])
        op.create_index("ix_ai_agents_builtin_key", "ai_agents", ["builtin_key"])
        op.create_index("ix_ai_agents_visibility", "ai_agents", ["visibility"])
        op.create_index("ix_ai_agents_status", "ai_agents", ["status"])
        op.create_index("ix_ai_agents_owner_user_id", "ai_agents", ["owner_user_id"])
        op.create_index("ix_ai_agents_project_id", "ai_agents", ["project_id"])
        op.create_index("idx_ai_agents_visibility_status", "ai_agents", ["visibility", "status"])
        op.create_index("idx_ai_agents_owner_status", "ai_agents", ["owner_user_id", "status"])
        op.create_index("idx_ai_agents_project_status", "ai_agents", ["project_id", "status"])
    if not _has_table(bind, "ai_agent_versions"):
        op.create_table(
            "ai_agent_versions",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("agent_id", sa.Integer(), nullable=False),
            sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("snapshot", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("content_hash", sa.String(length=80), nullable=False),
            sa.Column("change_summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("prompt_revision", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("skill_revision", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("tool_revision", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="published"),
            sa.Column("published_at", sa.DateTime(), nullable=True),
            sa.Column("published_by", sa.Integer(), nullable=True),
            sa.Column("rollback_of_version_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(["agent_id"], ["ai_agents.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_ai_agent_versions_agent_id", "ai_agent_versions", ["agent_id"])
        op.create_index("ix_ai_agent_versions_content_hash", "ai_agent_versions", ["content_hash"])
        op.create_index("ix_ai_agent_versions_status", "ai_agent_versions", ["status"])
        op.create_index(
            "idx_ai_agent_versions_agent_version",
            "ai_agent_versions",
            ["agent_id", "version_no"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, "ai_agent_versions"):
        op.drop_table("ai_agent_versions")
    if _has_table(bind, "ai_agents"):
        op.drop_table("ai_agents")
