"""业务问题层服务 — 问题生成、治理、验证、评测。"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select, delete, update, func
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.state import InstanceState
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.log_config import get_logger
from app.models.business_question import (
    BusinessQuestionSet,
    BusinessQuestion,
    BusinessQuestionEvidence,
    OntologyQuestionValidation,
    OntologyQuestionReference,
    QuestionEvaluationRun,
    QuestionEvaluationItem,
)
from app.models import OntologyModel
from app.schemas.business_question import (
    QuestionGenerateRequest,
    QuestionGenerateResponse,
    QuestionItemDTO,
    QuestionCreateRequest,
    QuestionUpdateRequest,
    QuestionResponse,
    QuestionSetCurateRequest,
    QuestionSetCurateResponse,
    QuestionSetResponse,
    OntologyQuestionValidateRequest,
    OntologyQuestionValidateResponse,
    ValidationResultItemDTO,
    QuestionEvidenceResponse,
    EvaluationRunRequest,
    EvaluationRunResponse,
    EvaluationItemResponse,
)

logger = get_logger(__name__)

QUESTION_ID_PREFIX = "bq"
SET_ID_PREFIX = "bqs"
EVIDENCE_ID_PREFIX = "bqe"
VALIDATION_ID_PREFIX = "oqv"
EVAL_RUN_ID_PREFIX = "qer"
EVAL_ITEM_ID_PREFIX = "qei"


def _is_loaded(obj, attr_name: str) -> bool:
    """检查 SQLAlchemy relationship 是否已加载，避免触发 lazy load。"""
    from sqlalchemy import inspect
    insp = inspect(obj)
    return attr_name not in insp.unloaded


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _question_to_dto(q: BusinessQuestion) -> QuestionResponse:
    extraction_job_ids: List[int] = []
    if _is_loaded(q, "evidences"):
        for evidence in q.evidences or []:
            if getattr(evidence, "source_type", None) != "knowledge_extraction_job":
                continue
            source_id = getattr(evidence, "source_id", None)
            try:
                extraction_job_ids.append(int(source_id))
            except (TypeError, ValueError):
                continue
        extraction_job_ids = sorted(set(extraction_job_ids))

    return QuestionResponse(
        id=q.id,
        question_id=q.question_id,
        project_id=q.project_id,
        question_set_id=q.question_set_id,
        question_set_name=None if not _is_loaded(q, 'question_set') else (q.question_set.name if q.question_set else None),
        title=q.title,
        question_text=q.question_text,
        question_type=q.question_type,
        complexity_level=q.complexity_level,
        scenario_type=q.scenario_type,
        priority=q.priority,
        status=q.status,
        origin=q.origin,
        confidence_score=q.confidence_score,
        evidence_summary=q.evidence_summary,
        expected_answer_shape=q.expected_answer_shape or {},
        expected_entities=q.expected_entities or [],
        expected_relations=q.expected_relations or [],
        expected_attributes=q.expected_attributes or [],
        expected_datasources=q.expected_datasources or [],
        notes=q.notes,
        extraction_job_ids=extraction_job_ids,
        extraction_task_ids=extraction_job_ids,
        created_by=q.created_by,
        reviewed_by=q.reviewed_by,
        created_at=q.created_at,
        updated_at=q.updated_at,
    )


# ════════════════════════════════════════════
# 问题生成
# ════════════════════════════════════════════

async def generate_questions(
    db: AsyncSession,
    *,
    request: QuestionGenerateRequest,
    current_user_id: int | None,
    progress_callback: Optional[Any] = None,
) -> QuestionGenerateResponse:
    """生成候选业务问题。"""
    # 1. 创建问题集
    set_id = _new_id(SET_ID_PREFIX)
    question_set = BusinessQuestionSet(
        question_set_id=set_id,
        project_id=request.project_id,
        name=request.question_set_name,
        scope_type="candidate",
        target_module="knowledge_extraction",
        status="active",
        created_by=current_user_id if current_user_id else None,
    )
    db.add(question_set)
    await db.flush()

    # 2. 聚合输入上下文用于 LLM 生成
    context_summary = await _build_generation_context(db, request)

    # 3. 调用 LLM 生成候选问题
    candidates = await _call_llm_generate_questions(db, request, context_summary, progress_callback)

    # 4. 持久化问题与依据
    items: List[QuestionItemDTO] = []
    for cand in candidates:
        question = BusinessQuestion(
            question_id=_new_id(QUESTION_ID_PREFIX),
            project_id=request.project_id,
            question_set_id=question_set.id,
            title=cand.get("title", ""),
            question_text=cand.get("question_text", ""),
            question_type=cand.get("question_type", "analysis"),
            complexity_level=cand.get("complexity_level", "professional"),
            scenario_type=cand.get("scenario_type", "运营"),
            priority="medium",
            status="confirmed",
            origin="ai_generated",
            confidence_score=cand.get("confidence_score"),
            evidence_summary=cand.get("evidence_summary"),
            expected_entities=cand.get("expected_entities", []),
            expected_relations=cand.get("expected_relations", []),
            expected_attributes=cand.get("expected_attributes", []),
            expected_datasources=cand.get("expected_datasources", []),
            created_by=current_user_id if current_user_id else None,
        )
        db.add(question)
        await db.flush()

        # 依据
        if cand.get("source_refs"):
            for src in cand["source_refs"]:
                ev = BusinessQuestionEvidence(
                    evidence_id=_new_id(EVIDENCE_ID_PREFIX),
                    question_id=question.id,
                    source_type=src.get("source_type", "datasource_schema"),
                    source_id=src.get("source_id"),
                    datasource_id=src.get("datasource_id"),
                    logical_table_id=src.get("logical_table_id"),
                    document_id=src.get("document_id"),
                    knowledge_fragment_id=src.get("knowledge_fragment_id"),
                    entity_id=src.get("entity_id"),
                    relation_id=src.get("relation_id"),
                    confidence_score=src.get("confidence_score"),
                    note=src.get("note"),
                )
                db.add(ev)
        for job_id in request.knowledge_job_ids or []:
            ev = BusinessQuestionEvidence(
                evidence_id=_new_id(EVIDENCE_ID_PREFIX),
                question_id=question.id,
                source_type="knowledge_extraction_job",
                source_id=str(job_id),
                note="AI 生成业务问题时关联的知识提取任务",
            )
            db.add(ev)

        items.append(QuestionItemDTO(
            question_id=question.question_id,
            title=question.title,
            question_text=question.question_text,
            question_type=question.question_type,
            complexity_level=question.complexity_level,
            scenario_type=question.scenario_type,
            expected_entities=question.expected_entities or [],
            expected_relations=question.expected_relations or [],
            expected_attributes=question.expected_attributes or [],
            expected_datasources=question.expected_datasources or [],
            confidence_score=question.confidence_score,
            evidence_summary=question.evidence_summary,
        ))

    await db.commit()
    return QuestionGenerateResponse(
        question_set_id=set_id,
        scope_type="candidate",
        items=items,
    )


async def _build_generation_context(
    db: AsyncSession,
    request: QuestionGenerateRequest,
) -> str:
    """汇总问题生成所需上下文。"""
    parts: List[str] = []

    # 数据源 schema 摘要
    if request.datasource_ids:
        from app.models import DataSource
        result = await db.execute(
            select(DataSource).where(DataSource.id.in_(request.datasource_ids))
        )
        sources = result.scalars().all()
        for ds in sources:
            parts.append(f"数据源 [{ds.name}] 类型={ds.type}")
            config = ds.config or {}
            if config.get("tables"):
                parts.append(f"  表: {', '.join(str(t) for t in config['tables'][:30])}")

    # 知识提取结果摘要
    if request.knowledge_job_ids:
        from app.models import KnowledgeExtractionJob
        from app.models.knowledge_v2 import KnowledgeFlow, KnowledgeObject, KnowledgeRelation, KnowledgeRule, KnowledgeTerm
        result = await db.execute(
            select(KnowledgeExtractionJob).where(KnowledgeExtractionJob.id.in_(request.knowledge_job_ids))
        )
        jobs = result.scalars().all()
        for j in jobs:
            parts.append(f"知识提取任务 [{j.id}] 状态={j.status}")
            if j.result_counts_json:
                parts.append(f"  结果统计: {json.dumps(j.result_counts_json, ensure_ascii=False)[:800]}")
            if j.options_json:
                parts.append(f"  提取选项: {json.dumps(j.options_json, ensure_ascii=False)[:500]}")

        job_ids = [int(item) for item in request.knowledge_job_ids]

        object_result = await db.execute(
            select(KnowledgeObject).where(KnowledgeObject.created_from_job_id.in_(job_ids)).limit(30)
        )
        objects = list(object_result.scalars().all())
        if objects:
            parts.append("  抽取业务对象: " + "；".join(
                f"{item.display_name or item.canonical_name}: {(item.definition or '')[:80]}"
                for item in objects
            ))

        term_result = await db.execute(
            select(KnowledgeTerm).where(KnowledgeTerm.created_from_job_id.in_(job_ids)).limit(30)
        )
        terms = list(term_result.scalars().all())
        if terms:
            parts.append("  抽取业务术语: " + "；".join(
                f"{item.term}: {(item.definition or '')[:80]}"
                for item in terms
            ))

        rule_result = await db.execute(
            select(KnowledgeRule).where(KnowledgeRule.created_from_job_id.in_(job_ids)).limit(30)
        )
        rules = list(rule_result.scalars().all())
        if rules:
            parts.append("  抽取业务规则: " + "；".join(
                f"{item.name}: {(item.description or '')[:100]}"
                for item in rules
            ))

        relation_result = await db.execute(
            select(KnowledgeRelation).where(KnowledgeRelation.created_from_job_id.in_(job_ids)).limit(30)
        )
        relations = list(relation_result.scalars().all())
        if relations:
            parts.append("  抽取业务关系: " + "；".join(
                f"{item.subject_object_id}-{item.predicate}->{item.object_object_id}"
                for item in relations
            ))

        flow_result = await db.execute(
            select(KnowledgeFlow).where(KnowledgeFlow.created_from_job_id.in_(job_ids)).limit(20)
        )
        flows = list(flow_result.scalars().all())
        if flows:
            parts.append("  抽取业务流程: " + "；".join(
                f"{item.name}: {(item.description or '')[:100]}"
                for item in flows
            ))

    # 文档摘要
    if request.document_ids:
        from app.models import File
        result = await db.execute(
            select(File).where(File.id.in_(request.document_ids))
        )
        files = result.scalars().all()
        for f in files:
            parts.append(f"文档 [{f.file_name}]")

    return "\n".join(parts) if parts else "暂无额外上下文"


async def _call_llm_generate_questions(
    db: AsyncSession,
    request: QuestionGenerateRequest,
    context_summary: str,
    progress_callback: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """调用 LLM 生成结构化候选问题。"""
    from utils.llm.manager import LLMManager, LLMRequest

    llm_manager = LLMManager()
    await llm_manager.initialize()

    if not llm_manager._clients:
        logger.warning("没有可用的大模型，跳过 LLM 生成问题")
        return []

    variables = {
        "limit": request.limit,
        "target_scenarios": ', '.join(request.target_scenarios) if request.target_scenarios else '运营/供应链/财务',
        "complexity_levels": ', '.join(request.complexity_levels) if request.complexity_levels else 'simple/professional/complex',
        "user_instruction_line": '用户指令: ' + request.user_instruction if request.user_instruction else '',
        "context_summary": context_summary,
    }
    from services.prompt_resolver import PromptResolver

    resolution = await PromptResolver(db).resolve(
        prompt_key="business_question.generate",
        module="business_question",
        scene="generate",
        node_name="generate_business_questions",
        project_id=request.project_id,
        variables=variables,
        fallback=None,
    )
    system_prompt = resolution.system_prompt
    user_prompt = resolution.user_prompt

    try:
        # 使用统一 Harness LLM 流式调用
        from services.ai_runtime.streaming_llm import streaming_llm_chat
        from utils.llm.manager import LLMRequest

        llm_result = await streaming_llm_chat(
            llm_manager=llm_manager,
            request=LLMRequest(
                prompt=user_prompt,
                system_prompt=system_prompt,
                temperature=0.3,
                max_tokens=8000,
                metadata={"prompt_key": resolution.prompt_key},
            ),
            tool_key="generate_business_questions",
            progress_callback=progress_callback,
        )
        accumulated_content = getattr(llm_result, "content", "") or ""

        # 提取 JSON
        json_start = accumulated_content.find("[")
        json_end = accumulated_content.rfind("]") + 1
        if json_start >= 0 and json_end > json_start:
            json_str = accumulated_content[json_start:json_end]
            candidates = json.loads(json_str)
            if isinstance(candidates, list):
                return candidates
        logger.warning(f"LLM 返回的内容无法解析为 JSON 数组: {accumulated_content[:200]}")
        return []
    except Exception as e:
        logger.error(f"生成问题异常: {e}")
        return []


# ════════════════════════════════════════════
# 问题治理
# ════════════════════════════════════════════

async def list_questions(
    db: AsyncSession,
    *,
    project_id: int,
    question_set_id: Optional[int] = None,
    question_set_ref: Optional[str] = None,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    scenario_type: Optional[str] = None,
    complexity_level: Optional[str] = None,
    offset: int = 0,
    limit: int = 50,
) -> List[BusinessQuestion]:
    """查找问题列表。"""
    q = select(BusinessQuestion).options(selectinload(BusinessQuestion.question_set)).where(BusinessQuestion.project_id == project_id)
    if question_set_id:
        q = q.where(BusinessQuestion.question_set_id == question_set_id)
    if question_set_ref:
        s_result = await db.execute(
            select(BusinessQuestionSet.id).where(BusinessQuestionSet.question_set_id == question_set_ref)
        )
        s_id = s_result.scalar_one_or_none()
        if s_id:
            q = q.where(BusinessQuestion.question_set_id == s_id)
    if status:
        q = q.where(BusinessQuestion.status == status)
    if priority:
        q = q.where(BusinessQuestion.priority == priority)
    if scenario_type:
        q = q.where(BusinessQuestion.scenario_type == scenario_type)
    if complexity_level:
        q = q.where(BusinessQuestion.complexity_level == complexity_level)
    q = q.order_by(BusinessQuestion.priority.desc(), BusinessQuestion.created_at.desc())
    q = q.offset(offset).limit(limit)
    result = await db.execute(q)
    return list(result.scalars().all())


async def count_questions(
    db: AsyncSession,
    *,
    project_id: int,
    question_set_id: Optional[int] = None,
    question_set_ref: Optional[str] = None,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    scenario_type: Optional[str] = None,
    complexity_level: Optional[str] = None,
) -> int:
    """Return the total matching business questions for pagination metadata."""
    q = select(func.count()).select_from(BusinessQuestion).where(BusinessQuestion.project_id == project_id)
    if question_set_id:
        q = q.where(BusinessQuestion.question_set_id == question_set_id)
    if question_set_ref:
        s_result = await db.execute(
            select(BusinessQuestionSet.id).where(BusinessQuestionSet.question_set_id == question_set_ref)
        )
        s_id = s_result.scalar_one_or_none()
        if s_id:
            q = q.where(BusinessQuestion.question_set_id == s_id)
    if status:
        q = q.where(BusinessQuestion.status == status)
    if priority:
        q = q.where(BusinessQuestion.priority == priority)
    if scenario_type:
        q = q.where(BusinessQuestion.scenario_type == scenario_type)
    if complexity_level:
        q = q.where(BusinessQuestion.complexity_level == complexity_level)
    return int((await db.execute(q)).scalar_one() or 0)

async def create_question(
    db: AsyncSession,
    *,
    request: QuestionCreateRequest,
    current_user_id: int,
) -> BusinessQuestion:
    """手动新增业务问题。"""
    set_id = await _resolve_question_set_ref(db, request.project_id, request.question_set_id, request.question_set_ref)
    if set_id is None:
        set_id = await _ensure_default_question_set(
            db,
            request.project_id,
            current_user_id,
            question_set_name=request.question_set_name,
        )

    question = BusinessQuestion(
        question_id=_new_id(QUESTION_ID_PREFIX),
        project_id=request.project_id,
        question_set_id=set_id,
        title=request.title,
        question_text=request.question_text,
        question_type=request.question_type,
        complexity_level=request.complexity_level,
        scenario_type=request.scenario_type,
        priority=request.priority,
        status="confirmed",
        origin=request.origin,
        expected_entities=request.expected_entities or [],
        expected_relations=request.expected_relations or [],
        expected_attributes=request.expected_attributes or [],
        expected_datasources=request.expected_datasources or [],
        notes=request.notes,
        created_by=current_user_id,
    )
    db.add(question)
    await db.commit()
    await db.refresh(question)
    return question


async def update_question(
    db: AsyncSession,
    *,
    project_id: int,
    question_id: str,
    request: QuestionUpdateRequest,
) -> Optional[BusinessQuestion]:
    """编辑业务问题。"""
    result = await db.execute(
        select(BusinessQuestion).where(
            BusinessQuestion.project_id == project_id,
            BusinessQuestion.question_id == question_id,
        )
    )
    question = result.scalar_one_or_none()
    if not question:
        return None

    updates = request.model_dump(exclude_unset=True, exclude_none=True)
    updates.pop("project_id", None)
    for field, value in updates.items():
        setattr(question, field, value)
    await db.commit()
    await db.refresh(question)
    return question


async def delete_question(db: AsyncSession, *, project_id: int, question_id: str) -> bool:
    """删除业务问题。"""
    result = await db.execute(
        select(BusinessQuestion).where(
            BusinessQuestion.project_id == project_id,
            BusinessQuestion.question_id == question_id,
        )
    )
    question = result.scalar_one_or_none()
    if not question:
        return False
    await db.delete(question)
    await db.commit()
    return True


async def curate_question_set(
    db: AsyncSession,
    *,
    question_set_ref: str,
    request: QuestionSetCurateRequest,
    current_user_id: int,
) -> QuestionSetCurateResponse:
    """批量治理问题集。"""
    # 查找源问题集
    s_result = await db.execute(
        select(BusinessQuestionSet).where(BusinessQuestionSet.question_set_id == question_set_ref)
    )
    source_set = s_result.scalar_one_or_none()
    if not source_set:
        raise ValueError(f"问题集不存在: {question_set_ref}")

    # 确认问题
    if request.confirm_ids:
        await db.execute(
            update(BusinessQuestion)
            .where(BusinessQuestion.question_id.in_(request.confirm_ids))
            .values(status="confirmed")
        )

    # 归档问题
    if request.archive_ids:
        await db.execute(
            update(BusinessQuestion)
            .where(BusinessQuestion.question_id.in_(request.archive_ids))
            .values(status="archived")
        )

    # 标记核心问题
    if request.core_ids:
        await db.execute(
            update(BusinessQuestion)
            .where(BusinessQuestion.question_id.in_(request.core_ids))
            .values(priority="core")
        )

    # 更新优先级
    if request.priority_updates:
        for qid, prio in request.priority_updates.items():
            await db.execute(
                update(BusinessQuestion)
                .where(BusinessQuestion.question_id == qid)
                .values(priority=prio)
            )

    # 派生确认集
    confirmed_set: Optional[QuestionSetResponse] = None
    if request.create_confirmed_set:
        new_set = BusinessQuestionSet(
            question_set_id=_new_id(SET_ID_PREFIX),
            project_id=source_set.project_id,
            name=request.confirmed_set_name or "建模验证核心问题集",
            scope_type="confirmed",
            target_module="ontology_modeling",
            status="active",
            created_by=current_user_id,
        )
        db.add(new_set)
        await db.flush()
        # 把已确认的问题复制到新集（通过直接改 set_id 来实现 —— 迁移）
        if request.confirm_ids:
            await db.execute(
                update(BusinessQuestion)
                .where(BusinessQuestion.question_id.in_(request.confirm_ids))
                .values(question_set_id=new_set.id, status="confirmed")
            )
        confirmed_set = QuestionSetResponse(
            id=new_set.id,
            question_set_id=new_set.question_set_id,
            project_id=new_set.project_id,
            name=new_set.name,
            description=new_set.description,
            scope_type=new_set.scope_type,
            target_module=new_set.target_module,
            version=new_set.version,
            status=new_set.status,
            created_by=new_set.created_by,
            created_at=new_set.created_at,
            updated_at=new_set.updated_at,
        )

    await db.commit()

    return QuestionSetCurateResponse(
        source_set_ref=source_set.question_set_id,
        confirmed_count=len(request.confirm_ids),
        archived_count=len(request.archive_ids),
        core_count=len(request.core_ids),
        confirmed_set=confirmed_set,
    )


async def _resolve_question_set_ref(db, project_id, set_id, set_ref):
    if set_id:
        return set_id
    if set_ref:
        result = await db.execute(
            select(BusinessQuestionSet.id).where(
                BusinessQuestionSet.question_set_id == set_ref,
                BusinessQuestionSet.project_id == project_id,
            )
        )
        row = result.scalar_one_or_none()
        if row:
            return row
    return None


async def _ensure_default_question_set(db, project_id, user_id, question_set_name=None):
    normalized_name = str(question_set_name or "").strip()
    filters = [
        BusinessQuestionSet.project_id == project_id,
        BusinessQuestionSet.scope_type == "candidate",
    ]
    if normalized_name:
        filters.append(BusinessQuestionSet.name == normalized_name)
    result = await db.execute(
        select(BusinessQuestionSet).where(
            *filters,
        ).order_by(BusinessQuestionSet.created_at.desc()).limit(1)
    )
    existing = result.scalar_one_or_none()
    if existing:
        return existing.id
    s = BusinessQuestionSet(
        question_set_id=_new_id(SET_ID_PREFIX),
        project_id=project_id,
        name=normalized_name or "候选业务问题集",
        scope_type="candidate",
        status="active",
        created_by=user_id,
    )
    db.add(s)
    await db.flush()
    return s.id


# ════════════════════════════════════════════
# 问题验证
# ════════════════════════════════════════════

async def validate_ontology_against_questions(
    db: AsyncSession,
    *,
    request: OntologyQuestionValidateRequest,
    current_user_id: int,
) -> OntologyQuestionValidateResponse:
    """验证本体模型是否可回答问题集。"""
    # 1. 读取本体模型
    ontology = await _fetch_ontology_version(db, request.ontology_version_id)
    if not ontology:
        raise ValueError(f"本体版本不存在: {request.ontology_version_id}")

    # 2. 读取问题列表
    questions = await _fetch_validation_questions(db, request)

    # 3. 提取当前模型的实体、关系、属性
    from services.ontology_repository import OntologyRepository
    from services.ontology_snapshot_service import OntologySnapshotService

    ontology_snapshot = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
        project_id=request.project_id,
        ontology_id=ontology.id,
    )
    model_elements = _extract_ontology_elements(ontology_snapshot)

    # 4. 默认只验证与当前模型相关的已确认/核心问题，避免无关问题污染结论。
    relevance_meta = {"total_candidates": len(questions), "eligible_candidates": len(questions), "filtered_out": 0}
    if request.relevance_only and not request.target_question_ids:
        questions, relevance_meta = await _filter_relevant_validation_questions(
            questions,
            model_elements,
            limit=request.limit,
            relevance_threshold=request.relevance_threshold,
        )

    await db.execute(
        delete(OntologyQuestionValidation).where(
            OntologyQuestionValidation.project_id == request.project_id,
            OntologyQuestionValidation.ontology_version_id == request.ontology_version_id,
        )
    )

    # 5. 逐个问题验证。Harness/页面可提交结构化判断；缺省时再走 LLM 语义验证。
    items: List[ValidationResultItemDTO] = []
    stats = {"total": 0, "answerable": 0, "partially_answerable": 0, "not_answerable": 0, "ambiguous": 0}
    total_score = 0.0

    provided_items = {
        str(item.question_id): item
        for item in (request.validation_items or [])
        if getattr(item, "question_id", None)
    }
    invalid_provided = [
        item.question_id
        for item in provided_items.values()
        if item.validation_status == "answerable" and not item.evidence_path
    ]
    if invalid_provided:
        raise ValueError(f"业务问题标记为可回答时必须提供 evidence_path: {', '.join(invalid_provided)}")
    # 统一走 Harness：后端不再调用 LLM 判断可回答性。没有 Harness Agent 提交的
    # validation_items 时直接报错，避免「REST 直连裸 LLM」这条非确定性旁路再次出现。
    if not provided_items:
        raise ValueError(
            "缺少 validation_items。业务问题验证已统一由 AI 工作台（Harness）完成，"
            "请通过工作台触发「验证业务问题」并提交结构化判断后再落库。"
        )

    for q in questions:
        provided = provided_items.get(q.question_id)
        result = provided if provided is not None else _validate_single_question(q, model_elements)
        validation = OntologyQuestionValidation(
            validation_id=_new_id(VALIDATION_ID_PREFIX),
            project_id=request.project_id,
            ontology_version_id=request.ontology_version_id,
            question_set_id=q.question_set_id,
            question_id=q.id,
            validation_status=result.validation_status,
            answerability_score=result.answerability_score,
            coverage_score=result.coverage_score,
            missing_entities=result.missing_entities,
            missing_relations=result.missing_relations,
            missing_attributes=result.missing_attributes,
            ambiguity_notes=result.ambiguity_notes,
            evidence_path=result.evidence_path,
            suggested_repairs=result.suggested_repairs,
            validated_by="tool",
        )
        db.add(validation)
        items.append(result)
        stats["total"] += 1
        stats[result.validation_status] = stats.get(result.validation_status, 0) + 1
        total_score += result.answerability_score

    await _sync_question_references_from_validation_results(
        db,
        project_id=request.project_id,
        ontology_id=request.ontology_version_id,
        questions=questions,
        validation_items=items,
        current_user_id=current_user_id,
    )

    stats["average_score"] = round(total_score / max(stats["total"], 1), 1)
    stats["relevance"] = relevance_meta

    await db.commit()

    return OntologyQuestionValidateResponse(
        summary=stats,
        items=items,
    )


def _validation_question_reference_groups(
    question_by_public_id: dict[str, Any],
    validation_items: Sequence[Any],
) -> list[dict[str, Any]]:
    """Collapse validation evidence by target while retaining every distinct source."""
    groups: dict[tuple[int, str, str, str], dict[str, Any]] = {}
    for item in validation_items:
        question = question_by_public_id.get(getattr(item, "question_id", ""))
        if not question or not getattr(question, "id", None):
            continue
        for evidence in getattr(item, "evidence_path", None) or []:
            ref = _question_reference_from_evidence(evidence)
            if not ref:
                continue
            key = (int(question.id), ref["target_type"], ref["target_key"], ref["support_role"])
            group = groups.setdefault(key, {
                "question_id": int(question.id),
                "question_public_id": getattr(item, "question_id", ""),
                "target_type": ref["target_type"],
                "target_key": ref["target_key"],
                "support_role": ref["support_role"],
                "validation_statuses": set(),
                "missing_reasons": [],
                "evidence_refs": [],
                "evidence_types": [],
                "evidence_keys": set(),
                "scores": [],
                "ambiguity_notes": [],
            })
            group["validation_statuses"].add(ref["validation_status"])
            missing_reason = ref.get("missing_reason")
            if missing_reason and missing_reason not in group["missing_reasons"]:
                group["missing_reasons"].append(missing_reason)
            evidence_key = json.dumps(evidence, ensure_ascii=False, sort_keys=True, default=str)
            if evidence_key not in group["evidence_keys"]:
                group["evidence_keys"].add(evidence_key)
                group["evidence_refs"].append(evidence)
            evidence_type = str(evidence.get("type") or "").strip()
            if evidence_type and evidence_type not in group["evidence_types"]:
                group["evidence_types"].append(evidence_type)
            score = float(getattr(item, "coverage_score", 0) or getattr(item, "answerability_score", 0) or 0)
            group["scores"].append(score)
            note = str(getattr(item, "ambiguity_notes", "") or "").strip()
            if note and note not in group["ambiguity_notes"]:
                group["ambiguity_notes"].append(note)
    result: list[dict[str, Any]] = []
    for group in groups.values():
        statuses = group.pop("validation_statuses")
        group.pop("evidence_keys", None)
        missing_reasons = group.pop("missing_reasons", [])
        scores = group.pop("scores", [])
        notes = group.pop("ambiguity_notes", [])
        result.append({
            **group,
            "validation_status": "missing" if statuses == {"missing"} else "supported",
            "missing_reason": missing_reasons[0] if missing_reasons else None,
            "confidence": max(scores or [0]),
            "reason": "；".join(notes) or None,
        })
    return result


async def _sync_question_references_from_validation_results(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    questions: Sequence[BusinessQuestion],
    validation_items: Sequence[ValidationResultItemDTO],
    current_user_id: int,
) -> None:
    """将业务问题验证依据链路投影为本体问题引用事实源，同时保留全部证据来源。"""
    question_by_public_id = {q.question_id: q for q in questions}
    question_db_ids = [q.id for q in questions if getattr(q, "id", None)]
    if not question_db_ids:
        return

    await db.execute(
        delete(OntologyQuestionReference).where(
            OntologyQuestionReference.project_id == project_id,
            OntologyQuestionReference.ontology_id == ontology_id,
            OntologyQuestionReference.question_id.in_(question_db_ids),
            OntologyQuestionReference.source == "validation",
        )
    )

    for group in _validation_question_reference_groups(question_by_public_id, validation_items):
        existing = (
            await db.execute(
                select(OntologyQuestionReference).where(
                    OntologyQuestionReference.project_id == project_id,
                    OntologyQuestionReference.ontology_id == ontology_id,
                    OntologyQuestionReference.question_id == group["question_id"],
                    OntologyQuestionReference.target_type == group["target_type"],
                    OntologyQuestionReference.target_key == group["target_key"],
                    OntologyQuestionReference.support_role == group["support_role"],
                )
            )
        ).scalar_one_or_none()
        row = existing or OntologyQuestionReference(
            project_id=project_id,
            ontology_id=ontology_id,
            question_id=group["question_id"],
            target_type=group["target_type"],
            target_key=group["target_key"],
            support_role=group["support_role"],
            created_by=current_user_id,
        )
        row.validation_status = group["validation_status"]
        row.missing_reason = group["missing_reason"]
        row.evidence_refs = group["evidence_refs"]
        row.confidence = group["confidence"]
        row.source = "validation"
        row.reason = group["reason"]
        row.metadata_json = {
            "validation_status": group["validation_status"],
            "question_id": group["question_public_id"],
            "evidence_types": group["evidence_types"],
            "evidence_count": len(group["evidence_refs"]),
        }
        if not existing:
            db.add(row)

def _question_reference_from_evidence(evidence: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(evidence, dict):
        return None
    status = str(evidence.get("status") or "").lower()
    is_missing = status == "missing" or str(evidence.get("type") or "").startswith("缺失")
    validation_status = "missing" if is_missing else "supported"
    missing_reason = str(evidence.get("title") or evidence.get("reason") or "").strip() if is_missing else None

    entity = str(evidence.get("entity") or "").strip()
    attribute = str(evidence.get("attribute") or "").strip()
    relation = str(evidence.get("relation") or "").strip()

    if attribute:
        target_key = f"{entity}.{attribute}" if entity else attribute
        return {
            "target_type": "attribute",
            "target_key": target_key,
            "support_role": "required_attribute",
            "validation_status": validation_status,
            "missing_reason": missing_reason,
        }
    if relation:
        return {
            "target_type": "relation",
            "target_key": relation,
            "support_role": "required_relation",
            "validation_status": validation_status,
            "missing_reason": missing_reason,
        }
    if entity:
        return {
            "target_type": "object",
            "target_key": entity,
            "support_role": "required_object",
            "validation_status": validation_status,
            "missing_reason": missing_reason,
        }
    return None


async def _fetch_ontology_version(db, version_id):
    result = await db.execute(
        select(OntologyModel).where(OntologyModel.id == version_id)
    )
    return result.scalar_one_or_none()


async def _fetch_validation_questions(db, request):
    q = select(BusinessQuestion).where(
        BusinessQuestion.project_id == request.project_id,
    )
    if request.question_set_id:
        q = q.where(BusinessQuestion.question_set_id == request.question_set_id)
    if request.question_set_ref:
        s_result = await db.execute(
            select(BusinessQuestionSet.id).where(BusinessQuestionSet.question_set_id == request.question_set_ref)
        )
        s_id = s_result.scalar_one_or_none()
        if s_id:
            q = q.where(BusinessQuestion.question_set_id == s_id)
    if request.target_question_ids:
        q = q.where(BusinessQuestion.question_id.in_(request.target_question_ids))
    if request.relevance_only and not request.target_question_ids:
        q = q.where(BusinessQuestion.status.in_(["confirmed"]))
    q = q.order_by(
        BusinessQuestion.priority.desc(),
        BusinessQuestion.updated_at.desc(),
    ).limit(max(int(request.limit or 30) * 4, int(request.limit or 30)))
    result = await db.execute(q)
    return list(result.scalars().all())


def _ontology_description(model_elements: dict) -> str:
    """将本体模型元素组装为一段可供向量化检索的自然语言描述。"""
    parts: List[str] = []
    entities = sorted(model_elements.get("entities") or [])
    if entities:
        parts.append("实体：" + "、".join(entities))
    alias_map = model_elements.get("entity_aliases") or {}
    for entity in entities:
        aliases = alias_map.get(entity, set())
        if aliases:
            parts.append(f"{entity}（别名：{'、'.join(sorted(aliases))}）")
    relation_map = model_elements.get("relations") or {}
    for name, info in sorted((relation_map or {}).items()):
        if isinstance(info, dict):
            parts.append(f"关系 {name}：{info.get('from','')} → {info.get('to','')}")
        else:
            parts.append(f"关系：{name}")
    source_terms = sorted(model_elements.get("source_terms") or [])
    if source_terms:
        parts.append("数据源术语：" + "、".join(source_terms[:30]))
    return "。".join(parts)


async def _filter_relevant_validation_questions(
    questions: Sequence[BusinessQuestion],
    model_elements: dict,
    *,
    limit: int = 30,
    relevance_threshold: float = 0.35,
) -> Tuple[List[BusinessQuestion], Dict[str, Any]]:
    """用向量相似度筛出与当前本体模型语义相关的问题。

    将本体模型描述与每条业务问题文本分别做 embedding，计算余弦相似度，
    按相似度排序取 top-N，避免 token 硬匹配无法处理同义词或中文表达的缺陷。
    """
    import numpy as np
    from services.memory.embedder import RemoteConfiguredEmbedder

    if not questions:
        return [], {"total_candidates": 0, "eligible_candidates": 0, "selected": 0,
                     "filtered_out": 0, "mode": "vector_similarity"}

    total_candidates = len(questions)
    eligible_questions = [
        question
        for question in questions
        if str(getattr(question, "status", "") or "").lower() == "confirmed"
    ]
    questions = eligible_questions
    if not questions:
        return [], {"total_candidates": total_candidates, "eligible_candidates": 0, "selected": 0,
                    "filtered_out": total_candidates, "mode": "confirmed_filter"}

    ontology_text = _ontology_description(model_elements)
    if not ontology_text.strip():
        selected = list(questions)[:limit]
        return selected, {
            "total_candidates": total_candidates, "eligible_candidates": len(questions),
            "selected": len(selected), "filtered_out": max(total_candidates - len(selected), 0),
            "mode": "empty_ontology",
        }

    # 为每条问题构造文本
    question_texts: List[str] = []
    for q in questions:
        parts = [q.title or "", q.question_text or ""]
        if q.expected_entities:
            parts.append("涉及：" + ", ".join(q.expected_entities))
        if q.scenario_type:
            parts.append(f"场景：{q.scenario_type}")
        question_texts.append("。".join(p for p in parts if p))

    try:
        embedder = RemoteConfiguredEmbedder()
        all_texts = [ontology_text] + question_texts
        embeddings = await embedder.embed(all_texts)
        if not embeddings or len(embeddings) < 2:
            # embedding 不可用时回退为全量返回
            selected = list(questions)[:limit]
            return selected, {
                "total_candidates": total_candidates, "eligible_candidates": len(questions),
                "selected": len(selected), "filtered_out": max(total_candidates - len(selected), 0),
                "mode": "embedding_unavailable",
            }

        ontology_vec = np.array(embeddings[0], dtype=np.float64)
        question_vecs = np.array(embeddings[1:], dtype=np.float64)

        # 余弦相似度
        ont_norm = np.linalg.norm(ontology_vec)
        q_norms = np.linalg.norm(question_vecs, axis=1)
        denom = ont_norm * q_norms
        denom = np.where(denom == 0, 1e-8, denom)
        similarities = np.dot(question_vecs, ontology_vec) / denom

        ranked = []
        for i, q in enumerate(questions):
            sim = float(similarities[i])
            if sim >= relevance_threshold:
                # core/high 优先级问题轻微提权
                if (q.priority or "").lower() in {"core", "high"}:
                    sim += 0.02
                ranked.append((sim, q))

        ranked.sort(key=lambda x: x[0], reverse=True)
        selected = [q for _, q in ranked[:limit]]
        return selected, {
            "total_candidates": total_candidates,
            "eligible_candidates": len(questions),
            "selected": len(selected),
            "filtered_out": max(total_candidates - len(selected), 0),
            "threshold": relevance_threshold,
            "avg_similarity": round(float(np.mean(similarities)), 4),
            "mode": "vector_similarity",
        }
    except Exception:
        logger.exception("Vector-based relevance filter failed, falling back to returning all questions")
        selected = list(questions)[:limit]
        return selected, {
            "total_candidates": total_candidates, "eligible_candidates": len(questions),
            "selected": len(selected), "filtered_out": max(total_candidates - len(selected), 0),
            "mode": "vector_fallback",
        }


def _extract_ontology_elements(model: dict) -> dict:
    """从本体模型中提取可用元素。"""
    model = model or {}
    classes = model.get("classes", [])
    relationships = model.get("relationships", [])

    entities = set()
    entity_aliases: Dict[str, set] = {}
    entity_attrs: Dict[str, set] = {}
    source_terms = set()
    for cls in classes:
        name = cls.get("class_name", cls.get("name", ""))
        if name:
            entities.add(name)
            aliases = {
                cls.get("class_alias"),
                cls.get("alias"),
                cls.get("display_name"),
                cls.get("description"),
            }
            entity_aliases[name] = {a for a in aliases if a}
            source_terms.update(cls.get("source_tables") or [])
            attrs = cls.get("attributes", [])
            attr_terms = set()
            for a in attrs:
                if not isinstance(a, dict):
                    continue
                attr_terms.update([
                    a.get("attribute_name"),
                    a.get("name"),
                    a.get("attribute_alias"),
                    a.get("alias"),
                    a.get("display_name"),
                    a.get("source_field"),
                    a.get("source_column"),
                ])
            entity_attrs[name] = {term for term in attr_terms if term}

    relations = {}
    for rel in relationships:
        relation_names = [
            rel.get("relationship_key"),
            rel.get("relation_key"),
            rel.get("edge_name"),
            rel.get("relation_name"),
            rel.get("name"),
            rel.get("predicate_en"),
            rel.get("predicate_zh"),
        ]
        src = rel.get("from") or rel.get("from_class") or rel.get("source") or rel.get("source_entity") or rel.get("source_class") or ""
        tgt = rel.get("to") or rel.get("to_class") or rel.get("target") or rel.get("target_entity") or rel.get("target_class") or ""
        for rel_name in relation_names:
            rel_key = str(rel_name or "").strip()
            if rel_key:
                relations[rel_key] = {"from": src, "to": tgt}

    return {
        "entities": entities,
        "entity_aliases": entity_aliases,
        "entity_attrs": entity_attrs,
        "relations": relations,
        "source_terms": source_terms,
    }


def _build_validation_evidence_path(
    question: BusinessQuestion,
    model_elements: dict,
    llm_result: dict | None = None,
) -> list[dict[str, Any]]:
    """Build displayable validation evidence from model facts and LLM-provided evidence."""
    evidence_path: list[dict[str, Any]] = []
    raw_items = []
    if isinstance(llm_result, dict):
        raw_items = llm_result.get("evidence_path") or llm_result.get("evidence") or []
    if isinstance(raw_items, list):
        for item in raw_items:
            if isinstance(item, dict):
                evidence_path.append(item)
            elif item:
                evidence_path.append({"type": "依据", "title": str(item), "status": "found"})

    entities = set(model_elements.get("entities") or set())
    entity_attrs = model_elements.get("entity_attrs") or {}
    relations = model_elements.get("relations") or {}
    missing_entities = set((llm_result or {}).get("missing_entities") or [])
    missing_relations = set((llm_result or {}).get("missing_relations") or [])
    missing_attributes = set((llm_result or {}).get("missing_attributes") or [])

    for entity in getattr(question, "expected_entities", None) or []:
        if not entity:
            continue
        status = "missing" if entity in missing_entities or entity not in entities else "found"
        evidence_path.append({
            "type": "对象" if status == "found" else "缺失对象",
            "entity": entity,
            "title": f"对象「{entity}」" if status == "found" else f"缺失对象「{entity}」",
            "status": status,
        })

    for attribute in getattr(question, "expected_attributes", None) or []:
        if not attribute:
            continue
        attr_text = str(attribute)
        entity_name = ""
        attr_name = attr_text
        if "." in attr_text:
            entity_name, attr_name = attr_text.split(".", 1)
        matched_entity = entity_name
        found = False
        if entity_name:
            found = attr_name in set(entity_attrs.get(entity_name) or set())
        else:
            for candidate_entity, attrs in entity_attrs.items():
                if attr_name in set(attrs or set()):
                    matched_entity = candidate_entity
                    found = True
                    break
        status = "missing" if attr_text in missing_attributes or not found else "found"
        evidence_path.append({
            "type": "属性" if status == "found" else "缺失属性",
            "entity": matched_entity,
            "attribute": attr_name,
            "title": f"属性「{matched_entity + '.' if matched_entity else ''}{attr_name}」",
            "status": status,
        })

    for rel_name in getattr(question, "expected_relations", None) or []:
        if not rel_name:
            continue
        info = relations.get(rel_name) or {}
        status = "missing" if rel_name in missing_relations or rel_name not in relations else "found"
        evidence_path.append({
            "type": "已覆盖" if status == "found" else "缺失关系",
            "relation": rel_name,
            "from": info.get("from", ""),
            "to": info.get("to", ""),
            "title": f"关系「{rel_name}」",
            "status": status,
        })

    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in evidence_path:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _validate_single_question(
    question: BusinessQuestion,
    model_elements: dict,
) -> ValidationResultItemDTO:
    """对单体问题进行确定性兜底验证。业务问题验证已统一由 Harness Agent 完成，
    本函数只在 Agent 未对某题提交 structured validation 时提供 ambiguous 兜底，
    不再做任何 LLM 语义判断。
    """
    def _is_structurally_invalid_question() -> bool:
        text = f"{getattr(question, 'title', '') or ''} {getattr(question, 'question_text', '') or ''}".strip()
        compact = re.sub(r"\s+", "", text)
        if not compact:
            return True
        if re.fullmatch(r"[\d\W_]+", compact):
            return True
        return False

    if _is_structurally_invalid_question():
        return ValidationResultItemDTO(
            question_id=question.question_id,
            question_title=question.title,
            validation_status="not_answerable",
            answerability_score=0.0,
            coverage_score=0.0,
            missing_entities=[],
            missing_relations=[],
            missing_attributes=[],
            ambiguity_notes="问题文本为空或仅包含数字/符号，无法验证。",
            evidence_path=_build_validation_evidence_path(question, model_elements),
            suggested_repairs=["补充明确的业务问题文本后通过 AI 工作台重新验证"],
        )

    return ValidationResultItemDTO(
        question_id=question.question_id,
        question_title=question.title,
        validation_status="ambiguous",
        answerability_score=0.0,
        coverage_score=0.0,
        missing_entities=[],
        missing_relations=[],
        missing_attributes=[],
        ambiguity_notes="Harness Agent 未提供结构化验证判断，无法验证该业务问题是否可由当前本体回答。",
        evidence_path=_build_validation_evidence_path(question, model_elements),
        suggested_repairs=["通过 AI 工作台触发「验证业务问题」获取结构化判断"],
    )


async def get_validation_detail(
    db: AsyncSession,
    *,
    validation_id: str,
) -> Optional[OntologyQuestionValidation]:
    """获取单条验证详情。"""
    result = await db.execute(
        select(OntologyQuestionValidation)
        .options(selectinload(OntologyQuestionValidation.question))
        .where(OntologyQuestionValidation.validation_id == validation_id)
    )
    return result.scalar_one_or_none()


async def list_ontology_validations(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_version_id: Optional[int] = None,
    question_set_id: Optional[int] = None,
) -> List[OntologyQuestionValidation]:
    """查询验证结果列表。"""
    q = (
        select(OntologyQuestionValidation)
        .options(selectinload(OntologyQuestionValidation.question))
        .where(OntologyQuestionValidation.project_id == project_id)
    )
    if ontology_version_id:
        q = q.where(OntologyQuestionValidation.ontology_version_id == ontology_version_id)
    if question_set_id:
        q = q.where(OntologyQuestionValidation.question_set_id == question_set_id)
    q = q.order_by(OntologyQuestionValidation.validated_at.desc())
    result = await db.execute(q)
    latest_by_question: Dict[int, OntologyQuestionValidation] = {}
    latest_without_question: List[OntologyQuestionValidation] = []
    for validation in result.scalars().all():
        question_key = getattr(validation, "question_id", None)
        if question_key is None:
            latest_without_question.append(validation)
            continue
        if question_key not in latest_by_question:
            latest_by_question[question_key] = validation
    return [*latest_by_question.values(), *latest_without_question]


# ════════════════════════════════════════════
# 评测运行
# ════════════════════════════════════════════

async def run_evaluation(
    db: AsyncSession,
    *,
    request: EvaluationRunRequest,
    current_user_id: int,
) -> EvaluationRunResponse:
    """执行一次评测运行。

    业务问题验证已统一由 Harness 完成，本评测基于当前本体已落库的验证结果
    （OntologyQuestionValidation）生成评测快照，不再自行调用 LLM 判断。
    """
    # 创建评测 run
    run = QuestionEvaluationRun(
        evaluation_run_id=_new_id(EVAL_RUN_ID_PREFIX),
        project_id=request.project_id,
        question_set_id=request.question_set_id,
        ontology_version_id=request.ontology_version_id,
        run_type=request.run_type,
    )
    db.add(run)
    await db.flush()

    # 基于已落库的 Harness 验证结果生成逐题评测项。
    validations = await list_ontology_validations(
        db,
        project_id=request.project_id,
        ontology_version_id=request.ontology_version_id,
        question_set_id=request.question_set_id,
    )

    # 写入 evaluation items
    stats = {"answerable": 0, "partially_answerable": 0, "not_answerable": 0, "ambiguous": 0}
    total_score = 0.0
    for validation in validations:
        ev_item = QuestionEvaluationItem(
            evaluation_item_id=_new_id(EVAL_ITEM_ID_PREFIX),
            evaluation_run_id=run.id,
            question_id=validation.question_id,
            validation_status=validation.validation_status,
            answerability_score=validation.answerability_score or 0,
            coverage_score=validation.coverage_score or 0,
            missing_summary={
                "entities": validation.missing_entities or [],
                "relations": validation.missing_relations or [],
                "attributes": validation.missing_attributes or [],
            },
            evidence_path=validation.evidence_path or [],
        )
        db.add(ev_item)
        status = validation.validation_status
        stats[status] = stats.get(status, 0) + 1
        total_score += validation.answerability_score or 0

    run.summary_score = round(total_score / max(len(validations), 1), 1)
    run.answerable_count = stats["answerable"]
    run.partial_count = stats["partially_answerable"]
    run.not_answerable_count = stats["not_answerable"]
    run.ambiguous_count = stats["ambiguous"]
    run.completed_at = __import__("datetime").datetime.now()

    await db.commit()
    await db.refresh(run)

    return EvaluationRunResponse(
        evaluation_run_id=run.evaluation_run_id,
        project_id=run.project_id,
        question_set_id=run.question_set_id,
        ontology_version_id=run.ontology_version_id,
        run_type=run.run_type,
        summary_score=run.summary_score,
        answerable_count=run.answerable_count,
        partial_count=run.partial_count,
        not_answerable_count=run.not_answerable_count,
        ambiguous_count=run.ambiguous_count,
        metrics=run.metrics or {},
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
    )


async def _find_question_id(db, question_ref):
    """通过 question_id 字符串查找数据库 ID。"""
    result = await db.execute(
        select(BusinessQuestion.id).where(BusinessQuestion.question_id == question_ref)
    )
    row = result.scalar_one_or_none()
    return row
