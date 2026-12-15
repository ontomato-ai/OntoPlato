"""管理面健康聚合 API。"""
from __future__ import annotations

from datetime import datetime, timezone
from fastapi import APIRouter, Depends

from app.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin", tags=["管理面增强"])


# ── 沙箱执行历史（G12） ──────────────────────────────────

# ── 概览面板健康聚合（G14） ──────────────────────────────

@router.get("/overview/health")
async def get_overview_health(db: AsyncSession = Depends(get_db)):
    """独立健康聚合 API：不依赖前端 pinia store，后端直接返回关键指标。"""
    from sqlalchemy import select, func
    from app.models import DataSource, OntologyMappingRuleVersion, OntologyModel, Project, QualityReport

    # 项目统计
    project_result = await db.execute(select(func.count(Project.id)))
    total_projects = project_result.scalar() or 0

    active_result = await db.execute(
        select(func.count(Project.id)).where(Project.status == "active")
    )
    active_projects = active_result.scalar() or 0

    # 数据源统计
    ds_result = await db.execute(select(func.count(DataSource.id)))
    total_datasources = ds_result.scalar() or 0

    # 本体模型统计
    ont_result = await db.execute(select(func.count(OntologyModel.id)))
    total_ontologies = ont_result.scalar() or 0

    total_mapping_rules = await db.scalar(
        select(func.count(func.distinct(OntologyMappingRuleVersion.mapping_definition_id)))
    ) or 0
    ready_mapping_rules = await db.scalar(
        select(func.count(func.distinct(OntologyMappingRuleVersion.mapping_definition_id))).where(
            OntologyMappingRuleVersion.status.in_(["ready", "published"])
        )
    ) or 0
    average_quality = await db.scalar(select(func.avg(QualityReport.overall_score)))
    quality_score = round(float(average_quality or 0), 1)

    health_status = "healthy"
    if quality_score < 70:
        health_status = "critical"
    elif quality_score < 90:
        health_status = "warning"

    return {
        "status": health_status,
        "quality_score": quality_score,
        "projects": {
            "total": total_projects,
            "active": active_projects,
        },
        "datasources": {
            "total": total_datasources,
        },
        "ontologies": {
            "total": total_ontologies,
        },
        "mapping": {
            "total_rules": total_mapping_rules,
            "ready_rules": ready_mapping_rules,
        },
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
