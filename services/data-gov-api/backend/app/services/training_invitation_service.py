"""注册邀请服务。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import secrets

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models import Department, Role, TrainingInvitation, User, UserRole
from app.schemas_base import EMAIL_PATTERN, USERNAME_PATTERN
from app.time_utils import utc_now
from core.security import get_password_hash


def hash_training_invitation_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TrainingInvitationCreate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    department_id: int | None = None
    max_uses: int = Field(default=50, ge=1, le=1000)
    expires_at: datetime | None = None


class TrainingInvitationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    department_id: int | None = None
    max_uses: int | None = Field(default=None, ge=1, le=1000)
    expires_at: datetime | None = None
    is_active: bool | None = None


class TrainingInvitationRegister(BaseModel):
    token: str = Field(..., min_length=16)
    username: str = Field(..., min_length=3, max_length=100, pattern=USERNAME_PATTERN)
    password: str = Field(..., min_length=6, max_length=128)
    full_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=200, pattern=EMAIL_PATTERN)

    @field_validator("username", mode="before")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        return str(value or "").strip()

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


@dataclass
class TrainingInvitationCreated:
    id: int
    token: str
    name: str
    department_id: int | None
    department_name: str | None
    max_uses: int
    used_count: int
    remaining_uses: int
    expires_at: datetime
    is_active: bool


@dataclass
class TrainingInvitationPreview:
    id: int
    name: str
    token: str | None
    department_id: int | None
    department_name: str | None
    max_uses: int
    used_count: int
    remaining_uses: int
    expires_at: datetime
    is_active: bool
    copy_available: bool


def _remaining_uses(invitation: TrainingInvitation) -> int:
    return max(int(invitation.max_uses or 0) - int(invitation.used_count or 0), 0)


def _is_invitation_usable(invitation: TrainingInvitation) -> bool:
    return bool(
        invitation.is_active
        and invitation.expires_at > utc_now()
        and _remaining_uses(invitation) > 0
    )


def _normalize_expiration(value: datetime | None) -> datetime:
    """Store comparisons as naive UTC, matching existing DateTime columns."""
    if value is None:
        return utc_now() + timedelta(days=7)
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


async def _department_name(db: AsyncSession, department_id: int | None) -> str | None:
    if not department_id:
        return None
    result = await db.execute(select(Department.name).where(Department.id == department_id))
    return result.scalar_one_or_none()


def _default_invitation_name(department_name: str | None = None) -> str:
    prefix = department_name or "平台"
    return f"{prefix}注册邀请 {utc_now().strftime('%m-%d %H:%M')}"


async def _ensure_department_exists(db: AsyncSession, department_id: int | None) -> None:
    if department_id is None:
        return
    result = await db.execute(select(Department.id).where(Department.id == department_id))
    if result.scalar_one_or_none() is None:
        raise NotFoundException("Department", department_id)


def _ensure_invitation_usable(invitation: TrainingInvitation) -> None:
    if not invitation.is_active:
        raise BadRequestException("邀请链接已停用")
    if invitation.expires_at <= utc_now():
        raise BadRequestException("邀请链接已过期")
    if int(invitation.used_count or 0) >= int(invitation.max_uses or 0):
        raise BadRequestException("邀请链接已达到注册人数上限")


async def _get_invitation_by_token(db: AsyncSession, token: str) -> TrainingInvitation:
    token_hash = hash_training_invitation_token(token)
    result = await db.execute(
        select(TrainingInvitation).where(TrainingInvitation.token_hash == token_hash)
    )
    invitation = result.scalar_one_or_none()
    if invitation is None:
        raise NotFoundException("Training invitation")
    return invitation


async def create_training_invitation(
    db: AsyncSession,
    payload: TrainingInvitationCreate,
    *,
    created_by: int | None,
) -> TrainingInvitationCreated:
    await _ensure_department_exists(db, payload.department_id)
    token = secrets.token_urlsafe(32)
    expires_at = _normalize_expiration(payload.expires_at)
    if expires_at <= utc_now():
        raise BadRequestException("过期时间必须晚于当前时间")

    department_name = await _department_name(db, payload.department_id)
    invitation_name = (payload.name or "").strip() or _default_invitation_name(department_name)
    invitation = TrainingInvitation(
        name=invitation_name,
        token_hash=hash_training_invitation_token(token),
        token_value=token,
        department_id=payload.department_id,
        default_role_code="platform_user",
        max_uses=payload.max_uses,
        used_count=0,
        expires_at=expires_at,
        is_active=True,
        created_by=created_by,
    )
    db.add(invitation)
    await db.commit()
    await db.refresh(invitation)

    return TrainingInvitationCreated(
        id=invitation.id,
        token=token,
        name=invitation.name,
        department_id=invitation.department_id,
        department_name=department_name,
        max_uses=invitation.max_uses,
        used_count=invitation.used_count,
        remaining_uses=_remaining_uses(invitation),
        expires_at=invitation.expires_at,
        is_active=invitation.is_active,
    )


async def preview_training_invitation(db: AsyncSession, token: str) -> TrainingInvitationPreview:
    invitation = await _get_invitation_by_token(db, token)
    _ensure_invitation_usable(invitation)
    department_name = await _department_name(db, invitation.department_id)
    return TrainingInvitationPreview(
        id=invitation.id,
        name=invitation.name,
        token=invitation.token_value if _is_invitation_usable(invitation) else None,
        department_id=invitation.department_id,
        department_name=department_name,
        max_uses=invitation.max_uses,
        used_count=invitation.used_count,
        remaining_uses=_remaining_uses(invitation),
        expires_at=invitation.expires_at,
        is_active=invitation.is_active,
        copy_available=_is_invitation_usable(invitation) and bool(invitation.token_value),
    )


async def list_training_invitations(db: AsyncSession) -> list[TrainingInvitationPreview]:
    result = await db.execute(select(TrainingInvitation).order_by(TrainingInvitation.created_at.desc()))
    invitations = result.scalars().all()
    previews: list[TrainingInvitationPreview] = []
    for invitation in invitations:
        previews.append(
            TrainingInvitationPreview(
                id=invitation.id,
                name=invitation.name,
                token=invitation.token_value if _is_invitation_usable(invitation) else None,
                department_id=invitation.department_id,
                department_name=await _department_name(db, invitation.department_id),
                max_uses=invitation.max_uses,
                used_count=invitation.used_count,
                remaining_uses=_remaining_uses(invitation),
                expires_at=invitation.expires_at,
                is_active=bool(invitation.is_active and invitation.expires_at > utc_now()),
                copy_available=_is_invitation_usable(invitation) and bool(invitation.token_value),
            )
        )
    return previews


async def update_training_invitation(
    db: AsyncSession,
    invitation_id: int,
    payload: TrainingInvitationUpdate,
) -> TrainingInvitationPreview:
    result = await db.execute(select(TrainingInvitation).where(TrainingInvitation.id == invitation_id))
    invitation = result.scalar_one_or_none()
    if invitation is None:
        raise NotFoundException("Training invitation", invitation_id)

    data = payload.model_dump(exclude_unset=True)
    if "department_id" in data:
        await _ensure_department_exists(db, data["department_id"])
    if "expires_at" in data and data["expires_at"] is not None:
        data["expires_at"] = _normalize_expiration(data["expires_at"])
        if data["expires_at"] <= utc_now():
            raise BadRequestException("过期时间必须晚于当前时间")
    if "max_uses" in data and data["max_uses"] is not None and data["max_uses"] < int(invitation.used_count or 0):
        raise BadRequestException("人数上限不能小于已注册人数")

    for field, value in data.items():
        if field == "name" and value is not None:
            value = value.strip()
        setattr(invitation, field, value)

    await db.commit()
    await db.refresh(invitation)
    department_name = await _department_name(db, invitation.department_id)
    return TrainingInvitationPreview(
        id=invitation.id,
        name=invitation.name,
        token=invitation.token_value if _is_invitation_usable(invitation) else None,
        department_id=invitation.department_id,
        department_name=department_name,
        max_uses=invitation.max_uses,
        used_count=invitation.used_count,
        remaining_uses=_remaining_uses(invitation),
        expires_at=invitation.expires_at,
        is_active=invitation.is_active,
        copy_available=_is_invitation_usable(invitation) and bool(invitation.token_value),
    )


async def register_with_training_invitation(
    db: AsyncSession,
    payload: TrainingInvitationRegister,
) -> User:
    invitation = await _get_invitation_by_token(db, payload.token)
    _ensure_invitation_usable(invitation)

    username = payload.username.strip()
    email = payload.email.strip() if payload.email else None

    existing_user = await db.execute(select(User).where(User.username == username))
    if existing_user.scalar_one_or_none():
        raise ConflictException(f"用户名 '{username}' 已存在")

    if email:
        existing_email = await db.execute(select(User).where(User.email == email))
        if existing_email.scalar_one_or_none():
            raise ConflictException(f"邮箱 '{email}' 已被使用")

    role_result = await db.execute(select(Role).where(Role.code == "platform_user", Role.level == "system"))
    platform_role = role_result.scalar_one_or_none()
    if platform_role is None:
        raise BadRequestException("系统缺少 platform_user 角色，请先初始化权限")

    user = User(
        username=username,
        email=email,
        password_hash=get_password_hash(payload.password),
        full_name=(payload.full_name or username).strip(),
        department_id=invitation.department_id,
        source_type="registration_invite",
        source_ref=f"training_invitation:{invitation.id}",
        status="active",
        is_active=True,
        is_superuser=False,
        must_change_password=False,
    )
    db.add(user)
    await db.flush()
    db.add(
        UserRole(
            user_id=user.id,
            role_id=platform_role.id,
            scope_type="system",
            scope_id=None,
            granted_reason=f"training_invitation:{invitation.id}",
        )
    )
    invitation.used_count = int(invitation.used_count or 0) + 1
    await db.commit()
    await db.refresh(user)
    return user
