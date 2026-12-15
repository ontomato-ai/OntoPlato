"""大模型配置候选池 + 会话级模型绑定。

背景（用户 2026-10-08 需求：对话框里像 DSH 一样快捷切换模型，同时保留精细化配置）：

1. `llm_configs` 原本用 `uq_llm_configs_managed_scene` 把每个受管场景锁死成一行，
   于是"候选模型列表"永远是空的，切换只能改全局默认。本迁移把它换成
   **每场景至多一条生效** 的部分唯一索引 `uq_llm_configs_active_scene`
   （`scene IN ('default','lightweight','embedding') AND is_active`），
   同场景其余行成为候选（`is_active=false`）。
2. `conversation_sessions.model_config_id`：会话级模型绑定（NULL = 跟随平台默认）。
3. 顺带把 `llm_configs.config.timeout_seconds` 的语义标注为"可选覆盖"——
   字段本身保留（旧值继续被尊重），不再由 API 强制补齐；默认跟随 AI 运行策略。

存量数据收敛规则（与 20260714 那次加固同款，避免"同场景多条生效"复活）：
同一场景若存在多条 `is_active=true`，按 `priority ASC, id ASC` 保留第一条，其余置为 `false`。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261008_llm_config_candidates"
down_revision = "20261001_modeling_drafts"
branch_labels = None
depends_on = None


_MANAGED_SCENES_SQL = "'default', 'lightweight', 'embedding'"


def upgrade() -> None:
    bind = op.get_bind()

    # 1) 收敛存量：每场景只保留一条生效配置。
    bind.execute(
        sa.text(
            f"""
            WITH ranked AS (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY scene
                           ORDER BY priority ASC, id ASC
                       ) AS rn
                FROM llm_configs
                WHERE scene IN ({_MANAGED_SCENES_SQL})
                  AND is_active IS TRUE
            )
            UPDATE llm_configs AS target
               SET is_active = false
              FROM ranked
             WHERE target.id = ranked.id
               AND ranked.rn > 1
            """
        )
    )

    # 2) 换索引：旧约束（每场景一行）→ 新约束（每场景至多一条生效）。
    op.execute("DROP INDEX IF EXISTS uq_llm_configs_managed_scene")
    op.execute(
        f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_llm_configs_active_scene
            ON llm_configs (scene)
         WHERE scene IN ({_MANAGED_SCENES_SQL}) AND is_active
        """
    )

    # 3) 会话级模型绑定。
    columns = {column["name"] for column in sa.inspect(bind).get_columns("conversation_sessions")}
    if "model_config_id" not in columns:
        op.add_column(
            "conversation_sessions",
            sa.Column("model_config_id", sa.Integer(), nullable=True),
        )
        op.create_foreign_key(
            "fk_conversation_sessions_model_config",
            "conversation_sessions",
            "llm_configs",
            ["model_config_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(
            "ix_conversation_sessions_model_config",
            "conversation_sessions",
            ["model_config_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()

    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("conversation_sessions")}
    if "ix_conversation_sessions_model_config" in indexes:
        op.drop_index("ix_conversation_sessions_model_config", table_name="conversation_sessions")
    op.execute(
        "ALTER TABLE conversation_sessions "
        "DROP CONSTRAINT IF EXISTS fk_conversation_sessions_model_config"
    )
    columns = {column["name"] for column in sa.inspect(bind).get_columns("conversation_sessions")}
    if "model_config_id" in columns:
        op.drop_column("conversation_sessions", "model_config_id")

    op.execute("DROP INDEX IF EXISTS uq_llm_configs_active_scene")
    # 回退到"每场景一行"：先删掉候选行（否则唯一索引建不起来），保留生效行。
    bind.execute(
        sa.text(
            f"""
            DELETE FROM llm_configs
             WHERE scene IN ({_MANAGED_SCENES_SQL})
               AND id NOT IN (
                   SELECT DISTINCT ON (scene) id
                     FROM llm_configs
                    WHERE scene IN ({_MANAGED_SCENES_SQL})
                    ORDER BY scene, is_active DESC NULLS LAST, priority ASC, id ASC
               )
            """
        )
    )
    op.execute(
        f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_llm_configs_managed_scene
            ON llm_configs (scene)
         WHERE scene IN ({_MANAGED_SCENES_SQL})
        """
    )
