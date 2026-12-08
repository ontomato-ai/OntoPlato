"""Shared logging context and sensitive-value redaction."""

from __future__ import annotations

import logging
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Iterator


LOG_CONTEXT_FIELDS = (
    "request_id",
    "project_id",
    "conversation_id",
    "agent_run_id",
    "source_message_id",
    "task_id",
    "worker_id",
)

_CONTEXT: dict[str, ContextVar[str]] = {
    field: ContextVar(f"log_{field}", default="-")
    for field in LOG_CONTEXT_FIELDS
}

_AUTHORIZATION_PATTERN = re.compile(
    r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?)[^\s,;]+"
)
_SENSITIVE_FIELD_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|password|token|secret|cookie)\b(\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_OPENAI_KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9._-]+\b")
_CREDENTIAL_URL_PATTERN = re.compile(
    r"(?i)([a-z][a-z0-9+.-]*://[^:/\s]+:)[^@\s]+(@)"
)


def _safe_context_value(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return "-"
    return re.sub(r"[^A-Za-z0-9_.:@/-]", "_", text)[:180] or "-"


def redact_log_text(value: Any) -> str:
    """Redact common credentials without serializing structured payloads."""
    text = str(value or "")
    text = _AUTHORIZATION_PATTERN.sub(r"\1[REDACTED]", text)
    text = _SENSITIVE_FIELD_PATTERN.sub(r"\1\2[REDACTED]", text)
    text = _OPENAI_KEY_PATTERN.sub("[REDACTED]", text)
    return _CREDENTIAL_URL_PATTERN.sub(r"\1[REDACTED]\2", text)


def push_log_context(**values: Any) -> list[tuple[ContextVar[str], Token[str]]]:
    tokens: list[tuple[ContextVar[str], Token[str]]] = []
    for field, value in values.items():
        variable = _CONTEXT.get(field)
        if variable is None:
            continue
        tokens.append((variable, variable.set(_safe_context_value(value))))
    return tokens


def reset_log_context(tokens: list[tuple[ContextVar[str], Token[str]]]) -> None:
    for variable, token in reversed(tokens):
        variable.reset(token)


@contextmanager
def bind_log_context(**values: Any) -> Iterator[None]:
    tokens = push_log_context(**values)
    try:
        yield
    finally:
        reset_log_context(tokens)


class ContextAndRedactionFilter(logging.Filter):
    """Inject correlation fields and redact the rendered log message."""

    def __init__(self, service_name: str | None = None) -> None:
        super().__init__()
        self.service_name = _safe_context_value(
            service_name or os.getenv("SERVICE_ROLE") or "backend"
        )

    def filter(self, record: logging.LogRecord) -> bool:
        record.service_name = getattr(record, "service_name", self.service_name)
        for field, variable in _CONTEXT.items():
            current = getattr(record, field, None)
            setattr(record, field, _safe_context_value(current or variable.get()))
        record.msg = redact_log_text(record.getMessage())
        record.args = ()
        return True
