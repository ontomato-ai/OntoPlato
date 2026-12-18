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

import httpx
import json
import os
import secrets
import time
from datetime import timedelta
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.exceptions import AppException, BadRequestException, ForbiddenException, UnauthorizedException
from app.models import ExternalIdentity, Project, ProjectMember, User
from app.models.roles import Department, Role, UserRole
from app.time_utils import utc_now
from core.security import create_access_token, get_password_hash
from services.platform_model_runtime import PLATFORM_MODEL_MANAGE_SETTING_KEY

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
    project_id: Optional[int] = None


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


async def _assert_platform_member(domain_id: str, user_id: str, login: str = "") -> None:
    """每次换会话都向平台确认一次成员资格。

    平台是成员关系的唯一来源：把读者移出域之后，下一次换会话必须立刻失效，
    而不是等本地缓存或下一次开通。未配置时直接拒绝（融合部署必须配置）。
    """
    base = os.environ.get("PLATFORM_MEMBERS_URL", "").strip().rstrip("/")
    if not base:
        raise AppException(503, "platform_membership_unconfigured: 缺少 PLATFORM_MEMBERS_URL")
    secret = _secret()
    timestamp = str(int(time.time()))
    signature = hmac.new(secret, f"{domain_id}.{timestamp}".encode(), hashlib.sha256).hexdigest()
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(
                f"{base}/{domain_id}",
                headers={
                    "x-platform-timestamp": timestamp,
                    "x-platform-signature": signature,
                },
            )
    except httpx.HTTPError as exc:
        raise AppException(503, f"platform_membership_unavailable: {exc}") from exc
    if response.status_code == 401:
        raise AppException(503, "platform_membership_rejected: 平台拒绝这次成员查询")
    if response.status_code >= 500:
        raise AppException(503, "platform_membership_unavailable: 平台成员服务不可用")
    if response.status_code != 200:
        raise AppException(403, "platform_membership_forbidden: 平台成员查询失败")
    members = response.json().get("members") or []
    # 平台侧的 sub 可能带数字用户 id，也可能只有登录名；两者都算成员。
    wanted = {value for value in (user_id, login) if value}
    if not any(
        wanted & {str(item.get("userId") or ""), str(item.get("loginCode") or ""), str(item.get("userName") or "")}
        and item.get("active", True)
        for item in members
    ):
        raise AppException(403, "platform_membership_revoked: 你已不在该域的成员列表中")


async def _ensure_domain_project(db: AsyncSession, domain: str) -> Project | None:
    """Return the domain's governance project, creating one when the domain has none.

    The platform application is not scoped to a platform project: two domains opening the
    same application must not share project 1. The domain binding is the routing key.
    """
    domain = str(domain or "").strip()
    if not domain:
        return None
    existing = (await db.execute(
        select(Project).where(Project.config.op("->>")("platform_domain_id") == domain).order_by(Project.id)
    )).scalars().first()
    if existing is not None:
        return existing
    next_id = int((await db.scalar(select(func.max(Project.id)))) or 0) + 1
    project = Project(
        id=next_id,
        name="数据治理项目",
        description="由平台首次访问自动创建",
        work_dir=f"projects/{next_id}",
        status="active",
        config={"platform_domain_id": domain, "provisioned_by": "platform_session", "platform_primary": True},
    )
    db.add(project)
    await db.flush()
    await db.execute(text(
        "select setval(pg_get_serial_sequence('projects','id'), greatest((select coalesce(max(id), 0) from projects), :project_id))"
    ), {"project_id": next_id})
    return project


@router.post("/session", response_model=PlatformSessionResponse)
async def platform_session(payload: PlatformSessionRequest, db: AsyncSession = Depends(get_db)) -> PlatformSessionResponse:
    claims = read_assertion(payload.assertion)
    domain_claim = str(claims.get("domainId") or "")
    subject_claim = str(claims.get("sub") or "")
    claim_domain, _, claim_user = subject_claim.partition(":")
    await _assert_platform_member(domain_claim or claim_domain, claim_user or subject_claim, str(claims.get("login") or ""))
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

    current_domain = (domain_claim or claim_domain).strip()
    resolved_project: Project | None = None
    if not payload.project_id:
        resolved_project = await _ensure_domain_project(db, current_domain)
    if payload.project_id:
        project = await db.get(Project, int(payload.project_id))
        if project is None:
            # Provision the governance project on first access when an explicit
            # platform projectId is passed, bound to the verified current domain.
            bound_count = (await db.execute(
                select(Project.id).where(Project.config.op("->>")("platform_domain_id") == current_domain)
            )).scalars().all()
            project = Project(
                id=int(payload.project_id),
                name=f"平台项目 {int(payload.project_id)}",
                description="由平台首次访问自动创建",
                work_dir=f"projects/{int(payload.project_id)}",
                status="active",
                config={
                    "platform_domain_id": current_domain,
                    "provisioned_by": "platform_session",
                    "platform_primary": not bound_count,
                },
            )
            db.add(project)
            await db.flush()
            await db.execute(text(
                "select setval(pg_get_serial_sequence('projects','id'), "
                "greatest((select coalesce(max(id), 0) from projects), :project_id))"
            ), {"project_id": int(payload.project_id)})
        else:
            # Explicit project requests must be proven to belong to the verified current domain.
            owner_domain = str((project.config or {}).get("platform_domain_id") or "").strip()
            if not current_domain or owner_domain != current_domain:
                raise ForbiddenException("Project does not belong to the current platform domain")
        resolved_project = project

    if resolved_project is not None:
        member = (await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == resolved_project.id,
                ProjectMember.user_id == user.id,
            )
        )).scalar_one_or_none()
        if member is None:
            # The project is reached through the domain the platform authorised;
            # membership only records that, it grants nothing beyond the role.
            db.add(ProjectMember(project_id=resolved_project.id, user_id=user.id, default_identity=None))
    role = await _role_for(db, claims)
    # Reconcile platform administrator status on every exchange so revoking
    # platform admin rights also revokes backend superuser access.
    is_platform_admin = claims.get("platformAdmin") is True
    if bool(user.is_superuser) != is_platform_admin:
        user.is_superuser = is_platform_admin

    # Persist authoritative model-config management capability from the platform
    # assertion instead of deriving it from local role names.
    can_manage_models = claims.get("canManageModels") is True
    next_settings = dict(user.settings or {}) if isinstance(user.settings, dict) else {}
    if next_settings.get(PLATFORM_MODEL_MANAGE_SETTING_KEY) is not can_manage_models:
        next_settings[PLATFORM_MODEL_MANAGE_SETTING_KEY] = can_manage_models
        user.settings = next_settings

    # Reconcile system role binding when platformAdmin status changes.
    opposite_code = DEFAULT_ROLE if role.code == ADMIN_ROLE else ADMIN_ROLE
    opposite_role = (await db.execute(select(Role).where(Role.code == opposite_code))).scalar_one_or_none()
    if opposite_role is not None:
        stale_binding = (await db.execute(
            select(UserRole).where(
                UserRole.user_id == user.id,
                UserRole.role_id == opposite_role.id,
                UserRole.scope_type == "system",
                UserRole.scope_id.is_(None),
            )
        )).scalar_one_or_none()
        if stale_binding is not None:
            await db.delete(stale_binding)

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
        project_id=int(resolved_project.id) if resolved_project is not None else None,
    )

class PlatformProjectAccessResponse(BaseModel):
    project_ids: list[int] = Field(default_factory=list)
    default_project_id: int | None = None


@router.get("/projects", response_model=PlatformProjectAccessResponse)
async def platform_projects_for_subject(
    subject: str,
    db: AsyncSession = Depends(get_db),
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
) -> PlatformProjectAccessResponse:
    """Return the governance projects a platform identity may read.

    Service-to-service: the sync read bridge has no user session of its own, so it presents
    the shared internal token and asks which projects the platform subject (domain:user) is a
    member of. Membership is the only source of truth; there is no static domain mapping.
    """
    expected = os.environ.get("DATA_SYNC_INTERNAL_TOKEN", "").strip()
    if not expected or not hmac.compare_digest(str(x_data_sync_token or ""), expected):
        raise UnauthorizedException("invalid internal token")
    identity = (await db.execute(
        select(ExternalIdentity).where(
            ExternalIdentity.provider == PROVIDER,
            ExternalIdentity.external_user_id == str(subject or ""),
        )
    )).scalar_one_or_none()
    if identity is None:
        return PlatformProjectAccessResponse(project_ids=[])
    user = await db.get(User, identity.local_user_id)
    if user is None or not user.is_active:
        return PlatformProjectAccessResponse(project_ids=[])
    domain = str(subject or "").partition(":")[0]
    # 项目按域归属路由：自动开通时写入 config.platform_domain_id，一个域只看到自己的项目。
    # 未写归属的历史项目回退到成员关系（普通用户）或全部（管理员）。
    bound = (await db.execute(
        select(Project.id).where(Project.config.op("->>")("platform_domain_id") == domain).order_by(Project.id)
    )).scalars().all()
    if bound:
        ids = bound
    elif user.is_superuser:
        ids = (await db.execute(select(Project.id).order_by(Project.id))).scalars().all()
    else:
        ids = (await db.execute(
            select(ProjectMember.project_id).where(ProjectMember.user_id == user.id).order_by(ProjectMember.project_id)
        )).scalars().all()
    primary = (await db.execute(
        select(Project.id).where(
            Project.config.op("->>")("platform_domain_id") == domain,
            Project.config.op("->>")("platform_primary") == "true",
        ).order_by(Project.id)
    )).scalars().all()
    ids_int = [int(value) for value in ids]
    default_id = int(primary[0]) if primary else (ids_int[0] if ids_int else None)
    return PlatformProjectAccessResponse(project_ids=ids_int, default_project_id=default_id)
