"""Canonical Schema documents and source observation identities."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any


def _as_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value):
        return asdict(value)
    to_record = getattr(value, "to_record", None)
    if callable(to_record):
        record = to_record()
        return dict(record) if isinstance(record, Mapping) else {}
    return {}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _canonical_column(raw: Any) -> dict[str, Any]:
    item = _as_mapping(raw)
    name = str(item.get("name") or item.get("column_name") or item.get("field_id") or "").strip()
    return {
        "name": name,
        "physical_id": item.get("physical_id") or item.get("source_id") or item.get("field_id"),
        "type": str(item.get("type") or item.get("data_type") or item.get("normalized_type") or "unknown").strip().lower(),
        "normalized_type": str(item.get("normalized_type") or item.get("governance_type") or "").strip().lower() or None,
        "source_type": item.get("source_type"),
        "nullable": bool(item.get("nullable", True)),
        "default": item.get("default") if "default" in item else item.get("default_value"),
        "length": item.get("length") or item.get("max_length"),
        "precision": item.get("precision"),
        "scale": item.get("scale"),
        "is_primary_key": bool(item.get("is_primary_key") or item.get("primary_key")),
        "is_foreign_key": bool(item.get("is_foreign_key") or item.get("foreign_key")),
    }


def canonical_table_schema(raw: Any, *, connector_type: str) -> dict[str, Any]:
    item = _as_mapping(raw)
    columns = [_canonical_column(column) for column in item.get("columns") or item.get("fields") or []]
    columns = [column for column in columns if column["name"]]
    columns.sort(key=lambda value: value["name"].casefold())
    foreign_keys = [_as_mapping(value) for value in item.get("foreign_keys") or []]
    indexes = [_as_mapping(value) for value in item.get("indexes") or []]
    foreign_keys = [value for value in foreign_keys if value]
    indexes = [value for value in indexes if value]
    foreign_keys.sort(key=_canonical_json)
    indexes.sort(key=_canonical_json)
    primary_key = item.get("primary_key") or item.get("primary_keys") or []
    if isinstance(primary_key, str):
        primary_key = [primary_key]
    if not primary_key:
        # 表级主键缺失时按**列上的声明**回填。
        # 关系型连接器只标列级 `primary_key`（MySQL/PostgreSQL/PolarDB/Oracle 都不写表级），
        # 于是 canonical 文档里 `primary_key` 恒为空 ⇒ `TableSchema.primary_key` 恒为空 ⇒
        # 「身份就绪」永远给不出 declared、关系型来源在建模/发布侧丢来源声明的主键。
        # 真机钉住（2026-10-15，auto_scm_sample 100 表/184 外键）：列级 100/100 有主键、表级 0/100。
        # 契约要求"列标记与表级主键必须一致"（docs/lessons/linked-changes.md
        # 「主键口径与声明式主键同源」），这里做归一化兜底，避免每个连接器各写一份。
        primary_key = [column["name"] for column in columns if column["is_primary_key"]]
    return {
        "connector_type": str(connector_type or "").strip().lower(),
        "physical_id": item.get("physical_id") or item.get("table_id") or item.get("oid"),
        "table_ref": str(item.get("table_ref") or item.get("table_name") or "").strip(),
        "table_name": str(item.get("table_name") or "").strip(),
        "schema_name": str(item.get("schema_name") or "").strip() or None,
        "columns": columns,
        "primary_key": sorted({str(value).strip() for value in primary_key if str(value).strip()}),
        "foreign_keys": foreign_keys,
        "indexes": indexes,
    }


def canonical_schema_document(tables: Iterable[Any], *, connector_type: str) -> dict[str, Any]:
    normalized = [canonical_table_schema(table, connector_type=connector_type) for table in tables]
    normalized.sort(key=lambda value: str(value.get("table_ref") or value.get("table_name") or "").casefold())
    return {
        "schema_version": "source-schema/v1",
        "connector_type": str(connector_type or "").strip().lower(),
        "tables": normalized,
    }


def canonical_schema_fingerprint(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(document).encode("utf-8")).hexdigest()


def stable_source_event_id(
    *,
    datasource_id: int,
    resource_ref: str,
    operation: str,
    before: str,
    after: str,
    source_position: Mapping[str, Any],
) -> str:
    payload = {
        "datasource_id": int(datasource_id),
        "resource_ref": str(resource_ref or ""),
        "operation": str(operation or ""),
        "before": str(before or ""),
        "after": str(after or ""),
        "source_position": dict(source_position or {}),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


__all__ = [
    "canonical_table_schema",
    "canonical_schema_document",
    "canonical_schema_fingerprint",
    "stable_source_event_id",
]
