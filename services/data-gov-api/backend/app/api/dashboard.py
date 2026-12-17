"""仪表盘 API"""
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from sqlalchemy.orm import joinedload
from datetime import datetime, timedelta

from app.database import get_db
from app.models import (
    Project,
    DataSource,
    User,
    OntologyModel,
    OntologyMappingRuleVersion,
    QualityReport,
    SyncTask,
    AuditLog,
    ProjectMember,
)
from app.schemas import BaseResponse
from app.exceptions import NotFoundException, BadRequestException, ForbiddenException, UnauthorizedException, InternalServerException
from app.log_config import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/dashboard", tags=["仪表盘"])


@router.get("/stats")
async def get_dashboard_stats(
    db: AsyncSession = Depends(get_db)
) -> BaseResponse:
    """获取仪表盘统计数据"""
    try:
        # 项目统计
        total_projects = await db.execute(select(func.count(Project.id)))
        total_projects = total_projects.scalar() or 0

        active_projects = await db.execute(
            select(func.count(Project.id)).where(Project.status == "active")
        )
        active_projects = active_projects.scalar() or 0

        # 数据源统计
        total_datasources = await db.execute(select(func.count(DataSource.id)))
        total_datasources = total_datasources.scalar() or 0

        # 本体模型统计
        total_ontologies = await db.execute(select(func.count(OntologyModel.id)))
        total_ontologies = total_ontologies.scalar() or 0

        total_mapping_rules = await db.scalar(
            select(func.count(func.distinct(OntologyMappingRuleVersion.mapping_definition_id)))
        ) or 0
        avg_result = await db.scalar(select(func.avg(QualityReport.overall_score)))
        avg_quality_score = round(float(avg_result), 1) if avg_result is not None else 0.0

        return BaseResponse.ok(data={
            "total_projects": total_projects,
            "active_projects": active_projects,
            "total_data_sources": total_datasources,
            "total_ontologies": total_ontologies,
            "total_mapping_rules": total_mapping_rules,
            "quality_score": avg_quality_score
        })

    except Exception as e:
        logger.error(f"Failed to get dashboard stats: {e}")
        return BaseResponse.ok(data={
            "total_projects": 0,
            "active_projects": 0,
            "total_data_sources": 0,
            "total_ontologies": 0,
            "total_mapping_rules": 0,
            "quality_score": 0
        })


@router.get("/project-health")
async def get_project_health(
    project_id: Optional[int] = Query(default=None, description="项目ID，不传则返回所有项目"),
    db: AsyncSession = Depends(get_db)
) -> BaseResponse:
    """获取项目健康状态"""
    try:
        # 构建基础查询
        query = select(Project).order_by(Project.updated_at.desc())

        # 如果指定了 project_id，只查询该项目的健康状态
        if project_id:
            query = query.where(Project.id == project_id)
        else:
            query = query.limit(20)

        result = await db.execute(query)
        projects = result.scalars().all()

        health_data = []
        for project in projects:
            latest_quality = await db.scalar(
                select(QualityReport)
                .where(QualityReport.project_id == project.id)
                .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
                .limit(1)
            )
            quality_score = round(float(latest_quality.overall_score or 0), 1) if latest_quality else 0.0
            issues_count = len(latest_quality.issues or []) if latest_quality else 0
            running_sync_tasks = await db.scalar(
                select(func.count(SyncTask.id)).where(
                    SyncTask.project_id == project.id,
                    SyncTask.status == "running",
                )
            ) or 0
            pending_sync_tasks = await db.scalar(
                select(func.count(SyncTask.id)).where(
                    SyncTask.project_id == project.id,
                    SyncTask.status == "pending",
                )
            ) or 0
            today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            daily_synced_records = await db.scalar(
                select(func.sum(SyncTask.pushed_records)).where(
                    SyncTask.project_id == project.id,
                    SyncTask.created_at >= today_start,
                )
            ) or 0

            # 确定健康状态
            if quality_score >= 90:
                health_status = "healthy"
            elif quality_score >= 70:
                health_status = "warning"
            else:
                health_status = "critical"

            health_data.append({
                "project_id": str(project.id),
                "project_name": project.name,
                "health_status": health_status,
                "quality_score": quality_score,
                "last_sync_time": project.updated_at.isoformat() if project.updated_at else None,
                "issues_count": issues_count,
                "running_sync_tasks": running_sync_tasks,
                "pending_sync_tasks": pending_sync_tasks,
                "daily_synced_records": daily_synced_records,
            })

        return BaseResponse.ok(data=health_data)

    except Exception as e:
        logger.error(f"Failed to get project health: {e}")
        return BaseResponse.ok(data=[])


@router.get("/activities")
async def get_activities(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    project_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db)
) -> BaseResponse:
    """获取活动日志"""
    try:
        # 首先尝试从 AuditLog 获取真实用户活动
        activities = []

        # 构建 AuditLog 查询，关联 User 表
        audit_query = (
            select(AuditLog)
            .options(joinedload(AuditLog.user))
            .order_by(AuditLog.created_at.desc())
        )

        if project_id:
            # AuditLog 可能没有直接的项目关联，需要根据 resource_type 和 resource_id 判断
            # 这里简化处理：如果指定了 project_id，过滤 project 相关的操作
            audit_query = audit_query.where(AuditLog.resource_type == "project")

        audit_query = audit_query.limit(limit).offset(offset)

        audit_result = await db.execute(audit_query)
        audit_logs = audit_result.scalars().all()

        if audit_logs:
            for log in audit_logs:
                user_name = log.user.full_name if log.user and log.user.full_name else (log.user.username if log.user else "System")
                activities.append({
                    "id": f"audit_{log.id}",
                    "type": log.module or log.resource_type or "system",
                    "action": log.action,
                    "project_id": str(log.resource_id) if log.resource_type == "project" else None,
                    "project_name": None,
                    "user_id": log.user_id,
                    "user_name": user_name,
                    "timestamp": log.created_at.isoformat() if log.created_at else datetime.now().isoformat(),
                    "details": {
                        "old_value": log.old_value,
                        "new_value": log.new_value
                    }
                })

        # 如果 AuditLog 为空或不足，回退到 Project 更新记录
        if len(activities) < limit:
            remaining = limit - len(activities)
            project_query = (
                select(Project)
                .options(joinedload(Project.members).joinedload(ProjectMember.user))
                .order_by(Project.updated_at.desc())
            )

            if project_id:
                project_query = project_query.where(Project.id == project_id)

            project_query = project_query.limit(remaining)

            project_result = await db.execute(project_query)
            projects = project_result.scalars().all()

            for project in projects:
                # 获取项目创建者（第一个成员）
                creator_name = "System"
                creator_id = None
                if project.members:
                    first_member = project.members[0]
                    if first_member.user:
                        creator_name = first_member.user.full_name or first_member.user.username
                        creator_id = first_member.user.id

                activities.append({
                    "id": f"activity_{project.id}",
                    "type": "project",
                    "action": "项目更新" if project.updated_at else "项目创建",
                    "project_id": str(project.id),
                    "project_name": project.name,
                    "user_id": creator_id,
                    "user_name": creator_name,
                    "timestamp": project.updated_at.isoformat() if project.updated_at else datetime.now().isoformat(),
                    "details": {
                        "status": project.status
                    }
                })

        # 按时间排序
        activities.sort(key=lambda x: x["timestamp"], reverse=True)
        activities = activities[:limit]

        return BaseResponse.ok(data=activities)

    except Exception as e:
        logger.error(f"Failed to get activities: {e}")
        return BaseResponse.ok(data=[])


@router.get("/quality-summary")
async def get_quality_summary(
    db: AsyncSession = Depends(get_db)
) -> BaseResponse:
    """汇总当前数据源质量报告。"""
    try:
        avg_score = await db.scalar(select(func.avg(QualityReport.overall_score))) or 0.0

        async def count_scores(*conditions) -> int:
            return int(await db.scalar(select(func.count(QualityReport.id)).where(*conditions)) or 0)

        excellent_count = await count_scores(QualityReport.overall_score >= 90)
        good_count = await count_scores(QualityReport.overall_score >= 75, QualityReport.overall_score < 90)
        acceptable_count = await count_scores(QualityReport.overall_score >= 60, QualityReport.overall_score < 75)
        poor_count = await count_scores(QualityReport.overall_score >= 40, QualityReport.overall_score < 60)
        critical_count = await count_scores(QualityReport.overall_score < 40)

        trend = "stable"
        now = datetime.now()
        week_ago = now - timedelta(days=7)
        two_weeks_ago = now - timedelta(days=14)
        recent_score = await db.scalar(
            select(func.avg(QualityReport.overall_score)).where(QualityReport.created_at >= week_ago)
        )
        old_score = await db.scalar(
            select(func.avg(QualityReport.overall_score)).where(
                QualityReport.created_at >= two_weeks_ago,
                QualityReport.created_at < week_ago,
            )
        )

        if recent_score is not None and old_score is not None:
            diff = recent_score - old_score
            if diff > 5:
                trend = "improving"
            elif diff < -5:
                trend = "declining"

        return BaseResponse.ok(data={
            "average_score": round(float(avg_score), 1),
            "excellent_count": excellent_count,
            "good_count": good_count,
            "acceptable_count": acceptable_count,
            "poor_count": poor_count,
            "critical_count": critical_count,
            "trend": trend
        })

    except Exception as e:
        logger.error(f"Failed to get quality summary: {e}")
        return BaseResponse.ok(data={
            "average_score": 0,
            "excellent_count": 0,
            "good_count": 0,
            "acceptable_count": 0,
            "poor_count": 0,
            "critical_count": 0,
            "trend": "stable"
        })


@router.get("/sync-status")
async def get_sync_status(
    db: AsyncSession = Depends(get_db)
) -> BaseResponse:
    """获取同步状态"""
    try:
        # 统计各状态的任务数
        total_result = await db.execute(select(func.count(SyncTask.id)))
        total_tasks = total_result.scalar() or 0

        running_result = await db.execute(
            select(func.count(SyncTask.id)).where(SyncTask.status == "running")
        )
        running = running_result.scalar() or 0

        completed_result = await db.execute(
            select(func.count(SyncTask.id)).where(SyncTask.status == "completed")
        )
        completed = completed_result.scalar() or 0

        failed_result = await db.execute(
            select(func.count(SyncTask.id)).where(SyncTask.status == "failed")
        )
        failed = failed_result.scalar() or 0

        pending_result = await db.execute(
            select(func.count(SyncTask.id)).where(SyncTask.status == "pending")
        )
        pending = pending_result.scalar() or 0

        return BaseResponse.ok(data={
            "total_tasks": total_tasks,
            "running": running,
            "completed": completed,
            "failed": failed,
            "pending": pending
        })

    except Exception as e:
        logger.error(f"Failed to get sync status: {e}")
        return BaseResponse.ok(data={
            "total_tasks": 0,
            "running": 0,
            "completed": 0,
            "failed": 0,
            "pending": 0
        })
