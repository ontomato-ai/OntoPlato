"""Shared validation for browser-facing SSO configuration."""

from __future__ import annotations

from ipaddress import ip_address
from urllib.parse import urlsplit, urlunsplit


# No shared secret ships with the source: every deployment must configure
# SSO_WENSHU_CLIENT_SECRET itself. The empty default makes the SSO endpoints
# fail closed until it is set.
DEFAULT_SSO_WENSHU_CLIENT_SECRET = ""
MIN_EXPLICIT_SSO_SECRET_LENGTH = 32

_INTERNAL_SERVICE_HOSTS = {
    "backend",
    "datagov-backend",
    "data-sync-backend",
    "datagov-data-sync-backend",
    "frontend",
    "datagov-frontend",
    "data-sync-frontend",
    "datagov-data-sync-frontend",
    "postgres",
    "redis",
    "mlflow",
    "license-adapter",
    "datagov-license-adapter",
    "host.docker.internal",
    "gateway.docker.internal",
}


class SsoConfigurationError(ValueError):
    """Raised when an SSO deployment value cannot be used safely."""


def _is_loopback_or_unspecified(host: str) -> bool:
    try:
        parsed = ip_address(host)
    except ValueError:
        return host in {"localhost", "localhost.localdomain"}
    return parsed.is_loopback or parsed.is_unspecified


def normalize_sso_frontend_base_url(value: str | None, *, allow_localhost: bool) -> str:
    """Return a stable browser URL and reject internal service endpoints."""

    raw = str(value or "").strip()
    if not raw:
        raise SsoConfigurationError("SSO_FRONTEND_BASE_URL is required")
    if any(character.isspace() for character in raw):
        raise SsoConfigurationError("SSO_FRONTEND_BASE_URL must not contain whitespace")

    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise SsoConfigurationError("SSO_FRONTEND_BASE_URL must use http or https")
    if parsed.username or parsed.password:
        raise SsoConfigurationError("SSO_FRONTEND_BASE_URL must not contain userinfo")
    if parsed.query or parsed.fragment:
        raise SsoConfigurationError("SSO_FRONTEND_BASE_URL must not contain query or fragment")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SsoConfigurationError("SSO_FRONTEND_BASE_URL contains an invalid port") from exc

    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        raise SsoConfigurationError("SSO_FRONTEND_BASE_URL must contain a hostname")
    if host in _INTERNAL_SERVICE_HOSTS:
        raise SsoConfigurationError(
            f"SSO_FRONTEND_BASE_URL must use the browser entrypoint, not internal host {host}"
        )
    if not allow_localhost and _is_loopback_or_unspecified(host):
        raise SsoConfigurationError(
            "SSO_FRONTEND_BASE_URL must not use localhost, loopback, or an unspecified address"
        )
    if not allow_localhost and "." not in host and ":" not in host:
        raise SsoConfigurationError(
            "SSO_FRONTEND_BASE_URL must use a real hostname or IP address in production"
        )

    normalized_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    netloc = normalized_host if port is None else f"{normalized_host}:{port}"
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme.lower(), netloc, path, "", ""))


def resolve_sso_frontend_base_url(
    configured_url: str | None,
    request_base_url: str | None,
    *,
    debug: bool,
) -> str:
    """Resolve the callback base without trusting request Host in production."""

    configured = str(configured_url or "").strip()
    if not configured and not debug:
        raise SsoConfigurationError(
            "SSO_FRONTEND_BASE_URL is required when DEBUG=false; set it to the browser entrypoint"
        )
    candidate = configured or str(request_base_url or "").strip()
    return normalize_sso_frontend_base_url(candidate, allow_localhost=debug)


def is_explicit_sso_client_secret(value: str | None) -> bool:
    """Return whether a secret is suitable for a non-development deployment."""

    secret = str(value or "").strip()
    if len(secret) < MIN_EXPLICIT_SSO_SECRET_LENGTH:
        return False
    if secret == DEFAULT_SSO_WENSHU_CLIENT_SECRET:
        return False
    if secret.startswith("CHANGE_ME_"):
        return False
    return True


def is_legacy_sso_client_secret(value: str | None) -> bool:
    """Return whether the value is the documented historical shared secret."""

    if not DEFAULT_SSO_WENSHU_CLIENT_SECRET:
        return False
    return str(value or "").strip() == DEFAULT_SSO_WENSHU_CLIENT_SECRET
