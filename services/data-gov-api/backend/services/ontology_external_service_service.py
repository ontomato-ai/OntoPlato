"""Shared contracts for externally consumed published ontology services.

This module deliberately owns only public projections and API-client scope
policy.  Version selection and consumer-binding gates stay in the ontology
manager/service catalog, so REST, MCP, and distribution adapters cannot grow
their own ontology fact source.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


REGISTRY_READ_SCOPE = "ontology.registry.read"
SERVICE_READ_SCOPE = "ontology.services.read"
SERVICE_INVOKE_SCOPE = "ontology.services.invoke"
ACTION_CONFIRM_SCOPE = "ontology.services.action.confirm"

CONSUMER_SERVICE_SCOPES = (
    REGISTRY_READ_SCOPE,
    SERVICE_READ_SCOPE,
    SERVICE_INVOKE_SCOPE,
    ACTION_CONFIRM_SCOPE,
)


def normalize_consumer_service_scopes(values: Iterable[Any] | None) -> list[str]:
    """Accept only scopes that are meaningful at the ontology service edge."""

    allowed = set(CONSUMER_SERVICE_SCOPES)
    result: list[str] = []
    for item in values or []:
        scope = str(item or "").strip()
        if not scope or scope in result:
            continue
        if scope not in allowed:
            raise ValueError(f"不允许为本体消费方授予 Scope：{scope}")
        result.append(scope)
    if not result:
        raise ValueError("至少选择一个本体服务 Scope")
    if ACTION_CONFIRM_SCOPE in result and SERVICE_INVOKE_SCOPE not in result:
        raise ValueError("Action 确认 Scope 必须同时授予能力调用 Scope")
    return result


def build_consumer_context(binding: Any) -> dict[str, Any]:
    """Project one active binding without leaking manager-only metadata."""

    if isinstance(binding, Mapping):
        value = binding.get
    else:
        value = lambda key, default=None: getattr(binding, key, default)
    return {
        "consumer_key": str(value("consumer_key") or ""),
        "environment_key": str(value("environment_key") or "default"),
        "ontology_version_id": int(value("ontology_version_id") or 0),
    }


def project_external_registry_package(package: Mapping[str, Any], *, binding: Any) -> dict[str, Any]:
    """Attach only the requesting consumer context to an immutable package."""

    payload = dict(package or {})
    payload["consumer"] = build_consumer_context(binding)
    return payload


__all__ = [
    "ACTION_CONFIRM_SCOPE",
    "CONSUMER_SERVICE_SCOPES",
    "REGISTRY_READ_SCOPE",
    "SERVICE_INVOKE_SCOPE",
    "SERVICE_READ_SCOPE",
    "build_consumer_context",
    "normalize_consumer_service_scopes",
    "project_external_registry_package",
]
