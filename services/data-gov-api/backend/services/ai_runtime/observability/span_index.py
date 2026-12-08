"""Persist compact, queryable span facts beside the full trace backend."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_agent_run import AIAgentRun
from app.models.ai_observability import AIExecutionSpanIndex
from services.ai_runtime.observability.contracts import SpanRecord
from services.ai_runtime.observability.redaction import redact_payload
from services.json_safety import to_json_safe


async def upsert_span_index(
    session: AsyncSession,
    *,
    record: SpanRecord,
    write_result: Any,
    sequence: int | None,
) -> AIExecutionSpanIndex:
    attributes = dict(record.attributes or {})
    if record.tool_key:
        attributes.setdefault("tool_key", record.tool_key)
    if record.model:
        attributes.setdefault("model_name", record.model)
    if record.provider:
        attributes.setdefault("provider", record.provider)
    span_id = str(
        attributes.get("span_id")
        or getattr(write_result, "mlflow_span_id", None)
        or attributes.get("langchain_run_id")
        or attributes.get("grading_run_id")
        or f"span_{uuid4().hex}"
    )
    if sequence is None:
        sequence = int(
            await session.scalar(
                select(func.coalesce(func.max(AIExecutionSpanIndex.sequence), 0)).where(
                    AIExecutionSpanIndex.root_trace_id == record.root_trace_id
                )
            )
            or 0
        ) + 1
    existing = (
        await session.execute(
            select(AIExecutionSpanIndex).where(
                AIExecutionSpanIndex.root_trace_id == record.root_trace_id,
                AIExecutionSpanIndex.span_id == span_id,
            )
        )
    ).scalar_one_or_none()
    agent = (
        await session.execute(
            select(AIAgentRun).where(AIAgentRun.agent_run_id == record.agent_run_id)
        )
    ).scalar_one_or_none()
    row = existing or AIExecutionSpanIndex(
        span_id=span_id,
        root_trace_id=record.root_trace_id,
        agent_run_id=record.agent_run_id,
        conversation_id=str(record.conversation_id or ""),
        span_kind=record.span_kind,
        name=record.name,
    )
    row.parent_span_id = record.parent_span_id
    row.agent_run_id = record.agent_run_id
    row.project_id = record.project_id
    row.conversation_id = str(record.conversation_id or "")
    row.turn_id = record.turn_id
    row.agent_key = str(getattr(agent, "agent_key", "") or "") or None
    row.agent_role = str(getattr(agent, "agent_role", "") or "primary")
    row.span_kind = record.span_kind
    row.name = record.name
    row.sequence = max(int(sequence or 0), 0)
    row.iteration_index = max(int(record.iteration_index or 0), 0)
    row.status = record.status
    row.started_at = _datetime(record.started_at)
    row.ended_at = _datetime(record.ended_at)
    row.duration_ms = record.duration_ms
    row.input_preview = _preview(record.input)
    row.output_preview = _preview(record.output)
    row.input_payload = _full_payload(record.input)
    row.output_payload = _full_payload(record.output)
    row.payload_complete = True
    trace_id = str(getattr(write_result, "mlflow_trace_id", "") or "")
    mlflow_span_id = str(getattr(write_result, "mlflow_span_id", "") or "")
    if trace_id and mlflow_span_id:
        row.payload_ref = f"mlflow:{trace_id}:{mlflow_span_id}"
    row.token_summary = _preview(record.token_usage) or {}
    created_files = attributes.get("created_files")
    row.artifact_count = len(created_files) if isinstance(created_files, list) else 0
    row.error_code = _error_code(record.error, record.status)
    row.attributes = _preview(attributes) or {}
    if existing is None:
        session.add(row)
    await session.flush()
    return row


def _preview(value: Any, *, max_chars: int = 8000) -> Any:
    safe = _full_payload(value)
    if isinstance(safe, str) and len(safe) > max_chars:
        return {"truncated": True, "preview": safe[:max_chars], "original_chars": len(safe)}
    if isinstance(safe, (dict, list)):
        import json

        serialized = json.dumps(safe, ensure_ascii=False, default=str)
        if len(serialized) > max_chars:
            return {"truncated": True, "preview": serialized[:max_chars], "original_chars": len(serialized)}
    return safe


def _full_payload(value: Any) -> Any:
    return to_json_safe(redact_payload(value))


def _datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _error_code(error: Any, status: str) -> str | None:
    if isinstance(error, dict):
        value = error.get("code") or error.get("error_code")
        if value:
            return str(value)[:100]
    return "span_error" if str(status).lower() in {"error", "failed"} else None
