"""Project-scoped scheduled AI task APIs."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.models import User
from app.schemas.scheduled_task import (
    ScheduledTaskPlanCreate,
    ScheduledTaskPlanUpdate,
    ScheduledTaskRunCancelRequest,
    ScheduledTaskRunNowRequest,
    ScheduledTaskSchedulePreviewRequest,
)
from app.schemas_base import BaseResponse
from app.time_utils import utc_now
from services.scheduled_tasks.service import ScheduledTaskService, preview_schedule
from services.scheduled_tasks.templates import list_templates


router = APIRouter(
    prefix="/projects/{project_id}/scheduled-tasks",
    tags=["Scheduled AI Tasks"],
)

VIEW = Depends(require_permission("project.ai_schedule.view"))
MANAGE = Depends(require_permission("project.ai_schedule.manage"))
RUN = Depends(require_permission("project.ai_schedule.run"))


@router.get("/templates", response_model=BaseResponse, dependencies=[VIEW])
async def get_scheduled_task_templates(project_id: int):
    del project_id
    return BaseResponse.ok(data={"items": list_templates()})


@router.post("/schedule-preview", response_model=BaseResponse, dependencies=[VIEW])
async def preview_scheduled_task_schedule(
    project_id: int,
    request: ScheduledTaskSchedulePreviewRequest,
):
    del project_id
    return BaseResponse.ok(
        data=preview_schedule(
            request.schedule,
            after_utc=request.after_utc or utc_now(),
            count=request.count,
        )
    )


@router.get("", response_model=BaseResponse, dependencies=[VIEW])
async def list_scheduled_tasks(
    project_id: int,
    status: str | None = None,
    owner_user_id: int | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data = await ScheduledTaskService(db).list_plans(
        project_id=project_id,
        actor=current_user,
        status=status,
        owner_user_id=owner_user_id,
        page=page,
        page_size=page_size,
    )
    return BaseResponse.ok(data=data)


@router.post("", response_model=BaseResponse, dependencies=[MANAGE])
async def create_scheduled_task(
    project_id: int,
    request: ScheduledTaskPlanCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data = await ScheduledTaskService(db).create_plan(
        project_id=project_id,
        request=request,
        actor=current_user,
    )
    return BaseResponse.created(message="定时任务已创建", data=data)


@router.get("/{plan_id}", response_model=BaseResponse, dependencies=[VIEW])
async def get_scheduled_task(
    project_id: int,
    plan_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return BaseResponse.ok(
        data=await ScheduledTaskService(db).get_plan(
            project_id=project_id,
            plan_id=plan_id,
            actor=current_user,
        )
    )


@router.patch("/{plan_id}", response_model=BaseResponse, dependencies=[MANAGE])
async def update_scheduled_task(
    project_id: int,
    plan_id: str,
    request: ScheduledTaskPlanUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return BaseResponse.ok(
        message="定时任务已更新",
        data=await ScheduledTaskService(db).update_plan(
            project_id=project_id,
            plan_id=plan_id,
            request=request,
            actor=current_user,
        ),
    )


@router.delete("/{plan_id}", response_model=BaseResponse, dependencies=[MANAGE])
async def delete_scheduled_task(
    project_id: int,
    plan_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return BaseResponse.ok(
        message="定时任务已删除",
        data=await ScheduledTaskService(db).delete_plan(
            project_id=project_id,
            plan_id=plan_id,
            actor=current_user,
        ),
    )


@router.post("/{plan_id}/pause", response_model=BaseResponse, dependencies=[MANAGE])
async def pause_scheduled_task(project_id: int, plan_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return BaseResponse.ok(message="定时任务已暂停", data=await ScheduledTaskService(db).pause_plan(project_id=project_id, plan_id=plan_id, actor=current_user))


@router.post("/{plan_id}/resume", response_model=BaseResponse, dependencies=[MANAGE])
async def resume_scheduled_task(project_id: int, plan_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return BaseResponse.ok(message="定时任务已启用", data=await ScheduledTaskService(db).resume_plan(project_id=project_id, plan_id=plan_id, actor=current_user))


@router.post("/{plan_id}/validate", response_model=BaseResponse, dependencies=[MANAGE])
async def validate_scheduled_task(project_id: int, plan_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return BaseResponse.ok(message="定时任务已重新校验", data=await ScheduledTaskService(db).validate_plan(project_id=project_id, plan_id=plan_id, actor=current_user))


@router.post("/{plan_id}/run-now", response_model=BaseResponse, dependencies=[RUN])
async def run_scheduled_task_now(
    project_id: int,
    plan_id: str,
    request: ScheduledTaskRunNowRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return BaseResponse.created(
        message="立即运行已创建",
        data=await ScheduledTaskService(db).run_now(
            project_id=project_id,
            plan_id=plan_id,
            actor=current_user,
            reason=request.reason if request else None,
        ),
    )


@router.get("/{plan_id}/runs", response_model=BaseResponse, dependencies=[VIEW])
async def list_scheduled_task_runs(
    project_id: int,
    plan_id: str,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return BaseResponse.ok(data=await ScheduledTaskService(db).list_runs(project_id=project_id, plan_id=plan_id, actor=current_user, status=status, page=page, page_size=page_size))


@router.get("/{plan_id}/runs/{run_id}", response_model=BaseResponse, dependencies=[VIEW])
async def get_scheduled_task_run(project_id: int, plan_id: str, run_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return BaseResponse.ok(data=await ScheduledTaskService(db).get_run(project_id=project_id, plan_id=plan_id, run_id=run_id, actor=current_user))


@router.post("/{plan_id}/runs/{run_id}/cancel", response_model=BaseResponse, dependencies=[RUN])
async def cancel_scheduled_task_run(
    project_id: int,
    plan_id: str,
    run_id: str,
    request: ScheduledTaskRunCancelRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return BaseResponse.ok(message="取消请求已处理", data=await ScheduledTaskService(db).cancel_run(project_id=project_id, plan_id=plan_id, run_id=run_id, actor=current_user, reason=request.reason if request else None))


@router.post("/{plan_id}/runs/{run_id}/retry", response_model=BaseResponse, dependencies=[RUN])
async def retry_scheduled_task_run(
    project_id: int,
    plan_id: str,
    run_id: str,
    request: ScheduledTaskRunNowRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return BaseResponse.created(message="重试运行已创建", data=await ScheduledTaskService(db).retry_run(project_id=project_id, plan_id=plan_id, run_id=run_id, actor=current_user, reason=request.reason if request else None))


__all__ = ["router"]
