"""Workbench field coverage summary for ontology modeling.

The bottom drawer needs a deterministic read model: source schema fields,
ontology attributes and persisted mappings in one place. This service only
aggregates stored facts; it does not call AI or mutate mapping rules.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Set, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DataSource,
    OntologyAttribute,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyRelationship,
    TableSchema,
)
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
from services.ontology_mapping_dispositions import (
    has_evidence_missing_reason,
    unresolved_disposition_attribute_ids,
)
from services.ontology_repository import OntologyRepository
from services.ontology_workbench_quality import (
    attribute_mapping_metrics,
    attribute_mapping_scope_ids,
    collect_attribute_mapping_facts,
)
from services.ontology_modeling_scope import (
    OntologyModelingScopeService,
    ResolvedProjectScope,
)
from services.synthetic_row_identity import JOIN_FIELD_PREFIX, SYNTHETIC_ROW_KEY_FIELD
from services.relationship_source_usage import verified_relationship_join_fields


IGNORED_MAPPING_STATUSES = {"ignored"}
UNRESOLVED_MAPPING_STATUSES = {"unresolved"}


def _rate(part: int, total: int) -> float:
    return round((part / total) * 100, 1) if total else 0.0


def coverage_completion_state(
    *,
    total: int,
    modeled: int,
    handled: int,
    ignored: int,
    hidden: int,
) -> Dict[str, Any]:
    """Normalize completion without treating an empty eligible scope as 100%."""

    if total <= 0:
        return {
            "status": "not_applicable",
            "valid": True,
            "coverage_rate": None,
            "handled_rate": None,
        }
    return {
        "status": "ready" if modeled >= total else _status_for_rate(_rate(modeled, total)),
        # ignored 是字段级处置（status=ignored + 理由），不需要绑定隐藏属性或对象；
        # hidden 只是 ignored 中恰好指向 enabled=false 属性的子集，用于统计展示
        "valid": modeled >= total and handled >= total,
        "coverage_rate": round(modeled / total, 4),
        "handled_rate": round(handled / total, 4),
    }


def _field_name(column: Any) -> str:
    if isinstance(column, dict):
        return str(
            column.get("name")
            or column.get("field_name")
            or column.get("column_name")
            or column.get("key")
            or "",
        ).strip()
    return str(column or "").strip()


def _field_type(column: Any) -> str:
    if not isinstance(column, dict):
        return ""
    return str(column.get("type") or column.get("data_type") or column.get("field_type") or "").strip()


def _field_comment(column: Any) -> str:
    if not isinstance(column, dict):
        return ""
    return str(column.get("comment") or column.get("description") or column.get("alias") or "").strip()


def _is_synthetic_field(column: Any) -> bool:
    """平台合成身份/连接列（__datagov_row_key / __datagov_join_*）不参与业务覆盖统计。

    结构识别阶段会写入 synthetic 标记；老数据可能没有标记，按名称兜底。这些列由
    平台在行物化后计算，不是业务来源字段，既不计入 total，也不作为未处置缺口。
    判定口径统一在 `services.synthetic_row_identity.is_synthetic_source_field`。
    """
    from services.synthetic_row_identity import is_synthetic_source_field

    return is_synthetic_source_field(column)


def _has_evidence_missing_disposition(mapping: OntologyFieldMapping) -> bool:
    """unresolved 行是否携带真实“依据不足”处置理由（判据唯一事实源见
    `services.ontology_mapping_dispositions.has_evidence_missing_reason`）。"""
    return has_evidence_missing_reason(mapping)


def _source_key(datasource_id: int | None, table_name: str | None, field_name: str | None) -> Tuple[int, str, str]:
    return (
        int(datasource_id or 0),
        str(table_name or "").strip(),
        str(field_name or "").strip(),
    )


def _table_alias_index(tables: Iterable[TableSchema]) -> Dict[Tuple[int, str], str]:
    aliases: Dict[Tuple[int, str], str] = {}
    for table in tables:
        datasource_id = int(table.data_source_id or 0)
        physical_name = str(table.table_name or "").strip()
        if not datasource_id or not physical_name:
            continue
        for alias in {
            table.table_name,
            table.table_ref,
            table.table_comment,
            f"{table.schema_name}.{table.table_name}" if table.schema_name else "",
            f"{table.schema_name}.{table.table_ref}" if table.schema_name and table.table_ref else "",
        }:
            alias_key = str(alias or "").strip()
            if alias_key:
                aliases[(datasource_id, alias_key)] = physical_name
    return aliases


def _canonical_source_key(
    key: Tuple[int, str, str],
    table_aliases: Dict[Tuple[int, str], str],
) -> Tuple[int, str, str]:
    datasource_id, table_name, field_name = key
    physical_table = table_aliases.get((datasource_id, table_name))
    if not physical_table:
        return key
    return _source_key(datasource_id, physical_table, field_name)


def _mapping_source_keys(mapping: OntologyFieldMapping) -> Set[Tuple[int, str, str]]:
    """Return every real source field covered by a structured mapping row."""
    keys: Set[Tuple[int, str, str]] = set()

    def add_source(source: Any) -> None:
        if not isinstance(source, dict):
            return
        datasource_id = source.get("datasource_id") or source.get("datasourceId") or mapping.datasource_id
        table_name = (
            source.get("table_name")
            or source.get("tableName")
            or source.get("source_table")
            or source.get("table")
            or mapping.table_name
        )
        field_name = (
            source.get("field_name")
            or source.get("fieldName")
            or source.get("source_field")
            or source.get("column_name")
            or source.get("name")
            or source.get("field")
        )
        if table_name and field_name:
            keys.add(_source_key(datasource_id, table_name, field_name))

    if mapping.datasource_id and mapping.table_name and mapping.field_name:
        keys.add(_source_key(mapping.datasource_id, mapping.table_name, mapping.field_name))

    raw_payload = mapping.raw_payload if isinstance(mapping.raw_payload, dict) else {}
    add_source(raw_payload.get("source"))
    for source in raw_payload.get("source_fields") or raw_payload.get("sourceFields") or []:
        add_source(source)

    return keys


def _is_active_mapping(mapping: OntologyFieldMapping) -> bool:
    status = str(mapping.status or "").lower()
    return (
        not bool(getattr(mapping, "scope_suppressed", False))
        and status not in IGNORED_MAPPING_STATUSES | UNRESOLVED_MAPPING_STATUSES
    )


def build_coverage_scope_index(scope: ResolvedProjectScope) -> Dict[str, Any]:
    """Return scope-aware source keys and explicit inventory counters."""

    in_scope_source_keys: Set[Tuple[int, str, str]] = set()
    excluded_source_keys: Set[Tuple[int, str, str]] = set()
    excluded_fields: List[Dict[str, Any]] = []
    field_items = [item for item in scope.inventory if item.target_type == "field"]
    for item in field_items:
        key = _source_key(item.datasource_id, item.table_name, item.field_name)
        effective = scope.by_resource_key[item.resource_key]
        if effective.effective_state == "exclude":
            excluded_source_keys.add(key)
            excluded_fields.append(
                {
                    "resource_key": item.resource_key,
                    "datasource_id": item.datasource_id,
                    "table_schema_id": item.table_schema_id,
                    "table_name": item.table_name,
                    "field_name": item.field_name,
                    "reason": effective.reason,
                    "direct_state": effective.direct_state,
                    "inherited_from": effective.inherited_from,
                }
            )
        else:
            in_scope_source_keys.add(key)
    return {
        "source_inventory": {
            "discovered_field_count": len(field_items),
            "in_scope_field_count": len(in_scope_source_keys),
            "excluded_field_count": len(excluded_source_keys),
        },
        "in_scope_source_keys": in_scope_source_keys,
        "excluded_source_keys": excluded_source_keys,
        "excluded_fields": excluded_fields,
    }


def _status_for_rate(rate: float) -> str:
    if rate >= 95:
        return "ready"
    if rate >= 60:
        return "warning"
    return "risk"


def _gap(
    *,
    category: str,
    severity: str,
    title: str,
    target: str = "",
    suggestion: str = "",
    datasource_id: int | None = None,
    table_name: str = "",
    field_name: str = "",
    # 表/字段中文名：技术名是生成键（如 field_91fa37f5）时，只有中文名能让用户认出缺口字段
    table_comment: str = "",
    field_comment: str = "",
    entity_id: int | None = None,
    attribute_id: int | None = None,
) -> Dict[str, Any]:
    return {
        "category": category,
        "severity": severity,
        "title": title,
        "target": target,
        "suggestion": suggestion,
        "datasource_id": datasource_id,
        "table_name": table_name,
        "field_name": field_name,
        "table_comment": table_comment,
        "field_comment": field_comment,
        "entity_id": entity_id,
        "attribute_id": attribute_id,
        "status": "待处理",
    }


def _attribute_label(attribute: OntologyAttribute, entities_by_id: Dict[int, OntologyEntity]) -> str:
    entity = entities_by_id.get(attribute.entity_id)
    entity_name = entity.name_zh if entity else ""
    attr_name = attribute.name_zh or attribute.name_en or attribute.attr_key
    return f"{entity_name}.{attr_name}" if entity_name else attr_name


def _datasource_name_map(datasources: Iterable[DataSource]) -> Dict[int, str]:
    return {item.id: item.name for item in datasources}


def _datasource_type_map(datasources: Iterable[DataSource]) -> Dict[int, str]:
    return {item.id: str(item.type or "") for item in datasources}


def _is_identity_generated_attribute(attribute: OntologyAttribute) -> bool:
    """Object-level identity ids are generated by identity rules, not field mapping rows."""
    key = str(attribute.attr_key or attribute.name_en or "").strip().lower()
    if key not in {"id", "identity_id", "global_id"}:
        return False
    if str(attribute.mapping_status or "").strip().lower() in {"mapped", "ready", "confirmed", "generated"}:
        return True
    refs = attribute.source_field_refs
    if isinstance(refs, dict):
        return bool(refs)
    if isinstance(refs, list):
        return bool(refs)
    return False


def _normalized_name(value: Any) -> str:
    return str(value or "").strip().lower()


def _entity_key(entity: OntologyEntity) -> str:
    return _normalized_name(entity.name_en or entity.entity_key or entity.name_zh)


def _entity_primary_datasource_ids(
    entities: Iterable[OntologyEntity],
) -> Dict[int, int]:
    """entity_id -> 主表 datasource_id（从 identity_rule 或 source_refs 顶层继承）。

    用于识别「属性映射到别的数据源」的跨源映射：单表对象的物化按主表 scan 读字段，
    映射到其它数据源的字段物化时读不到，会让覆盖率显示「已映射」但同步端实际为空。
    """
    result: Dict[int, int] = {}
    for entity in entities:
        if entity.id is None:
            continue
        source_refs = entity.source_refs
        if not isinstance(source_refs, list):
            continue
        for ref in source_refs:
            if not isinstance(ref, dict):
                continue
            rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), dict) else {}
            ds = (
                rule.get("datasource_id")
                or rule.get("data_source_id")
                or ref.get("datasource_id")
                or ref.get("data_source_id")
            )
            if ds in (None, ""):
                continue
            try:
                result[int(entity.id)] = int(ds)
            except (TypeError, ValueError):
                pass
            break
    return result


def _attribute_keys(attribute: OntologyAttribute) -> Set[str]:
    return {
        key
        for key in (
            _normalized_name(attribute.attr_key),
            _normalized_name(attribute.name_en),
            _normalized_name(attribute.name_zh),
        )
        if key
    }


def _llm_structuring_output_attribute_ids(
    mapping: OntologyFieldMapping,
    *,
    attributes_by_target: Dict[Tuple[str, str], int],
) -> Set[int]:
    """Return ontology attributes produced by a multi-output LLM structuring rule."""
    if _normalized_name(mapping.mapping_type) != "llm_structuring":
        return set()
    raw_payload = mapping.raw_payload if isinstance(mapping.raw_payload, dict) else {}
    profile = raw_payload.get("semantic_extraction_profile")
    if not isinstance(profile, dict):
        return set()
    output_contract = profile.get("output_contract")
    if not isinstance(output_contract, dict):
        return set()
    target_class = _normalized_name(
        output_contract.get("target_class")
        or output_contract.get("targetClass")
        or (raw_payload.get("target") or {}).get("class_name")
        or (raw_payload.get("target") or {}).get("className")
    )
    if not target_class:
        return set()
    result: Set[int] = set()
    for field in output_contract.get("fields") or []:
        if not isinstance(field, dict):
            continue
        attribute_name = _normalized_name(
            field.get("attribute")
            or field.get("attribute_name")
            or field.get("attr_key")
            or field.get("name")
        )
        if not attribute_name:
            continue
        attr_id = attributes_by_target.get((target_class, attribute_name))
        if attr_id:
            result.add(attr_id)
    return result


def _bridge_reviews(tables, in_scope, usage):
    """Surface structural candidates for review without fabricating joins."""
    endpoints = {}
    scoped = {}
    for table in tables:
        ds, name = table.data_source_id, table.table_name
        fields = {_field_name(col) for col in table.columns or []
                  if _source_key(ds, name, _field_name(col)) in in_scope}
        scoped[ds, name] = fields
        key = name.rsplit('.', 1)[-1].lower() + '_id'
        if key in fields:
            endpoints.setdefault((ds, key), []).append(name)
    reviews = []
    for table in tables:
        ds, name = table.data_source_id, table.table_name
        fields = scoped[ds, name]
        keys = sorted(k for k in fields if len(endpoints.get((ds, k), [])) == 1
                      and endpoints[ds, k][0] != name)
        if len(keys) != 2 or fields - set(keys) - {'id', 'row_id'}:
            continue
        if set(usage.get((table.id, keys[0]), ())) & set(usage.get((table.id, keys[1]), ())):
            continue
        reviews.append(_gap(category="桥表关系待核对", severity="warning",
            title=f"{name} 的两个端点尚未绑定到同一条关系", target=name,
            suggestion="核对端点匹配率、重复键对和孤儿记录，确认关系及物化绑定。",
            datasource_id=ds, table_name=name, field_name=", ".join(keys)))
    return reviews


async def build_workbench_coverage_summary(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> Dict[str, Any]:
    """Aggregate field coverage facts for the workbench bottom drawer."""
    repo = OntologyRepository(db)
    model = await repo.get_model(project_id=project_id, ontology_id=ontology_id)
    if not model:
        return {
            "ontology_id": ontology_id,
            "source_coverage": {
                "total_field_count": 0,
                "mapped_field_count": 0,
                "ignored_field_count": 0,
                "hidden_field_count": 0,
                "modeled_field_count": 0,
                "unresolved_field_count": 0,
                "handled_field_count": 0,
                "unmapped_field_count": 0,
                "unhandled_field_count": 0,
                "mapped_rate": None,
                "modeled_rate": None,
                "handled_rate": None,
                "coverage_rate": None,
                "rule_missing_count": 0,
                "status": "not_applicable",
            },
            "source_inventory": {
                "discovered_field_count": 0,
                "in_scope_field_count": 0,
                "excluded_field_count": 0,
                "synthetic_field_count": 0,
            },
            "attribute_mapping": attribute_mapping_metrics(set(), set()),
            "attribute_coverage": {
                "total_attribute_count": 0,
                "mapped_attribute_count": 0,
                "unmapped_attribute_count": 0,
                "unresolved_attribute_count": 0,
                "coverage_rate": 0.0,
            },
            "datasource_coverage": [],
            "table_coverage": [],
            "coverage_gaps": [],
            "actions": [],
        }

    await repo.ensure_structured_ready(project_id=project_id, ontology_id=model.id)

    datasources = (
        await db.execute(select(DataSource).where(DataSource.project_id == project_id))
    ).scalars().all()
    datasource_names = _datasource_name_map(datasources)
    datasource_types = _datasource_type_map(datasources)
    datasource_ids = [item.id for item in datasources]

    table_query = select(TableSchema)
    if datasource_ids:
        table_query = table_query.where(TableSchema.data_source_id.in_(datasource_ids))
    else:
        table_query = table_query.where(TableSchema.data_source_id == -1)
    tables = (await db.execute(table_query.order_by(TableSchema.data_source_id, TableSchema.table_name))).scalars().all()
    table_aliases = _table_alias_index(tables)
    resolved_scope = await OntologyModelingScopeService(db).resolve_project(project_id)
    scope_index = build_coverage_scope_index(resolved_scope)
    in_scope_source_keys = scope_index["in_scope_source_keys"]
    excluded_source_keys = scope_index["excluded_source_keys"]

    entities = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == project_id,
                OntologyEntity.ontology_id == model.id,
            )
        )
    ).scalars().all()
    attributes = (
        await db.execute(select(OntologyAttribute).where(OntologyAttribute.ontology_id == model.id))
    ).scalars().all()
    mappings = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == model.id,
            )
        )
    ).scalars().all()
    mappings_by_attribute, mapped_ids = collect_attribute_mapping_facts(attributes, mappings)
    mapping_scope_ids = attribute_mapping_scope_ids(attributes, mappings_by_attribute)
    attribute_mapping = attribute_mapping_metrics(mapping_scope_ids, mapped_ids)
    relationships = (
        await db.execute(select(OntologyRelationship).where(
            OntologyRelationship.project_id == project_id,
            OntologyRelationship.ontology_id == model.id,
        ))
    ).scalars().all()
    relationship_usage = verified_relationship_join_fields(relationships, tables)
    ready_rule_mapping_ids = {
        str(value or "").strip()
        for value in (
            await db.execute(
                select(OntologyMappingRuleVersion.mapping_definition_id).where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == model.id,
                    OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                )
            )
        ).scalars().all()
        if str(value or "").strip()
    }

    attributes_by_id = {int(item.id): item for item in attributes if item.id is not None}
    entity_primary_datasource = _entity_primary_datasource_ids(entities)
    attribute_entity = {
        int(item.id): int(item.entity_id)
        for item in attributes
        if item.id is not None and item.entity_id is not None
    }
    def mapping_is_in_scope(row: OntologyFieldMapping) -> bool:
        return bool(
            {
                _canonical_source_key(key, table_aliases)
                for key in _mapping_source_keys(row)
            }
            & in_scope_source_keys
        )

    active_mappings = [
        row for row in mappings
        if _is_active_mapping(row) and mapping_is_in_scope(row)
    ]
    ignored_mappings = [
        row for row in mappings
        if not bool(getattr(row, "scope_suppressed", False))
        and str(row.status or "").lower() == "ignored"
        and mapping_is_in_scope(row)
    ]
    unresolved_mappings = [
        row for row in mappings
        if not bool(getattr(row, "scope_suppressed", False))
        if str(row.status or "").lower() in UNRESOLVED_MAPPING_STATUSES
        and mapping_is_in_scope(row)
    ]
    # 统一口径：unresolved 行只有携带真实“依据不足”处置理由才算“待确认（已处置，不阻断）”。
    # 无理由的 unresolved 是未处置残留，归入未处理缺口，与治理待办/候选收集/同步预检
    # 的 source_field_coverage_incomplete 口径保持一致。
    semantic_exception_mappings = [
        row for row in unresolved_mappings if _has_evidence_missing_disposition(row)
    ]
    undisposed_unresolved_mappings = [
        row for row in unresolved_mappings if not _has_evidence_missing_disposition(row)
    ]
    visible_mappings = [
        row
        for row in active_mappings
        if row.attribute_id is not None
        and bool(getattr(attributes_by_id.get(int(row.attribute_id)), "enabled", True))
    ]
    # 跨源映射：属性映射到「对象主表 datasource」之外的数据源。单表物化按主表 scan
    # 读字段，这类字段物化时读不到，会让覆盖率显示「已映射」但同步端实际为空。
    cross_source_mapping_keys: Set[Tuple[int, str, str]] = set()
    for row in visible_mappings:
        if row.attribute_id is None:
            continue
        entity_id = attribute_entity.get(int(row.attribute_id))
        primary_ds = entity_primary_datasource.get(entity_id) if entity_id is not None else None
        if primary_ds is None:
            continue
        for key in _mapping_source_keys(row):
            if key[0] and key[0] != primary_ds:
                cross_source_mapping_keys.add(_canonical_source_key(key, table_aliases))
    hidden_ignored_mappings = [
        row
        for row in ignored_mappings
        if row.attribute_id is not None
        and not bool(getattr(attributes_by_id.get(int(row.attribute_id)), "enabled", True))
    ]
    mapped_source_keys = {
        _canonical_source_key(key, table_aliases)
        for row in visible_mappings
        for key in _mapping_source_keys(row)
    } & in_scope_source_keys
    ignored_source_keys = {
        _canonical_source_key(key, table_aliases)
        for row in ignored_mappings
        for key in _mapping_source_keys(row)
    } & in_scope_source_keys
    unresolved_source_keys = {
        _canonical_source_key(key, table_aliases)
        for row in semantic_exception_mappings
        for key in _mapping_source_keys(row)
    } & in_scope_source_keys
    hidden_source_keys = {
        _canonical_source_key(key, table_aliases)
        for row in hidden_ignored_mappings
        for key in _mapping_source_keys(row)
    } & in_scope_source_keys
    modeled_source_keys = mapped_source_keys | hidden_source_keys | ignored_source_keys
    handled_source_keys = modeled_source_keys | unresolved_source_keys
    # 终态 disposition 唯一化：unresolved/ignored 是字段级处置，同一字段不应同时
    # 有正常映射和 unresolved/ignored 行。历史数据可能存在僵尸行（字段已重新映射但
    # 旧 unresolved 行未清理），用 stale 单独呈现，不计入 disposition_summary 终态。
    genuine_unresolved_source_keys = unresolved_source_keys - mapped_source_keys - ignored_source_keys
    stale_resolved_source_keys = unresolved_source_keys & (mapped_source_keys | ignored_source_keys)
    disposition_summary = {
        "mapped_field_count": len(mapped_source_keys),
        "ignored_field_count": len(ignored_source_keys),
        "unresolved_field_count": len(genuine_unresolved_source_keys),
        "unhandled_field_count": len(in_scope_source_keys - handled_source_keys),
        "stale_resolved_field_count": len(stale_resolved_source_keys),
    }
    entities_by_id = {item.id: item for item in entities}
    attributes_by_target: Dict[Tuple[str, str], int] = {}
    for attr in attributes:
        entity = entities_by_id.get(attr.entity_id)
        if not entity or not attr.id:
            continue
        class_key = _entity_key(entity)
        if not class_key:
            continue
        for attr_key in _attribute_keys(attr):
            attributes_by_target[(class_key, attr_key)] = int(attr.id)

    mapped_attribute_ids = {
        int(row.attribute_id)
        for row in visible_mappings
        if row.attribute_id
    }
    for row in visible_mappings:
        mapped_attribute_ids.update(
            _llm_structuring_output_attribute_ids(row, attributes_by_target=attributes_by_target)
        )
    rule_missing_mappings = [
        row
        for row in visible_mappings
        if row.attribute_id
        and str(row.mapping_key or "").strip() not in ready_rule_mapping_ids
    ]

    source_fields: List[Dict[str, Any]] = []
    table_coverage: List[Dict[str, Any]] = []
    schema_source_keys: Set[Tuple[int, str, str]] = set()
    synthetic_field_count = 0
    for table in tables:
        fields = []
        discovered_field_count = 0
        excluded_field_count = 0
        table_synthetic_field_count = 0
        for column in table.columns or []:
            name = _field_name(column)
            if not name:
                continue
            key = _source_key(table.data_source_id, table.table_name, name)
            # 合成列仍记入 schema_source_keys，避免历史合成映射被误判为“无效字段映射”；
            # 但不参与业务覆盖统计（不占 total / unhandled / unresolved）。
            schema_source_keys.add(key)
            if _is_synthetic_field(column):
                synthetic_field_count += 1
                table_synthetic_field_count += 1
                continue
            discovered_field_count += 1
            if key in excluded_source_keys:
                excluded_field_count += 1
                continue
            relationship_keys = sorted(relationship_usage.get((int(table.id), name), set()))
            # A real join is a mapping to an ontology relationship, not a
            # request to copy a bridge's repeated values into scalar fields.
            mapped = key in mapped_source_keys or bool(relationship_keys)
            ignored = key in ignored_source_keys
            hidden = key in hidden_source_keys
            unresolved = key in unresolved_source_keys
            cross_source = key in cross_source_mapping_keys
            field = {
                "datasource_id": table.data_source_id,
                "datasource_name": datasource_names.get(table.data_source_id, ""),
                "datasource_type": datasource_types.get(table.data_source_id, ""),
                "schema_name": table.schema_name or "",
                "table_name": table.table_name,
                "table_comment": table.table_comment or "",
                "field_name": name,
                "field_type": _field_type(column),
                "field_comment": _field_comment(column),
                "mapped": mapped,
                "relationship_used": bool(relationship_keys),
                "relationship_keys": relationship_keys,
                "ignored": ignored,
                "hidden": hidden,
                "modeled": mapped or hidden or ignored,
                "unresolved": unresolved,
                "handled": mapped or hidden or ignored or unresolved,
                "cross_source": cross_source,
            }
            fields.append(field)
            source_fields.append(field)

        field_count = len(fields)
        mapped_count = sum(1 for field in fields if field["mapped"])
        ignored_count = sum(1 for field in fields if field["ignored"])
        hidden_count = sum(1 for field in fields if field["hidden"])
        modeled_count = sum(1 for field in fields if field["modeled"])
        unresolved_count = sum(1 for field in fields if field["unresolved"])
        handled_count = sum(1 for field in fields if field["handled"])
        mapped_rate = _rate(mapped_count, field_count)
        modeled_rate = _rate(modeled_count, field_count)
        handled_rate = _rate(handled_count, field_count)
        table_coverage.append(
            {
                "datasource_id": table.data_source_id,
                "datasource_name": datasource_names.get(table.data_source_id, ""),
                "datasource_type": datasource_types.get(table.data_source_id, ""),
                "schema_name": table.schema_name or "",
                "table_name": table.table_name,
                "table_comment": table.table_comment or "",
                "row_count": table.row_count,
                "field_count": field_count,
                "discovered_field_count": discovered_field_count,
                "in_scope_field_count": field_count,
                "excluded_field_count": excluded_field_count,
                "synthetic_field_count": table_synthetic_field_count,
                "mapped_field_count": mapped_count,
                "relationship_field_count": sum(1 for field in fields if field["relationship_used"]),
                "relationship_field_details": [{"field_name": field["field_name"], "relationship_keys": field["relationship_keys"]}
                    for field in fields if field["relationship_used"]][:100],
                "ignored_field_count": ignored_count,
                "hidden_field_count": hidden_count,
                "modeled_field_count": modeled_count,
                "unresolved_field_count": unresolved_count,
                "handled_field_count": handled_count,
                "unmapped_field_count": max(field_count - handled_count, 0),
                "unhandled_field_count": max(field_count - handled_count, 0),
                "mapped_rate": mapped_rate if field_count else None,
                "modeled_rate": modeled_rate if field_count else None,
                "handled_rate": handled_rate if field_count else None,
                "coverage_rate": modeled_rate if field_count else None,
                "status": _status_for_rate(modeled_rate) if field_count else "not_applicable",
            }
        )

    total_source_fields = len(source_fields)
    mapped_source_fields = sum(1 for field in source_fields if field["mapped"])
    ignored_source_fields = sum(1 for field in source_fields if field["ignored"])
    hidden_source_fields = sum(1 for field in source_fields if field["hidden"])
    modeled_source_fields = sum(1 for field in source_fields if field["modeled"])
    unresolved_source_fields = sum(1 for field in source_fields if field["unresolved"])
    handled_source_fields = sum(1 for field in source_fields if field["handled"])
    # 统一口径：已忽略/待确认都是已处置状态，只有未处理字段才算“未映射”缺口。
    unmapped_source_fields = max(total_source_fields - handled_source_fields, 0)
    unhandled_source_fields = max(total_source_fields - handled_source_fields, 0)
    relationship_source_fields = sum(1 for field in source_fields if field["relationship_used"])
    genuine_unresolved_field_count = sum(1 for field in source_fields if field["unresolved"] and not field["mapped"] and not field["ignored"])
    stale_resolved_field_count = sum(1 for field in source_fields if field["unresolved"] and (field["mapped"] or field["ignored"]))
    disposition_summary.update(mapped_field_count=mapped_source_fields,
        unresolved_field_count=genuine_unresolved_field_count,
        unhandled_field_count=unhandled_source_fields, stale_resolved_field_count=stale_resolved_field_count)
    invalid_mapping_source_keys = handled_source_keys - schema_source_keys
    if total_source_fields <= 0:
        invalid_reason = None
    elif handled_source_fields < total_source_fields:
        invalid_reason = (
            f"{total_source_fields - handled_source_fields} 个源字段尚未处置"
            "（无映射/忽略/依据不足记录）"
        )
    elif modeled_source_fields < total_source_fields:
        invalid_reason = (
            f"{total_source_fields - modeled_source_fields} 个源字段仅记录为"
            "“依据不足”(unresolved)，尚未真正建模"
        )
    elif len(stale_resolved_source_keys) > 0:
        invalid_reason = (
            f"{len(stale_resolved_source_keys)} 条历史 unresolved/ignored 僵尸行"
            "已被映射覆盖（下次保存会自动清理），不影响完成判定"
        )
    else:
        invalid_reason = None

    datasource_coverage: List[Dict[str, Any]] = []
    tables_by_datasource: Dict[int, List[Dict[str, Any]]] = {}
    for table in table_coverage:
        tables_by_datasource.setdefault(int(table.get("datasource_id") or 0), []).append(table)
    for datasource in datasources:
        rows = tables_by_datasource.get(int(datasource.id), [])
        field_count = sum(int(row.get("field_count") or 0) for row in rows)
        discovered_field_count = sum(int(row.get("discovered_field_count") or 0) for row in rows)
        excluded_field_count = sum(int(row.get("excluded_field_count") or 0) for row in rows)
        mapped_count = sum(int(row.get("mapped_field_count") or 0) for row in rows)
        ignored_count = sum(int(row.get("ignored_field_count") or 0) for row in rows)
        hidden_count = sum(int(row.get("hidden_field_count") or 0) for row in rows)
        modeled_count = sum(int(row.get("modeled_field_count") or 0) for row in rows)
        unresolved_count = sum(int(row.get("unresolved_field_count") or 0) for row in rows)
        handled_count = sum(int(row.get("handled_field_count") or 0) for row in rows)
        modeled_rate = _rate(modeled_count, field_count)
        handled_rate = _rate(handled_count, field_count)
        datasource_coverage.append(
            {
                "datasource_id": int(datasource.id),
                "datasource_name": str(datasource.name or ""),
                "datasource_type": str(datasource.type or ""),
                "table_count": len(rows),
                "field_count": field_count,
                "discovered_field_count": discovered_field_count,
                "in_scope_field_count": field_count,
                "excluded_field_count": excluded_field_count,
                "mapped_field_count": mapped_count,
                "ignored_field_count": ignored_count,
                "hidden_field_count": hidden_count,
                "modeled_field_count": modeled_count,
                "unresolved_field_count": unresolved_count,
                "handled_field_count": handled_count,
                "unmapped_field_count": max(field_count - handled_count, 0),
                "unhandled_field_count": max(field_count - handled_count, 0),
                "mapped_rate": _rate(mapped_count, field_count) if field_count else None,
                "modeled_rate": modeled_rate if field_count else None,
                "handled_rate": handled_rate if field_count else None,
                "coverage_rate": modeled_rate if field_count else None,
                "has_schema": bool(rows),
                "status": _status_for_rate(modeled_rate) if field_count else "not_applicable",
            }
        )
    datasource_coverage.sort(key=lambda item: (item["modeled_rate"] if item["modeled_rate"] is not None else -1, item["datasource_name"], item["datasource_id"]))

    identity_generated_attribute_ids = {
        int(attr.id)
        for attr in attributes
        if attr.id and _is_identity_generated_attribute(attr)
    }
    hidden_attribute_ids = {
        int(row.attribute_id)
        for row in hidden_ignored_mappings
        if row.attribute_id is not None
    }
    covered_attribute_ids = (
        mapped_attribute_ids | hidden_attribute_ids | identity_generated_attribute_ids
    )
    # 依据不足「落定到属性」的处置（2026-10-12 口径归一）：属性维度不再算未完成映射，
    # 但仍单列留痕（见下方「本体属性依据不足」缺口，不能当成已映射）。
    # 平台合成属性（挂在 `__datagov_row_key` / `__datagov_join_*` 上的「平台行键」这类）
    # 是平台簿记、不参与业务字段映射：**不计入属性总数、也不算缺口**，用户不该感知到它。
    from services.synthetic_row_identity import is_platform_synthetic_attribute

    business_attributes = [
        attr for attr in attributes if not is_platform_synthetic_attribute(attr)
    ]
    attribute_ids = {int(attr.id) for attr in business_attributes if attr.id}
    unresolved_disposed_attribute_ids = unresolved_disposition_attribute_ids(
        unresolved_mappings
    ) & attribute_ids
    total_attributes = len(business_attributes)
    configured_attribute_ids = {row.attribute_id for row in mappings if _is_active_mapping(row)} & attribute_ids
    missing_source_ids = {
        row.attribute_id for row in mappings if _is_active_mapping(row) and any(
            _canonical_source_key(key, table_aliases) not in schema_source_keys for key in _mapping_source_keys(row)
        )
    } & attribute_ids - covered_attribute_ids
    mapped_attributes = len(covered_attribute_ids & attribute_ids)
    unmapped_attributes = [
        attr
        for attr in business_attributes
        if attr.id not in covered_attribute_ids
        and attr.id not in unresolved_disposed_attribute_ids
    ]
    bridge_reviews = _bridge_reviews(tables, in_scope_source_keys, relationship_usage)
    coverage_gaps: List[Dict[str, Any]] = list(bridge_reviews)
    # 跨源映射：字段「有映射行」但不与对象主表同数据源，物化时读不到，
    # 这是「覆盖率全绿但对象属性实际为空」的常见盲区，单独列出提示。
    for key in sorted(cross_source_mapping_keys & in_scope_source_keys)[:100]:
        datasource_id, table_name, field_name = key
        coverage_gaps.append(
            _gap(
                category="跨源映射",
                severity="warning",
                title=f"{field_name} 映射到了对象主表以外的数据源",
                target=".".join(
                    filter(None, [datasource_names.get(datasource_id, ""), table_name, field_name])
                ),
                suggestion=(
                    "该字段已映射到本体属性，但源数据源与对象主表数据源不一致，"
                    "单表物化时读不到该字段；应把属性改映射到对象主表所在数据源的同名字段、"
                    "将对象主表切换到含该字段的数据源，或确认该属性应由 llm_structuring "
                    "从主表长文本抽取。"
                ),
                datasource_id=datasource_id,
                table_name=table_name,
                field_name=field_name,
            )
        )
    # 统一口径：已忽略/待确认都是已处置状态，只有真正未处理的字段才构成覆盖缺口。
    # 未处理 = 没有任何映射/忽略/隐藏处置，或只有一条无处置理由的 unresolved 残留。
    for field in [item for item in source_fields if not item["handled"]][:100]:
        target = ".".join(
            filter(
                None,
                [
                    field.get("datasource_name"),
                    field.get("table_name"),
                    field.get("field_name"),
                ],
            )
        )
        coverage_gaps.append(
            _gap(
                category="源字段未处理",
                severity="warning",
                title=f"{field['field_name']} 尚未进入本体模型",
                target=target,
                suggestion="确认该字段应映射到哪个本体属性；如果不对外发布，保存 status=ignored 的字段级忽略映射并写明不建模理由（不需要先建对象）。",
                datasource_id=field.get("datasource_id"),
                table_name=field.get("table_name") or "",
                field_name=field.get("field_name") or "",
                table_comment=field.get("table_comment") or "",
                field_comment=field.get("field_comment") or "",
            )
        )
    # 有效“依据不足”处置单独列出（非阻断）：同步预检/治理待办以
    # source_field_semantic_exception 呈现为提醒，不计入未处理缺口。
    # 与完成校验同口径：已同时存在映射/忽略/隐藏处置的 unresolved 行是历史处置残留，
    # 不算“待确认”提醒（缺口清单以真正只有待确认处置的字段为准）。
    for field in [
        item
        for item in source_fields
        if item["unresolved"]
        and not item["mapped"]
        and not item["hidden"]
        and not item["ignored"]
    ][:100]:
        target = ".".join(
            filter(
                None,
                [
                    field.get("datasource_name"),
                    field.get("table_name"),
                    field.get("field_name"),
                ],
            )
        )
        coverage_gaps.append(
            _gap(
                category="字段语义待确认",
                severity="info",
                title=f"{field['field_name']} 已按“依据不足”处置",
                target=target,
                suggestion=(
                    "该字段已记录待确认理由：源字段覆盖维度不阻断（本项为 info）。"
                    "发布门禁另按属性维度判——若该字段已有对应本体属性，请在这条依据不足处置里"
                    "带上该属性（target），或在映射画布给该属性补映射／明确忽略；"
                    "只落在源字段、不带属性的处置不会让该属性免于「尚未完成字段映射」。"
                ),
                datasource_id=field.get("datasource_id"),
                table_name=field.get("table_name") or "",
                field_name=field.get("field_name") or "",
            )
        )
    for attr in unmapped_attributes[:100]:
        coverage_gaps.append(
            _gap(
                category="本体属性无来源",
                severity="warning" if not attr.required else "error",
                title=f"{_attribute_label(attr, entities_by_id)} 暂无来源字段",
                target=attr.name_en or attr.attr_key or "",
                suggestion="确认该属性是源字段映射、规则计算、新建默认值，还是应从本体中移除。",
                entity_id=attr.entity_id,
                attribute_id=attr.id,
            )
        )
    # 依据不足落定到属性的处置：不是「已映射」（不计入属性映射率），但也不再算未完成映射
    # （发布门禁同口径）。单独列出留痕，避免用户在缺口清单里找不到它。
    for attr in [
        item for item in attributes if item.id in unresolved_disposed_attribute_ids
    ][:100]:
        coverage_gaps.append(
            _gap(
                category="本体属性依据不足",
                severity="info",
                title=f"{_attribute_label(attr, entities_by_id)} 已按“依据不足”处置",
                target=attr.name_en or attr.attr_key or "",
                suggestion=(
                    "该属性已随源字段的「依据不足」处置落定（带理由、带属性落点），"
                    "发布门禁不再按「尚未完成字段映射」阻断；如需提升属性映射率，可补真实映射或改由规则计算。"
                ),
                entity_id=attr.entity_id,
                attribute_id=attr.id,
            )
        )
    invalid_gap_count = 0
    for row in mappings:
        for key in _mapping_source_keys(row):
            canonical_key = _canonical_source_key(key, table_aliases)
            if canonical_key not in invalid_mapping_source_keys:
                continue
            datasource_id, table_name, field_name = canonical_key
            coverage_gaps.append(
                _gap(
                    category="无效字段映射",
                    severity="error",
                    title=f"{field_name} 不存在于当前源表 Schema",
                    target=".".join(filter(None, [datasource_names.get(datasource_id, ""), table_name, field_name])),
                    suggestion="该映射引用了不存在的源表或源字段，应重新读取 Schema 后修正映射规则，避免覆盖率和同步产物口径不一致。",
                    datasource_id=datasource_id,
                    table_name=table_name,
                    field_name=field_name,
                    entity_id=row.entity_id,
                    attribute_id=row.attribute_id,
                )
            )
            invalid_gap_count += 1
            if invalid_gap_count >= 100:
                break
        if invalid_gap_count >= 100:
            break
    for row in rule_missing_mappings[:100]:
        attr = next((item for item in attributes if item.id == row.attribute_id), None)
        coverage_gaps.append(
            _gap(
                category="规则缺失",
                severity="info",
                title="字段已映射，但缺少可执行转换规则",
                target=".".join(filter(None, [datasource_names.get(row.datasource_id, ""), row.table_name, row.field_name])),
                suggestion=f"补充 {row.mapping_type or 'direct'} 映射的转换规则，发布前才能执行样例试跑和同步生成。",
                datasource_id=row.datasource_id,
                table_name=row.table_name,
                field_name=row.field_name,
                entity_id=row.entity_id,
                attribute_id=attr.id if attr else row.attribute_id,
            )
        )

    table_coverage.sort(key=lambda item: (item["coverage_rate"] if item["coverage_rate"] is not None else -1, item["datasource_name"], item["table_name"]))

    mapped_rate = _rate(mapped_source_fields, total_source_fields) if total_source_fields else None
    modeled_rate = _rate(modeled_source_fields, total_source_fields) if total_source_fields else None
    handled_rate = _rate(handled_source_fields, total_source_fields) if total_source_fields else None

    # 精确缺口必须能落到表/字段，否则 AI 只看到一个总数只能猜表。
    unhandled_fields = [field for field in source_fields if not field["handled"]]
    unhandled_grouped: dict[tuple[int, str], dict[str, Any]] = {}
    for field in source_fields:
        group_key = (int(field.get("datasource_id") or 0), str(field.get("table_name") or ""))
        group = unhandled_grouped.setdefault(
            group_key,
            {
                "datasource_id": field.get("datasource_id"),
                "datasource_name": field.get("datasource_name") or "",
                "datasource_type": field.get("datasource_type") or "",
                "table_name": field.get("table_name") or "",
                "table_comment": field.get("table_comment") or "",
                "field_count": 0,
                "modeled_field_count": 0,
                "handled_field_count": 0,
                "unhandled_field_count": 0,
            },
        )
        group["field_count"] += 1
        if field["modeled"]:
            group["modeled_field_count"] += 1
        if field["handled"]:
            group["handled_field_count"] += 1
        else:
            group["unhandled_field_count"] += 1
    unhandled_table_coverage = [
        group for group in unhandled_grouped.values()
        if int(group.get("unhandled_field_count") or 0) > 0
    ]
    unhandled_table_coverage.sort(
        key=lambda item: (-int(item.get("unhandled_field_count") or 0), str(item.get("table_name") or ""))
    )
    attribute_without_source = [
        gap for gap in coverage_gaps
        if str(gap.get("category") or "") == "本体属性无来源"
    ]

    return {
        "ontology_id": model.id,
        "generated_from": "structured_mapping_facts",
        "relationship_coverage": {"pending_bridge_reviews": bridge_reviews},
        "scope_revision": resolved_scope.revision,
        "scope_hash": resolved_scope.scope_hash,
        "source_inventory": {
            **scope_index["source_inventory"],
            "synthetic_field_count": synthetic_field_count,
        },
        "excluded_fields": scope_index["excluded_fields"][:300],
        "source_coverage": {
            "total_field_count": total_source_fields,
            "mapped_field_count": mapped_source_fields,
            "relationship_field_count": relationship_source_fields,
            "ignored_field_count": ignored_source_fields,
            "hidden_field_count": hidden_source_fields,
            "modeled_field_count": modeled_source_fields,
            "unresolved_field_count": unresolved_source_fields,
            "handled_field_count": handled_source_fields,
            "unmapped_field_count": unmapped_source_fields,
            "unhandled_field_count": unhandled_source_fields,
            "unhandled_field_details": [
                {
                    "datasource_id": field.get("datasource_id"),
                    "datasource_name": field.get("datasource_name") or "",
                    "schema_name": field.get("schema_name") or "",
                    "table_name": field.get("table_name") or "",
                    "table_comment": field.get("table_comment") or "",
                    "field_name": field.get("field_name") or "",
                    "field_type": field.get("field_type") or "",
                    "field_comment": field.get("field_comment") or "",
                    "reason": "no_mapping_or_disposition",
                    "suggested_action": "map_to_existing_attribute_or_create_attribute_or_ignore_or_mark_unresolved",
                }
                for field in unhandled_fields[:50]
            ],
            "unhandled_field_details_truncated": max(0, len(unhandled_fields) - 50),
            "mapped_rate": mapped_rate,
            "source_field_coverage_rate": mapped_rate,
            "source_field_disposition_rate": handled_rate,
            "modeled_rate": modeled_rate,
            "handled_rate": handled_rate,
            # 历史键：coverage_rate/modeled_rate 含 ignored，不是对外字段覆盖率；
            # 新消费者用 mapped_rate/display_coverage_rate。metric_definitions 给 AI 明确公式。
            "coverage_rate": modeled_rate,
            "display_coverage_rate": mapped_rate,
            "metric_definitions": {
                "source_field_coverage_rate": "mapped_field_count / total_field_count；mapped 包含属性映射及已验证关系连接字段，ignored 不算覆盖",
                "source_field_disposition_rate": "handled_field_count / total_field_count；handled = mapped + ignored + unresolved（+ hidden），不等于已建模",
                "modeled_rate_internal": "modeled_rate = modeled_field_count / total；modeled = mapped + ignored + hidden，是内部门禁口径，不是对外覆盖率",
                "attribute_mapping_rate": "mapped_attribute_count / total_attribute_count；不含未建模源字段",
            },
            "rule_missing_count": len(rule_missing_mappings),
            "invalid_mapping_count": len(invalid_mapping_source_keys),
            "cross_source_mapping_field_count": len(
                cross_source_mapping_keys & in_scope_source_keys
            ),
            "datasource_count": len(datasources),
            "table_count": len(tables),
            "genuine_unresolved_field_count": genuine_unresolved_field_count,
            "stale_resolved_field_count": stale_resolved_field_count,
            "invalid_reason": invalid_reason,
            "disposition_summary": disposition_summary,
            "status": _status_for_rate(modeled_rate) if modeled_rate is not None else "not_applicable",
        },
        "attribute_mapping": attribute_mapping,
        "attribute_coverage": {
            "total_attribute_count": total_attributes,
            "mapped_attribute_count": mapped_attributes,
            "configured_attribute_count": len(configured_attribute_ids),
            "platform_generated_count": len(attribute_ids & identity_generated_attribute_ids),
            "missing_source_count": len(missing_source_ids),
            # unmapped = 既没有映射、也没有「依据不足」落定处置的属性（真正未处置）；
            # 与发布门禁 source_backed_attribute_without_field_mapping 数量同口径。
            "unmapped_attribute_count": max(total_attributes - mapped_attributes - len(unresolved_disposed_attribute_ids), 0),
            "unresolved_attribute_count": len(unresolved_disposed_attribute_ids),
            "coverage_rate": _rate(mapped_attributes, total_attributes),
            "required_unmapped_count": sum(1 for attr in unmapped_attributes if attr.required),
            "attribute_without_source_count": len(attribute_without_source),
            "attribute_without_source_details": attribute_without_source[:100],
            "attribute_without_source_truncated": max(0, len(attribute_without_source) - 100),
        },
        "datasource_coverage": datasource_coverage,
        "table_coverage": table_coverage,
        "unhandled_table_coverage": unhandled_table_coverage,
        "coverage_gaps": coverage_gaps[:300],
        "actions": [
            {"key": "open_rule_canvas", "label": "编辑映射规则"},
            {"key": "ask_ai_fix_coverage", "label": "让 AI 补齐覆盖缺口"},
        ],
    }
