"""项目级数据源结构/数据变更策略路由。"""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_identity, require_permission
from app.exceptions import ConflictException
from app.models import User
from app.schemas_base import BaseResponse
from app.services.project_policy_service import (
    get_source_change_policy,
    save_source_change_policy,
)

from .common import _ensure_project_member, _ensure_project_permission, _get_project_or_404

router = APIRouter()


@router.get(
    "/{project_id}/source-change-policy",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("project.settings.view"))],
)
async def get_source_change_policy_config(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    await _ensure_project_member(db, project_id, current_user)
    return BaseResponse.ok(data=await get_source_change_policy(db, project_id))


@router.put("/{project_id}/source-change-policy", response_model=BaseResponse)
async def update_source_change_policy_config(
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
        saved = await save_source_change_policy(
            db,
            project_id,
            policy_data,
            expected_revision=str(expected_revision) if expected_revision else None,
        )
    except ValueError as exc:
        if "stale" in str(exc).lower() or "revision" in str(exc).lower():
            raise ConflictException(str(exc)) from exc
        raise
    return BaseResponse.ok(message="数据源变更策略已更新", data=saved)

