"""P0-3: 创建核心 AI 底座表 - memories, tool_executions, rule_executions, ai_execution_contexts

Revision ID: 20260529_p0_3_core_tables
Create Date: 2026-05-29
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = "20260529_p0_3_core_tables"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    """创建 AI 底座核心表。"""

    # =========================================================================
    # 1. memories - 多维度记忆表（System/Project/User/Session/Case 五维）
    # =========================================================================
    op.create_table(
        "memories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("memory_id", sa.String(100), nullable=False),
        # 五维记忆范围
        sa.Column("dimension", sa.String(30), nullable=False),
        sa.Column("scope_ref_id", sa.String(100), nullable=True),
        # 记忆类型
        sa.Column("memory_type", sa.String(50), nullable=False),
        sa.Column("category", sa.String(50), nullable=True),
        # 内容
        sa.Column("title", sa.String(200), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=True),
        # 上下文
        sa.Column("context", sa.JSON(), default=dict),
        sa.Column("metadata_json", sa.JSON(), default=dict),
        sa.Column("keywords", sa.JSON(), default=list),
        sa.Column("tags", sa.JSON(), default=list),
        # 来源
        sa.Column("source_type", sa.String(50), default="agent"),
        sa.Column("source_id", sa.String(100), default=""),
        # 确认状态
        sa.Column("confirmed_status", sa.String(20), default="pending"),
        sa.Column("visibility", sa.String(20), default="private"),
        # 关联
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("memories.id"), nullable=True),
        sa.Column("related_ids", sa.JSON(), default=list),
        # 外键关联
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id"), nullable=True),
        # 统计
        sa.Column("access_count", sa.Integer(), default=0),
        sa.Column("relevance_score", sa.Float(), default=1.0),
        sa.Column("confidence", sa.Float(), default=1.0),
        sa.Column("retrieval_weight", sa.Float(), default=1.0),
        # 状态
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("is_pinned", sa.Boolean(), default=False),
        sa.Column("is_archived", sa.Boolean(), default=False),
        # 过期
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        # 时间戳
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), onupdate=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("accessed_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
        # 约束
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("memory_id"),
    )
    # 索引
    op.create_index("ix_memories_dimension_type", "memories", ["dimension", "memory_type"])
    op.create_index("ix_memories_dimension_scope", "memories", ["dimension", "scope_ref_id"])
    op.create_index("ix_memories_project_active", "memories", ["project_id", "is_active"])
    op.create_index("ix_memories_user_active", "memories", ["user_id", "is_active"])
    op.create_index("ix_memories_category", "memories", ["category"])
    op.create_index("ix_memories_confirmed_status", "memories", ["confirmed_status"])
    op.create_index("ix_memories_created_at", "memories", ["created_at"])
    op.create_index("ix_memories_active_archived", "memories", ["is_active", "is_archived"])

    # =========================================================================
    # 2. tool_executions - 工具执行日志表
    # =========================================================================
    op.create_table(
        "tool_executions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("execution_id", sa.String(100), nullable=False),
        # 关联
        sa.Column("tool_key", sa.String(100), nullable=False),
        sa.Column("tool_version", sa.String(50), nullable=True),
        sa.Column("session_id", sa.String(100), nullable=True),
        sa.Column("conversation_id", sa.String(100), nullable=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id"), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        # 执行上下文
        sa.Column("stage", sa.String(100), nullable=True),
        sa.Column("iteration", sa.Integer(), nullable=True),
        # 请求与响应
        sa.Column("request_json", sa.JSON(), nullable=False),
        sa.Column("response_json", sa.JSON(), nullable=True),
        # 状态
        sa.Column("status", sa.String(30), nullable=False, default="pending"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("error_type", sa.String(100), nullable=True),
        # 风险
        sa.Column("risk_level", sa.String(20), default="low"),
        # 性能
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("token_usage", sa.JSON(), nullable=True),
        # 审计
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        # 约束
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_id"),
    )
    op.create_index("ix_tool_executions_tool_key", "tool_executions", ["tool_key"])
    op.create_index("ix_tool_executions_status", "tool_executions", ["status"])
    op.create_index("ix_tool_executions_session", "tool_executions", ["session_id"])
    op.create_index("ix_tool_executions_created", "tool_executions", ["created_at"])
    op.create_index("ix_tool_executions_tool_status", "tool_executions", ["tool_key", "status"])

    # =========================================================================
    # 3. rule_executions - 规则执行日志表
    # =========================================================================
    op.create_table(
        "rule_executions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("execution_id", sa.String(100), nullable=False),
        # 关联
        sa.Column("rule_key", sa.String(100), nullable=False),
        sa.Column("rule_type", sa.String(30), nullable=False),
        sa.Column("rule_domain", sa.String(100), nullable=True),
        sa.Column("session_id", sa.String(100), nullable=True),
        sa.Column("conversation_id", sa.String(100), nullable=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id"), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        # 执行上下文
        sa.Column("stage", sa.String(100), nullable=True),
        sa.Column("iteration", sa.Integer(), nullable=True),
        # 触发条件
        sa.Column("condition_met", sa.Boolean(), nullable=False),
        sa.Column("condition_detail", sa.JSON(), nullable=True),
        # 执行结果
        sa.Column("action_taken", sa.String(100), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=True),
        # 状态
        sa.Column("status", sa.String(30), nullable=False, default="executed"),
        sa.Column("outcome", sa.String(30), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        # 阻断
        sa.Column("is_blocking", sa.Boolean(), default=False),
        sa.Column("block_reason", sa.Text(), nullable=True),
        # 质量
        sa.Column("quality_score", sa.Float(), nullable=True),
        # 审计
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
        # 约束
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_id"),
    )
    op.create_index("ix_rule_executions_rule_key", "rule_executions", ["rule_key"])
    op.create_index("ix_rule_executions_status", "rule_executions", ["status"])
    op.create_index("ix_rule_executions_session", "rule_executions", ["session_id"])
    op.create_index("ix_rule_executions_created", "rule_executions", ["created_at"])
    op.create_index("ix_rule_executions_rule_domain", "rule_executions", ["rule_domain", "rule_type"])

    # =========================================================================
    # 4. ai_execution_contexts - AI 执行上下文表
    # =========================================================================
    op.create_table(
        "ai_execution_contexts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("execution_context_id", sa.String(100), nullable=False),
        # 关联
        sa.Column("conversation_id", sa.String(100), nullable=True),
        sa.Column("session_id", sa.String(100), nullable=True),
        sa.Column("authorization_envelope_id", sa.String(100), nullable=True),
        sa.Column("intent_snapshot_id", sa.String(100), nullable=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id"), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        # 工作流
        sa.Column("workflow_id", sa.String(120), nullable=True),
        sa.Column("workflow_type", sa.String(60), nullable=True),
        # 执行状态
        sa.Column("status", sa.String(30), nullable=False, default="draft"),
        sa.Column("current_stage", sa.String(100), nullable=True),
        sa.Column("current_iteration", sa.Integer(), default=0),
        # 装配包
        sa.Column("fact_pack", sa.JSON(), default=dict),
        sa.Column("prompt_pack", sa.JSON(), default=dict),
        sa.Column("memory_pack", sa.JSON(), default=dict),
        sa.Column("rule_pack", sa.JSON(), default=dict),
        sa.Column("skill_pack", sa.JSON(), default=dict),
        sa.Column("tool_pack", sa.JSON(), default=dict),
        sa.Column("policy_pack", sa.JSON(), default=dict),
        # 上下文摘要
        sa.Column("context_summary", sa.JSON(), default=dict),
        sa.Column("snapshot_hash", sa.String(128), nullable=True),
        # 质量
        sa.Column("quality_score", sa.Float(), nullable=True),
        sa.Column("quality_report", sa.JSON(), nullable=True),
        # 请求与响应
        sa.Column("llm_request", sa.JSON(), nullable=True),
        sa.Column("llm_response", sa.JSON(), nullable=True),
        # 入口
        sa.Column("entry_mode", sa.String(50), nullable=True),
        sa.Column("module", sa.String(100), nullable=True),
        # 时间戳
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), onupdate=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        # 约束
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_context_id"),
    )
    op.create_index("ix_ai_exec_ctx_conv_status", "ai_execution_contexts", ["conversation_id", "status"])
    op.create_index("ix_ai_exec_ctx_workflow", "ai_execution_contexts", ["workflow_id", "workflow_type"])
    op.create_index("ix_ai_exec_ctx_status", "ai_execution_contexts", ["status"])
    op.create_index("ix_ai_exec_ctx_created", "ai_execution_contexts", ["created_at"])
    op.create_index("ix_ai_exec_ctx_session", "ai_execution_contexts", ["session_id"])
    op.create_index("ix_ai_exec_ctx_project", "ai_execution_contexts", ["project_id"])


def downgrade():
    """删除 AI 底座核心表。"""

    op.drop_table("ai_execution_contexts")
    op.drop_table("rule_executions")
    op.drop_table("tool_executions")
    op.drop_table("memories")
