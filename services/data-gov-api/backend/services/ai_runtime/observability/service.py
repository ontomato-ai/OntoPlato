"""Failure-isolated observability facade used by the Harness runtime."""

from __future__ import annotations

import inspect
import logging
from typing import Any, Callable, Optional

from services.ai_runtime.observability.contracts import (
    ObservabilityAdapter,
    SpanRecord,
    SpanWriteResult,
)
from services.ai_runtime.observability.redaction import redact_payload


logger = logging.getLogger(__name__)
DegradedCallback = Callable[[str, str], Any]


class ObservabilityService:
    def __init__(
        self,
        *,
        adapter: ObservabilityAdapter,
        on_degraded: Optional[DegradedCallback] = None,
    ) -> None:
        self._adapter = adapter
        self._on_degraded = on_degraded

    async def start_trace(self, record: SpanRecord) -> SpanWriteResult:
        safe_record = self._safe_record(record)
        try:
            start_trace = getattr(self._adapter, "start_trace")
            return await start_trace(safe_record)
        except Exception as exc:
            reason = str(exc)[:400] or type(exc).__name__
            logger.warning("AI root trace degraded trace=%s reason=%s", record.root_trace_id, reason)
            await self._notify_degraded(record.root_trace_id, reason)
            return SpanWriteResult(status="degraded", error=reason)

    async def end_trace(
        self,
        root_trace_id: str,
        *,
        output: Any = None,
        status: str = "OK",
    ) -> None:
        try:
            end_trace = getattr(self._adapter, "end_trace")
            await end_trace(
                root_trace_id,
                output=redact_payload(output),
                status=status,
            )
        except Exception as exc:
            reason = str(exc)[:400] or type(exc).__name__
            logger.warning("AI root trace close degraded trace=%s reason=%s", root_trace_id, reason)
            await self._notify_degraded(root_trace_id, reason)

    async def write_span(self, record: SpanRecord) -> SpanWriteResult:
        safe_record = self._safe_record(record)
        try:
            return await self._adapter.write_span(safe_record)
        except Exception as exc:
            reason = str(exc)[:400] or type(exc).__name__
            logger.warning(
                "AI observability degraded trace=%s agent_run=%s span=%s reason=%s",
                record.root_trace_id,
                record.agent_run_id,
                record.name,
                reason,
            )
            await self._notify_degraded(record.root_trace_id, reason)
            return SpanWriteResult(status="degraded", error=reason)

    @staticmethod
    def _safe_record(record: SpanRecord) -> SpanRecord:
        return record.model_copy(
            update={
                "input": redact_payload(record.input),
                "output": redact_payload(record.output),
                "error": redact_payload(record.error),
                "token_usage": redact_payload(record.token_usage),
                "cost": redact_payload(record.cost),
                "attributes": redact_payload(record.attributes),
            }
        )

    async def read_trace(self, trace_id: str) -> dict[str, Any]:
        try:
            return await self._adapter.read_trace(trace_id)
        except Exception as exc:
            reason = str(exc)[:400] or type(exc).__name__
            logger.warning("AI trace read degraded trace=%s reason=%s", trace_id, reason)
            return {"trace_id": trace_id, "status": "degraded", "spans": [], "error": reason}

    async def _notify_degraded(self, root_trace_id: str, reason: str) -> None:
        if self._on_degraded is None:
            return
        result = self._on_degraded(root_trace_id, reason)
        if inspect.isawaitable(result):
            await result


class DisabledObservabilityAdapter:
    async def start_trace(self, record: SpanRecord) -> SpanWriteResult:
        return SpanWriteResult(status="disabled")

    async def end_trace(self, root_trace_id: str, *, output: Any = None, status: str = "OK") -> None:
        return None

    async def write_span(self, record: SpanRecord) -> SpanWriteResult:
        return SpanWriteResult(status="disabled")

    async def read_trace(self, trace_id: str) -> dict[str, Any]:
        return {"trace_id": trace_id, "status": "disabled", "spans": []}


_default_service: Optional[ObservabilityService] = None


def get_observability_service() -> ObservabilityService:
    global _default_service
    if _default_service is not None:
        return _default_service

    from app.config import settings

    if settings.OBSERVABILITY_RUNTIME_CONTROL == "host-agent":
        from services.ai_runtime.observability.runtime_adapter import RuntimeObservabilityAdapter

        def factory():
            from services.ai_runtime.observability.mlflow_adapter import MLflowObservabilityAdapter
            return MLflowObservabilityAdapter(tracking_uri=settings.MLFLOW_TRACKING_URI,
                experiment_name=settings.MLFLOW_EXPERIMENT_NAME)

        adapter = RuntimeObservabilityAdapter(factory)
    elif settings.AI_OBSERVABILITY_ENABLED:
        from services.ai_runtime.observability.mlflow_adapter import MLflowObservabilityAdapter

        adapter: ObservabilityAdapter = MLflowObservabilityAdapter(
            tracking_uri=settings.MLFLOW_TRACKING_URI,
            experiment_name=settings.MLFLOW_EXPERIMENT_NAME,
        )
    else:
        adapter = DisabledObservabilityAdapter()
    _default_service = ObservabilityService(adapter=adapter)
    return _default_service
