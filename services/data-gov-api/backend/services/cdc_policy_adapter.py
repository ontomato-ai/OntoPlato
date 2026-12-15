"""Translate governed source-change policy into CDC runtime options."""

from __future__ import annotations

from typing import Any, Mapping

from services.source_change_policy import resolve_source_change_policy
from services.source_capabilities import certify_capabilities


_DELETE_MODES = frozenset({"block", "ignore", "review", "tombstone", "auto_apply"})


def _text_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _first_configured(*values: Any) -> Any:
    """Keep explicit zero-valued guard settings instead of treating them as absent."""
    for value in values:
        if value is not None and value != "":
            return value
    return None


def resolve_cdc_runtime_options(
    project_policy: Mapping[str, Any] | None,
    datasource_config: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Return deterministic CDC safety options for a project/data source.

    Connector-specific values in ``datasource_config`` are explicit source
    overrides.  Otherwise the normalized ``sourceChange.data`` policy is the
    single source of truth for polling, deletion guards and inventory bounds.
    """

    source_config = dict(datasource_config or {})
    project = dict(project_policy or {})
    resolved, source_policy_revision = resolve_source_change_policy(project, source_config)
    data_policy = dict(resolved.get("data") or {})
    observation_policy = dict(resolved.get("observation") or {})
    buffer_window = (project.get("dataAccessDefaults") or {}).get("schemaBufferWindow", "2 小时")
    policy_interval = {"即时": 10, "1 小时": 30, "2 小时": 60, "1 天": 120}.get(buffer_window, 10)
    configured_capabilities = source_config.get("cdc_capabilities")
    if not isinstance(configured_capabilities, dict):
        configured_capabilities = source_config.get("capabilities")
    if not isinstance(configured_capabilities, dict):
        configured_capabilities = {}
    configured_identity = (
        data_policy.get("require_stable_identity", True)
        if source_config.get("cdc_require_stable_identity") is None
        else source_config.get("cdc_require_stable_identity")
    )
    if isinstance(configured_identity, str):
        require_stable_identity = configured_identity.strip().lower() not in {"", "0", "false", "no", "off"}
    else:
        require_stable_identity = bool(configured_identity)
    delete_mode = str(source_config.get("cdc_delete_mode") or data_policy.get("delete_mode") or "block").strip().lower()
    if delete_mode not in _DELETE_MODES:
        raise ValueError(f"data.delete_mode 不支持: {delete_mode}")
    capability_report = certify_capabilities(
        str(source_config.get("type") or source_config.get("connector_type") or ""),
        declared=configured_capabilities,
        context={
            "certified": bool(configured_capabilities.get("certified")),
            "certified_at": configured_capabilities.get("certified_at"),
            "schema_fingerprint": configured_capabilities.get("schema_fingerprint"),
        },
    )
    capability_report.update(dict(configured_capabilities))
    if not configured_capabilities.get("certified"):
        capability_report.update({
            "cursor_incremental": False,
            "native_cdc": False,
            "delete_events": False,
            "automatic_mode": "schema_only",
            "blocked_reason": "capability_not_certified",
        })
    return {
        "source_policy_revision": source_policy_revision,
        "source_change_enabled": bool(resolved.get("enabled", False)),
        "data_mode": str(data_policy.get("mode") or "disabled").strip().lower(),
        "watermark_field": str(
            source_config.get("cdc_watermark_field") or data_policy.get("watermark_field") or ""
        ).strip() or None,
        "stable_key_fields": _text_list(
            source_config.get("cdc_stable_key_fields") or data_policy.get("stable_key_fields")
        ),
        "tables": _text_list(source_config.get("cdc_tables") or observation_policy.get("include_tables")),
        "polling_interval_seconds": int(
            source_config.get("cdc_polling_interval")
            or data_policy.get("poll_interval_seconds")
            or observation_policy.get("interval_seconds")
            or policy_interval
        ),
        "overlap_seconds": max(0, int(_first_configured(
            source_config.get("cdc_overlap_seconds"), data_policy.get("overlap_seconds"), 300,
        ))),
        "safety_delay_seconds": max(0, int(_first_configured(
            source_config.get("cdc_safety_delay_seconds"), data_policy.get("safety_delay_seconds"), 0,
        ))),
        "delete_mode": delete_mode,
        "delete_confirmations": max(1, int(source_config.get("cdc_delete_confirmations") or data_policy.get("delete_confirmations") or 2)),
        "delete_max_count": max(0, int(_first_configured(
            source_config.get("cdc_delete_max_count"), data_policy.get("delete_max_count"), 1000,
        ))),
        "delete_max_ratio": max(0.0, float(_first_configured(
            source_config.get("cdc_delete_max_ratio"), data_policy.get("delete_max_ratio"), 20,
        ))),
        "require_stable_identity": require_stable_identity,
        "capabilities": {
            **capability_report,
            "source_policy_revision": source_policy_revision,
        },
        "inventory_page_size": max(1, int(source_config.get("cdc_inventory_page_size") or data_policy.get("inventory_page_size") or 1000)),
        "inventory_max_rows": max(1, int(source_config.get("cdc_inventory_max_rows") or data_policy.get("inventory_max_rows") or 100000)),
    }


__all__ = ["resolve_cdc_runtime_options"]
