"""编译前的确定性「来源修复」：让来源引用失效不再变成编译失败（2026-09-17）。

用户口径：**不要把"编译失败 = high = blocking"当结果，要解决失败本身，让编译不失败。**
真机项目 198 的 4 条阻断就是这么来的：映射声明的来源字段在数据源里根本不存在
（两张表的字段被写反 / 字段名风格变化 / 映射已过期），编译只能报"缺少类型依据"，
用户既看不懂也做不对动作。

这里做三件确定性的事（无 LLM、可回放）：

1. **同表改绑（rebind）**：声明的表在，字段名风格不一致（`OrderID` ↔ `order_id`、
   Excel 原始表头 ↔ 物理列名）→ 按 `technical_naming.identity_key` 唯一命中后改写引用。
2. **同数据源跨表改绑**：声明的表里没有该字段，但**同一数据源**里只有另一张表有
   （例如同一份 Excel 的 sheet 归属写错）→ 唯一命中则改绑表+字段。
   跨数据源不改绑：不同来源系统的同名字段是巧合的概率太高，宁可不猜。
3. **死映射下线（retire）**：字段在该数据源里完全不存在 → 这条映射已经失效，
   标记为 `unresolved`（待确认，非阻断），编译按设计跳过它，**不再产生编译失败留痕**。

配套：字段定位到了但缺类型依据时，编译前先调
`file_table_curation.rebuild_local_structured_type_evidence` 从已物化行回填依据
（同一画像口径，无 LLM），补得上就照常编译。
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, OntologyAttribute, OntologyFieldMapping, TableSchema
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.technical_naming import identity_key

SOURCE_REF_REPAIR_RETIRED = "retired"
SOURCE_REF_REPAIR_REBOUND = "rebound"
SOURCE_REF_REPAIR_OK = "ok"
# 数据源还没有任何 Schema（未刷新结构）：未知 ≠ 无效，不做任何改动。
SOURCE_REF_REPAIR_UNKNOWN = "unknown"


def ref_key(value: Any) -> str:
    """来源/字段引用的比较键。

    `technical_naming.identity_key` 只服务**纯 ASCII 技术标识**：它会把非 ASCII
    字符整段剥掉，只留下内嵌英文缩写。如果直接拿它对中文表名/注释取键，
    「断路器HVDC供电关系」会折叠成 `hvdc`，与真实的表 `HVDC` 撞键（2026-11-04
    项目 52 的事故根因）。

    因此这里按字符集分流：
    - 纯 ASCII：用 `identity_key` 折叠 `OrderID ↔ order_id`；
    - 含中文等非 ASCII：整体 NFKC + casefold，不做截断/抽取。
    """

    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not text:
        return ""
    if text.isascii():
        return identity_key(text) or text.casefold()
    return text.casefold()


def alias_key(value: Any) -> str:
    """兼容旧调用名；比较键语义见 ``ref_key``。"""

    return ref_key(value)


def column_aliases(column: Mapping[str, Any]) -> set[str]:
    """列的身份别名集（含 Excel 原始表头）。"""

    source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), Mapping) else {}
    metadata = column.get("metadata") if isinstance(column.get("metadata"), Mapping) else {}
    declared_aliases = column.get("aliases") if isinstance(column.get("aliases"), (list, tuple, set)) else []
    aliases = {
        alias_key(value)
        for value in (
            column.get("name"),
            column.get("field_id"),
            column.get("field_name"),
            column.get("column_name"),
            column.get("key"),
            column.get("source_key"),
            column.get("display_name"),
            column.get("semantic_name"),
            metadata.get("source_key"),
            source_ref.get("original_name"),
            *declared_aliases,
        )
    }
    return {alias for alias in aliases if alias}


def table_alias_priorities(schema: TableSchema) -> dict[str, int]:
    """表的身份别名 → 匹配优先级（数字越小越可信）。

    与 ``OntologyRepository.save_field_mappings`` 同口径：`table_name` 优先，
    其次 `table_ref`（Excel sheet 名/中文名），最后 `table_comment`。这样即使
    另一张表的注释里也出现 `HVDC`，真正名为 `HVDC` 的表仍会胜出。
    """

    schema_name = str(getattr(schema, "schema_name", None) or "").strip()
    table_name = str(getattr(schema, "table_name", None) or "").strip()
    table_ref = str(getattr(schema, "table_ref", None) or "").strip()
    table_comment = str(getattr(schema, "table_comment", None) or "").strip()
    aliases: dict[str, int] = {}
    for value, priority in (
        (table_name, 0),
        (f"{schema_name}.{table_name}" if schema_name and table_name else "", 0),
        (table_ref, 1),
        (f"{schema_name}.{table_ref}" if schema_name and table_ref else "", 1),
        (table_comment, 2),
    ):
        key = ref_key(value)
        if key:
            aliases[key] = min(priority, aliases.get(key, priority))
    return aliases


def table_aliases(schema: TableSchema) -> set[str]:
    return set(table_alias_priorities(schema))


def _column_display_name(column: Mapping[str, Any]) -> str:
    return str(column.get("name") or column.get("field_name") or column.get("column_name") or "").strip()


def resolve_source_ref(
    *,
    table_name: str,
    field_name: str,
    schemas: Iterable[TableSchema],
) -> dict[str, Any]:
    """在一个数据源的 Schema 范围内解析来源引用（纯函数）。

    返回 ``{"status": ok|rebound|retired, ...}``：``ok`` 表示声明即命中；
    ``rebound`` 带 ``table_name``/``field_name`` 的目标写法；``retired`` 表示该字段
    在该数据源里完全不存在（跨表也没有唯一命中）。
    """

    schemas = [schema for schema in schemas if schema is not None]
    if not schemas:
        # 数据源还没有 Schema：可能只是还没刷新结构。未知 ≠ 无效，不动它。
        return {"status": SOURCE_REF_REPAIR_UNKNOWN, "reason": "no_schema"}
    declared_table_key = ref_key(table_name)
    declared_field_key = ref_key(field_name)
    if not declared_field_key:
        return {"status": SOURCE_REF_REPAIR_RETIRED, "reason": "empty_field_name"}

    declared_matches: list[tuple[int, TableSchema]] = []
    if declared_table_key:
        for schema in schemas:
            priorities = table_alias_priorities(schema)
            if declared_table_key in priorities:
                declared_matches.append((priorities[declared_table_key], schema))
    declared_schema: TableSchema | None = None
    if declared_matches:
        best_priority = min(priority for priority, _ in declared_matches)
        best_matches = [
            schema for priority, schema in declared_matches if priority == best_priority
        ]
        if len(best_matches) > 1:
            # 表别名在最佳优先级上不唯一：未知 ≠ 无效，不动它（fail-open），
            # 避免把合法映射误判成歧义后自动下线。
            return {
                "status": SOURCE_REF_REPAIR_UNKNOWN,
                "reason": "ambiguous_table_alias",
                "candidate_tables": sorted(
                    {str(schema.table_name or "") for schema in best_matches}
                ),
            }
        declared_schema = best_matches[0]

    if declared_schema is not None:
        # 同表可同时存在 psrId 和 psr_id。物理列名优先，归一化别名只接受唯一命中。
        declared_columns = [
            column
            for column in declared_schema.columns or []
            if isinstance(column, Mapping)
        ]
        exact_matches = [
            column
            for column in declared_columns
            if _column_display_name(column) == field_name
        ]
        if len(exact_matches) == 1:
            return {
                "status": SOURCE_REF_REPAIR_OK,
                "table_name": declared_schema.table_name,
                "field_name": field_name,
                "column": exact_matches[0],
            }
        alias_matches = exact_matches or [
            column
            for column in declared_columns
            if declared_field_key in column_aliases(column)
        ]
        if len(alias_matches) > 1:
            return {"status": SOURCE_REF_REPAIR_UNKNOWN, "reason": "ambiguous_field_alias"}
        if alias_matches:
            column = alias_matches[0]
            return {
                "status": SOURCE_REF_REPAIR_REBOUND,
                "table_name": declared_schema.table_name,
                "field_name": _column_display_name(column) or field_name,
                "reason": "field_name_style",
                "column": column,
            }

    # 声明表没有该字段：在同一数据源里找唯一命中（跨表改绑）。
    matches: list[tuple[TableSchema, Mapping[str, Any]]] = []
    for schema in schemas:
        if schema is declared_schema:
            continue
        for column in schema.columns or []:
            if not isinstance(column, Mapping):
                continue
            if declared_field_key in column_aliases(column):
                matches.append((schema, column))
    if len(matches) == 1:
        schema, column = matches[0]
        return {
            "status": SOURCE_REF_REPAIR_REBOUND,
            "table_name": schema.table_name,
            "field_name": _column_display_name(column) or field_name,
            "reason": "field_found_in_other_table",
            "column": column,
        }
    if len(matches) > 1:
        tables = sorted({str(schema.table_name or "") for schema, _ in matches})
        return {
            "status": SOURCE_REF_REPAIR_RETIRED,
            "reason": "ambiguous_in_other_tables",
            "candidate_tables": tables,
        }
    return {"status": SOURCE_REF_REPAIR_RETIRED, "reason": "field_not_found"}


def _rewrite_mapping_source_ref(
    mapping: OntologyFieldMapping,
    *,
    table_name: str,
    field_name: str,
    reason: str,
) -> None:
    """把改绑结果同时写进映射行与 raw_payload（编译与画布都读 raw_payload）。"""

    mapping.table_name = table_name
    mapping.field_name = field_name
    raw_payload = dict(mapping.raw_payload or {})
    source = dict(raw_payload.get("source") or {}) if isinstance(raw_payload.get("source"), Mapping) else {}
    if source:
        source["table_name"] = table_name
        source["field_name"] = field_name
        raw_payload["source"] = source
    for key in ("source_fields", "sourceFields"):
        items = raw_payload.get(key)
        if isinstance(items, list) and items:
            rewritten = []
            for item in items:
                if isinstance(item, Mapping):
                    rewritten.append({**dict(item), "table_name": table_name, "field_name": field_name})
                else:
                    rewritten.append(item)
            raw_payload[key] = rewritten
    raw_payload["source_repair"] = {
        "action": SOURCE_REF_REPAIR_REBOUND,
        "reason": reason,
        "table_name": table_name,
        "field_name": field_name,
    }
    mapping.raw_payload = raw_payload


def _retire_mapping(mapping: OntologyFieldMapping, *, reason: str) -> None:
    """字段在该数据源里已不存在：映射按设计跳过编译，标记待确认而不是制造编译失败。"""

    raw_payload = dict(mapping.raw_payload or {})
    raw_payload["source_repair"] = {
        "action": SOURCE_REF_REPAIR_RETIRED,
        "reason": reason,
    }
    mapping.raw_payload = raw_payload
    mapping.status = "unresolved"


async def sync_attribute_mapping_status(
    db: AsyncSession,
    *,
    ontology_id: int,
    attribute_ids: Iterable[int],
) -> int:
    """把受影响属性的 ``mapping_status`` 与本体的有效映射行对齐。

    编译前来源修复只改 ``ontology_field_mappings.status``；属性表上的
    ``mapping_status`` 是读模型，必须同步，否则页面仍显示 mapped、
    就绪度却报「未绑定」（2026-11-04 项目 52）。
    """

    from services.ontology_mapping_dispositions import attribute_counts_as_handled

    ids = sorted({int(item) for item in attribute_ids if item is not None})
    if not ids:
        return 0
    rows = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.ontology_id == int(ontology_id),
                OntologyFieldMapping.attribute_id.in_(ids),
            )
        )
    ).scalars().all()
    handled = {
        int(row.attribute_id)
        for row in rows
        if row.attribute_id is not None and attribute_counts_as_handled(row)
    }
    attributes = (
        await db.execute(
            select(OntologyAttribute).where(OntologyAttribute.id.in_(ids))
        )
    ).scalars().all()
    changed = 0
    for attribute in attributes:
        current = str(getattr(attribute, "mapping_status", "") or "").strip().lower()
        if current in {"ignored", "deleted", "rejected"}:
            continue
        desired = "mapped" if int(attribute.id) in handled else "unmapped"
        if current != desired:
            attribute.mapping_status = desired
            changed += 1
    return changed


async def repair_mapping_source_refs(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    mappings: Iterable[OntologyFieldMapping],
) -> dict[str, Any]:
    """对给定映射做一次来源修复，返回 ``{mapping_key: {"action", ...}}``。

    会按需从已物化行回填本地结构化数据源的字段类型依据（同一画像口径，无 LLM），
    这样"字段在、只是没依据"不再阻断编译。
    """

    mappings = [item for item in mappings if item is not None]
    if not mappings:
        return {}
    datasource_ids = {int(item.datasource_id) for item in mappings if item.datasource_id}
    if not datasource_ids:
        return {}
    datasource_types = {
        int(row.id): str(row.type or "").strip().lower()
        for row in (
            await db.execute(select(DataSource).where(DataSource.id.in_(sorted(datasource_ids))))
        ).scalars().all()
    }
    schemas_by_datasource: dict[int, list[TableSchema]] = {}
    for schema in (
        await db.execute(
            select(TableSchema).where(TableSchema.data_source_id.in_(sorted(datasource_ids)))
        )
    ).scalars().all():
        schemas_by_datasource.setdefault(int(schema.data_source_id or 0), []).append(schema)

    from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service
    from services.field_type_contract import TYPE_EVIDENCE_CONTRACT

    actions: dict[str, Any] = {}
    changed_attribute_ids: set[int] = set()
    # 只有**确实缺类型依据**的数据源才回填：回填会用已物化行重新画像值域，
    # 无条件跑会覆盖原本由 Agent 语义/样例共同确认的依据（2026-09-17 实测会把
    # 数值身份列的依据画像改掉，导致编译少加无损 cast）。
    evidence_backfill_needed: set[int] = set()
    for mapping in mappings:
        sources = mapping_rule_canvas_service._mapping_source_fields(mapping)
        if not sources:
            continue
        source = sources[0]
        datasource_id = int(source.get("datasource_id") or mapping.datasource_id or 0)
        table_name = str(source.get("table_name") or mapping.table_name or "").strip()
        field_name = str(source.get("field_name") or mapping.field_name or "").strip()
        datasource_type = datasource_types.get(datasource_id, "")
        if datasource_type not in LOCAL_STRUCTURED_SOURCE_TYPES:
            continue
        resolution = resolve_source_ref(
            table_name=table_name,
            field_name=field_name,
            schemas=schemas_by_datasource.get(datasource_id, []),
        )
        if resolution["status"] == SOURCE_REF_REPAIR_UNKNOWN:
            continue
        if resolution["status"] == SOURCE_REF_REPAIR_OK:
            column = resolution.get("column") if isinstance(resolution.get("column"), Mapping) else {}
            evidence = column.get("type_evidence") or column.get("field_type_evidence")
            if not isinstance(evidence, Mapping) or evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
                evidence_backfill_needed.add(datasource_id)
            continue
        if resolution["status"] == SOURCE_REF_REPAIR_REBOUND:
            _rewrite_mapping_source_ref(
                mapping,
                table_name=str(resolution.get("table_name") or table_name),
                field_name=str(resolution.get("field_name") or field_name),
                reason=str(resolution.get("reason") or ""),
            )
            if mapping.attribute_id:
                changed_attribute_ids.add(int(mapping.attribute_id))
            actions[str(mapping.mapping_key or "")] = {
                "action": SOURCE_REF_REPAIR_REBOUND,
                "reason": resolution.get("reason"),
                "table_name": mapping.table_name,
                "field_name": mapping.field_name,
            }
            continue
        _retire_mapping(mapping, reason=str(resolution.get("reason") or "field_not_found"))
        if mapping.attribute_id:
            changed_attribute_ids.add(int(mapping.attribute_id))
        actions[str(mapping.mapping_key or "")] = {
            "action": SOURCE_REF_REPAIR_RETIRED,
            "reason": resolution.get("reason"),
        }
    if evidence_backfill_needed:
        from services.file_table_curation import rebuild_local_structured_type_evidence

        from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY

        for datasource_id in sorted(evidence_backfill_needed):
            # 旧的缺证据回填可能重定列类型；已标脏的表改由纯观测刷新负责。
            table_names = [row.table_name for row in schemas_by_datasource.get(datasource_id, [])
                           if not (getattr(row, 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY)]
            if not table_names:
                continue
            try:
                await rebuild_local_structured_type_evidence(db, datasource_id=datasource_id, table_names=table_names)
            except ValueError:
                continue
    if actions:
        await db.flush()
        await sync_attribute_mapping_status(
            db,
            ontology_id=int(ontology_id),
            attribute_ids=changed_attribute_ids,
        )
        await db.flush()
    return actions
