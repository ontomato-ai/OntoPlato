"""平台概览 API — 登录后首页的聚合数据"""
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from datetime import datetime, timedelta

from app.database import get_db
from app.models import Project, ProjectMember, DataSource, OntologyModel, ModelingTask, ReleaseBatch, Notification
from app.schemas_base import BaseResponse
from app.deps import get_current_identity
from app.models import User
from app.api.project_routes.common import _visible_project_ids_query, _visible_projects_query
from app.log_config import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/platform/overview", tags=["平台概览"])


@router.get("")
async def get_platform_overview(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_identity),
) -> BaseResponse:
    """获取平台概览聚合数据：统计 | 最近项目 | 活动流"""
    try:
        # ── 统计 ──
        visible_project_ids_query = _visible_project_ids_query(current_user)

        total_projects = await db.execute(
            select(func.count()).select_from(visible_project_ids_query.subquery())
        )
        total_projects = total_projects.scalar() or 0

        seven_days_ago = datetime.now() - timedelta(days=7)
        active_projects = await db.execute(
            select(func.count()).select_from(
                visible_project_ids_query.where(Project.updated_at >= seven_days_ago).subquery()
            )
        )
        active_projects = active_projects.scalar() or 0

        running_modeling = await db.execute(
            select(func.count(ModelingTask.id))
            .where(
                ModelingTask.project_id.in_(visible_project_ids_query),
                ModelingTask.status.in_(["running", "queued", "pending"]),
            )
        )
        running_modeling_count = running_modeling.scalar() or 0

        running_releases = await db.execute(
            select(func.count(ReleaseBatch.id))
            .where(
                ReleaseBatch.project_id.in_(visible_project_ids_query),
                ReleaseBatch.status.in_(["running", "queued"]),
            )
        )
        running_releases_count = running_releases.scalar() or 0

        completed_modeling = await db.execute(
            select(func.count(ModelingTask.id))
            .where(
                ModelingTask.project_id.in_(visible_project_ids_query),
                ModelingTask.status == "completed",
            )
        )
        completed_modeling_count = completed_modeling.scalar() or 0

        completed_releases = await db.execute(
            select(func.count(ReleaseBatch.id))
            .where(
                ReleaseBatch.project_id.in_(visible_project_ids_query),
                ReleaseBatch.status == "completed",
            )
        )
        completed_releases_count = completed_releases.scalar() or 0

        total_datasources = await db.execute(
            select(func.count(DataSource.id))
            .where(DataSource.project_id.in_(visible_project_ids_query))
        )
        total_datasources = total_datasources.scalar() or 0

        total_ontologies = await db.execute(
            select(func.count(OntologyModel.id))
            .where(OntologyModel.project_id.in_(visible_project_ids_query))
        )
        total_ontologies = total_ontologies.scalar() or 0

        stats = {
            "project_count": total_projects,
            "active_project_count": active_projects,
            "running_task_count": running_modeling_count + running_releases_count,
            "completed_task_count": completed_modeling_count + completed_releases_count,
            "datasource_count": total_datasources,
            "ontology_count": total_ontologies,
        }

        # ── 最近项目（最多 8 个，收藏的优先，再按更新时间不足） ──
        member_result = await db.execute(
            select(ProjectMember).where(ProjectMember.user_id == current_user.id)
        )
        members = {m.project_id: m for m in (member_result.scalars().all() if member_result else [])}

        favorite_ids = [pid for pid, m in members.items() if m.is_favorite]

        # 先取收藏的项目
        favorited_projects = []
        if favorite_ids:
            fav_result = await db.execute(
                _visible_projects_query(current_user)
                .where(Project.id.in_(favorite_ids))
                .order_by(ProjectMember.is_favorite.desc(), Project.updated_at.desc())
            )
            favorited_projects = fav_result.scalars().all()

        # 再取最近更新的项目（排除已收藏的），补足到 8 个
        limit = 8 - len(favorited_projects)
        recent_query = (
            _visible_projects_query(current_user)
            .order_by(Project.updated_at.desc())
            .limit(limit)
        )
        if favorite_ids:
            recent_query = recent_query.where(Project.id.notin_(favorite_ids))
        recent_result = await db.execute(recent_query)
        recent_projs = recent_result.scalars().all()

        # 收藏的在前，最近的在後
        projects = favorited_projects + recent_projs

        recent_projects = []
        for project in projects:
            model_result = await db.execute(
                select(OntologyModel)
                .where(OntologyModel.project_id == project.id)
                .order_by(OntologyModel.updated_at.desc())
                .limit(1)
            )
            latest_model = model_result.scalars().first()

            class_count = 0
            table_count = 0
            if latest_model:
                from services.ontology_repository import OntologyRepository
                from services.ontology_snapshot_service import OntologySnapshotService
                snapshot = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
                    project_id=project.id,
                    ontology_id=latest_model.id,
                )
                classes = snapshot.get("classes") or []
                class_count = len(classes)
                table_count = sum(len(c.get("source_tables") or []) for c in classes)

            ds_result = await db.execute(
                select(func.count(DataSource.id)).where(
                    DataSource.project_id == project.id
                )
            )
            datasource_count = ds_result.scalar() or 0

            # 取项目 updated_at 和本体模型 updated_at 中较新的时间
            latest_activity = project.updated_at
            if latest_model and latest_model.updated_at:
                latest_activity = max(latest_activity, latest_model.updated_at)

            config = project.config or {}
            recent_projects.append({
                "id": project.id,
                "name": project.name,
                "status": project.status,
                "description": project.description,
                "is_favorite": bool(getattr(members.get(project.id), "is_favorite", False)),
                "industry_template_name": config.get("industry_template_name"),
                "class_count": class_count,
                "table_count": table_count,
                "datasource_count": datasource_count,
                "created_at": project.created_at.isoformat() if project.created_at else None,
                "updated_at": latest_activity.isoformat() if latest_activity else None,
                "latest_model_updated_at": latest_model.updated_at.isoformat() if (latest_model and latest_model.updated_at) else None,
            })

        # ── 活动流（通知 + 发布批次） ──
        activities = []

        notif_query = select(Notification).where(
            Notification.user_id == current_user.id
        ).order_by(Notification.created_at.desc()).limit(20)

        notif_result = await db.execute(notif_query)
        notifications = notif_result.scalars().all()

        for n in notifications:
            activities.append({
                "id": f"notif_{n.id}",
                "type": n.type or "system",
                "title": n.title,
                "message": n.message,
                "related_type": n.related_type,
                "related_id": n.related_id,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            })

        batch_result = await db.execute(
            select(ReleaseBatch)
            .where(ReleaseBatch.status.in_(["completed", "failed"]))
            .where(ReleaseBatch.project_id.in_(visible_project_ids_query))
            .order_by(ReleaseBatch.completed_at.desc().nullslast())
            .limit(10)
        )
        completed_batches = batch_result.scalars().all()

        for b in completed_batches:
            activities.append({
                "id": f"batch_{b.id}",
                "type": "task_completed" if b.status == "completed" else "task_failed",
                "title": f"发布批次 {b.name} {'完成' if b.status == 'completed' else '失败'}",
                "message": f"项目 {b.project_id} 的发布批次 {b.name} 状态为 {b.status}",
                "project_id": b.project_id,
                "related_type": "release_batch",
                "related_id": b.id,
                "created_at": (b.completed_at or b.updated_at).isoformat()
                if (b.completed_at or b.updated_at) else None,
            })

        activities.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        activities = activities[:20]

        return BaseResponse.ok(data={
            "stats": stats,
            "recent_projects": recent_projects,
            "activity_feed": activities,
        })

    except Exception as e:
        logger.error(f"Failed to get platform overview: {e}")
        return BaseResponse.ok(data={
            "stats": {
                "project_count": 0,
                "active_project_count": 0,
                "running_task_count": 0,
                "completed_task_count": 0,
                "datasource_count": 0,
                "ontology_count": 0,
            },
            "recent_projects": [],
            "activity_feed": [],
        })
