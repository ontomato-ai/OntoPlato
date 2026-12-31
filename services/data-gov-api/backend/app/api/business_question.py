"""业务问题层 API 路由。"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.log_config import get_logger
from app.services.authz.project_access import verify_project_access
from app.schemas_base import BaseResponse
from app.schemas.business_question import (
    QuestionGenerateRequest,
    QuestionGenerateResponse,
    QuestionCreateRequest,
    QuestionUpdateRequest,
    QuestionResponse,
    QuestionSetCurateRequest,
    QuestionSetCurateResponse,
    QuestionEvidenceResponse,
    OntologyQuestionValidateRequest,
    OntologyQuestionValidateResponse,
    ValidationDetailResponse,
    EvaluationRunRequest,
    EvaluationRunResponse,
    EvaluationItemResponse,
)
from services import business_question_service as bq_service

logger = get_logger(__name__)

question_router = APIRouter(prefix="/knowledge/questions", tags=["业务问题"])
validate_router = APIRouter(prefix="/ontology/questions", tags=["问题验证"])
eval_router = APIRouter(prefix="/evaluations/questions", tags=["问题评测"])


# ════════════════════════════════════════════
# 业务问题层 API
# ════════════════════════════════════════════

@question_router.post("/generate", response_model=BaseResponse)
async def generate_questions(
    request: QuestionGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """AI 生成候选业务问题。"""
    result = await bq_service.generate_questions(
        db=db, request=request, current_user_id=current_user.id
    )
    return BaseResponse.ok(message="已生成候选业务问题", data=result.model_dump())


@question_router.get("/sets", response_model=BaseResponse)
async def list_question_sets(
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取项目的问题集列表。"""
    from sqlalchemy import select
    from app.models.business_question import BusinessQuestionSet
    result = await db.execute(
        select(BusinessQuestionSet).where(
            BusinessQuestionSet.project_id == project_id
        ).order_by(BusinessQuestionSet.created_at.desc())
    )
    sets = result.scalars().all()
    items = [{"question_set_id": s.question_set_id, "id": s.id, "name": s.name, "scope_type": s.scope_type} for s in sets]
    return BaseResponse.ok(message="问题集列表已查询", data={"items": items})


@question_router.get("/{question_id}", response_model=BaseResponse)
async def get_question(
    question_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取业务问题详情。"""
    from app.models.business_question import BusinessQuestion
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(BusinessQuestion)
        .options(selectinload(BusinessQuestion.question_set), selectinload(BusinessQuestion.evidences))
        .where(BusinessQuestion.question_id == question_id)
    )
    question = result.scalar_one_or_none()
    if not question:
        return BaseResponse.fail(code=404, message="问题不存在")
    dto = bq_service._question_to_dto(question)
    return BaseResponse.ok(message="问题详情已查询", data=dto.model_dump())


@question_router.get("", response_model=BaseResponse)
async def list_questions(
    project_id: int = Query(...),
    question_set_id: Optional[int] = Query(default=None),
    question_set_ref: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    scenario_type: Optional[str] = Query(default=None),
    complexity_level: Optional[str] = Query(default=None),
    offset: int = Query(default=0),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取业务问题列表。"""
    questions = await bq_service.list_questions(
        db=db,
        project_id=project_id,
        question_set_id=question_set_id,
        question_set_ref=question_set_ref,
        status=status,
        priority=priority,
        scenario_type=scenario_type,
        complexity_level=complexity_level,
        offset=offset,
        limit=limit,
    )
    # list_questions loads question_set; load evidences here so DTO can expose extraction task ids.
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from app.models.business_question import BusinessQuestion
    if questions:
        question_ids = [q.id for q in questions]
        result = await db.execute(
            select(BusinessQuestion)
            .options(selectinload(BusinessQuestion.question_set), selectinload(BusinessQuestion.evidences))
            .where(BusinessQuestion.id.in_(question_ids))
        )
        loaded = {q.id: q for q in result.scalars().all()}
        questions = [loaded.get(q.id, q) for q in questions]
    total = await bq_service.count_questions(
        db=db,
        project_id=project_id,
        question_set_id=question_set_id,
        question_set_ref=question_set_ref,
        status=status,
        priority=priority,
        scenario_type=scenario_type,
        complexity_level=complexity_level,
    )
    dtos = [bq_service._question_to_dto(q) for q in questions]
    return BaseResponse.ok(
        message="问题列表已查询",
        data={"items": [d.model_dump() for d in dtos], "total": total,
              "offset": offset, "limit": limit,
              "truncated": offset + len(dtos) < total,
              "next_offset": offset + len(dtos) if offset + len(dtos) < total else None},
    )


@question_router.post("", response_model=BaseResponse)
async def create_question(
    request: QuestionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动新增业务问题。"""
    question = await bq_service.create_question(
        db=db, request=request, current_user_id=current_user.id
    )
    dto = bq_service._question_to_dto(question)
    return BaseResponse.ok(message="问题已创建", data=dto.model_dump())


@question_router.put("/{question_id}", response_model=BaseResponse)
async def update_question(
    question_id: str,
    request: QuestionUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """编辑业务问题。"""
    await verify_project_access(request.project_id, current_user, db)
    question = await bq_service.update_question(
        db=db, project_id=request.project_id, question_id=question_id, request=request
    )
    if not question:
        return BaseResponse.fail(code=404, message="问题不存在")
    dto = bq_service._question_to_dto(question)
    return BaseResponse.ok(message="问题已更新", data=dto.model_dump())


@question_router.delete("/{question_id}", response_model=BaseResponse)
async def delete_question(
    question_id: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除业务问题。"""
    await verify_project_access(project_id, current_user, db)
    deleted = await bq_service.delete_question(db=db, project_id=project_id, question_id=question_id)
    if not deleted:
        return BaseResponse.fail(code=404, message="问题不存在")
    return BaseResponse.ok(message="问题已删除", data={"question_id": question_id})


class BatchDeleteQuestionsPayload(BaseModel):
    question_ids: list[str] = Field(default_factory=list)


@question_router.post("/batch-delete", response_model=BaseResponse)
async def batch_delete_questions(
    payload: BatchDeleteQuestionsPayload,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量删除业务问题（工作台资源树批量操作）。"""
    await verify_project_access(project_id, current_user, db)
    deleted = 0
    for question_id in payload.question_ids:
        if await bq_service.delete_question(db=db, project_id=project_id, question_id=question_id):
            deleted += 1
    return BaseResponse.ok(
        message="批量删除业务问题完成",
        data={"deleted": deleted, "refresh_events": ["refresh_questions"]},
    )


@question_router.post("/sets/{question_set_ref}/curate", response_model=BaseResponse)
async def curate_question_set(
    question_set_ref: str,
    request: QuestionSetCurateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量治理问题集。"""
    try:
        result = await bq_service.curate_question_set(
            db=db,
            question_set_ref=question_set_ref,
            request=request,
            current_user_id=current_user.id,
        )
        return BaseResponse.ok(message="问题集已治理", data=result.model_dump())
    except ValueError as e:
        return BaseResponse.fail(code=400, message=str(e))


# ════════════════════════════════════════════
# 问题验证 API
# ════════════════════════════════════════════

@validate_router.post("/validate", response_model=BaseResponse)
async def validate_ontology_against_questions(
    request: OntologyQuestionValidateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """验证本体模型是否可回答问题集。"""
    try:
        result = await bq_service.validate_ontology_against_questions(
            db=db, request=request, current_user_id=current_user.id
        )
        return BaseResponse.ok(message="问题可回答性验证完成", data=result.model_dump())
    except ValueError as e:
        return BaseResponse.fail(code=400, message=str(e))


@validate_router.get("/support-paths", response_model=BaseResponse)
async def get_question_support_paths(
    project_id: int = Query(..., description="项目 ID"),
    source_entity: str = Query(..., description="起点业务对象"),
    target_entity: str = Query(..., description="终点业务对象"),
    ontology_version_id: Optional[int] = Query(default=None),
    max_depth: int = Query(default=4, ge=1, le=6),
    max_paths: int = Query(default=10, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确定性读取对象之间的有向支撑路径，供业务问题可回答性验证取证。"""
    await verify_project_access(project_id, current_user, db)
    from services.tools.adapters.ontology.validation import (
        adapter_search_question_support_paths,
    )

    result, status, ok = await adapter_search_question_support_paths(
        db,
        payload={
            "project_id": project_id,
            "source_entity": source_entity,
            "target_entity": target_entity,
            "ontology_version_id": ontology_version_id,
            "max_depth": max_depth,
            "max_paths": max_paths,
        },
    )
    if not ok:
        raise HTTPException(
            status_code=404 if status == "not_found" else 400,
            detail=str(result.get("error") or "业务问题支撑路径不可用"),
        )
    return BaseResponse.ok(data=result)


@validate_router.get("/validations", response_model=BaseResponse)
async def list_ontology_validations(
    project_id: int = Query(...),
    ontology_version_id: Optional[int] = Query(default=None),
    question_set_id: Optional[int] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取验证结果列表。"""
    validations = await bq_service.list_ontology_validations(
        db=db,
        project_id=project_id,
        ontology_version_id=ontology_version_id,
        question_set_id=question_set_id,
    )
    dtos = []
    for v in validations:
        question = getattr(v, "question", None)
        dtos.append(ValidationDetailResponse(
            validation_id=v.validation_id,
            project_id=v.project_id,
            ontology_version_id=v.ontology_version_id,
            question_set_id=v.question_set_id,
            question_id=question.question_id if question else v.question_id,
            question_ref=question.question_id if question else None,
            question_title=question.title if question else None,
            validation_status=v.validation_status,
            answerability_score=v.answerability_score,
            coverage_score=v.coverage_score,
            missing_entities=v.missing_entities or [],
            missing_relations=v.missing_relations or [],
            missing_attributes=v.missing_attributes or [],
            ambiguity_notes=v.ambiguity_notes,
            evidence_path=v.evidence_path or [],
            suggested_repairs=v.suggested_repairs or [],
            validated_by=v.validated_by,
            validated_at=v.validated_at,
        ))
    return BaseResponse.ok(
        message="验证结果列表已查询",
        data={
            "items": [d.model_dump() for d in dtos],
            "total": len(dtos),
            "summary": _build_validation_summary(dtos),
        },
    )


def _build_validation_summary(items: list[ValidationDetailResponse]) -> dict:
    summary = {
        "total": 0,
        "answerable": 0,
        "partially_answerable": 0,
        "not_answerable": 0,
        "ambiguous": 0,
        "average_score": 0,
    }
    total_score = 0.0
    for item in items:
        summary["total"] += 1
        summary[item.validation_status] = summary.get(item.validation_status, 0) + 1
        total_score += item.answerability_score or 0
    if summary["total"]:
        summary["average_score"] = round(total_score / summary["total"], 1)
    return summary


@validate_router.get("/validations/{validation_id}", response_model=BaseResponse)
async def get_ontology_validation(
    validation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取单条验证详情。"""
    v = await bq_service.get_validation_detail(db=db, validation_id=validation_id)
    if not v:
        return BaseResponse.fail(code=404, message="验证结果不存在")
    question = getattr(v, "question", None)
    dto = ValidationDetailResponse(
        validation_id=v.validation_id,
        project_id=v.project_id,
        ontology_version_id=v.ontology_version_id,
        question_set_id=v.question_set_id,
        question_id=question.question_id if question else v.question_id,
        question_ref=question.question_id if question else None,
        question_title=question.title if question else None,
        validation_status=v.validation_status,
        answerability_score=v.answerability_score,
        coverage_score=v.coverage_score,
        missing_entities=v.missing_entities or [],
        missing_relations=v.missing_relations or [],
        missing_attributes=v.missing_attributes or [],
        ambiguity_notes=v.ambiguity_notes,
        evidence_path=v.evidence_path or [],
        suggested_repairs=v.suggested_repairs or [],
        validated_by=v.validated_by,
        validated_at=v.validated_at,
    )
    return BaseResponse.ok(message="验证详情已查询", data=dto.model_dump())


@validate_router.post("/suggest-repairs", response_model=BaseResponse)
async def suggest_ontology_repairs(
    request: OntologyQuestionValidateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """基于问题验证生成修复建议。"""
    try:
        result = await bq_service.validate_ontology_against_questions(
            db=db, request=request, current_user_id=current_user.id
        )
        all_repairs: list[str] = []
        for item in result.items:
            all_repairs.extend(item.suggested_repairs)
        unique_repairs = list(dict.fromkeys(all_repairs))
        return BaseResponse.ok(
            message="已生成修复建议",
            data={"repairs": unique_repairs, "validation_summary": result.summary},
        )
    except ValueError as e:
        return BaseResponse.fail(code=400, message=str(e))


# ════════════════════════════════════════════
# 评测运行 API
# ════════════════════════════════════════════

@eval_router.post("/run", response_model=BaseResponse)
async def run_evaluation(
    request: EvaluationRunRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """执行评测运行。"""
    result = await bq_service.run_evaluation(
        db=db, request=request, current_user_id=current_user.id
    )
    return BaseResponse.ok(message="评测运行完成", data=result.model_dump())


@eval_router.get("/runs", response_model=BaseResponse)
async def list_evaluation_runs(
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取评测运行列表。"""
    from sqlalchemy import select
    from app.models.business_question import QuestionEvaluationRun

    q = select(QuestionEvaluationRun).where(
        QuestionEvaluationRun.project_id == project_id
    ).order_by(QuestionEvaluationRun.created_at.desc())
    result = await db.execute(q)
    runs = result.scalars().all()

    items = []
    for run in runs:
        items.append(EvaluationRunResponse(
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
        ))
    return BaseResponse.ok(
        message="评测运行列表已查询",
        data={"items": [i.model_dump() for i in items], "total": len(items)},
    )


@eval_router.get("/runs/{evaluation_run_id}/items", response_model=BaseResponse)
async def list_evaluation_items(
    evaluation_run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取评测运行逐题结果。"""
    from sqlalchemy import select
    from app.models.business_question import QuestionEvaluationRun, QuestionEvaluationItem

    run_result = await db.execute(
        select(QuestionEvaluationRun).where(
            QuestionEvaluationRun.evaluation_run_id == evaluation_run_id
        )
    )
    run = run_result.scalar_one_or_none()
    if not run:
        return BaseResponse.fail(code=404, message="评测运行不存在")

    items_result = await db.execute(
        select(QuestionEvaluationItem).where(
            QuestionEvaluationItem.evaluation_run_id == run.id
        )
    )
    items = items_result.scalars().all()

    dtos = []
    for item in items:
        dtos.append(EvaluationItemResponse(
            evaluation_item_id=item.evaluation_item_id,
            evaluation_run_id=item.evaluation_run_id,
            question_id=item.question_id,
            validation_status=item.validation_status,
            answerability_score=item.answerability_score,
            coverage_score=item.coverage_score,
            missing_summary=item.missing_summary or {},
            evidence_path=item.evidence_path or [],
            error_message=item.error_message,
            created_at=item.created_at,
        ))
    return BaseResponse.ok(
        message="评测逐题结果已查询",
        data={"items": [d.model_dump() for d in dtos], "total": len(dtos)},
    )
