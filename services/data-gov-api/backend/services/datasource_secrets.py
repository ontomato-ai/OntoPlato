"""Secret-field policy shared by datasource persistence and serialization."""
from __future__ import annotations

from typing import Any, Mapping

from services.api_sources.identity import (
    API_SOURCE_TYPE,
    is_api_source_type,
    normalize_api_source_identity,
)


CONNECTOR_SECRET_FIELDS: dict[str, frozenset[str]] = {}


def connector_secret_fields(
    connector_type: str,
    *,
    connector_manager: Any | None = None,
) -> frozenset[str]:
    """Return secret keys declared by a connector's public form schema.

    Connector plugins are loaded at application startup, so hard-coding every
    future provider's token fields in this module would both leak policy drift
    and make new plugins unsafe by default.  Metadata is read lazily to avoid a
    module import cycle; the static map is only a compatibility fallback for
    built-ins whose metadata has not been registered yet.
    """
    normalized = str(connector_type or "").strip().lower()
    if is_api_source_type(normalized):
        # API credentials are declared by the project-scoped definition
        # snapshot. There is intentionally no global vendor/provider catalog
        # fallback: an API definition without a snapshot cannot be used for a
        # new datasource and must not cause arbitrary fields to be treated as
        # secrets.
        return CONNECTOR_SECRET_FIELDS.get(normalized, frozenset())
    manager = connector_manager
    if manager is None:
        try:
            from services.connector_manager import connector_manager as manager
        except Exception:
            manager = None
    if manager is not None:
        meta = getattr(manager, "_CONNECTOR_META", {}).get(normalized)
        fields = (meta or {}).get("form_schema", {}).get("fields", []) if isinstance(meta, dict) else []
        declared = {
            str(field.get("key") or "").strip()
            for field in fields
            if isinstance(field, dict)
            and field.get("key")
            and (field.get("secret") is True or field.get("write_only") is True)
        }
        if declared:
            return frozenset(declared)
    return CONNECTOR_SECRET_FIELDS.get(normalized, frozenset())


def split_secret_config(
    connector_type: str,
    config: Mapping[str, Any],
    *,
    connector_manager: Any | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    normalized = str(connector_type or "").strip().lower()
    if is_api_source_type(normalized):
        _canonical_type, canonical = normalize_api_source_identity(normalized, config)
        provider_key = str(canonical.get("provider_key") or "").strip().lower()
        snapshot = canonical.get("provider_definition_snapshot")
        fields = (
            (snapshot.get("form_schema") or {}).get("fields", [])
            if isinstance(snapshot, Mapping)
            else []
        )
        secret_fields = frozenset(
            str(field.get("key") or "").strip()
            for field in fields
            if isinstance(field, Mapping)
            and field.get("key")
            and (field.get("secret") is True or field.get("write_only") is True)
        )
        if not secret_fields:
            secret_fields = connector_secret_fields(provider_key, connector_manager=connector_manager)
        public_config = {
            key: value
            for key, value in canonical.items()
            if key not in {"secret_ref", "has_secret"}
        }
        provider_config = dict(canonical.get("provider_config") or {})
        secret_values: dict[str, Any] = {}
        for key in secret_fields:
            if provider_config.get(key) not in (None, ""):
                # Preserve JSON control values such as generic REST headers
                # while they are encrypted; stringifying them loses shape.
                secret_values[key] = provider_config[key]
            provider_config.pop(key, None)
        public_config["provider_config"] = provider_config
        return public_config, secret_values

    secret_fields = connector_secret_fields(connector_type, connector_manager=connector_manager)
    public_config: dict[str, Any] = {}
    secret_values: dict[str, Any] = {}
    for key, value in dict(config or {}).items():
        if key in {"secret_ref", "has_secret"}:
            continue
        if key in secret_fields:
            if value not in (None, ""):
                secret_values[key] = value
            continue
        public_config[key] = value
    return public_config, secret_values


def redact_datasource_config(connector_type: str, config: Mapping[str, Any]) -> dict[str, Any]:
    has_secret = bool(dict(config or {}).get("secret_ref") or dict(config or {}).get("has_secret", False))
    public_config, _ = split_secret_config(connector_type, config)
    if has_secret:
        public_config["has_secret"] = True
    return public_config
