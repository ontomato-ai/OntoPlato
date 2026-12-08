# -*- coding: utf-8 -*-
"""为「证据/样例」渲染解析关系上下文（2026-10-15 第二步）。

为什么需要：校验证据（「连接预期」）与样例数据一直只用**驱动行的值**沿连接子句传播，
遇到「不含驱动表的第二跳」就把整行算成未命中——于是同一份数据在**校验说连不上、同步却有边**。
执行层已有唯一实现（data-sync `resolve_relation_contexts` / 平台
`source_relation_contexts` + 内部接口），这里只做一件事：**把同一份能力借给证据渲染**，
让两边的数字同源。

口径：仅当链路每张表数据面可读（`relation_context_capability`）时才解析；解析失败
（源库报错、预算超限）**不影响校验结论**——证据是只读参考，返回原因由调用方注明。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, TableSchema
from services.relation_context_capability import (
    clause_tables,
    datasource_type_reads_relation_context,
    resolve_chain_datasource_ids,
)
from services.relation_fetch_spec import parse_relation_conditions
from services.relationship_source_roles import relationship_table_sources, role_table_index
from services.source_identity import canonical_source_token
from services.source_relation_contexts import (
    RelationContextError,
    RelationContextLimitExceeded,
    resolve_relation_contexts,
)

# 证据/样例是受控样本（默认 200 行），预算按样本规模给，避免把一次预览变成全量 JOIN。
EVIDENCE_MAX_FANOUT_PER_ROW = 200
EVIDENCE_MAX_CONTEXT_ROWS = 2_000
EVIDENCE_MAX_KEYED_CONTEXT_ROWS = 5_000
EVIDENCE_MAX_CONTEXT_BYTES = 16 * 1024 * 1024


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


async def resolve_contexts_for_driver_rows(
    db: AsyncSession,
    *,
    project_id: int,
    relationship: Mapping[str, Any],
    driver_rows: Sequence[Mapping[str, Any]],
    max_fanout_per_row: int = EVIDENCE_MAX_FANOUT_PER_ROW,
    max_context_rows: int | None = None,
    max_context_bytes: int = EVIDENCE_MAX_CONTEXT_BYTES,
    extra_fields: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """按驱动行下标返回数据面上下文：`{下标: [{表: 行}, ...]}`。

    返回 `{"contexts": {...}, "reason": ""}`；不可解析或解析失败时 contexts 为空并把
    原因写在 reason（调用方据此说明「样本证据不足以判定」，而不是宣称规则错误）。
    """

    relationship = relationship if isinstance(relationship, Mapping) else {}
    rule = relationship.get("relationship_rule")
    rule = rule if isinstance(rule, Mapping) else {}
    if not rule:
        return {"contexts": {}, "reason": "rule_missing"}
    driver = rule.get("materialization_driver")
    driver = driver if isinstance(driver, Mapping) else {}
    driver_table = _text(driver.get("table"))
    clauses = parse_relation_conditions(rule)['hops']
    projections = rule.get('join_projections') or {}
    if not projections:
        # 无转换关系沿用既有来源读取的标量约定。
        for clause in clauses:
            clause.pop('left_binding', None)
            clause.pop('right_binding', None)
    required_fields = {role: set(fields) for role, fields in (extra_fields or {}).items()}
    for clause in clauses:
        for side in ('left', 'right'):
            role, field = clause[side + '_table'], clause[side + '_field']
            required_fields.setdefault(role, set()).add(field)
            if projection := projections.get(f'{role}.{field}'):
                clause[side + '_projection'] = projection
                required_fields[role].update(projection.get('source_fields') or [])
    if projections:
        from re import findall

        for key in ('from_id_expression', 'to_id_expression'):
            for role, field in findall(r'\{(\w+)\.(\w+)\}', rule.get(key) or ''):
                required_fields.setdefault(role, set()).add(field)
    tables = clause_tables(clauses=clauses, driver_table=driver_table)
    if not driver_table or not clauses or not tables:
        return {"contexts": {}, "reason": "join_condition_unavailable"}
    rows = [dict(item) for item in (driver_rows or []) if isinstance(item, Mapping)]
    if not rows:
        return {"contexts": {}, "reason": "no_driver_rows"}

    # 链路每张表必须能唯一定位数据源，且类型数据面可读（与校验/待办同一判定）
    schema_rows = (
        await db.execute(
            select(TableSchema)
            .join(DataSource, TableSchema.data_source_id == DataSource.id)
            .where(DataSource.project_id == int(project_id))
        )
    ).scalars().all()
    table_index: dict[str, set[int]] = {}
    for schema in schema_rows:
        datasource_id = getattr(schema, "data_source_id", None)
        if datasource_id is None:
            continue
        for value in (getattr(schema, "table_name", None), getattr(schema, "table_ref", None)):
            token = canonical_source_token(value)
            if token:
                table_index.setdefault(token, set()).add(int(datasource_id))
    datasource_map = resolve_chain_datasource_ids(tables=tables, table_index=role_table_index(rule, table_index))
    if not datasource_map:
        return {"contexts": {}, "reason": "source_binding_unresolved"}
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
    if not all(
        datasource_type_reads_relation_context(datasource_types.get(item))
        for item in datasource_map.values()
    ):
        return {"contexts": {}, "reason": "source_type_cannot_resolve_context"}

    spec = {
        "relationship_key": _text(relationship.get("relationship_key")) or "relation",
        "driver_table": driver_table,
        "driver_datasource_id": datasource_map[driver_table],
        "cardinality": _text(relationship.get("cardinality")) or "unknown",
        "driver_side": _text(driver.get("side")) or "unknown",
        "joins": clauses,
        **({'required_fields': {role: sorted(fields) for role, fields in required_fields.items()}} if projections or extra_fields else {}),
        "table_datasources": dict(datasource_map),
        "table_sources": relationship_table_sources(rule),
    }
    from services.mapping_lookup import MappingLookupBatch

    lookup_batch = MappingLookupBatch(db, project_id, use_current_transaction=True) if projections else None
    budget_errors: list[RelationContextLimitExceeded] = []
    try:
        resolved = await resolve_relation_contexts(
            db,
            project_id=int(project_id),
            datasource_id=int(spec["driver_datasource_id"]),
            driver_table=driver_table,
            driver_rows={index: row for index, row in enumerate(rows)},
            relation_specs=[spec],
            max_fanout_per_row=int(max_fanout_per_row),
            max_context_rows=int(EVIDENCE_MAX_CONTEXT_ROWS if max_context_rows is None else max_context_rows),
            max_context_bytes=int(max_context_bytes),
            **({'_lookup_batch': lookup_batch, '_evidence_limits': budget_errors} if lookup_batch is not None else {}),
            **({'_evidence_keyed_rows': EVIDENCE_MAX_KEYED_CONTEXT_ROWS} if max_context_rows is None and projections else {}),
        )
    except RelationContextLimitExceeded as exc:
        resolved = {}
        budget_errors.append(exc)
    except RelationContextError as exc:
        return {"contexts": {}, "reason": str(exc),
                "context_resolution_error": {"code": exc.code, "detail": exc.detail if hasattr(exc, 'detail') else str(exc)}}

    contexts: dict[int, list[dict[str, dict[str, Any]]]] = {}
    for row_index, relation_values in (resolved or {}).items():
        entries: list[dict[str, dict[str, Any]]] = []
        for values in (relation_values or {}).values():
            for context in values or []:
                if isinstance(context, Mapping):
                    entries.append({
                        str(table): dict(table_row)
                        for table, table_row in context.items()
                        if isinstance(table_row, Mapping)
                    })
        if entries:
            contexts[int(row_index)] = entries
    budget_error = budget_errors[0] if budget_errors else None
    return {
        "contexts": contexts,
        "lookup_complete": budget_error is None,
        "reason": str(budget_error) if budget_error else "" if contexts else "no_context_rows",
        **({"context_resolution_error": budget_error.as_dict()} if budget_error else {}),
        **({'lookup_resolver': lookup_batch.resolve} if lookup_batch is not None else {}),
    }


__all__ = ["resolve_contexts_for_driver_rows"]