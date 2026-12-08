"""HTTP request lifecycle logging without request or response bodies."""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any

from starlette.datastructures import Headers, MutableHeaders

from app.logging_context import bind_log_context
from app.log_config import get_logger


logger = get_logger(__name__)
_PROJECT_PATH_PATTERN = re.compile(r"/(?:project|projects)/(\d+)(?:/|$)")
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _request_id(headers: Headers) -> str:
    candidate = str(headers.get("x-request-id") or "").strip()
    if candidate and _REQUEST_ID_PATTERN.fullmatch(candidate):
        return candidate
    return f"req_{uuid.uuid4().hex}"


def _project_id(path: str, headers: Headers) -> str:
    header_value = str(headers.get("x-project-id") or "").strip()
    if header_value.isdigit():
        return header_value
    match = _PROJECT_PATH_PATTERN.search(path)
    return match.group(1) if match else "-"


class RequestLoggingMiddleware:
    """Log one completion row per HTTP request and full stacks for crashes."""

    def __init__(self, app: Any, *, slow_request_ms: int = 2000) -> None:
        self.app = app
        self.slow_request_ms = max(int(slow_request_ms), 1)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        request_id = _request_id(headers)
        path = str(scope.get("path") or "/")
        method = str(scope.get("method") or "UNKNOWN")
        project_id = _project_id(path, headers)
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status_code = 500
        log_extra = {"request_id": request_id, "project_id": project_id}

        async def send_with_request_id(message: dict) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status") or 500)
                mutable = MutableHeaders(scope=message)
                mutable["X-Request-ID"] = request_id
            await send(message)

        with bind_log_context(request_id=request_id, project_id=project_id):
            logger.debug(
                "http_request_started method=%s path=%s",
                method,
                path,
                extra=log_extra,
            )
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception as exc:
                route = scope.get('route')
                log_extra.update(diagnostic_route=scope.get('diagnostic_proxy_module') or getattr(route, 'name', None), diagnostic_http_status=500)
                duration_ms = round((time.perf_counter() - started) * 1000)
                logger.exception(
                    "http_request_failed method=%s path=%s duration_ms=%s error_type=%s",
                    method,
                    path,
                    duration_ms,
                    type(exc).__name__,
                    extra=log_extra,
                )
                raise
            else:
                duration_ms = round((time.perf_counter() - started) * 1000)
                level = logging.INFO
                if status_code >= 500:
                    level = logging.ERROR
                    route = scope.get('route')
                    log_extra.update(diagnostic_route=scope.get('diagnostic_proxy_module') or getattr(route, 'name', None), diagnostic_http_status=status_code)
                elif status_code >= 400 or duration_ms >= self.slow_request_ms:
                    level = logging.WARNING
                route = scope.get("route")
                operation = scope.get("diagnostic_proxy_module") or getattr(route, "name", None) or "-"
                if level == logging.INFO and method in {"GET", "HEAD"} and path in {
                    "/health", "/api/v1/health", "/api/v1/notifications/unread-count",
                    "/api/v1/notifications/statistics",
                }:
                    level = logging.DEBUG
                logger.log(
                    level,
                    "http_request_completed method=%s path=%s status_code=%s duration_ms=%s operation=%s",
                    method,
                    path,
                    status_code,
                    duration_ms,
                    operation,
                    extra=log_extra,
                )
