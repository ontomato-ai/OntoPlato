"""Durable project-scoped scheduled task control-plane facts."""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from app.database import Base
from app.time_utils import utc_now


class ScheduledTaskPlan(Base):
    __tablename__ = "scheduled_task_plans"

    id = Column(Integer, primary_key=True, autoincrement=True)
    plan_id = Column(String(100), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    status = Column(String(32), nullable=False, default="paused")
    blocked_code = Column(String(100), nullable=True)
    blocked_reason = Column(Text, nullable=True)

    task_kind = Column(String(32), nullable=False, default="harness")
    template_key = Column(String(100), nullable=False)
    template_revision = Column(String(100), nullable=False, default="builtin-v1")
    instruction = Column(Text, nullable=False)
    resource_refs = Column(JSON, nullable=False, default=list)
    entry_context = Column(JSON, nullable=False, default=dict)

    schedule_kind = Column(String(32), nullable=False)
    cron_expression = Column(String(100), nullable=True)
    timezone = Column(String(100), nullable=False, default="Asia/Shanghai")
    run_at = Column(DateTime, nullable=True)
    local_time = Column(String(8), nullable=True)
    weekdays = Column(JSON, nullable=False, default=list)
    month_day = Column(Integer, nullable=True)
    window_end_time = Column(String(8), nullable=False)
    next_run_at = Column(DateTime, nullable=True)

    overlap_policy = Column(String(32), nullable=False, default="coalesce")
    max_retries = Column(Integer, nullable=False, default=1)
    retry_policy = Column(JSON, nullable=False, default=dict)
    priority = Column(Integer, nullable=False, default=0)
    authorization_revision_id = Column(
        Integer,
        ForeignKey(
            "scheduled_task_authorization_revisions.id",
            name="fk_scheduled_task_plan_authorization_revision",
            ondelete="SET NULL",
            use_alter=True,
        ),
        nullable=True,
    )
    authorized_capabilities = Column(JSON, nullable=False, default=list)

    version = Column(Integer, nullable=False, default=1)
    last_run_id = Column(String(100), nullable=True)
    last_run_status = Column(String(32), nullable=True)
    last_started_at = Column(DateTime, nullable=True)
    last_finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    paused_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_scheduled_task_plan_id"),
        Index("idx_scheduled_task_plan_project_status_next", "project_id", "status", "next_run_at"),
        Index("idx_scheduled_task_plan_status_next", "status", "next_run_at"),
        Index("idx_scheduled_task_plan_owner", "owner_user_id", "status"),
    )


class ScheduledTaskAuthorizationRevision(Base):
    __tablename__ = "scheduled_task_authorization_revisions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    revision_id = Column(String(100), nullable=False)
    plan_id = Column(
        Integer,
        ForeignKey("scheduled_task_plans.id", ondelete="CASCADE"),
        nullable=False,
    )
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    revision_no = Column(Integer, nullable=False)
    authorized_capabilities = Column(JSON, nullable=False, default=list)
    authorized_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        UniqueConstraint("revision_id", name="uq_scheduled_task_authorization_revision_id"),
        UniqueConstraint("plan_id", "revision_no", name="uq_scheduled_task_authorization_revision_no"),
        Index("idx_scheduled_task_authorization_project", "project_id", "created_at"),
    )


class ScheduledTaskRun(Base):
    __tablename__ = "scheduled_task_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(100), nullable=False)
    plan_id = Column(
        Integer,
        ForeignKey("scheduled_task_plans.id", ondelete="RESTRICT"),
        nullable=False,
    )
    parent_run_id = Column(
        Integer,
        ForeignKey("scheduled_task_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    authorization_revision_id = Column(
        Integer,
        ForeignKey("scheduled_task_authorization_revisions.id", ondelete="SET NULL"),
        nullable=True,
    )

    trigger_kind = Column(String(32), nullable=False, default="scheduled")
    scheduled_for = Column(DateTime, nullable=False)
    window_opens_at = Column(DateTime, nullable=False)
    start_deadline_at = Column(DateTime, nullable=False)
    status = Column(String(32), nullable=False, default="scheduled")
    attempt_count = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=2)
    next_retry_at = Column(DateTime, nullable=True)
    lease_owner = Column(String(160), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    dispatch_token = Column(String(160), nullable=False)

    celery_task_id = Column(String(100), nullable=True)
    queue_name = Column(String(100), nullable=True)
    conversation_id = Column(String(100), nullable=True)
    source_message_id = Column(String(100), nullable=True)
    agent_run_id = Column(String(100), nullable=True)
    root_trace_id = Column(String(100), nullable=True)
    dedicated_job_id = Column(String(100), nullable=True)
    plan_snapshot = Column(JSON, nullable=False, default=dict)
    result_summary = Column(Text, nullable=True)
    artifact_refs = Column(JSON, nullable=False, default=list)
    error_code = Column(String(100), nullable=True)
    error_summary = Column(Text, nullable=True)
    retryable = Column(Boolean, nullable=False, default=False)
    cancel_requested_at = Column(DateTime, nullable=True)
    cancel_requested_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("run_id", name="uq_scheduled_task_run_id"),
        UniqueConstraint(
            "plan_id",
            "scheduled_for",
            "trigger_kind",
            name="uq_scheduled_task_run_occurrence",
        ),
        UniqueConstraint("dispatch_token", name="uq_scheduled_task_run_dispatch_token"),
        Index("idx_scheduled_task_run_project_status_deadline", "project_id", "status", "start_deadline_at"),
        Index("idx_scheduled_task_run_plan_status_created", "plan_id", "status", "created_at"),
        Index("idx_scheduled_task_run_retry", "status", "next_retry_at"),
        Index("idx_scheduled_task_run_agent", "agent_run_id"),
        Index("idx_scheduled_task_run_conversation", "conversation_id"),
    )


class ScheduledTaskCapacityLease(Base):
    __tablename__ = "scheduled_task_capacity_leases"

    id = Column(Integer, primary_key=True, autoincrement=True)
    lease_id = Column(String(100), nullable=False)
    run_id = Column(
        Integer,
        ForeignKey("scheduled_task_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(32), nullable=False, default="active")
    lease_owner = Column(String(160), nullable=False)
    acquired_at = Column(DateTime, nullable=False, default=utc_now)
    last_heartbeat_at = Column(DateTime, nullable=False, default=utc_now)
    lease_expires_at = Column(DateTime, nullable=False)
    released_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("lease_id", name="uq_scheduled_task_capacity_lease_id"),
        UniqueConstraint("run_id", name="uq_scheduled_task_capacity_lease_run"),
        Index("idx_scheduled_task_capacity_status_expiry", "status", "lease_expires_at"),
        Index("idx_scheduled_task_capacity_project_status", "project_id", "status"),
        Index("idx_scheduled_task_capacity_owner_status", "owner_user_id", "status"),
    )


class ScheduledTaskOutbox(Base):
    __tablename__ = "scheduled_task_outbox"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(100), nullable=False)
    dispatch_token = Column(String(160), nullable=False)
    run_id = Column(
        Integer,
        ForeignKey("scheduled_task_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    task_name = Column(String(160), nullable=False)
    queue_name = Column(String(100), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    status = Column(String(32), nullable=False, default="pending")
    attempt_count = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False, default=utc_now)
    celery_task_id = Column(String(100), nullable=True)
    error_summary = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    sent_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("event_id", name="uq_scheduled_task_outbox_event_id"),
        UniqueConstraint("dispatch_token", name="uq_scheduled_task_outbox_dispatch_token"),
        Index("idx_scheduled_task_outbox_status_attempt", "status", "next_attempt_at"),
        Index("idx_scheduled_task_outbox_project", "project_id", "created_at"),
    )


__all__ = [
    "ScheduledTaskAuthorizationRevision",
    "ScheduledTaskCapacityLease",
    "ScheduledTaskOutbox",
    "ScheduledTaskPlan",
    "ScheduledTaskRun",
]
