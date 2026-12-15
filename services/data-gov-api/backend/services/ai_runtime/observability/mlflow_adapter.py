"""Local MLflow Tracing adapter behind platform-owned contracts."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import threading
from typing import Any, Optional

from services.ai_runtime.observability.contracts import SpanRecord, SpanWriteResult


logger = logging.getLogger(__name__)


class MLflowObservabilityAdapter:
    def __init__(
        self,
        *,
        tracking_uri: str,
        experiment_name: str,
        mlflow_module: Optional[Any] = None,
        tracing_client: Optional[Any] = None,
    ) -> None:
        use_default_tracing_client = mlflow_module is None
        if mlflow_module is None:
            import mlflow as mlflow_module  # type: ignore[no-redef]

        self._mlflow = mlflow_module
        self._tracing_client = tracing_client
        self._use_default_tracing_client = use_default_tracing_client
        self._tracking_uri = tracking_uri
        self._experiment_name = experiment_name
        self._resolved_experiment_name: Optional[str] = None
        self._configured = False
        self._configure_lock = threading.Lock()
        self._root_spans: dict[str, Any] = {}
        self._root_lock = threading.RLock()

    async def start_trace(self, record: SpanRecord) -> SpanWriteResult:
        return await asyncio.to_thread(self._start_trace_sync, record)

    async def end_trace(
        self,
        root_trace_id: str,
        *,
        output: Any = None,
        status: str = "OK",
    ) -> None:
        await asyncio.to_thread(
            self._end_trace_sync,
            root_trace_id,
            output,
            status,
        )

    async def write_span(self, record: SpanRecord) -> SpanWriteResult:
        return await asyncio.to_thread(self._write_span_sync, record)

    async def read_trace(self, trace_id: str) -> dict[str, Any]:
        return await asyncio.to_thread(self._read_trace_sync, trace_id)

    def _configure(self) -> None:
        """Configure MLflow once per adapter.

        MLflow 3.x ``set_experiment`` resets its tracer provider when the provider is
        already initialized. Calling this for every span (the previous behavior)
        therefore creates a fresh OTel BatchSpanProcessor + MLflow
        AsyncTraceExportQueue per span, and those threads are never closed. In the
        long-lived AI Celery worker this leaked thousands of threads and exhausted
        the container pids limit (2026-11-07 conv_101f27d45e32 shell EAGAIN).
        """

        if self._configured:
            return
        with self._configure_lock:
            if self._configured:
                return
            self._mlflow.set_tracking_uri(self._tracking_uri)
            if self._resolved_experiment_name is None:
                self._resolved_experiment_name = self._resolve_experiment_name()
            self._mlflow.set_experiment(self._resolved_experiment_name)
            self._configured = True

    def _resolve_experiment_name(self) -> str:
        get_experiment = getattr(self._mlflow, "get_experiment_by_name", None)
        if not callable(get_experiment):
            return self._experiment_name
        experiment = get_experiment(self._experiment_name)
        artifact_location = str(getattr(experiment, "artifact_location", "") or "")
        if not _is_client_local_artifact_location(artifact_location):
            return self._experiment_name
        proxied_name = f"{self._experiment_name}-proxied"
        logger.warning(
            "MLflow experiment uses a client-local artifact root; switching to proxied experiment name=%s",
            proxied_name,
        )
        return proxied_name

    def _write_span_sync(self, record: SpanRecord) -> SpanWriteResult:
        self._configure()
        attributes = self._attributes(record)
        with self._root_lock:
            parent_span = self._root_spans.get(record.root_trace_id)
        if parent_span is not None:
            span = self._mlflow.start_span_no_context(
                name=record.name,
                span_type=str(record.span_kind).upper(),
                parent_span=parent_span,
                inputs=record.input,
                attributes=_string_attributes(attributes),
            )
            output = self._span_output(record)
            span.end(
                outputs=output,
                attributes=attributes,
                status="ERROR" if record.status == "error" else "OK",
            )
            return SpanWriteResult(
                status="available",
                mlflow_trace_id=str(getattr(span, "trace_id", "") or "") or None,
                mlflow_span_id=str(getattr(span, "span_id", "") or "") or None,
            )

        with self._mlflow.start_span(
            name=record.name,
            span_type=str(record.span_kind).upper(),
            attributes=attributes,
        ) as span:
            if record.input is not None:
                span.set_inputs(record.input)
            output = self._span_output(record)
            if output is not None:
                span.set_outputs(output)
            span.set_attributes(attributes)
            return SpanWriteResult(
                status="available",
                mlflow_trace_id=str(getattr(span, "trace_id", "") or "") or None,
                mlflow_span_id=str(getattr(span, "span_id", "") or "") or None,
            )

    def _start_trace_sync(self, record: SpanRecord) -> SpanWriteResult:
        self._configure()
        with self._root_lock:
            existing = self._root_spans.get(record.root_trace_id)
            if existing is not None:
                return SpanWriteResult(
                    status="available",
                    mlflow_trace_id=str(getattr(existing, "trace_id", "") or "") or None,
                    mlflow_span_id=str(getattr(existing, "span_id", "") or "") or None,
                )
            span = self._mlflow.start_span_no_context(
                name=record.name,
                span_type=str(record.span_kind).upper(),
                inputs=record.input,
                attributes=_string_attributes(self._attributes(record)),
            )
            self._root_spans[record.root_trace_id] = span
        return SpanWriteResult(
            status="available",
            mlflow_trace_id=str(getattr(span, "trace_id", "") or "") or None,
            mlflow_span_id=str(getattr(span, "span_id", "") or "") or None,
        )

    def _end_trace_sync(self, root_trace_id: str, output: Any, status: str) -> None:
        with self._root_lock:
            span = self._root_spans.pop(root_trace_id, None)
        if span is not None:
            span.end(outputs=output, status=status)

    @staticmethod
    def _span_output(record: SpanRecord) -> Any:
        output = record.output
        if record.error is not None:
            if isinstance(output, dict):
                return {**output, "error": record.error}
            return {"output": output, "error": record.error}
        return output

    @staticmethod
    def _attributes(record: SpanRecord) -> dict[str, Any]:
        attributes = {
            "root_trace_id": record.root_trace_id,
            "agent_run_id": record.agent_run_id,
            "span_kind": record.span_kind,
            "status": record.status,
            "iteration_index": record.iteration_index,
            **record.attributes,
            **record.token_usage,
            **{f"cost_{key}": value for key, value in record.cost.items()},
        }
        optional_attributes = {
            "parent_span_id": record.parent_span_id,
            "project_id": record.project_id,
            "conversation_id": record.conversation_id,
            "turn_id": record.turn_id,
            "source_message_id": record.source_message_id,
            "execution_id": record.execution_id,
            "model": record.model,
            "provider": record.provider,
            "tool_key": record.tool_key,
            "started_at": record.started_at,
            "ended_at": record.ended_at,
            "duration_ms": record.duration_ms,
        }
        attributes.update({key: value for key, value in optional_attributes.items() if value is not None})
        return attributes

    def _read_trace_sync(self, trace_id: str) -> dict[str, Any]:
        self._configure()
        partial_trace = self._read_partial_store_trace(trace_id)
        if partial_trace is not None:
            return partial_trace
        trace_error: Exception | None = None
        try:
            trace = self._get_trace_with_flush(trace_id)
        except Exception as exc:  # pragma: no cover - backend-specific failure
            trace = None
            trace_error = exc

        normalized = _trace_to_dict(trace, fallback_trace_id=trace_id)
        artifact_trace = self._read_artifact_trace(trace_id)
        if artifact_trace is not None and (
            len(artifact_trace.get("spans") or []) > len(normalized.get("spans") or [])
            or not normalized.get("spans")
        ):
            return artifact_trace
        if trace_error is not None and not normalized.get("spans"):
            raise trace_error
        return normalized

    def _get_trace_with_flush(self, trace_id: str) -> Any:
        get_trace = getattr(self._mlflow, "get_trace")
        try:
            return get_trace(trace_id, flush=True)
        except TypeError as exc:
            # Keep the adapter usable with older MLflow clients whose get_trace
            # does not expose the flush keyword yet.
            if "flush" not in str(exc).lower():
                raise
            return get_trace(trace_id)

    def _read_partial_store_trace(self, trace_id: str) -> dict[str, Any] | None:
        """Read completed spans even when MLflow has not materialized traces.json."""
        client = self._get_tracing_client()
        store = getattr(client, "store", None) if client is not None else None
        get_trace = getattr(store, "get_trace", None)
        if not callable(get_trace):
            return None
        try:
            trace = get_trace(trace_id, allow_partial=True)
            normalized = _trace_to_dict(trace, fallback_trace_id=trace_id)
            if normalized.get("spans"):
                normalized.setdefault("read_mode", "partial")
                return normalized
        except Exception:  # pragma: no cover - MLflow store/version specific
            logger.warning(
                "MLflow partial trace read failed trace=%s",
                trace_id,
                exc_info=True,
            )
        return None

    def _read_artifact_trace(self, trace_id: str) -> dict[str, Any] | None:
        client = self._get_tracing_client()
        if client is None:
            return None
        try:
            trace_info = client.get_trace_info(trace_id)
            trace_data = client._download_trace_data(trace_info)
            return _trace_data_to_dict(
                trace_data,
                trace_id=_trace_info_id(trace_info, fallback_trace_id=trace_id),
            )
        except Exception:  # pragma: no cover - MLflow store/version specific
            logger.warning(
                "MLflow artifact trace read failed trace=%s",
                trace_id,
                exc_info=True,
            )
            return None

    def _get_tracing_client(self) -> Any | None:
        if self._tracing_client is not None:
            return self._tracing_client
        if not self._use_default_tracing_client:
            return None
        try:
            from mlflow.tracing.client import TracingClient

            self._tracing_client = TracingClient(tracking_uri=self._tracking_uri)
        except Exception:  # pragma: no cover - optional MLflow client surface
            logger.warning("MLflow TracingClient is unavailable", exc_info=True)
            return None
        return self._tracing_client


def _trace_to_dict(trace: Any, *, fallback_trace_id: str) -> dict[str, Any]:
    if isinstance(trace, dict):
        return _normalize_trace_dict(trace, fallback_trace_id=fallback_trace_id)
    for method_name in ("model_dump", "to_dict"):
        method = getattr(trace, method_name, None)
        if callable(method):
            value = method()
            if isinstance(value, dict):
                return _normalize_trace_dict(value, fallback_trace_id=fallback_trace_id)
    to_json = getattr(trace, "to_json", None)
    if callable(to_json):
        value = json.loads(to_json())
        if isinstance(value, dict):
            return _normalize_trace_dict(value, fallback_trace_id=fallback_trace_id)
    info = getattr(trace, "info", None)
    data = getattr(trace, "data", None)
    return {
        "trace_id": str(getattr(info, "trace_id", "") or fallback_trace_id),
        "spans": [_span_to_dict(item) for item in (getattr(data, "spans", None) or [])],
    }


def _trace_data_to_dict(trace_data: Any, *, trace_id: str) -> dict[str, Any]:
    spans = getattr(trace_data, "spans", None)
    if not isinstance(spans, list):
        return {"trace_id": trace_id, "spans": []}
    normalized: list[dict[str, Any]] = []
    for span in spans:
        raw = span
        to_dict = getattr(span, "to_dict", None)
        if callable(to_dict):
            try:
                raw = to_dict()
            except Exception:
                raw = span
        if isinstance(raw, dict) and (
            "start_time_unix_nano" in raw
            or "end_time_unix_nano" in raw
            or "attributes" in raw
        ):
            normalized.append(_mlflow_v3_span_to_dict(raw))
        else:
            normalized.append(_span_to_dict(raw))
    return {"trace_id": trace_id, "spans": normalized}


def _trace_info_id(trace_info: Any, *, fallback_trace_id: str) -> str:
    if isinstance(trace_info, dict):
        return str(trace_info.get("trace_id") or fallback_trace_id)
    return str(getattr(trace_info, "trace_id", "") or fallback_trace_id)


def _normalize_trace_dict(value: dict[str, Any], *, fallback_trace_id: str) -> dict[str, Any]:
    if isinstance(value.get("spans"), list):
        return {
            **value,
            "spans": [
                _span_to_dict(span) if isinstance(span, dict) else span
                for span in value["spans"]
            ],
        }

    info = value.get("info") if isinstance(value.get("info"), dict) else {}
    data = value.get("data") if isinstance(value.get("data"), dict) else {}
    if not data and isinstance(info.get("data"), dict):
        data = info["data"]
    spans = data.get("spans") if isinstance(data.get("spans"), list) else []
    if not info and not spans:
        return value
    return {
        "trace_id": str(value.get("trace_id") or info.get("trace_id") or fallback_trace_id),
        "spans": [_mlflow_v3_span_to_dict(span) for span in spans if isinstance(span, dict)],
    }


def _mlflow_v3_span_to_dict(span: dict[str, Any]) -> dict[str, Any]:
    raw_attributes = span.get("attributes") if isinstance(span.get("attributes"), dict) else {}
    span_type = (
        span.get("span_type")
        or span.get("type")
        or _decode_json_value(raw_attributes.get("mlflow.spanType"))
        or _decode_json_value(raw_attributes.get("span_kind"))
    )
    status_payload = span.get("status")
    if isinstance(status_payload, dict):
        status_code = str(status_payload.get("code") or "")
        status_message = str(status_payload.get("message") or "") or None
    else:
        status_code = str(status_payload or "")
        status_message = None
    normalized_status = (
        "error"
        if "ERROR" in status_code.upper()
        else "completed" if "OK" in status_code.upper() else status_code.lower() or None
    )
    start_time = span.get("start_time") or span.get("start_time_unix_nano")
    end_time = span.get("end_time") or span.get("end_time_unix_nano")
    duration_ms = span.get("duration_ms")
    if duration_ms is None and isinstance(start_time, (int, float)) and isinstance(end_time, (int, float)):
        duration_ms = max(float(end_time) - float(start_time), 0.0) / 1_000_000
    attributes = {
        str(key): _decode_json_value(raw_value)
        for key, raw_value in raw_attributes.items()
        if not str(key).startswith("mlflow.")
    }
    return {
        "span_id": normalize_span_id(span.get("span_id")),
        "parent_span_id": normalize_span_id(
            span.get("parent_span_id") or span.get("parent_id")
        ),
        "name": span.get("name"),
        "span_type": str(span_type or "") or None,
        "status": normalized_status,
        "start_time": start_time,
        "end_time": end_time,
        "duration_ms": duration_ms,
        "inputs": span.get("inputs") if "inputs" in span else _decode_json_value(raw_attributes.get("mlflow.spanInputs")),
        "outputs": span.get("outputs") if "outputs" in span else _decode_json_value(raw_attributes.get("mlflow.spanOutputs")),
        "attributes": attributes,
        "error": status_message if normalized_status == "error" else None,
    }


def _decode_json_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _is_client_local_artifact_location(value: str) -> bool:
    normalized = str(value or "").strip().lower()
    return normalized.startswith("/") or normalized.startswith("file:")


def _span_to_dict(span: Any) -> dict[str, Any]:
    if isinstance(span, dict):
        normalized = dict(span)
        normalized["span_id"] = normalize_span_id(span.get("span_id"))
        if "parent_span_id" in span or "parent_id" in span:
            normalized["parent_span_id"] = normalize_span_id(
                span.get("parent_span_id") or span.get("parent_id")
            )
        return normalized
    for method_name in ("model_dump", "to_dict"):
        method = getattr(span, method_name, None)
        if callable(method):
            value = method()
            if isinstance(value, dict):
                return value
    return {
        "span_id": normalize_span_id(getattr(span, "span_id", "")),
        "parent_span_id": normalize_span_id(getattr(span, "parent_id", "")),
        "name": str(getattr(span, "name", "") or ""),
        "span_type": str(getattr(span, "span_type", "") or ""),
        "inputs": getattr(span, "inputs", None),
        "outputs": getattr(span, "outputs", None),
        "attributes": getattr(span, "attributes", None) or {},
    }


def normalize_span_id(value: Any) -> str | None:
    """Return MLflow span IDs in the platform's canonical lowercase hex form."""
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) == 16 and all(character in "0123456789abcdefABCDEF" for character in text):
        return text.lower()
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return text
    if len(decoded) != 8:
        return text
    canonical = base64.b64encode(decoded).decode("ascii")
    if canonical.rstrip("=") != text.rstrip("="):
        return text
    return decoded.hex()


def _string_attributes(attributes: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in attributes.items():
        if isinstance(value, str):
            result[str(key)] = value
        elif value is None:
            continue
        elif isinstance(value, (int, float, bool)):
            result[str(key)] = str(value)
        else:
            result[str(key)] = json.dumps(value, ensure_ascii=False, default=str)
    return result
