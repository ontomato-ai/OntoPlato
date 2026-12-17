"""数据源行排除条件的编译与判定（行范围过滤 MVP）。

语义（2026-10-31 用户拍板）：**前端以「排除」表达**——用户写的是"要排除哪些行"，
谓词命中即排除；读取层需要的是"保留谓词"，因此这里统一提供 `build_keep_*`。

MVP 约束（"先落地最简单的"）：
- 条件为**扁平列表** `[{column, op, value}]`，不做条件树/嵌套（后续升级到
  `row_predicate/v2` 时只扩展本模块，调用方不变）；
- `match_mode` 决定"满足任一（any，默认）"还是"满足全部（all）"才算被排除：
    * any：排除 = OR(条件)，保留 = AND(镜像)
    * all：排除 = AND(条件)，保留 = OR(镜像)
- 镜像（取反）必须 **NULL 安全**：`NOT (col = 1)` 在 SQL 三值逻辑下会连同
  `col IS NULL` 的行一起丢弃，而"未删除"的行恰恰是 NULL/0。因此每个叶子取反后
  统一补 `OR col IS NULL`（见 `_MIRROR_OPS` 与 `build_keep_sql_where`）。
- 文件源 `row_data ->> col` 取出的永远是字符串：`eq/in` 需按布尔/数值等价类展开，
  否则 `eq true` 匹配不到文件里的 `'1'`。

与既有实现的关系：
- 正向（排除）表达式沿用 `services.source_row_filter`（13 个算子、列白名单、转义），
  本模块只做"取反 + 组合"，不另造过滤引擎。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import and_, not_, or_
from sqlalchemy.sql import expression as _expr

from services.source_row_filter import (
    _VALID_OPS,
    _escape_sql_literal,
    _is_number,
    _safe_identifier,
    build_jsonb_filter_expression,
)

#: 排除谓词允许的 match_mode
MATCH_MODE_ANY = "any"  # 满足任一条件即排除（默认，符合"这些都别要"的直觉）
MATCH_MODE_ALL = "all"  # 满足全部条件才排除
_VALID_MATCH_MODES = frozenset({MATCH_MODE_ANY, MATCH_MODE_ALL})

#: 取反后的镜像算子（保留侧）。is_null / not_null 互为取反，单独处理。
_MIRROR_OPS = {
    "eq": "ne",
    "ne": "eq",
    "in": "not_in",
    "not_in": "in",
    "gt": "lte",
    "gte": "lt",
    "lt": "gte",
    "lte": "gt",
    "contains": "not_contains",
    "starts_with": "not_starts_with",
    "between": "not_between",
    "is_null": "not_null",
    "not_null": "is_null",
}

#: 布尔等价类（文件源里同一语义可能是 1/'1'/true/'true'/Y…）
_BOOL_TRUE = frozenset({True, 1, "1", "true", "TRUE", "True", "Y", "y", "yes", "YES"})
_BOOL_FALSE = frozenset({False, 0, "0", "false", "FALSE", "False", "N", "n", "no", "NO"})

_DEFAULT_MAX_CONDITIONS = 20


class RowScopeError(ValueError):
    """行排除条件非法（调用方转成 400）。"""


def normalize_exclusions(raw: Any) -> list[dict[str, Any]]:
    """解析并校验"排除条件"：接受 list / 单条 dict / JSON 字符串。

    返回规范化列表（column 去空格、op 小写）。空输入返回 []（= 不过滤）。
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        if not raw.strip():
            return []
        import json

        try:
            raw = json.loads(raw)
        except ValueError as exc:  # pragma: no cover - 防御
            raise RowScopeError(f"行排除条件不是合法 JSON：{exc}") from exc
    if isinstance(raw, Mapping):
        raw = [dict(raw)]
    if not isinstance(raw, (list, tuple)):
        raise RowScopeError("行排除条件必须是条件对象或条件数组")
    items: list[dict[str, Any]] = []
    for idx, item in enumerate(raw, start=1):
        if not isinstance(item, Mapping):
            raise RowScopeError(f"第 {idx} 条排除条件不是对象")
        column = str(item.get("column") or "").strip()
        op = str(item.get("op") or "").strip().lower()
        if not column:
            raise RowScopeError(f"第 {idx} 条排除条件缺少 column")
        if op not in _VALID_OPS:
            raise RowScopeError(
                f"第 {idx} 条排除条件（{column}）不支持算子 {op!r}，允许：{sorted(_VALID_OPS)}"
            )
        items.append({**dict(item), "column": column, "op": op})
        value = item.get("value")
        if op in ("in", "not_in"):
            if not isinstance(value, list) or not value:
                raise RowScopeError(f"第 {idx} 条排除条件（{column}）：op={op} 要求 value 为非空数组")
        elif op == "between":
            if not isinstance(value, list) or len(value) != 2:
                raise RowScopeError(f"第 {idx} 条排除条件（{column}）：op=between 要求 value 为 [下界, 上界]")
        elif op not in ("is_null", "not_null") and value is None:
            raise RowScopeError(f"第 {idx} 条排除条件（{column}）：op={op} 缺少 value")
    max_conditions = _DEFAULT_MAX_CONDITIONS
    if len(items) > max_conditions:
        raise RowScopeError(f"排除条件最多 {max_conditions} 条（当前 {len(items)}）")
    return items


def validate_row_scope_columns(
    exclusions: Sequence[Mapping[str, Any]], known_columns: Iterable[str],
) -> None:
    """Source-wide scope may miss a column in one table, never in every table.

    Only canonical schema names are valid; original headers/comments are not
    executable columns. Recheck when building a plan to catch schema drift.
    """
    known = set(known_columns)
    unknown = sorted({str(item["column"]) for item in exclusions if str(item["column"]) not in known})
    if unknown:
        raise RowScopeError(f"行范围条件引用了数据源所有表均不存在的列：{'、'.join(unknown)}")


def build_keep_jsonb_sql(
    exclusions: Sequence[Mapping[str, Any]],
    *,
    match_mode: str = MATCH_MODE_ANY,
    row_data_column: str = "row_data",
) -> str:
    """排除条件 → 可直接拼进 data-sync 平台库视图 SQL 的 JSONB 保留谓词片段。

    单一实现口径：主服务在生成发布计划时调用一次，把结果写进
    `sources[].row_filter_sql`；data-sync 只做字符串拼接（它不能 import 主服务代码）。
    列名/字面量在编译时已完成白名单与转义。
    """
    items = list(exclusions or [])
    if not items:
        return ""
    from sqlalchemy import column as _column
    from sqlalchemy.dialects import postgresql as _postgresql

    expr = build_keep_jsonb_expression(
        _column(row_data_column, _postgresql.JSONB),
        items,
        match_mode=match_mode,
    )
    return str(
        expr.compile(
            dialect=_postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def normalize_match_mode(raw: Any) -> str:
    mode = str(raw or MATCH_MODE_ANY).strip().lower()
    if mode not in _VALID_MATCH_MODES:
        raise RowScopeError(f"match_mode 只能是 {sorted(_VALID_MATCH_MODES)}")
    return mode


def _value_variants(value: Any) -> list[Any]:
    """布尔/数值等价类展开（文件源按字符串比较时用）。"""
    out: list[Any] = [value]
    if value is True or value in _BOOL_TRUE:
        out.extend(["1", "true", "True", "TRUE", 1])
    elif value is False or value in _BOOL_FALSE:
        out.extend(["0", "false", "False", "FALSE", 0])
    deduped: list[Any] = []
    for item in out:
        if item not in deduped:
            deduped.append(item)
    return deduped


def _mirror_leaf_sql(item: Mapping[str, Any]) -> str:
    """单条排除条件 → 保留侧 SQL 片段（NULL 安全，列名/字面量已转义）。"""
    column = _safe_identifier(str(item["column"]).strip())
    op = str(item["op"]).strip().lower()
    value = item.get("value")
    null_clause = f"{column} IS NULL"
    if op == "is_null":
        # 排除"空"→ 保留"非空"（与 source_row_filter 的 not_null 同义）
        return f"{column} IS NOT NULL"
    if op == "not_null":
        return null_clause
    mirror = _MIRROR_OPS[op]
    if mirror == "ne":
        cond = f"{column} <> {_escape_sql_literal(value)}"
    elif mirror == "eq":
        cond = f"{column} = {_escape_sql_literal(value)}"
    elif mirror in ("in", "not_in"):
        values = value if isinstance(value, (list, tuple)) else []
        rendered = ", ".join(_escape_sql_literal(v) for v in values)
        cond = f"{column} {'IN' if mirror == 'in' else 'NOT IN'} ({rendered})"
    elif mirror == "lte":
        cond = f"{column} <= {_escape_sql_literal(value)}"
    elif mirror == "lt":
        cond = f"{column} < {_escape_sql_literal(value)}"
    elif mirror == "gte":
        cond = f"{column} >= {_escape_sql_literal(value)}"
    elif mirror == "gt":
        cond = f"{column} > {_escape_sql_literal(value)}"
    elif mirror == "not_between":
        low, high = (value if isinstance(value, (list, tuple)) and len(value) == 2 else (None, None))
        cond = f"({column} < {_escape_sql_literal(low)} OR {column} > {_escape_sql_literal(high)})"
    elif mirror == "not_contains":
        esc = str(value).replace("'", "''")
        cond = f"{column} NOT LIKE '%{esc}%'"
    elif mirror == "not_starts_with":
        esc = str(value).replace("'", "''")
        cond = f"{column} NOT LIKE '{esc}%'"
    else:  # pragma: no cover - 防御
        raise RowScopeError(f"不支持的算子 {op}")
    return f"({cond} OR {null_clause})"


def build_keep_sql_where(
    exclusions: Sequence[Mapping[str, Any]],
    allowed_columns: set[str],
    *,
    match_mode: str = MATCH_MODE_ANY,
) -> str:
    """排除条件 → 保留侧 SQL WHERE 子句（不含 WHERE 关键字）。空条件返回 ""。"""
    items = list(exclusions or [])
    if not items:
        return ""
    for item in items:
        column = str(item.get("column") or "").strip()
        if column not in allowed_columns:
            raise RowScopeError(f"过滤列 {column} 不在表 schema 的合法列中")
    mode = normalize_match_mode(match_mode)
    parts = [_mirror_leaf_sql(item) for item in items]
    joiner = " AND " if mode == MATCH_MODE_ANY else " OR "
    return joiner.join(parts)


def build_keep_jsonb_expression(
    row_data_column: Any,
    exclusions: Sequence[Mapping[str, Any]],
    *,
    match_mode: str = MATCH_MODE_ANY,
) -> Any:
    """排除条件 → 保留侧 SQLAlchemy 表达式（用于 DatasourceRow.row_data）。"""
    items = list(exclusions or [])
    if not items:
        return True
    mode = normalize_match_mode(match_mode)
    keep_parts: list[Any] = []
    for item in items:
        op = str(item["op"]).strip().lower()
        column = str(item["column"]).strip()
        null_expr = build_jsonb_filter_expression(
            row_data_column, [{"column": column, "op": "is_null"}]
        )
        if op == "is_null":
            keep_parts.append(
                build_jsonb_filter_expression(row_data_column, [{"column": column, "op": "not_null"}])
            )
            continue
        if op == "not_null":
            keep_parts.append(null_expr)
            continue
        positive = _positive_jsonb_expression(row_data_column, item)
        keep_parts.append(or_(not_(positive), null_expr))
    return and_(*keep_parts) if mode == MATCH_MODE_ANY else or_(*keep_parts)


def _positive_jsonb_expression(row_data_column: Any, item: Mapping[str, Any]) -> Any:
    """单条排除条件的（文件源）正向表达式；布尔/数值按等价类展开。

    文件源取值一律是字符串，因此 eq/ne 统一用 IN 展开成等价类集合，
    避免 `col = 'True'` 匹配不到 `'1'` 这类静默失效。
    """
    op = str(item["op"]).strip().lower()
    value = item.get("value")
    if op in ("eq", "ne", "in", "not_in"):
        values = list(value) if op in ("in", "not_in") and isinstance(value, (list, tuple)) else [value]
        variants: list[Any] = []
        for v in values:
            for variant in _value_variants(v):
                if variant not in variants:
                    variants.append(variant)
        if op in ("eq", "in"):
            return build_jsonb_filter_expression(row_data_column, [{**dict(item), "op": "in", "value": variants}])
        return build_jsonb_filter_expression(row_data_column, [{**dict(item), "op": "not_in", "value": variants}])
    return build_jsonb_filter_expression(row_data_column, [dict(item)])


def row_is_kept(
    row: Mapping[str, Any],
    exclusions: Sequence[Mapping[str, Any]],
    *,
    match_mode: str = MATCH_MODE_ANY,
) -> bool:
    """Python 侧判定（内存兜底，与 SQL/JSONB 同口径）。"""
    items = list(exclusions or [])
    if not items:
        return True
    from services.source_row_filter import apply_to_rows

    # 反向比较：先判"是否命中排除"，再取反（与 SQL 三值逻辑对齐：NULL 视为未命中）
    hit = len(apply_to_rows([dict(row)], items)) > 0
    if match_mode == MATCH_MODE_ALL:
        # apply_to_rows 是 AND 语义；all 直接用
        return not hit
    # any 语义：逐条判，命中任一即排除
    return not any(len(apply_to_rows([dict(row)], [item])) > 0 for item in items)


#: 软删除列名候选（建数据范围规则时用于"一键排除软删除"预设）
_SOFT_DELETE_COLUMNS = ("is_deleted", "deleted", "deleted_at", "del_flag", "is_del", "delete_flag")


def suggest_soft_delete_exclusion(
    columns: Iterable[Any],
    *,
    match_mode: str = MATCH_MODE_ANY,
) -> dict[str, Any] | None:
    """从表列里识别软删除列，给出"排除已删除行"的预设条件。

    columns 支持 dict（含 name/type）或带 name 属性的对象。
    返回 `{columns, exclusions, match_mode, reason}`；识别不到返回 None。
    """
    names: dict[str, str] = {}
    for column in columns or []:
        name = str(
            column.get("name") if isinstance(column, Mapping) else getattr(column, "name", "")
        ).strip()
        if not name:
            continue
        names[name.lower()] = name
    exclusions: list[dict[str, Any]] = []
    used: list[str] = []
    for candidate in _SOFT_DELETE_COLUMNS:
        actual = names.get(candidate)
        if not actual:
            continue
        if candidate.endswith("_at"):
            exclusions.append({"column": actual, "op": "not_null"})
        else:
            exclusions.append({"column": actual, "op": "eq", "value": True})
        used.append(actual)
    if not exclusions:
        return None
    return {
        "columns": used,
        "exclusions": exclusions,
        "match_mode": normalize_match_mode(match_mode),
        "reason": f"排除软删除行（依据列：{'、'.join(used)}）",
    }


def resolve_row_scope_from_config(config: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """从 `data_sources.config` 读取持久「行范围」配置（MVP 存 config，零迁移）。

    约定：`config["row_scope"] = {"enabled": bool, "exclusions": [...], "match_mode": "any"|"all"}`。
    未配置 / 显式关闭 / 条件为空 → None（不过滤）。配置损坏按"不过滤"兜底，
    避免一条坏配置让整条读取链路失败。
    """
    if not isinstance(config, Mapping):
        return None
    raw = config.get("row_scope")
    if not isinstance(raw, Mapping):
        return None
    if raw.get("enabled") is False:
        return None
    try:
        exclusions = normalize_exclusions(raw.get("exclusions"))
        match_mode = normalize_match_mode(raw.get("match_mode"))
    except RowScopeError:
        return None
    if not exclusions:
        return None
    return {"exclusions": exclusions, "match_mode": match_mode}
