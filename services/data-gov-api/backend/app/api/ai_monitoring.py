"""Administrator-only AI monitoring center API."""

from __future__ import annotations

from datetime import datetime

import asyncio
from fastapi import APIRouter, Depends, Query, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import require_permission
from app.models import User
from app.schemas_base import BaseResponse
from services.ai_runtime.monitoring_query import (
    MonitoringFilters,
    get_monitoring_breakdown,
    get_monitoring_health,
    get_monitoring_models,
    get_monitoring_projects,
    get_monitoring_summary,
    get_monitoring_traces,
    get_monitoring_trend,
)


router = APIRouter(prefix="/ai-monitoring", tags=["AI 监测中心"])


class ObservabilityRuntimePayload(BaseModel):
    enabled: bool


@router.get('/executors')
async def execution_instances(current_user: User = Depends(require_permission('system.user.manage',('system',None)))):
    from services.observability_runtime import client
    import json,time
    def read():
        with client() as conn:
            values=[conn.get(key) for key in conn.scan_iter('datagov:execution:instance:*',count=100)]
        from services.tasks.celery_app import get_all_worker_registrations, _get_redis_client
        with _get_redis_client() as conn:
            queues={queue:int(conn.llen(queue)) for queue in ('datagov-heavy','datagov-control',
                'datagov-file-onboarding','datagov-file-materialization','datagov-quality-profile')}
        return {'items':[json.loads(value) for value in values if value and time.time()-json.loads(value)['heartbeat_at']<30],
                'queue_depths':queues,'queue_workers':get_all_worker_registrations()}
    try:
        return BaseResponse.ok(data=await asyncio.to_thread(read))
    except Exception as exc:
        raise HTTPException(503,'执行器状态暂不可用') from exc


@router.get("/runtime")
async def observability_runtime_status(
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
):
    from services.observability_runtime import state
    try:
        return BaseResponse.ok(data=await asyncio.to_thread(state))
    except Exception as exc:
        raise HTTPException(503, "观测控制状态暂不可用") from exc


@router.put("/runtime")
async def configure_observability_runtime(payload: ObservabilityRuntimePayload,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
):
    from services.observability_runtime import set_enabled
    try:
        result = await asyncio.to_thread(set_enabled, payload.enabled, int(current_user.id))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "观测启停请求提交失败") from exc
    from app.services.audit_service import AuditService
    await AuditService(db).log(action="observability.runtime.configure", user_id=current_user.id,
        module="AI 观测", new_value={"enabled": payload.enabled, "generation": result["generation"]})
    return BaseResponse.ok(message="观测启停请求已提交", data=result)


def _filters(
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    project_id: int | None = Query(default=None, ge=1),
    model_name: str | None = Query(default=None),
    agent_role: str | None = Query(default=None),
    call_kind: str | None = Query(default=None),
    status: str | None = Query(default=None),
    observability_status: str | None = Query(default=None),
) -> MonitoringFilters:
    return MonitoringFilters(
        start_at=start_at,
        end_at=end_at,
        project_id=project_id,
        model_name=model_name,
        agent_role=agent_role,
        call_kind=call_kind,
        status=status,
        observability_status=observability_status,
    )


@router.get("/summary")
async def monitoring_summary(
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    project_id: int | None = Query(default=None, ge=1),
    model_name: str | None = Query(default=None),
    agent_role: str | None = Query(default=None),
    call_kind: str | None = Query(default=None),
    status: str | None = Query(default=None),
    observability_status: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    data = await get_monitoring_summary(
        db,
        MonitoringFilters(
            start_at=start_at,
            end_at=end_at,
            project_id=project_id,
            model_name=model_name,
            agent_role=agent_role,
            call_kind=call_kind,
            status=status,
            observability_status=observability_status,
        ),
    )
    return BaseResponse.ok(message="AI 运行汇总已返回", data=data)


@router.get("/trend")
async def monitoring_trend(
    filters: MonitoringFilters = Depends(_filters),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    return BaseResponse.ok(message="AI 用量趋势已返回", data=await get_monitoring_trend(db, filters))


@router.get("/breakdown")
async def monitoring_breakdown(
    filters: MonitoringFilters = Depends(_filters),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    return BaseResponse.ok(message="AI 用量构成已返回", data=await get_monitoring_breakdown(db, filters))


@router.get("/projects")
async def monitoring_projects(
    filters: MonitoringFilters = Depends(_filters),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    return BaseResponse.ok(message="AI 项目用量已返回", data=await get_monitoring_projects(db, filters))


@router.get("/models")
async def monitoring_models(
    filters: MonitoringFilters = Depends(_filters),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    return BaseResponse.ok(message="AI 模型用量已返回", data=await get_monitoring_models(db, filters))


@router.get("/traces")
async def monitoring_traces(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    filters: MonitoringFilters = Depends(_filters),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    data = await get_monitoring_traces(db, filters, page=page, page_size=page_size)
    return BaseResponse.ok(message="AI 执行记录已返回", data=data)


@router.get("/health")
async def monitoring_health(
    filters: MonitoringFilters = Depends(_filters),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    return BaseResponse.ok(message="AI 观测健康状态已返回", data=await get_monitoring_health(db, filters))
