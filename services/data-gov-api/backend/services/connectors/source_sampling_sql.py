# -*- coding: utf-8 -*-
"""关系型数据源的采样/定向取数 SQL 构造（纯函数，便于单测）。

背景（2026-09-30）：在线数据库过去只能 `LIMIT/OFFSET` 取物理顺序前 N 行，AI 无法在对话里
「定向」取数（最近 30 天、金额最大的 20 条、随机 N 条）。这里补齐两类索引友好能力：

1. **下推**：`ORDER BY`（列白名单 + 方向枚举）、`WHERE`（比较类算子见 source_row_filter）、
   列投影（只 SELECT 需要的列）。
2. **主键区间随机 / 值域等距**：先取 `MIN(pk), MAX(pk)`，再按 seed 生成 k 个 key，逐个
   `WHERE pk >= key ORDER BY pk LIMIT 1` 做索引 seek——**不排序全表、不用 ORDER BY RAND()**，
   对生产库只产生点查（用户 2026-09-30 拍板：只允许索引友好写法）。

方言差异只在这里处理；连接器本身仍只收「已构造好的子句字符串」，避免每个连接器重复实现。
"""

from __future__ import annotations

import random
from typing import Any, Iterable, Optional

# 数据源类型 → 标识符引用方言
_DIALECT_BY_SOURCE_TYPE = {
    "mysql": "mysql",
    "polardb": "mysql",
    "mariadb": "mysql",
    "postgresql": "postgres",
    "postgres": "postgres",
    "oracle": "oracle",
    "dm": "oracle",       # 达梦兼容 Oracle 的引用与分页写法
    "sqlserver": "mssql",
}
_QUOTE_CHARS = {
    "mysql": ("`", "`"),
    "postgres": ('"', '"'),
    "oracle": ('"', '"'),
    "mssql": ("[", "]"),
}

VALID_ORDER_DIRECTIONS = frozenset({"asc", "desc"})


def dialect_for_source_type(source_type: str) -> str:
    return _DIALECT_BY_SOURCE_TYPE.get(str(source_type or "").strip().lower(), "postgres")


def quote_identifier(dialect: str, name: str) -> str:
    """引用标识符；名字先做白名单式校验，再按方言加引号（拒绝注入）。"""
    cleaned = str(name or "").strip()
    if not cleaned or not cleaned.replace("_", "").replace(".", "").isalnum():
        raise ValueError(f"非法标识符：{name!r}")
    open_char, close_char = _QUOTE_CHARS.get(dialect, ('"', '"'))
    return ".".join(
        f"{open_char}{part}{close_char}" for part in cleaned.split(".") if part
    )


def build_projection(dialect: str, columns: Optional[Iterable[str]], allowed_columns: set[str]) -> str:
    """列投影下推：只 SELECT 需要的列（列名必须来自 schema 白名单，按方言引用）。"""
    names = [str(item).strip() for item in (columns or []) if str(item).strip()]
    if not names:
        return "*"
    unknown = [name for name in names if name not in allowed_columns]
    if unknown:
        raise ValueError(f"投影列不在表 schema 中：{unknown}")
    return ", ".join(quote_identifier(dialect, name) for name in dict.fromkeys(names))


def build_order_by_clause(dialect: str, order_by: Optional[Iterable[dict[str, Any]]], allowed_columns: set[str]) -> str:
    """构造 ORDER BY 子句（不含 ORDER BY 关键字，按方言引用）；方向只允许 asc/desc。"""
    clauses: list[str] = []
    for item in order_by or []:
        if not isinstance(item, dict):
            continue
        column = str(item.get("column") or "").strip()
        direction = str(item.get("direction") or "asc").strip().lower()
        if not column:
            continue
        if column not in allowed_columns:
            raise ValueError(f"排序列 {column} 不在表 schema 的合法列中")
        if direction not in VALID_ORDER_DIRECTIONS:
            raise ValueError(f"排序方向只允许 asc/desc，收到 {direction!r}")
        clauses.append(f"{quote_identifier(dialect, column)} {direction.upper()}")
    return ", ".join(clauses)


def generate_spread_keys(min_key: int, max_key: int, count: int) -> list[int]:
    """值域等距取 key（确定性，覆盖头尾），与文件型的 spread 语义对齐。"""
    if count <= 0:
        return []
    if max_key <= min_key or count == 1:
        return [int(min_key)]
    span = int(max_key) - int(min_key)
    step = span / (count - 1)
    keys = [int(min_key) + int(round(index * step)) for index in range(count)]
    return sorted({min(int(max_key), max(int(min_key), key)) for key in keys})


def generate_random_keys(min_key: int, max_key: int, count: int, seed: Optional[int] = None) -> list[int]:
    """主键区间随机：在 [min_key, max_key] 内无放回抽 count 个整数 key，可复现。"""
    if count <= 0:
        return []
    low, high = int(min_key), int(max_key)
    if high <= low:
        return [low]
    span = high - low + 1
    count = min(count, span)
    rng = random.Random(seed) if seed is not None else random.Random()
    return sorted(rng.sample(range(low, high + 1), count))


def is_integer_primary_key(schema: Any) -> Optional[str]:
    """从 schema 解析「单列整数主键」列名；没有则返回 None（调用方如实降级）。

    两个事实源：`TableSchema.primary_key`（列名列表）与 `columns[].is_primary_key`
    （MySQL/PG 连接器 fetch_schemas 回填的逐列标记）。复合主键/非整数主键一律返回 None
    —— 区间随机只对单列整数主键成立。
    """
    columns = list(getattr(schema, "columns", None) or [])
    declared = [str(item).strip() for item in (getattr(schema, "primary_key", None) or []) if str(item).strip()]
    pk_names = declared or [
        str(col.get("name") or "").strip()
        for col in columns
        if isinstance(col, dict) and (col.get("is_primary_key") or col.get("primary_key"))
    ]
    pk_names = [name for name in dict.fromkeys(pk_names) if name]
    if len(pk_names) != 1:
        return None
    target = pk_names[0]
    for col in columns:
        if not isinstance(col, dict) or str(col.get("name") or "").strip() != target:
            continue
        col_type = f"{col.get('normalized_type') or ''} {col.get('type') or ''}".lower()
        if any(token in col_type for token in ("int", "long", "short", "number(", "numeric(", "decimal(")):
            return target
        return None
    return None


def build_identity_scan_sql(dialect, projection, source_from, anchor=None, count_alias="__dg_identity_group_count"):
    """Include the exact driver-key multiplicity in the same authorized source snapshot."""
    sql = f"SELECT {projection} {source_from}"
    if not anchor:
        return sql
    field = quote_identifier(dialect, anchor)
    alias = quote_identifier(dialect, count_alias)
    if dialect == "mysql":
        # Includes pre-window-function MySQL and MariaDB deployments.
        return (f"SELECT s.*, g.n AS {alias} FROM ({sql}) s LEFT JOIN "
                f"(SELECT {field} AS k, COUNT(*) AS n {source_from} GROUP BY {field}) g "
                f"ON s.{field}=g.k ORDER BY s.{field}")
    count = "COUNT_BIG" if dialect == "mssql" else "COUNT"
    return (f"SELECT {projection}, {count}(*) OVER (PARTITION BY {field}) AS {alias} "
            f"{source_from} ORDER BY {field}")


def build_scalar_sql(dialect: str, table_ref: str, expression: str, where_clause: str = "") -> str:
    table = quote_identifier(dialect, table_ref)
    sql = f"SELECT {expression} FROM {table}"
    if where_clause:
        sql += f" WHERE {where_clause}"
    return sql


def build_min_max_sql(dialect: str, table_ref: str, primary_key: str, where_clause: str = "") -> str:
    """取主键值域（走主键索引的 MIN/MAX，代价极低）。"""
    table = quote_identifier(dialect, table_ref)
    pk = quote_identifier(dialect, primary_key)
    sql = f"SELECT MIN({pk}) AS min_key, MAX({pk}) AS max_key FROM {table}"
    if where_clause:
        sql += f" WHERE {where_clause}"
    return sql


def build_key_seek_sql(
    dialect: str,
    table_ref: str,
    primary_key: str,
    key: int,
    projection: str = "*",
    where_clause: str = "",
) -> str:
    """构造「取主键 >= key 的第一行」的索引 seek 语句（各方言分页写法不同）。"""
    table = quote_identifier(dialect, table_ref)
    pk = quote_identifier(dialect, primary_key)
    conditions = [f"{pk} >= {int(key)}"]
    if where_clause:
        conditions.append(f"({where_clause})")
    where = " AND ".join(conditions)
    if dialect == "mssql":
        return f"SELECT TOP 1 {projection} FROM {table} WHERE {where} ORDER BY {pk} ASC"
    if dialect == "oracle":
        # Oracle / 达梦不支持 LIMIT，用 12c+ 的 FETCH FIRST
        return f"SELECT {projection} FROM {table} WHERE {where} ORDER BY {pk} ASC FETCH FIRST 1 ROWS ONLY"
    return f"SELECT {projection} FROM {table} WHERE {where} ORDER BY {pk} ASC LIMIT 1"
