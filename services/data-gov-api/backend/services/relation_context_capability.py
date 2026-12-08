# -*- coding: utf-8 -*-
"""多表关系的「数据面上下文可解析性」判定（唯一实现，2026-10-15）。

背景：关系 `join_condition` 里出现**两条边都不含驱动表**（典型：驱动表是端点对象、
桥表承担第二跳）时，执行期不能只靠驱动行渲染端点 ID，必须由数据面按连接键补一次 JOIN：

- 平台持久化来源（文件 / staging / SQL 数据集）：data-sync `PostgresSourceReader` 读
  `data_sync_source_rows_v1`（2026-08 起）；
- 在线关系型数据源：平台 `source_relation_contexts` +
  `POST /data-access/internal/source-rows/{id}/relation-contexts/stream`（2026-10-15 补齐）；
- 其余来源（api_source / document_source / mongodb / redis）**没有**这条通路。

所以「驱动表是否在每条连接条件里」不能一刀切当硬错误：链路每张表都可读时，这种关系
是**可生成**的（校验照常判 validated、发布与同步放行），只在不可读时才保持阻断。
判定口径集中在这里，供关系校验、建模就绪度/治理待办、发布计划共用，避免各算一套。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, TableSchema
from services.datasource_types import RELATION_CONTEXT_SOURCE_TYPES
from services.relationship_source_roles import role_table_index
from services.source_identity import canonical_source_token

_EMPTY_TOKENS = {"", "none", "null"}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def datasource_type_reads_relation_context(source_type: Any) -> bool:
    """该数据源类型能否为关系上下文提供行（在线关系型 / 平台持久化来源）。"""

    return _text(source_type).lower() in RELATION_CONTEXT_SOURCE_TYPES


def clause_tables(
    *,
    clauses: Sequence[Mapping[str, Any]],
    driver_table: str = "",
) -> list[str]:
    """关系链路涉及的全部表名（驱动表 + 每条连接子句两侧），保持首次出现顺序。"""

    tables: list[str] = []
    for name in (driver_table,):
        text = _text(name)
        if text and text not in tables:
            tables.append(text)
    for clause in clauses or []:
        if not isinstance(clause, Mapping):
            continue
        for key in ("left_table", "right_table"):
            text = _text(clause.get(key))
            if text and text not in tables:
                tables.append(text)
    return tables


def contexts_read_relation_context(
    contexts: Mapping[str, Mapping[str, Any]],
    *,
    clauses: Sequence[Mapping[str, Any]],
    driver_table: str = "",
) -> bool:
    """已解析的来源上下文里，链路每张表是否都存在且数据源类型可提供关系上下文。

    关系校验本来就会把链路涉及的表解析成 `{table_key: {"datasource": ...}}`，
    这里直接复用，不额外查库。
    """

    tables = clause_tables(clauses=clauses, driver_table=driver_table)
    if not tables:
        return False
    for table in tables:
        context = contexts.get(canonical_source_token(table))
        if not isinstance(context, Mapping):
            return False
        datasource = context.get("datasource")
        source_type = getattr(datasource, "type", None)
        if source_type is None and isinstance(datasource, Mapping):
            source_type = datasource.get("type")
        if not datasource_type_reads_relation_context(source_type):
            return False
    return True


def _project_table_index(
    schema_rows: Iterable[Any],
) -> dict[str, set[int]]:
    index: dict[str, set[int]] = {}
    for row in schema_rows:
        datasource_id = getattr(row, "data_source_id", None)
        if datasource_id is None:
            continue
        for value in (getattr(row, "table_name", None), getattr(row, "table_ref", None)):
            token = canonical_source_token(value)
            if token and token not in _EMPTY_TOKENS:
                index.setdefault(token, set()).add(int(datasource_id))
    return index


async def _project_table_index_and_types(
    db: AsyncSession,
    *,
    project_id: int,
) -> tuple[dict[str, set[int]], dict[int, str]]:
    schema_rows = (
        await db.execute(
            select(TableSchema)
            .join(DataSource, TableSchema.data_source_id == DataSource.id)
            .where(DataSource.project_id == int(project_id))
        )
    ).scalars().all()
    table_index = _project_table_index(schema_rows)
    datasource_types = {
        int(row_id): _text(row_type).lower()
        for row_id, row_type in (
            await db.execute(
                select(DataSource.id, DataSource.type).where(
                    DataSource.project_id == int(project_id)
                )
            )
        ).all()
    }
    return table_index, datasource_types


def resolve_chain_datasource_ids(
    *,
    tables: Sequence[str],
    table_index: Mapping[str, set[int]],
) -> dict[str, int] | None:
    """链路每张表 → 唯一数据源 id；表解析不到或归属不唯一时返回 None（不猜）。"""

    resolved: dict[str, int] = {}
    for table in tables:
        candidates = set(table_index.get(canonical_source_token(table)) or set())
        if len(candidates) != 1:
            return None
        resolved[table] = next(iter(candidates))
    return resolved or None


async def resolvable_relationship_rule_keys(
    db: AsyncSession,
    *,
    project_id: int,
    rules: Mapping[str, Mapping[str, Any]],
) -> set[str]:
    """`{关系键: relationship_rule}` → 链路数据面可读的关系键集合（快照/计划形状）。"""

    from services.relationship_join_plan import parse_join_conditions

    if not rules:
        return set()
    table_index, datasource_types = await _project_table_index_and_types(
        db, project_id=int(project_id)
    )
    resolvable: set[str] = set()
    for key, rule in rules.items():
        relationship_key = _text(key)
        if not relationship_key or not isinstance(rule, Mapping):
            continue
        driver = rule.get("materialization_driver")
        driver_table = _text(driver.get("table")) if isinstance(driver, Mapping) else ""
        tables = clause_tables(clauses=parse_join_conditions(rule), driver_table=driver_table)
        datasource_map = resolve_chain_datasource_ids(tables=tables, table_index=role_table_index(rule, table_index))
        if not datasource_map:
            continue
        if all(
            datasource_type_reads_relation_context(datasource_types.get(item))
            for item in datasource_map.values()
        ):
            resolvable.add(relationship_key)
    return resolvable


async def resolvable_relationship_keys(
    db: AsyncSession,
    *,
    project_id: int,
    relationships: Iterable[Any],
) -> set[str]:
    """本项目中「链路数据面可读」的来源关系键集合（ORM 形状）。

    不可读 / 表名无法在项目内唯一解析 / 端点或驱动缺失 → 不收进集合（保持既有阻断口径）。
    """

    rules: dict[str, Mapping[str, Any]] = {}
    for row in relationships or []:
        mode = _text(getattr(row, "materialization_mode", "source_backed") or "source_backed").lower()
        if mode == "semantic_only":
            continue
        rule = getattr(row, "relationship_rule", None)
        if not isinstance(rule, Mapping) or not rule:
            continue
        key = _text(getattr(row, "relationship_key", ""))
        if key:
            rules[key] = rule
    return await resolvable_relationship_rule_keys(db, project_id=int(project_id), rules=rules)


__all__ = [
    "clause_tables",
    "contexts_read_relation_context",
    "datasource_type_reads_relation_context",
    "resolvable_relationship_keys",
    "resolvable_relationship_rule_keys",
    "resolve_chain_datasource_ids",
]

