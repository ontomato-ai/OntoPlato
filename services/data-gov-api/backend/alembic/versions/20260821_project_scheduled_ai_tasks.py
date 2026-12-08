"""Add project-scoped scheduled AI task control plane."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_project_scheduled_tasks"
down_revision = "20260821_capability_draft_jobs"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def _json_default(value: str) -> sa.TextClause:
    return sa.text(f"'{value}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "scheduled_task_plans",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("plan_id", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="paused"),
        sa.Column("blocked_code", sa.String(length=100), nullable=True),
        sa.Column("blocked_reason", sa.Text(), nullable=True),
        sa.Column("task_kind", sa.String(length=32), nullable=False, server_default="harness"),
        sa.Column("template_key", sa.String(length=100), nullable=False),
        sa.Column("template_revision", sa.String(length=100), nullable=False, server_default="builtin-v1"),
        sa.Column("instruction", sa.Text(), nullable=False),
        sa.Column("resource_refs", JSON_TYPE, nullable=False, server_default=_json_default("[]")),
        sa.Column("entry_context", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("schedule_kind", sa.String(length=32), nullable=False),
        sa.Column("cron_expression", sa.String(length=100), nullable=True),
        sa.Column("timezone", sa.String(length=100), nullable=False, server_default="Asia/Shanghai"),
        sa.Column("run_at", sa.DateTime(), nullable=True),
        sa.Column("local_time", sa.String(length=8), nullable=True),
        sa.Column("weekdays", JSON_TYPE, nullable=False, server_default=_json_default("[]")),
        sa.Column("month_day", sa.Integer(), nullable=True),
        sa.Column("window_end_time", sa.String(length=8), nullable=False),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("overlap_policy", sa.String(length=32), nullable=False, server_default="coalesce"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("retry_policy", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("authorization_revision_id", sa.Integer(), nullable=True),
        sa.Column("authorized_capabilities", JSON_TYPE, nullable=False, server_default=_json_default("[]")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_run_id", sa.String(length=100), nullable=True),
        sa.Column("last_run_status", sa.String(length=32), nullable=True),
        sa.Column("last_started_at", sa.DateTime(), nullable=True),
        sa.Column("last_finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("paused_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("plan_id", name="uq_scheduled_task_plan_id"),
    )
    op.create_index("idx_scheduled_task_plan_project_status_next", "scheduled_task_plans", ["project_id", "status", "next_run_at"])
    op.create_index("idx_scheduled_task_plan_status_next", "scheduled_task_plans", ["status", "next_run_at"])
    op.create_index("idx_scheduled_task_plan_owner", "scheduled_task_plans", ["owner_user_id", "status"])

    op.create_table(
        "scheduled_task_authorization_revisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("revision_id", sa.String(length=100), nullable=False),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("scheduled_task_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("authorized_capabilities", JSON_TYPE, nullable=False, server_default=_json_default("[]")),
        sa.Column("authorized_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("revision_id", name="uq_scheduled_task_authorization_revision_id"),
        sa.UniqueConstraint("plan_id", "revision_no", name="uq_scheduled_task_authorization_revision_no"),
    )
    op.create_index("idx_scheduled_task_authorization_project", "scheduled_task_authorization_revisions", ["project_id", "created_at"])
    op.create_foreign_key(
        "fk_scheduled_task_plan_authorization_revision",
        "scheduled_task_plans",
        "scheduled_task_authorization_revisions",
        ["authorization_revision_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "scheduled_task_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("scheduled_task_plans.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("parent_run_id", sa.Integer(), sa.ForeignKey("scheduled_task_runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("authorization_revision_id", sa.Integer(), sa.ForeignKey("scheduled_task_authorization_revisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("trigger_kind", sa.String(length=32), nullable=False, server_default="scheduled"),
        sa.Column("scheduled_for", sa.DateTime(), nullable=False),
        sa.Column("window_opens_at", sa.DateTime(), nullable=False),
        sa.Column("start_deadline_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="scheduled"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("next_retry_at", sa.DateTime(), nullable=True),
        sa.Column("lease_owner", sa.String(length=160), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("dispatch_token", sa.String(length=160), nullable=False),
        sa.Column("celery_task_id", sa.String(length=100), nullable=True),
        sa.Column("queue_name", sa.String(length=100), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("source_message_id", sa.String(length=100), nullable=True),
        sa.Column("agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("root_trace_id", sa.String(length=100), nullable=True),
        sa.Column("dedicated_job_id", sa.String(length=100), nullable=True),
        sa.Column("plan_snapshot", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("artifact_refs", JSON_TYPE, nullable=False, server_default=_json_default("[]")),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("retryable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("cancel_requested_at", sa.DateTime(), nullable=True),
        sa.Column("cancel_requested_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("run_id", name="uq_scheduled_task_run_id"),
        sa.UniqueConstraint("plan_id", "scheduled_for", "trigger_kind", name="uq_scheduled_task_run_occurrence"),
        sa.UniqueConstraint("dispatch_token", name="uq_scheduled_task_run_dispatch_token"),
    )
    op.create_index("idx_scheduled_task_run_project_status_deadline", "scheduled_task_runs", ["project_id", "status", "start_deadline_at"])
    op.create_index("idx_scheduled_task_run_plan_status_created", "scheduled_task_runs", ["plan_id", "status", "created_at"])
    op.create_index("idx_scheduled_task_run_retry", "scheduled_task_runs", ["status", "next_retry_at"])
    op.create_index("idx_scheduled_task_run_agent", "scheduled_task_runs", ["agent_run_id"])
    op.create_index("idx_scheduled_task_run_conversation", "scheduled_task_runs", ["conversation_id"])

    op.create_table(
        "scheduled_task_capacity_leases",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("lease_id", sa.String(length=100), nullable=False),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("scheduled_task_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("lease_owner", sa.String(length=160), nullable=False),
        sa.Column("acquired_at", sa.DateTime(), nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=False),
        sa.Column("released_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("lease_id", name="uq_scheduled_task_capacity_lease_id"),
        sa.UniqueConstraint("run_id", name="uq_scheduled_task_capacity_lease_run"),
    )
    op.create_index("idx_scheduled_task_capacity_status_expiry", "scheduled_task_capacity_leases", ["status", "lease_expires_at"])
    op.create_index("idx_scheduled_task_capacity_project_status", "scheduled_task_capacity_leases", ["project_id", "status"])
    op.create_index("idx_scheduled_task_capacity_owner_status", "scheduled_task_capacity_leases", ["owner_user_id", "status"])

    op.create_table(
        "scheduled_task_outbox",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.String(length=100), nullable=False),
        sa.Column("dispatch_token", sa.String(length=160), nullable=False),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("scheduled_task_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_name", sa.String(length=160), nullable=False),
        sa.Column("queue_name", sa.String(length=100), nullable=False),
        sa.Column("payload", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("celery_task_id", sa.String(length=100), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("event_id", name="uq_scheduled_task_outbox_event_id"),
        sa.UniqueConstraint("dispatch_token", name="uq_scheduled_task_outbox_dispatch_token"),
    )
    op.create_index("idx_scheduled_task_outbox_status_attempt", "scheduled_task_outbox", ["status", "next_attempt_at"])
    op.create_index("idx_scheduled_task_outbox_project", "scheduled_task_outbox", ["project_id", "created_at"])

    _install_permissions()


def _install_permissions() -> None:
    permission_rows = (
        ("project.ai_schedule.view", "查看项目定时任务", "view"),
        ("project.ai_schedule.manage", "管理项目定时任务", "manage"),
        ("project.ai_schedule.run", "执行项目定时任务", "run"),
    )
    for code, name, action in permission_rows:
        op.execute(
            sa.text(
                """
                INSERT INTO permissions
                    (code, name, module, resource_type, action, scope_level, is_active, created_at)
                VALUES
                    (:code, :name, '项目自动化', 'scheduled_task', :action, 'project', true, CURRENT_TIMESTAMP)
                ON CONFLICT (code) DO UPDATE SET
                    name = EXCLUDED.name,
                    module = EXCLUDED.module,
                    resource_type = EXCLUDED.resource_type,
                    action = EXCLUDED.action,
                    scope_level = EXCLUDED.scope_level,
                    is_active = true
                """
            ).bindparams(code=code, name=name, action=action)
        )

    role_permissions = {
        "project_admin": (
            "project.ai_schedule.view",
            "project.ai_schedule.manage",
            "project.ai_schedule.run",
        ),
        "project_member": (
            "project.ai_schedule.view",
            "project.ai_schedule.run",
        ),
        "project_viewer": ("project.ai_schedule.view",),
    }
    for role_code, permission_codes in role_permissions.items():
        for permission_code in permission_codes:
            op.execute(
                sa.text(
                    """
                    INSERT INTO role_permissions (role_id, permission_id, created_at)
                    SELECT roles.id, permissions.id, CURRENT_TIMESTAMP
                    FROM roles, permissions
                    WHERE roles.code = :role_code AND permissions.code = :permission_code
                    ON CONFLICT DO NOTHING
                    """
                ).bindparams(role_code=role_code, permission_code=permission_code)
            )


def downgrade() -> None:
    permission_codes = (
        "project.ai_schedule.view",
        "project.ai_schedule.manage",
        "project.ai_schedule.run",
    )
    for code in permission_codes:
        op.execute(
            sa.text(
                "DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code = :code)"
            ).bindparams(code=code)
        )
        op.execute(sa.text("DELETE FROM permissions WHERE code = :code").bindparams(code=code))

    op.drop_index("idx_scheduled_task_outbox_project", table_name="scheduled_task_outbox")
    op.drop_index("idx_scheduled_task_outbox_status_attempt", table_name="scheduled_task_outbox")
    op.drop_table("scheduled_task_outbox")
    op.drop_index("idx_scheduled_task_capacity_owner_status", table_name="scheduled_task_capacity_leases")
    op.drop_index("idx_scheduled_task_capacity_project_status", table_name="scheduled_task_capacity_leases")
    op.drop_index("idx_scheduled_task_capacity_status_expiry", table_name="scheduled_task_capacity_leases")
    op.drop_table("scheduled_task_capacity_leases")
    for index_name in (
        "idx_scheduled_task_run_conversation",
        "idx_scheduled_task_run_agent",
        "idx_scheduled_task_run_retry",
        "idx_scheduled_task_run_plan_status_created",
        "idx_scheduled_task_run_project_status_deadline",
    ):
        op.drop_index(index_name, table_name="scheduled_task_runs")
    op.drop_table("scheduled_task_runs")
    op.drop_constraint(
        "fk_scheduled_task_plan_authorization_revision",
        "scheduled_task_plans",
        type_="foreignkey",
    )
    op.drop_index("idx_scheduled_task_authorization_project", table_name="scheduled_task_authorization_revisions")
    op.drop_table("scheduled_task_authorization_revisions")
    op.drop_index("idx_scheduled_task_plan_owner", table_name="scheduled_task_plans")
    op.drop_index("idx_scheduled_task_plan_status_next", table_name="scheduled_task_plans")
    op.drop_index("idx_scheduled_task_plan_project_status_next", table_name="scheduled_task_plans")
    op.drop_table("scheduled_task_plans")
