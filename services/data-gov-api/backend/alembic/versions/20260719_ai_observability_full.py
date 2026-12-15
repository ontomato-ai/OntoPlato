"""add full AI observability span and evaluation facts

Revision ID: 20260719_ai_observability_full
Revises: 20260718_remove_child_harness_runs
Create Date: 2026-07-19 19:30:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260719_ai_observability_full"
down_revision = "20260718_remove_child_harness_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_execution_span_index",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("span_id", sa.String(length=160), nullable=False),
        sa.Column("root_trace_id", sa.String(length=100), nullable=False),
        sa.Column("parent_span_id", sa.String(length=160), nullable=True),
        sa.Column("agent_run_id", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=False),
        sa.Column("turn_id", sa.String(length=100), nullable=True),
        sa.Column("agent_key", sa.String(length=100), nullable=True),
        sa.Column("agent_role", sa.String(length=32), nullable=False, server_default="primary"),
        sa.Column("span_kind", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=240), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("iteration_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("input_preview", sa.JSON(), nullable=True),
        sa.Column("output_preview", sa.JSON(), nullable=True),
        sa.Column("payload_ref", sa.String(length=500), nullable=True),
        sa.Column("token_summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("artifact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("attributes", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["agent_run_id"], ["ai_agent_runs.agent_run_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["root_trace_id"], ["ai_trace_index.root_trace_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("root_trace_id", "span_id", name="uq_ai_execution_span_trace_span"),
    )
    for column in (
        "span_id", "root_trace_id", "parent_span_id", "agent_run_id", "project_id",
        "conversation_id", "turn_id", "agent_key", "agent_role", "span_kind", "status", "error_code",
    ):
        op.create_index(f"ix_ai_execution_span_index_{column}", "ai_execution_span_index", [column])
    op.create_index("idx_ai_execution_span_trace_sequence", "ai_execution_span_index", ["root_trace_id", "sequence"])
    op.create_index("idx_ai_execution_span_agent_sequence", "ai_execution_span_index", ["agent_run_id", "sequence"])
    op.create_index("idx_ai_execution_span_project_created", "ai_execution_span_index", ["project_id", "created_at"])
    op.create_index("idx_ai_execution_span_parent", "ai_execution_span_index", ["root_trace_id", "parent_span_id"])

    op.create_table(
        "ai_evaluation_datasets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_id", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("criteria", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id"),
        sa.UniqueConstraint("project_id", "name", "version", name="uq_ai_eval_dataset_project_name_version"),
    )
    op.create_index("ix_ai_evaluation_datasets_dataset_id", "ai_evaluation_datasets", ["dataset_id"])
    op.create_index("ix_ai_evaluation_datasets_project_id", "ai_evaluation_datasets", ["project_id"])
    op.create_index("ix_ai_evaluation_datasets_status", "ai_evaluation_datasets", ["status"])
    op.create_index("ix_ai_evaluation_datasets_created_by", "ai_evaluation_datasets", ["created_by"])
    op.create_index("idx_ai_eval_dataset_project_created", "ai_evaluation_datasets", ["project_id", "created_at"])

    op.create_table(
        "ai_evaluation_cases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("case_id", sa.String(length=100), nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("root_trace_id", sa.String(length=100), nullable=True),
        sa.Column("input_payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("expected_output", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("criteria", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("labels", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["ai_evaluation_datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["root_trace_id"], ["ai_trace_index.root_trace_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id"),
        sa.UniqueConstraint("dataset_id", "root_trace_id", name="uq_ai_eval_case_dataset_trace"),
    )
    op.create_index("ix_ai_evaluation_cases_case_id", "ai_evaluation_cases", ["case_id"])
    op.create_index("ix_ai_evaluation_cases_dataset_id", "ai_evaluation_cases", ["dataset_id"])
    op.create_index("ix_ai_evaluation_cases_project_id", "ai_evaluation_cases", ["project_id"])
    op.create_index("ix_ai_evaluation_cases_root_trace_id", "ai_evaluation_cases", ["root_trace_id"])
    op.create_index("idx_ai_eval_case_dataset_created", "ai_evaluation_cases", ["dataset_id", "created_at"])

    op.create_table(
        "ai_evaluation_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("evaluator_model_config_id", sa.Integer(), nullable=True),
        sa.Column("evaluator_model_scene", sa.String(length=48), nullable=False, server_default="default"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("total_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("aggregate_metrics", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["dataset_id"], ["ai_evaluation_datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["evaluator_model_config_id"], ["llm_configs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id"),
    )
    op.create_index("ix_ai_evaluation_runs_run_id", "ai_evaluation_runs", ["run_id"])
    op.create_index("ix_ai_evaluation_runs_dataset_id", "ai_evaluation_runs", ["dataset_id"])
    op.create_index("ix_ai_evaluation_runs_project_id", "ai_evaluation_runs", ["project_id"])
    op.create_index("ix_ai_evaluation_runs_status", "ai_evaluation_runs", ["status"])
    op.create_index("ix_ai_evaluation_runs_created_by", "ai_evaluation_runs", ["created_by"])
    op.create_index("idx_ai_eval_run_dataset_created", "ai_evaluation_runs", ["dataset_id", "created_at"])
    op.create_index("idx_ai_eval_run_project_created", "ai_evaluation_runs", ["project_id", "created_at"])

    op.create_table(
        "ai_evaluation_results",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("result_id", sa.String(length=100), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("case_id", sa.Integer(), nullable=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("root_trace_id", sa.String(length=100), nullable=True),
        sa.Column("agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("span_id", sa.String(length=160), nullable=True),
        sa.Column("source", sa.String(length=48), nullable=False),
        sa.Column("metric_key", sa.String(length=100), nullable=False, server_default="overall"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("label", sa.String(length=100), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("findings", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("token_usage", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["agent_run_id"], ["ai_agent_runs.agent_run_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["case_id"], ["ai_evaluation_cases.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["root_trace_id"], ["ai_trace_index.root_trace_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["ai_evaluation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id"),
    )
    for column in (
        "result_id", "run_id", "case_id", "project_id", "root_trace_id", "agent_run_id",
        "span_id", "source", "metric_key", "status", "label", "created_by",
    ):
        op.create_index(f"ix_ai_evaluation_results_{column}", "ai_evaluation_results", [column])
    op.create_index("idx_ai_eval_result_run_created", "ai_evaluation_results", ["run_id", "created_at"])
    op.create_index("idx_ai_eval_result_trace_source", "ai_evaluation_results", ["root_trace_id", "source"])
    op.create_index("idx_ai_eval_result_project_created", "ai_evaluation_results", ["project_id", "created_at"])


def downgrade() -> None:
    op.drop_table("ai_evaluation_results")
    op.drop_table("ai_evaluation_runs")
    op.drop_table("ai_evaluation_cases")
    op.drop_table("ai_evaluation_datasets")
    op.drop_table("ai_execution_span_index")
