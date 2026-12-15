"""本体管理器运行时契约。

This module contains deterministic, storage-independent rules shared by the
manager API and future application consumers.  It deliberately does not call
an LLM and never exposes provider credentials or executable source code.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from typing import Any, Iterable, Mapping


class OntologyBindingError(ValueError):
    """Raised when a consumer tries to bind an invalid ontology release."""


_SENSITIVE_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "authorization",
    "credential",
    "private_key",
    "api_key",
    "apikey",
    "access_key",
    "cookie",
    "source_code",
    "expression",
    "headers",
    "auth",
    "signature",
)
_ACTIVE_STATUSES = {"active", "published", "ready", "running"}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _content_hash(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _normal_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def _is_sensitive_key(value: Any) -> bool:
    normalized = _normal_key(value)
    return any(part in normalized for part in _SENSITIVE_KEY_PARTS)


def sanitize_invocation_payload(value: Any, *, _depth: int = 0) -> Any:
    """Return bounded, credential-free JSON suitable for an audit row."""

    if _depth > 8:
        return "<depth_limit>"
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if _is_sensitive_key(key):
                continue
            result[str(key)] = sanitize_invocation_payload(item, _depth=_depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [sanitize_invocation_payload(item, _depth=_depth + 1) for item in list(value)[:200]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str) and len(value) > 4096:
            return value[:4096] + "...<truncated>"
        return value
    return str(value)[:4096]


def _is_published_version(version: Any) -> bool:
    release_kind = str(getattr(version, "release_kind", "") or "").strip().lower()
    if release_kind:
        return release_kind == "published"
    details = getattr(version, "change_details", None)
    details = details if isinstance(details, Mapping) else {}
    snapshot_type = str(details.get("snapshot_type") or "").strip().lower()
    if snapshot_type:
        return snapshot_type == "published_release"
    return str(getattr(version, "status", "") or "").strip().lower() == "published"


def _version_project_id(version: Any) -> int:
    """Resolve project scope for legacy OntologyVersion rows.

    ``OntologyVersion`` predates the explicit project column and is scoped by
    its parent ``OntologyModel``.  New control-plane callers can provide a
    project_id directly, while older rows continue to work through the
    relationship loaded by the service layer.
    """

    direct = getattr(version, "project_id", None)
    if direct not in (None, ""):
        return int(direct)
    ontology = getattr(version, "ontology", None)
    nested = getattr(ontology, "project_id", None)
    if nested not in (None, ""):
        return int(nested)
    return -1


def validate_published_version_binding(version: Any, *, project_id: int, ontology_id: int) -> dict[str, Any]:
    """Validate and normalize a consumer's explicit ontology release binding."""

    if version is None:
        raise OntologyBindingError("必须绑定明确的已发布版本")
    if _version_project_id(version) != int(project_id):
        # OntologyVersion historically had no project_id column; callers must
        # first scope the row through its OntologyModel in that case.
        raise OntologyBindingError("本体版本不属于当前项目")
    if int(getattr(version, "ontology_id", -1) or -1) != int(ontology_id):
        raise OntologyBindingError("本体版本不属于当前本体")
    if not _is_published_version(version):
        raise OntologyBindingError("绑定的本体版本不是已发布版本")
    version_id = getattr(version, "id", None)
    version_name = str(getattr(version, "version", "") or "").strip()
    if version_id in (None, "") or not version_name:
        raise OntologyBindingError("已发布本体版本缺少稳定标识")
    return {
        "id": int(version_id),
        "version": version_name,
        "ontology_id": int(ontology_id),
        "project_id": int(project_id),
    }


def build_impact_summary(
    *,
    ontology_id: int,
    version_id: int,
    bindings: Iterable[Mapping[str, Any]] = (),
    blueprints: Iterable[Mapping[str, Any]] = (),
    invocations: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build a compact, deterministic consumer/usage impact projection."""

    binding_rows = [dict(item) for item in bindings if isinstance(item, Mapping)]
    blueprint_rows = [dict(item) for item in blueprints if isinstance(item, Mapping)]
    invocation_rows = [dict(item) for item in invocations if isinstance(item, Mapping)]
    active_bindings = [item for item in binding_rows if str(item.get("status") or "").lower() in _ACTIVE_STATUSES]
    consumer_keys = sorted({str(item.get("consumer_key") or "").strip() for item in active_bindings if item.get("consumer_key")})
    blueprint_keys = sorted({str(item.get("blueprint_key") or "").strip() for item in blueprint_rows if item.get("blueprint_key")})
    capability_counter: Counter[tuple[str, str]] = Counter()
    for item in invocation_rows:
        kind = str(item.get("capability_kind") or item.get("kind") or "").strip().lower()
        key = str(item.get("capability_key") or item.get("key") or "").strip()
        if kind and key:
            capability_counter[(kind, key)] += 1
    capabilities = [
        {"kind": kind, "key": key, "count": count}
        for (kind, key), count in sorted(capability_counter.items())
    ]
    return {
        "ontology_version": {"id": int(version_id), "ontology_id": int(ontology_id)},
        "active_consumer_count": len(consumer_keys),
        "consumer_keys": consumer_keys,
        "blueprint_keys": blueprint_keys,
        "invocation_count": len(invocation_rows),
        "capabilities": capabilities,
    }


def validate_blueprint_definition(definition: Any, *, registry_package: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate the portable page/capability shape of an app blueprint."""

    if not isinstance(definition, Mapping):
        raise OntologyBindingError("应用蓝图定义必须是 JSON 对象")
    from services.ontology_action_view import ACTION_VIEW, validate_view

    if definition.get("schema_version") == ACTION_VIEW:
        return validate_view(definition, registry_package)
    payload = sanitize_invocation_payload(dict(definition))
    pages = payload.get("pages")
    if pages is None:
        pages = []
        payload["pages"] = pages
    if not isinstance(pages, list):
        raise OntologyBindingError("应用蓝图 pages 必须是数组")
    page_keys: set[str] = set()
    object_keys: set[str] = set()
    capability_keys: set[tuple[str, str]] = set()
    if registry_package:
        snapshot = registry_package.get("snapshot") if isinstance(registry_package, Mapping) else {}
        snapshot = snapshot if isinstance(snapshot, Mapping) else {}
        for collection_name in ("classes", "entities", "objects"):
            for item in snapshot.get(collection_name) or []:
                if isinstance(item, Mapping):
                    key = str(item.get("entity_key") or item.get("class_name") or item.get("name_en") or "").strip()
                    if key:
                        object_keys.add(key)
        capabilities = registry_package.get("capabilities") if isinstance(registry_package, Mapping) else {}
        for kind in ("actions", "functions"):
            for item in (capabilities or {}).get(kind, []) if isinstance(capabilities, Mapping) else []:
                if isinstance(item, Mapping):
                    key = str(item.get(f"{kind[:-1]}_key") or "").strip()
                    if key:
                        capability_keys.add((kind[:-1], key))
    for page in pages:
        if not isinstance(page, Mapping):
            raise OntologyBindingError("应用蓝图页面必须是对象")
        page_key = str(page.get("key") or "").strip()
        if not page_key or page_key in page_keys:
            raise OntologyBindingError("应用蓝图页面必须有唯一 key")
        page_keys.add(page_key)
        object_key = str(page.get("object_key") or page.get("entity_key") or "").strip()
        if object_key:
            if object_keys and object_key not in object_keys:
                raise OntologyBindingError(f"应用蓝图引用了未发布对象: {object_key}")
            object_keys.add(object_key)
        for capability in page.get("capabilities") or []:
            if not isinstance(capability, Mapping):
                raise OntologyBindingError("蓝图 capability 引用必须是对象")
            kind = str(capability.get("kind") or "").strip().lower()
            key = str(capability.get("key") or capability.get("action_key") or capability.get("function_key") or "").strip()
            if kind not in {"action", "function"} or not key:
                raise OntologyBindingError("蓝图 capability 引用必须包含 action/function kind 和 key")
            if capability_keys and (kind, key) not in capability_keys:
                raise OntologyBindingError(f"应用蓝图引用了未发布能力: {kind}:{key}")
    payload.setdefault("schema_version", "app-blueprint/v1")
    return payload


def build_blueprint_version_contract(
    *,
    blueprint_key: str,
    version_no: int,
    ontology_version_id: int,
    definition: Mapping[str, Any],
) -> dict[str, Any]:
    """Create a portable, content-addressed blueprint version contract."""

    normalized = validate_blueprint_definition(definition)
    semantic = {
        "contract_version": "app-blueprint/v1",
        "blueprint_key": str(blueprint_key),
        "version_no": int(version_no),
        "ontology_version_id": int(ontology_version_id),
        "definition": normalized,
    }
    return {
        **semantic,
        "content_hash": _content_hash(semantic),
        "status": "draft",
    }


def capability_contract_from_row(row: Any, *, kind: str) -> dict[str, Any]:
    """Project a live ORM capability into the release-comparison contract."""

    fields = (
        ("action_key", "name_zh", "name_en", "description", "input_schema", "preconditions", "effects", "permission_policy", "execution_binding", "status", "risk_level", "requires_confirmation")
        if kind == "action"
        else ("function_key", "name_zh", "name_en", "description", "input_schema", "output_schema", "purity", "data_scope", "permission_policy", "execution_binding", "execution_mode", "published_version_id", "status")
    )
    return sanitize_invocation_payload({field: getattr(row, field, None) for field in fields})


__all__ = [
    "OntologyBindingError",
    "build_blueprint_version_contract",
    "build_impact_summary",
    "capability_contract_from_row",
    "sanitize_invocation_payload",
    "validate_blueprint_definition",
    "validate_published_version_binding",
]
