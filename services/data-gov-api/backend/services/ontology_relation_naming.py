"""关系业务谓词与稳定身份的确定性命名辅助。"""

from __future__ import annotations

import re
from typing import Any, Iterable


def lower_first(value: str) -> str:
    text = str(value or "").strip()
    return text[:1].lower() + text[1:] if text else ""


def upper_first(value: str) -> str:
    text = str(value or "").strip()
    return text[:1].upper() + text[1:] if text else ""


def normalize_edge_name(value: Any) -> str:
    """Normalize edge name to a simple M3-safe camelCase-ish identifier."""
    text = str(value or "").strip()
    if not text:
        return ""
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", text) if part]
    if not parts:
        return ""
    first, *rest = parts
    return lower_first(first) + "".join(upper_first(part) for part in rest)


def normalize_relationship_key(value: Any) -> str:
    """Normalize a relationship key to a stable snake_case identifier."""
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    parts = [part.lower() for part in re.split(r"[^A-Za-z0-9]+", text) if part]
    return "_".join(parts)


def endpoint_relationship_key(source_entity: Any, predicate: Any, target_entity: Any) -> str:
    """Build a stable relation key from source, predicate, and target."""
    source = normalize_relationship_key(source_entity) or "source"
    verb = normalize_relationship_key(predicate) or "relates_to"
    target = normalize_relationship_key(target_entity) or "target"
    return f"{source}_{verb}_{target}"


def unique_relationship_key(
    relationship_key: Any,
    *,
    source_entity: Any = "",
    target_entity: Any = "",
    predicate: Any = "",
    existing_relationship_keys: Iterable[Any] | None = None,
    current_relationship_key: Any = None,
) -> str:
    """规范化本体范围内的稳定关系 key；业务谓词仅在缺少 key 时兼容兜底。"""
    existing = {
        str(item or "").strip().lower()
        for item in (existing_relationship_keys or [])
        if str(item or "").strip()
    }
    current = str(current_relationship_key or "").strip().lower()
    if current:
        existing.discard(current)

    proposed = normalize_relationship_key(relationship_key)
    predicate_key = normalize_relationship_key(predicate)
    base = proposed or predicate_key
    if not base:
        base = "relationship"
    if base.lower() not in existing:
        return base

    index = 2
    while f"{base}_{index}".lower() in existing:
        index += 1
    return f"{base}_{index}"


def endpoint_edge_name(from_class: Any, edge_name: Any, to_class: Any) -> str:
    """Build a readable globally unique relation type from endpoints and verb."""
    source = normalize_edge_name(from_class) or "source"
    verb = upper_first(normalize_edge_name(edge_name) or "relatesTo")
    target = upper_first(normalize_edge_name(to_class) or "target")
    return f"{source}{verb}{target}"


def unique_edge_name(
    edge_name: Any,
    *,
    from_class: Any = "",
    to_class: Any = "",
    existing_edge_names: Iterable[Any] | None = None,
    current_edge_name: Any = None,
) -> str:
    """Return an edge name not used by existing relations.

    If the proposed name collides, prefer a readable endpoint-qualified name.
    If that also collides, append a numeric suffix.
    """
    existing = {
        str(item or "").strip().lower()
        for item in (existing_edge_names or [])
        if str(item or "").strip()
    }
    current = str(current_edge_name or "").strip().lower()
    if current:
        existing.discard(current)

    proposed = normalize_edge_name(edge_name)
    endpoint_base = endpoint_edge_name(from_class, "", to_class)
    default_endpoint_name = normalize_edge_name(f"{from_class}To{to_class}")
    if proposed.lower() in {endpoint_base.lower(), default_endpoint_name.lower()} and proposed.lower() in existing:
        base = proposed
        index = 2
        while f"{base}{index}".lower() in existing:
            index += 1
        return f"{base}{index}"
    if proposed and proposed.lower() not in existing:
        return proposed

    base = endpoint_edge_name(from_class, proposed or edge_name, to_class)
    if base.lower() not in existing:
        return base

    index = 2
    while f"{base}{index}".lower() in existing:
        index += 1
    return f"{base}{index}"


def relation_existing_edge_names(
    relationships: Iterable[dict] | None,
    *,
    exclude_relation_id: Any = None,
) -> list[str]:
    names: list[str] = []
    exclude = str(exclude_relation_id or "")
    for rel in relationships or []:
        if not isinstance(rel, dict):
            continue
        if exclude and str(rel.get("id") or "") == exclude:
            continue
        name = rel.get("edge_name") or rel.get("relation_name") or rel.get("name")
        if str(name or "").strip():
            names.append(str(name).strip())
    return names
