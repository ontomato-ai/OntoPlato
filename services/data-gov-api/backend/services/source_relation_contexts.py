# -*- coding: utf-8 -*-
"""在线关系型数据源的多表关系上下文解析（平台侧唯一实现）。

为什么要有这个模块：data-sync 发布管道对「多表关系」需要在数据面做一次受控 JOIN
（读驱动行 → 沿连接子句传播 → 渲染两端 ID）。平台持久化来源（文件 / 托管源 / SQL 数据集）
由 data-sync 自己的 `PostgresSourceReader.resolve_relation_contexts` 在平台库上完成；
**在线关系型数据源**（MySQL/PostgreSQL/Oracle/DM/SQLServer/PolarDB）的凭据只留在平台、
行也不落平台库，过去没有实现 → 同步期直接报
「来源读取器未提供关系上下文解析能力，无法执行 <scan> 的多表关系」。

口径（与 data-sync 的 PostgresSourceReader 输出契约一致，不新增第二套语义）：

- 输入：关系规格（驱动表 + 连接子句 + 每张表的数据源）+ **本批驱动行的字段值**；
- 读取：每张目标表按连接键做**有界**候选读取——在线表在源库按连接键下推 SELECT
  （只读、带行数上限、标识符按方言引用、值做安全字面量转义），平台持久化表读
  `data_sync_source_rows_v1`；
- 连接：在内存里按连接子句做链式 LEFT JOIN（未命中填 `{}`，与 SQL LEFT JOIN 同形）；
- 输出：`{行号: {关系键: [上下文…]}}`，预算（总行数 / 单行扇出 / 字节数）与 data-sync 同口径；
- 不落库、不写源库、不改模型：只读，且只读平台生成的 SELECT。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from uuid import uuid4
from contextlib import ExitStack, aclosing, closing
from contextvars import ContextVar
from collections import defaultdict
from typing import Any, AsyncIterator, Iterable, Mapping, Sequence

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, TableSchema
from app.config import settings
from services.connector_manager import connector_manager
from services.typed_values import decode_persisted_row
from services.connectors.source_sampling_sql import dialect_for_source_type, quote_identifier
from services.datasource_secret_service import hydrate_datasource_config
from services.datasource_types import DATABASE_SOURCE_TYPES
from services.source_row_scope import build_keep_sql_where, build_keep_jsonb_sql, resolve_row_scope_from_config
from services.source_scan_sessions import NativeSourceScan, SourceScanError, source_scan_sessions
from services.source_value_binding import canonical_key_text, path_tokens, resolve_single

SOURCE_SCAN_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar("source_relation_scan", default=None)

# 入参与预算的硬上限：调用方（data-sync）给的值只能更小，超限时 **clamp** 而不是拒绝。
# 2026-10-23 终态：用户不再配置 relation_context_max_*；下面三个 env 只作为平台内部安全边界。
MAX_DRIVER_ROWS = max(1, int(getattr(settings, "RELATION_CONTEXT_MAX_DRIVER_ROWS", 5_000)))
MAX_RELATION_SPECS = 50
MAX_JOINS_PER_SPEC = 50
# 关系上下文解析的固定内部上限（2026-10-22 终态）。
# 历史：这些值由「参数配置 → 动态调度」按内存推荐，现场拿到 124 万行/1.9GiB 每批，
# 平台构造超大响应时 worker 被 OOM/超时杀掉，data-sync 只看到 `Server disconnected`。
# 正式同步把内存水位用于分页与候选索引，预览保留累计预算。
RELATION_CONTEXT_HARD_MAX_ROWS = int(settings.RELATION_CONTEXT_HARD_MAX_ROWS)
RELATION_CONTEXT_HARD_MAX_BYTES = int(settings.RELATION_CONTEXT_HARD_MAX_BYTES)
RELATION_CONTEXT_HARD_MAX_FANOUT = int(settings.RELATION_CONTEXT_HARD_MAX_FANOUT)
MAX_IN_VALUES_PER_QUERY = 500
# 流式关系上下文按驱动行分块批量解析：以前逐行调用 _iter_chain_contexts 会对每个驱动行
# 都发起一次源库 SELECT（2400 行 × 每级表 ≈ 上万次查询，真机项目 590 单表达 74s）。
# 改为「每块 100 行合并成 IN 查询」后，查询次数按块数下降（约 100 倍），语义与预算不变。
RELATION_CONTEXT_STREAM_CHUNK_ROWS = 100
# 单条候选读取的兜底行数（防止调用方把预算设成极大值后一次拉全表）。
# 必须与批预算同量级：太小会「静默少取候选行 → 关系缺边」，而不是报预算超限。
MAX_CANDIDATE_ROWS_PER_QUERY = int(
    getattr(settings, "RELATION_CONTEXT_MAX_CANDIDATE_ROWS_PER_QUERY", 1_000_000)
)
# 转换比较只保留命中行，扫描与保留结果分别计费，完整扫描成功后才返回上下文。
MAX_PROJECTED_CANDIDATE_ROWS = 2_000
# 候选掩码的宽度随已保留的行数增长，不能用全局上下文硬上限替代。
MAX_KEYED_PROJECTED_CANDIDATE_ROWS = 5_000
MAX_PROJECTED_CANDIDATE_BYTES = 16 * 1024 * 1024
MAX_PROJECTED_SCAN_ROWS = 1_000_000
MAX_PROJECTED_SCAN_BYTES = 1024 * 1024 * 1024
MAX_PROJECTED_SCAN_SECONDS = 120
PROJECTED_SCAN_PAGE_ROWS = 32


def current_limits() -> dict[str, int]:
    """关系上下文预算（2026-10-22 终态：内部固定，不再暴露给用户）。

    历史背景：这里曾按「参数配置 → 动态调度」的内存推荐值生效，现场被推荐到
    124 万行/1.9GiB 每批，平台构造超大响应时 worker 被 OOM/超时杀掉，data-sync
    只看到 `Server disconnected`。现在改为固定小上限，data-sync 小批/自动拆分，
    用户不再需要（也不应该）调这三个值。
    """

    return {
        "max_rows": RELATION_CONTEXT_HARD_MAX_ROWS,
        "max_bytes": RELATION_CONTEXT_HARD_MAX_BYTES,
        "max_fanout": RELATION_CONTEXT_HARD_MAX_FANOUT,
        "candidate_rows": max(1, RELATION_CONTEXT_HARD_MAX_ROWS),
    }

PLATFORM_ROW_VIEW = "public.data_sync_source_rows_v2"


class RelationContextError(ValueError):
    """关系上下文解析失败（报文面向调用方，必须说明是哪条关系、哪张表）。"""

    def __init__(self, message: str, *, code: str = "relation_context_failed") -> None:
        super().__init__(message)
        self.code = code
        self.message = str(message)


class RelationContextRevisionError(RelationContextError):
    def __init__(self, *, datasource_id: int, table_name: str, expected_revision: int, observed_revision: int | None):
        self.datasource_id = int(datasource_id)
        self.table_name = table_name
        self.expected_revision = expected_revision
        self.observed_revision = observed_revision
        if observed_revision is None:
            code = "source_data_revision_missing"
            problem = f"缺少来源数据版本（计划版本 {expected_revision}）"
        else:
            code = "source_data_revision_changed"
            problem = f"来源数据版本已变化（计划版本 {expected_revision}，读取版本 {observed_revision}）"
        super().__init__(f"数据源 {datasource_id} 的表 {table_name} {problem}，必须重新生成发布计划", code=code)


def _verify_row_revision(binding, observed_revision, *, datasource_id, table_name):
    expected_revision = binding.get("data_revision_id")
    if expected_revision is None:
        return
    expected_revision = int(expected_revision)
    observed_revision = int(observed_revision) if observed_revision is not None else None
    if observed_revision is None or observed_revision > expected_revision:
        raise RelationContextRevisionError(
            datasource_id=datasource_id, table_name=table_name,
            expected_revision=expected_revision, observed_revision=observed_revision,
        )


class RelationContextLimitExceeded(RelationContextError):
    """关系上下文预算超限（与 data-sync 的 RelationContextLimitExceeded 同口径）。"""

    def __init__(
        self,
        *,
        code: str,
        limit: int,
        observed: int,
        detail: str,
    ) -> None:
        super().__init__(detail, code=code)
        self.limit = int(limit)
        self.observed = int(observed)
        self.detail = str(detail)

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "limit": self.limit, "observed": self.observed, "detail": self.detail}


# ── 值/标识符安全 ────────────────────────────────────────────────────────────


def json_native(value: Any) -> Any:
    """把连接器原生值转成 JSON 原生表示（与内部来源行接口同口径）。"""

    from datetime import date, datetime, time
    from decimal import Decimal

    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, Mapping):
        return {str(key): json_native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_native(item) for item in value]
    return value


def literal_sql(value: Any, dialect: str) -> str:
    """把确定值安全地写成 SQL 字面量。

    平台自己生成的 SELECT 只允许数字/布尔/短字符串（与质量调查侧 `_literal_sql` 同口径）：
    字符串统一按 SQL 标准单引号转义（`'` → `''`），长度截断，其它类型按文本处理。
    非字符串一律不加引号地写成文本时会有方言差异，因此**除数字/布尔外都按字符串字面量**。
    """

    del dialect  # 引号转义对 MySQL/PG/Oracle/DM/SQLServer 一致；数值不加引号
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    text_value = str(value)
    if len(text_value) > 200:
        text_value = text_value[:200]
    return "'" + text_value.replace("'", "''") + "'"


def _quote(table_or_field: str, dialect: str) -> str:
    return quote_identifier(dialect, table_or_field)


# ── 连接链规划（与 data-sync PostgresSourceReader 同算法）────────────────────


def _normalized_joins(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    joins: list[dict[str, Any]] = []
    for raw in spec.get("joins") or []:
        if not isinstance(raw, Mapping):
            continue
        joins.append(
            {
                "left_table": str(raw.get("left_table") or "").strip(),
                "left_field": str(raw.get("left_field") or "").strip(),
                "right_table": str(raw.get("right_table") or "").strip(),
                "right_field": str(raw.get("right_field") or "").strip(),
                "operator": str(raw.get("operator") or "field_eq").strip().lower(),
                "literal": raw.get("literal"),
                "left_binding": raw.get("left_binding") or raw.get("from_binding"),
                "right_binding": raw.get("right_binding") or raw.get("to_binding"),
                **{key: raw[key] for key in ("left_projection", "right_projection") if key in raw},
            }
        )
        if len(joins) > MAX_JOINS_PER_SPEC:
            raise RelationContextError(
                f"关系连接条件超过上限（{MAX_JOINS_PER_SPEC} 条）",
                code="relation_context_spec_too_large",
            )
    return joins


def build_chain(
    *,
    relationship_key: str,
    driver_table: str,
    joins: Sequence[Mapping[str, Any]],
) -> tuple[list[str], dict[str, list[tuple[str, str, str]]], dict[str, list[tuple[str, Any]]]]:
    """从驱动表出发把连接子句排成链，返回 (目标表顺序, 锚点过滤, 字面量过滤)。

    - 锚点过滤 `{表: [(目标字段, 锚表, 锚字段)]}`：该表的候选行按这些等值键从源库/平台库收窄；
    - 字面量过滤 `{表: [(字段, 字面量或 None)]}`：`literal_eq`（值）/ `is_not_null`（None）。
    """

    ordered_tables: list[str] = []
    for join in joins:
        for name in (join.get("left_table"), join.get("right_table")):
            table = str(name or "").strip()
            if table and table not in ordered_tables:
                ordered_tables.append(table)
    if driver_table not in ordered_tables:
        ordered_tables.insert(0, driver_table)

    anchor_filters: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    literal_filters: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    joined = {driver_table}
    pending = [table for table in ordered_tables if table != driver_table]
    order: list[str] = []

    while pending:
        next_table = None
        for candidate in pending:
            for join in joins:
                operator = str(join.get("operator") or "field_eq")
                left_table = str(join.get("left_table") or "")
                right_table = str(join.get("right_table") or "")
                if operator == "field_eq":
                    if (left_table == candidate and right_table in joined) or (
                        right_table == candidate and left_table in joined
                    ):
                        next_table = candidate
                        break
                elif left_table == candidate and operator in {"literal_eq", "is_not_null"}:
                    next_table = candidate
                    break
            if next_table is not None:
                break
        if next_table is None:
            raise RelationContextError(
                f"关系 {relationship_key} 的连接图无法从驱动表 {driver_table} 连通",
                code="relation_context_chain_disconnected",
            )
        joined.add(next_table)
        pending.remove(next_table)
        order.append(next_table)

        for join in joins:
            operator = str(join.get("operator") or "field_eq")
            left_table = str(join.get("left_table") or "")
            right_table = str(join.get("right_table") or "")
            if operator == "field_eq":
                if left_table == next_table and right_table in joined:
                    anchor_filters[next_table].append(
                        (str(join.get("left_field") or ""), right_table, str(join.get("right_field") or ""))
                    )
                elif right_table == next_table and left_table in joined:
                    anchor_filters[next_table].append(
                        (str(join.get("right_field") or ""), left_table, str(join.get("left_field") or ""))
                    )
            elif left_table == next_table and operator == "literal_eq":
                literal_filters[next_table].append((str(join.get("left_field") or ""), join.get("literal")))
            elif left_table == next_table and operator == "is_not_null":
                literal_filters[next_table].append((str(join.get("left_field") or ""), None))

    for table, filters in anchor_filters.items():
        for target_field, anchor_table, anchor_field in filters:
            if not target_field or not anchor_field:
                raise RelationContextError(
                    f"关系 {relationship_key} 的来源表 {table} 的连接条件缺少字段",
                    code="relation_context_join_incomplete",
                )
    return order, dict(anchor_filters), dict(literal_filters)


# ── 候选读取 SQL ─────────────────────────────────────────────────────────────


def build_online_select_sql(
    *,
    dialect: str,
    table_ref: str,
    columns: Sequence[str] | None,
    value_filters: Sequence[tuple[str, Sequence[Any]]],
    literal_filters: Sequence[tuple[str, Any]],
    limit: int | None,
    offset: int = 0,
    order_by: Sequence[str] | None = None,
    keep_where: str = "",
    value_bindings: Mapping[str, Any] | None = None,
    key_tuples: tuple[Sequence[str], Sequence[Sequence[Any]]] | None = None,
) -> str:
    """构造一张源表的候选读取 SELECT（只读、有界、标识符按方言引用、值安全转义）。"""

    try:
        projection = ", ".join(_quote(str(column), dialect) for column in (columns or [])) or "*"
        quoted_table = _quote(table_ref, dialect)
        where: list[str] = []
        for field, values in value_filters:
            rendered = ", ".join(literal_sql(item, dialect) for item in values)
            expression = binding_sql(_quote(field, dialect), dialect, (value_bindings or {}).get(field))
            where.append(f"{expression} IN ({rendered})")
        if key_tuples is not None:
            fields, keys = key_tuples
            if dialect not in {"postgres", "postgresql"}:
                raise ValueError("在线复合键查表目前仅支持 PostgreSQL")
            if not fields or not keys or any(len(key) != len(fields) for key in keys):
                raise ValueError("复合查找键与字段数量不一致")
            where.append("(" + " OR ".join(
                "(" + " AND ".join(
                    f"{jsonb_composite_key_component_sql(f'to_jsonb({_quote(field, dialect)})')} = "
                    f"convert_from(decode('{canonical_key_text(value).encode('utf-8').hex()}', 'hex'), 'UTF8')"
                    for field, value in zip(fields, key, strict=True)
                ) + ")"
                for key in keys
            ) + ")")
        for field, literal in literal_filters:
            expression = binding_sql(_quote(field, dialect), dialect, (value_bindings or {}).get(field))
            if literal is None:
                where.append(f"{expression} IS NOT NULL")
            else:
                where.append(f"{expression} = {literal_sql(literal, dialect)}")
    except ValueError as exc:  # 标识符不是技术名（含中文/特殊字符）时给出可读报错
        raise RelationContextError(
            f"来源表/字段名不是可直接下推的技术名：{exc}",
            code="relation_context_identifier_invalid",
        ) from exc
    sql = f"SELECT {projection} FROM {quoted_table}"
    if keep_where:
        where.append(f"({keep_where})")
    if where:
        sql += " WHERE " + " AND ".join(where)
    order_sql = ""
    if order_by:
        order_sql = " ORDER BY " + ", ".join(_quote(str(column), dialect) for column in order_by)
    if limit is None:
        return sql + order_sql
    row_limit = max(1, int(limit))
    row_offset = max(0, int(offset))
    if dialect == "mssql":
        # SQL Server 2012+ 分页必须带 ORDER BY；候选读取只用于连接键 IN，顺序不影响结果集。
        return (
            f"{sql}{order_sql or ' ORDER BY (SELECT NULL)'} OFFSET {row_offset} ROWS "
            f"FETCH NEXT {row_limit} ROWS ONLY"
        )
    if dialect == "oracle":
        suffix = f" OFFSET {row_offset} ROWS" if row_offset else ""
        return f"{sql}{order_sql}{suffix} FETCH NEXT {row_limit} ROWS ONLY"
    offset_sql = f" OFFSET {row_offset}" if row_offset else ""
    return f"{sql}{order_sql} LIMIT {row_limit}{offset_sql}"


def _chunked(values: Sequence[Any], size: int) -> Iterable[list[Any]]:
    unique: list[Any] = []
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        marker = str(value)
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(value)
    for start in range(0, len(unique), max(1, int(size))):
        yield unique[start : start + max(1, int(size))]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _json_size_bytes(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        return len(str(value).encode("utf-8"))


# ── 主流程 ───────────────────────────────────────────────────────────────────


class _SourceCatalog:
    """本次解析要用的数据源与表结构（按物理表名索引，大小写不敏感）。"""

    def __init__(self, datasources: Mapping[int, DataSource], schemas: Mapping[int, list[TableSchema]]):
        self._datasources = dict(datasources)
        self._schemas = {int(key): list(value) for key, value in schemas.items()}
        self._by_name: dict[tuple[int, str], TableSchema] = {}
        self._by_ref: dict[tuple[int, str], TableSchema] = {}
        for datasource_id, rows in schemas.items():
            for schema in rows:
                name = _text(schema.table_name).casefold()
                if name:
                    self._by_name.setdefault((datasource_id, name), schema)
                ref = _text(schema.table_ref).casefold()
                if ref:
                    self._by_ref.setdefault((datasource_id, ref), schema)

    def datasource(self, datasource_id: int) -> DataSource:
        datasource = self._datasources.get(int(datasource_id))
        if datasource is None:
            raise RelationContextError(
                f"关系上下文引用了当前项目不存在的数据源：datasource_id={datasource_id}",
                code="relation_context_datasource_missing",
            )
        return datasource

    def schema(self, datasource_id: int, table_name: str) -> TableSchema:
        key = _text(table_name).casefold()
        candidates = [item for item in self._schemas.get(int(datasource_id), [])
                      if _text(item.table_name).casefold() == key or _text(item.table_ref).casefold() == key]
        exact = [item for item in candidates if _text(item.table_ref) == _text(table_name)]
        candidates = exact or candidates
        if len(candidates) > 1:
            raise RelationContextError(f"来源表 {datasource_id}.{table_name} 存在歧义，必须声明 table_sources",
                                       code="relation_context_source_ambiguous")
        if not candidates:
            raise RelationContextError(
                f"关系上下文找不到来源表 {datasource_id}.{table_name} 的 Schema",
                code="relation_context_schema_missing",
            )
        return candidates[0]

    def columns(self, datasource_id: int, table_name: str) -> list[str]:
        schema = self.schema(datasource_id, table_name)
        names = [
            _text(column.get("name") or column.get("field_name"))
            for column in (schema.columns or [])
            if isinstance(column, Mapping) and not column.get("synthetic")
        ]
        return [name for name in dict.fromkeys(names) if name]

    def bind(self, spec: Mapping[str, Any]):
        return _BoundSourceCatalog(self, spec.get("table_sources") or {})


class _BoundSourceCatalog:
    def __init__(self, base: _SourceCatalog, bindings: Mapping[str, Any]):
        self.base, self.bindings = base, bindings

    def datasource(self, datasource_id: int):
        return self.base.datasource(datasource_id)

    def binding(self, table: str) -> dict[str, Any]:
        return dict(self.bindings.get(table) or {})

    def schema(self, datasource_id: int, table: str):
        binding = self.binding(table)
        if not binding:
            return self.base.schema(datasource_id, table)
        if int(binding.get("datasource_id") or datasource_id) != int(datasource_id):
            raise RelationContextError(f"来源别名 {table} 的数据源绑定不一致", code="relation_context_source_ambiguous")
        candidates = list(self.base._schemas.get(int(datasource_id), []))
        for key in ("table_ref", "schema_name", "table_name"):
            if binding.get(key):
                candidates = [item for item in candidates if _text(getattr(item, key, None)) == _text(binding[key])]
        if len(candidates) != 1:
            raise RelationContextError(f"来源别名 {table} 未唯一绑定到已登记表/视图", code="relation_context_source_ambiguous")
        return candidates[0]

    def columns(self, datasource_id: int, table: str):
        schema = self.schema(datasource_id, table)
        return list(dict.fromkeys(_text(column.get("name") or column.get("field_name"))
                                 for column in schema.columns or []
                                 if isinstance(column, Mapping) and not column.get("synthetic")))


def _bind_catalog(catalog, spec):
    return catalog.bind(spec) if hasattr(catalog, "bind") else catalog


def _binding(catalog, table):
    return catalog.binding(table) if hasattr(catalog, "binding") else {}


def binding_sql(expression: str, dialect: str, binding: Any) -> str:
    if not binding:
        return expression
    if not isinstance(binding, Mapping):
        raise RelationContextError("来源取值契约必须是对象", code="relation_context_binding_invalid")
    tokens = path_tokens(binding.get("key_path") or binding.get("path"))
    if "*" in tokens:
        raise RelationContextError("多跳在线关系候选不支持多值JSON路径；请先展开为逻辑数据集", code="relation_context_multivalue_binding_unsupported")
    if not tokens:
        raise RelationContextError("多跳JSON关联需要显式单值 key_path", code="relation_context_binding_path_required")
    if dialect in {"postgres", "postgresql"}:
        keys = ", ".join("'" + str(token).replace("'", "''") + "'" for token in tokens)
        payload = f"CASE WHEN {expression} IS JSON THEN {expression}::jsonb ELSE NULL END" if binding.get("_pg_json_text") else f"{expression}::jsonb"
        return jsonb_scalar_key_sql(f"(({payload}) #> ARRAY[{keys}])")
    path = "$" + "".join(f"[{token}]" if isinstance(token, int) else "." + json.dumps(str(token), ensure_ascii=False) for token in tokens)
    quoted = "'" + path.replace("'", "''") + "'"
    if dialect == "mysql":
        return f"JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID({expression}), {expression}, NULL), {quoted}))"
    if dialect == "mssql":
        return f"JSON_VALUE(CASE WHEN ISJSON({expression})=1 THEN {expression} ELSE NULL END, {quoted})"
    if dialect == "oracle":
        return f"JSON_VALUE({expression}, {quoted} NULL ON ERROR)"
    raise RelationContextError(f"来源方言不支持JSON关联取值: {dialect}", code="relation_context_binding_dialect_unsupported")


def jsonb_scalar_key_sql(expression: str) -> str:
    """Mirror canonical_key_text for JSON numbers, preserving business strings."""
    expression = f"({expression})::jsonb"
    number = f"({expression})::text"
    return (f"(CASE WHEN jsonb_typeof({expression}) = 'number' THEN "
            f"CASE WHEN strpos({number}, '.') > 0 THEN rtrim(rtrim({number}, '0'), '.') ELSE {number} END "
            f"ELSE ({expression}) #>> '{{}}' END)")


def jsonb_composite_key_component_sql(expression: str) -> str:
    """复合键只允许标量，并与 Python canonical_key_text 使用相同空白字符。"""
    whitespace = r"U&'\0009\000A\000B\000C\000D\001C\001D\001E\001F\0020\0085\00A0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\2028\2029\202F\205F\3000'"
    key = jsonb_scalar_key_sql(expression)
    return (f"(CASE jsonb_typeof(({expression})::jsonb) "
            f"WHEN 'boolean' THEN initcap({key}) WHEN 'number' THEN {key} "
            f"WHEN 'string' THEN btrim({key}, {whitespace}) ELSE NULL END COLLATE \"C\")")


def _join_bindings(joins, table):
    result = {}
    for join in joins:
        for side in ("left", "right"):
            if join.get(side + "_table") != table or not join.get(side + "_binding"):
                continue
            field, binding = join[side + "_field"], join[side + "_binding"]
            binding_sql("value", "postgres", binding)  # reject unsupported shapes before querying
            if field in result and result[field] != binding:
                raise RelationContextError(f"同一来源列 {table}.{field} 声明了冲突取值路径", code="relation_context_binding_conflict")
            result[field] = binding
    return result


def _bound_value(row, field, bindings=None):
    value, status = resolve_single(row.get(field), (bindings or {}).get(field))
    if status == "ambiguous":
        raise RelationContextError(f"关联字段 {field} 返回多个键，不能静默取首个值", code="relation_context_multivalue_binding_unsupported")
    return value


def sortable_order_columns(schema: Any, fallback: Sequence[str]) -> list[str]:
    """Prefer a small declared key; never ORDER BY JSON/XML/LOB payload columns."""
    columns = [item for item in getattr(schema, "columns", None) or [] if isinstance(item, Mapping)]
    if not columns:
        return list(fallback)
    unsupported = ("json", "xml", "clob", "blob", "image", "array", "object", "geometry", "geography")
    allowed = {_text(item.get("name") or item.get("field_name")) for item in columns
               if not item.get("synthetic") and not any(token in _text(item.get("type") or item.get("data_type")).lower()
                                                        for token in unsupported)}
    raw_key = getattr(schema, "primary_key", None) or []
    keys = [raw_key] if isinstance(raw_key, str) else list(raw_key)
    keys = keys or [_text(item.get("name")) for item in columns if item.get("primary_key") or item.get("is_primary_key")]
    if keys and all(key in allowed for key in keys):
        return keys
    return [name for name in fallback if name in allowed]


async def load_source_catalog(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Sequence[int],
) -> _SourceCatalog:
    wanted = sorted({int(item) for item in datasource_ids if int(item) > 0})
    datasources: dict[int, DataSource] = {}
    if wanted:
        result = await db.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.id.in_(wanted),
            )
        )
        datasources = {int(item.id): item for item in result.scalars().all()}
    schemas: dict[int, list[TableSchema]] = {}
    if wanted:
        schema_result = await db.execute(
            select(TableSchema).where(TableSchema.data_source_id.in_(wanted))
        )
        for row in schema_result.scalars().all():
            schemas.setdefault(int(row.data_source_id), []).append(row)
    return _SourceCatalog(datasources, schemas)


def _raise_if_candidates_overflow(*, table_label: str, observed: int, limit: int) -> None:
    """候选行超过本批预算时显式报错（纯函数，便于单测）。"""

    if int(observed) <= int(limit):
        return
    raise RelationContextLimitExceeded(
        code="relation_context_candidate_rows_exceeded",
        limit=int(limit),
        observed=int(observed),
        detail=(
            f"来源表 {table_label} 的候选行超过本批关系上下文预算（limit={int(limit)}）；"
            "本次整批读取无法容纳全部匹配，正式同步按页解析关系"
        ),
    )


async def _fetch_online_rows(
    db: AsyncSession,
    *,
    datasource: DataSource,
    table_name: str,
    schema: TableSchema,
    columns: Sequence[str],
    value_filters: Sequence[tuple[str, Sequence[Any]]],
    literal_filters: Sequence[tuple[str, Any]],
    row_limit: int,
    offset: int = 0,
    order_by: Sequence[str] | None = None,
    page_mode: bool = False,
    source_binding: Mapping[str, Any] | None = None,
    value_bindings: Mapping[str, Any] | None = None,
    preserve_types: bool = False,
    key_tuples: tuple[Sequence[str], Sequence[Sequence[Any]]] | None = None,
) -> list[dict[str, Any]]:
    """在源库按连接键下推读取候选行（只读、有界）。"""

    source_type = _text(datasource.type).lower()
    dialect = dialect_for_source_type(source_type)
    config = await hydrate_datasource_config(
        db,
        project_id=int(datasource.project_id),
        connector_key=source_type,
        config=datasource.config or {},
        datasource_id=int(datasource.id),
    )
    connector = connector_manager.get_connector(source_type, config)
    if not hasattr(connector, "execute_query"):
        raise RelationContextError(
            f"数据源类型 {source_type or '<空>'} 不支持关系上下文读取",
            code="relation_context_connector_unsupported",
        )
    table_ref = _text(getattr(schema, "table_ref", None)) or (
        _text(schema.schema_name) + "." + _text(schema.table_name) if _text(schema.schema_name) else _text(schema.table_name)
    )
    rows: list[dict[str, Any]] = []
    binding = source_binding or {}
    scope = binding.get("row_scope") if "row_scope" in binding else resolve_row_scope_from_config(datasource.config)
    scope_columns = {str(column.get("name") or column.get("field_name") or "")
                     for column in getattr(schema, "columns", None) or [] if isinstance(column, Mapping)} or set(columns)
    keep_where = build_keep_sql_where(scope["exclusions"], scope_columns, match_mode=scope["match_mode"]) if scope else ""
    session_cursor = SOURCE_SCAN_CONTEXT.get()
    session = None
    if session_cursor:
        session = source_scan_sessions.get(session_cursor, project_id=int(datasource.project_id))
        if session.datasource_id != int(datasource.id) or session.scan.source_type not in {"postgresql", "postgres", "oracle"}:
            session = None
    if dialect in {"postgres", "postgresql"} and value_bindings:
        declared_columns = {str(item.get("name") or item.get("field_name")): item
                            for item in getattr(schema, "columns", None) or [] if isinstance(item, Mapping)}
        text_fields = [name for name in value_bindings if not any(
            "json" in str(declared_columns.get(name, {}).get(key) or "").lower()
            for key in ("type", "source_type", "data_type"))]
        if text_fields:
            if session is not None:
                major = session.scan.connection.get_server_version().major
            elif hasattr(connector, "_get_pool"):
                pool = await connector._get_pool()
                async with pool.acquire() as connection:
                    major = connection.get_server_version().major
            else:
                major = 0
            if major < 16:
                await connector.close()
                raise RelationContextError("PostgreSQL文本JSON关联需要16+的安全JSON校验或原生JSON列；不能把脏JSON当有效数据强转",
                                           code="relation_context_json_text_pushdown_unsupported")
            value_bindings = {name: {**dict(binding), **({"_pg_json_text": True} if name in text_fields else {})}
                              for name, binding in value_bindings.items()}

    async def execute(sql, query_limit):
        if session is not None:
            async with session.lock:
                try:
                    return await session.scan.query(sql, query_limit)
                except SourceScanError as exc:
                    if exc.code == "source_candidate_buffer_exceeded":
                        raise RelationContextLimitExceeded(code="relation_context_byte_budget_exceeded", limit=16 * 1024 * 1024,
                                                           observed=16 * 1024 * 1024 + 1, detail=str(exc)) from exc
                    raise
                finally:
                    session.touched = time.monotonic()
        if source_type in {"postgresql", "postgres", "mysql", "polardb", "mariadb", "oracle"} and hasattr(connector, "_get_pool"):
            scan = NativeSourceScan(connector, source_type, sql)
            try:
                await scan.open()
                rows = await scan.fetch(query_limit)
                if len(rows) < query_limit and scan.has_more:
                    raise RelationContextLimitExceeded(code="relation_context_byte_budget_exceeded", limit=16 * 1024 * 1024,
                                                       observed=16 * 1024 * 1024 + 1, detail="关系候选缓冲超限，改用流式读取")
                return rows
            finally:
                await scan.close()
        return await connector.execute_query(sql, params=None, limit=query_limit)

    def _collect(fetched: Any, *, remaining: int) -> None:
        """收集一行候选；超预算**显式报错**，绝不静默截断（截断会让关系悄悄缺边）。"""
        page = [row for row in (fetched or []) if isinstance(row, Mapping)]
        _raise_if_candidates_overflow(
            table_label=f"{datasource.id}.{table_name}",
            observed=len(rows) + len(page),
            limit=int(row_limit),
        )
        for row in page:
            rows.append({str(key): value if preserve_types else json_native(value) for key, value in row.items()})

    try:
        if key_tuples is not None:
            fields, keys = key_tuples
            for start in range(0, len(keys), 100):
                remaining = int(row_limit) - len(rows)
                query_limit = min(remaining, current_limits()["candidate_rows"]) + 1
                sql = build_online_select_sql(
                    dialect=dialect, table_ref=table_ref, columns=columns,
                    value_filters=value_filters, literal_filters=literal_filters,
                    limit=query_limit, keep_where=keep_where,
                    key_tuples=(fields, keys[start:start + 100]),
                )
                _collect(await execute(sql, query_limit), remaining=remaining)
        elif value_filters:
            head_field, head_values = value_filters[0]
            tail_filters = list(value_filters[1:])
            for chunk in _chunked(list(head_values), MAX_IN_VALUES_PER_QUERY):
                remaining = int(row_limit) - len(rows)
                if page_mode and remaining <= 0:
                    break
                filters = [(head_field, chunk)] + tail_filters
                # +1 作哨兵：拿满「剩余+1」说明确实超预算，而不是被 SQL 截断。
                query_limit = min(remaining + (0 if page_mode else 1), current_limits()["candidate_rows"] + (0 if page_mode else 1))
                sql = build_online_select_sql(
                    dialect=dialect,
                    table_ref=table_ref,
                    columns=columns,
                    value_filters=filters,
                    literal_filters=literal_filters,
                    limit=query_limit,
                    offset=int(offset),
                    order_by=order_by,
                    keep_where=keep_where,
                    value_bindings=value_bindings,
                )
                fetched = await execute(sql, query_limit)
                _collect(fetched, remaining=remaining)
        else:
            query_limit = min(int(row_limit) + (0 if page_mode else 1), current_limits()["candidate_rows"] + (0 if page_mode else 1))
            sql = build_online_select_sql(
                dialect=dialect,
                table_ref=table_ref,
                columns=columns,
                value_filters=[],
                literal_filters=literal_filters,
                limit=query_limit,
                offset=int(offset),
                order_by=order_by,
                keep_where=keep_where,
                value_bindings=value_bindings,
            )
            fetched = await execute(sql, query_limit)
            _collect(fetched, remaining=int(row_limit))
    except RelationContextError:
        raise
    except Exception as exc:  # 源库报错如实带出，便于现场定位
        raise RelationContextError(
            f"读取来源表 {datasource.id}.{table_name} 失败：{exc}",
            code="relation_context_source_read_failed",
        ) from exc
    finally:
        close = getattr(connector, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                pass
    return rows


async def _fetch_platform_rows(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
    value_filters: Sequence[tuple[str, Sequence[Any]]],
    literal_filters: Sequence[tuple[str, Any]],
    row_limit: int,
    offset: int = 0,
    source_binding: Mapping[str, Any] | None = None,
    datasource: Any = None,
    value_bindings: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """平台持久化候选读取v2：行键、范围、修订与类型侧车必须来自同一读契约。"""

    conditions = [
        "project_id = :project_id",
        "datasource_id = :datasource_id",
        "table_name = :table_name",
        "row_state <> 'deleted'",
    ]
    params: dict[str, Any] = {
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "table_name": _text(table_name),
        "row_limit": max(1, int(row_limit)),
        "row_offset": max(0, int(offset)),
    }
    binding = source_binding or {}
    scope = binding.get("row_scope") if "row_scope" in binding else resolve_row_scope_from_config(getattr(datasource, "config", None))
    keep_where = binding.get("row_filter_sql") or (build_keep_jsonb_sql(scope["exclusions"], match_mode=scope["match_mode"]) if scope else "")
    if keep_where:
        conditions.append(f"({keep_where})")
    for index, (field, values) in enumerate(value_filters):
        rendered: list[str] = []
        for value_index, value in enumerate(values):
            key = f"value_{index}_{len(params)}"
            params[key] = _text(value)
            rendered.append(f":{key}")
        if not rendered:
            conditions.append("1 = 0")
            continue
        field_key = f"field_{index}"
        params[field_key] = _text(field)
        expression = (binding_sql(f"(public.data_sync_typed_json(row_data::jsonb,source_row_ref::jsonb) -> :{field_key})", "postgres", value_bindings[field])
                      if (value_bindings or {}).get(field) else jsonb_scalar_key_sql(f"(public.data_sync_typed_json(row_data::jsonb,source_row_ref::jsonb) -> :{field_key})"))
        conditions.append(f"{expression} IN ({', '.join(rendered)})")
    for index, (field, literal) in enumerate(literal_filters):
        field_key = f"literal_field_{index}"
        params[field_key] = _text(field)
        expression = (binding_sql(f"(public.data_sync_typed_json(row_data::jsonb,source_row_ref::jsonb) -> :{field_key})", "postgres", value_bindings[field])
                      if (value_bindings or {}).get(field) else jsonb_scalar_key_sql(f"(public.data_sync_typed_json(row_data::jsonb,source_row_ref::jsonb) -> :{field_key})"))
        if literal is None:
            conditions.append(f"{expression} IS NOT NULL")
        else:
            literal_key = f"literal_value_{index}"
            params[literal_key] = _text(literal)
            conditions.append(f"{expression} = :{literal_key}")
    sql = (
        f"SELECT row_data::jsonb || jsonb_build_object('__datagov_row_key', row_key), data_revision_id, source_row_ref FROM {PLATFORM_ROW_VIEW} WHERE "
        + " AND ".join(conditions)
        + " ORDER BY row_index, row_key LIMIT :row_limit OFFSET :row_offset"
    )
    result = await db.execute(text(sql), params)
    rows: list[dict[str, Any]] = []
    for persisted in result.all():
        payload, observed_revision = persisted[:2]
        source_row_ref = persisted[2] if len(persisted) > 2 else None
        _verify_row_revision(binding, observed_revision, datasource_id=datasource_id,
                             table_name=_text(binding.get("table_ref")) or table_name)
        payload = dict(payload or {})
        row_key = payload.pop('__datagov_row_key', None)
        decoded = decode_persisted_row(payload, source_row_ref)
        if row_key is not None:
            decoded['__datagov_row_key'] = row_key
        rows.append(decoded)
    return rows


def _join_conditions_for_table(
    *,
    table: str,
    joins: Sequence[Mapping[str, Any]],
    joined_tables: set[str],
) -> list[tuple[str, str, str]]:
    """该表与已连接表之间的等值条件：`(本表字段, 锚表, 锚字段)`。"""

    conditions: list[tuple[str, str, str]] = []
    for join in joins:
        if str(join.get("operator") or "field_eq") != "field_eq":
            continue
        left_table = str(join.get("left_table") or "")
        right_table = str(join.get("right_table") or "")
        if left_table == table and right_table in joined_tables:
            conditions.append((str(join.get("left_field") or ""), right_table, str(join.get("right_field") or "")))
        elif right_table == table and left_table in joined_tables:
            conditions.append((str(join.get("right_field") or ""), left_table, str(join.get("left_field") or "")))
    return conditions


def _uses_join_projection(joins: Sequence[Mapping[str, Any]]) -> bool:
    return any("left_projection" in join or "right_projection" in join for join in joins)


def _validate_join_projections(joins: Sequence[Mapping[str, Any]]) -> None:
    from services.relationship_key_projection import build_key_projection, comparison_domain

    for join in joins:
        if not _uses_join_projection([join]):
            continue
        projections = (join.get("left_projection"), join.get("right_projection"))
        if ((join.get("operator") or "field_eq") != "field_eq" or any(not isinstance(item, Mapping) for item in projections)
                or any(join.get(side + "_binding") for side in ("left", "right"))):
            raise RelationContextError("关系比较须为无物理取值绑定的双端转换等值",
                                       code="relation_context_projection_invalid")
        domains = []
        for side, projection in zip(("left", "right"), projections):
            field = join[side + "_field"]
            source_fields = projection.get("source_fields")
            if (not isinstance(source_fields, list) or field not in source_fields
                    or any(not isinstance(name, str) or not name for name in source_fields)
                    or not isinstance(projection.get("execution_plan"), list)):
                raise RelationContextError("关系比较的转换字段或执行计划不完整",
                                           code="relation_context_projection_invalid")
            target_type = projection.get("target_type")
            if not isinstance(target_type, str) or build_key_projection(
                {"_mapping_ir": {"execution_plan": projection["execution_plan"]}},
                field=field, target_type=target_type, path_binding=projection.get('path_binding'),
                source_fields=source_fields, allow_table_lookup=True,
            ) is None or ('path_binding' in projection and (
                not projection['path_binding'] or source_fields != [field]
            )):
                raise RelationContextError("关系比较使用了不支持的转换", code="relation_context_projection_invalid")
            domains.append(comparison_domain(target_type))
        if domains[0] is None or domains[0] != domains[1]:
            raise RelationContextError("关系比较两端的转换类型不可比较", code="relation_context_projection_invalid")


def _projected_operand_keys(row, join, side, lookup_resolver=None):
    from services.relationship_key_projection import MAX_PATH_BRANCHES, PathProjectionLimitExceeded, is_scalar_identity_value, project_join_keys

    field = join[side + "_field"]
    projection = join.get(side + "_projection")
    if projection is None:
        if not is_scalar_identity_value(row.get(field)):
            return frozenset()
        key = _bound_value(row, field, {field: join.get(side + "_binding")})
        return frozenset() if _is_blank(key) else frozenset((key,))

    from services.mapping_lookup import _LookupPending

    try:
        return project_join_keys(row, field, projection, lookup_resolver=lookup_resolver)
    except _LookupPending:
        raise
    except PathProjectionLimitExceeded as exc:
        raise RelationContextLimitExceeded(
            code='relation_context_projection_path_budget_exceeded', limit=MAX_PATH_BRANCHES, observed=exc.observed,
            detail=f"关系取值路径展开超过安全上限：{join[side + '_table']}.{field}",
        ) from exc
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise RelationContextError(f"关系比较转换失败：{join[side + '_table']}.{field}",
                                   code="relation_context_projection_failed") from exc


def projected_context_match(joins, driver_table, context, lookup_resolver=None) -> dict[str, bool]:
    """核对提供的真实行，保留转换空值和实际未命中的区别。"""
    matched = True
    driver_blank = False
    for join in joins:
        operator = join.get("operator") or "field_eq"
        left_table = join["left_table"]
        left = _projected_operand_keys(context.get(left_table) or {}, join, "left", lookup_resolver)
        if operator == "field_eq":
            right_table = join["right_table"]
            right = _projected_operand_keys(context.get(right_table) or {}, join, "right", lookup_resolver)
            if (left_table == driver_table and not left) or (right_table == driver_table and not right):
                driver_blank = True
            if left.isdisjoint(right):
                matched = False
        elif not left or (operator == "literal_eq" and _text(join.get("literal")) not in left):
            matched = False
    return {"matched": matched, "driver_blank": driver_blank}


async def _prepare_projection_keys(batch, operands):
    from services.mapping_lookup import _LookupPending

    if batch is None:
        return
    for _ in range(9):
        for row, join, side in operands:
            try:
                _projected_operand_keys(row, join, side, batch.resolve)
            except _LookupPending:
                continue
        if not batch.pending:
            return
        await batch.load_pending()
    raise RelationContextError('关系查表转换超过计算轮次', code='relation_context_projection_failed')


def _projected_join_conditions(table, joins, joined_tables):
    conditions = []
    for join in joins:
        if join["operator"] != "field_eq":
            continue
        if join["left_table"] == table and join["right_table"] in joined_tables:
            conditions.append((join, "left", "right"))
        elif join["right_table"] == table and join["left_table"] in joined_tables:
            conditions.append((join, "right", "left"))
    return conditions


def _projected_fields_for_role(spec, table, default, joins):
    required_fields = spec.get("required_fields") or {}
    if not isinstance(required_fields, Mapping):
        raise RelationContextError("关系比较需要按来源角色声明字段列表", code="relation_context_projection_invalid")
    scoped = required_fields.get(table, default)
    if scoped is None and table not in required_fields:
        return None
    if not isinstance(scoped, list) or any(not isinstance(field, str) or not field for field in scoped):
        raise RelationContextError("关系比较需要物理来源字段列表", code="relation_context_projection_invalid")
    fields = list(scoped)
    for join in joins:
        for side in ("left", "right"):
            if join[side + "_table"] != table:
                continue
            fields.append(join[side + "_field"])
            fields.extend((join.get(side + "_projection") or {}).get("source_fields") or [])
    return list(dict.fromkeys(fields))


def _projected_candidate_fields(spec, table, schema_columns, joins):
    fields = _projected_fields_for_role(spec, table, list(schema_columns), joins)
    if not fields or not set(fields).issubset(schema_columns):
        raise RelationContextError(f"关系比较引用了来源角色 {table} 中未登记的字段",
                                   code="relation_context_projection_fields_invalid")
    return fields


def _combo_matches_literal_filters(
    row: Mapping[str, Any],
    literal_filters: Sequence[tuple[str, Any]],
    bindings: Mapping[str, Any] | None = None,
) -> bool:
    for field, literal in literal_filters:
        value = _bound_value(row, field, bindings)
        if literal is None:
            if _is_blank(value):
                return False
        elif _text(value) != _text(literal):
            return False
    return True


def _join_key(
    row: Mapping[str, Any],
    fields: Sequence[str],
    bindings: Mapping[str, Any] | None = None,
) -> tuple[str, ...] | None:
    values: list[str] = []
    for field in fields:
        value = _bound_value(row, field, bindings)
        if _is_blank(value):
            return None
        values.append(str(value))
    return tuple(values)


def _hosted_exact_text_keys(conditions, wanted):
    """只为冻结的双端字符串直连选择下推条件，保留原投影做最终比较。"""
    from services.relationship_key_projection import comparison_domain

    filters = []
    for (join, target, anchor), keys in zip(conditions, wanted, strict=True):
        for side in (target, anchor):
            projection = join.get(side + "_projection") or {}
            field = join[side + "_field"]
            if (projection.get("execution_plan") != [] or "path_binding" in projection
                    or projection.get("source_fields") != [field]
                    or comparison_domain(projection.get("target_type")) != "string"):
                return None
        filters.append((join[target + "_field"], sorted(key.removeprefix("string:") for key in keys)))
    return filters


async def _iter_projected_rows(db, *, datasource, schema, columns, project_id, binding, text_keys=None,
                               full_scan=False, value_filters=(), key_tuples=None, row_limit=None):
    """单条语句游标遍历，在同一快照内逐页过滤，避免 OFFSET 漂移。"""
    source_type = _text(datasource.type).lower()
    table_name = _text(schema.table_name)
    scope = binding.get("row_scope") if "row_scope" in binding else resolve_row_scope_from_config(datasource.config)
    if source_type not in DATABASE_SOURCE_TYPES:
        conditions = ["project_id = :project_id", "datasource_id = :datasource_id",
                      "table_name = :table_name", "row_state <> 'deleted'"]
        keep = binding.get("row_filter_sql") or (build_keep_jsonb_sql(scope["exclusions"], match_mode=scope["match_mode"]) if scope else "")
        if keep:
            conditions.append(f"({keep})")
        params = {"project_id": int(project_id), "datasource_id": int(datasource.id), "table_name": table_name}
        for axis, (field, keys) in enumerate(text_keys or ()):
            field_param, keys_param, pointer_param = f"field_{axis}", f"keys_{axis}", f"pointer_{axis}"
            params.update({field_param: field, keys_param: keys,
                           pointer_param: "/" + field.replace("~", "~0").replace("/", "~1")})
            value = f"(row_data::jsonb -> CAST(:{field_param} AS text))"
            scalar = f"(row_data::jsonb ->> CAST(:{field_param} AS text)) COLLATE \"C\""
            sidecar = f"(source_row_ref::jsonb #> '{{typed_values,types}}') ->> CAST(:{pointer_param} AS text)"
            # JSON 字符串保持原始空格、大小写和长度。数值或侧车类型可由 Python 重写文本，
            # 作为宽候选读取后仍按真实投影核对，不能直接用 JSONB 文本替代 Python str。
            conditions.append(
                f"(CASE jsonb_typeof({value}) WHEN 'string' THEN "
                f"({scalar} = ANY(CAST(:{keys_param} AS text[])) OR {sidecar} IS NOT NULL) "
                f"WHEN 'boolean' THEN initcap({scalar}) = ANY(CAST(:{keys_param} AS text[])) "
                "WHEN 'number' THEN TRUE ELSE FALSE END)"
            )
        result = await db.stream(text(
            f"SELECT row_data::jsonb, data_revision_id, source_row_ref, row_key FROM {PLATFORM_ROW_VIEW} WHERE "
            + " AND ".join(conditions) + " ORDER BY row_index, row_key"
        ), params, execution_options={"yield_per": PROJECTED_SCAN_PAGE_ROWS})
        try:
            async for page in result.partitions(PROJECTED_SCAN_PAGE_ROWS):
                decoded = []
                for payload, revision, source_ref, row_key in page:
                    _verify_row_revision(binding, revision, datasource_id=datasource.id,
                                         table_name=_text(getattr(schema, "table_ref", None)) or table_name)
                    row = decode_persisted_row(dict(payload or {}), source_ref)
                    row["__datagov_row_key"] = row_key
                    decoded.append(row)
                yield decoded
        finally:
            await result.close()
        return

    dialect = dialect_for_source_type(source_type)
    config = await hydrate_datasource_config(db, project_id=int(datasource.project_id), connector_key=source_type,
                                            config=datasource.config or {}, datasource_id=int(datasource.id))
    connector = connector_manager.get_connector(source_type, config)
    table_ref = _text(getattr(schema, "table_ref", None)) or (
        _text(schema.schema_name) + "." + table_name if _text(schema.schema_name) else table_name)
    scope_columns = {_text(item.get("name") or item.get("field_name"))
                     for item in getattr(schema, "columns", None) or [] if isinstance(item, Mapping)} or set(columns)
    keep = build_keep_sql_where(scope["exclusions"], scope_columns, match_mode=scope["match_mode"]) if scope else ""
    sql = build_online_select_sql(dialect=dialect, table_ref=table_ref, columns=columns,
                                 value_filters=value_filters, key_tuples=key_tuples, literal_filters=[],
                                 limit=row_limit if full_scan else MAX_PROJECTED_SCAN_ROWS + 1,
                                 keep_where=keep, order_by=sortable_order_columns(schema, columns))
    session = None
    cursor_token = SOURCE_SCAN_CONTEXT.get()
    if cursor_token:
        candidate_session = source_scan_sessions.get(cursor_token, project_id=int(datasource.project_id))
        # External dictionary lookups historically read their bound keys on a
        # separate connection when the driver cannot open a second active cursor.
        keyed_lookup = bool(value_filters or key_tuples)
        if (candidate_session.datasource_id == int(datasource.id)
                and (not keyed_lookup or source_type in {"postgres", "postgresql", "oracle"})):
            session = candidate_session
    if session is not None:
        # Serialize operations on the shared connection. A yielded page can itself
        # request a dictionary lookup on that connection before fetching the next.
        cursor = None
        pg = source_type in {"postgres", "postgresql"}
        try:
            if not pg and source_type != "oracle":
                raise RelationContextError("该来源无法在驱动快照中执行转换关系扫描",
                                           code="relation_context_projection_snapshot_unsupported")
            async with session.lock:
                if pg:
                    cursor = "projected_" + uuid4().hex
                    await session.scan.connection.execute(f'DECLARE "{cursor}" NO SCROLL CURSOR FOR {sql}')
                else:
                    cursor = session.scan.connection.cursor()
                    await cursor.execute(sql)
            while True:
                async with session.lock:
                    if pg:
                        page = [dict(row) for row in await session.scan.connection.fetch(
                            f'FETCH FORWARD {PROJECTED_SCAN_PAGE_ROWS} FROM "{cursor}"')]
                    else:
                        names = [item[0] for item in cursor.description or []]
                        page = [dict(zip(names, row)) for row in await cursor.fetchmany(PROJECTED_SCAN_PAGE_ROWS)]
                    session.touched = time.monotonic()
                if not page:
                    break
                yield page
        finally:
            try:
                if cursor is not None:
                    async with session.lock:
                        if pg:
                            await session.scan.connection.execute(f'CLOSE "{cursor}"')
                        else:
                            closed = cursor.close()
                            if inspect.isawaitable(closed):
                                await closed
            finally:
                await connector.close()
        return
    scan = NativeSourceScan(connector, source_type, sql)
    try:
        await scan.open()
        while True:
            page = await scan.fetch(PROJECTED_SCAN_PAGE_ROWS)
            if not page:
                break
            yield page
            if not scan.has_more:
                break
    finally:
        await scan.close()


async def _fetch_projected_candidates(
    db, *, spec, catalog, project_id, table, datasource_id, joins, matches=None, scan_cache=None,
    prepare_page=None, text_keys=None, keyed_row_limit=None, evidence_limits=None,
):
    datasource = catalog.datasource(datasource_id)
    schema = catalog.schema(datasource_id, table)
    source_columns = catalog.columns(datasource_id, table)
    columns = _projected_candidate_fields(spec, table, source_columns, joins)
    row_limit = min(MAX_PROJECTED_CANDIDATE_ROWS, current_limits()["candidate_rows"])
    if text_keys:
        row_limit = min(keyed_row_limit, MAX_KEYED_PROJECTED_CANDIDATE_ROWS, current_limits()["candidate_rows"])
    rows = []
    selected_bytes = 0
    scanned_rows = 0
    scanned_bytes = 0
    label = f"{datasource_id}.{schema.table_name}"

    def check_budget(code, observed, limit):
        if observed > limit:
            raise RelationContextLimitExceeded(code=code, limit=limit, observed=observed,
                                               detail=f"关系比较读取超过安全预算：{label}")

    binding = _binding(catalog, table)
    # Reuse only complete scans inside one resolver request. Physical scope and
    # projected fields are part of the key because aliases are not source identities.
    cache_key = None
    cached = None
    if not text_keys and scan_cache is not None and _text(datasource.type).lower() not in DATABASE_SOURCE_TYPES:
        cache_key = (project_id, datasource_id, schema.table_name, tuple(sorted(columns)),
                     json.dumps(binding, sort_keys=True, default=str))
        cached = scan_cache.get(cache_key)
    retained = []
    retained_bytes = 0
    retain = cache_key is not None and cached is None and len(scan_cache) < 4

    async def cached_pages():
        yield cached

    pages = (cached_pages() if cached is not None else
             _iter_projected_rows(db, datasource=datasource, schema=schema, columns=columns,
                                  project_id=project_id, binding=binding,
                                  **({"text_keys": text_keys} if text_keys else {})))
    try:
        async with asyncio.timeout(MAX_PROJECTED_SCAN_SECONDS):
            async for page in pages:
                if prepare_page is not None:
                    await prepare_page(page)
                for row in page:
                    scanned_rows += 1
                    row_bytes = _json_size_bytes(row)
                    scanned_bytes += row_bytes
                    check_budget("relation_context_projection_scan_rows_exceeded", scanned_rows, MAX_PROJECTED_SCAN_ROWS)
                    check_budget("relation_context_projection_scan_bytes_exceeded", scanned_bytes, MAX_PROJECTED_SCAN_BYTES)
                    if retain:
                        retained_bytes += row_bytes
                        if retained_bytes > 2 * 1024 * 1024 or len(retained) >= 2_000:
                            retain = False
                            retained.clear()
                        else:
                            retained.append(row)
                    if matches is not None and not matches(row):
                        continue
                    selected = {key: value for key, value in row.items() if key in columns or key == "__datagov_row_key"}
                    selected_bytes += _json_size_bytes(selected)
                    check_budget("relation_context_projection_candidate_rows_exceeded", len(rows) + 1, row_limit)
                    check_budget("relation_context_projection_candidate_bytes_exceeded", selected_bytes, MAX_PROJECTED_CANDIDATE_BYTES)
                    rows.append(selected)
    except TimeoutError as exc:
        limit_error = RelationContextLimitExceeded(
            code="relation_context_projection_scan_time_exceeded", limit=MAX_PROJECTED_SCAN_SECONDS,
            observed=MAX_PROJECTED_SCAN_SECONDS + 1, detail=f"关系比较扫描超时：{label}",
        )
        if evidence_limits is None:
            raise limit_error from exc
        evidence_limits.append(limit_error)
        retain = False
    except RelationContextLimitExceeded as exc:
        if evidence_limits is None:
            raise
        evidence_limits.append(exc)
        retain = False
    finally:
        await pages.aclose()
    if retain:
        scan_cache[cache_key] = retained
    return rows


async def resolve_relation_contexts(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    driver_table: str,
    driver_rows: Mapping[int, Mapping[str, Any]],
    relation_specs: Sequence[Mapping[str, Any]],
    max_fanout_per_row: int,
    max_context_rows: int,
    max_context_bytes: int,
    batch_size: int = 1_000,
    _scan_cache=None,
    _lookup_batch=None,
    _evidence_limits: list[RelationContextLimitExceeded] | None = None,
    _evidence_keyed_rows: int | None = None,
) -> dict[int, dict[str, list[dict[str, dict[str, Any]]]]]:
    """解析本批驱动行的多表关系上下文（只读、有界）。"""

    del batch_size  # 读取分块由 MAX_IN_VALUES_PER_QUERY / 预算控制
    driver_table = _text(driver_table)
    if not driver_table:
        raise RelationContextError("关系上下文缺少驱动表", code="relation_context_driver_missing")
    normalized_rows: dict[int, dict[str, Any]] = {}
    for raw_index, raw_row in (driver_rows or {}).items():
        try:
            row_index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if isinstance(raw_row, Mapping):
            normalized_rows[row_index] = {str(key): value for key, value in raw_row.items()}
    if not normalized_rows:
        return {}
    if len(normalized_rows) > MAX_DRIVER_ROWS:
        raise RelationContextLimitExceeded(
            code="relation_context_driver_rows_exceeded",
            limit=MAX_DRIVER_ROWS,
            observed=len(normalized_rows),
            detail=f"单批驱动行数超过上限（{MAX_DRIVER_ROWS}）",
        )
    specs = [spec for spec in (relation_specs or []) if isinstance(spec, Mapping)]
    if len(specs) > MAX_RELATION_SPECS:
        raise RelationContextLimitExceeded(
            code="relation_context_specs_exceeded",
            limit=MAX_RELATION_SPECS,
            observed=len(specs),
            detail=f"单批关系数超过上限（{MAX_RELATION_SPECS}）",
        )
    if not specs:
        return {}

    limits = current_limits()
    batch_row_limit = max(1, min(int(max_context_rows or 1), limits["max_rows"]))
    batch_byte_limit = max(1, min(int(max_context_bytes or 1), limits["max_bytes"]))
    fanout_limit = max(1, min(int(max_fanout_per_row or 1), limits["max_fanout"]))

    datasource_ids: set[int] = {int(datasource_id)}
    for spec in specs:
        for table, table_datasource in (spec.get("table_datasources") or {}).items():
            try:
                datasource_ids.add(int(table_datasource))
            except (TypeError, ValueError):
                continue
    base_catalog = await load_source_catalog(db, project_id=int(project_id), datasource_ids=sorted(datasource_ids))

    resolved: dict[int, dict[str, list[dict[str, dict[str, Any]]]]] = defaultdict(lambda: defaultdict(list))
    context_row_count = 0
    context_byte_count = 0

    for spec in specs:
        catalog = _bind_catalog(base_catalog, spec)
        relationship_key = _text(spec.get("relationship_key"))
        spec_driver_table = _text(spec.get("driver_table")) or driver_table
        if not relationship_key:
            raise RelationContextError("关系上下文缺少关系键", code="relation_context_key_missing")
        if spec_driver_table != driver_table:
            # 本批驱动行只属于这一个驱动表；其它驱动表的关系由它自己的扫描批次处理。
            continue
        joins = _normalized_joins(spec)
        projected = _uses_join_projection(joins)
        lookup_batch = None
        if projected:
            lookup_batch = await _authorize_projected_lookups(db, project_id, spec, joins, _lookup_batch)
        lookup_resolver = lookup_batch.resolve if lookup_batch else None
        bindings_by_table = {table: _join_bindings(joins, table)
                             for table in {join.get(side + "_table") for join in joins for side in ("left", "right")}}
        if not joins:
            raise RelationContextError(
                f"关系 {relationship_key} 缺少连接条件",
                code="relation_context_join_missing",
            )
        table_datasources = {
            _text(table): int(value)
            for table, value in (spec.get("table_datasources") or {}).items()
            if _text(table)
        }
        driver_datasource_id = int(spec.get("driver_datasource_id") or table_datasources.get(driver_table) or datasource_id)
        table_datasources.setdefault(driver_table, driver_datasource_id)

        order, anchor_filters, literal_filters = build_chain(
            relationship_key=relationship_key,
            driver_table=driver_table,
            joins=joins,
        )
        if projected and (driver_datasource_id != datasource_id or any(table not in table_datasources for table in order)):
            raise RelationContextError("关系比较需要唯一绑定各来源角色及当前驱动源",
                                       code="relation_context_projection_source_invalid")
        for table in order:
            table_datasources.setdefault(table, driver_datasource_id)

        cardinality = _text(spec.get("cardinality")).lower()
        driver_side = _text(spec.get("driver_side")).lower()
        allows_expansive_fanout = (
            cardinality in {"many_to_many", "n:n", "m:n"}
            or (driver_side == "from" and cardinality in {"one_to_many", "1:n"})
            or (driver_side == "to" and cardinality in {"many_to_one", "n:1"})
        )
        relation_row_limit = batch_row_limit
        if (_evidence_keyed_rows is not None and projected
                and all(_text(catalog.datasource(table_datasources[table]).type).lower() not in DATABASE_SOURCE_TYPES
                        for table in order)
                and all(join["operator"] == "field_eq" for join in joins)
                and _hosted_exact_text_keys([(join, "left", "right") for join in joins], [()] * len(joins))):
            relation_row_limit = min(int(_evidence_keyed_rows), limits["max_rows"])
        relation_fanout_limit = relation_row_limit if allows_expansive_fanout else fanout_limit
        if projected and any('path_binding' in (join.get(side + '_projection') or {})
                             for join in joins for side in ('left', 'right')):
            relation_fanout_limit = min(relation_fanout_limit, fanout_limit)

        driver_fields = _projected_fields_for_role(spec, driver_table, None, joins) if projected else None
        driver_field_set = set(driver_fields) if driver_fields is not None else None
        # 每个上下文只携带声明的身份字段和比较字段。未声明驱动列的调用方保留完整行。
        combos: dict[int, list[dict[str, dict[str, Any]]]] = {
            row_index: [{driver_table: {key: value for key, value in row.items()
                                       if driver_field_set is None or key in driver_field_set}}]
            for row_index, row in normalized_rows.items()
        }
        joined_tables = {driver_table}
        for table in order:
            datasource_for_table = table_datasources.get(table, driver_datasource_id)
            datasource = catalog.datasource(datasource_for_table)
            source_type = _text(datasource.type).lower()
            table_columns = catalog.columns(datasource_for_table, table)
            target_bindings = bindings_by_table.get(table, {})
            conditions = _join_conditions_for_table(table=table, joins=joins, joined_tables=joined_tables)
            if not conditions:
                raise RelationContextError(
                    f"关系 {relationship_key} 的来源表 {table} 无法从驱动表连通",
                    code="relation_context_chain_disconnected",
                )

            remaining_rows = relation_row_limit - context_row_count
            if remaining_rows <= 0:
                raise RelationContextLimitExceeded(
                    code="relation_context_row_budget_exceeded",
                    limit=batch_row_limit,
                    observed=context_row_count + 1,
                    detail="当前源批次返回的关系上下文行数超过上限",
                )
            if projected:
                projected_conditions = _projected_join_conditions(table, joins, joined_tables)
                await _prepare_projection_keys(lookup_batch, [
                    (entry.get(join[anchor + '_table']) or {}, join, anchor)
                    for entries in combos.values() for entry in entries
                    for join, _target, anchor in projected_conditions
                ] if lookup_batch else ())
                anchor_keys = {}
                for row_index, entries in combos.items():
                    for entry_index, entry in enumerate(entries):
                        anchor_keys[(row_index, entry_index)] = tuple(
                            _projected_operand_keys(entry.get(join[anchor + '_table']) or {}, join, anchor, lookup_resolver)
                            for join, _target, anchor in projected_conditions
                        )
                wanted = [set() for _ in projected_conditions]
                for keys in anchor_keys.values():
                    if all(keys):
                        for axis, values in enumerate(keys):
                            wanted[axis].update(values)
                # 每个子句索引候选行编号。不同路径键命中同一行时只保留一次，且无需展开复合键的笛卡尔积。
                candidate_masks = [dict() for _ in projected_conditions]
                candidates = []
                if all(wanted):
                    anchor_masks = [dict() for _ in projected_conditions]
                    for index, keys in enumerate(anchor_keys.values()):
                        if all(keys):
                            bit = 1 << index
                            for masks, values in zip(anchor_masks, keys):
                                for value in values:
                                    masks[value] = masks.get(value, 0) | bit

                    async def prepare_page(page):
                        await _prepare_projection_keys(lookup_batch, [
                            (row, join, target) for row in page
                            for join, target, _anchor in projected_conditions
                        ])

                    def matches_candidate(candidate):
                        if not _combo_matches_literal_filters(candidate, literal_filters.get(table, []), target_bindings):
                            return False
                        keys = [_projected_operand_keys(candidate, join, target, lookup_resolver)
                                for join, target, _anchor in projected_conditions]
                        # 同一已有上下文必须满足全部子句，跨行拼出的复合键不占命中预算。
                        common = None
                        for masks, values in zip(anchor_masks, keys):
                            axis_matches = 0
                            for value in values:
                                axis_matches |= masks.get(value, 0)
                            common = axis_matches if common is None else common & axis_matches
                            if not common:
                                return False
                        return bool(common)

                    text_keys = (_hosted_exact_text_keys(projected_conditions, wanted)
                                 if source_type not in DATABASE_SOURCE_TYPES else None)
                    candidates = await _fetch_projected_candidates(
                        db, spec=spec, catalog=catalog, project_id=project_id, table=table,
                        datasource_id=datasource_for_table, joins=joins, matches=matches_candidate,
                        **({'prepare_page': prepare_page} if lookup_batch else {}),
                        **({'scan_cache': _scan_cache} if _scan_cache is not None else {}),
                        **({'text_keys': text_keys, 'keyed_row_limit': remaining_rows} if text_keys else {}),
                        **({'evidence_limits': _evidence_limits} if _evidence_limits is not None else {}),
                    )
                    for index, candidate in enumerate(candidates):
                        if not _combo_matches_literal_filters(candidate, literal_filters.get(table, []), target_bindings):
                            continue
                        keys = [_projected_operand_keys(candidate, join, target, lookup_resolver) & wanted[axis]
                                for axis, (join, target, _anchor) in enumerate(projected_conditions)]
                        if all(keys):
                            for masks, values in zip(candidate_masks, keys):
                                for value in values:
                                    masks[value] = masks.get(value, 0) | (1 << index)
                allocated_rows = 0
                allocated_bytes = context_byte_count
                complete_candidates = not _evidence_limits
                allocation_exhausted = False
                for row_index, entries in combos.items():
                    next_entries = []
                    fanout_exhausted = False
                    for entry_index, entry in enumerate(entries):
                        matching = (1 << len(candidates)) - 1
                        for masks, values in zip(candidate_masks, anchor_keys[(row_index, entry_index)]):
                            axis_matches = 0
                            for value in values:
                                axis_matches |= masks.get(value, 0)
                            matching &= axis_matches
                            if not matching:
                                break
                        matched_indices = []
                        while matching:
                            lowest_bit = matching & -matching
                            matched_indices.append(lowest_bit.bit_length() - 1)
                            matching ^= lowest_bit
                        matches = (candidates[index] for index in matched_indices) if matched_indices else (({},) if complete_candidates else ())
                        for match in matches:
                            if len(next_entries) >= relation_fanout_limit:
                                exc = RelationContextLimitExceeded(
                                    code='relation_fanout_budget_exceeded', limit=relation_fanout_limit,
                                    observed=len(next_entries) + 1,
                                    detail=f'驱动行 {row_index} 的关系 {relationship_key} fan-out 超过上限',
                                )
                                if _evidence_limits is None:
                                    raise exc
                                if not _evidence_limits:
                                    _evidence_limits.append(exc)
                                fanout_exhausted = True
                                break
                            context = {**entry, table: match}
                            next_bytes = allocated_bytes + _json_size_bytes(context)
                            if allocated_rows >= remaining_rows or next_bytes > batch_byte_limit:
                                row_overflow = allocated_rows >= remaining_rows
                                exc = RelationContextLimitExceeded(
                                    code="relation_context_row_budget_exceeded" if row_overflow else "relation_context_byte_budget_exceeded",
                                    limit=remaining_rows if row_overflow else batch_byte_limit,
                                    observed=allocated_rows + 1 if row_overflow else next_bytes,
                                    detail="关系比较的连接上下文超过安全上限",
                                )
                                if _evidence_limits is None:
                                    raise exc
                                if not _evidence_limits:
                                    _evidence_limits.append(exc)
                                allocation_exhausted = True
                                break
                            allocated_rows += 1
                            allocated_bytes = next_bytes
                            next_entries.append(context)
                        if allocation_exhausted or fanout_exhausted:
                            break
                    combos[row_index] = next_entries
                    if allocation_exhausted:
                        # 未到达的驱动行没有完成当前跳，不能保留前一跳的上下文。
                        combos = {index: values for index, values in combos.items()
                                  if all(table in context for context in values)}
                        break
                joined_tables.add(table)
                continue

            condition_fields = [item[0] for item in conditions]

            # 候选值 = 当前所有组合在锚点字段上的取值（去重后有界）。
            anchor_values: dict[str, list[Any]] = {field: [] for field in condition_fields}
            for entries in combos.values():
                for context in entries:
                    for target_field, anchor_table, anchor_field in conditions:
                        anchor_row = context.get(anchor_table) or {}
                        anchor_values[target_field].append(_bound_value(anchor_row, anchor_field, bindings_by_table.get(anchor_table)))
            # 任一锚点字段没有可比较的取值 ⇒ 不可能有候选行（空值不参与等值连接）。
            if any(not any(not _is_blank(item) for item in values) for values in anchor_values.values()):
                for row_index, entries in combos.items():
                    combos[row_index] = [{**context, table: {}} for context in entries]
                joined_tables.add(table)
                continue
            value_filters = [
                (field, [item for item in values if not _is_blank(item)])
                for field, values in anchor_values.items()
            ]
            literal_filters_for_table = literal_filters.get(table, [])
            candidate_limit = min(remaining_rows + 1, MAX_CANDIDATE_ROWS_PER_QUERY, limits["candidate_rows"])

            if source_type in DATABASE_SOURCE_TYPES:
                candidates = await _fetch_online_rows(
                    db,
                    datasource=datasource,
                    table_name=_text(catalog.schema(datasource_for_table, table).table_name),
                    schema=catalog.schema(datasource_for_table, table),
                    columns=table_columns,
                    value_filters=value_filters,
                    literal_filters=literal_filters_for_table,
                    row_limit=candidate_limit,
                    order_by=sortable_order_columns(catalog.schema(datasource_for_table, table), table_columns),
                    source_binding=_binding(catalog, table),
                    value_bindings=target_bindings,
                )
            else:
                candidates = await _fetch_platform_rows(
                    db,
                    project_id=int(project_id),
                    datasource_id=datasource_for_table,
                    table_name=_text(catalog.schema(datasource_for_table, table).table_name),
                    value_filters=value_filters,
                    literal_filters=literal_filters_for_table,
                    row_limit=candidate_limit + 1,
                    source_binding=_binding(catalog, table),
                    datasource=datasource,
                    value_bindings=target_bindings,
                )
            _raise_if_candidates_overflow(table_label=f"{datasource_for_table}.{table}", observed=len(candidates),
                                         limit=candidate_limit)
            candidates = [
                row for row in candidates if _combo_matches_literal_filters(row, literal_filters_for_table, target_bindings)
            ]
            index: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
            for row in candidates:
                key = _join_key(row, condition_fields, target_bindings)
                if key is None:
                    continue
                index[key].append(row)

            allocated_rows = 0
            allocated_bytes = context_byte_count + sum(_json_size_bytes(context) for entries in combos.values() for context in entries)

            def append_context(bucket, context):
                nonlocal allocated_rows, allocated_bytes
                allocated_rows += 1
                allocated_bytes += _json_size_bytes(context)
                if allocated_rows > batch_row_limit:
                    raise RelationContextLimitExceeded(
                        code="relation_context_row_budget_exceeded", limit=batch_row_limit,
                        observed=allocated_rows, detail="关系中间连接行数超过安全上限，改用流式连接",
                    )
                if allocated_bytes > batch_byte_limit:
                    raise RelationContextLimitExceeded(
                        code="relation_context_byte_budget_exceeded", limit=batch_byte_limit,
                        observed=allocated_bytes, detail="关系中间连接内存超过安全上限，改用流式连接",
                    )
                bucket.append(context)

            for row_index, entries in combos.items():
                next_entries: list[dict[str, dict[str, Any]]] = []
                for context in entries:
                    key_values: list[str] = []
                    missing = False
                    for _target_field, anchor_table, anchor_field in conditions:
                        anchor_value = _bound_value(context.get(anchor_table) or {}, anchor_field, bindings_by_table.get(anchor_table))
                        if _is_blank(anchor_value):
                            missing = True
                            break
                        key_values.append(str(anchor_value))
                    matches = [] if missing else index.get(tuple(key_values), [])
                    if matches:
                        for match in matches:
                            append_context(next_entries, {**context, table: match})
                    else:
                        append_context(next_entries, {**context, table: {}})
                allocated_bytes -= sum(_json_size_bytes(context) for context in entries)
                combos[row_index] = next_entries

            joined_tables.add(table)

        for row_index, entries in combos.items():
            for context in entries:
                context_row_count += 1
                if context_row_count > relation_row_limit:
                    raise RelationContextLimitExceeded(
                        code="relation_context_row_budget_exceeded",
                        limit=relation_row_limit,
                        observed=context_row_count,
                        detail="当前源批次返回的关系上下文行数超过上限",
                    )
                bucket = resolved[row_index][relationship_key]
                if len(bucket) + 1 > relation_fanout_limit:
                    raise RelationContextLimitExceeded(
                        code="relation_fanout_budget_exceeded",
                        limit=relation_fanout_limit,
                        observed=len(bucket) + 1,
                        detail=f"驱动行 {row_index} 的关系 {relationship_key} fan-out 超过上限",
                    )
                context_byte_count += _json_size_bytes(context)
                if context_byte_count > batch_byte_limit:
                    raise RelationContextLimitExceeded(
                        code="relation_context_byte_budget_exceeded",
                        limit=batch_byte_limit,
                        observed=context_byte_count,
                        detail="当前源批次返回的关系上下文字节数超过上限",
                    )
                bucket.append(context)

    return {
        int(row_index): {str(key): list(values) for key, values in relation_values.items()}
        for row_index, relation_values in resolved.items()
    }


async def _iter_chain_contexts(
    *,
    db: AsyncSession,
    catalog: Any,
    project_id: int,
    datasource_id: int,
    driver_table: str,
    driver_row: Mapping[str, Any],
    order: Sequence[str],
    joins: Sequence[Mapping[str, Any]],
    literal_filters: Mapping[str, list[tuple[str, Any]]],
    table_datasources: Mapping[str, int],
    driver_datasource_id: int,
    candidate_page_size: int = 200,
) -> AsyncIterator[dict[str, dict[str, Any]]]:
    """流式生成一个驱动行的关系上下文（候选行按页读取，不构造整批列表）。"""

    bindings_by_table = {table: _join_bindings(joins, table)
                         for table in {join.get(side + "_table") for join in joins for side in ("left", "right")}}

    async def walk(
        index: int,
        context: dict[str, dict[str, Any]],
        joined: set[str],
    ) -> AsyncIterator[dict[str, dict[str, Any]]]:
        if index >= len(order):
            yield context
            return
        table = order[index]
        datasource_for_table = int(table_datasources.get(table, driver_datasource_id) or driver_datasource_id)
        datasource = catalog.datasource(datasource_for_table)
        source_type = _text(datasource.type).lower()
        table_columns = catalog.columns(datasource_for_table, table)
        target_bindings = bindings_by_table.get(table, {})
        conditions = _join_conditions_for_table(table=table, joins=joins, joined_tables=joined)
        if not conditions:
            raise RelationContextError(
                f"关系来源表 {table} 无法从驱动表连通",
                code="relation_context_chain_disconnected",
            )
        literal_filters_for_table = literal_filters.get(table, [])
        anchor_values = [_bound_value(context.get(anchor_table) or {}, field, bindings_by_table.get(anchor_table))
                         for _, anchor_table, field in conditions]
        target_fields = [field for field, _, _ in conditions]
        if any(_is_blank(value) for value in anchor_values):
            async for child in walk(index + 1, {**context, table: {}}, joined | {table}):
                yield child
            return
        value_filters = [(field, [value]) for field, value in zip(target_fields, anchor_values, strict=True)]
        wanted_key = tuple(str(value) for value in anchor_values)
        table_name = _text(catalog.schema(datasource_for_table, table).table_name)
        table_schema = catalog.schema(datasource_for_table, table)
        produced = False
        offset = 0
        page_size = min(max(1, int(candidate_page_size)), current_limits()["candidate_rows"])
        while True:
            try:
                if source_type in DATABASE_SOURCE_TYPES:
                    candidates = await _fetch_online_rows(
                        db,
                        datasource=datasource,
                        table_name=table_name,
                        schema=table_schema,
                        columns=table_columns,
                        value_filters=value_filters,
                        literal_filters=literal_filters_for_table,
                        row_limit=page_size,
                        offset=offset,
                        order_by=sortable_order_columns(table_schema, table_columns),
                        page_mode=True,
                        source_binding=_binding(catalog, table),
                        value_bindings=target_bindings,
                    )
                else:
                    candidates = await _fetch_platform_rows(
                        db,
                        project_id=int(project_id),
                        datasource_id=datasource_for_table,
                        table_name=table_name,
                        value_filters=value_filters,
                        literal_filters=literal_filters_for_table,
                        row_limit=page_size,
                        offset=offset,
                        source_binding=_binding(catalog, table),
                        datasource=datasource,
                        value_bindings=target_bindings,
                    )
            except RelationContextLimitExceeded:
                if page_size <= 1:
                    raise
                page_size = max(1, page_size // 2)
                continue
            fetched = len(candidates)
            candidates = [
                dict(row) for row in candidates
                if isinstance(row, Mapping) and _join_key(row, target_fields, target_bindings) == wanted_key
                and _combo_matches_literal_filters(row, literal_filters_for_table, target_bindings)
            ]
            for candidate in candidates:
                produced = True
                async for child in walk(index + 1, {**context, table: candidate}, joined | {table}):
                    yield child
            if fetched < page_size:
                break
            offset += fetched
        if not produced:
            async for child in walk(index + 1, {**context, table: {}}, joined | {table}):
                yield child

    driver_context = {driver_table: dict(driver_row)}
    async for context in walk(0, driver_context, {driver_table}):
        yield context


async def _authorize_projected_lookups(db, project_id, spec, joins, lookup_batch, *, full_sync=False):
    from services.mapping_lookup import MappingLookupBatch, table_lookup_source
    from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard

    _validate_join_projections(joins)
    sources = {source for join in joins for side in ('left', 'right')
               for step in (join.get(side + '_projection') or {}).get('execution_plan', [])
               if step['type'] in {'lookup_map', 'lookup', 'dictionary_lookup'}
               if (source := table_lookup_source(step['params'])) is not None}
    if not sources:
        return None
    refs = [{'datasource_id': source.datasource_id, 'table_name': source.table_ref or source.table,
             'field_name': field} for source in sources for field in (*source.match_fields, source.return_field)]
    await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, refs=refs, read_only=True)
    batch = lookup_batch or MappingLookupBatch(db, project_id, use_current_transaction=True, full_sync=full_sync)
    await batch.verify_source_revisions(spec.get('lookup_sources') or [])
    return batch


async def _stream_projected_join(db, *, project_id, datasource_id, catalog, spec, joins, driver_table,
                                 normalized_rows, order, literal_filters, table_datasources, cache, cache_stack, local_stack):
    """Index each frozen candidate source once, then enumerate LEFT JOIN paths in driver order."""
    from services.relation_candidate_index import CandidateIndex
    from services.source_wire_values import encode_wire_value, decode_wire_value

    if int(spec.get("driver_datasource_id") or datasource_id) != int(datasource_id) or any(
        role not in (spec.get("table_datasources") or {}) for role in order
    ):
        raise RelationContextError("关系比较需要唯一绑定各来源角色及当前驱动源",
                                   code="relation_context_projection_source_invalid")
    lookup = await _authorize_projected_lookups(db, project_id, spec, joins, None, full_sync=True)
    operands = defaultdict(list)
    for number, join in enumerate(joins):
        for side in ("left", "right"):
            if role := join.get(side + "_table"):
                operands[role].append((str(number) + side, join, side))

    async def project(role, rows):
        if lookup:
            await _prepare_projection_keys(lookup, [(row, join, side) for row in rows for _, join, side in operands[role]])
        resolver = lookup.resolve if lookup else None
        result = [(row, {token: sorted(_projected_operand_keys(row, join, side, resolver))
                         for token, join, side in operands[role]}) for row in rows]
        if lookup:
            # Keys have been materialized into the index. Release page-local dictionary values.
            lookup.values.clear()
            lookup.stats.clear()
        return result

    fields = _projected_fields_for_role(spec, driver_table, None, joins)
    drivers = await project(driver_table, [row if fields is None else {k: row[k] for k in fields if k in row}
                                           for row in normalized_rows.values()])
    joined = {driver_table}
    hops = []
    for role in order:
        conditions = _projected_join_conditions(role, joins, joined)
        axes = [(str(joins.index(join)) + target, join[anchor + "_table"], str(joins.index(join)) + anchor)
                for join, target, anchor in conditions]
        if not axes:
            raise RelationContextError(f"关系来源表 {role} 无法从驱动表连通", code="relation_context_chain_disconnected")
        source_id = table_datasources[role]
        datasource = catalog.datasource(source_id)
        schema = catalog.schema(source_id, role)
        columns = _projected_candidate_fields(spec, role, catalog.columns(source_id, role), joins)
        binding = _binding(catalog, role)
        first_hop = joined == {driver_table}
        wanted = ([{key for _, keys in drivers for key in keys[anchor]} for _, _, anchor in axes]
                  if first_hop else [])
        text_keys = (_hosted_exact_text_keys(conditions, wanted) if first_hop
                     and _text(datasource.type).lower() not in DATABASE_SOURCE_TYPES else None)
        cache_key = json.dumps([source_id, schema.table_name, binding, columns, role, joins, text_keys,
                                spec.get("lookup_sources")], sort_keys=True, default=str)
        index = cache.get(cache_key)
        if index is None:
            owner = cache_stack if len(cache) < 4 else local_stack
            index = owner.enter_context(CandidateIndex(max_rows=MAX_PROJECTED_CANDIDATE_ROWS,
                max_bytes=min(MAX_PROJECTED_CANDIDATE_BYTES, current_limits()["max_bytes"]),
                encode=encode_wire_value, decode=decode_wire_value))
            bindings = _join_bindings(joins, role)
            pages = _iter_projected_rows(db, datasource=datasource, schema=schema, columns=columns,
                                         project_id=project_id, binding=binding, full_scan=True,
                                         **({"text_keys": text_keys} if text_keys else {}))
            async with aclosing(pages):
                while not first_hop or all(wanted):
                    try:
                        async with asyncio.timeout(MAX_PROJECTED_SCAN_SECONDS):
                            page = await anext(pages)
                    except StopAsyncIteration:
                        break
                    except TimeoutError as exc:
                        raise RelationContextLimitExceeded(code="relation_context_projection_scan_time_exceeded",
                            limit=MAX_PROJECTED_SCAN_SECONDS, observed=MAX_PROJECTED_SCAN_SECONDS + 1,
                            detail=f"读取关系 {spec['relationship_key']} 的来源 {schema.table_name} 单页超时") from exc
                    selected = [{k: row[k] for k in (*columns, "__datagov_row_key") if k in row}
                                for row in page if _combo_matches_literal_filters(row, literal_filters.get(role, []), bindings)]
                    for row, keys in await project(role, selected):
                        if first_hop and any(values.isdisjoint(keys[target])
                                             for values, (target, _, _) in zip(wanted, axes)):
                            continue
                        record = [row, keys]
                        index.add(keys[axes[0][0]], record, _json_size_bytes(record))
            index.finish()
            if len(cache) < 4:
                cache[cache_key] = index
        hops.append((role, axes, index))
        joined.add(role)

    def walk(depth, path):
        if depth == len(hops):
            matched, blank = True, False
            for number, join in enumerate(joins):
                left_table, right_table = join["left_table"], join.get("right_table")
                left = path[left_table][1].get(str(number) + "left", ())
                if join["operator"] == "field_eq":
                    right = path[right_table][1].get(str(number) + "right", ())
                    blank |= (left_table == driver_table and not left) or (right_table == driver_table and not right)
                    matched &= not set(left).isdisjoint(right)
                else:
                    matched &= bool(left) and (join["operator"] != "literal_eq" or _text(join.get("literal")) in left)
            yield {role: item[0] for role, item in path.items()}, {"matched": matched, "driver_blank": blank}
            return
        role, axes, index = hops[depth]
        wanted_keys = [(target, set(path[anchor_role][1].get(anchor, ()))) for target, anchor_role, anchor in axes]
        found = False
        for row, keys in index.find(wanted_keys[0][1]):
            if all(not values.isdisjoint(keys[target]) for target, values in wanted_keys):
                found = True
                path[role] = (row, keys)
                yield from walk(depth + 1, path)
        if not found:
            path[role] = ({}, {})
            yield from walk(depth + 1, path)
        del path[role]

    if lookup:
        await lookup.verify_source_revisions(spec.get("lookup_sources") or [])
    for row_index, driver in zip(normalized_rows, drivers, strict=True):
        with closing(walk(0, {driver_table: driver})) as matches:
            for ctx, proof in matches:
                yield {"row_index": row_index, "relationship_key": spec["relationship_key"],
                       "context": ctx, "join_projection_match": proof}


async def iter_relation_contexts(db: AsyncSession, *, project_id: int, datasource_id: int, driver_table: str,
                                 driver_rows: Mapping[int, Mapping[str, Any]], relation_specs: Sequence[Mapping[str, Any]],
                                 candidate_page_size: int = 200) -> AsyncIterator[dict[str, Any]]:
    """Stream complete joins. Temporary candidate indexes have the lifetime of this request."""
    with ExitStack() as stack:
        events = _iter_relation_contexts(db, stack=stack, project_id=project_id, datasource_id=datasource_id,
                                         driver_table=driver_table, driver_rows=driver_rows, relation_specs=relation_specs,
                                         candidate_page_size=candidate_page_size)
        async with aclosing(events):
            async for event in events:
                yield event


async def _iter_relation_contexts(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    driver_table: str,
    driver_rows: Mapping[int, Mapping[str, Any]],
    relation_specs: Sequence[Mapping[str, Any]],
    candidate_page_size: int = 200,
    stack,
) -> AsyncIterator[dict[str, Any]]:
    """逐条产出关系上下文（流式终态）。

    与 ``resolve_relation_contexts`` 的区别：
    - 不构造整批 ``{row: {relationship: [contexts]}}``；
    - 候选行按 ``candidate_page_size`` 分页读取；
    - 单个关系/驱动行可以产出任意多边，由调用方逐页消费/写入。
    """

    driver_table = _text(driver_table)
    if not driver_table:
        raise RelationContextError("关系上下文缺少驱动表", code="relation_context_driver_missing")
    normalized_rows: dict[int, dict[str, Any]] = {}
    for raw_index, raw_row in (driver_rows or {}).items():
        try:
            row_index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if isinstance(raw_row, Mapping):
            normalized_rows[row_index] = {str(key): value for key, value in raw_row.items()}
    specs = [spec for spec in (relation_specs or []) if isinstance(spec, Mapping)]
    if not normalized_rows or not specs:
        return
    if len(normalized_rows) > MAX_DRIVER_ROWS:
        raise RelationContextLimitExceeded(
            code="relation_context_driver_rows_exceeded",
            limit=MAX_DRIVER_ROWS,
            observed=len(normalized_rows),
            detail=f"单批驱动行数超过上限（{MAX_DRIVER_ROWS}）",
        )
    datasource_ids: set[int] = {int(datasource_id)}
    for spec in specs:
        for _table, table_datasource in (spec.get("table_datasources") or {}).items():
            try:
                datasource_ids.add(int(table_datasource))
            except (TypeError, ValueError):
                continue
    base_catalog = await load_source_catalog(
        db,
        project_id=int(project_id),
        datasource_ids=sorted(datasource_ids),
    )
    limits = current_limits()
    scan_cache = {}
    for spec in specs:
        catalog = _bind_catalog(base_catalog, spec)
        relationship_key = _text(spec.get("relationship_key"))
        spec_driver_table = _text(spec.get("driver_table")) or driver_table
        if not relationship_key or spec_driver_table != driver_table:
            continue
        joins = _normalized_joins(spec)
        if not joins:
            raise RelationContextError(
                f"关系 {relationship_key} 缺少连接条件",
                code="relation_context_join_missing",
            )
        table_datasources = {
            _text(table): int(value)
            for table, value in (spec.get("table_datasources") or {}).items()
            if _text(table)
        }
        driver_datasource_id = int(
            spec.get("driver_datasource_id")
            or table_datasources.get(driver_table)
            or datasource_id
        )
        table_datasources.setdefault(driver_table, driver_datasource_id)
        order, _anchor_filters, literal_filters = build_chain(
            relationship_key=relationship_key,
            driver_table=driver_table,
            joins=joins,
        )
        for table in order:
            table_datasources.setdefault(table, driver_datasource_id)
        row_items = list(normalized_rows.items())
        if _uses_join_projection(joins):
            with ExitStack() as local_stack:
                stream = _stream_projected_join(db, project_id=project_id, datasource_id=datasource_id,
                    catalog=catalog, spec=spec, joins=joins, driver_table=driver_table, normalized_rows=normalized_rows,
                    order=order, literal_filters=literal_filters, table_datasources=table_datasources,
                    cache=scan_cache, cache_stack=stack, local_stack=local_stack)
                async with aclosing(stream):
                    async for event in stream:
                        yield event
            continue
        chunk_size = RELATION_CONTEXT_STREAM_CHUNK_ROWS
        for start in range(0, len(row_items), chunk_size):
            chunk_items = row_items[start:start + chunk_size]
            chunk_rows = {int(row_index): row for row_index, row in chunk_items}
            try:
                chunk_resolved = await resolve_relation_contexts(
                    db,
                    project_id=int(project_id),
                    datasource_id=int(datasource_id),
                    driver_table=driver_table,
                    driver_rows=chunk_rows,
                    relation_specs=[spec],
                    max_fanout_per_row=limits["max_fanout"],
                    max_context_rows=limits["max_rows"],
                    max_context_bytes=limits["max_bytes"],
                    batch_size=int(candidate_page_size),
                )
            except RelationContextLimitExceeded:
                # 预算超限的极端块回退到逐行流式（老路径），保证预算语义不因批量化收紧。
                for row_index, driver_row in chunk_items:
                    async for context in _iter_chain_contexts(
                        db=db,
                        catalog=catalog,
                        project_id=int(project_id),
                        datasource_id=int(datasource_id),
                        driver_table=driver_table,
                        driver_row=driver_row,
                        order=order,
                        joins=joins,
                        literal_filters=literal_filters,
                        table_datasources=table_datasources,
                        driver_datasource_id=driver_datasource_id,
                        candidate_page_size=int(candidate_page_size),
                    ):
                        yield {
                            "row_index": row_index,
                            "relationship_key": relationship_key,
                            "context": context,
                        }
                continue
            for row_index, _driver_row in chunk_items:
                for context in (chunk_resolved.get(int(row_index)) or {}).get(relationship_key) or []:
                    yield {
                        "row_index": row_index,
                        "relationship_key": relationship_key,
                        "context": context,
                    }


__all__ = [
    "RelationContextError",
    "RelationContextLimitExceeded",
    "build_chain",
    "build_online_select_sql",
    "json_native",
    "literal_sql",
    "load_source_catalog",
    "iter_relation_contexts",
    "resolve_relation_contexts",
]
