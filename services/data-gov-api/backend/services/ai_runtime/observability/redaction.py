"""Recursive, pre-persistence secret redaction for technical traces."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any


REDACTED = "[REDACTED]"
_SENSITIVE_KEYS = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "client_secret",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "id_token",
    "authorization",
    "proxy_authorization",
    "cookie",
    "set_cookie",
    "private_key",
    "encryption_key",
}
_URI_KEYS = {
    "connection_uri",
    "connection_url",
    "database_url",
    "dsn",
    "redis_url",
}
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
    re.IGNORECASE | re.DOTALL,
)
_AUTH_RE = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_URI_AUTHORITY_RE = re.compile(r"([^:/\s]+:)([^@/\s]+)(@)")
_SCHEME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+.-")


def _redact_uri_credentials(value: str) -> str:
    # Search delimiters first: an unanchored scheme regex retries every suffix of
    # a long ordinary business value (quadratic for a 1 MiB CLOB).
    parts: list[str] = []
    consumed = 0
    search_from = 0
    while (delimiter := value.find("://", search_from)) >= 0:
        search_from = delimiter + 3
        start = delimiter
        while start > consumed and value[start - 1] in _SCHEME_CHARS:
            start -= 1
        while start < delimiter and not ("A" <= value[start] <= "Z" or "a" <= value[start] <= "z"):
            start += 1
        if start == delimiter:
            continue
        authority = _URI_AUTHORITY_RE.match(value, delimiter + 3)
        if authority is None:
            continue
        secret_start, secret_end = authority.span(2)
        parts.extend((value[consumed:secret_start], REDACTED))
        consumed = secret_end
        search_from = authority.end()
    return "".join((*parts, value[consumed:])) if parts else value


def redact_payload(value: Any, *, _key: str = "", _depth: int = 0) -> Any:
    if _depth > 20:
        return "[TRUNCATED]"
    normalized_key = _normalize_key(_key)
    if normalized_key in _SENSITIVE_KEYS:
        return REDACTED
    if isinstance(value, Mapping):
        return {
            str(key): redact_payload(item, _key=str(key), _depth=_depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [redact_payload(item, _depth=_depth + 1) for item in value]
    if hasattr(value, "model_dump"):
        return redact_payload(value.model_dump(), _key=_key, _depth=_depth + 1)
    if isinstance(value, str):
        if normalized_key in _URI_KEYS:
            return _redact_string(value)
        return _redact_string(value)
    return value


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key or "").strip().lower()).strip("_")


def _redact_string(value: str) -> str:
    redacted = _PRIVATE_KEY_RE.sub(REDACTED, value)
    redacted = _AUTH_RE.sub(lambda match: f"{match.group(1)} {REDACTED}", redacted)
    redacted = _redact_uri_credentials(redacted)
    return redacted
