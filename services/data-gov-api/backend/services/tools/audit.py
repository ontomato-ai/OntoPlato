"""Audit logging for governed tool invocations.

Provides structured, immutable audit trails for governed Harness tool calls,
stored as TraceEvents.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models.ai_runtime import TraceEvent

logger = get_logger(__name__)


class ToolAuditLogger:
    """Governed audit logger for tool invocations.

    Every governed Harness tool call is recorded as a
    TraceEvent with the event_type "tool.invocation". The audit trail
    includes who, what, when, result, and governance decision context.
    """

    # Event types used in the trace stream
    EVENT_TOOL_INVOCATION = "tool.invocation"
    EVENT_TOOL_PLAN = "tool.plan.generated"
    EVENT_TOOL_PREFLIGHT = "tool.preflight"
    EVENT_TOOL_RESULT = "tool.result"
    EVENT_TOOL_ACCESS_DENIED = "tool.access_denied"

    async def record_invocation(
        self,
        db: AsyncSession,
        *,
        tool_key: str,
        accepted: bool,
        status: str,
        reason: str,
        executed: bool,
        payload: Dict[str, Any],
        conversation_id: Optional[str] = None,
        project_id: Optional[int] = None,
        session_id: Optional[str] = None,
        stage: Optional[str] = None,
        envelope_id: Optional[str] = None,
        duration_ms: Optional[float] = None,
        caller_user_id: Optional[int] = None,
    ) -> TraceEvent:
        """Record a tool invocation as an immutable trace event.

        Args:
            db: Active database session
            tool_key: Registered tool key
            accepted: Whether the tool passed governance gate
            status: Result status (completed/blocked/unregistered/error)
            reason: Human-readable reason for the decision
            executed: Whether the tool side-effect actually ran
            payload: The invocation payload (sanitized)
            conversation_id: Parent conversation
            project_id: Owning project
            session_id: Execution session ID
            stage: Pipeline stage
            envelope_id: Authorization envelope ID
            duration_ms: Wall-clock duration of the invocation
            caller_user_id: The user ID that triggered the tool

        Returns:
            The persisted TraceEvent
        """
        event_type = self.EVENT_TOOL_INVOCATION
        if not accepted:
            event_type = self.EVENT_TOOL_ACCESS_DENIED

        # Sanitize payload: remove potentially sensitive fields
        safe_payload = self._sanitize_payload(payload)

        summary = (
            f"tool={tool_key} accepted={accepted} status={status} "
            f"executed={executed}"
        )

        event = TraceEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            event_type=event_type,
            project_id=project_id,
            conversation_id=conversation_id,
            session_id=session_id,
            stage=stage,
            entity_type="tool_invocation",
            entity_id=tool_key,
            summary=summary,
            payload={
                "tool_key": tool_key,
                "accepted": accepted,
                "status": status,
                "reason": reason,
                "executed": executed,
                "invocation_payload": safe_payload,
                "governance": {
                    "envelope_id": envelope_id,
                    "session_id": session_id,
                },
                "caller": {
                    "user_id": caller_user_id,
                },
                "metrics": {
                    "duration_ms": duration_ms,
                    "recorded_at": datetime.now().isoformat(),
                },
            },
        )
        db.add(event)
        logger.debug(
            f"Tool audit recorded: {tool_key} accepted={accepted} status={status}"
        )
        return event

    async def record_preflight(
        self,
        db: AsyncSession,
        *,
        tool_key: str,
        preferred_tool_keys: list[str],
        runtime_tool_keys: list[str],
        recommended_tool_keys: list[str],
        unavailable_tool_keys: list[str],
        conversation_id: Optional[str] = None,
        project_id: Optional[int] = None,
        session_id: Optional[str] = None,
        stage: Optional[str] = None,
    ) -> TraceEvent:
        """Record the preflight tool view before any invocation."""
        summary = (
            f"Tool preflight: runtime={len(runtime_tool_keys)} "
            f"preferred={len(preferred_tool_keys)} "
            f"recommended={len(recommended_tool_keys)} "
            f"unavailable={len(unavailable_tool_keys)}"
        )
        event = TraceEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            event_type=self.EVENT_TOOL_PREFLIGHT,
            project_id=project_id,
            conversation_id=conversation_id,
            session_id=session_id,
            stage=stage,
            entity_type="tool_preflight",
            entity_id=tool_key or "batch",
            summary=summary,
            payload={
                "tool_key": tool_key,
                "preferred_tool_keys": preferred_tool_keys,
                "runtime_tool_keys": runtime_tool_keys,
                "recommended_tool_keys": recommended_tool_keys,
                "unavailable_tool_keys": unavailable_tool_keys,
            },
        )
        db.add(event)
        return event

    async def record_result(
        self,
        db: AsyncSession,
        *,
        tool_key: str,
        success: bool,
        result_payload: Dict[str, Any],
        conversation_id: Optional[str] = None,
        project_id: Optional[int] = None,
        session_id: Optional[str] = None,
        duration_ms: Optional[float] = None,
    ) -> TraceEvent:
        """Record tool execution result summary."""
        summary = f"tool={tool_key} result={'success' if success else 'failure'}"
        event = TraceEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            event_type=self.EVENT_TOOL_RESULT,
            project_id=project_id,
            conversation_id=conversation_id,
            session_id=session_id,
            entity_type="tool_result",
            entity_id=tool_key,
            summary=summary,
            payload={
                "tool_key": tool_key,
                "success": success,
                "result_summary": self._summarize_result(result_payload),
                "metrics": {
                    "duration_ms": duration_ms,
                    "recorded_at": datetime.now().isoformat(),
                },
            },
        )
        db.add(event)
        return event

    @staticmethod
    def _sanitize_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
        """Remove sensitive fields from audit payload."""
        sensitive_keys = {"password", "token", "secret", "api_key", "credential"}
        safe = {}
        for key, value in (payload or {}).items():
            if any(s in key.lower() for s in sensitive_keys):
                safe[key] = "[REDACTED]"
            elif isinstance(value, dict):
                safe[key] = ToolAuditLogger._sanitize_payload(value)
            elif isinstance(value, list):
                safe[key] = [ToolAuditLogger._sanitize_payload(v) if isinstance(v, dict) else v for v in value]
            else:
                safe[key] = str(value)[:500] if isinstance(value, str) else value
        return safe

    @staticmethod
    def _summarize_result(payload: Dict[str, Any]) -> Dict[str, Any]:
        """Create a compact summary of the result payload."""
        summary = {
            "keys": list(payload.keys())[:20],
        }
        # Include counts for common array fields
        for field in ("rows", "samples", "results", "schemas", "artifacts", "issues", "errors"):
            if field in payload:
                val = payload[field]
                summary[field + "_count"] = len(val) if isinstance(val, list) else "non-list"
        return summary


# Global singleton
tool_audit_logger = ToolAuditLogger()
