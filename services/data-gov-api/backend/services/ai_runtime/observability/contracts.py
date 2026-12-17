"""Platform contracts independent from the selected tracing backend."""

from __future__ import annotations

from typing import Any, Literal, Optional, Protocol

from pydantic import BaseModel, Field


SpanKind = Literal[
    "agent",
    "quality_agent",
    "llm",
    "tool",
    "retriever",
    "python",
    "bash",
    "subagent",
    "evaluation",
]


class SpanRecord(BaseModel):
    root_trace_id: str
    agent_run_id: str
    span_kind: SpanKind
    name: str
    parent_span_id: Optional[str] = None
    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    turn_id: Optional[str] = None
    source_message_id: Optional[str] = None
    execution_id: Optional[str] = None
    iteration_index: int = 0
    status: str = "ok"
    input: Any = None
    output: Any = None
    error: Any = None
    model: Optional[str] = None
    provider: Optional[str] = None
    tool_key: Optional[str] = None
    token_usage: dict[str, Any] = Field(default_factory=dict)
    cost: dict[str, Any] = Field(default_factory=dict)
    attributes: dict[str, Any] = Field(default_factory=dict)
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    duration_ms: Optional[float] = None


class SpanWriteResult(BaseModel):
    status: Literal["available", "degraded", "disabled"]
    mlflow_trace_id: Optional[str] = None
    mlflow_span_id: Optional[str] = None
    error: Optional[str] = None


class ObservabilityAdapter(Protocol):
    async def write_span(self, record: SpanRecord) -> SpanWriteResult: ...

    async def read_trace(self, trace_id: str) -> dict[str, Any]: ...
