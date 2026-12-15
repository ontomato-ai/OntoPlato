"""自动生成产物的审计：把「确定性层自动生成、但可能不对」的属性与映射找出来。

为什么需要它（2026-09-17 真机 conv_60d43641fb56 / 项目 198）：确定性补全层按 join 键给
对象补承载属性、并按属性来源自动物化 direct 映射。一旦来源绑定本身是错的（跨对象身份键、
数据源+表错配），自动映射就会忠实地把错误放大，而**平台当时没有任何地方能看到「哪些是
自动生成的、哪些可疑」**——Agent 只能靠用户报错。这个服务是那块缺失的确定性证据面。

只读、可重复执行、不做任何写入；修复动作由 ``repair_auto_generated_artifacts`` 工具按
Agent 的判断执行（或由用户在页面上处理）。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping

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
from services.source_identity import canonical_source_token
from services.technical_naming import identity_key


AUDIT_CONTRACT = "auto_generated_artifact_audit/v1"

# 问题码 → 严重级别与建议动作（Harness 与页面共用同一套措辞）
_AUDIT_FINDINGS: Dict[str, Dict[str, str]] = {
    "attribute_source_table_not_found": {
        "severity": "error",
        "action": "把该属性的来源改成真实存在的（数据源, 表）组合，或删掉这条来源声明。",
    },
    "attribute_source_is_other_object_identity": {
        "severity": "error",
        "action": (
            "跨对象身份应由关系承载：删掉落在本对象上的对端身份键属性（discard_attribute），"
            "或在关系里用 连接字段表达；确实要多表合并时，先在本对象声明该来源表。"
        ),
    },
    "attribute_source_outside_object_tables": {
        "severity": "warning",
        "action": "确认这条来源是否属于本对象：属于就在对象上声明该来源表，不属于就改挂到正确对象。",
    },
    "auto_mapping_source_unresolvable": {
        "severity": "error",
        "action": "这条自动映射的来源在项目 Schema 里解析不到：删掉映射或修正属性的来源声明后让平台重编译。",
    },
    "auto_mapping_cross_object_identity": {
        "severity": "error",
        "action": "自动映射把另一个对象的身份键列写进了本对象：删掉该属性/映射，改用关系承载。",
    },
    "ignored_source_has_active_mapping": {
        "severity": "error",
        "action": "同一源字段同时存在 ignored 与 active 映射：确认哪个才是决策，删掉另一个。",
    },
    "relationship_carrier_missing": {
        "severity": "error",
        "action": "关系 连接字段在两端的对象上没有存放该键的属性：补一个只承载该键的属性，或改记为仅语义。",
    },
}


def _as_dict(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _ref_records(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, Mapping) and isinstance(value.get("fields"), list):
        raw: Iterable[Any] = value.get("fields") or []
    elif isinstance(value, Mapping):
        raw = [value]
    elif isinstance(value, list):
        raw = value
    else:
        raw = []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _declared_tables(entity: OntologyEntity) -> set[tuple[int, str]]:
    declared: set[tuple[int, str]] = set()
    for ref in entity.source_refs or []:
        if not isinstance(ref, Mapping):
            continue
        rule = _as_dict(ref.get("identity_rule"))
        datasource_id = rule.get("datasource_id") or ref.get("datasource_id")
        for raw_table in (rule.get("primary_source_table"), ref.get("table_name")):
            if datasource_id and str(raw_table or "").strip():
                declared.add((int(datasource_id), identity_key(str(raw_table))))
        for mapping in rule.get("source_key_mappings") or []:
            if isinstance(mapping, Mapping) and str(mapping.get("table_name") or "").strip():
                mapping_ds = mapping.get("datasource_id") or datasource_id
                if mapping_ds:
                    declared.add((int(mapping_ds), identity_key(str(mapping["table_name"]))))
    return declared


def _finding(code: str, **details: Any) -> Dict[str, Any]:
    spec = _AUDIT_FINDINGS.get(code, {})
    return {
        "code": code,
        "severity": spec.get("severity", "warning"),
        "recommended_action": spec.get("action", ""),
        **details,
    }


async def audit_auto_generated_artifacts(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None = None,
    entity_keys: Iterable[str] | None = None,
    limit: int = 200,
) -> Dict[str, Any]:
    """列出自动生成的属性/映射与可疑来源绑定（只读）。"""

    entity_filter = {
        str(item).strip() for item in (entity_keys or []) if str(item or "").strip()
    }
    entity_stmt = select(OntologyEntity).where(OntologyEntity.project_id == int(project_id))
    if ontology_id:
        entity_stmt = entity_stmt.where(OntologyEntity.ontology_id == int(ontology_id))
    entities = (await db.execute(entity_stmt)).scalars().all()
    entity_by_id = {int(item.id): item for item in entities}
    entity_by_key = {
        str(item.entity_key or "").strip(): item
        for item in entities
        if str(item.entity_key or "").strip()
    }
    declared_by_key = {key: _declared_tables(item) for key, item in entity_by_key.items()}

    # 另一个对象的身份键：{(datasource_id, table, field)} -> entity_key
    identity_keys: Dict[tuple[int, str, str], str] = {}
    for key, entity in entity_by_key.items():
        rule = _as_dict(
            next(
                (
                    ref.get("identity_rule")
                    for ref in (entity.source_refs or [])
                    if isinstance(ref, Mapping) and isinstance(ref.get("identity_rule"), Mapping)
                ),
                {},
            )
        )
        datasource_id = rule.get("datasource_id")
        table = identity_key(str(rule.get("primary_source_table") or ""))
        if not datasource_id or not table:
            continue
        for field in rule.get("source_key_fields") or []:
            field_key = identity_key(str(field or ""))
            if field_key:
                identity_keys.setdefault((int(datasource_id), table, field_key), key)

    schemas = (
        await db.execute(
            select(TableSchema)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == int(project_id))
        )
    ).scalars().all()
    existing_tables: set[tuple[int, str]] = set()
    table_known: set[str] = set()
    column_names: Dict[tuple[int, str], set[str]] = {}
    for schema in schemas:
        datasource_id = int(schema.data_source_id or 0)
        table = identity_key(str(schema.table_name or ""))
        existing_tables.add((datasource_id, table))
        table_known.add(table)
        column_names[(datasource_id, table)] = {
            identity_key(str(item.get("name") or item.get("field_name")))
            for item in (schema.columns or [])
            if isinstance(item, Mapping)
        }

    attribute_stmt = select(OntologyAttribute).where(
        OntologyAttribute.entity_id.in_([int(item.id) for item in entities])
    )
    attributes = (await db.execute(attribute_stmt)).scalars().all() if entities else []

    mapping_stmt = select(OntologyFieldMapping).where(
        OntologyFieldMapping.project_id == int(project_id)
    )
    if ontology_id:
        mapping_stmt = mapping_stmt.where(
            OntologyFieldMapping.ontology_id == int(ontology_id)
        )
    mappings = (await db.execute(mapping_stmt)).scalars().all()

    findings: List[Dict[str, Any]] = []
    auto_attributes: List[Dict[str, Any]] = []
    auto_mappings: List[Dict[str, Any]] = []
    attr_by_id = {int(item.id): item for item in attributes}

    auto_mapping_ids_by_attr: Dict[int, List[str]] = {}
    for row in mappings:
        semantic = _as_dict(_as_dict(row.raw_payload).get("semantic_mapping"))
        if str(semantic.get("source_lineage_type") or "") != "attribute_source_field_refs":
            continue
        auto_mappings.append({
            "mapping_definition_id": str(row.mapping_key or ""),
            "mapping_type": str(row.mapping_type or ""),
            "status": str(row.status or ""),
            "datasource_id": int(row.datasource_id) if row.datasource_id else None,
            "table_name": str(row.table_name or ""),
            "field_name": str(row.field_name or ""),
            "target_entity_id": int(row.entity_id) if row.entity_id else None,
            "target_attribute_id": int(row.attribute_id) if row.attribute_id else None,
        })
        if row.attribute_id:
            auto_mapping_ids_by_attr.setdefault(int(row.attribute_id), []).append(
                str(row.mapping_key or "")
            )

    # 属性级检查
    for attribute in attributes:
        entity = entity_by_id.get(int(attribute.entity_id or 0))
        if entity is None:
            continue
        entity_key = str(entity.entity_key or "").strip()
        if entity_filter and entity_key not in entity_filter:
            continue
        own_tables = declared_by_key.get(entity_key, set())
        for record in _ref_records(attribute.source_field_refs):
            datasource_id = record.get("datasource_id")
            raw_table = str(record.get("table_name") or record.get("table") or "").strip()
            field = str(record.get("field_name") or record.get("field") or "").strip()
            if not raw_table or not field:
                continue
            table = identity_key(raw_table)
            location = {
                "entity_key": entity_key,
                "attribute_id": int(attribute.id),
                "attribute_key": str(attribute.attr_key or ""),
                "datasource_id": int(datasource_id) if datasource_id else None,
                "table_name": raw_table,
                "field_name": field,
            }
            if schemas and datasource_id and (int(datasource_id), table) not in existing_tables:
                if table in table_known:
                    # 表在项目里存在、但不在声明的数据源下：可证明的错配
                    findings.append(_finding("attribute_source_table_not_found", **location))
                    continue
                # 表名在项目里完全没出现：可能是尚未刷新的来源，未知状态不判错
            owner = (
                identity_keys.get((int(datasource_id), table, identity_key(field)))
                if datasource_id
                else None
            )
            if owner and owner != entity_key and (int(datasource_id), table) not in own_tables:
                findings.append(_finding(
                    "attribute_source_is_other_object_identity",
                    owner_entity_key=owner,
                    **location,
                ))
                continue
            if datasource_id and own_tables and (int(datasource_id), table) not in own_tables:
                findings.append(_finding("attribute_source_outside_object_tables", **location))

    # 映射级检查：来源解析不到 / 跨对象身份键
    for item in auto_mappings:
        mapping_id = item["mapping_definition_id"]
        datasource_id = item["datasource_id"]
        table = identity_key(item["table_name"])
        field = item["field_name"]
        target_entity = entity_by_id.get(int(item["target_entity_id"] or 0))
        target_key = str(getattr(target_entity, "entity_key", "") or "")
        if entity_filter and target_key not in entity_filter:
            continue
        location = {
            "mapping_definition_id": mapping_id,
            "entity_key": target_key,
            "attribute_id": item["target_attribute_id"],
            "datasource_id": datasource_id,
            "table_name": item["table_name"],
            "field_name": field,
        }
        if schemas and datasource_id and (int(datasource_id), table) not in existing_tables:
            findings.append(_finding("auto_mapping_source_unresolvable", **location))
            continue
        if schemas and datasource_id and field:
            columns = column_names.get((int(datasource_id), table))
            if columns is not None and identity_key(field) not in columns:
                findings.append(_finding("auto_mapping_source_unresolvable", **location))
                continue
        owner = (
            identity_keys.get((int(datasource_id), table, identity_key(field)))
            if datasource_id
            else None
        )
        if owner and owner != target_key and (
            (int(datasource_id), table) not in declared_by_key.get(target_key, set())
        ):
            findings.append(_finding(
                "auto_mapping_cross_object_identity", owner_entity_key=owner, **location
            ))

    # 同一源字段同时 ignored + active
    by_source: Dict[tuple[int, str, str], Dict[str, List[str]]] = {}
    for row in mappings:
        if not row.datasource_id or not row.table_name or not row.field_name:
            continue
        key = (
            int(row.datasource_id),
            canonical_source_token(row.table_name),
            identity_key(str(row.field_name)),
        )
        bucket = by_source.setdefault(key, {"ignored": [], "active": []})
        status = str(row.status or "").strip().lower()
        if status == "ignored":
            bucket["ignored"].append(str(row.mapping_key or ""))
        elif status not in {"unresolved", "deleted", "rejected", "stale"}:
            bucket["active"].append(str(row.mapping_key or ""))
    for (datasource_id, table, field), bucket in by_source.items():
        if bucket["ignored"] and bucket["active"]:
            findings.append(_finding(
                "ignored_source_has_active_mapping",
                datasource_id=datasource_id,
                table_name=table,
                field_name=field,
                ignored_mapping_ids=bucket["ignored"],
                active_mapping_ids=bucket["active"],
            ))

    # 关系承载属性缺口（与治理门禁同一实现，只是把它带到审计面里）
    relationships = (
        await db.execute(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == int(project_id)
            )
        )
    ).scalars().all()
    if relationships:
        from services.ontology_workbench_quality import (
            _carrier_attribute_missing_relationships,
        )

        for item in _carrier_attribute_missing_relationships(
            entities, attributes, relationships
        ):
            findings.append(_finding(
                "relationship_carrier_missing",
                entity_key="",
                relationship_key=item.get("relationship_key"),
                missing_fields=item.get("missing_fields"),
            ))

    # 「自动生成」的属性清单（有自动映射或来源声明的承载属性），供 Agent 定位
    for attribute in attributes:
        entity = entity_by_id.get(int(attribute.entity_id or 0))
        if entity is None:
            continue
        entity_key = str(entity.entity_key or "").strip()
        if entity_filter and entity_key not in entity_filter:
            continue
        mapping_ids = auto_mapping_ids_by_attr.get(int(attribute.id)) or []
        description = str(getattr(attribute, "description", "") or "")
        is_carrier = "只承载键本身" in description
        if not mapping_ids and not is_carrier:
            continue
        auto_attributes.append({
            "attribute_id": int(attribute.id),
            "entity_key": entity_key,
            "attribute_key": str(attribute.attr_key or ""),
            "created_by_carrier_rule": is_carrier,
            "auto_mapping_ids": mapping_ids,
            "source_field_refs": attribute.source_field_refs,
        })

    capped = findings[: max(0, int(limit or 200))]
    counts: Dict[str, int] = {}
    for item in findings:
        counts[item["code"]] = counts.get(item["code"], 0) + 1
    return {
        "contract": AUDIT_CONTRACT,
        "project_id": int(project_id),
        "ontology_id": int(ontology_id) if ontology_id else None,
        "entity_count": len(entities),
        "auto_attribute_count": len(auto_attributes),
        "auto_mapping_count": len(auto_mappings),
        "finding_count": len(findings),
        "counts_by_code": counts,
        "findings": capped,
        "truncated": len(findings) > len(capped),
        "auto_attributes": auto_attributes[: max(0, int(limit or 200))],
    }


__all__ = ["AUDIT_CONTRACT", "audit_auto_generated_artifacts"]
