"""任务中心聚合 API。"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from services.task_center import task_center_service

router = APIRouter(prefix="/task-center", tags=["任务中心"])


@router.get("/panel", response_model=BaseResponse)
async def get_task_center_panel(
    project_id: Optional[int] = Query(default=None),
    limit: int = Query(default=8, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取顶栏任务面板。"""
    payload = await task_center_service.get_panel(
        db=db,
        current_user=current_user,
        project_id=project_id,
        limit=limit,
    )
    return BaseResponse.ok(message="任务面板已查询", data=payload.model_dump())


@router.get("/project-overview", response_model=BaseResponse)
async def get_task_center_project_overview(
    project_id: int = Query(...),
    limit: int = Query(default=10, ge=1, le=30),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取项目概览任务区。"""
    payload = await task_center_service.get_project_overview(
        db=db,
        current_user=current_user,
        project_id=project_id,
        limit=limit,
    )
    return BaseResponse.ok(message="项目任务总览已查询", data=payload.model_dump())


@router.get("/items", response_model=BaseResponse)
async def list_task_center_items(
    project_id: Optional[int] = Query(default=None),
    source_module: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    mine_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: Optional[int] = Query(default=None, ge=1, le=100),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询统一任务列表。"""
    effective_limit = page_size if page_size is not None else limit
    payload = await task_center_service.list_items_page(
        db=db,
        current_user=current_user,
        project_id=project_id,
        source_module=source_module,
        status=status,
        mine_only=mine_only,
        page=page,
        limit=effective_limit,
    )
    payload["items"] = [item.model_dump() for item in payload["items"]]
    return BaseResponse.ok(message="任务列表已查询", data=payload)


@router.get("/items/{task_ref:path}", response_model=BaseResponse)
async def get_task_center_item(
    task_ref: str,
    project_id: Optional[int] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询统一任务详情。"""
    payload = await task_center_service.get_item_detail(
        db=db,
        current_user=current_user,
        task_ref=task_ref,
        project_id=project_id,
    )
    return BaseResponse.ok(message="任务详情已查询", data=payload.model_dump())


@router.get("/stats", response_model=BaseResponse)
async def get_task_center_stats(
    project_id: Optional[int] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询任务中心统计。"""
    payload = await task_center_service.get_stats(
        db=db,
        current_user=current_user,
        project_id=project_id,
    )
    return BaseResponse.ok(message="任务统计已查询", data=payload.model_dump())


@router.post("/items/{task_ref:path}/retry", response_model=BaseResponse)
async def retry_task_center_item(
    task_ref: str,
    project_id: Optional[int] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """任务中心聚合重试动作。"""
    payload = await task_center_service.retry_item(
        db=db,
        current_user=current_user,
        task_ref=task_ref,
        project_id=project_id,
    )
    return BaseResponse.ok(message="任务重试能力已查询", data=payload)


@router.post("/items/{task_ref:path}/cancel", response_model=BaseResponse)
async def cancel_task_center_item(
    task_ref: str,
    project_id: Optional[int] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """任务中心聚合取消动作。"""
    payload = await task_center_service.cancel_item(
        db=db,
        current_user=current_user,
        task_ref=task_ref,
        project_id=project_id,
    )
    return BaseResponse.ok(message="任务取消能力已查询", data=payload)


@router.delete("/items/{task_ref:path}", response_model=BaseResponse)
async def delete_task_center_item(
    task_ref: str,
    project_id: Optional[int] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除同步任务记录。"""
    payload = await task_center_service.delete_item(
        db=db,
        current_user=current_user,
        task_ref=task_ref,
        project_id=project_id,
    )
    return BaseResponse.ok(message="同步任务已删除", data=payload)
