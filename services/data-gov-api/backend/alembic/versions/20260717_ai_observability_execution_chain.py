"""add AI execution-chain observability facts

Revision ID: 20260717_ai_observability
Revises: 20260717_ai_agent_runs
Create Date: 2026-07-17 20:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260717_ai_observability"
down_revision = "20260717_ai_agent_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_trace_index",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("root_trace_id", sa.String(length=100), nullable=False),
        sa.Column("mlflow_trace_id", sa.String(length=160), nullable=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=False),
        sa.Column("turn_id", sa.String(length=100), nullable=True),
        sa.Column("source_message_id", sa.String(length=100), nullable=False),
        sa.Column("execution_id", sa.String(length=100), nullable=True),
        sa.Column("module", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("observability_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("span_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("root_trace_id", name="uq_ai_trace_index_root_trace_id"),
        sa.UniqueConstraint(
            "conversation_id",
            "source_message_id",
            name="uq_ai_trace_index_conversation_source",
        ),
    )
    op.create_index("ix_ai_trace_index_root_trace_id", "ai_trace_index", ["root_trace_id"])
    op.create_index("ix_ai_trace_index_mlflow_trace_id", "ai_trace_index", ["mlflow_trace_id"])
    op.create_index("ix_ai_trace_index_project_id", "ai_trace_index", ["project_id"])
    op.create_index("ix_ai_trace_index_conversation_id", "ai_trace_index", ["conversation_id"])
    op.create_index("ix_ai_trace_index_turn_id", "ai_trace_index", ["turn_id"])
    op.create_index("ix_ai_trace_index_source_message_id", "ai_trace_index", ["source_message_id"])
    op.create_index("ix_ai_trace_index_execution_id", "ai_trace_index", ["execution_id"])
    op.create_index("ix_ai_trace_index_module", "ai_trace_index", ["module"])
    op.create_index("ix_ai_trace_index_status", "ai_trace_index", ["status"])
    op.create_index("ix_ai_trace_index_observability_status", "ai_trace_index", ["observability_status"])
    op.create_index("idx_ai_trace_index_project_created", "ai_trace_index", ["project_id", "created_at"])
    op.create_index("idx_ai_trace_index_conversation_created", "ai_trace_index", ["conversation_id", "created_at"])
    op.create_index(
        "idx_ai_trace_index_status_observability",
        "ai_trace_index",
        ["status", "observability_status"],
    )

    with op.batch_alter_table("ai_agent_runs") as batch:
        batch.drop_constraint("uq_ai_agent_runs_conversation_source", type_="unique")
        batch.add_column(sa.Column("parent_agent_run_id", sa.String(length=100), nullable=True))
        batch.add_column(sa.Column("display_name", sa.String(length=160), nullable=False, server_default="主 Agent"))
        batch.add_column(sa.Column("turn_id", sa.String(length=100), nullable=True))
        batch.add_column(sa.Column("iteration", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("can_receive_user_input", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("mlflow_trace_id", sa.String(length=160), nullable=True))
        batch.add_column(sa.Column("mlflow_span_id", sa.String(length=160), nullable=True))
        batch.create_index("ix_ai_agent_runs_parent_agent_run_id", ["parent_agent_run_id"])
        batch.create_index("ix_ai_agent_runs_turn_id", ["turn_id"])
        batch.create_index("ix_ai_agent_runs_mlflow_trace_id", ["mlflow_trace_id"])
        batch.create_index("ix_ai_agent_runs_mlflow_span_id", ["mlflow_span_id"])
        batch.create_index("idx_ai_agent_runs_conversation_source", ["conversation_id", "source_message_id"])
        batch.create_index("idx_ai_agent_runs_trace_sequence", ["root_trace_id", "sequence"])
        batch.create_index("idx_ai_agent_runs_parent", ["parent_agent_run_id"])

    op.execute(
        "UPDATE ai_agent_runs SET can_receive_user_input = TRUE "
        "WHERE agent_role = 'primary'"
    )

    op.create_table(
        "ai_model_usage_ledger",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("usage_id", sa.String(length=120), nullable=False),
        sa.Column("root_trace_id", sa.String(length=100), nullable=False),
        sa.Column("agent_run_id", sa.String(length=100), nullable=False),
        sa.Column("span_id", sa.String(length=160), nullable=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=False),
        sa.Column("turn_id", sa.String(length=100), nullable=True),
        sa.Column("source_message_id", sa.String(length=100), nullable=False),
        sa.Column("model_config_id", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(length=100), nullable=True),
        sa.Column("model_name", sa.String(length=160), nullable=True),
        sa.Column("call_kind", sa.String(length=48), nullable=False, server_default="chat"),
        sa.Column("provider_request_id", sa.String(length=160), nullable=True),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cache_read_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cache_write_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reasoning_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reported_total_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("billable_total_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("measurement_type", sa.String(length=48), nullable=False, server_default="unavailable"),
        sa.Column("input_cost_usd", sa.Numeric(18, 8), nullable=False, server_default="0"),
        sa.Column("output_cost_usd", sa.Numeric(18, 8), nullable=False, server_default="0"),
        sa.Column("estimated_cost_usd", sa.Numeric(18, 8), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("ttft_ms", sa.Float(), nullable=True),
        sa.Column("finish_reason", sa.String(length=100), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["agent_run_id"], ["ai_agent_runs.agent_run_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_config_id"], ["llm_configs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["root_trace_id"], ["ai_trace_index.root_trace_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("usage_id", name="uq_ai_model_usage_ledger_usage_id"),
    )
    for column in (
        "usage_id",
        "root_trace_id",
        "agent_run_id",
        "span_id",
        "project_id",
        "conversation_id",
        "turn_id",
        "source_message_id",
        "model_config_id",
        "provider",
        "model_name",
        "call_kind",
        "provider_request_id",
        "measurement_type",
        "error_code",
        "created_at",
    ):
        op.create_index(f"ix_ai_model_usage_ledger_{column}", "ai_model_usage_ledger", [column])
    op.create_index("idx_ai_model_usage_trace_created", "ai_model_usage_ledger", ["root_trace_id", "created_at"])
    op.create_index("idx_ai_model_usage_project_created", "ai_model_usage_ledger", ["project_id", "created_at"])
    op.create_index("idx_ai_model_usage_agent_created", "ai_model_usage_ledger", ["agent_run_id", "created_at"])


def downgrade() -> None:
    op.drop_table("ai_model_usage_ledger")
    with op.batch_alter_table("ai_agent_runs") as batch:
        batch.drop_index("idx_ai_agent_runs_parent")
        batch.drop_index("idx_ai_agent_runs_trace_sequence")
        batch.drop_index("idx_ai_agent_runs_conversation_source")
        batch.drop_index("ix_ai_agent_runs_mlflow_span_id")
        batch.drop_index("ix_ai_agent_runs_mlflow_trace_id")
        batch.drop_index("ix_ai_agent_runs_turn_id")
        batch.drop_index("ix_ai_agent_runs_parent_agent_run_id")
        batch.drop_column("mlflow_span_id")
        batch.drop_column("mlflow_trace_id")
        batch.drop_column("can_receive_user_input")
        batch.drop_column("sequence")
        batch.drop_column("iteration")
        batch.drop_column("turn_id")
        batch.drop_column("display_name")
        batch.drop_column("parent_agent_run_id")
        batch.create_unique_constraint(
            "uq_ai_agent_runs_conversation_source",
            ["conversation_id", "source_message_id"],
        )
    op.drop_table("ai_trace_index")
