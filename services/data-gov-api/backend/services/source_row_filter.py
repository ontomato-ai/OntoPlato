"""受控数据行过滤——文件源 JSON 字段过滤 + 关系型 WHERE 下推。

Filter 是 AND 组合的列表，每条 {column, op, value}。
op ∈ {eq, ne, in, not_in, contains, starts_with, gt, gte, lt, lte, between, is_null, not_null}。

文件源：推入 DatasourceRow.row_data JSON 表达式（SQLAlchemy），在数据库侧过滤。
关系型源：转换为安全的 SQL WHERE 子句，列名按 schema 白名单校验，字面量转义。

2026-09-30 扩展：为解决「数据库源只能拿物理顺序前 N 行、AI 无法定向取数」，补齐比较类与
前缀类算子（gt/gte/lt/lte/between/not_in/starts_with），使 AI 能在对话里做
「最近 30 天」「金额 > 10000」「编码以 MAT 开头」这类定向抽样。`contains`/`starts_with`
走 LIKE，值里的 `%`/`_` 按 LIKE 通配符处理（跨方言不引入 ESCAPE 子句，避免方言差异）。
"""

from __future__ import annotations

import json as _json
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, Numeric
from sqlalchemy.sql import expression as _expr

SUPPORTED_FILTER_OPERATORS = frozenset({
    "eq", "ne", "in", "not_in", "contains", "starts_with",
    "gt", "gte", "lt", "lte", "between", "is_null", "not_null",
})
_VALID_OPS = SUPPORTED_FILTER_OPERATORS
_COMPARISON_OPS = frozenset({"gt", "gte", "lt", "lte"})
_ARITY_TWO_OPS = frozenset({"between"})
_LIST_OPS = frozenset({"in", "not_in"})


def normalize_filters(raw: Any) -> list[dict[str, Any]]:
    """解析 filter 参数：列表、单条 dict 或 JSON 字符串。"""
    if raw is None or (isinstance(raw, (list, dict)) and not raw) or (isinstance(raw, str) and not raw.strip()):
        return []
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        return [dict(raw)]
    if isinstance(raw, str):
        return normalize_filters(_json.loads(raw))
    return []


def validate_filters(filters: list[dict[str, Any]]) -> None:
    """校验 filter 列表，不合法的立即抛出 BadRequestException。"""
    from app.exceptions import BadRequestException

    from app.config import settings

    max_items = max(1, int(getattr(settings, "SOURCE_FILTER_IN_MAX_ITEMS", 200) or 200))
    for idx, item in enumerate(filters, start=1):
        column = str(item.get("column") or "").strip()
        op = str(item.get("op") or "").strip().lower()
        if not column:
            # 用户 2026-09-30（真机证据 conv_1b8b6ad70656：这条报错被重复踩了 3 次）：
            # 原来只说"缺少 column 字段名"，模型不知道该把参数写成什么样。
            # 报错里直接给出**每条的字段形状 + 一个可抄的例子**（保留"缺少 column"子串，兼容既有断言）。
            raise BadRequestException(
                f"filter #{idx}: 缺少 column 字段名。每条过滤条件的形状是 "
                '{"column": "<字段名>", "op": "<比较方式>", "value": <值>}；'
                '例如 [{"column": "amount", "op": "gt", "value": 10000}]；'
                f"可用比较方式：{sorted(SUPPORTED_FILTER_OPERATORS)}。"
                "若只想看数据、不做筛选，就不要传 filters。"
            )
        if op not in SUPPORTED_FILTER_OPERATORS:
            raise BadRequestException(
                f"filter #{idx}（{column}）: 不支持操作符 {op!r}，允许：{sorted(SUPPORTED_FILTER_OPERATORS)}"
            )
        value = item.get("value")
        if op in _LIST_OPS:
            if not isinstance(value, list) or not value:
                raise BadRequestException(
                    f"filter #{idx}（{column}）: op={op} 要求 value 为非空列表"
                )
            if len(value) > max_items:
                raise BadRequestException(
                    f"filter #{idx}（{column}）: op={op} 的列表最多 {max_items} 项（当前 {len(value)}）"
                )
        elif op in _ARITY_TWO_OPS:
            if not isinstance(value, list) or len(value) != 2:
                raise BadRequestException(
                    f"filter #{idx}（{column}）: op={op} 要求 value 为 [下界, 上界] 两项"
                )
        elif op not in {"is_null", "not_null"} and value is None:
            # 用户 2026-09-30：同样补上"该给什么值"，避免模型反复试。
            raise BadRequestException(
                f"filter #{idx}（{column}）: op={op} 缺少 value。"
                + ("该比较方式需要一个值，例如 " + json.dumps({"column": column, "op": op, "value": 1}, ensure_ascii=False)
                   if op not in _LIST_OPS and op not in _ARITY_TWO_OPS
                   else ("该比较方式需要值的列表，例如 " + json.dumps({"column": column, "op": op, "value": ["A", "B"]}, ensure_ascii=False)
                         if op in _LIST_OPS
                         else ("该比较方式需要两项 [下界, 上界]，例如 " + json.dumps({"column": column, "op": op, "value": [1, 100]}, ensure_ascii=False))))
                + "；is_null / not_null 不需要 value。"
            )


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return True
    text = str(value).strip()
    if not text:
        return False
    try:
        float(text)
    except (TypeError, ValueError):
        return False
    return True


def _compare(row_value: Any, op: str, value: Any) -> bool:
    """Python 侧比较（兜底路径）：数值列按数值比，其余按文本比。"""
    if row_value is None:
        return False
    left: Any = row_value
    right: Any = value
    if _is_number(row_value) and _is_number(value):
        left, right = float(row_value), float(value)
    else:
        left, right = str(row_value), str(value)
    try:
        if op == "gt":
            return left > right
        if op == "gte":
            return left >= right
        if op == "lt":
            return left < right
        if op == "lte":
            return left <= right
        if op == "between":
            low, high = right  # value 已校验为两项列表
            return low <= left <= high
    except TypeError:
        return False
    return False



def _json_field_expr(row_data_column: Any, field_name: str) -> Any:
    """返回 DatasourceRow.row_data[field_name] 的文本提取表达式。

    用 .as_string()（PostgreSQL ->>），对 JSON 字符串值返回不带引号的文本，
    与 file_onboarding / row_quality_evidence 等既有取值路径一致。
    """
    return row_data_column[field_name].as_string()


def build_jsonb_filter_expression(row_data_column: Any, filters: list[dict[str, Any]]) -> Any:
    """返回 SQLAlchemy WHERE 表达式，用于 DatasourceRow 查询。

    row_data_column 示例: DatasourceRow.row_data
    """
    if not filters:
        return True
    clauses: list[Any] = []
    for item in filters:
        column = str(item["column"]).strip()
        op = str(item["op"]).strip().lower()
        value = item.get("value")
        expr = _json_field_expr(row_data_column, column)
        if op == "eq":
            clauses.append(expr == str(value))
        elif op == "ne":
            clauses.append(expr != str(value))
        elif op == "contains":
            clauses.append(expr.contains(str(value)) if isinstance(value, str) and value else _expr.false())
        elif op == "starts_with":
            clauses.append(expr.startswith(str(value)) if isinstance(value, str) and value else _expr.false())
        elif op in _LIST_OPS:
            if isinstance(value, list) and value:
                target = expr.in_([str(v) for v in value])
                clauses.append(~target if op == "not_in" else target)
            else:
                clauses.append(_expr.false() if op == "in" else _expr.true())
        elif op in _COMPARISON_OPS:
            numeric = _is_number(value)
            left = _expr.cast(expr, Numeric()) if numeric else expr
            right = Decimal(str(value)) if numeric else str(value)
            clauses.append({
                "gt": left > right,
                "gte": left >= right,
                "lt": left < right,
                "lte": left <= right,
            }[op])
        elif op == "between":
            low, high = value
            numeric = _is_number(low) and _is_number(high)
            left = _expr.cast(expr, Numeric()) if numeric else expr
            clauses.append(left.between(Decimal(str(low)), Decimal(str(high))) if numeric else left.between(str(low), str(high)))
        elif op == "is_null":
            clauses.append(or_(expr.is_(None), expr == "null", expr == ""))
        elif op == "not_null":
            clauses.append(and_(expr.is_not(None), expr != "null", expr != ""))
    if not clauses:
        return True
    return and_(*clauses) if len(clauses) > 1 else clauses[0]


def _escape_sql_literal(value: Any) -> str:
    """安全转义 SQL 字面量（字符串加引号并转义内嵌引号，数字/布尔直接输出）。"""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def _safe_identifier(name: str) -> str:
    """校验并返回 SQL 标识符（仅允许字母数字下划线，禁止注入）。"""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("列名不能为空")
    if not name.replace("_", "").isalnum():
        raise ValueError(f"列名包含非法字符：{name}")
    return name


def build_sql_where(filters: list[dict[str, Any]], allowed_columns: set[str]) -> str:
    """从结构化 filter 列表构建安全的 SQL WHERE 子句（不含 WHERE 关键字）。

    allowed_columns: 从 schema 中解析的合法列名白名单。
    """
    if not filters:
        return ""
    clauses: list[str] = []
    for item in filters:
        column = _safe_identifier(str(item["column"]).strip())
        if column not in allowed_columns:
            raise ValueError(f"过滤列 {column} 不在表 schema 的合法列中")
        op = str(item["op"]).strip().lower()
        value = item.get("value")
        if op == "eq":
            clauses.append(f"{column} = {_escape_sql_literal(value)}")
        elif op == "ne":
            clauses.append(f"{column} != {_escape_sql_literal(value)}")
        elif op == "contains":
            if isinstance(value, str) and value:
                clauses.append(f"{column} LIKE '%{str(value).replace(chr(39), chr(39) + chr(39))}%'")
            else:
                clauses.append("FALSE")
        elif op == "starts_with":
            if isinstance(value, str) and value:
                clauses.append(f"{column} LIKE '{str(value).replace(chr(39), chr(39) + chr(39))}%'")
            else:
                clauses.append("FALSE")
        elif op in _LIST_OPS:
            if isinstance(value, list) and value:
                rendered = ", ".join(_escape_sql_literal(v) for v in value)
                clauses.append(f"{column} {'NOT IN' if op == 'not_in' else 'IN'} ({rendered})")
            else:
                clauses.append("TRUE" if op == "not_in" else "FALSE")
        elif op in _COMPARISON_OPS:
            operator = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
            clauses.append(f"{column} {operator} {_escape_sql_literal(value)}")
        elif op == "between":
            low, high = value
            clauses.append(f"{column} BETWEEN {_escape_sql_literal(low)} AND {_escape_sql_literal(high)}")
        elif op == "is_null":
            clauses.append(f"{column} IS NULL")
        elif op == "not_null":
            clauses.append(f"{column} IS NOT NULL")
    return " AND ".join(clauses) if clauses else ""


def connector_supports_filters(connector_preview_fn: Any) -> bool:
    """判断连接器 preview_data 是否接受 filters 关键字参数。"""
    import inspect as _inspect

    try:
        params = _inspect.signature(connector_preview_fn).parameters
    except (TypeError, ValueError):
        return False
    return "filters" in params


def apply_to_rows(rows: list[dict[str, Any]], filters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Python 侧内存过滤（兜底：不支持 JSONB 推入的连接器）。"""
    if not filters or not rows:
        return list(rows)

    def _match(row: dict[str, Any], item: dict[str, Any]) -> bool:
        col = str(item["column"]).strip()
        op = str(item["op"]).strip().lower()
        val = item.get("value")
        row_val = row.get(col)
        text = str(row_val or "")
        if op == "eq":
            return text == str(val or "")
        if op == "ne":
            return text != str(val or "")
        if op == "contains":
            return isinstance(val, str) and bool(val) and val in text
        if op == "starts_with":
            return isinstance(val, str) and bool(val) and text.startswith(val)
        if op in _LIST_OPS:
            matched = isinstance(val, list) and bool(val) and text in {str(v) for v in val}
            return (not matched) if op == "not_in" else matched
        if op in _COMPARISON_OPS or op == "between":
            return _compare(row_val, op, val)
        if op == "is_null":
            return row_val is None or text.strip() == ""
        if op == "not_null":
            return row_val is not None and text.strip() != ""
        return True

    return [row for row in rows if all(_match(row, item) for item in filters)]
