"""本体建模会话管理路由"""
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db
from app.models import (
    User,
    OntologyModelingSession,
    KnowledgeObject,
    KnowledgeTerm,
    KnowledgeRule,
    KnowledgeRelation,
    SemanticHintSet,
)
from app.models.knowledge_v2 import ModelingInputSnapshot
from app.models import OntologyModel
from app.schemas.ontology_session import (
    CreateModelingSessionRequest,
    ModelingSessionResponse,
    ModelingSidebarContextResponse,
    ModelingKnowledgeSearchRequest,
)
from app.deps import get_current_user
from app.schemas_base import BaseResponse
from app.exceptions import NotFoundException, BadRequestException
from app.time_utils import utc_now, utc_now_iso

from ._common import (
    verify_project_access,
    _get_ontology_or_404,
)
from services.object_storage import object_storage_service
from services.ontology_repository import OntologyRepository

router = APIRouter()


def _is_empty_semantic_context_summary(value: Any) -> bool:
    """判断语义上下文摘要是否缺少可用依据。"""
    if not isinstance(value, dict):
        return True
    return not any(
        value.get(key)
        for key in ("field_meanings", "enum_constraints", "quality_issues")
    )


def _semantic_context_from_hint_rows(hints: List[SemanticHintSet]) -> Dict[str, Any]:
    """将语义提示记录转换为本体建模侧边栏使用的摘要结构。"""
    summary = {
        "field_meanings": [],
        "enum_constraints": [],
        "quality_issues": [],
    }
    for hint in hints:
        payload = hint.payload_json or {}
        if hint.hint_type == "field_meaning":
            summary["field_meanings"].append(
                {
                    "table_key": hint.table_key,
                    "field": payload.get("field") or payload.get("column_name"),
                    "column_name": payload.get("column_name") or payload.get("field"),
                    "business_name": payload.get("business_name") or hint.subject_name,
                    "column_display_name": payload.get("business_name") or hint.subject_name,
                    "confidence": hint.confidence,
                }
            )
        elif hint.hint_type == "enum_constraint":
            summary["enum_constraints"].append(
                {
                    "table_key": hint.table_key,
                    "field": payload.get("field") or payload.get("column_name"),
                    "column_name": payload.get("column_name") or payload.get("field"),
                    "column_display_name": hint.subject_name or payload.get("column_name") or payload.get("field"),
                    "enum_values": payload.get("enum_values") or payload.get("values") or [],
                    "confidence": hint.confidence,
                }
            )
        elif hint.hint_type == "quality_issue":
            summary["quality_issues"].append(
                {
                    "table_key": hint.table_key,
                    "field": payload.get("field") or payload.get("column_name"),
                    "column_name": payload.get("column_name") or payload.get("field"),
                    "column_display_name": hint.subject_name or payload.get("column_name") or payload.get("field"),
                    "issue": payload.get("issue") or hint.subject_name,
                    "detail": payload.get("detail"),
                    "severity": payload.get("severity") or "warning",
                    "confidence": hint.confidence,
                }
            )
    return summary


def _text_matches_query(query: str, values: List[Any]) -> bool:
    """按名称、描述、别名做轻量关键词匹配。"""
    normalized_query = str(query or "").strip().lower()
    if not normalized_query:
        return True
    return any(normalized_query in str(value or "").lower() for value in values)


async def _lexical_knowledge_search(
    db: AsyncSession,
    project_id: int,
    query: str,
    knowledge_types: Optional[List[str]],
    limit: int,
) -> List[Dict[str, Any]]:
    """语义检索不可用时，基于当前知识表做确定性关键词检索。"""
    allowed_types = set(knowledge_types or ["object", "term", "rule", "relation", "flow"])
    results: List[Dict[str, Any]] = []

    if "object" in allowed_types:
        object_result = await db.execute(
            select(KnowledgeObject)
            .where(KnowledgeObject.project_id == project_id)
            .order_by(KnowledgeObject.confidence.desc(), KnowledgeObject.updated_at.desc())
            .limit(50)
        )
        for item in object_result.scalars().all():
            title = item.display_name or item.canonical_name
            if _text_matches_query(query, [title, item.canonical_name, item.definition, item.domain]):
                results.append({
                    "type": "object",
                    "id": item.id,
                    "title": title,
                    "summary": item.definition,
                    "score": float(item.confidence or 0.0),
                    "match_reason": "关键词命中当前知识库",
                    "matched_keywords": [query],
                    "evidence": item.source_summary,
                })

    if "term" in allowed_types:
        term_result = await db.execute(
            select(KnowledgeTerm)
            .where(KnowledgeTerm.project_id == project_id)
            .order_by(KnowledgeTerm.confidence.desc(), KnowledgeTerm.updated_at.desc())
            .limit(50)
        )
        for item in term_result.scalars().all():
            aliases = list(item.aliases_json or [])
            if _text_matches_query(query, [item.term, item.definition, item.domain, *aliases]):
                results.append({
                    "type": "term",
                    "id": item.id,
                    "title": item.term,
                    "summary": item.definition,
                    "score": float(item.confidence or 0.0),
                    "match_reason": "关键词命中当前知识库",
                    "matched_keywords": [query],
                    "evidence": {
                        "related_object_id": item.related_object_id,
                        "field_mapping_hint": item.field_mapping_hint,
                    },
                })

    if "rule" in allowed_types:
        rule_result = await db.execute(
            select(KnowledgeRule)
            .where(KnowledgeRule.project_id == project_id)
            .order_by(KnowledgeRule.confidence.desc(), KnowledgeRule.updated_at.desc())
            .limit(50)
        )
        for item in rule_result.scalars().all():
            if _text_matches_query(query, [item.name, item.description, item.applicable_scope]):
                results.append({
                    "type": "rule",
                    "id": item.id,
                    "title": item.name,
                    "summary": item.description,
                    "score": float(item.confidence or 0.0),
                    "match_reason": "关键词命中当前知识库",
                    "matched_keywords": [query],
                    "evidence": {
                        "rule_kind": item.rule_kind,
                        "condition_expression": item.condition_expression,
                        "severity": item.severity,
                    },
                })

    if "relation" in allowed_types:
        relation_result = await db.execute(
            select(KnowledgeRelation)
            .where(KnowledgeRelation.project_id == project_id)
            .order_by(KnowledgeRelation.confidence.desc(), KnowledgeRelation.updated_at.desc())
            .limit(50)
        )
        for item in relation_result.scalars().all():
            if _text_matches_query(query, [item.predicate, item.relation_type, item.description]):
                results.append({
                    "type": "relation",
                    "id": item.id,
                    "title": item.predicate,
                    "summary": item.description,
                    "score": float(item.confidence or 0.0),
                    "match_reason": "关键词命中当前知识库",
                    "matched_keywords": [query],
                    "evidence": None,
                })

    return results[:limit]



@router.post("/modeling-sessions")
async def create_modeling_session(
    request: CreateModelingSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """基于建模输入快照创建本体建模会话。"""
    await verify_project_access(request.project_id, current_user, db)

    snapshot_result = await db.execute(
        select(ModelingInputSnapshot).where(
            ModelingInputSnapshot.id == request.snapshot_id,
            ModelingInputSnapshot.project_id == request.project_id,
            ModelingInputSnapshot.datasource_id == request.datasource_id,
        )
    )
    snapshot = snapshot_result.scalar_one_or_none()
    if not snapshot:
        raise NotFoundException("ModelingInputSnapshot", request.snapshot_id)

    ontology = OntologyModel(
        project_id=request.project_id,
        namespace=f"project_{request.project_id}_snapshot_{request.snapshot_id}",
        model_json={},
        version="v0.1",
        status="draft",
        confidence=0,
    )
    db.add(ontology)
    await db.flush()

    session = OntologyModelingSession(
        session_id=uuid.uuid4().hex,
        project_id=request.project_id,
        snapshot_id=request.snapshot_id,
        datasource_id=request.datasource_id,
        ontology_id=ontology.id,
        entry_mode=request.entry_mode,
        status="active",
        knowledge_overlay_enabled=request.knowledge_overlay_enabled,
        context_json={
            "bundle_id": snapshot.bundle_id,
            "recommended_next_action": snapshot.recommended_next_action,
        },
        created_by=current_user.id,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)

    source_analysis_summary = await _build_modeling_session_source_analysis_context(db, snapshot)
    context_json = dict(session.context_json or {})
    context_json["source_analysis_summary"] = source_analysis_summary

    if request.auto_start_runtime:
        try:
            runtime_payload = await _start_modeling_session_runtime(
                session=session,
                ontology=ontology,
                source_analysis_context=source_analysis_summary,
                current_user=current_user,
            )
            context_json.update({
                "runtime_id": runtime_payload["runtime_id"],
                "runtime_type": runtime_payload["runtime_type"],
                "runtime_status": "running",
                "runtime_status_path": runtime_payload["status_path"],
                "runtime_websocket_path": runtime_payload["websocket_path"],
                "runtime_boundary": runtime_payload["boundary"],
                "runtime_started_at": utc_now_iso(),
            })
            session.status = "running"
        except Exception as runtime_error:
            context_json.update({
                "runtime_error": str(runtime_error),
                "runtime_status": "failed_to_start",
            })
            session.status = "active"

    session.context_json = context_json
    await db.commit()
    await db.refresh(session)

    return BaseResponse.created(
        message="本体建模会话已创建",
        data=await _serialize_modeling_session_response(db, session),
    )


@router.get("/modeling-sessions/{session_id}")
async def get_modeling_session(
    session_id: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取本体建模会话详情。"""
    await verify_project_access(project_id, current_user, db)
    session = await _get_modeling_session_or_404(db, project_id, session_id)
    return BaseResponse.ok(
        message="本体建模会话详情已查询",
        data=await _serialize_modeling_session_response(db, session),
    )


@router.post("/modeling-sessions/{session_id}/start")
async def start_modeling_session(
    session_id: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动启动或重启建模会话关联运行实例。"""
    await verify_project_access(project_id, current_user, db)
    session = await _get_modeling_session_or_404(db, project_id, session_id)
    if not session.ontology_id:
        raise BadRequestException("当前建模会话缺少 ontology_id，无法启动运行实例")

    snapshot_result = await db.execute(
        select(ModelingInputSnapshot).where(ModelingInputSnapshot.id == session.snapshot_id)
    )
    snapshot = snapshot_result.scalar_one_or_none()
    if not snapshot:
        raise NotFoundException("ModelingInputSnapshot", session.snapshot_id)

    ontology = await _get_ontology_or_404(db, project_id, session.ontology_id)
    source_analysis_summary = await _build_modeling_session_source_analysis_context(db, snapshot)
    runtime_payload = await _start_modeling_session_runtime(
        session=session,
        ontology=ontology,
        source_analysis_context=source_analysis_summary,
        current_user=current_user,
    )

    context_json = dict(session.context_json or {})
    context_json.update({
        "source_analysis_summary": source_analysis_summary,
        "runtime_id": runtime_payload["runtime_id"],
        "runtime_type": runtime_payload["runtime_type"],
        "runtime_status": "running",
        "runtime_status_path": runtime_payload["status_path"],
        "runtime_websocket_path": runtime_payload["websocket_path"],
        "runtime_boundary": runtime_payload["boundary"],
        "runtime_started_at": utc_now_iso(),
    })
    session.context_json = context_json
    session.status = "running"
    await db.commit()
    await db.refresh(session)

    return BaseResponse.ok(
        message="本体建模会话运行实例已启动",
        data=await _serialize_modeling_session_response(db, session),
    )


@router.get("/modeling-sessions/{session_id}/runtime")
async def get_modeling_session_runtime(
    session_id: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取建模会话运行态聚合结果。"""
    await verify_project_access(project_id, current_user, db)
    session = await _get_modeling_session_or_404(db, project_id, session_id)
    session_payload = await _serialize_modeling_session_response(db, session)
    return BaseResponse.ok(
        message="建模会话运行态已查询",
        data={
            "session_id": session.session_id,
            "project_id": session.project_id,
            "ontology_id": session.ontology_id,
            "status": session_payload.get("runtime_status") or session.status,
            "runtime_state": session_payload.get("runtime_state"),
            "ontology_summary": session_payload.get("ontology_summary", {}),
            "source_analysis_summary": session_payload.get("source_analysis_summary", {}),
            "semantic_context_summary": (
                session_payload.get("source_analysis_summary", {}).get("semantic_context_summary", {})
            ),
            "snapshot_summary": session_payload.get("snapshot_summary", {}),
        },
    )


@router.get("/modeling-sessions/{session_id}/sidebar-context")
async def get_modeling_sidebar_context(
    session_id: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取建模侧边栏知识上下文。"""
    await verify_project_access(project_id, current_user, db)
    session = await _get_modeling_session_or_404(db, project_id, session_id)
    source_analysis_summary = dict((session.context_json or {}).get("source_analysis_summary") or {})
    semantic_context_summary = dict(source_analysis_summary.get("semantic_context_summary") or {})
    field_meaning_names = [
        item.get("business_name") or item.get("column_display_name")
        for item in semantic_context_summary.get("field_meanings") or []
    ]
    enum_names = [item.get("column_display_name") for item in semantic_context_summary.get("enum_constraints") or []]
    quality_names = [
        item.get("column_display_name") or item.get("issue")
        for item in semantic_context_summary.get("quality_issues") or []
    ]

    object_result = await db.execute(
        select(KnowledgeObject)
        .where(
            KnowledgeObject.project_id == project_id,
        )
        .order_by(KnowledgeObject.is_core.desc(), KnowledgeObject.confidence.desc(), KnowledgeObject.updated_at.desc())
        .limit(20)
    )
    term_result = await db.execute(
        select(KnowledgeTerm)
        .where(
            KnowledgeTerm.project_id == project_id,
        )
        .order_by(KnowledgeTerm.confidence.desc(), KnowledgeTerm.updated_at.desc())
        .limit(20)
    )
    rule_result = await db.execute(
        select(KnowledgeRule)
        .where(
            KnowledgeRule.project_id == project_id,
        )
        .order_by(KnowledgeRule.confidence.desc(), KnowledgeRule.updated_at.desc())
        .limit(20)
    )
    relation_result = await db.execute(
        select(KnowledgeRelation)
        .where(
            KnowledgeRelation.project_id == project_id,
        )
        .order_by(KnowledgeRelation.confidence.desc(), KnowledgeRelation.updated_at.desc())
        .limit(20)
    )

    recommended_objects = sorted(
        object_result.scalars().all(),
        key=lambda item: (
            _score_with_semantic_context(item, field_meaning_names, []),
            bool(item.is_core),
            float(item.confidence or 0.0),
        ),
        reverse=True,
    )[:6]
    recommended_terms = sorted(
        term_result.scalars().all(),
        key=lambda item: (
            _score_with_semantic_context(item, field_meaning_names, list(item.aliases_json or [])),
            float(item.confidence or 0.0),
        ),
        reverse=True,
    )[:6]
    recommended_rules = sorted(
        rule_result.scalars().all(),
        key=lambda item: (
            _score_with_semantic_context(item, enum_names + quality_names, []),
            float(item.confidence or 0.0),
        ),
        reverse=True,
    )[:6]
    recommended_relations = sorted(
        relation_result.scalars().all(),
        key=lambda item: (
            _score_with_semantic_context(item, field_meaning_names, []),
            float(item.confidence or 0.0),
        ),
        reverse=True,
    )[:6]

    data = ModelingSidebarContextResponse(
        recommended_objects=[
            {
                "id": item.id,
                "name": item.display_name or item.canonical_name,
                "definition": item.definition,
                "confidence": item.confidence,
            }
            for item in recommended_objects
        ],
        recommended_terms=[
            {
                "id": item.id,
                "term": item.term,
                "definition": item.definition,
                "confidence": item.confidence,
            }
            for item in recommended_terms
        ],
        recommended_rules=[
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "confidence": item.confidence,
            }
            for item in recommended_rules
        ],
        recommended_relations=[
            {
                "id": item.id,
                "predicate": item.predicate,
                "relation_type": item.relation_type,
                "confidence": item.confidence,
            }
            for item in recommended_relations
        ],
        semantic_context_summary=semantic_context_summary,
        recently_used=[],
    )
    return BaseResponse.ok(message="建模侧边栏上下文已查询", data=data.model_dump())


@router.post("/modeling-sessions/{session_id}/knowledge-search")
async def search_knowledge_for_modeling(
    session_id: str,
    project_id: int,
    request: ModelingKnowledgeSearchRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """在建模上下文中检索知识。"""
    await verify_project_access(project_id, current_user, db)
    await _get_modeling_session_or_404(db, project_id, session_id)
    from services.knowledge_semantic_indexer import KnowledgeSemanticSearchService

    semantic_result = await KnowledgeSemanticSearchService().search(
        project_id=project_id,
        query=request.query,
        knowledge_types=request.types or None,
        limit=request.top_k,
    )
    items = semantic_result.get("items") or []
    results = [
        {
            "type": item.get("_type") or item.get("type") or "knowledge",
            "id": item.get("knowledge_id") or item.get("id") or item.get("source_id"),
            "title": item.get("name") or item.get("title") or item.get("predicate") or "未命名知识",
            "summary": item.get("summary") or item.get("content"),
            "score": float(item.get("score") or 0.0),
            "match_reason": "语义向量检索命中" if semantic_result.get("evidence_sufficient") else semantic_result.get("reason") or "语义依据不足",
            "matched_keywords": [],
            "evidence": item.get("evidence"),
        }
        for item in items
    ]
    if not results:
        results = await _lexical_knowledge_search(
            db=db,
            project_id=project_id,
            query=request.query,
            knowledge_types=request.types or None,
            limit=request.top_k,
        )
    return BaseResponse.ok(
        message="建模期知识检索完成",
        data={
            "items": results[: request.top_k],
            "total": len(results[: request.top_k]),
            "retrieval_mode": semantic_result.get("retrieval_mode") if items else "lexical_fallback",
            "evidence_sufficient": semantic_result.get("evidence_sufficient") if items else bool(results),
            "reason": semantic_result.get("reason") if items else "语义检索不可用或无结果，已使用关键词检索",
            "summary": semantic_result.get("summary"),
        },
    )


# ── 辅助函数 ──────────────────────────────────────────────


async def _get_modeling_session_or_404(
    db: AsyncSession,
    project_id: int,
    session_id: str,
) -> OntologyModelingSession:
    """根据 session_id 获取建模会话，不存在则抛 404。"""
    result = await db.execute(
        select(OntologyModelingSession).where(
            OntologyModelingSession.session_id == session_id,
            OntologyModelingSession.project_id == project_id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise NotFoundException("OntologyModelingSession", session_id)
    return session


async def _build_modeling_session_source_analysis_context(
    db: AsyncSession,
    snapshot: ModelingInputSnapshot,
) -> Dict[str, Any]:
    """从快照的 source_analysis_uri 加载源分析上下文。"""
    context: Dict[str, Any] = {
        "snapshot_id": snapshot.id,
        "bundle_id": snapshot.bundle_id,
        "datasource_id": snapshot.datasource_id,
        "quality_score": snapshot.quality_score,
        "semantic_confidence": snapshot.semantic_confidence,
    }
    if snapshot.summary_json:
        context["table_summary"] = snapshot.summary_json
        if snapshot.summary_json.get("source_type") == "document_source":
            context["source_type"] = "document_source"
            context["document_evidence"] = {
                "source_type": "document_source",
                "evidence_mode": snapshot.summary_json.get("evidence_mode") or "document_evidence",
                "datasource_id": snapshot.datasource_id,
                "file_name": snapshot.summary_json.get("file_name"),
                "chapter_count": snapshot.summary_json.get("chapter_count") or 0,
                "chunk_count": snapshot.summary_json.get("chunk_count") or 0,
                "char_count": snapshot.summary_json.get("char_count") or 0,
                "chapter_titles": snapshot.summary_json.get("chapter_titles") or [],
                "chunk_preview": snapshot.summary_json.get("chunk_preview") or [],
                "sync_supported": False,
            }

    if snapshot.source_analysis_uri:
        try:
            analysis_data = await object_storage_service.read_json(snapshot.source_analysis_uri)
            if isinstance(analysis_data, dict):
                semantic_context_summary = analysis_data.get("semantic_context_summary") or {}
                context["semantic_context_summary"] = semantic_context_summary
                context["table_schemas"] = analysis_data.get("table_schemas") or []
                context["logical_tables"] = analysis_data.get("logical_tables") or []
                context["profiling"] = analysis_data.get("profiling") or {}
        except Exception:
            pass

    if snapshot.semantic_hints_uri and "semantic_context_summary" not in context:
        try:
            hints_data = await object_storage_service.read_json(snapshot.semantic_hints_uri)
            if isinstance(hints_data, dict):
                context["semantic_context_summary"] = hints_data.get("semantic_context_summary") or {}
        except Exception:
            pass

    if _is_empty_semantic_context_summary(context.get("semantic_context_summary")):
        hint_result = await db.execute(
            select(SemanticHintSet).where(
                SemanticHintSet.project_id == snapshot.project_id,
                SemanticHintSet.snapshot_id == snapshot.id,
            )
        )
        context["semantic_context_summary"] = _semantic_context_from_hint_rows(
            list(hint_result.scalars().all())
        )

    if "semantic_context_summary" not in context:
        context["semantic_context_summary"] = {
            "field_meanings": [],
            "enum_constraints": [],
            "quality_issues": [],
        }

    return context


async def _start_modeling_session_runtime(
    session: OntologyModelingSession,
    ontology: OntologyModel,
    source_analysis_context: Dict[str, Any],
    current_user: User,
) -> Dict[str, Any]:
    """生成本体建模 AI 工作台启动目标。"""
    runtime_id = f"ontology-session-{session.session_id[:12]}"
    return {
        "runtime_id": runtime_id,
        "runtime_type": "ai-workbench",
        "status_path": "",
        "websocket_path": "",
        "boundary": {
            "role": "ontology-modeling",
            "stage_scope": "modeling",
            "is_primary_entrypoint": True,
            "description": "本体建模 AI 工作台目标",
            "recommended_usage": "通过统一 Harness 工作台执行本体建模",
            "workbench_target": {
                "module": "ontology_modeling",
                "project_id": session.project_id,
                "execution_context": {
                    "source": "ontology.modeling_session",
                    "module": "ontology_modeling",
                    "project_id": session.project_id,
                    "intent": "基于建模会话上下文生成本体模型",
                    "params": {
                        "session_id": session.session_id,
                        "datasource_id": session.datasource_id,
                        "ontology_id": ontology.id,
                        "namespace": ontology.namespace,
                        "source_analysis_context": source_analysis_context,
                    },
                    "current_user_id": current_user.id,
                },
            },
        },
    }


async def _serialize_modeling_session_response(
    db: AsyncSession,
    session: OntologyModelingSession,
) -> Dict[str, Any]:
    """序列化建模会话为 API 响应格式。"""
    context_json = dict(session.context_json or {})
    source_analysis_summary = context_json.get("source_analysis_summary") or {}

    ontology_summary: Dict[str, Any] = {}
    if session.ontology_id:
        ontology = await _get_ontology_or_404(db, session.project_id, session.ontology_id)
        repo = OntologyRepository(db)
        summary = await repo.get_model_summary(project_id=session.project_id, ontology_id=ontology.id)
        ontology_summary = {
            "ontology_id": ontology.id,
            "namespace": ontology.namespace,
            "version": ontology.version,
            "status": ontology.status,
            "class_count": summary.get("entity_count", 0),
            "attribute_count": summary.get("attribute_count", 0),
            "relationship_count": summary.get("relationship_count", 0),
            "confidence": ontology.confidence,
            "updated_at": ontology.updated_at.isoformat() if ontology.updated_at else None,
        }

    snapshot_summary = {
        "snapshot_id": session.snapshot_id,
        "bundle_id": context_json.get("bundle_id"),
        "recommended_next_action": context_json.get("recommended_next_action"),
    }

    return {
        "session_id": session.session_id,
        "project_id": session.project_id,
        "snapshot_id": session.snapshot_id,
        "datasource_id": session.datasource_id,
        "ontology_id": session.ontology_id,
        "entry_mode": session.entry_mode,
        "status": session.status,
        "knowledge_overlay_enabled": session.knowledge_overlay_enabled,
        "context_json": context_json,
        "created_by": session.created_by,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "updated_at": session.updated_at.isoformat() if session.updated_at else None,
        "snapshot_summary": snapshot_summary,
        "source_analysis_summary": source_analysis_summary,
        "ontology_summary": ontology_summary,
        "runtime_id": context_json.get("runtime_id"),
        "runtime_type": context_json.get("runtime_type"),
        "runtime_status": context_json.get("runtime_status"),
        "runtime_status_path": context_json.get("runtime_status_path"),
        "runtime_websocket_path": context_json.get("runtime_websocket_path"),
        "runtime_state": context_json.get("runtime_state"),
    }


def _score_with_semantic_context(
    item: Any,
    keywords: List[str],
    aliases: List[str],
) -> float:
    """根据语义关键词计算知识项的相关性评分。"""
    score = 0.0
    search_text_parts: List[str] = []

    name_attrs = [
        "display_name", "canonical_name", "term", "name",
        "predicate", "definition", "description",
    ]
    for attr in name_attrs:
        val = getattr(item, attr, None)
        if isinstance(val, str) and val.strip():
            search_text_parts.append(val.strip())

    search_text_parts.extend([a for a in aliases if isinstance(a, str) and a.strip()])
    search_text = " ".join(search_text_parts).lower()

    for kw in keywords:
        if kw.lower() in search_text:
            score += 1.0

    if hasattr(item, "is_core") and item.is_core:
        score += 0.5
    if hasattr(item, "confidence") and item.confidence:
        score += float(item.confidence) * 0.01

    return score

