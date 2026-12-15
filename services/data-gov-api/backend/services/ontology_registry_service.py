"""Versioned, read-only ontology registry projection.

The registry is the boundary consumed by applications and external systems.
It deliberately projects the published semantic snapshot and capability
contracts instead of exposing ORM rows or executable Function source code.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable


REGISTRY_CONTRACT_VERSION = "ontology-registry/v1"


class OntologyRegistryNotPublished(ValueError):
    """Raised when a caller attempts to expose a non-published snapshot."""


_SENSITIVE_KEYS = {
    "api_key",
    "authorization",
    "credential",
    "credentials",
    "password",
    "private_key",
    "secret",
    "secret_ref",
    "source_code",
    "token",
}
_SENSITIVE_CONTAINERS = {
    "auth",
    "authentication",
    "headers",
    "http_headers",
    "request_headers",
    "credentials",
    "credential_payload",
    "cookies",
}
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
    "client_secret",
    "signature",
)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _content_hash(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _normalized_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def _is_sensitive_key(value: Any) -> bool:
    normalized = _normalized_key(value)
    if normalized in _SENSITIVE_KEYS or normalized in _SENSITIVE_CONTAINERS:
        return True
    return any(part in normalized for part in _SENSITIVE_KEY_PARTS)


def _safe(value: Any) -> Any:
    """Remove credentials and executable source from a nested JSON payload.

    Registry responses are public capability contracts.  We keep semantic
    references such as provider/operation keys, while dropping whole auth
    containers and credential-like keys (including variants such as
    ``X-Api-Key``) at every nesting level.
    """
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if _is_sensitive_key(key):
                continue
            result[str(key)] = _safe(item)
        return result
    if isinstance(value, list):
        return [_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_safe(item) for item in value]
    return value


def _items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def _entity_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Read canonical and legacy object aliases without dropping a populated group."""

    result: list[dict[str, Any]] = []
    for collection_name in ("classes", "entities", "objects"):
        result.extend(_items(snapshot.get(collection_name)))
    return result


def _key(item: dict[str, Any], names: Iterable[str]) -> str:
    for name in names:
        value = str(item.get(name) or "").strip()
        if value:
            return value
    return ""


def _published(record: Any) -> bool:
    release_kind = str(getattr(record, "release_kind", "") or "").strip().lower()
    if release_kind:
        return release_kind == "published"
    details = getattr(record, "change_details", None)
    details = details if isinstance(details, dict) else {}
    snapshot_type = str(details.get("snapshot_type") or "").strip().lower()
    if snapshot_type:
        return snapshot_type == "published_release"
    return str(getattr(record, "status", "") or "").strip().lower() == "published"


def _capability_projection(item: dict[str, Any], kind: str) -> dict[str, Any]:
    """Keep the stable capability contract, excluding implementation secrets."""
    fields = (
        (
            "action_key", "name_zh", "name_en", "description", "input_schema",
            "preconditions", "effects", "permission_policy", "execution_binding",
            "capability_anchor", "capability_evidence", "runtime_feedback",
            "intent_refs", "question_refs", "evidence_refs", "source_refs",
            "status", "risk_level", "requires_confirmation", "sort_order",
        )
        if kind == "actions"
        else (
            "function_key", "name_zh", "name_en", "description", "input_schema",
            "output_schema", "purity", "data_scope",
            "permission_policy", "execution_binding", "execution_mode",
            "capability_anchor", "capability_evidence", "runtime_feedback",
            "intent_refs", "question_refs", "evidence_refs", "source_refs",
            "draft_version_id", "published_version_id", "status", "sort_order",
        )
    )
    projected = {field: _safe(item[field]) for field in fields if field in item}
    # A nested class may use the legacy ``name``/``key`` spelling. Keep the
    # canonical key fields available to consumers without copying source code.
    key_name = "action_key" if kind == "actions" else "function_key"
    if key_name not in projected:
        fallback = _key(item, (key_name, "key", "name_en", "name"))
        if fallback:
            projected[key_name] = fallback
    owner = _key(item, ("entity_key", "class_name"))
    if owner:
        projected["entity_key"] = owner
    projected["kind"] = kind[:-1]
    return projected


def _capabilities(snapshot: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    actions: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    for item in _items(snapshot.get("actions")):
        actions.append(_capability_projection(item, "actions"))
    for item in _items(snapshot.get("functions")):
        functions.append(_capability_projection(item, "functions"))
    for entity in _entity_items(snapshot):
        entity_key = _key(entity, ("entity_key", "class_name", "name_en", "name"))
        for item in _items(entity.get("actions")):
            projected = _capability_projection(item, "actions")
            projected["entity_key"] = entity_key
            actions.append(projected)
        for item in _items(entity.get("functions")):
            projected = _capability_projection(item, "functions")
            projected["entity_key"] = entity_key
            functions.append(projected)

    def unique(items: list[dict[str, Any]], key_name: str) -> list[dict[str, Any]]:
        seen: set[tuple[str, str]] = set()
        result: list[dict[str, Any]] = []
        for item in items:
            identity = (str(item.get("entity_key") or ""), str(item.get(key_name) or ""))
            if not identity[1] or identity in seen:
                continue
            seen.add(identity)
            result.append(item)
        return result

    return {
        "actions": unique(actions, "action_key"),
        "functions": unique(functions, "function_key"),
    }


def _mapping_projection(snapshot: dict[str, Any], manifest: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = manifest.get("mapping_definitions")
    if not isinstance(candidates, list):
        mapping_manifest = snapshot.get("mapping_manifest")
        candidates = mapping_manifest.get("definitions") if isinstance(mapping_manifest, dict) else None
    if not isinstance(candidates, list):
        candidates = snapshot.get("mapping_definitions")
    return [_safe(item) for item in _items(candidates)]


def build_registry_package(*, ontology: Any, version_record: Any) -> dict[str, Any]:
    """Build a deterministic registry package from one published version."""
    if not _published(version_record):
        raise OntologyRegistryNotPublished(
            f"ontology version {getattr(version_record, 'id', '')} is not published"
        )
    snapshot = _safe(getattr(version_record, "model_snapshot", None) or {})
    manifest = _safe(getattr(version_record, "release_manifest", None) or {})
    compatibility = _safe(getattr(version_record, "compatibility", None) or {})
    semantic_revision = manifest.get("semantic_revision") or {
        "id": getattr(version_record, "semantic_revision_id", None),
    }
    mapping_bundle = manifest.get("mapping_bundle") or {
        "id": getattr(version_record, "mapping_bundle_id", None),
    }
    semantic_revision = _safe(semantic_revision)
    mapping_bundle = _safe(mapping_bundle)
    capabilities = _capabilities(snapshot)
    mappings = _mapping_projection(snapshot, manifest)

    semantic_payload = {
        "ontology_id": getattr(ontology, "id", None),
        "version_id": getattr(version_record, "id", None),
        "version": getattr(version_record, "version", None),
        "snapshot": snapshot,
        "manifest": manifest,
        "compatibility": compatibility,
    }
    content_hash = str(getattr(version_record, "content_hash", None) or "").strip() or _content_hash(semantic_payload)
    ontology_payload = {
        "id": getattr(ontology, "id", None),
        "project_id": getattr(ontology, "project_id", None),
        "namespace": getattr(ontology, "namespace", None),
        "version_id": getattr(version_record, "id", None),
        "version": getattr(version_record, "version", None),
        "status": "published",
        "content_hash": content_hash,
    }
    return {
        "contract_version": REGISTRY_CONTRACT_VERSION,
        "ontology": ontology_payload,
        "semantic_revision": semantic_revision,
        "mapping_bundle": mapping_bundle,
        "compatibility": compatibility,
        "snapshot": snapshot,
        "mappings": mappings,
        "capabilities": capabilities,
        "stats": {
            "domain_count": len(_items(snapshot.get("domains"))),
            "object_count": len(_entity_items(snapshot)),
            "relationship_count": len(_items(snapshot.get("relationships") or snapshot.get("relations"))),
            "action_count": len(capabilities["actions"]),
            "function_count": len(capabilities["functions"]),
            "mapping_count": len(mappings),
        },
    }


__all__ = [
    "REGISTRY_CONTRACT_VERSION",
    "OntologyRegistryNotPublished",
    "build_registry_package",
]
