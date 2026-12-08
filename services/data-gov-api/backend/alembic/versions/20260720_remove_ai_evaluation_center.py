"""remove retired AI evaluation center tables

Revision ID: 20260720_remove_ai_evaluation_center
Revises: 20260720_chat_template_kwargs_profile
Create Date: 2026-07-20 15:30:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260720_remove_ai_evaluation_center"
down_revision = "20260720_chat_template_kwargs_profile"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM prompt_versions WHERE prompt_config_id IN "
            "(SELECT id FROM prompt_configs "
            "WHERE prompt_key = 'ai_evaluation.offline_judge')"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM prompt_overrides WHERE prompt_config_id IN "
            "(SELECT id FROM prompt_configs "
            "WHERE prompt_key = 'ai_evaluation.offline_judge')"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM prompt_configs "
            "WHERE prompt_key = 'ai_evaluation.offline_judge'"
        )
    )
    op.drop_table("ai_evaluation_results")
    op.drop_table("ai_evaluation_runs")
    op.drop_table("ai_evaluation_cases")
    op.drop_table("ai_evaluation_datasets")


def downgrade() -> None:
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
        sa.UniqueConstraint(
            "project_id",
            "name",
            "version",
            name="uq_ai_eval_dataset_project_name_version",
        ),
    )
    op.create_index(
        "ix_ai_evaluation_datasets_dataset_id",
        "ai_evaluation_datasets",
        ["dataset_id"],
    )
    op.create_index(
        "ix_ai_evaluation_datasets_project_id",
        "ai_evaluation_datasets",
        ["project_id"],
    )
    op.create_index(
        "ix_ai_evaluation_datasets_status",
        "ai_evaluation_datasets",
        ["status"],
    )
    op.create_index(
        "ix_ai_evaluation_datasets_created_by",
        "ai_evaluation_datasets",
        ["created_by"],
    )
    op.create_index(
        "idx_ai_eval_dataset_project_created",
        "ai_evaluation_datasets",
        ["project_id", "created_at"],
    )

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
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["ai_evaluation_datasets.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["root_trace_id"],
            ["ai_trace_index.root_trace_id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id"),
        sa.UniqueConstraint(
            "dataset_id",
            "root_trace_id",
            name="uq_ai_eval_case_dataset_trace",
        ),
    )
    for column in ("case_id", "dataset_id", "project_id", "root_trace_id"):
        op.create_index(
            f"ix_ai_evaluation_cases_{column}",
            "ai_evaluation_cases",
            [column],
        )
    op.create_index(
        "idx_ai_eval_case_dataset_created",
        "ai_evaluation_cases",
        ["dataset_id", "created_at"],
    )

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
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["ai_evaluation_datasets.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evaluator_model_config_id"],
            ["llm_configs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id"),
    )
    for column in ("run_id", "dataset_id", "project_id", "status", "created_by"):
        op.create_index(
            f"ix_ai_evaluation_runs_{column}",
            "ai_evaluation_runs",
            [column],
        )
    op.create_index(
        "idx_ai_eval_run_dataset_created",
        "ai_evaluation_runs",
        ["dataset_id", "created_at"],
    )
    op.create_index(
        "idx_ai_eval_run_project_created",
        "ai_evaluation_runs",
        ["project_id", "created_at"],
    )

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
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["ai_agent_runs.agent_run_id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["ai_evaluation_cases.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["root_trace_id"],
            ["ai_trace_index.root_trace_id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["ai_evaluation_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id"),
    )
    for column in (
        "result_id",
        "run_id",
        "case_id",
        "project_id",
        "root_trace_id",
        "agent_run_id",
        "span_id",
        "source",
        "metric_key",
        "status",
        "label",
        "created_by",
    ):
        op.create_index(
            f"ix_ai_evaluation_results_{column}",
            "ai_evaluation_results",
            [column],
        )
    op.create_index(
        "idx_ai_eval_result_run_created",
        "ai_evaluation_results",
        ["run_id", "created_at"],
    )
    op.create_index(
        "idx_ai_eval_result_trace_source",
        "ai_evaluation_results",
        ["root_trace_id", "source"],
    )
    op.create_index(
        "idx_ai_eval_result_project_created",
        "ai_evaluation_results",
        ["project_id", "created_at"],
    )
