"""Durable execution facts for Harness Agent turns."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from app.database import Base
from app.time_utils import utc_now


class AIAgentRun(Base):
    """One durable Agent execution associated with a user message."""

    __tablename__ = "ai_agent_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    agent_run_id = Column(String(100), nullable=False, index=True)
    root_trace_id = Column(String(100), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    conversation_id = Column(String(100), nullable=False, index=True)
    source_message_id = Column(String(100), nullable=False, index=True)
    parent_agent_run_id = Column(String(100), nullable=True, index=True)
    agent_key = Column(String(100), nullable=False, default="primary_harness")
    agent_role = Column(String(32), nullable=False, default="primary")
    display_name = Column(String(160), nullable=False, default="主 Agent")
    execution_mode = Column(String(32), nullable=False, default="background")
    turn_id = Column(String(100), nullable=True, index=True)
    iteration = Column(Integer, nullable=False, default=0)
    sequence = Column(Integer, nullable=False, default=0)
    can_receive_user_input = Column(Boolean, nullable=False, default=False)
    mlflow_trace_id = Column(String(160), nullable=True, index=True)
    mlflow_span_id = Column(String(160), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="queued", index=True)
    stage = Column(String(48), nullable=False, default="queued", index=True)
    attempt = Column(Integer, nullable=False, default=1)
    celery_task_id = Column(String(100), nullable=True, index=True)
    queue_name = Column(String(100), nullable=True, index=True)
    worker_id = Column(String(160), nullable=True, index=True)
    queued_at = Column(DateTime, nullable=False, default=utc_now)
    claimed_at = Column(DateTime, nullable=True)
    first_runtime_event_at = Column(DateTime, nullable=True)
    first_model_token_at = Column(DateTime, nullable=True)
    last_activity_at = Column(DateTime, nullable=True)
    last_heartbeat_at = Column(DateTime, nullable=True)
    lease_expires_at = Column(DateTime, nullable=True, index=True)
    queue_deadline_at = Column(DateTime, nullable=True, index=True)
    deadline_at = Column(DateTime, nullable=True, index=True)
    finished_at = Column(DateTime, nullable=True)
    error_code = Column(String(100), nullable=True, index=True)
    error_summary = Column(Text, nullable=True)
    runtime_metrics = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("agent_run_id", name="uq_ai_agent_runs_agent_run_id"),
        Index("idx_ai_agent_runs_status_stage", "status", "stage"),
        Index("idx_ai_agent_runs_conversation_created", "conversation_id", "created_at"),
        Index("idx_ai_agent_runs_conversation_source", "conversation_id", "source_message_id"),
        Index("idx_ai_agent_runs_trace_sequence", "root_trace_id", "sequence"),
        Index("idx_ai_agent_runs_parent", "parent_agent_run_id"),
        Index("idx_ai_agent_runs_lease", "status", "lease_expires_at"),
    )
