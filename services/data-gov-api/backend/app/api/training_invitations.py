"""注册邀请 API。"""

from datetime import timedelta
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.deps import require_permission
from app.models import User
from app.schemas import LoginResponse, UserResponse
from app.schemas_base import BaseResponse
from app.time_utils import utc_datetime_iso
from app.services.training_invitation_service import (
    TrainingInvitationCreate,
    TrainingInvitationRegister,
    TrainingInvitationUpdate,
    create_training_invitation,
    list_training_invitations,
    preview_training_invitation,
    register_with_training_invitation,
    update_training_invitation,
)
from core.security import create_access_token, create_refresh_token

router = APIRouter(prefix="/auth/training-invitations", tags=["注册邀请"])


def _dump(data: Any) -> Any:
    if hasattr(data, "__dict__"):
        return {
            key: utc_datetime_iso(value) if isinstance(value, datetime) else value
            for key, value in data.__dict__.items()
        }
    return data


@router.get("")
async def list_invitations(
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """管理端查看注册邀请列表。"""
    items = await list_training_invitations(db)
    return BaseResponse.ok(data=[_dump(item) for item in items])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    payload: TrainingInvitationCreate,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建注册邀请链接。"""
    invitation = await create_training_invitation(db, payload, created_by=current_user.id)
    return BaseResponse.created(data=_dump(invitation))


@router.put("/{invitation_id}")
async def update_invitation(
    invitation_id: int,
    payload: TrainingInvitationUpdate,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新或停用注册邀请。"""
    invitation = await update_training_invitation(db, invitation_id, payload)
    return BaseResponse.ok(data=_dump(invitation))


@router.get("/{token}/preview")
async def preview_invitation(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """公开预览邀请信息，用于注册页展示邀请名称和组织。"""
    invitation = await preview_training_invitation(db, token)
    return BaseResponse.ok(data=_dump(invitation))


@router.post("/register", response_model=LoginResponse)
async def register_by_invitation(
    payload: TrainingInvitationRegister,
    db: AsyncSession = Depends(get_db),
):
    """通过注册邀请注册账号，并直接返回登录态。"""
    user = await register_with_training_invitation(db, payload)
    access_token = create_access_token(
        user_id=user.id,
        token_version=user.token_version,
        is_superuser=user.is_superuser,
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    refresh_token = create_refresh_token(
        user_id=user.id,
        token_version=user.token_version,
        expires_delta=timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )
    return LoginResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user),
    )
