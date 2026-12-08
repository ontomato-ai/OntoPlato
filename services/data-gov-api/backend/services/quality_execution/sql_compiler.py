"""Dialect-safe SQL compilation for deterministic quality checks."""

from __future__ import annotations

import re


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


class QualityQueryCompileError(ValueError):
    """Raised when a quality query cannot be safely compiled."""


def compile_completeness(table_name: str, fields: list[str], dialect: str) -> str:
    table_sql = _quote_table(table_name, dialect)
    normalized_fields = _normalize_fields(fields)
    projections = ["COUNT(*) AS quality_total_rows"]
    projections.extend(
        f"COUNT({_quote_identifier(field, dialect)}) AS quality_non_null_{index}"
        for index, field in enumerate(normalized_fields)
    )
    return f"SELECT {', '.join(projections)} FROM {table_sql}"


def compile_key_duplicate(
    table_name: str,
    fields: list[str],
    dialect: str,
    *,
    limit: int = 100,
) -> str:
    normalized_fields = _normalize_fields(fields)
    bounded_limit = _bounded_limit(limit)
    quoted_fields = ", ".join(
        _quote_identifier(field, dialect) for field in normalized_fields
    )
    return (
        f"SELECT {quoted_fields}, COUNT(*) AS group_row_count "
        f"FROM {_quote_table(table_name, dialect)} "
        f"WHERE {_non_null_condition(normalized_fields, dialect)} "
        f"GROUP BY {quoted_fields} "
        "HAVING COUNT(*) > 1 "
        "ORDER BY group_row_count DESC "
        f"LIMIT {bounded_limit}"
    )


def compile_exact_duplicate_summary(
    table_name: str,
    fields: list[str],
    dialect: str,
) -> str:
    normalized_fields = _normalize_fields(fields)
    quoted_fields = ", ".join(
        _quote_identifier(field, dialect) for field in normalized_fields
    )
    return (
        "SELECT COALESCE(SUM(group_row_count - 1), 0) AS duplicate_row_count, "
        "COUNT(*) AS duplicate_group_count FROM ("
        f"SELECT COUNT(*) AS group_row_count FROM {_quote_table(table_name, dialect)} "
        f"GROUP BY {quoted_fields} HAVING COUNT(*) > 1"
        ") duplicate_groups"
    )


def compile_key_duplicate_summary(
    table_name: str,
    fields: list[str],
    dialect: str,
) -> str:
    normalized_fields = _normalize_fields(fields)
    quoted_fields = ", ".join(
        _quote_identifier(field, dialect) for field in normalized_fields
    )
    return (
        "SELECT COALESCE(SUM(group_row_count), 0) AS duplicate_row_count, "
        "COUNT(*) AS duplicate_group_count FROM ("
        f"SELECT COUNT(*) AS group_row_count FROM {_quote_table(table_name, dialect)} "
        f"WHERE {_non_null_condition(normalized_fields, dialect)} "
        f"GROUP BY {quoted_fields} HAVING COUNT(*) > 1"
        ") duplicate_key_groups"
    )


def compile_key_empty(table_name: str, fields: list[str], dialect: str) -> str:
    normalized_fields = _normalize_fields(fields)
    normalized_dialect = str(dialect or "").strip().lower()
    empty_condition = " OR ".join(
        f"{_quote_identifier(field, dialect)} IS NULL OR "
        f"{_string_expression(_quote_identifier(field, dialect), normalized_dialect)} = ''"
        for field in normalized_fields
    )
    return (
        f"SELECT COUNT(*) AS quality_empty_key_count FROM "
        f"{_quote_table(table_name, dialect)} WHERE {empty_condition}"
    )


def compile_row_count(table_name: str, dialect: str) -> str:
    return f"SELECT COUNT(*) AS quality_row_count FROM {_quote_table(table_name, dialect)}"


def compile_foreign_key_orphans(
    table_name: str,
    fk_columns: list[str],
    referenced_table: str,
    referenced_columns: list[str],
    dialect: str,
) -> str:
    """Count child rows whose non-null FK values cannot match the referenced table."""
    normalized_fk = _normalize_fields(fk_columns)
    normalized_ref = _normalize_fields(referenced_columns)
    if len(normalized_fk) != len(normalized_ref):
        raise QualityQueryCompileError("外键列与引用列数量不一致")
    child = _quote_table(table_name, dialect)
    ref = _quote_table(referenced_table, dialect)
    quoted_fk = [_quote_identifier(field, dialect) for field in normalized_fk]
    quoted_ref = [_quote_identifier(field, dialect) for field in normalized_ref]
    join_on = " AND ".join(
        f"c.{fk} = r.{ref_key}"
        for fk, ref_key in zip(quoted_fk, quoted_ref)
    )
    fk_not_null = " AND ".join(f"c.{fk} IS NOT NULL" for fk in quoted_fk)
    return (
        f"SELECT COUNT(*) AS orphan_row_count FROM {child} c "
        f"LEFT JOIN {ref} r ON {join_on} "
        f"WHERE {fk_not_null} AND r.{quoted_ref[0]} IS NULL"
    )


def compile_enum_violations(
    table_name: str,
    field: str,
    values: list[object],
    dialect: str,
) -> str:
    """Count non-null values outside a confirmed enum contract."""
    normalized_field = _normalize_fields([field])[0]
    literals = [_quote_literal(value) for value in values]
    quoted_field = _quote_identifier(normalized_field, dialect)
    return (
        f"SELECT COUNT(*) AS violation_row_count FROM {_quote_table(table_name, dialect)} "
        f"WHERE {quoted_field} IS NOT NULL AND {quoted_field} NOT IN ({', '.join(literals)})"
    )


def compile_range_violations(
    table_name: str,
    field: str,
    *,
    min_value: object,
    max_value: object,
    min_inclusive: bool = True,
    max_inclusive: bool = True,
    dialect: str,
) -> str:
    """Count non-null values outside a confirmed numeric/temporal range contract."""
    normalized_field = _normalize_fields([field])[0]
    quoted_field = _quote_identifier(normalized_field, dialect)
    out_of_range = []
    if min_value is not None:
        operator = "<" if min_inclusive else "<="
        out_of_range.append(f"{quoted_field} {operator} {_quote_literal(min_value)}")
    if max_value is not None:
        operator = ">" if max_inclusive else ">="
        out_of_range.append(f"{quoted_field} {operator} {_quote_literal(max_value)}")
    if not out_of_range:
        raise QualityQueryCompileError("范围约束至少需要一个边界")
    return (
        f"SELECT COUNT(*) AS violation_row_count FROM {_quote_table(table_name, dialect)} "
        f"WHERE {quoted_field} IS NOT NULL AND ({' OR '.join(out_of_range)})"
    )


def compile_pattern_violations(
    table_name: str,
    field: str,
    pattern: str,
    dialect: str,
) -> str:
    """Count non-null values that do not match a confirmed regex contract.

    Only dialects with a bounded, read-only regex operator are supported;
    SQL Server has no native regex operator and is rejected by the caller.
    """
    normalized_field = _normalize_fields([field])[0]
    quoted_field = _quote_identifier(normalized_field, dialect)
    normalized_dialect = str(dialect or "").strip().lower()
    quoted_pattern = _quote_literal(pattern)
    if normalized_dialect == "postgresql":
        operator = "!~"
    elif normalized_dialect in {"mysql", "polardb"}:
        operator = "NOT REGEXP"
    elif normalized_dialect == "oracle":
        operator = "NOT REGEXP_LIKE"
    else:
        raise QualityQueryCompileError(f"该方言不支持正则质量检查: {dialect}")
    return (
        f"SELECT COUNT(*) AS violation_row_count FROM {_quote_table(table_name, dialect)} "
        f"WHERE {quoted_field} IS NOT NULL AND {quoted_field} {operator} {quoted_pattern}"
    )


def compile_unreferenced_parents(
    parent_table: str,
    parent_columns: list[str],
    child_table: str,
    child_columns: list[str],
    dialect: str,
) -> str:
    """Count referenced-table rows no child row points to (Join 基数覆盖度)."""
    normalized_parent = _normalize_fields(parent_columns)
    normalized_child = _normalize_fields(child_columns)
    if len(normalized_parent) != len(normalized_child):
        raise QualityQueryCompileError("引用列与外键列数量不一致")
    parent = _quote_table(parent_table, dialect)
    child = _quote_table(child_table, dialect)
    quoted_parent = [_quote_identifier(field, dialect) for field in normalized_parent]
    quoted_child = [_quote_identifier(field, dialect) for field in normalized_child]
    join_on = " AND ".join(
        f"p.{parent_key} = c.{child_key}"
        for parent_key, child_key in zip(quoted_parent, quoted_child)
    )
    parent_not_null = " AND ".join(f"p.{parent_key} IS NOT NULL" for parent_key in quoted_parent)
    return (
        f"SELECT COUNT(*) AS unreferenced_parent_count FROM {parent} p "
        f"LEFT JOIN {child} c ON {join_on} "
        f"WHERE {parent_not_null} AND c.{quoted_child[0]} IS NULL"
    )


def _quote_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value).replace("'", "''")
    return f"'{text}'"


def _normalize_fields(fields: list[str]) -> list[str]:
    normalized = list(dict.fromkeys(str(field or "").strip() for field in fields))
    normalized = [field for field in normalized if field]
    if not normalized:
        raise QualityQueryCompileError("质量检查至少需要一个字段")
    return normalized


def _bounded_limit(value: int) -> int:
    try:
        value = int(value)
    except (TypeError, ValueError) as exc:
        raise QualityQueryCompileError("质量查询 limit 必须是整数") from exc
    if value < 1 or value > 1000:
        raise QualityQueryCompileError("质量查询 limit 必须在 1 到 1000 之间")
    return value


def _non_null_condition(fields: list[str], dialect: str) -> str:
    return " AND ".join(
        f"{_quote_identifier(field, dialect)} IS NOT NULL"
        for field in fields
    )


def _string_expression(field_sql: str, dialect: str) -> str:
    if dialect in {"mysql", "polardb"}:
        return f"CAST({field_sql} AS CHAR)"
    if dialect == "sqlserver":
        return f"CAST({field_sql} AS NVARCHAR(4000))"
    if dialect == "oracle":
        return f"CAST({field_sql} AS VARCHAR2(4000))"
    return f"CAST({field_sql} AS TEXT)"


def _quote_table(table_name: str, dialect: str) -> str:
    parts = [part.strip() for part in str(table_name or "").split(".") if part.strip()]
    if not parts:
        raise QualityQueryCompileError("质量查询表名不能为空")
    return ".".join(_quote_identifier(part, dialect) for part in parts)


def _quote_identifier(value: str, dialect: str) -> str:
    value = str(value or "").strip()
    if not _IDENTIFIER.fullmatch(value):
        raise QualityQueryCompileError(f"非法质量查询标识符: {value}")
    normalized_dialect = str(dialect or "").strip().lower()
    if normalized_dialect in {"mysql", "polardb"}:
        return f"`{value.replace('`', '``')}`"
    if normalized_dialect == "sqlserver":
        return f"[{value.replace(']', ']]')}]"
    return f'"{value.replace(chr(34), chr(34) * 2)}"'


__all__ = [
    "QualityQueryCompileError",
    "compile_completeness",
    "compile_exact_duplicate_summary",
    "compile_key_duplicate_summary",
    "compile_key_empty",
    "compile_key_duplicate",
    "compile_row_count",
    "compile_foreign_key_orphans",
    "compile_enum_violations",
    "compile_range_violations",
    "compile_pattern_violations",
    "compile_unreferenced_parents",
]
