"""Normalize the response shapes returned by different M3 deployments."""

from __future__ import annotations

import re
from typing import Any


def localized_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("zh_CN", "zh-CN", "cn", "2", "1", "86", "default", "name"):
            text = value.get(key)
            if text:
                return str(text).strip()
        for text in value.values():
            if text:
                return str(text).strip()
    return ""


def normalize_field_item(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        return {"name": item, "display_name": item}
    if not isinstance(item, dict):
        text = str(item)
        return {"name": text, "display_name": text}
    name = str(
        item.get("name")
        or item.get("key")
        or item.get("id")
        or item.get("field")
        or ""
    ).strip()
    display_name = (
        localized_text(item.get("display_name"))
        or localized_text(item.get("alias"))
        or localized_text(item.get("comment"))
        or localized_text(item.get("title"))
        or localized_text(item.get("dispname"))
        or localized_text(item.get("label"))
        or name
    )
    return {**item, "name": name, "display_name": display_name}


def normalize_class_item(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        return {"name": item, "display_name": item, "fields": [], "field_count": 0}
    if not isinstance(item, dict):
        text = str(item)
        return {"name": text, "display_name": text, "fields": [], "field_count": 0}
    name = item.get("name") or item.get("id") or item.get("className") or item.get("key") or ""
    field_keys = ("fieldsObj", "fields", "attrs", "attributes")
    fields_available = any(
        key in item and isinstance(item.get(key), (list, dict))
        for key in field_keys
    )
    fields = item.get("fieldsObj") or item.get("fields") or item.get("attrs") or item.get("attributes") or []
    if isinstance(fields, dict):
        fields = [
            {"name": key, **(value if isinstance(value, dict) else {"title": value})}
            for key, value in fields.items()
        ]
    normalized_fields = [normalize_field_item(field) for field in fields] if isinstance(fields, list) else []
    class_name = str(name).split("/")[-1] if name else ""
    display_name = (
        localized_text(item.get("display_name"))
        or localized_text(item.get("alias"))
        or localized_text(item.get("comment"))
        or localized_text(item.get("title"))
        or localized_text(item.get("label"))
        or localized_text(item.get("nickname"))
        or class_name
    )
    return {
        "name": class_name,
        "display_name": display_name,
        "comment": localized_text(item.get("comment")) or localized_text(item.get("description")),
        "path": name,
        "fields": normalized_fields,
        "field_count": len([field for field in normalized_fields if field.get("name")]),
        "fields_available": fields_available,
    }


def extract_rows(payload: dict[str, Any]) -> list[Any]:
    data = payload.get("data") or payload.get("result") or payload.get("items") or payload.get("message") or []
    if isinstance(data, dict):
        for key in ("items", "rows", "data", "list", "records", "result", "message"):
            value = data.get(key)
            if isinstance(value, list):
                return value
    return data if isinstance(data, list) else []


def extract_total(payload: dict[str, Any], rows: list[Any]) -> int:
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("total", "count", "total_count"):
            value = data.get(key)
            if isinstance(value, int):
                return value
    for key in ("total", "count", "total_count"):
        value = payload.get(key)
        if isinstance(value, int):
            return value
    return len(rows)


def extract_count(payload: dict[str, Any]) -> int | None:
    rows = extract_rows(payload)
    if rows and isinstance(rows[0], dict):
        first = rows[0]
        for key, value in first.items():
            normalized_key = str(key or "").strip().lower().replace(" ", "")
            if normalized_key in {"count", "count(*)", "count(1)", "total", "total_count"}:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return None
    total = extract_total(payload, rows)
    return total if total != len(rows) else None


def extract_count_values(payload: dict[str, Any]) -> list[int]:
    """Extract ordered count results from a batched MQL response.

    M3 deployments wrap multi-statement results differently: some return a
    flat list, while others return one list per statement under ``data`` or
    ``message``.  Count rows are the only values considered, so ordinary data
    rows cannot be mistaken for counts.
    """

    values: list[int] = []

    def visit(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
            return
        if not isinstance(value, dict):
            return
        for key, raw in value.items():
            normalized_key = str(key or "").strip().lower().replace(" ", "")
            if normalized_key in {"count", "count(*)", "count(1)", "total", "total_count"}:
                try:
                    values.append(int(raw))
                except (TypeError, ValueError):
                    pass
                return
        for key in ("data", "message", "result", "items", "rows", "list", "records"):
            nested = value.get(key)
            if isinstance(nested, (dict, list)):
                visit(nested)

    for key in ("data", "message", "result", "items", "rows", "list", "records"):
        value = payload.get(key)
        if not isinstance(value, (dict, list)):
            continue
        before = len(values)
        visit(value)
        if len(values) > before:
            break
    if not values:
        visit(payload)
    return values


def extract_graph(payload: dict[str, Any]) -> dict[str, Any]:
    rows = extract_rows(payload)
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("graph"), dict):
            graph = row["graph"]
            nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
            edges = graph.get("edges") if isinstance(graph.get("edges"), list) else []
            return {"nodes": nodes, "edges": edges, "raw": graph}
    return {"nodes": [], "edges": [], "raw": None}


def extract_namespace_name(item: Any) -> str:
    if isinstance(item, str):
        return item.strip("/").split("/")[0]
    if not isinstance(item, dict):
        return ""
    for key in ("namespace", "name", "id", "path", "className", "key"):
        value = str(item.get(key) or "").strip()
        if value:
            return value.strip("/").split("/")[0]
    alias = str(item.get("alias") or item.get("nickname") or "").strip()
    if alias:
        return alias.strip("/").split("/")[0]
    children = item.get("child")
    if isinstance(children, list):
        for child in children:
            value = str(child or "").strip().strip("/")
            if value:
                return value.split("/")[0]
    define = str(item.get("define") or "")
    match = re.search(r"\bnamespace\s*=\s*['\"]?([A-Za-z0-9_\-]+)", define)
    return match.group(1) if match else ""


__all__ = [
    "extract_count",
    "extract_count_values",
    "extract_graph",
    "extract_namespace_name",
    "extract_rows",
    "extract_total",
    "localized_text",
    "normalize_class_item",
    "normalize_field_item",
]
