"""专家 Agent 平面（`ai_agents` / `ai_agent_versions`）+ 会话绑定列 `agent_key`。

方案 `docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md` §5：
2026-11-02 用户拍板**反转 2026-09-25「撤回 Agent 平面」**的决定，重新支持用户自定义 Agent。

历史背景（勿踩）：`20260925_ai_agents` / `20260925_agent_scope_columns` /
`20260925_conversation_agent_key` 建过这套结构，被 `20260925_withdraw_agent_plane` 整体撤回
（删表 + 删列）。那些迁移文件必须保留（已应用过，删文件会让 `alembic_version` 指向不存在的
revision），所以本迁移按**新的 down_revision=当前 head** 重建：

- `ai_agents`：Agent 当前配置行（内置线 `builtin_key` 非空 = 只读镜像）；
- `ai_agent_versions`：发布版本快照（运行时**只认快照**，`content_hash` 是复现标识）；
- `conversation_sessions.agent_key`：会话级绑定，可空（**NULL = 默认线**，历史会话零回退）。

MVP 不做沙盒：不重建 `is_sandbox` / `agent_snapshot_override` 列（2026-11-02 范围）。

声明语义（字段级）：`tool_keys` / `skill_keys` **可空，NULL = 全量**、`[]` = 不给、
非空 = 白名单。历史上把"全量"落成 `[]` 会让 fork 内置 Agent 后可用工具变成 0
（见 `20260925_agent_scope_columns` 注释），所以这里从第一天就放开 NULL。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261102_ai_agents"
down_revision = "20261101_ontology_attribute_contracts"
branch_labels = None
depends_on = None


def _has_table(bind, table: str) -> bool:
    return table in sa.inspect(bind).get_table_names()


def _columns(bind, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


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
            # NULL = 全量；[] = 不给；非空 = 白名单
            sa.Column("skill_keys", sa.JSON(), nullable=True, server_default=sa.text("NULL")),
            sa.Column("tool_keys", sa.JSON(), nullable=True, server_default=sa.text("NULL")),
            sa.Column("allowed_tool_layers", sa.JSON(), nullable=True),
            sa.Column("extra_allowed_tool_keys", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column(
                "denied_tool_domain_prefixes", sa.JSON(), nullable=False, server_default="[]"
            ),
            sa.Column("denied_tool_keys", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("denied_tool_key_patterns", sa.JSON(), nullable=False, server_default="[]"),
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

    # 会话绑定：可空 = 默认线（未绑定行为与现状一致，零回退）
    if _has_table(bind, "conversation_sessions"):
        existing = _columns(bind, "conversation_sessions")
        if "agent_key" not in existing:
            op.add_column(
                "conversation_sessions",
                sa.Column("agent_key", sa.String(length=64), nullable=True),
            )
            op.create_index(
                "ix_conversation_sessions_agent_key",
                "conversation_sessions",
                ["agent_key"],
            )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, "conversation_sessions"):
        existing = _columns(bind, "conversation_sessions")
        if "agent_key" in existing:
            try:
                op.drop_index(
                    "ix_conversation_sessions_agent_key", table_name="conversation_sessions"
                )
            except Exception:  # noqa: BLE001 - 索引名在不同库上可能有差异
                pass
            op.drop_column("conversation_sessions", "agent_key")
    if _has_table(bind, "ai_agent_versions"):
        op.drop_table("ai_agent_versions")
    if _has_table(bind, "ai_agents"):
        op.drop_table("ai_agents")
