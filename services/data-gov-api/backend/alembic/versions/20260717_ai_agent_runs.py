"""add durable AI Agent run lifecycle facts

Revision ID: 20260717_ai_agent_runs
Revises: 20260716_sync_audit_refs
Create Date: 2026-07-17 12:10:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260717_ai_agent_runs"
down_revision = "20260716_sync_audit_refs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_agent_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("agent_run_id", sa.String(length=100), nullable=False),
        sa.Column("root_trace_id", sa.String(length=100), nullable=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=False),
        sa.Column("source_message_id", sa.String(length=100), nullable=False),
        sa.Column("agent_key", sa.String(length=100), nullable=False, server_default="primary_harness"),
        sa.Column("agent_role", sa.String(length=32), nullable=False, server_default="primary"),
        sa.Column("execution_mode", sa.String(length=32), nullable=False, server_default="background"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(length=48), nullable=False, server_default="queued"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("celery_task_id", sa.String(length=100), nullable=True),
        sa.Column("queue_name", sa.String(length=100), nullable=True),
        sa.Column("worker_id", sa.String(length=160), nullable=True),
        sa.Column("queued_at", sa.DateTime(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(), nullable=True),
        sa.Column("first_runtime_event_at", sa.DateTime(), nullable=True),
        sa.Column("first_model_token_at", sa.DateTime(), nullable=True),
        sa.Column("last_activity_at", sa.DateTime(), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("queue_deadline_at", sa.DateTime(), nullable=True),
        sa.Column("deadline_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("runtime_metrics", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_run_id"),
        sa.UniqueConstraint(
            "conversation_id",
            "source_message_id",
            name="uq_ai_agent_runs_conversation_source",
        ),
    )
    op.create_index("ix_ai_agent_runs_agent_run_id", "ai_agent_runs", ["agent_run_id"], unique=True)
    op.create_index("ix_ai_agent_runs_root_trace_id", "ai_agent_runs", ["root_trace_id"], unique=False)
    op.create_index("ix_ai_agent_runs_project_id", "ai_agent_runs", ["project_id"], unique=False)
    op.create_index("ix_ai_agent_runs_conversation_id", "ai_agent_runs", ["conversation_id"], unique=False)
    op.create_index("ix_ai_agent_runs_source_message_id", "ai_agent_runs", ["source_message_id"], unique=False)
    op.create_index("ix_ai_agent_runs_status", "ai_agent_runs", ["status"], unique=False)
    op.create_index("ix_ai_agent_runs_stage", "ai_agent_runs", ["stage"], unique=False)
    op.create_index("ix_ai_agent_runs_celery_task_id", "ai_agent_runs", ["celery_task_id"], unique=False)
    op.create_index("ix_ai_agent_runs_queue_name", "ai_agent_runs", ["queue_name"], unique=False)
    op.create_index("ix_ai_agent_runs_worker_id", "ai_agent_runs", ["worker_id"], unique=False)
    op.create_index("ix_ai_agent_runs_lease_expires_at", "ai_agent_runs", ["lease_expires_at"], unique=False)
    op.create_index("ix_ai_agent_runs_queue_deadline_at", "ai_agent_runs", ["queue_deadline_at"], unique=False)
    op.create_index("ix_ai_agent_runs_deadline_at", "ai_agent_runs", ["deadline_at"], unique=False)
    op.create_index("ix_ai_agent_runs_error_code", "ai_agent_runs", ["error_code"], unique=False)
    op.create_index("idx_ai_agent_runs_status_stage", "ai_agent_runs", ["status", "stage"], unique=False)
    op.create_index(
        "idx_ai_agent_runs_conversation_created",
        "ai_agent_runs",
        ["conversation_id", "created_at"],
        unique=False,
    )
    op.create_index("idx_ai_agent_runs_lease", "ai_agent_runs", ["status", "lease_expires_at"], unique=False)


def downgrade() -> None:
    op.drop_table("ai_agent_runs")
