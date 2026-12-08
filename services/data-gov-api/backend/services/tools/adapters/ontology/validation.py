"""Deterministic ontology validation adapters exposed to Harness."""
from __future__ import annotations

import logging
import json
from typing import Any, Dict, Mapping, Tuple

from sqlalchemy import case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.modeling_report_questions import build_question_support

logger = logging.getLogger(__name__)


def _fact_key_variants(value: Any) -> set[str]:
    """Return case-insensitive lookup variants for a persisted ontology key."""
    text = str(value or "").strip()
    return {text.casefold()} if text else set()


async def _load_ontology_fact_keys(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    model_json: Any,
) -> dict[str, set[str]]:
    """Build the canonical facts that question evidence is allowed to reference.

    Structured ORM rows are authoritative when present. The model JSON is kept as a
    read-only projection for older/draft versions that have not materialized rows
    yet; it is never used to accept arbitrary evidence keys.
    """
    from app.models import OntologyAttribute, OntologyEntity, OntologyRelationship

    keys: dict[str, set[str]] = {
        "object": set(),
        "attribute": set(),
        "relation": set(),
        "relationship": set(),
    }
    entities = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    entity_by_id = {int(item.id): item for item in entities if item.id is not None}
    for entity in entities:
        for value in (entity.entity_key, entity.name_en, entity.name_zh):
            keys["object"].update(_fact_key_variants(value))

    attributes = (
        await db.execute(
            select(OntologyAttribute).where(
                OntologyAttribute.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    for attribute in attributes:
        entity = entity_by_id.get(int(attribute.entity_id))
        entity_values = (
            (entity.entity_key, entity.name_en, entity.name_zh)
            if entity
            else ("",)
        )
        attribute_values = (attribute.attr_key, attribute.name_en, attribute.name_zh)
        for entity_value in entity_values:
            for attribute_value in attribute_values:
                entity_text = str(entity_value or "").strip()
                attribute_text = str(attribute_value or "").strip()
                if entity_text and attribute_text:
                    keys["attribute"].add(
                        f"{entity_text}.{attribute_text}".casefold()
                    )
        # Accept a bare attribute only when it is a real attribute in this model.
        for value in attribute_values:
            keys["attribute"].update(_fact_key_variants(value))

    relationships = (
        await db.execute(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == int(project_id),
                OntologyRelationship.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    for relationship in relationships:
        source = (
            entity_by_id.get(int(relationship.source_entity_id))
            if relationship.source_entity_id
            else None
        )
        target = (
            entity_by_id.get(int(relationship.target_entity_id))
            if relationship.target_entity_id
            else None
        )
        relation_values = (
            relationship.relationship_key,
            relationship.predicate_en,
            relationship.predicate_zh,
        )
        for relation_value in relation_values:
            relation_text = str(relation_value or "").strip()
            if not relation_text:
                continue
            keys["relation"].add(relation_text.casefold())
            keys["relationship"].add(relation_text.casefold())
            if source and target:
                source_values = (source.entity_key, source.name_en, source.name_zh)
                target_values = (target.entity_key, target.name_en, target.name_zh)
                for source_value in source_values:
                    for target_value in target_values:
                        source_text = str(source_value or "").strip()
                        target_text = str(target_value or "").strip()
                        if source_text and target_text:
                            dotted = f"{source_text}.{relation_text}.{target_text}".casefold()
                            arrowed = f"{source_text}->{relation_text}->{target_text}".casefold()
                            keys["relation"].update({dotted, arrowed})
                            keys["relationship"].update({dotted, arrowed})

    if not any(keys.values()):
        payload = model_json if isinstance(model_json, dict) else {}
        classes = payload.get("classes") or []
        for item in classes:
            if not isinstance(item, dict):
                continue
            object_key = str(
                item.get("class_name")
                or item.get("entity_key")
                or item.get("name_en")
                or item.get("name")
                or ""
            ).strip()
            if not object_key:
                continue
            keys["object"].add(object_key.casefold())
            for attribute in item.get("attributes") or []:
                if not isinstance(attribute, dict):
                    continue
                attribute_key = str(
                    attribute.get("attr_key")
                    or attribute.get("name_en")
                    or attribute.get("name")
                    or ""
                ).strip()
                if attribute_key:
                    keys["attribute"].update(
                        {f"{object_key}.{attribute_key}".casefold(), attribute_key.casefold()}
                    )
        for relationship in payload.get("relationships") or []:
            if not isinstance(relationship, dict):
                continue
            relation_key = str(
                relationship.get("relationship_key")
                or relationship.get("edge_name")
                or relationship.get("relation_name")
                or relationship.get("name")
                or ""
            ).strip()
            if relation_key:
                keys["relation"].add(relation_key.casefold())
                keys["relationship"].add(relation_key.casefold())

    return keys


async def _load_ontology_directed_graph(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> "OntologyDirectedGraph":
    """构建本体有向图供确定性路径验证使用。

    与 _load_ontology_fact_keys 查询相同的 ORM 行，但构建为图结构。
    """
    from app.models import OntologyAttribute, OntologyEntity, OntologyRelationship
    from services.ontology_graph_path_service import build_directed_graph

    entities = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    entity_by_id = {int(item.id): item for item in entities if item.id is not None}

    entity_dicts = [
        {
            "entity_key": entity.entity_key,
            "name_en": entity.name_en,
            "name_zh": entity.name_zh,
        }
        for entity in entities
    ]

    attributes = (
        await db.execute(
            select(OntologyAttribute).where(
                OntologyAttribute.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    attribute_dicts = []
    for attribute in attributes:
        entity = entity_by_id.get(int(attribute.entity_id))
        entity_key = entity.entity_key if entity else ""
        attribute_dicts.append({
            "entity_key": entity_key,
            "attr_key": attribute.attr_key,
            "name_en": attribute.name_en,
            "name_zh": attribute.name_zh,
        })

    relationships = (
        await db.execute(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == int(project_id),
                OntologyRelationship.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    relationship_dicts = []
    for rel in relationships:
        source_entity = entity_by_id.get(int(rel.source_entity_id)) if rel.source_entity_id else None
        target_entity = entity_by_id.get(int(rel.target_entity_id)) if rel.target_entity_id else None
        relationship_dicts.append({
            "relationship_key": rel.relationship_key,
            "source_entity_key": source_entity.entity_key if source_entity else "",
            "target_entity_key": target_entity.entity_key if target_entity else "",
            "predicate_zh": rel.predicate_zh,
            "predicate_en": rel.predicate_en or "",
            "materialization_mode": rel.materialization_mode or "source_backed",
            "direction": rel.direction or "forward",
        })

    return build_directed_graph(
        entities=entity_dicts,
        attributes=attribute_dicts,
        relationships=relationship_dicts,
    )


def _build_logical_support_path(
    graph: "OntologyDirectedGraph",
    evidence_path: list[Any],
) -> dict[str, Any]:
    """从 evidence_path 构建确定性的结构化支撑路径。

    这是确定性层（Layer 1）的产物：由代码计算依据引用了哪些实体、关系、
    属性，校验它们是否连通/方向正确/属性归属正确，并在多个 object 实体之间
    计算有向路径闭包。LLM 层（Layer 2）只负责在此基础上做语义选择与解释，
    不能凭空断言路径。
    """
    verification = graph.verify_evidence_path(evidence_path)

    entity_nodes: list[str] = []
    relation_nodes: list[dict[str, Any]] = []
    attribute_nodes: list[dict[str, Any]] = []
    for evidence in evidence_path:
        if not isinstance(evidence, Mapping):
            continue
        kind = str(evidence.get("type") or "").strip().lower()
        entity_key = graph.resolve_entity(evidence.get("entity"))
        if kind == "object" and entity_key:
            entity_nodes.append(entity_key)
        elif kind == "attribute":
            attribute_nodes.append({
                "entity": entity_key,
                "attribute": str(evidence.get("attribute") or "").strip(),
                "status": str(evidence.get("status") or "present").strip(),
            })
        elif kind == "relationship":
            relation = str(evidence.get("relation") or "").strip()
            edge = graph.edge_by_relation(relation)
            if edge is not None:
                relation_nodes.append({
                    "relation": relation,
                    "source": edge.source,
                    "target": edge.target,
                    "predicate_zh": edge.predicate_zh,
                    "materialization_mode": edge.materialization_mode,
                    "direction": edge.direction,
                    "status": str(evidence.get("status") or "present").strip(),
                })

    # 合并 verification.entity_nodes（含关系端点）与显式 object 节点，去重保序。
    ordered_entities: list[str] = []
    for node in verification.entity_nodes:
        if node not in ordered_entities:
            ordered_entities.append(node)
    for node in entity_nodes:
        if node not in ordered_entities:
            ordered_entities.append(node)

    # 在显式 object 节点之间计算有向路径闭包（确定性）。
    pairwise_paths: list[dict[str, Any]] = []
    for i, source in enumerate(entity_nodes):
        for target in entity_nodes[i + 1:]:
            if source == target:
                continue
            for path in graph.find_paths(source, target, max_depth=5, max_paths=3):
                pairwise_paths.append(path.to_payload())
            for path in graph.find_paths(target, source, max_depth=5, max_paths=3):
                pairwise_paths.append(path.to_payload())

    return {
        "entities": ordered_entities,
        "relationships": relation_nodes,
        "attributes": attribute_nodes,
        "graph_verification": verification.to_payload(),
        "candidate_paths": pairwise_paths,
    }


def _fact_evidence_target(evidence: Mapping[str, Any]) -> tuple[str, str] | None:
    entity = str(evidence.get("entity") or "").strip()
    attribute = str(evidence.get("attribute") or "").strip()
    relation = str(evidence.get("relation") or "").strip()
    if attribute:
        target_type = "attribute"
        target_key = f"{entity}.{attribute}" if entity else attribute
    elif relation:
        target_type = "relation"
        target_key = relation
    elif entity:
        target_type = "object"
        target_key = entity
    else:
        return None
    target_type = target_type.casefold()
    target_key = target_key.casefold()
    return (target_type, target_key) if target_type and target_key else None


def _fact_exists(keys: dict[str, set[str]], target_type: str, target_key: str) -> bool:
    candidates = keys.get(target_type) or set()
    if target_key in candidates:
        return True
    if target_type == "attribute":
        return any(item.rsplit(".", 1)[-1] == target_key for item in candidates)
    return False


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _as_string_list(value: Any) -> list[str]:
    result: list[str] = []
    for item in _as_list(value):
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def _normalize_question_priority(value: Any, *, fallback: str = "core") -> str:
    normalized = str(value or fallback).strip().lower()
    aliases = {
        "核心": "core",
        "高": "high",
        "中": "medium",
        "低": "low",
        "重点": "core",
    }
    normalized = aliases.get(normalized, normalized)
    return normalized if normalized in {"core", "high", "medium", "low"} else fallback


def _question_priority_order(column: Any) -> Any:
    return case(
        (column == "core", 0),
        (column == "high", 1),
        (column == "medium", 2),
        (column == "low", 3),
        else_=2,
    )


def _normalize_business_question_item(raw: Any) -> Dict[str, Any] | None:
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or raw.get("question_title") or "").strip()
    question_text = str(raw.get("question_text") or raw.get("text") or raw.get("question") or title).strip()
    if not title:
        title = question_text[:80]
    if not title or not question_text:
        return None
    evidence_refs = _as_string_list(
        raw.get("evidence_refs")
        or raw.get("source_refs")
        or raw.get("evidence_path")
        or raw.get("sources")
    )
    return {
        "question_id": str(raw.get("question_id") or raw.get("questionId") or "").strip() or None,
        "title": title[:255],
        "question_text": question_text,
        "question_type": str(raw.get("question_type") or "analysis").strip() or "analysis",
        "complexity_level": str(raw.get("complexity_level") or "simple").strip() or "simple",
        "scenario_type": str(raw.get("scenario_type") or raw.get("scenario") or "运营").strip() or "运营",
        "priority": _normalize_question_priority(raw.get("priority")),
        "confidence_score": raw.get("confidence_score") if isinstance(raw.get("confidence_score"), (int, float)) else None,
        "evidence_summary": str(raw.get("evidence_summary") or "；".join(evidence_refs[:5]) or "").strip() or None,
        "expected_entities": _as_string_list(raw.get("expected_entities") or raw.get("entities")),
        "expected_relations": _as_string_list(raw.get("expected_relations") or raw.get("relations")),
        "expected_attributes": _as_string_list(raw.get("expected_attributes") or raw.get("attributes")),
        "expected_datasources": _as_string_list(raw.get("expected_datasources") or raw.get("datasources")),
        "expected_answer_shape": raw.get("expected_answer_shape") if isinstance(raw.get("expected_answer_shape"), dict) else {},
        "notes": str(raw.get("notes") or raw.get("reason") or "").strip() or None,
        "evidence_refs": evidence_refs,
    }


def _normalize_business_question_items(value: Any) -> list[Dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    if isinstance(value, dict):
        value = value.get("questions") or value.get("items") or value.get("business_questions") or []
    items: list[Dict[str, Any]] = []
    seen: set[str] = set()
    for raw in _as_list(value):
        item = _normalize_business_question_item(raw)
        if not item:
            continue
        dedupe_key = f"{item['title'].casefold()}::{item['question_text'].casefold()}"
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        items.append(item)
    return items


async def _resolve_or_create_question_set(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int | None,
    question_set_ref: str = "",
    question_set_name: str = "",
    inferred_question_set_id: int | None = None,
) -> Any:
    from app.models.business_question import BusinessQuestionSet
    from services.business_question_service import SET_ID_PREFIX, _new_id

    if question_set_ref:
        result = await db.execute(
            select(BusinessQuestionSet).where(
                BusinessQuestionSet.project_id == project_id,
                BusinessQuestionSet.question_set_id == question_set_ref,
            )
        )
        existing = result.scalar_one_or_none()
        if existing:
            return existing
        raise ValueError(f"question_set_ref 不属于当前项目：{question_set_ref}")

    if inferred_question_set_id is not None:
        result = await db.execute(
            select(BusinessQuestionSet).where(
                BusinessQuestionSet.project_id == project_id,
                BusinessQuestionSet.id == inferred_question_set_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing:
            return existing
        raise ValueError("显式 question_id 引用的问题集不属于当前项目")

    name = question_set_name or "AI 提取业务问题集"
    result = await db.execute(
        select(BusinessQuestionSet)
        .where(
            BusinessQuestionSet.project_id == project_id,
            BusinessQuestionSet.name == name,
            BusinessQuestionSet.scope_type == "confirmed",
        )
        .order_by(BusinessQuestionSet.created_at.desc(), BusinessQuestionSet.id.desc())
        .limit(1)
    )
    existing = result.scalar_one_or_none()
    if existing:
        return existing

    row = BusinessQuestionSet(
        question_set_id=_new_id(SET_ID_PREFIX),
        project_id=project_id,
        name=name,
        scope_type="confirmed",
        target_module="ontology_modeling",
        status="active",
        created_by=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def _save_agent_business_questions(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int | None,
    question_set_name: str,
    items: list[Dict[str, Any]],
    question_set_ref: str = "",
    replace_question_set: bool = False,
) -> Dict[str, Any]:
    from app.models.business_question import BusinessQuestion, BusinessQuestionEvidence
    from services.business_question_service import EVIDENCE_ID_PREFIX, QUESTION_ID_PREFIX, _new_id

    explicit_question_ids = list(dict.fromkeys(
        str(item.get("question_id") or "").strip()
        for item in items
        if str(item.get("question_id") or "").strip()
    ))
    inferred_question_set_id: int | None = None
    if explicit_question_ids:
        rows = (
            await db.execute(
                select(BusinessQuestion.question_id, BusinessQuestion.question_set_id).where(
                    BusinessQuestion.project_id == project_id,
                    BusinessQuestion.question_id.in_(explicit_question_ids),
                )
            )
        ).all()
        found_ids = {str(question_id) for question_id, _question_set_id in rows}
        missing_ids = [
            question_id for question_id in explicit_question_ids
            if question_id not in found_ids
        ]
        if missing_ids:
            raise ValueError(
                "question_id 不属于当前项目：" + ", ".join(missing_ids)
            )
        question_set_ids = {
            int(question_set_id)
            for _question_id, question_set_id in rows
            if question_set_id is not None
        }
        if len(question_set_ids) != 1:
            raise ValueError("显式 question_id 分属于多个问题集，不能推断替换范围")
        if not question_set_ref:
            inferred_question_set_id = next(iter(question_set_ids))

    question_set = await _resolve_or_create_question_set(
        db,
        project_id=project_id,
        user_id=user_id,
        question_set_ref=question_set_ref,
        question_set_name=question_set_name,
        inferred_question_set_id=inferred_question_set_id,
    )
    created_count = 0
    updated_count = 0
    saved_items: list[Dict[str, Any]] = []
    touched_question_db_ids: set[int] = set()

    for item in items:
        normalized_text = item["question_text"].casefold()
        normalized_title = item["title"].casefold()
        question = None
        explicit_question_id = str(item.get("question_id") or "").strip()
        if explicit_question_id:
            result = await db.execute(
                select(BusinessQuestion).where(
                    BusinessQuestion.project_id == project_id,
                    BusinessQuestion.question_id == explicit_question_id,
                )
            )
            question = result.scalar_one_or_none()
            if question is None:
                raise ValueError(f"question_id 不属于当前项目：{explicit_question_id}")
        if question is None:
            result = await db.execute(
                select(BusinessQuestion)
                .where(
                    BusinessQuestion.project_id == project_id,
                    func.lower(BusinessQuestion.question_text) == normalized_text,
                )
                .limit(1)
            )
            question = result.scalar_one_or_none()
        if question is None:
            result = await db.execute(
                select(BusinessQuestion)
                .where(
                    BusinessQuestion.project_id == project_id,
                    func.lower(BusinessQuestion.title) == normalized_title,
                )
                .limit(1)
            )
            question = result.scalar_one_or_none()

        if question is None:
            question = BusinessQuestion(
                question_id=_new_id(QUESTION_ID_PREFIX),
                project_id=project_id,
                question_set_id=question_set.id,
                title=item["title"],
                question_text=item["question_text"],
                question_type=item["question_type"],
                complexity_level=item["complexity_level"],
                scenario_type=item["scenario_type"],
                priority=item["priority"],
                status="confirmed",
                origin="ai_generated",
                confidence_score=item.get("confidence_score"),
                evidence_summary=item.get("evidence_summary"),
                expected_answer_shape=item.get("expected_answer_shape") or {},
                expected_entities=item.get("expected_entities") or [],
                expected_relations=item.get("expected_relations") or [],
                expected_attributes=item.get("expected_attributes") or [],
                expected_datasources=item.get("expected_datasources") or [],
                notes=item.get("notes"),
                created_by=user_id,
            )
            db.add(question)
            await db.flush()
            created_count += 1
        else:
            question.question_set_id = question_set.id
            question.title = item["title"]
            question.question_text = item["question_text"]
            question.question_type = item["question_type"]
            question.complexity_level = item["complexity_level"]
            question.scenario_type = item["scenario_type"]
            question.priority = item["priority"]
            question.status = "confirmed"
            question.origin = "mixed_edited" if question.origin != "ai_generated" else "ai_generated"
            question.confidence_score = item.get("confidence_score")
            question.evidence_summary = item.get("evidence_summary")
            question.expected_answer_shape = item.get("expected_answer_shape") or {}
            question.expected_entities = item.get("expected_entities") or []
            question.expected_relations = item.get("expected_relations") or []
            question.expected_attributes = item.get("expected_attributes") or []
            question.expected_datasources = item.get("expected_datasources") or []
            question.notes = item.get("notes")
            updated_count += 1

        if question.id is not None:
            touched_question_db_ids.add(int(question.id))

        for ref in item.get("evidence_refs") or []:
            db.add(
                BusinessQuestionEvidence(
                    evidence_id=_new_id(EVIDENCE_ID_PREFIX),
                    question_id=question.id,
                    source_type="agent_evidence_ref",
                    source_id=str(ref)[:100],
                    note=str(ref),
                    confidence_score=item.get("confidence_score"),
                )
            )

        saved_items.append(
            {
                "question_id": question.question_id,
                "title": question.title,
                "question_text": question.question_text,
                "priority": question.priority,
                "expected_entities": question.expected_entities or [],
                "expected_relations": question.expected_relations or [],
                "expected_attributes": question.expected_attributes or [],
                "evidence_summary": question.evidence_summary,
            }
        )

    await db.flush()
    removed_count = 0
    if replace_question_set:
        stale_query = select(BusinessQuestion.id).where(
            BusinessQuestion.project_id == project_id,
            BusinessQuestion.question_set_id == question_set.id,
        )
        stale_ids = [
            int(question_id)
            for question_id in (await db.execute(stale_query)).scalars().all()
            if int(question_id) not in touched_question_db_ids
        ]
        if stale_ids:
            await db.execute(
                delete(BusinessQuestion).where(BusinessQuestion.id.in_(stale_ids))
            )
            removed_count = len(stale_ids)
    return {
        "question_set_ref": question_set.question_set_id,
        "question_set_id": question_set.id,
        "created_count": created_count,
        "updated_count": updated_count,
        "removed_count": removed_count,
        "question_ids": [item["question_id"] for item in saved_items],
        "items": saved_items,
    }


def _parse_validation_items(value: Any) -> list[Dict[str, Any]]:
    if hasattr(value, "model_dump"):
        try:
            value = value.model_dump()
        except Exception:
            pass
    if hasattr(value, "dict") and not isinstance(value, dict):
        try:
            value = value.dict()
        except Exception:
            pass
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    if not isinstance(value, list):
        return []
    normalized: list[Dict[str, Any]] = []
    for item in value:
        if hasattr(item, "model_dump"):
            try:
                item = item.model_dump()
            except Exception:
                pass
        if hasattr(item, "dict") and not isinstance(item, dict):
            try:
                item = item.dict()
            except Exception:
                pass
        if not isinstance(item, dict):
            continue
        copied = dict(item)
        if not copied.get("question_id"):
            copied["question_id"] = (
                copied.get("questionId")
                or copied.get("business_question_id")
                or copied.get("question_ref")
            )
        score = copied.get("answerability_score")
        if isinstance(score, (int, float)) and 0 < float(score) <= 1:
            copied["answerability_score"] = round(float(score) * 100, 1)
        coverage = copied.get("coverage_score")
        if isinstance(coverage, (int, float)) and 0 < float(coverage) <= 1:
            copied["coverage_score"] = round(float(coverage) * 100, 1)
        normalized.append(copied)
    return normalized


async def _update_modeling_report_question_support(
    db: AsyncSession,
    *,
    ontology: Any,
    summary: Dict[str, Any],
    items: list[Dict[str, Any]],
) -> None:
    from app.models import OntologyModelingReport

    report = {
        "report_scope": "question_validation_update",
        "report_type": "question_validation_update",
    }
    report["question_support"] = build_question_support(summary, items)
    validation_summary = report.get("validation_summary") if isinstance(report.get("validation_summary"), dict) else {}
    validation_summary["question_coverage"] = report["question_support"]["coverage_text"]
    report["validation_summary"] = validation_summary
    row = OntologyModelingReport(
        project_id=ontology.project_id,
        ontology_id=ontology.id,
        report_type="question_validation_update",
        summary=report["question_support"]["coverage_text"],
        report_payload=report,
    )
    db.add(row)
    await db.commit()


async def adapter_search_question_support_paths(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """确定性查询业务问题涉及实体之间的有向支撑路径。

    这是 OAG 确定性层的只读入口：由代码执行 BFS 路径闭包，供 Harness Agent
    在验证业务问题可回答性时获取正确的 source -> target 方向链，消除凭
    记忆/语义猜测路径导致的验证结果漂移。
    """
    del session_id
    from app.models import OntologyModel

    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "missing_params", False

    source_entity = str(payload.get("source_entity") or "").strip()
    target_entity = str(payload.get("target_entity") or "").strip()
    if not source_entity or not target_entity:
        return {
            "success": False,
            "error": "缺少 source_entity 或 target_entity。",
            "required_fields": ["source_entity", "target_entity"],
        }, "missing_params", False

    ontology_version_id = payload.get("ontology_version_id")
    if not ontology_version_id:
        result = await db.execute(
            select(OntologyModel)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.updated_at.desc())
            .limit(1)
        )
        model = result.scalars().first()
        ontology_version_id = model.id if model else None
    if not ontology_version_id:
        return {"success": False, "error": "当前项目无本体模型"}, "not_found", False

    ontology = (
        await db.execute(
            select(OntologyModel).where(
                OntologyModel.id == int(ontology_version_id),
                OntologyModel.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if ontology is None:
        return {"error": "本体版本不存在或不属于当前项目"}, "not_found", False

    graph = await _load_ontology_directed_graph(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_version_id),
    )
    source_key = graph.resolve_entity(source_entity)
    target_key = graph.resolve_entity(target_entity)
    if source_key is None:
        return {
            "success": False,
            "error": f"起点对象不存在于当前本体：{source_entity}",
            "source_entity": source_entity,
        }, "not_found", False
    if target_key is None:
        return {
            "success": False,
            "error": f"终点对象不存在于当前本体：{target_entity}",
            "target_entity": target_entity,
        }, "not_found", False

    max_depth = max(1, min(int(payload.get("max_depth") or 4), 6))
    max_paths = max(1, min(int(payload.get("max_paths") or 10), 20))
    paths = graph.find_paths(
        source_key,
        target_key,
        max_depth=max_depth,
        max_paths=max_paths,
    )

    # 弱连通分量：让 Agent 判断 source 与 target 是否同域可达，以及补桥接关系。
    component_entities: list[str] = []
    for component in graph.weak_components():
        if source_key in component or target_key in component:
            component_entities.extend(component)
    component_entities = sorted(set(component_entities))

    return {
        "success": True,
        "project_id": int(project_id),
        "ontology_id": int(ontology_version_id),
        "source": source_key,
        "target": target_key,
        "source_entity": source_entity,
        "target_entity": target_entity,
        "max_depth": max_depth,
        "paths": [path.to_payload() for path in paths],
        "path_count": len(paths),
        "connected": len(paths) > 0,
        "component_entities": component_entities,
        "summary": (
            f"{source_key} -> {target_key} 在 {max_depth} 跳内找到 {len(paths)} 条有向支撑路径。"
            if paths
            else f"{source_key} -> {target_key} 在 {max_depth} 跳内没有找到有向支撑路径，可能缺少桥接关系。"
        ),
    }, "completed", True


async def adapter_list_business_questions(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """读取当前项目已保存业务问题，供 Harness Agent 做语义判断。"""
    del session_id
    from app.models.business_question import BusinessQuestion, BusinessQuestionSet

    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return {"success": False, "error": "缺少 project_id，无法读取业务问题。"}, "missing_params", False

    query = (
        select(BusinessQuestion, BusinessQuestionSet.question_set_id, BusinessQuestionSet.name)
        .join(BusinessQuestionSet, BusinessQuestion.question_set_id == BusinessQuestionSet.id)
        .where(BusinessQuestion.project_id == int(project_id))
    )
    if payload.get("question_set_id"):
        query = query.where(BusinessQuestion.question_set_id == int(payload["question_set_id"]))
    if payload.get("question_set_ref"):
        query = query.where(BusinessQuestionSet.question_set_id == str(payload["question_set_ref"]))
    target_question_ids = payload.get("target_question_ids") or []
    if target_question_ids:
        query = query.where(BusinessQuestion.question_id.in_([str(item) for item in target_question_ids]))
    offset = max(0, int(payload.get("offset") or 0))
    limit = max(1, min(int(payload.get("limit") or 50), 200))
    count_query = select(func.count()).select_from(query.order_by(None).subquery())
    total_count = int((await db.execute(count_query)).scalar_one() or 0)
    query = query.order_by(
        _question_priority_order(BusinessQuestion.priority),
        BusinessQuestion.updated_at.desc(),
        BusinessQuestion.id.desc(),
    ).offset(offset).limit(limit)
    rows = (await db.execute(query)).all()
    questions = []
    for question, question_set_ref, question_set_name in rows:
        questions.append(
            {
                "question_id": question.question_id,
                "title": question.title,
                "question_text": question.question_text,
                "scenario_type": question.scenario_type,
                "complexity_level": question.complexity_level,
                "priority": question.priority,
                "expected_answer_shape": question.expected_answer_shape or {},
                "expected_entities": question.expected_entities or [],
                "expected_relations": question.expected_relations or [],
                "expected_attributes": question.expected_attributes or [],
                "evidence_summary": question.evidence_summary,
                "question_set_ref": question_set_ref,
                "question_set_name": question_set_name,
            }
        )
    return {
        "success": True,
        "project_id": int(project_id),
        "question_count": len(questions),
        "total_count": total_count,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(questions) < total_count,
        "next_offset": (
            offset + len(questions)
            if offset + len(questions) < total_count
            else None
        ),
        "questions": questions,
        "summary": f"已读取 {len(questions)} 个业务问题，共 {total_count} 个。",
    }, "completed", True


async def adapter_save_business_questions(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """保存 Harness Agent 已从依据中抽取出的业务问题。"""
    del session_id
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return {"success": False, "error": "缺少 project_id，无法保存业务问题。"}, "missing_params", False
    from app.models.business_question import BusinessQuestion

    delete_question_ids = list(dict.fromkeys(
        str(question_id or "").strip()
        for question_id in (payload.get("delete_question_ids") or [])
        if str(question_id or "").strip()
    ))
    question_set_ref = str(payload.get("question_set_ref") or "").strip()
    replace_question_set = bool(payload.get("replace_question_set"))
    raw_questions = (
        payload.get("questions")
        if "questions" in payload
        else payload.get("items")
        if "items" in payload
        else payload.get("business_questions")
    )
    items = _normalize_business_question_items(
        raw_questions
    )
    saved_question_ids = {
        str(item.get("question_id") or "").strip()
        for item in items
        if str(item.get("question_id") or "").strip()
    }
    overlapping_ids = [
        question_id for question_id in delete_question_ids
        if question_id in saved_question_ids
    ]
    if overlapping_ids:
        return {
            "success": False,
            "error": "同一业务问题不能在一次调用中同时更新和删除：" + ", ".join(overlapping_ids),
        }, "invalid_arguments", False

    if delete_question_ids:
        delete_rows = (
            await db.execute(
                select(BusinessQuestion).where(
                    BusinessQuestion.project_id == int(project_id),
                    BusinessQuestion.question_id.in_(delete_question_ids),
                )
            )
        ).scalars().all()
        found_delete_ids = {str(question.question_id) for question in delete_rows}
        invalid_delete_ids = [
            question_id for question_id in delete_question_ids
            if question_id not in found_delete_ids
        ]
        if invalid_delete_ids:
            return {
                "success": False,
                "error": "delete_question_ids 不属于当前项目：" + ", ".join(invalid_delete_ids),
            }, "invalid_arguments", False
    if (
        replace_question_set
        and question_set_ref
        and isinstance(raw_questions, list)
        and not raw_questions
        and not delete_question_ids
    ):
        from app.models.business_question import BusinessQuestionSet

        question_set = (
            await db.execute(
                select(BusinessQuestionSet).where(
                    BusinessQuestionSet.project_id == int(project_id),
                    BusinessQuestionSet.question_set_id == question_set_ref,
                )
            )
        ).scalar_one_or_none()
        if question_set is None:
            return {
                "success": False,
                "error": f"question_set_ref 不属于当前项目：{question_set_ref}",
            }, "invalid_arguments", False
        await db.delete(question_set)
        await db.flush()
        return {
            "success": True,
            "project_id": int(project_id),
            "question_count": 0,
            "created_count": 0,
            "updated_count": 0,
            "removed_count": 0,
            "deleted_question_set_ref": question_set_ref,
            "question_ids": [],
            "questions": [],
            "summary": "已删除指定业务问题集。",
            "business_refresh_events": ["business_questions_updated", "refresh_ontology"],
        }, "completed", True
    if not items and not delete_question_ids:
        return {
            "success": False,
            "error": "未提供有效业务问题或待删除问题编号。",
            "required_fields": ["questions[].question_text 或 delete_question_ids[]"],
        }, "invalid_arguments", False

    result = {
        "created_count": 0,
        "updated_count": 0,
        "removed_count": 0,
        "question_ids": [],
        "items": [],
    }
    if items:
        result = await _save_agent_business_questions(
            db,
            project_id=int(project_id),
            user_id=payload.get("user_id") or payload.get("current_user_id") or getattr(conversation, "user_id", None),
            question_set_ref=question_set_ref,
            question_set_name=str(payload.get("question_set_name") or "AI 提取业务问题集").strip(),
            items=items,
            replace_question_set=replace_question_set,
        )
    if delete_question_ids:
        await db.execute(
            delete(BusinessQuestion).where(
                BusinessQuestion.project_id == int(project_id),
                BusinessQuestion.question_id.in_(delete_question_ids),
            )
        )
    await db.flush()
    readback, _readback_status, _readback_success = await adapter_list_business_questions(
        db,
        payload={"project_id": int(project_id), "limit": 200},
        conversation=conversation,
    )
    question_count = len(result.get("question_ids") or [])
    remaining_questions = readback.get("questions") or []
    return {
        "success": True,
        "project_id": int(project_id),
        "question_count": question_count,
        "created_count": result.get("created_count", 0),
        "updated_count": result.get("updated_count", 0),
        "removed_count": result.get("removed_count", 0),
        "deleted_count": len(delete_question_ids),
        "deleted_question_ids": delete_question_ids,
        "question_set_ref": result.get("question_set_ref"),
        "question_set_id": result.get("question_set_id"),
        "question_ids": result.get("question_ids") or [],
        "questions": result.get("items") or [],
        "remaining_question_count": len(remaining_questions),
        "remaining_question_ids": [item.get("question_id") for item in remaining_questions],
        "remaining_questions": remaining_questions,
        "summary": f"已保存 {question_count} 个业务问题，删除 {len(delete_question_ids)} 个业务问题。",
        "business_refresh_events": ["business_questions_updated", "refresh_ontology"],
    }, "completed", True


async def adapter_validate_ontology_against_questions(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """验证当前本体模型是否能覆盖业务问题集。"""
    del session_id
    from app.models import OntologyModel
    from app.models.business_question import BusinessQuestion, BusinessQuestionSet, OntologyQuestionValidation
    from app.schemas.business_question import ValidationResultItemDTO
    from services.business_question_service import (
        VALIDATION_ID_PREFIX,
        _new_id,
        _question_reference_from_evidence,
        _sync_question_references_from_validation_results,
    )

    project_id = payload.get("project_id")
    if not project_id:
        return {"error": "缺少 project_id"}, "error", False

    # 2026-10-24：兼容 `write_ontology` 的 `ontology_id` 命名（验证记录必须落在读写两侧同一个
    # 本体行上，否则列表/门禁按 current ontology 读不到这批验证结果）。
    ontology_version_id = payload.get("ontology_version_id") or payload.get("ontology_id")
    if not ontology_version_id:
        result = await db.execute(
            select(OntologyModel)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.updated_at.desc())
            .limit(1)
        )
        model = result.scalars().first()
        ontology_version_id = model.id if model else None
    if not ontology_version_id:
        return {"error": "当前项目无本体模型"}, "not_found", False

    try:
        ontology = (
            await db.execute(
                select(OntologyModel).where(
                    OntologyModel.id == int(ontology_version_id),
                    OntologyModel.project_id == int(project_id),
                )
            )
        ).scalar_one_or_none()
        if ontology is None:
            return {"error": "本体版本不存在或不属于当前项目"}, "not_found", False
        ontology_fact_keys = await _load_ontology_fact_keys(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_version_id),
            model_json=ontology.model_json,
        )
        ontology_graph = await _load_ontology_directed_graph(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_version_id),
        )
        provided_items_raw = _parse_validation_items(
            payload.get("validation_items") or payload.get("items") or []
        )
        provided_question_ids = [
            str(item.get("question_id"))
            for item in provided_items_raw
            if isinstance(item, dict) and item.get("question_id")
        ]
        duplicate_question_ids = sorted(
            {
                question_id
                for question_id in provided_question_ids
                if provided_question_ids.count(question_id) > 1
            }
        )
        if duplicate_question_ids:
            return {
                "success": False,
                "code": "duplicate_validation_question_id",
                "error": "validation_items 包含重复的 question_id。",
                "duplicate_question_ids": duplicate_question_ids,
            }, "invalid_arguments", False

        explicit_target_ids = [
            str(value)
            for value in (payload.get("target_question_ids") or [])
            if str(value or "").strip()
        ]
        if len(set(explicit_target_ids)) != len(explicit_target_ids):
            return {
                "success": False,
                "code": "duplicate_target_question_id",
                "error": "target_question_ids 包含重复的 question_id。",
            }, "invalid_arguments", False
        requested_ids = explicit_target_ids or provided_question_ids
        if len(requested_ids) > 200:
            return {
                "success": False,
                "code": "question_validation_batch_too_large",
                "error": "单批最多验证 200 个业务问题，请分批提交。",
                "max_batch_size": 200,
                "requested_count": len(requested_ids),
            }, "invalid_arguments", False
        if explicit_target_ids:
            unexpected_item_ids = sorted(
                set(provided_question_ids) - set(explicit_target_ids)
            )
            if unexpected_item_ids:
                return {
                    "success": False,
                    "code": "validation_item_outside_target_scope",
                    "error": "validation_items 包含 target_question_ids 之外的问题。",
                    "unexpected_question_ids": unexpected_item_ids,
                }, "invalid_arguments", False

        scope_question_set_id: int | None = None
        if payload.get("question_set_id"):
            internal_set_result = await db.execute(
                select(BusinessQuestionSet.id).where(
                    BusinessQuestionSet.id == int(payload["question_set_id"]),
                    BusinessQuestionSet.project_id == int(project_id),
                )
            )
            scope_question_set_id = internal_set_result.scalar_one_or_none()
            if scope_question_set_id is None:
                return {
                    "success": False,
                    "code": "unknown_question_set_id",
                    "error": "question_set_id 不存在或不属于当前项目。",
                }, "invalid_arguments", False
        if payload.get("question_set_ref"):
            set_result = await db.execute(
                select(BusinessQuestionSet.id).where(
                    BusinessQuestionSet.project_id == int(project_id),
                    BusinessQuestionSet.question_set_id == str(payload["question_set_ref"]),
                )
            )
            question_set_id = set_result.scalar_one_or_none()
            if question_set_id is None:
                return {
                    "success": False,
                    "code": "unknown_question_set_ref",
                    "error": "question_set_ref 不存在或不属于当前项目。",
                }, "invalid_arguments", False
            if (
                scope_question_set_id is not None
                and int(scope_question_set_id) != int(question_set_id)
            ):
                return {
                    "success": False,
                    "code": "question_set_scope_mismatch",
                    "error": "question_set_id 与 question_set_ref 指向不同的问题集。",
                }, "invalid_arguments", False
            scope_question_set_id = int(question_set_id)

        scoped_question_query = select(BusinessQuestion).where(
            BusinessQuestion.project_id == int(project_id),
        )
        if scope_question_set_id is not None:
            scoped_question_query = scoped_question_query.where(
                BusinessQuestion.question_set_id == scope_question_set_id
            )
        total_question_count = int(
            (
                await db.execute(
                    select(func.count()).select_from(
                        scoped_question_query.order_by(None).subquery()
                    )
                )
            ).scalar_one()
            or 0
        )

        question_query = scoped_question_query
        if requested_ids:
            question_query = question_query.where(
                BusinessQuestion.question_id.in_(requested_ids)
            )
        question_query = question_query.order_by(
            _question_priority_order(BusinessQuestion.priority),
            BusinessQuestion.updated_at.desc(),
            BusinessQuestion.id.desc(),
        )
        if not requested_ids:
            limit = max(1, min(int(payload.get("limit", 30) or 30), 200))
            question_query = question_query.limit(limit)
        question_result = await db.execute(question_query)
        questions = list(question_result.scalars().all())
        question_by_ref = {q.question_id: q for q in questions}

        if questions and not provided_items_raw:
            return {
                "success": False,
                "error": (
                    "缺少 validation_items。请先读取业务问题和当前本体模型，"
                    "由 Harness Agent 逐条判断每个业务问题的可回答性，然后用 validation_items 提交结构化验证结果。"
                ),
                "required_fields": ["validation_items[].question_id", "validation_items[].validation_status", "validation_items[].answerability_score"],
                "available_question_count": len(questions),
                "available_questions": [
                    {
                        "question_id": question.question_id,
                        "title": question.title,
                        "question_text": question.question_text,
                        "priority": question.priority,
                    }
                    for question in questions[:20]
                ],
            }, "invalid_arguments", False
        provided_items = {
            str(item.get("question_id")): item
            for item in provided_items_raw
            if isinstance(item, dict) and item.get("question_id")
        }
        if questions and not provided_items:
            return {
                "success": False,
                "error": "validation_items 中没有有效的 question_id，无法持久化业务问题覆盖验证。",
                "required_fields": ["validation_items[].question_id", "validation_items[].validation_status", "validation_items[].answerability_score"],
                "available_question_count": len(questions),
            }, "invalid_arguments", False

        known_question_ids = set(question_by_ref)
        unknown_question_ids = sorted(set(requested_ids) - known_question_ids)
        validation_issues: list[Dict[str, Any]] = []
        if unknown_question_ids:
            validation_issues.extend(
                {
                    "code": "unknown_question_id",
                    "severity": "error",
                    "question_id": question_id,
                    "message": "validation_items 引用了当前项目或当前问题集不存在的 question_id。",
                }
                for question_id in unknown_question_ids
            )
        for item in provided_items.values():
            validation_status = str(item.get("validation_status") or "").strip().lower()
            evidence_path = item.get("evidence_path") or []
            if validation_status == "answerable" and not evidence_path:
                validation_issues.append({
                    "code": "answerable_without_evidence_path",
                    "severity": "error",
                    "question_id": item.get("question_id"),
                    "message": "业务问题标记为可回答时必须提供 evidence_path，不能无依据通过。",
                    "required_fields": ["validation_items[].evidence_path"],
                })
            invalid_evidence_indexes = [
                index
                for index, evidence in enumerate(evidence_path)
                if not _question_reference_from_evidence(evidence)
            ]
            if invalid_evidence_indexes:
                validation_issues.append({
                    "code": "invalid_evidence_path",
                    "severity": "error",
                    "question_id": item.get("question_id"),
                    "message": (
                        "业务问题依据路径必须明确引用对象、属性或关系，"
                        "不能保存无法落到本体事实的自由格式节点。"
                    ),
                    "invalid_indexes": invalid_evidence_indexes,
                    "required_fields": [
                        "evidence_path[].entity",
                        "evidence_path[].attribute",
                        "evidence_path[].relation",
                    ],
                })
            missing_evidence_indexes = [
                index
                for index, evidence in enumerate(evidence_path)
                if isinstance(evidence, Mapping)
                and str(evidence.get("status") or "").strip().lower() == "missing"
            ]
            if validation_status == "answerable" and missing_evidence_indexes:
                validation_issues.append({
                    "code": "answerable_with_missing_evidence",
                    "severity": "error",
                    "question_id": item.get("question_id"),
                    "message": "业务问题标记为可回答时，evidence_path 不能包含标记为 missing 的本体事实。",
                    "invalid_indexes": missing_evidence_indexes,
                })

            # expected_* is a business requirement and may use display names or
            # natural-language relations; evidence_path is the canonical ontology
            # reference used for deterministic fact validation.
            for index, evidence in enumerate(evidence_path):
                if not isinstance(evidence, Mapping):
                    continue
                target = _fact_evidence_target(evidence)
                if target is None:
                    continue
                target_type, target_key = target
                if not _fact_exists(ontology_fact_keys, target_type, target_key):
                    validation_issues.append({
                        "code": "evidence_path_target_not_found",
                        "severity": "error",
                        "question_id": item.get("question_id"),
                        "evidence_index": index,
                        "target_type": target_type,
                        "target_key": target_key,
                        "message": "evidence_path 引用的对象、属性或关系不存在于当前本体版本。",
                    })

            # 确定性图路径校验：属性归属、关系链连通性、方向/环。这些
            # 由代码判定，不依赖 Agent 语义判断，确保同一本体同一输入产出
            # 同一结论，消除不同轮次/不同本体下验证结果漂移。
            graph_verification = ontology_graph.verify_evidence_path(evidence_path)
            for attribute_error in graph_verification.attribute_errors:
                validation_issues.append({
                    "code": "evidence_path_attribute_mismatch",
                    "severity": "error",
                    "question_id": item.get("question_id"),
                    "message": attribute_error,
                    "graph_verification": graph_verification.to_payload(),
                })
            if validation_status == "answerable":
                if not graph_verification.is_connected:
                    validation_issues.append({
                        "code": "evidence_path_disconnected",
                        "severity": "error",
                        "question_id": item.get("question_id"),
                        "message": (
                            "标记为可回答时，evidence_path 中的关系必须构成连通的支撑链；"
                            "当前存在彼此不衔接的孤立关系。"
                        ),
                        "orphan_relationships": graph_verification.orphan_relationships,
                        "components": graph_verification.components,
                        "graph_verification": graph_verification.to_payload(),
                    })
                if not graph_verification.is_directed or not graph_verification.is_acyclic:
                    validation_issues.append({
                        "code": "evidence_path_direction_conflict",
                        "severity": "error",
                        "question_id": item.get("question_id"),
                        "message": (
                            "标记为可回答时，evidence_path 中的关系不能构成方向冲突的环；"
                            "请沿 source -> target 方向组织支撑路径。"
                        ),
                        "direction_errors": graph_verification.direction_errors,
                        "graph_verification": graph_verification.to_payload(),
                    })
        if validation_issues:
            return {
                "success": False,
                "error": "业务问题验证存在无依据通过项，未写入验证结果。",
                "validation_issues": validation_issues,
            }, "validation_failed", False

        batch_question_db_ids = [question.id for question in questions]
        if batch_question_db_ids:
            await db.execute(
                delete(OntologyQuestionValidation).where(
                    OntologyQuestionValidation.project_id == int(project_id),
                    OntologyQuestionValidation.ontology_version_id
                    == int(ontology_version_id),
                    OntologyQuestionValidation.question_id.in_(
                        batch_question_db_ids
                    ),
                )
            )
        items = []
        validation_dtos: list[ValidationResultItemDTO] = []
        stats = {"total": 0, "answerable": 0, "partially_answerable": 0, "not_answerable": 0, "ambiguous": 0}
        total_score = 0.0
        for question in questions:
            raw = provided_items.get(question.question_id) or {}
            dto = ValidationResultItemDTO(
                question_id=question.question_id,
                question_title=raw.get("question_title") or question.title,
                validation_status=raw.get("validation_status") or "ambiguous",
                answerability_score=float(raw.get("answerability_score") or 0),
                coverage_score=float(raw.get("coverage_score") or raw.get("answerability_score") or 0),
                missing_entities=raw.get("missing_entities") or [],
                missing_relations=raw.get("missing_relations") or [],
                missing_attributes=raw.get("missing_attributes") or [],
                ambiguity_notes=raw.get("ambiguity_notes") or (
                    None if raw else "Agent 未提供该业务问题的结构化验证判断，未判定为通过。"
                ),
                evidence_path=raw.get("evidence_path") or [],
                suggested_repairs=raw.get("suggested_repairs") or [],
            )
            validation_id = _new_id(VALIDATION_ID_PREFIX)
            db.add(OntologyQuestionValidation(
                validation_id=validation_id,
                project_id=int(project_id),
                ontology_version_id=int(ontology_version_id),
                question_set_id=question.question_set_id,
                question_id=question.id,
                validation_status=dto.validation_status,
                answerability_score=dto.answerability_score,
                coverage_score=dto.coverage_score,
                missing_entities=dto.missing_entities,
                missing_relations=dto.missing_relations,
                missing_attributes=dto.missing_attributes,
                ambiguity_notes=dto.ambiguity_notes,
                evidence_path=dto.evidence_path,
                suggested_repairs=dto.suggested_repairs,
                validated_by="harness_agent",
            ))
            item = dto.model_dump()
            item["validation_id"] = validation_id
            item["logical_support_path"] = _build_logical_support_path(
                ontology_graph,
                dto.evidence_path or [],
            )
            items.append(item)
            validation_dtos.append(dto)
            stats["total"] += 1
            stats[dto.validation_status] = stats.get(dto.validation_status, 0) + 1
            total_score += dto.answerability_score
        stats["average_score"] = round(total_score / max(stats["total"], 1), 1)
        stats["provided_item_count"] = len(provided_items)
        await db.flush()

        if ontology is not None:
            # Keep the validation evidence path and the workbench reference
            # projection in the same Harness transaction.  A validation result
            # without a persisted support edge cannot be rendered or consumed
            # by later report/mapping turns.
            await _sync_question_references_from_validation_results(
                db,
                project_id=int(project_id),
                ontology_id=int(ontology_version_id),
                questions=questions,
                validation_items=validation_dtos,
                current_user_id=getattr(conversation, "owner_user_id", None),
            )
            await _update_modeling_report_question_support(
                db,
                ontology=ontology,
                summary=stats,
                items=items,
            )
        validated_count_query = (
            select(func.count(func.distinct(OntologyQuestionValidation.question_id)))
            .select_from(OntologyQuestionValidation)
            .join(
                BusinessQuestion,
                BusinessQuestion.id == OntologyQuestionValidation.question_id,
            )
            .where(
                OntologyQuestionValidation.project_id == int(project_id),
                OntologyQuestionValidation.ontology_version_id
                == int(ontology_version_id),
                BusinessQuestion.project_id == int(project_id),
            )
        )
        if scope_question_set_id is not None:
            validated_count_query = validated_count_query.where(
                BusinessQuestion.question_set_id == scope_question_set_id
            )
        validated_question_count = int(
            (await db.execute(validated_count_query)).scalar_one() or 0
        )
        remaining_question_count = max(
            total_question_count - validated_question_count,
            0,
        )
        full_scope_complete = (
            total_question_count > 0 and remaining_question_count == 0
        )
        batch_question_count = len(questions)
        progress_summary = (
            f"全部 {total_question_count} 个业务问题已完成验证。"
            if full_scope_complete
            else (
                f"本批已验证 {batch_question_count} 个业务问题；"
                f"累计 {validated_question_count}/{total_question_count}，"
                f"剩余 {remaining_question_count} 个。"
            )
        )
        stats["scope_text"] = progress_summary
        return {
            "ontology_id": int(ontology_version_id),
            "summary": stats,
            "items": items,
            "question_support": build_question_support(stats, items),
            "batch_question_count": batch_question_count,
            "validated_question_count": validated_question_count,
            "total_question_count": total_question_count,
            "remaining_question_count": remaining_question_count,
            "full_scope_complete": full_scope_complete,
            "progress_summary": progress_summary,
        }, "completed", True
    except Exception as exc:
        logger.error("validate_ontology_against_questions failed: %s", exc, exc_info=True)
        return {"error": str(exc)}, "failed", False
