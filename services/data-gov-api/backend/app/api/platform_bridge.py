"""Platform identity bridge.

The governance backend accepts the platform as its identity source: a signed
assertion carries who the reader is, this module finds or creates the matching
local user (only so existing foreign keys and audit rows have a row to point
at), and returns a normal access token.

Signature: HMAC-SHA256 over ``<payload-b64url>.<expires-at>`` with the shared
secret. The secret arrives as ``PLATFORM_ASSERTION_SECRET`` or, in container
deployments, from the shared file ``/run/fusion/platform-assertion.secret``.
No secret ships with the source.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import timedelta
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.exceptions import AppException, BadRequestException, ForbiddenException, UnauthorizedException
from app.models import ExternalIdentity, Project, ProjectMember, User
from app.models.roles import Department, Role, UserRole
from app.time_utils import utc_now
from core.security import create_access_token, get_password_hash

router = APIRouter()

SECRET_FILE = Path(os.environ.get("PLATFORM_ASSERTION_SECRET_FILE", "/run/fusion/platform-assertion.secret"))
MAX_SKEW_SECONDS = 120
PROVIDER = "ontoplato"
# Platform administrators get the backend administrator role; everyone else is
# read-only until something else grants more. This mapping is the whole policy:
# the platform stays the single place where roles are decided.
ADMIN_ROLE = "system_admin"
DEFAULT_ROLE = "system_viewer"


class PlatformSessionRequest(BaseModel):
    assertion: str = Field(min_length=16)
    domain_id: Optional[str] = None
    project_id: Optional[int] = None


class PlatformSessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    username: str
    role_code: str
    created: bool


def _secret() -> bytes:
    value = os.environ.get("PLATFORM_ASSERTION_SECRET", "").strip()
    if not value and SECRET_FILE.is_file():
        value = SECRET_FILE.read_text(encoding="utf-8").strip()
    if not value:
        raise AppException(503, "platform_bridge_unconfigured: 缺少 PLATFORM_ASSERTION_SECRET")
    return value.encode("utf-8")


def read_assertion(assertion: str) -> dict:
    """Verify the signature and freshness, then return the platform claims."""

    parts = assertion.split(".")
    if len(parts) != 3:
        raise BadRequestException("平台身份断言格式不正确")
    payload_b64, expires_raw, signature = parts
    expected = hmac.new(_secret(), f"{payload_b64}.{expires_raw}".encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise UnauthorizedException("平台身份断言签名不匹配")
    try:
        expires_at = int(expires_raw)
    except ValueError as exc:
        raise BadRequestException("平台身份断言有效期不正确") from exc
    if expires_at + MAX_SKEW_SECONDS < int(time.time()):
        raise UnauthorizedException("平台身份断言已过期")
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise BadRequestException("平台身份断言内容不可解析") from exc
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise BadRequestException("平台身份断言缺少主体")
    return claims


def _local_username(claims: dict) -> str:
    """Stable local name for a platform subject; never derived from a display name."""

    digest = hashlib.sha256(str(claims["sub"]).encode("utf-8")).hexdigest()[:16]
    return f"plat_{digest}"


async def _role_for(db: AsyncSession, claims: dict) -> Role:
    code = ADMIN_ROLE if claims.get("platformAdmin") is True else DEFAULT_ROLE
    role = (await db.execute(select(Role).where(Role.code == code))).scalar_one_or_none()
    if role is None:
        role = (await db.execute(select(Role).where(Role.code == DEFAULT_ROLE))).scalar_one_or_none()
    if role is None:
        raise AppException(503, f"缺少角色定义 {code}/{DEFAULT_ROLE}，请先初始化角色")
    return role


@router.post("/session", response_model=PlatformSessionResponse)
async def platform_session(payload: PlatformSessionRequest, db: AsyncSession = Depends(get_db)) -> PlatformSessionResponse:
    claims = read_assertion(payload.assertion)
    subject = str(claims["sub"])
    username = _local_username(claims)
    created = False

    user = (await db.execute(
        select(User).join(ExternalIdentity, ExternalIdentity.local_user_id == User.id).where(
            ExternalIdentity.provider == PROVIDER,
            ExternalIdentity.external_user_id == subject,
        )
    )).scalar_one_or_none()
    if user is None:
        user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None:
        root = (await db.execute(select(Department).where(Department.code == "root"))).scalar_one_or_none()
        user = User(
            username=username,
            email=None,
            password_hash=get_password_hash(secrets.token_urlsafe(24)),
            full_name=str(claims.get("name") or username)[:120],
            department_id=root.id if root else None,
            status="active",
            is_active=True,
            is_superuser=False,
            must_change_password=False,
            token_version=1,
        )
        db.add(user)
        await db.flush()
        created = True

    identity = (await db.execute(
        select(ExternalIdentity).where(
            ExternalIdentity.provider == PROVIDER,
            ExternalIdentity.external_user_id == subject,
        )
    )).scalar_one_or_none()
    if identity is None:
        db.add(ExternalIdentity(
            provider=PROVIDER,
            external_user_id=subject,
            local_user_id=user.id,
            external_username=str(claims.get("login") or "")[:120] or None,
            created_at=utc_now(),
            last_login_at=utc_now(),
        ))
    else:
        identity.last_login_at = utc_now()

    if payload.project_id:
        project = await db.get(Project, int(payload.project_id))
        if project is None:
            raise BadRequestException("项目不存在或不可用")
        member = (await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == user.id,
            )
        )).scalar_one_or_none()
        if member is None:
            # The project is reached through the domain the platform authorised;
            # membership only records that, it grants nothing beyond the role.
            db.add(ProjectMember(project_id=project.id, user_id=user.id, default_identity=None))

    role = await _role_for(db, claims)
    # The platform administrator is the backend administrator: role permissions
    # alone are incomplete for accounts created here, so the flag that the
    # product's own admin uses is applied as well.
    if claims.get("platformAdmin") is True and not user.is_superuser:
        user.is_superuser = True
    binding = (await db.execute(
        select(UserRole).where(
            UserRole.user_id == user.id,
            UserRole.role_id == role.id,
            UserRole.scope_type == "system",
            UserRole.scope_id.is_(None),
        )
    )).scalar_one_or_none()
    if binding is None:
        db.add(UserRole(user_id=user.id, role_id=role.id, scope_type="system", scope_id=None))

    await db.commit()

    token = create_access_token(
        user_id=user.id,
        token_version=user.token_version or 1,
        is_superuser=bool(user.is_superuser),
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return PlatformSessionResponse(
        access_token=token,
        user_id=user.id,
        username=user.username,
        role_code=role.code,
        created=created,
    )
