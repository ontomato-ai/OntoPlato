"""Shared outbound HTTP response guardrails for API source readers."""
from __future__ import annotations

from typing import Any

from app.config import settings


class ResponseSizeLimitExceeded(ValueError):
    """响应体超过安全上限；与网络、HTTP 状态及 JSON 错误严格区分。"""


def read_bounded_response(response: Any) -> bytes:
    """Read a streamed response without buffering beyond the configured cap."""
    max_bytes = max(1, int(settings.API_SOURCE_MAX_RESPONSE_BYTES))
    content_length = response.headers.get("content-length")
    if content_length:
        try:
            declared = int(content_length)
        except ValueError:
            declared = None
        if declared is not None and declared > max_bytes:
            raise ResponseSizeLimitExceeded("API source response exceeds the configured size limit")
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > max_bytes:
            raise ResponseSizeLimitExceeded("API source response exceeds the configured size limit")
        chunks.append(chunk)
    return b"".join(chunks)


def raise_for_bounded_response(response: Any) -> None:
    max_bytes = max(1, int(settings.API_SOURCE_MAX_RESPONSE_BYTES))
    content_length = response.headers.get("content-length")
    if content_length:
        try:
            declared = int(content_length)
        except ValueError:
            declared = None
        if declared is not None and declared > max_bytes:
            raise ResponseSizeLimitExceeded("API source response exceeds the configured size limit")
    if len(response.content) > max_bytes:
        raise ResponseSizeLimitExceeded("API source response exceeds the configured size limit")
    if response.is_redirect:
        raise ValueError("API source redirects are not allowed")
    response.raise_for_status()


__all__ = ["ResponseSizeLimitExceeded", "raise_for_bounded_response", "read_bounded_response"]
