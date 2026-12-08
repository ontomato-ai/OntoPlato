"""Deterministic row-level quality metadata for preview and managed data views."""

from __future__ import annotations

from typing import Any, Mapping


ISSUE_FILTERS = frozenset({"all", "problematic", "normal", "unknown"})
_BOOLEAN_TEXT_VALUES = frozenset({
    "0", "1", "false", "true", "no", "yes", "n", "y", "否", "是", "假", "真",
})


def _column_name(column: Mapping[str, Any]) -> str:
    return str(column.get("name") or column.get("column_name") or "").strip()


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _value_matches_type(value: Any, type_name: str) -> bool:
    normalized = str(type_name or "string").casefold().split("(")[0].strip()
    if _is_empty(value):
        return True
    if normalized in {"int", "integer", "bigint", "smallint", "long"}:
        if isinstance(value, bool):
            return False
        try:
            int(value)
            return True
        except (TypeError, ValueError):
            return False
    if normalized in {"float", "double", "decimal", "numeric", "number"}:
        try:
            float(value)
            return True
        except (TypeError, ValueError):
            return False
    if normalized in {"bool", "boolean"}:
        return isinstance(value, bool) or str(value).strip().casefold() in _BOOLEAN_TEXT_VALUES
    if normalized in {"json", "jsonb", "object"}:
        return isinstance(value, (dict, list))
    return True


def validate_row_values(
    schema: Any,
    values: Mapping[str, Any],
    *,
    partial: bool = False,
    enforce_required: bool = True,
) -> list[dict[str, Any]]:
    """Validate a row against the structured column constraints in a schema.

    ``enforce_required=False``（文件源导入用）：**不把"空值"判成违规**。
    文件型数据源的 `nullable` 是平台按采样**推断**出来的（文件本身无法声明 NOT NULL），
    把"推断为 NOT NULL 的列恰好为空"当成必填违规，会让正常数据行被判为问题行，
    在"问题行自动排除"口径下**静默丢数据**（2026-10-15 真机：20 万行 CSV 因
    末列 `remark` 为空丢了 133,334 行）。数据库源的 NOT NULL 来自真实 DDL，因此默认仍然强制。
    """
    columns = [column for column in (getattr(schema, "columns", None) or []) if isinstance(column, Mapping)]
    known = {_column_name(column): column for column in columns if _column_name(column)}
    issues: list[dict[str, Any]] = []
    for name, column in known.items():
        if partial and name not in values:
            continue
        value = values.get(name)
        if enforce_required and not bool(column.get("nullable", True)) and _is_empty(value):
            issues.append({
                "code": "required",
                "field": name,
                "severity": "error",
                "message": f"字段 {name} 不能为空",
            })
        if not _value_matches_type(value, str(column.get("type") or column.get("data_type") or "string")):
            issues.append({
                "code": "type",
                "field": name,
                "severity": "error",
                "message": f"字段 {name} 类型不匹配",
            })
    unknown = sorted(set(values) - set(known))
    issues.extend({
        "code": "unknown_field",
        "field": name,
        "severity": "error",
        "message": f"字段 {name} 不在当前托管 Schema 中",
    } for name in unknown)
    return issues


def evaluate_row_quality(schema: Any, values: Mapping[str, Any], *, source: str = "schema_validation") -> dict[str, Any]:
    """Return stable row status without turning missing schema evidence into success."""

    columns = [column for column in (getattr(schema, "columns", None) or []) if isinstance(column, Mapping)]
    if not columns or not any(_column_name(column) for column in columns):
        return {
            "issue_status": "unknown",
            "has_issues": False,
            "issues": [],
            "issue_source": "unknown_schema",
        }
    issues = validate_row_values(schema, values)
    return {
        "issue_status": "problematic" if issues else "normal",
        "has_issues": bool(issues),
        "issues": issues,
        "issue_source": source,
    }


def build_row_metadata(
    schema: Any,
    values: Mapping[str, Any],
    *,
    row_key: str | None = None,
    row_index: int | None = None,
    include_issues: bool = True,
    source: str = "schema_validation",
) -> dict[str, Any]:
    """构造行元数据。

    ``include_issues=False`` 时**不返回任何行级判定字段**（issue_status/has_issues/issues/issue_source）——
    2026-10-14 用户要求：预览/托管数据不再做「有没有问题」的判定，只返回定位信息（row_key/row_index）。
    行级校验本身（``evaluate_row_quality`` / ``validate_row_values``）继续服务文件准入与写入校验。
    """
    metadata: dict[str, Any] = {}
    if include_issues:
        metadata.update(evaluate_row_quality(schema, values, source=source))
    if row_key is not None:
        metadata["row_key"] = str(row_key)
    if row_index is not None:
        metadata["row_index"] = int(row_index)
    return metadata


def merge_quality_issues(
    metadata: Mapping[str, Any],
    quality_issues: list[Mapping[str, Any]] | None,
    *,
    include_issues: bool = True,
) -> dict[str, Any]:
    """Merge persisted quality facts into the row metadata contract."""

    merged = dict(metadata)
    existing = [
        dict(issue)
        for issue in (metadata.get("issues") or [])
        if isinstance(issue, Mapping)
    ]
    additional = [
        dict(issue)
        for issue in (quality_issues or [])
        if isinstance(issue, Mapping)
    ]
    seen = {
        (
            str(issue.get("code") or ""),
            str(issue.get("field") or ""),
            str(issue.get("message") or ""),
        )
        for issue in existing
    }
    for issue in additional:
        key = (
            str(issue.get("code") or ""),
            str(issue.get("field") or ""),
            str(issue.get("message") or ""),
        )
        if key not in seen:
            existing.append(issue)
            seen.add(key)
    if existing:
        merged["issues"] = existing if include_issues else []
        merged["has_issues"] = True
        merged["issue_status"] = "problematic"
        merged["issue_source"] = "quality_facts"
    return merged


def matches_issue_filter(metadata: Mapping[str, Any], issue_filter: str = "all") -> bool:
    normalized = str(issue_filter or "all").strip().lower()
    if normalized not in ISSUE_FILTERS:
        raise ValueError(f"不支持的问题筛选: {issue_filter}")
    return normalized == "all" or str(metadata.get("issue_status") or "unknown") == normalized


__all__ = [
    "ISSUE_FILTERS",
    "build_row_metadata",
    "evaluate_row_quality",
    "merge_quality_issues",
    "matches_issue_filter",
    "validate_row_values",
]
