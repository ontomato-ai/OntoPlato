"""Project-level downstream change-sync policy routes."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_identity, require_permission
from app.exceptions import ConflictException
from app.models import User
from app.schemas_base import BaseResponse
from app.services.project_policy_service import (
    get_sync_execution_policy,
    save_sync_execution_policy,
)

from .common import _ensure_project_member, _ensure_project_permission, _get_project_or_404


router = APIRouter()


@router.get(
    "/{project_id}/sync-execution-policy",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("project.settings.view"))],
)
async def get_sync_execution_policy_config(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    await _ensure_project_member(db, project_id, current_user)
    return BaseResponse.ok(data=await get_sync_execution_policy(db, project_id))


@router.put("/{project_id}/sync-execution-policy", response_model=BaseResponse)
async def update_sync_execution_policy_config(
    project_id: int,
    policy_data: dict[str, Any],
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    await _get_project_or_404(db, project_id)
    await _ensure_project_permission(db, current_user, project_id, "project.settings.edit")
    expected_revision = (
        policy_data.get("expected_revision")
        or policy_data.get("expected_policy_revision")
        or policy_data.get("policy_revision")
    )
    try:
        saved = await save_sync_execution_policy(
            db,
            project_id,
            policy_data,
            expected_revision=str(expected_revision) if expected_revision else None,
        )
    except ValueError as exc:
        if "stale" in str(exc).lower() or "revision" in str(exc).lower():
            raise ConflictException(str(exc)) from exc
        raise
    return BaseResponse.ok(message="下游同步策略已更新", data=saved)


@router.post("/{project_id}/sync-now", response_model=BaseResponse)
async def run_sync_now(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """立即派发该项目已批准的变更（结构变更 + 数据批次）为发布批次。"""
    await _get_project_or_404(db, project_id)
    await _ensure_project_permission(db, current_user, project_id, "project.settings.edit")
    from services.source_change_sync_scheduler import SourceChangeSyncScheduler

    result = await SourceChangeSyncScheduler(db).dispatch_project_now(project_id)
    message = (
        f"已派发 {result['created']} 条变更同步"
        if result["created"]
        else (
            result.get("skipped_reason")
            or ("当前没有已批准、待同步的变更" if result["pending"] == 0 else "变更同步已触发但均被门禁阻断")
        )
    )
    return BaseResponse.ok(message=message, data=result)

