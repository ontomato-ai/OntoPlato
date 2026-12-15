"""Canonical identity and configuration helpers for API data sources."""
from __future__ import annotations

from typing import Any, Mapping


API_SOURCE_TYPE = "http_api"
API_SOURCE_STORAGE = "api_source"
DEFAULT_API_PROVIDER_KEY = ""

# Provider keys are deliberately kept separate from the persisted datasource
# type.  This map only exists to read records created before the generic API
# connector was introduced.
LEGACY_API_SOURCE_TYPES = {
    "mingdao_hap_v3": "mingdao_hap_v3",
}
API_SOURCE_TYPE_ALIASES = {
    **LEGACY_API_SOURCE_TYPES,
    "api_source": "",
}

GENERIC_API_CONFIG_KEYS = frozenset({
    "provider_definition_id",
    "provider_definition_snapshot",
    "provider_key",
    "provider_version",
    "provider_config",
    "protocol",
    "request",
    "response",
    "pagination",
    "incremental",
    "timeout",
    "connect_timeout",
    "read_timeout",
    "verify_tls",
    "headers",
    "query",
    "body",
    "secret_ref",
    "has_secret",
    "description",
    "tags",
    "remark",
    "capabilities",
    # 资源绑定：用户在工作台选择的工作表/集合，结构识别与增量同步按此范围读取。
    "resource_id",
    "resource_ids",
})


def is_api_source_type(source_type: Any) -> bool:
    normalized = str(source_type or "").strip().lower()
    return normalized == API_SOURCE_TYPE or normalized in API_SOURCE_TYPE_ALIASES


def is_canonical_api_source_type(source_type: Any) -> bool:
    """Return whether a value names the stable API connector boundary.

    Legacy provider names remain readable through ``is_api_source_type`` and
    ``normalize_api_source_identity``.  They are intentionally not accepted
    by new write/control-plane entrypoints, otherwise a provider can leak back
    into the top-level datasource type contract.
    """
    return str(source_type or "").strip().lower() == API_SOURCE_TYPE


def is_legacy_api_source_type(source_type: Any) -> bool:
    """Return whether a value is a pre-generic API datasource alias."""
    return str(source_type or "").strip().lower() in LEGACY_API_SOURCE_TYPES


def provider_key_for_source(
    source_type: Any,
    config: Mapping[str, Any] | None = None,
    provider_key: Any = None,
) -> str:
    values = dict(config or {})
    normalized_type = str(source_type or "").strip().lower()
    explicit = str(provider_key or values.get("provider_key") or "").strip().lower()
    if explicit:
        return explicit
    if normalized_type in API_SOURCE_TYPE_ALIASES:
        return API_SOURCE_TYPE_ALIASES[normalized_type]
    return DEFAULT_API_PROVIDER_KEY


def _provider_config(values: Mapping[str, Any]) -> dict[str, Any]:
    nested = values.get("provider_config")
    if isinstance(nested, Mapping):
        return dict(nested)
    # Legacy provider records stored provider fields beside the connector
    # identity.  Move only non-generic keys into the provider namespace.
    return {
        str(key): value
        for key, value in values.items()
        if str(key) not in GENERIC_API_CONFIG_KEYS
    }


def normalize_api_source_identity(
    source_type: Any,
    config: Mapping[str, Any] | None = None,
    *,
    provider_key: Any = None,
) -> tuple[str, dict[str, Any]]:
    """Return the canonical ``http_api`` type and provider-scoped config.

    The function is intentionally side-effect free so it can be used by CRUD,
    control-plane previews, secret handling, and release planning alike.
    Non-API source types are returned unchanged.
    """
    normalized_type = str(source_type or "").strip().lower()
    values = dict(config or {})
    if not is_api_source_type(normalized_type):
        return normalized_type, values

    canonical = {
        key: value
        for key, value in values.items()
        if key in GENERIC_API_CONFIG_KEYS
        and key not in {"provider_key", "provider_version", "provider_config"}
    }
    selected_provider = provider_key_for_source(
        normalized_type,
        values,
        provider_key,
    )
    canonical["provider_key"] = selected_provider
    canonical["provider_version"] = str(
        values.get("provider_version") or "1.0.0"
    )
    canonical["protocol"] = str(values.get("protocol") or "rest_json")
    canonical["provider_config"] = _provider_config(values)
    return API_SOURCE_TYPE, canonical


def split_api_provider_config(
    source_type: Any,
    config: Mapping[str, Any] | None = None,
    *,
    provider_key: Any = None,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Return ``(provider_key, generic_config, provider_config)``."""
    _canonical_type, canonical = normalize_api_source_identity(
        source_type,
        config,
        provider_key=provider_key,
    )
    return (
        str(canonical.get("provider_key") or DEFAULT_API_PROVIDER_KEY),
        canonical,
        dict(canonical.get("provider_config") or {}),
    )


__all__ = [
    "API_SOURCE_STORAGE",
    "API_SOURCE_TYPE",
    "DEFAULT_API_PROVIDER_KEY",
    "LEGACY_API_SOURCE_TYPES",
    "API_SOURCE_TYPE_ALIASES",
    "is_api_source_type",
    "is_canonical_api_source_type",
    "is_legacy_api_source_type",
    "normalize_api_source_identity",
    "provider_key_for_source",
    "split_api_provider_config",
]
