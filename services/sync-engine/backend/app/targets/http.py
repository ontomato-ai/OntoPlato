"""Shared target endpoint validation for pluggable remote targets."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse


def http_endpoint_candidates(endpoint: str) -> list[str]:
    raw = str(endpoint or "").strip().rstrip("/")
    if not raw:
        return []
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https"}:
        return [raw] if is_valid_http_endpoint_host(raw) else []
    raw = raw.lstrip("/")
    if not is_valid_http_endpoint_host(f"//{raw}"):
        return []
    return [f"https://{raw}", f"http://{raw}"]


def is_valid_http_endpoint_host(value: str) -> bool:
    parsed = urlparse(value)
    hostname = parsed.hostname
    if not hostname:
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    if hostname.lower() == "localhost":
        return True
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return not hostname.isdigit()


__all__ = ["http_endpoint_candidates", "is_valid_http_endpoint_host"]
