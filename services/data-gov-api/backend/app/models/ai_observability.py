"""Platform-owned execution-chain and model-usage facts."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
)

from app.database import Base
from app.time_utils import utc_now


class AITraceIndex(Base):
    """Project ownership and lifecycle index for one user turn."""

    __tablename__ = "ai_trace_index"

    id = Column(Integer, primary_key=True, autoincrement=True)
    root_trace_id = Column(String(100), nullable=False, index=True)
    mlflow_trace_id = Column(String(160), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    conversation_id = Column(String(100), nullable=False, index=True)
    turn_id = Column(String(100), nullable=True, index=True)
    source_message_id = Column(String(100), nullable=False, index=True)
    execution_id = Column(String(100), nullable=True, index=True)
    module = Column(String(100), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="queued", index=True)
    observability_status = Column(String(32), nullable=False, default="pending", index=True)
    span_count = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, nullable=False, default=utc_now)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("root_trace_id", name="uq_ai_trace_index_root_trace_id"),
        UniqueConstraint(
            "conversation_id",
            "source_message_id",
            name="uq_ai_trace_index_conversation_source",
        ),
        Index("idx_ai_trace_index_project_created", "project_id", "created_at"),
        Index("idx_ai_trace_index_conversation_created", "conversation_id", "created_at"),
        Index("idx_ai_trace_index_status_observability", "status", "observability_status"),
    )


class AIModelUsageLedger(Base):
    """One idempotent accounting fact for one physical model call."""

    __tablename__ = "ai_model_usage_ledger"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    usage_id = Column(String(120), nullable=False, index=True)
    root_trace_id = Column(
        String(100),
        ForeignKey("ai_trace_index.root_trace_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_run_id = Column(
        String(100),
        ForeignKey("ai_agent_runs.agent_run_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    span_id = Column(String(160), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    conversation_id = Column(String(100), nullable=False, index=True)
    turn_id = Column(String(100), nullable=True, index=True)
    source_message_id = Column(String(100), nullable=False, index=True)
    model_config_id = Column(Integer, ForeignKey("llm_configs.id", ondelete="SET NULL"), nullable=True, index=True)
    agent_role = Column(String(32), nullable=False, default="primary", index=True)
    provider = Column(String(100), nullable=True, index=True)
    model_name = Column(String(160), nullable=True, index=True)
    call_kind = Column(String(48), nullable=False, default="chat", index=True)
    provider_request_id = Column(String(160), nullable=True, index=True)
    input_tokens = Column(BigInteger, nullable=False, default=0)
    output_tokens = Column(BigInteger, nullable=False, default=0)
    cache_read_tokens = Column(BigInteger, nullable=False, default=0)
    cache_write_tokens = Column(BigInteger, nullable=False, default=0)
    reasoning_tokens = Column(BigInteger, nullable=False, default=0)
    reported_total_tokens = Column(BigInteger, nullable=False, default=0)
    billable_total_tokens = Column(BigInteger, nullable=False, default=0)
    measurement_type = Column(String(48), nullable=False, default="unavailable", index=True)
    input_cost_usd = Column(Numeric(18, 8), nullable=False, default=0)
    output_cost_usd = Column(Numeric(18, 8), nullable=False, default=0)
    estimated_cost_usd = Column(Numeric(18, 8), nullable=False, default=0)
    price_snapshot_id = Column(String(120), nullable=True, index=True)
    total_cost = Column(Numeric(18, 8), nullable=False, default=0)
    duration_ms = Column(Float, nullable=True)
    ttft_ms = Column(Float, nullable=True)
    finish_reason = Column(String(100), nullable=True)
    error_code = Column(String(100), nullable=True, index=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)

    __table_args__ = (
        UniqueConstraint("usage_id", name="uq_ai_model_usage_ledger_usage_id"),
        Index(
            "uq_ai_model_usage_ledger_provider_request",
            "provider",
            "provider_request_id",
            unique=True,
            postgresql_where=provider_request_id.is_not(None),
        ),
        Index("idx_ai_model_usage_trace_created", "root_trace_id", "created_at"),
        Index("idx_ai_model_usage_project_created", "project_id", "created_at"),
        Index("idx_ai_model_usage_agent_created", "agent_run_id", "created_at"),
    )


class AIExecutionSpanIndex(Base):
    """Queryable, redacted index for one execution span."""

    __tablename__ = "ai_execution_span_index"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    span_id = Column(String(160), nullable=False, index=True)
    root_trace_id = Column(
        String(100),
        ForeignKey("ai_trace_index.root_trace_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    parent_span_id = Column(String(160), nullable=True, index=True)
    agent_run_id = Column(
        String(100),
        ForeignKey("ai_agent_runs.agent_run_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    conversation_id = Column(String(100), nullable=False, index=True)
    turn_id = Column(String(100), nullable=True, index=True)
    agent_key = Column(String(100), nullable=True, index=True)
    agent_role = Column(String(32), nullable=False, default="primary", index=True)
    span_kind = Column(String(48), nullable=False, index=True)
    name = Column(String(240), nullable=False)
    sequence = Column(Integer, nullable=False, default=0)
    iteration_index = Column(Integer, nullable=False, default=0)
    status = Column(String(32), nullable=False, default="running", index=True)
    started_at = Column(DateTime, nullable=True)
    ended_at = Column(DateTime, nullable=True)
    duration_ms = Column(Float, nullable=True)
    input_preview = Column(JSON, nullable=True)
    output_preview = Column(JSON, nullable=True)
    input_payload = Column(JSON, nullable=True)
    output_payload = Column(JSON, nullable=True)
    payload_complete = Column(Boolean, nullable=False, default=False)
    payload_ref = Column(String(500), nullable=True)
    token_summary = Column(JSON, nullable=False, default=dict)
    artifact_count = Column(Integer, nullable=False, default=0)
    error_code = Column(String(100), nullable=True, index=True)
    attributes = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("root_trace_id", "span_id", name="uq_ai_execution_span_trace_span"),
        Index("idx_ai_execution_span_trace_sequence", "root_trace_id", "sequence"),
        Index("idx_ai_execution_span_agent_sequence", "agent_run_id", "sequence"),
        Index("idx_ai_execution_span_project_created", "project_id", "created_at"),
        Index("idx_ai_execution_span_parent", "root_trace_id", "parent_span_id"),
    )
