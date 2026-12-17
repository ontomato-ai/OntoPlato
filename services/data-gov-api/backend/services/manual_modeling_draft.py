"""手动建模工作台的「本体优先底稿」（零 LLM，只读，不写任何事实）。

手动建模只有一个工作台：打开时先铺**当前本体已经长什么样**——对象、属性、关系、
业务域——用户在这份底稿上改名、补注释、调身份规则、加对象/属性/关系；需要按数据源
Schema 铺字段时，再点工作台里的「从数据源预填」，把 1:1 直映候选**并进**同一份底稿。

为什么不复用 `direct_mapping_proposal`：那份提案的语义是「按数据源 Schema 从零铺」，
对象与属性都由来源物化（`source_field_batches`）；底稿的语义是「本体现状」，对象与
属性**已经在库里**，提交时只写用户真正改过的东西——
`materialize_source_fields=False`（不重铺来源字段）+ 属性 `existing_attribute=True`
（已存在的属性只有在 `edited` 时才显式提交）。两者形状一致，因为都走同一个提交入口
`services.direct_mapping_commit.commit_direct_mapping`。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger

logger = get_logger(__name__)

ENGINE_KEY = "manual_modeling/v1"

# 草稿来源标记：前端据此区分「本体现状」与「数据源预填」，提交语义也不同
DRAFT_SOURCE_ONTOLOGY = "ontology"

# 关系 join_condition 的字符串形式："mil_task.project_code = mil_project.project_code"
_JOIN_EQ_PART = re.compile(
    r"^\s*([^\s=.]+)\.([^\s=.]+)\s*=\s*([^\s=.]+)\.([^\s=.]+)\s*$"
)


def _strip(value: Any) -> str:
    return str(value or "").strip()


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _identity_rule_from_source_refs(source_refs: Any) -> dict[str, Any]:
    """对象身份规则存在 source_refs 里（与 `direct_mapping_proposal._existing_identity_rule` 同口径）。"""
    if isinstance(source_refs, dict):
        rule = source_refs.get("identity_rule")
        return dict(rule) if isinstance(rule, dict) else {}
    for ref in _as_list(source_refs):
        if isinstance(ref, dict) and isinstance(ref.get("identity_rule"), dict):
            return dict(ref["identity_rule"])
    return {}


def _source_table_names(source_refs: Any) -> list[str]:
    """对象引用的来源表（去重、保序）。

    只认真正的**来源表**引用：`identity_rule` 之类内嵌键不是引用；平台合成列所在的
    表也照常算来源表（它本来就是来源）。
    """
    names: list[str] = []
    seen: set[str] = set()
    refs = [source_refs] if isinstance(source_refs, dict) else _as_list(source_refs)
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        table = _strip(ref.get("table_name") or ref.get("table") or ref.get("source_table"))
        if not table:
            continue
        folded = table.lower()
        if folded in seen:
            continue
        seen.add(folded)
        names.append(table)
    return names


def _first_field_ref(attribute: Any) -> dict[str, Any]:
    """属性的第一条「来源字段」引用（提交时要带着它，映射关系才不会掉）。"""
    refs = getattr(attribute, "source_field_refs", None)
    candidates = refs if isinstance(refs, list) else [refs]
    for ref in candidates:
        if not isinstance(ref, dict):
            continue
        field = _strip(ref.get("field_name") or ref.get("field") or ref.get("column_name"))
        if field:
            return dict(ref)
    return {}


def _first_field_name(attribute: Any) -> str:
    ref = _first_field_ref(attribute)
    return _strip(ref.get("field_name") or ref.get("field") or ref.get("column_name"))


def _join_parts(relationship_rule: Any) -> dict[str, str]:
    """从关系生成规则里读出连接端点（`join_condition`/`join_rows` 的 list 与 string 两种历史形状都认）。"""
    rule = relationship_rule if isinstance(relationship_rule, dict) else {}
    rows: list[Any] = []
    for key in ("join_rows", "joinRows", "joins", "join_condition"):
        value = rule.get(key)
        if isinstance(value, list) and value:
            rows = value
            break
        if isinstance(value, str) and value.strip():
            # 字符串形式："mil_task.project_code = mil_project.project_code"（可能 AND 拼接多条）
            for part in re.split(r"\s+AND\s+", value, flags=re.IGNORECASE):
                match = _JOIN_EQ_PART.match(part.strip())
                if match:
                    rows.append({
                        "from_table": match.group(1),
                        "from_field": match.group(2),
                        "to_table": match.group(3),
                        "to_field": match.group(4),
                    })
            if rows:
                break
    for row in rows:
        if not isinstance(row, dict):
            continue
        from_table = _strip(row.get("from_table") or row.get("left_table") or row.get("source_table"))
        from_field = _strip(row.get("from_field") or row.get("left_field") or row.get("source_field"))
        to_table = _strip(row.get("to_table") or row.get("right_table") or row.get("target_table"))
        to_field = _strip(row.get("to_field") or row.get("right_field") or row.get("target_field"))
        if from_table and to_table:
            return {
                "source_table": from_table,
                "source_field": from_field,
                "target_table": to_table,
                "target_field": to_field,
            }
    return {"source_table": "", "source_field": "", "target_table": "", "target_field": ""}


async def _resolve_ontology_row(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
):
    """定位本体：给了 id 就用它（必须属于当前项目），否则取当前项目最新的一份。"""
    from app.models import OntologyModel

    if ontology_id:
        row = (
            await db.execute(
                select(OntologyModel).where(
                    OntologyModel.id == int(ontology_id),
                    OntologyModel.project_id == int(project_id),
                )
            )
        ).scalar_one_or_none()
        if row is not None:
            return row
    return (
        await db.execute(
            select(OntologyModel)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _resolve_scope_hash(db: AsyncSession, *, project_id: int) -> str:
    """建模范围哈希（可选对照信息，2026-10-23 起不再强制）：提交侧由平台自己解析当前范围。"""
    try:
        from services.ontology_modeling_scope import OntologyModelingScopeService

        scope = await OntologyModelingScopeService(db).resolve_project(int(project_id))
        return str(getattr(scope, "scope_hash", "") or "")
    except Exception as error:  # noqa: BLE001 - 范围不可读时不阻断只读底稿
        logger.warning("读取建模范围哈希失败: %s", error)
        return ""


async def build_manual_modeling_draft(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int = 0,
    datasource_id: int = 0,
) -> dict[str, Any]:
    """把当前本体铺成手动建模工作台的底稿（只读）。"""
    from app.models import OntologyAttribute, OntologyDomain, OntologyEntity, OntologyRelationship

    scope_hash = await _resolve_scope_hash(db, project_id=int(project_id))
    ontology = await _resolve_ontology_row(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0)
    )
    if ontology is None:
        return {
            "success": True,
            "engine": ENGINE_KEY,
            "project_id": int(project_id),
            "datasource_id": int(datasource_id or 0),
            "ontology_id": None,
            "scope_hash": scope_hash,
            "draft_source": DRAFT_SOURCE_ONTOLOGY,
            "blank": True,
            "entities": [],
            "relationships": [],
            "domains": [],
            "summary": {
                "entity_count": 0,
                "existing_entity_count": 0,
                "attribute_count": 0,
                "relationship_candidate_count": 0,
                "domain_count": 0,
            },
        }

    resolved_ontology_id = int(ontology.id)
    domain_rows = (
        await db.execute(
            select(OntologyDomain)
            .where(OntologyDomain.ontology_id == resolved_ontology_id)
            .order_by(OntologyDomain.sort_order, OntologyDomain.id)
        )
    ).scalars().all()
    entity_rows = (
        await db.execute(
            select(OntologyEntity)
            .where(
                OntologyEntity.ontology_id == resolved_ontology_id,
                OntologyEntity.project_id == int(project_id),
            )
            .order_by(OntologyEntity.id)
        )
    ).scalars().all()
    entity_ids = [int(row.id) for row in entity_rows]
    attribute_rows = (
        await db.execute(
            select(OntologyAttribute)
            .where(OntologyAttribute.entity_id.in_(entity_ids))
            .order_by(OntologyAttribute.id)
        )
    ).scalars().all() if entity_ids else []
    relationship_rows = (
        await db.execute(
            select(OntologyRelationship)
            .where(OntologyRelationship.ontology_id == resolved_ontology_id)
            .order_by(OntologyRelationship.id)
        )
    ).scalars().all()

    domain_display: dict[int, str] = {}
    domains: list[dict[str, Any]] = []
    for domain in domain_rows:
        domain_key = _strip(domain.domain_key)
        if not domain_key:
            continue
        display = _strip(domain.name_zh) or domain_key
        domain_display[int(domain.id)] = domain_key
        domains.append({
            # name 是界面上的展示名（可改），domain_key 是落库键——提交时按 domain_key
            # 归属，改展示名不会把业务域改成另一个键（避免同名重复域）。
            "name": display,
            "domain_key": domain_key,
            "description": _strip(domain.description),
            "tables": [],
        })

    attributes_by_entity: dict[int, list[Any]] = {}
    for attribute in attribute_rows:
        attributes_by_entity.setdefault(int(attribute.entity_id), []).append(attribute)

    entity_key_by_id: dict[int, str] = {
        int(row.id): _strip(row.entity_key) for row in entity_rows
    }
    entities: list[dict[str, Any]] = []
    for entity in entity_rows:
        entity_key = _strip(entity.entity_key)
        if not entity_key:
            continue
        source_refs = entity.source_refs if isinstance(entity.source_refs, list) else entity.source_refs
        identity_rule = _identity_rule_from_source_refs(source_refs)
        source_tables = _source_table_names(source_refs)
        table_name = _strip(identity_rule.get("primary_source_table")) or (
            source_tables[0] if source_tables else ""
        )
        identity_fields = {
            _strip(item) for item in _as_list(identity_rule.get("source_key_fields")) if _strip(item)
        }
        attributes: list[dict[str, Any]] = []
        for attribute in attributes_by_entity.get(int(entity.id), []):
            attr_key = _strip(attribute.attr_key)
            if not attr_key:
                continue
            name_en = _strip(attribute.name_en) or attr_key
            field_ref = _first_field_ref(attribute)
            attributes.append({
                # 候选键要全局唯一：attr_key 只在对象内唯一，所以带上对象键。
                # 提交侧 `_edited_attribute_source_field` 会优先读 source_field_name，
                # 不会把这里的对象键误当成来源字段。
                "candidate_key": f"attr_{entity_key}.{attr_key}",
                "name_en": name_en,
                "name_zh": _strip(attribute.name_zh) or name_en,
                "governance_type": _strip(attribute.data_type) or "string",
                "data_type": _strip(attribute.data_type) or "string",
                "is_identity": attr_key in identity_fields or name_en in identity_fields,
                "nullable": not bool(attribute.required),
                "mapping_type": "direct",
                # 已经是本体属性：界面把它交给本体建模页的真实属性弹框（可写库 + 映射桥接），
                # 底稿提交只在用户**改过**（edited=True）时显式写回，绝不重铺来源字段。
                "existing_attribute": True,
                "existing_attr_key": attr_key,
                "source_field_name": _first_field_name(attribute),
                "source_field_refs": field_ref,
                "enabled": bool(attribute.enabled),
                "edited": False,
            })
        entities.append({
            "candidate_key": f"ent_{entity_key}",
            "table_name": table_name,
            "source_table": table_name,
            "class_name": entity_key,
            "name_en": _strip(entity.name_en) or entity_key,
            "name_zh": _strip(entity.name_zh) or entity_key,
            "description": _strip(entity.description),
            "domain": domain_display.get(int(entity.domain_id)) if entity.domain_id else "",
            "identity_rule": identity_rule,
            "primary_keys": sorted(identity_fields),
            # 来源引用整份透传（含内嵌 identity_rule）：写入门禁按它校验身份规则的
            # 来源表/字段是否真的存在于项目 Schema，重造一份反而容易漏。
            "source_refs": source_refs if isinstance(source_refs, list) else [source_refs] if source_refs else [],
            "attributes": attributes,
            "existing": True,
            # 底稿来自本体现状：提交时不按来源重新铺字段（用户没要求重铺）
            "materialize_source_fields": False,
            "draft_source": DRAFT_SOURCE_ONTOLOGY,
            "confidence": 1.0,
        })

    relationships: list[dict[str, Any]] = []
    for relationship in relationship_rows:
        relationship_key = _strip(relationship.relationship_key)
        if not relationship_key:
            continue
        join = _join_parts(relationship.relationship_rule)
        source_class = entity_key_by_id.get(int(relationship.source_entity_id or 0), "")
        target_class = entity_key_by_id.get(int(relationship.target_entity_id or 0), "")
        if not source_class or not target_class:
            continue
        relationships.append({
            "candidate_key": f"rel_{relationship_key}",
            "relationship_key": relationship_key,
            "source_class": source_class,
            "target_class": target_class,
            "source_table": join["source_table"],
            "source_field": join["source_field"],
            "target_table": join["target_table"],
            "target_field": join["target_field"],
            "predicate": _strip(relationship.predicate_zh),
            "predicate_en": _strip(relationship.predicate_en),
            "description": _strip(relationship.description),
            "cardinality": _strip(relationship.cardinality) or "many_to_one",
            "direction": _strip(relationship.direction) or "unidirectional",
            "materialization_mode": _strip(relationship.materialization_mode) or "source_backed",
            "materialization_status": _strip(relationship.materialization_status) or "pending",
            "semantic_strength": _strip(relationship.semantic_strength) or "medium",
            "relationship_rule": relationship.relationship_rule if isinstance(relationship.relationship_rule, dict) else {},
            "source_field_refs": relationship.source_field_refs if isinstance(relationship.source_field_refs, list) else [],
            "reason": _strip(relationship.decision_reason),
            "inference_method": "declared_foreign_key" if join["source_table"] else "manual",
            # 已经在本体里的关系：默认不勾选（不改就不重写），用户勾选或编辑过才随本次写入提交。
            "selected": False,
            "existing": True,
            "draft_source": DRAFT_SOURCE_ONTOLOGY,
            "confidence": 1.0,
        })

    return {
        "success": True,
        "engine": ENGINE_KEY,
        "project_id": int(project_id),
        "datasource_id": int(datasource_id or 0),
        "ontology_id": resolved_ontology_id,
        "scope_hash": scope_hash,
        "draft_source": DRAFT_SOURCE_ONTOLOGY,
        "blank": not entities,
        "entities": entities,
        "relationships": relationships,
        "domains": domains,
        "summary": {
            "entity_count": len(entities),
            "existing_entity_count": len(entities),
            "attribute_count": sum(len(item["attributes"]) for item in entities),
            "relationship_candidate_count": len(relationships),
            "domain_count": len(domains),
        },
    }
