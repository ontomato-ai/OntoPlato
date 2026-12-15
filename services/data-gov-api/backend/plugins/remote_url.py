"""Helpers for reaching host-run remote plugins from different runtimes."""
from __future__ import annotations

from urllib.parse import urlparse, urlunparse


def remote_localhost_candidates(base_url: str) -> list[str]:
    """Return connection candidates without changing the public plugin URL."""
    normalized = str(base_url or "").rstrip("/")
    if not normalized:
        return []
    candidates = [normalized]
    parsed = urlparse(normalized)
    if parsed.hostname in {"localhost", "127.0.0.1"}:
        netloc = parsed.netloc.replace(parsed.hostname, "host.docker.internal", 1)
        docker_host_url = urlunparse(parsed._replace(netloc=netloc)).rstrip("/")
        if docker_host_url not in candidates:
            candidates.append(docker_host_url)
    return candidates
