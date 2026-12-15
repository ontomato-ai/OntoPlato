"""知识查询服务。"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    DataSource,
    KnowledgeChangeRecord,
    KnowledgeExtractionJob,
    KnowledgeEvidence,
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeSource,
    KnowledgeTerm,
    TableSchema,
)
from services.knowledge_adoption import load_adoption_index, status_fields

def _datetime_to_str(value):
    return value.isoformat() if value else None


async def _load_object_name_map(session: AsyncSession, object_ids: Iterable[Optional[int]]) -> Dict[int, str]:
    ids = sorted({int(item) for item in object_ids if item is not None})
    if not ids:
        return {}
    result = await session.execute(select(KnowledgeObject).where(KnowledgeObject.id.in_(ids)))
    return {item.id: (item.display_name or item.canonical_name) for item in result.scalars().all()}


def _evidence_fields(evidences: Optional[List[dict]] = None) -> dict:
    items = list(evidences or [])
    return {
        "evidence_count": len(items),
        "evidences": items,
    }


_LEGACY_EVIDENCE_REFERENCE_RE = re.compile(r"^(document|datasource|data_source):([^:]+):(.+)$", re.IGNORECASE)


def _parse_legacy_evidence_reference(value: Optional[str]) -> Optional[dict]:
    text = str(value or "").strip()
    match = _LEGACY_EVIDENCE_REFERENCE_RE.match(text)
    if not match:
        return None
    source_kind = "datasource" if match.group(1).lower() in {"datasource", "data_source"} else "document"
    source_token = match.group(2).strip()
    location = match.group(3).strip()
    result = {
        "source_kind": source_kind,
        "source_token": source_token,
        "location": location,
    }
    if source_token.isdigit():
        result["source_numeric_id"] = int(source_token)
    if source_kind == "document":
        chunk_match = re.fullmatch(r"chunk:(\d+)", location, re.IGNORECASE)
        if chunk_match:
            result["chunk_index"] = int(chunk_match.group(1))
        else:
            result["section"] = location
        return result

    endpoints = [item.strip() for item in location.split("->") if item.strip()]
    table_names: List[str] = []
    field_names: List[str] = []
    for endpoint in endpoints:
        table_name, separator, field_name = endpoint.partition(".")
        if table_name and table_name not in table_names:
            table_names.append(table_name)
        if separator and field_name:
            field_names.append(field_name)
    result["table_names"] = table_names
    result["field_names"] = field_names
    result["is_relation"] = len(endpoints) > 1
    return result


def _clean_document_heading(value: object) -> str:
    text = str(value or "").strip()
    return re.sub(r"^#{1,6}\s*", "", text).strip()


def _knowledge_source_chunk(source: KnowledgeSource, chunk_index: Optional[int]) -> dict:
    if chunk_index is None:
        return {}
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    chunks = metadata.get("chunks") if isinstance(metadata.get("chunks"), list) else []
    if chunk_index < 0 or chunk_index >= len(chunks) or not isinstance(chunks[chunk_index], dict):
        return {}
    chunk = chunks[chunk_index]
    return {
        "section": _clean_document_heading(chunk.get("summary")),
        "display_snippet": str(chunk.get("content") or chunk.get("summary") or "").strip()[:600],
    }


def _table_display_name(schema: Optional[TableSchema], table_name: str) -> str:
    if schema is None:
        return table_name
    for value in (schema.table_comment, schema.table_ref):
        text = str(value or "").strip()
        if text and text.lower() != str(table_name or "").lower():
            return text
    return table_name


def _column_display_name(schema: Optional[TableSchema], field_name: str) -> str:
    columns = schema.columns if schema is not None and isinstance(schema.columns, list) else []
    for column in columns:
        if not isinstance(column, dict) or str(column.get("name") or "") != field_name:
            continue
        return str(column.get("display_name") or column.get("comment") or field_name).strip()
    return field_name


def _build_legacy_evidence_context(
    legacy: Optional[dict],
    *,
    source_map: Dict[int, KnowledgeSource],
    datasource_map: Dict[int, DataSource],
    schema_map: Dict[tuple[int, str], TableSchema],
) -> dict:
    if not legacy:
        return {}
    source_kind = str(legacy.get("source_kind") or "")
    numeric_id = legacy.get("source_numeric_id")
    if source_kind == "document":
        source = source_map.get(int(numeric_id)) if numeric_id is not None else None
        source_name = source.source_name if source is not None else (None if numeric_id is not None else legacy.get("source_token"))
        locator = {}
        if legacy.get("section"):
            locator["section"] = legacy["section"]
        if legacy.get("chunk_index") is not None:
            locator["chunk_index"] = int(legacy["chunk_index"])
        chunk = _knowledge_source_chunk(source, legacy.get("chunk_index")) if source is not None else {}
        if chunk.get("section"):
            locator["section"] = chunk["section"]
        return {
            "source_name": source_name,
            "source_kind": "document",
            "source_uri": source.source_uri if source is not None else None,
            "locator": locator,
            "display_snippet": chunk.get("display_snippet"),
            "legacy_reference": True,
        }

    datasource = datasource_map.get(int(numeric_id)) if numeric_id is not None else None
    table_names = list(legacy.get("table_names") or [])
    table_display_names: List[str] = []
    field_display_names: List[str] = []
    for index, table_name in enumerate(table_names):
        schema = schema_map.get((int(numeric_id), table_name.lower())) if numeric_id is not None else None
        table_display_names.append(_table_display_name(schema, table_name))
        if index < len(legacy.get("field_names") or []):
            field_display_names.append(_column_display_name(schema, legacy["field_names"][index]))
    locator = {
        "datasource_id": numeric_id,
        "table_names": table_names,
        "table_display_names": table_display_names,
        "field_names": list(legacy.get("field_names") or []),
        "field_display_names": field_display_names,
        "is_relation": bool(legacy.get("is_relation")),
    }
    if len(table_names) == 1:
        locator["table_name"] = table_names[0]
        locator["table_display_name"] = table_display_names[0]
    return {
        "source_name": datasource.name if datasource is not None else None,
        "source_kind": "datasource",
        "locator": locator,
        "legacy_reference": True,
    }


async def _load_evidence_map(
    session: AsyncSession,
    *,
    project_id: int,
    knowledge_type: str,
    knowledge_ids: Iterable[Optional[int]],
) -> Dict[int, List[dict]]:
    ids = sorted({int(item) for item in knowledge_ids if item is not None})
    if not ids:
        return {}
    result = await session.execute(
        select(KnowledgeEvidence).where(
            KnowledgeEvidence.project_id == int(project_id),
            KnowledgeEvidence.knowledge_type == knowledge_type,
            KnowledgeEvidence.knowledge_id.in_(ids),
        )
    )
    evidence_items = result.scalars().all()
    legacy_by_id = {int(item.id): _parse_legacy_evidence_reference(item.snippet) for item in evidence_items}
    legacy_document_source_ids = {
        int(legacy["source_numeric_id"])
        for legacy in legacy_by_id.values()
        if legacy and legacy.get("source_kind") == "document" and legacy.get("source_numeric_id") is not None
    }
    legacy_datasource_ids = {
        int(legacy["source_numeric_id"])
        for legacy in legacy_by_id.values()
        if legacy and legacy.get("source_kind") == "datasource" and legacy.get("source_numeric_id") is not None
    }
    source_ids = sorted(
        {int(item.source_id) for item in evidence_items if item.source_id is not None}
        | legacy_document_source_ids
    )
    source_map: Dict[int, KnowledgeSource] = {}
    if source_ids:
        source_result = await session.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.id.in_(source_ids),
            )
        )
        source_map = {int(item.id): item for item in source_result.scalars().all()}

    datasource_map: Dict[int, DataSource] = {}
    schema_map: Dict[tuple[int, str], TableSchema] = {}
    if legacy_datasource_ids:
        datasource_result = await session.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.id.in_(sorted(legacy_datasource_ids)),
            )
        )
        datasource_map = {int(item.id): item for item in datasource_result.scalars().all()}
        schema_result = await session.execute(
            select(TableSchema).where(TableSchema.data_source_id.in_(sorted(datasource_map)))
        )
        schema_map = {
            (int(item.data_source_id), str(item.table_name or "").lower()): item
            for item in schema_result.scalars().all()
        }

    grouped: Dict[int, List[dict]] = {}
    for item in evidence_items:
        legacy_context = _build_legacy_evidence_context(
            legacy_by_id.get(int(item.id)),
            source_map=source_map,
            datasource_map=datasource_map,
            schema_map=schema_map,
        )
        grouped.setdefault(int(item.knowledge_id), []).append(
            evidence_to_dict(
                item,
                source=source_map.get(int(item.source_id)) if item.source_id is not None else None,
                display_context=legacy_context,
            )
        )
    return grouped


async def _load_adoption_map(
    session: AsyncSession,
    *,
    project_id: int,
    knowledge_type: str,
    items: Iterable[object],
) -> Dict[int, dict]:
    """这批资产的落点（本体引用）——状态是决定，落点是事实。"""

    index = await load_adoption_index(
        session,
        project_id=project_id,
        refs=[(knowledge_type, getattr(item, "id", None)) for item in items],
    )
    return {
        int(getattr(item, "id")): dict(index.get((knowledge_type, int(getattr(item, "id")))) or {})
        for item in items
        if getattr(item, "id", None) is not None
    }


def object_to_dict(
    item: KnowledgeObject,
    *,
    evidences: Optional[List[dict]] = None,
    adoption: Optional[dict] = None,
) -> dict:
    return {
        "id": item.id,
        "name": item.display_name or item.canonical_name,
        "canonical_name": item.canonical_name,
        "display_name": item.display_name,
        "english_name": item.english_name,
        "domain": item.domain,
        "object_type": item.object_type,
        "definition": item.definition,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "is_core": item.is_core,
        "source_summary": item.source_summary or {},
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": _datetime_to_str(item.created_at),
        "updated_at": _datetime_to_str(item.updated_at),
        **status_fields(item, adoption),
        **_evidence_fields(evidences),
    }


def term_to_dict(
    item: KnowledgeTerm,
    related_object_name: Optional[str] = None,
    *,
    evidences: Optional[List[dict]] = None,
    adoption: Optional[dict] = None,
) -> dict:
    return {
        "id": item.id,
        "name": item.term,
        "term": item.term,
        "aliases": item.aliases_json or [],
        "english_name": item.english_name,
        "definition": item.definition,
        "domain": item.domain,
        "related_object_id": item.related_object_id,
        "related_object_name": related_object_name,
        "field_mapping_hint": item.field_mapping_hint,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": _datetime_to_str(item.created_at),
        "updated_at": _datetime_to_str(item.updated_at),
        **status_fields(item, adoption),
        **_evidence_fields(evidences),
    }


def rule_to_dict(
    item: KnowledgeRule,
    applicable_object_name: Optional[str] = None,
    *,
    evidences: Optional[List[dict]] = None,
    adoption: Optional[dict] = None,
) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "rule_kind": item.rule_kind,
        "description": item.description,
        "applicable_scope": item.applicable_scope,
        "applicable_object_id": item.applicable_object_id,
        "applicable_object_name": applicable_object_name,
        "condition_expression": item.condition_expression,
        "business_formula": item.business_formula,
        "severity": item.severity,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": _datetime_to_str(item.created_at),
        "updated_at": _datetime_to_str(item.updated_at),
        **status_fields(item, adoption),
        **_evidence_fields(evidences),
    }


def relation_to_dict(
    item: KnowledgeRelation,
    subject_object_name: Optional[str] = None,
    object_object_name: Optional[str] = None,
    *,
    evidences: Optional[List[dict]] = None,
    adoption: Optional[dict] = None,
) -> dict:
    return {
        "id": item.id,
        "subject_object_id": item.subject_object_id,
        "subject_object_name": subject_object_name,
        "predicate": item.predicate,
        "object_object_id": item.object_object_id,
        "object_object_name": object_object_name,
        "relation_type": item.relation_type,
        "description": item.description,
        "evidence_type": item.evidence_type,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": _datetime_to_str(item.created_at),
        "updated_at": _datetime_to_str(item.updated_at),
        **status_fields(item, adoption),
        **_evidence_fields(evidences),
    }


def flow_to_dict(
    item: KnowledgeFlow,
    *,
    evidences: Optional[List[dict]] = None,
    adoption: Optional[dict] = None,
) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "flow_type": item.flow_type,
        "description": item.description,
        "participants": item.participants_json or [],
        "nodes": item.nodes_json or [],
        "edges": item.edges_json or [],
        "lane_positions": item.lane_positions_json or {},
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": _datetime_to_str(item.created_at),
        "updated_at": _datetime_to_str(item.updated_at),
        **status_fields(item, adoption),
        **_evidence_fields(evidences),
    }


def evidence_to_dict(
    item: KnowledgeEvidence,
    *,
    source: Optional[KnowledgeSource] = None,
    display_context: Optional[dict] = None,
) -> dict:
    context = dict(display_context or {})
    locator = dict(item.locator_json or {})
    if context.get("locator"):
        locator = {**context["locator"], **locator}
    return {
        "id": item.id,
        "evidence_type": item.evidence_type,
        "source_id": item.source_id,
        "source_name": source.source_name if source is not None else context.get("source_name"),
        "source_kind": source.source_kind if source is not None else context.get("source_kind"),
        "source_uri": source.source_uri if source is not None else context.get("source_uri"),
        "artifact_uri": item.artifact_uri,
        "snippet": item.snippet,
        "locator": locator,
        "payload": item.structured_payload_json or {},
        "display_snippet": context.get("display_snippet"),
        "legacy_reference": bool(context.get("legacy_reference")),
        "confidence": item.confidence,
    }


async def _knowledge_origin_filter(session: AsyncSession, project_id: int, column: Any):
    """默认排除「来源已删」的提取产物。

    2026-10-09 用户口径：删数据源时知识**保留**，但在检索/词表/建模证据里**默认不引用**，
    否则重新建模会把旧素材当成当前证据。来源标记见 `services.knowledge_source_lifecycle`；
    知识行只通过 `created_from_job_id → job.source_id → source` 间接回指来源。
    """
    from services.knowledge_source_lifecycle import exclude_removed_origin, removed_extraction_job_ids

    removed_job_ids = await removed_extraction_job_ids(session, project_id=int(project_id))
    return exclude_removed_origin(column, removed_job_ids)


async def list_objects(session: AsyncSession, project_id: int) -> List[dict]:
    """列出业务对象列表（默认排除「来源已删」的提取产物）。"""
    try:
        result = await session.execute(
            select(KnowledgeObject)
            .options(selectinload(KnowledgeObject.attributes), selectinload(KnowledgeObject.actions))
            .where(
                KnowledgeObject.project_id == project_id,
                await _knowledge_origin_filter(
                    session, project_id, KnowledgeObject.created_from_job_id
                ),
            )
            .order_by(KnowledgeObject.is_core.desc(), KnowledgeObject.confidence.desc(), KnowledgeObject.updated_at.desc())
        )
        objects = result.scalars().all()
        evidence_map = await _load_evidence_map(
            session,
            project_id=project_id,
            knowledge_type="object",
            knowledge_ids=[item.id for item in objects],
        )
        adoption_map = await _load_adoption_map(
            session, project_id=project_id, knowledge_type="object", items=objects
        )
        return [
            {
                **object_to_dict(
                    item,
                    evidences=evidence_map.get(item.id, []),
                    adoption=adoption_map.get(item.id),
                ),
                "attributes": [
                    {
                        "id": attr.id,
                        "name": attr.name,
                        "display_name": attr.display_name,
                        "data_type": attr.data_type,
                        "definition": attr.definition,
                        "is_identifier": attr.is_identifier,
                        "is_required": attr.is_required,
                        # source_column 列不存在，已移除
                    }
                    for attr in (item.attributes or [])
                ],
                # 动作/函数候选（业务流程活动/事件节点沉淀）
                "actions": [
                    {
                        "id": action.id,
                        "name": action.name,
                        "display_name": action.display_name,
                        "kind": action.kind,
                        "definition": action.definition,
                        "source_summary": action.source_summary or {},
                        "confidence": action.confidence,
                    }
                    for action in (item.actions or [])
                ],
            }
            for item in objects
        ]
    except Exception as e:
        # 添加详细的错误日志
        import traceback
        from app.log_config import get_logger
        logger = get_logger(__name__)
        logger.error(f"Error in list_objects for project_id={project_id}: {e}")
        logger.error(traceback.format_exc())
        raise


async def list_terms(session: AsyncSession, project_id: int) -> List[dict]:
    result = await session.execute(
        select(KnowledgeTerm)
        .where(
            KnowledgeTerm.project_id == project_id,
            await _knowledge_origin_filter(
                session, project_id, KnowledgeTerm.created_from_job_id
            ),
        )
        .order_by(
            KnowledgeTerm.updated_at.desc(),
            KnowledgeTerm.created_at.desc(),
            KnowledgeTerm.confidence.desc(),
            KnowledgeTerm.id.desc(),
        )
    )
    items = result.scalars().all()
    object_name_map = await _load_object_name_map(session, [item.related_object_id for item in items])
    evidence_map = await _load_evidence_map(
        session,
        project_id=project_id,
        knowledge_type="term",
        knowledge_ids=[item.id for item in items],
    )
    adoption_map = await _load_adoption_map(
        session, project_id=project_id, knowledge_type="term", items=items
    )
    return [
        term_to_dict(
            item,
            object_name_map.get(item.related_object_id),
            evidences=evidence_map.get(item.id, []),
            adoption=adoption_map.get(item.id),
        )
        for item in items
    ]


async def list_rules(session: AsyncSession, project_id: int) -> List[dict]:
    result = await session.execute(
        select(KnowledgeRule)
        .where(
            KnowledgeRule.project_id == project_id,
            await _knowledge_origin_filter(
                session, project_id, KnowledgeRule.created_from_job_id
            ),
        )
        .order_by(
            KnowledgeRule.updated_at.desc(),
            KnowledgeRule.created_at.desc(),
            KnowledgeRule.confidence.desc(),
            KnowledgeRule.id.desc(),
        )
    )
    items = result.scalars().all()
    object_name_map = await _load_object_name_map(session, [item.applicable_object_id for item in items])
    evidence_map = await _load_evidence_map(
        session,
        project_id=project_id,
        knowledge_type="rule",
        knowledge_ids=[item.id for item in items],
    )
    adoption_map = await _load_adoption_map(
        session, project_id=project_id, knowledge_type="rule", items=items
    )
    return [
        rule_to_dict(
            item,
            object_name_map.get(item.applicable_object_id),
            evidences=evidence_map.get(item.id, []),
            adoption=adoption_map.get(item.id),
        )
        for item in items
    ]


async def list_relations(session: AsyncSession, project_id: int) -> List[dict]:
    result = await session.execute(
        select(KnowledgeRelation)
        .where(
            KnowledgeRelation.project_id == project_id,
            await _knowledge_origin_filter(
                session, project_id, KnowledgeRelation.created_from_job_id
            ),
        )
        .order_by(KnowledgeRelation.updated_at.desc())
    )
    items = result.scalars().all()
    object_name_map = await _load_object_name_map(
        session,
        [item.subject_object_id for item in items] + [item.object_object_id for item in items],
    )
    evidence_map = await _load_evidence_map(
        session,
        project_id=project_id,
        knowledge_type="relation",
        knowledge_ids=[item.id for item in items],
    )
    adoption_map = await _load_adoption_map(
        session, project_id=project_id, knowledge_type="relation", items=items
    )
    return [
        relation_to_dict(
            item,
            subject_object_name=object_name_map.get(item.subject_object_id),
            object_object_name=object_name_map.get(item.object_object_id),
            evidences=evidence_map.get(item.id, []),
            adoption=adoption_map.get(item.id),
        )
        for item in items
    ]


async def list_flows(session: AsyncSession, project_id: int) -> List[dict]:
    result = await session.execute(
        select(KnowledgeFlow)
        .where(KnowledgeFlow.project_id == project_id)
        .order_by(KnowledgeFlow.updated_at.desc())
    )
    items = result.scalars().all()
    evidence_map = await _load_evidence_map(
        session,
        project_id=project_id,
        knowledge_type="flow",
        knowledge_ids=[item.id for item in items],
    )
    adoption_map = await _load_adoption_map(
        session, project_id=project_id, knowledge_type="flow", items=items
    )
    return [
        flow_to_dict(item, evidences=evidence_map.get(item.id, []), adoption=adoption_map.get(item.id))
        for item in items
    ]


async def search(session: AsyncSession, project_id: int, query: str, limit: int) -> List[dict]:
    """语义检索的素材列表（兼容入口；召回元数据见 `search_with_retrieval`）。"""
    detailed = await search_with_retrieval(session, project_id, query, limit)
    return detailed["results"]


async def load_project_vocabulary(session: AsyncSession, project_id: int, *, limit: int = 400) -> List[dict]:
    """项目本体/术语词表（供检索扩词用，确定性读取，不调用模型）。

    只取"名字 + 别名"：对象用 `display_name`/`canonical_name`/`english_name`，术语用 `term` +
    `aliases_json`。属性与关系不进来——它们不是同义扩词的好来源，混进来只会稀释召回。
    """
    vocabulary: List[dict] = []
    seen: set[str] = set()

    def _push(name: Any, aliases: Any, kind: str) -> None:
        text = str(name or "").strip()
        if not text or text.lower() in seen:
            return
        seen.add(text.lower())
        alias_list = [
            str(alias).strip()
            for alias in (aliases if isinstance(aliases, list) else [])
            if str(alias or "").strip()
        ]
        vocabulary.append({"name": text, "aliases": alias_list, "kind": kind})

    objects = (
        await session.execute(
            select(KnowledgeObject)
            .where(
                KnowledgeObject.project_id == int(project_id),
                await _knowledge_origin_filter(
                    session, project_id, KnowledgeObject.created_from_job_id
                ),
            )
            .order_by(KnowledgeObject.confidence.desc(), KnowledgeObject.id.asc())
            .limit(max(1, int(limit)))
        )
    ).scalars().all()
    for item in objects:
        _push(item.display_name or item.canonical_name, [item.canonical_name, item.english_name], "object")

    terms = (
        await session.execute(
            select(KnowledgeTerm)
            .where(
                KnowledgeTerm.project_id == int(project_id),
                await _knowledge_origin_filter(
                    session, project_id, KnowledgeTerm.created_from_job_id
                ),
            )
            .order_by(KnowledgeTerm.confidence.desc(), KnowledgeTerm.id.asc())
            .limit(max(1, int(limit)))
        )
    ).scalars().all()
    for item in terms:
        _push(item.term, list(item.aliases_json or []) + [item.english_name], "term")

    return vocabulary


async def search_with_retrieval(
    session: AsyncSession,
    project_id: int,
    query: str,
    limit: int,
    *,
    keywords: Optional[List[str]] = None,
    min_score: Optional[float] = None,
    relative_floor: float = 0.0,
    required_knowledge_types: Optional[List[str]] = None,
    knowledge_types: Optional[List[str]] = None,
    evidence_scope: Optional[dict] = None,
    expand_vocabulary: bool = True,
) -> dict:
    """语义检索 + **召回本身的可判定信息**。

    只返回素材列表是不够的：调用方需要知道这次召回用了什么模式、有没有过分数门限、依据够不够
    （`evidence_sufficient` 只在声明了 `required_knowledge_types` 时才回答"需要的类型都命中了吗"），
    以及每条命中凭什么被召回（`match_reason` / `hit_type` / `chunk_meta`）。

    `expand_vocabulary=True` 时用项目本体/术语词表补别名扩词；`evidence_scope` 把召回限定在
    指定证据域（某份资料/某个分片/某一章），避免全项目平铺。
    """
    from services.knowledge_semantic_indexer import KnowledgeSemanticSearchService

    vocabulary = None
    if expand_vocabulary:
        try:
            vocabulary = await load_project_vocabulary(session, int(project_id))
        except Exception:
            # 扩词是增强项：读不到词表就按原关键词检索，不影响主链路
            vocabulary = None

    semantic_result = await KnowledgeSemanticSearchService().search(
        project_id=int(project_id),
        query=query,
        limit=max(1, min(int(limit or 20), 50)),
        knowledge_types=knowledge_types,
        keywords=keywords,
        min_score=min_score,
        relative_floor=relative_floor,
        required_knowledge_types=required_knowledge_types,
        evidence_scope=evidence_scope,
        vocabulary=vocabulary,
        db=session,
    )

    # 2026-10-28：补原文分片字面通道，与语义通道做 RRF 融合。
    # 编号/条款号/金额/日期这类查询靠向量不稳；字面通道直接查 document_chunks，
    # 不要求分片已进入 memory 索引（大文件索引未补齐时也能召回）。
    from services.knowledge_lexical_search import fuse_rrf, search_document_chunks_lexical

    semantic_items = list(semantic_result.get("items") or [])
    lexical_result = await search_document_chunks_lexical(
        session,
        project_id=int(project_id),
        keywords=semantic_result.get("keywords") or keywords or [],
        limit=max(1, min(int(limit or 20), 50)) * 2,
        evidence_scope=evidence_scope,
    )
    lexical_items = list(lexical_result.get("items") or [])
    fused_items = fuse_rrf(semantic_items, lexical_items)
    if fused_items:
        semantic_result["items"] = fused_items
        if lexical_items:
            semantic_result["retrieval_mode"] = "hybrid" if semantic_items else "lexical"
        if not semantic_result.get("required_knowledge_types"):
            semantic_result["evidence_sufficient"] = True
            semantic_result["reason"] = None
    semantic_result["lexical_total"] = len(lexical_items)
    semantic_result["lexical_reason"] = lexical_result.get("reason")

    # 记录召回事实（best-effort）：用于事后区分"召回没找到"与"找到但没被采用"
    try:
        from services.knowledge_retrieval_quality import record_retrieval

        await record_retrieval(
            session,
            project_id=int(project_id),
            query=query,
            semantic_result=semantic_result,
        )
    except Exception:
        pass
    items = semantic_result.get("items") or []
    results: List[dict] = []
    for item in items:
        context = item.get("context") if isinstance(item.get("context"), dict) else {}
        title = (
            item.get("title")
            or item.get("display_name")
            or item.get("canonical_name")
            or item.get("term")
            or item.get("name")
            or item.get("predicate")
            or item.get("content")
            or "未命名知识"
        )
        description = (
            item.get("description")
            or item.get("definition")
            or item.get("summary")
            or item.get("content")
            or context.get("description")
            or context.get("definition")
        )
        results.append({
            "id": item.get("id") or item.get("source_id"),
            "type": item.get("_type") or item.get("type") or item.get("knowledge_type") or "knowledge",
            "content": title,
            "context": {
                **context,
                "description": description,
                "evidence": item.get("evidence"),
                "retrieval_mode": semantic_result.get("retrieval_mode"),
                "evidence_sufficient": semantic_result.get("evidence_sufficient"),
                "reason": semantic_result.get("reason"),
            },
            "metadata": item.get("metadata") or {},
            "tags": item.get("tags") or [],
            "score": item.get("score") or item.get("confidence") or 0,
            "highlights": item.get("highlights") or [],
            "confidence": item.get("confidence") or item.get("score") or 0,
            "created_at": item.get("created_at"),
            # 每条线索"是什么、凭什么被召回"，供调用方判断值不值得回读原文
            "hit_type": item.get("hit_type"),
            "signal": item.get("signal"),
            "match_reason": item.get("match_reason"),
            "matched_keywords": item.get("matched_keywords") or [],
            "score_components": item.get("score_components"),
            "chunk_meta": item.get("chunk_meta"),
        })
    return {
        "results": results,
        "retrieval": {
            "mode": semantic_result.get("retrieval_mode"),
            "candidate_only": True,
            "evidence_sufficient": bool(semantic_result.get("evidence_sufficient")),
            "reason": semantic_result.get("reason"),
            "degraded_reason": semantic_result.get("degraded_reason"),
            "keywords": semantic_result.get("keywords") or [],
            "keyword_weight_active": bool(semantic_result.get("keyword_weight_active")),
            "vocabulary_expansions": semantic_result.get("vocabulary_expansions") or [],
            "evidence_scope": semantic_result.get("evidence_scope") or {},
            "score_gate": semantic_result.get("score_gate"),
            "required_knowledge_types": semantic_result.get("required_knowledge_types") or [],
            "missing_required_knowledge_types": semantic_result.get("missing_required_knowledge_types") or [],
            "raw_total": semantic_result.get("raw_total"),
            "lexical_total": semantic_result.get("lexical_total"),
            "lexical_reason": semantic_result.get("lexical_reason"),
            "summary": semantic_result.get("summary"),
        },
    }


async def get_overview(session: AsyncSession, project_id: int) -> dict:
    # 总数与样例都按「排除来源已删」口径统计，避免概览把旧素材算成当前知识资产。
    object_origin = await _knowledge_origin_filter(
        session, project_id, KnowledgeObject.created_from_job_id
    )
    term_origin = await _knowledge_origin_filter(
        session, project_id, KnowledgeTerm.created_from_job_id
    )
    rule_origin = await _knowledge_origin_filter(
        session, project_id, KnowledgeRule.created_from_job_id
    )
    relation_origin = await _knowledge_origin_filter(
        session, project_id, KnowledgeRelation.created_from_job_id
    )
    flow_origin = await _knowledge_origin_filter(
        session, project_id, KnowledgeFlow.created_from_job_id
    )
    object_count = (await session.execute(select(func.count()).select_from(KnowledgeObject).where(KnowledgeObject.project_id == project_id, object_origin))).scalar() or 0
    term_count = (await session.execute(select(func.count()).select_from(KnowledgeTerm).where(KnowledgeTerm.project_id == project_id, term_origin))).scalar() or 0
    rule_count = (await session.execute(select(func.count()).select_from(KnowledgeRule).where(KnowledgeRule.project_id == project_id, rule_origin))).scalar() or 0
    relation_count = (await session.execute(select(func.count()).select_from(KnowledgeRelation).where(KnowledgeRelation.project_id == project_id, relation_origin))).scalar() or 0
    flow_count = (await session.execute(select(func.count()).select_from(KnowledgeFlow).where(KnowledgeFlow.project_id == project_id, flow_origin))).scalar() or 0
    record_count = (await session.execute(select(func.count()).select_from(KnowledgeChangeRecord).where(KnowledgeChangeRecord.project_id == project_id))).scalar() or 0
    task_count = (await session.execute(select(func.count()).select_from(KnowledgeExtractionJob).where(KnowledgeExtractionJob.project_id == project_id))).scalar() or 0

    source_buckets: Dict[str, int] = {}
    source_rows = await session.execute(
        select(KnowledgeObject.source_summary).where(
            KnowledgeObject.project_id == project_id,
            object_origin,
        )
    )
    for row in source_rows.scalars().all():
        source_name = (row or {}).get("source_kind") or (row or {}).get("source") or "unknown"
        source_buckets[source_name] = source_buckets.get(source_name, 0) + 1
    source_color_map = {
        "artifact_pack": "blue",
        "document": "purple",
        "manual": "green",
        "import": "orange",
        "unknown": "default",
    }
    sources = [
        {"name": key, "type": key, "color": source_color_map.get(key, "default"), "count": value}
        for key, value in source_buckets.items()
    ]

    relation_rows = await session.execute(
        select(KnowledgeRelation.subject_object_id, KnowledgeRelation.object_object_id).where(
            KnowledgeRelation.project_id == project_id,
            relation_origin,
        )
    )
    relation_count_map: Dict[int, int] = {}
    for subject_object_id, object_object_id in relation_rows.all():
        if subject_object_id is not None:
            relation_count_map[subject_object_id] = relation_count_map.get(subject_object_id, 0) + 1
        if object_object_id is not None:
            relation_count_map[object_object_id] = relation_count_map.get(object_object_id, 0) + 1

    top_object_rows = await session.execute(
        select(KnowledgeObject)
        .where(KnowledgeObject.project_id == project_id, object_origin)
        .order_by(KnowledgeObject.is_core.desc(), KnowledgeObject.confidence.desc(), KnowledgeObject.updated_at.desc())
        .limit(5)
    )
    top_objects = [
        {
            "id": item.id,
            "name": item.display_name or item.canonical_name,
            "type": "核心" if item.is_core else (item.object_type or "普通"),
            "relations": relation_count_map.get(item.id, 0),
            "updated_at": _datetime_to_str(item.updated_at),
        }
        for item in top_object_rows.scalars().all()
    ]

    total_knowledge = object_count + term_count + rule_count + relation_count + flow_count
    completeness_score = min(100, int(total_knowledge * 10)) if total_knowledge > 0 else 0
    recent_updates = top_objects[:]

    return {
        "project_id": project_id,
        "overview": {
            "total_objects": object_count,
            "total_terms": term_count,
            "total_rules": rule_count,
            "total_relations": relation_count,
            "total_processes": flow_count,
            "total_records": record_count,
            "total_tasks": task_count,
            "total_knowledge": total_knowledge,
        },
        "sources": sources,
        "top_objects": top_objects,
        "recent_updates": recent_updates,
        "completeness_score": completeness_score,
    }
