"""Evolution 自我进化 API"""
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.log_config import get_logger
from app.schemas import BaseResponse
from app.exceptions import InternalServerException
from services.evolution_service import (
    feedback_collector, pattern_recognizer, rule_optimizer,
    evolution_monitor,
    FeedbackType, FeedbackSentiment, EvolutionType)

logger = get_logger(__name__)

router = APIRouter(prefix="/evolution", tags=["自我进化"])


# ---- Pydantic Schemas ----

class FeedbackSubmit(BaseModel):
    object_type: str  # task, model, rule, memory
    object_id: str
    content: str
    approved: bool
    comment: str = ""
    project_id: Optional[int] = None


class FeedbackResponse(BaseModel):
    feedback_id: str
    feedback_type: str
    object_type: str
    object_id: str
    content: str
    sentiment: str
    score: float
    created_at: str


class AutoFeedbackSubmit(BaseModel):
    object_type: str
    object_id: str
    quality_score: float
    assessment_details: Dict[str, Any]
    project_id: Optional[int] = None


class EvolutionLogResponse(BaseModel):
    log_id: str
    evolution_type: str
    trigger: str
    description: str
    status: str
    improvement_score: Optional[float]
    created_at: str
    completed_at: Optional[str]


class HealthReportResponse(BaseModel):
    period: str
    evolution_events: int
    evolution_by_type: Dict[str, int]
    feedbacks: Dict[str, Any]
    health_status: str
    recommendations: List[str]


# ---- API Endpoints ----

@router.post("/feedback")
async def submit_feedback(data: FeedbackSubmit) -> Dict[str, str]:
    """提交人工反馈"""
    try:
        feedback_id = await feedback_collector.collect_human_feedback(
            object_type=data.object_type,
            object_id=data.object_id,
            content=data.content,
            approved=data.approved,
            comment=data.comment,
            project_id=data.project_id
        )
        return BaseResponse.accepted(message="反馈已提交", data={"feedback_id": feedback_id, "status": "collected"})
    except Exception as e:
        logger.error(f"Failed to submit feedback: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.get("/feedbacks")
async def list_feedbacks(
    days: int = Query(default=7, ge=1, le=90),
    feedback_type: Optional[str] = Query(None),
    object_type: Optional[str] = Query(None),
    project_id: Optional[int] = Query(None),
    limit: int = Query(default=50, le=200),
) -> BaseResponse:
    """获取反馈列表"""
    try:
        fb_type = FeedbackType(feedback_type) if feedback_type else None
        feedbacks = await feedback_collector.get_recent_feedbacks(
            days=days,
            feedback_type=fb_type,
            object_type=object_type,
            project_id=project_id
        )

        return BaseResponse.ok(data={
            "feedbacks": [
                {
                    "feedback_id": f.feedback_id,
                    "feedback_type": f.feedback_type.value,
                    "object_type": f.object_type,
                    "object_id": f.object_id,
                    "content": f.content,
                    "sentiment": f.sentiment.value,
                    "score": f.score,
                    "context": f.context,
                    "created_at": f.created_at.isoformat() if f.created_at else None
                }
                for f in feedbacks[:limit]
            ],
            "total": len(feedbacks)
        })
    except Exception as e:
        logger.error(f"Failed to list feedbacks: {e}")
        raise InternalServerException(f"自我进化失败：{str(e)}")


@router.post("/feedbacks/collect-auto", response_model=BaseResponse)
async def collect_auto_feedback(data: AutoFeedbackSubmit):
    """收集自动评估反馈"""
    try:
        feedback_id = await feedback_collector.collect_auto_feedback(
            object_type=data.object_type,
            object_id=data.object_id,
            quality_score=data.quality_score,
            assessment_details=data.assessment_details,
            project_id=data.project_id
        )
        return BaseResponse.accepted(message="反馈已提交", data={"feedback_id": feedback_id, "status": "collected"})
    except Exception as e:
        logger.error(f"Failed to collect auto feedback: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.get("/logs")
async def list_evolution_logs(
    days: int = Query(default=30, ge=1, le=365),
    evolution_type: Optional[str] = Query(None),
    trigger: Optional[str] = Query(None),
    limit: int = Query(default=50, le=200),
) -> BaseResponse:
    """获取进化日志"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import select
        from app.models.memory import EvolutionLog as EvolutionLogModel
        from datetime import datetime, timedelta

        cutoff = datetime.now() - timedelta(days=days)

        stmt = select(EvolutionLogModel).where(
            EvolutionLogModel.created_at >= cutoff
        )
        if evolution_type:
            stmt = stmt.where(EvolutionLogModel.evolution_type == evolution_type)
        if trigger:
            stmt = stmt.where(EvolutionLogModel.trigger == trigger)

        stmt = stmt.order_by(EvolutionLogModel.created_at.desc()).limit(limit)

        async with AsyncSessionLocal() as session:
            result = await session.execute(stmt)
            logs = result.scalars().all()

        return BaseResponse.ok(message="操作成功", data={
            "logs": [
                {
                    "log_id": log.log_id,
                    "evolution_type": log.evolution_type,
                    "trigger": log.trigger,
                    "description": log.description,
                    "status": log.status,
                    "improvement_score": log.improvement_score,
                    "before_state": log.before_state,
                    "after_state": log.after_state,
                    "created_at": log.created_at.isoformat() if log.created_at else None,
                    "completed_at": log.completed_at.isoformat() if log.completed_at else None
                }
                for log in logs
            ],
            "total": len(logs)
        })
    except Exception as e:
        logger.error(f"Failed to list evolution logs: {e}")
        raise InternalServerException(f"自我进化失败：{str(e)}")


@router.get("/health")
async def get_health_report() -> HealthReportResponse:
    """获取进化健康度报告"""
    try:
        report = await evolution_monitor.get_health_report()
        return HealthReportResponse(**report)
    except Exception as e:
        logger.error(f"Failed to get health report: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.get("/summary")
async def get_evolution_summary() -> BaseResponse:
    """获取进化概览（仪表盘用）"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import select, func
        from app.models.memory import EvolutionLog as EvolutionLogModel, FeedbackModel
        from datetime import datetime, timedelta

        async with AsyncSessionLocal() as session:
            # 近 7 天进化统计
            cutoff_7d = datetime.now() - timedelta(days=7)
            stmt = select(func.count(EvolutionLogModel.id)).where(
                EvolutionLogModel.created_at >= cutoff_7d
            )
            result = await session.execute(stmt)
            events_7d = result.scalar() or 0

            # 近 30 天
            cutoff_30d = datetime.now() - timedelta(days=30)
            stmt = select(func.count(EvolutionLogModel.id)).where(
                EvolutionLogModel.created_at >= cutoff_30d
            )
            result = await session.execute(stmt)
            events_30d = result.scalar() or 0

            # 按类型分布
            stmt = select(
                EvolutionLogModel.evolution_type,
                func.count(EvolutionLogModel.id)
            ).where(
                EvolutionLogModel.created_at >= cutoff_30d
            ).group_by(EvolutionLogModel.evolution_type)
            result = await session.execute(stmt)
            by_type = {row[0]: row[1] for row in result}

            # 反馈统计
            fb_stmt = select(
                FeedbackModel.sentiment,
                func.count(FeedbackModel.id)
            ).where(
                FeedbackModel.created_at >= cutoff_7d
            ).group_by(FeedbackModel.sentiment)
            fb_result = await session.execute(fb_stmt)
            fb_by_sentiment = {row[0]: row[1] for row in fb_result}

            # 健康度
            health = await evolution_monitor.get_health_report()

        return BaseResponse.ok(data={
            "events_7d": events_7d,
            "events_30d": events_30d,
            "by_type": by_type,
            "feedbacks_7d": fb_by_sentiment,
            "health_status": health.get("health_status", "unknown"),
            "success_rate": health.get("feedbacks", {}).get("success_rate", 0),
            "recommendations": health.get("recommendations", [])
        })
    except Exception as e:
        logger.error(f"Failed to get evolution summary: {e}")
        raise InternalServerException(f"自我进化失败：{str(e)}")


# ─────────────────────────────────────────────────────────────────────────────
# SuccessCase 成功案例库 API
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/success-cases")
async def list_success_cases(
    case_type: Optional[str] = Query(None),
    agent_type: Optional[str] = Query(None),
    quality_min: Optional[float] = Query(None, ge=0, le=1),
    project_id: Optional[int] = Query(None),
    limit: int = Query(default=20, le=100),
    offset: int = Query(default=0, ge=0),
) -> BaseResponse:
    """获取成功案例列表"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import select, func, and_
        from app.models.memory import SuccessCaseModel

        conditions = [SuccessCaseModel.is_active == True]
        if case_type:
            conditions.append(SuccessCaseModel.case_type == case_type)
        if agent_type:
            conditions.append(SuccessCaseModel.agent_type == agent_type)
        if quality_min is not None:
            conditions.append(SuccessCaseModel.quality_score >= quality_min)
        if project_id:
            conditions.append(SuccessCaseModel.project_id == project_id)

        async with AsyncSessionLocal() as session:
            stmt = select(SuccessCaseModel).where(and_(*conditions))
            count_stmt = select(func.count()).select_from(SuccessCaseModel).where(and_(*conditions))

            total_result = await session.execute(count_stmt)
            total = total_result.scalar() or 0

            stmt = stmt.order_by(SuccessCaseModel.quality_score.desc(), SuccessCaseModel.usage_count.desc())
            stmt = stmt.offset(offset).limit(limit)

            result = await session.execute(stmt)
            cases = result.scalars().all()

        return BaseResponse.ok(data={
            "cases": [
                {
                    "case_id": c.case_id,
                    "case_type": c.case_type,
                    "agent_type": c.agent_type,
                    "title": c.title,
                    "description": c.description,
                    "quality_score": c.quality_score,
                    "quality_level": c.quality_level,
                    "usage_count": c.usage_count,
                    "success_count": c.success_count,
                    "tags": c.tags,
                    "project_id": c.project_id,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                }
                for c in cases
            ],
            "total": total,
            "offset": offset,
            "limit": limit,
        })
    except Exception as e:
        logger.error(f"Failed to list success cases: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.post("/success-cases")
async def create_success_case(data: Dict[str, Any]) -> Dict[str, str]:
    """创建成功案例（从工作流结果自动入库）"""
    try:
        import uuid
        from app.database import AsyncSessionLocal
        from app.models.memory import SuccessCaseModel

        case_id = f"sc_{uuid.uuid4().hex[:12]}"
        async with AsyncSessionLocal() as session:
            case = SuccessCaseModel(
                case_id=case_id,
                case_type=data.get("case_type", "general"),
                agent_type=data.get("agent_type", ""),
                title=data.get("title", "Untitled Case"),
                description=data.get("description", ""),
                input_summary=data.get("input_summary", {}),
                output_summary=data.get("output_summary", {}),
                full_context=data.get("full_context", {}),
                quality_score=data.get("quality_score"),
                quality_level=data.get("quality_level"),
                tags=data.get("tags", []),
                project_id=data.get("project_id"),
                user_id=data.get("user_id"),
            )
            session.add(case)
            await session.commit()
        return BaseResponse.created(message="案例已创建", data={"case_id": case_id, "status": "created"})
    except Exception as e:
        logger.error(f"Failed to create success case: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.get("/success-cases/{case_id}")
async def get_success_case(case_id: str) -> BaseResponse:
    """获取成功案例详情"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import select
        from app.models.memory import SuccessCaseModel

        async with AsyncSessionLocal() as session:
            stmt = select(SuccessCaseModel).where(SuccessCaseModel.case_id == case_id)
            result = await session.execute(stmt)
            case = result.scalar_one_or_none()

        if not case:
            raise NotFoundException("Case not found")

        return BaseResponse.ok(data={
            "case_id": case.case_id,
            "case_type": case.case_type,
            "agent_type": case.agent_type,
            "title": case.title,
            "description": case.description,
            "input_summary": case.input_summary,
            "output_summary": case.output_summary,
            "full_context": case.full_context,
            "quality_score": case.quality_score,
            "quality_level": case.quality_level,
            "usage_count": case.usage_count,
            "success_count": case.success_count,
            "tags": case.tags,
            "project_id": case.project_id,
            "created_at": case.created_at.isoformat() if case.created_at else None,
        })
    except Exception as e:
        logger.error(f"Failed to get success case: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.post("/success-cases/{case_id}/use")
async def use_success_case(case_id: str) -> Dict[str, str]:
    """标记案例被使用（增加使用计数）"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import select, update
        from app.models.memory import SuccessCaseModel
        from datetime import datetime

        async with AsyncSessionLocal() as session:
            stmt = (
                update(SuccessCaseModel)
                .where(SuccessCaseModel.case_id == case_id)
                .values(
                    usage_count=SuccessCaseModel.usage_count + 1,
                    last_used_at=datetime.now()
                )
            )
            await session.execute(stmt)
            await session.commit()
        return BaseResponse.ok(message="案例已更新", data={"case_id": case_id, "status": "updated"})    
    except Exception as e:
        logger.error(f"Failed to use success case: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


# ─────────────────────────────────────────────────────────────────────────────
# FailureExperience 失败经验库 API
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/failure-experiences")
async def list_failure_experiences(
    case_type: Optional[str] = Query(None),
    failure_pattern: Optional[str] = Query(None),
    error_type: Optional[str] = Query(None),
    is_resolved: Optional[bool] = Query(None),
    project_id: Optional[int] = Query(None),
    limit: int = Query(default=20, le=100),
    offset: int = Query(default=0, ge=0),
) -> BaseResponse:
    """获取失败经验列表"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import select, func, and_
        from app.models.memory import FailureExperienceModel

        conditions = [FailureExperienceModel.is_active == True]
        if case_type:
            conditions.append(FailureExperienceModel.case_type == case_type)
        if failure_pattern:
            conditions.append(FailureExperienceModel.failure_pattern == failure_pattern)
        if error_type:
            conditions.append(FailureExperienceModel.error_type == error_type)
        if is_resolved is not None:
            conditions.append(FailureExperienceModel.is_resolved == is_resolved)
        if project_id:
            conditions.append(FailureExperienceModel.project_id == project_id)

        async with AsyncSessionLocal() as session:
            stmt = select(FailureExperienceModel).where(and_(*conditions))
            count_stmt = select(func.count()).select_from(FailureExperienceModel).where(and_(*conditions))

            total_result = await session.execute(count_stmt)
            total = total_result.scalar() or 0

            stmt = stmt.order_by(FailureExperienceModel.occurrence_count.desc())
            stmt = stmt.offset(offset).limit(limit)

            result = await session.execute(stmt)
            experiences = result.scalars().all()

        return BaseResponse.ok(data={
            "experiences": [
                {
                    "experience_id": e.experience_id,
                    "case_type": e.case_type,
                    "agent_type": e.agent_type,
                    "skill_id": e.skill_id,
                    "title": e.title,
                    "description": e.description,
                    "error_type": e.error_type,
                    "error_message": e.error_message,
                    "root_cause": e.root_cause,
                    "failure_pattern": e.failure_pattern,
                    "suggested_fix": e.suggested_fix,
                    "occurrence_count": e.occurrence_count,
                    "is_resolved": e.is_resolved,
                    "project_id": e.project_id,
                    "created_at": e.created_at.isoformat() if e.created_at else None,
                }
                for e in experiences
            ],
            "total": total,
            "offset": offset,
            "limit": limit,
        })
    except Exception as e:
        logger.error(f"Failed to list failure experiences: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.post("/failure-experiences")
async def create_failure_experience(data: Dict[str, Any]) -> Dict[str, str]:
    """创建失败经验（从工作流错误自动入库或手动入库）"""
    try:
        import uuid
        from app.database import AsyncSessionLocal
        from app.models.memory import FailureExperienceModel
        from datetime import datetime

        experience_id = f"fe_{uuid.uuid4().hex[:12]}"
        async with AsyncSessionLocal() as session:
            exp = FailureExperienceModel(
                experience_id=experience_id,
                case_type=data.get("case_type", "general"),
                agent_type=data.get("agent_type", ""),
                skill_id=data.get("skill_id"),
                title=data.get("title", "Untitled Failure"),
                description=data.get("description", ""),
                error_type=data.get("error_type"),
                error_message=data.get("error_message", ""),
                error_context=data.get("error_context", {}),
                root_cause=data.get("root_cause"),
                failure_pattern=data.get("failure_pattern"),
                failure_features=data.get("failure_features", []),
                suggested_fix=data.get("suggested_fix"),
                improvement_score=data.get("improvement_score"),
                project_id=data.get("project_id"),
                user_id=data.get("user_id"),
            )
            session.add(exp)
            await session.commit()
        return BaseResponse.created(message="经验已创建", data={"experience_id": experience_id, "status": "created"})    
    except Exception as e:
        logger.error(f"Failed to create failure experience: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.put("/failure-experiences/{experience_id}/resolve")
async def resolve_failure_experience(
    experience_id: str,
    resolution_notes: Optional[str] = None
) -> Dict[str, str]:
    """标记失败经验已解决"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import update
        from app.models.memory import FailureExperienceModel

        async with AsyncSessionLocal() as session:
            stmt = (
                update(FailureExperienceModel)
                .where(FailureExperienceModel.experience_id == experience_id)
                .values(
                    is_resolved=True,
                    resolution_notes=resolution_notes or ""
                )
            )
            await session.execute(stmt)
            await session.commit()
        return BaseResponse.ok(message="经验问题已解决", data={"experience_id": experience_id, "status": "resolved"})    
    except Exception as e:
        logger.error(f"Failed to resolve failure experience: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.post("/failure-experiences/{experience_id}/increment")
async def increment_failure_occurrence(experience_id: str) -> Dict[str, str]:
    """增加失败经验出现次数（同类错误重复出现时调用）"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import update
        from app.models.memory import FailureExperienceModel
        from datetime import datetime

        async with AsyncSessionLocal() as session:
            stmt = (
                update(FailureExperienceModel)
                .where(FailureExperienceModel.experience_id == experience_id)
                .values(
                    occurrence_count=FailureExperienceModel.occurrence_count + 1,
                    last_occurred_at=datetime.now()
                )
            )
            await session.execute(stmt)
            await session.commit()
        return BaseResponse.ok(message="经验已更新", data={"experience_id": experience_id, "status": "updated"})    
    except Exception as e:
        logger.error(f"Failed to increment failure occurrence: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


@router.get("/failure-experiences/stats")
async def get_failure_stats() -> BaseResponse:
    """获取失败经验统计（用于仪表盘）"""
    try:
        from app.database import AsyncSessionLocal
        from sqlalchemy import select, func
        from app.models.memory import FailureExperienceModel

        async with AsyncSessionLocal() as session:
            total_stmt = select(func.count()).select_from(FailureExperienceModel).where(
                FailureExperienceModel.is_active == True
            )
            total_result = await session.execute(total_stmt)
            total = total_result.scalar() or 0

            resolved_stmt = select(func.count()).select_from(FailureExperienceModel).where(
                and_(
                    FailureExperienceModel.is_active == True,
                    FailureExperienceModel.is_resolved == True
                )
            )
            resolved_result = await session.execute(resolved_stmt)
            resolved = resolved_result.scalar() or 0

            by_pattern_stmt = select(
                FailureExperienceModel.failure_pattern,
                func.count(FailureExperienceModel.id)
            ).where(
                FailureExperienceModel.is_active == True
            ).group_by(FailureExperienceModel.failure_pattern)
            pattern_result = await session.execute(by_pattern_stmt)
            by_pattern = {r[0] or "unknown": r[1] for r in pattern_result}

            by_error_stmt = select(
                FailureExperienceModel.error_type,
                func.count(FailureExperienceModel.id)
            ).where(
                FailureExperienceModel.is_active == True
            ).group_by(FailureExperienceModel.error_type)
            error_result = await session.execute(by_error_stmt)
            by_error_type = {r[0] or "unknown": r[1] for r in error_result}

        return BaseResponse.ok(data={
            "total": total,
            "resolved": resolved,
            "unresolved": total - resolved,
            "resolution_rate": (resolved / max(total, 1)) * 100,
            "by_pattern": by_pattern,
            "by_error_type": by_error_type,
        })
    except Exception as e:
        logger.error(f"Failed to get failure stats: {e}")
        raise InternalServerException(f"自我进化失败: {str(e)}")


# ─────────────────────────────────────────────────────────────────────────────
# Evolution Triggers 进化触发器 API
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/triggers/status")
async def get_trigger_status() -> BaseResponse:
    """获取进化触发器状态"""
    try:
        from services.evolution_triggers import evolution_trigger_manager
        status = evolution_trigger_manager.get_status()
        return BaseResponse.ok(data=status)
    except Exception as e:
        logger.error(f"Failed to get trigger status: {e}")
        raise InternalServerException(f"获取触发器状态失败: {str(e)}")


@router.post("/triggers/check-feedback")
async def trigger_feedback_check() -> BaseResponse:
    """手动触发反馈累积检查"""
    try:
        from services.evolution_triggers import evolution_trigger_manager
        await evolution_trigger_manager.check_feedback_accumulation()
        return BaseResponse.ok(message="反馈累积检查已执行", data={"status": "executed"})
    except Exception as e:
        logger.error(f"Failed to trigger feedback check: {e}")
        raise InternalServerException(f"触发反馈检查失败: {str(e)}")


@router.post("/triggers/reset-rule/{rule_id}")
async def reset_rule_trigger(rule_id: str) -> BaseResponse:
    """重置规则的触发状态（规则修复后调用）"""
    try:
        from services.evolution_triggers import evolution_trigger_manager
        evolution_trigger_manager.rule_failure_trigger.reset_trigger(rule_id)
        return BaseResponse.ok(message="规则触发状态已重置", data={"rule_id": rule_id, "status": "reset"})
    except Exception as e:
        logger.error(f"Failed to reset rule trigger: {e}")
        raise InternalServerException(f"重置规则触发状态失败: {str(e)}")
