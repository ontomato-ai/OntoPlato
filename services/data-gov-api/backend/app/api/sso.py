"""问数平台 SSO 对接。"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.deps import get_current_user
from app.exceptions import (
    AppException,
    BadRequestException,
    ForbiddenException,
    UnauthorizedException,
)
from app.models import ExternalIdentity, SsoTicket, User
from app.schemas_base import BaseResponse, EMAIL_PATTERN, USERNAME_PATTERN
from app.services.external_namespace_binding_service import (
    ExternalNamespaceBindingService,
    normalize_root_namespace,
    validate_class_context,
)
from app.services.sso_contract import (
    SsoConfigurationError,
    is_legacy_sso_client_secret,
    is_explicit_sso_client_secret,
    resolve_sso_frontend_base_url,
)
from app.time_utils import utc_now
from core.security import create_access_token, create_refresh_token, get_password_hash

router = APIRouter(prefix="/sso", tags=["问数平台 SSO"])
_seen_nonces: dict[str, int] = {}
# `_safe_target_path` 的兜底落点：问数侧没指定落点时用它判断「要不要自动落到本人的项目」。
# 用户 2026-09-30：原来的哨兵是 `/platform`（平台管理层已下沉，该路径只靠前端遗留重定向兜着）。
# 改为 `/`：前端 `/` 由 resolveProjectEntry 解析到项目工作台，不再依赖兼容路径。
_DEFAULT_TARGET_PATH = "/"


class SsoError(AppException):
    """问数平台可读的 SSO 错误：稳定错误码 + 中文原因 + 可分支的明细。

    为什么要带明细：问数侧只会把 ``message`` 原样展示/记录，仅回一个 401 时
    运营分不清「密钥配错」「时钟偏差」「账号被锁定」还是「账号停用」。约定：

    - ``error_code``：机器可读的稳定错误码（``sso_account_locked`` 等）；
    - ``detail``：附加上下文（锁定时间、剩余秒数、失败次数、服务器时间等），
      不包含任何密钥或票据内容。
    """

    def __init__(
        self,
        status_code: int,
        error_code: str,
        message: str,
        *,
        detail: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        payload: dict[str, Any] = {"error_code": error_code, "message": message}
        if detail:
            payload.update(detail)
        super().__init__(status_code=status_code, detail=payload, headers=headers)


def _beijing_display(value) -> str:
    return (value + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")


def _utc_iso(value) -> str:
    return value.replace(microsecond=0).isoformat() + "Z"


def _account_status_error(user: User) -> SsoError | None:
    """账号状态门禁：能恢复的自动恢复，不能恢复的给出可读原因。

    临时锁定（密码错误次数过多）到期后自动解锁，与密码登录口径一致；
    未到期的锁定把失败次数与解锁时间一并返回，问数侧可以直接展示。
    """
    if user.status == "locked" and user.locked_until and user.locked_until <= utc_now():
        user.status = "active"
        user.locked_until = None
        user.failed_login_attempts = 0
        return None
    if user.status == "locked":
        attempts = int(user.failed_login_attempts or 0)
        if user.locked_until:
            retry_after = max(0, int((user.locked_until - utc_now()).total_seconds()))
            message = (
                f"账号已被锁定：密码错误次数过多（已连续失败 {attempts} 次），"
                f"请在 {_beijing_display(user.locked_until)} 后重试，或联系管理员解锁"
            )
            return SsoError(
                423,
                "sso_account_locked",
                message,
                detail={
                    "reason": "locked",
                    "failed_login_attempts": attempts,
                    "locked_until": _utc_iso(user.locked_until),
                    "locked_until_local": _beijing_display(user.locked_until),
                    "retry_after_seconds": retry_after,
                },
                headers={"Retry-After": str(retry_after)},
            )
        return SsoError(
            423,
            "sso_account_locked",
            "账号已被锁定，请联系管理员解锁",
            detail={
                "reason": "locked",
                "failed_login_attempts": attempts,
                "locked_until": None,
            },
        )
    if user.status == "disabled" or not user.is_active:
        return SsoError(
            403,
            "sso_account_disabled",
            "账号已停用，请联系管理员",
            detail={"reason": "disabled", "status": user.status},
        )
    if user.status not in {"active", "pending_initial_password"}:
        return SsoError(
            403,
            "sso_account_status_blocked",
            f"账号状态异常（{user.status}），请联系管理员",
            detail={"reason": "status", "status": user.status},
        )
    return None


class SsoTicketCreate(BaseModel):
    # 必填字段放宽为可选：让签名校验与「缺少字段」的**中文原因**由本模块给出，
    # 而不是在进入签名校验前先被全局 422 处理器用英文拦下。
    provider: str | None = None
    external_user_id: str | None = None
    username: str | None = None
    display_name: str | None = None
    email: str | None = None
    mobile: str | None = None
    target_path: str | None = None
    entry_type: str | None = None
    namespace: str | None = None
    class_path: str | None = None
    class_name: str | None = None
    # 2026-10-16：问数侧的域 ID。问数按「用户名 + 域」区分成员，同一个
    # `datagov_{本地用户名}` 可能被手工加进多个域 ⇒ 认人必须带域消歧。
    # 老版本问数不传该字段（可选），行为与之前一致。
    domain_id: str | None = None


class SsoConsumeRequest(BaseModel):
    ticket: str | None = None


@dataclass(frozen=True)
class NormalizedSsoIdentity:
    username: str
    full_name: str
    email: str | None


def _clean_text(value: str | None) -> str:
    return str(value or "").strip()


def _is_valid_local_username(value: str | None) -> bool:
    return bool(re.fullmatch(USERNAME_PATTERN, _clean_text(value)))


def _generated_sso_username(provider: str, external_user_id: str, digest_length: int = 20) -> str:
    safe_provider = (
        re.sub(r"[^A-Za-z0-9_.-]+", "_", _clean_text(provider)).strip("._-")
        or "external"
    )
    digest = hashlib.sha256(f"{provider}:{external_user_id}".encode("utf-8")).hexdigest()[:digest_length]
    return f"sso_{safe_provider[:40]}_{digest}"[:100]


def _normalize_sso_identity(payload: SsoTicketCreate) -> NormalizedSsoIdentity:
    external_username = _clean_text(payload.username)
    display_name = _clean_text(payload.display_name)
    email = _clean_text(payload.email)
    email_local_part = email.split("@", 1)[0] if "@" in email else ""
    candidates = (
        external_username,
        display_name,
        email_local_part,
        _clean_text(payload.external_user_id),
    )
    username = next((candidate for candidate in candidates if _is_valid_local_username(candidate)), None)
    if username is None:
        username = _generated_sso_username(payload.provider, payload.external_user_id)

    fields_are_reversed = (
        not _is_valid_local_username(external_username)
        and _is_valid_local_username(display_name)
    )
    full_name = external_username if fields_are_reversed else (display_name or external_username or username)
    normalized_email = email if email and re.fullmatch(EMAIL_PATTERN, email) else None
    return NormalizedSsoIdentity(username=username, full_name=full_name, email=normalized_email)


async def _available_sso_username(
    db: AsyncSession,
    *,
    preferred: str,
    provider: str,
    external_user_id: str,
    exclude_user_id: int | None = None,
) -> str:
    for candidate in (
        preferred,
        _generated_sso_username(provider, external_user_id, 20),
        _generated_sso_username(provider, external_user_id, 32),
    ):
        statement = select(User.id).where(User.username == candidate)
        if exclude_user_id is not None:
            statement = statement.where(User.id != exclude_user_id)
        if (await db.execute(statement)).scalar_one_or_none() is None:
            return candidate
    raise BadRequestException("unable to allocate local username for sso identity")


def _safe_target_path(value: str | None) -> str:
    if not value:
        return _DEFAULT_TARGET_PATH
    if value.startswith(("http://", "https://", "//", "javascript:")):
        return _DEFAULT_TARGET_PATH
    # 用户 2026-09-30（BUG 修复）：原白名单全是**已废弃的扁平路由**
    # （/overview、/data-access、/ontology-modeling、/knowledge、/data-application）——
    # 工作台改版后真实路径是 `/project/<id>/...`，于是问数侧传**合法深链反而被判非法**，
    # 被静默降级成落点，用户"从问数点进来没到指定页面"。
    # 现在按**当前**路径形态放行：根路径 `/` 与 `/project/...`。
    allowed = ("/project/", "/project", "/")
    # `/platform...` 是历史路径（平台管理层已下沉）：**翻译成 `/`** 交给 resolveProjectEntry，
    # 不再把死路径透传给前端（否则只能靠前端遗留重定向兜着，迟早随清理一起坏掉）。
    if value == "/platform" or value.startswith("/platform/"):
        return "/"
    return value if value.startswith(allowed) else _DEFAULT_TARGET_PATH


def _validated_entry_context(payload: SsoTicketCreate) -> dict[str, str | None]:
    entry_type = _clean_text(payload.entry_type) or None
    if entry_type is None:
        return {
            "entry_type": None,
            "namespace": None,
            "normalized_namespace": None,
            "class_path": None,
            "class_name": None,
        }
    if entry_type != "ontology_modeling":
        raise SsoError(
            400,
            "sso_invalid_entry_type",
            f"不支持的 SSO entry_type：{entry_type}（当前仅支持 ontology_modeling）",
            detail={"entry_type": entry_type},
        )
    namespace = normalize_root_namespace(payload.namespace)
    class_path, class_name = validate_class_context(
        namespace,
        payload.class_path,
        payload.class_name,
    )
    return {
        "entry_type": entry_type,
        "namespace": namespace,
        "normalized_namespace": namespace,
        "class_path": class_path,
        "class_name": class_name,
    }


def _client_secret(client_id: str) -> str:
    if client_id == settings.SSO_WENSHU_CLIENT_ID:
        secret = settings.SSO_WENSHU_CLIENT_SECRET
        if not secret:
            raise SsoError(500, "sso_server_misconfigured", "平台 SSO 未配置：请设置 SSO_WENSHU_CLIENT_SECRET")
        if not settings.DEBUG and not (
            is_explicit_sso_client_secret(secret)
            or (
                settings.SSO_ALLOW_LEGACY_DEFAULT_SECRET
                and is_legacy_sso_client_secret(secret)
            )
        ):
            raise SsoError(
                500,
                "sso_server_misconfigured",
                "平台 SSO 未正确配置：SSO_WENSHU_CLIENT_SECRET 必须显式设置，请联系平台管理员",
            )
        return secret
    raise SsoError(
        401,
        "sso_client_not_allowed",
        f"SSO 客户端未授权：X-SSO-Client-Id={client_id or '（缺失）'} 不被平台接受",
        detail={
            "client_id": client_id or None,
            "expected_client_id": settings.SSO_WENSHU_CLIENT_ID,
        },
    )


async def _raw_body(request: Request) -> str:
    body = await request.body()
    return body.decode("utf-8")


def _verify_signature(
    *,
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    body_json: str,
    signature: str,
    secret: str,
) -> None:
    try:
        request_ts = int(timestamp)
    except ValueError:
        raise SsoError(
            401,
            "sso_invalid_timestamp",
            f"X-SSO-Timestamp 不是合法的秒级时间戳：{timestamp or '（缺失）'}",
            detail={"timestamp": timestamp or None},
        )
    now_ts = int(time.time())
    drift = now_ts - request_ts
    if abs(drift) > settings.SSO_CLOCK_SKEW_SECONDS:
        raise SsoError(
            401,
            "sso_timestamp_expired",
            (
                "请求时间与平台服务器时间偏差过大（"
                f"{drift} 秒，允许 ±{settings.SSO_CLOCK_SKEW_SECONDS} 秒）；"
                "请检查问数服务器时钟同步"
            ),
            detail={
                "request_timestamp": request_ts,
                "server_timestamp": now_ts,
                "server_time": _utc_iso(utc_now()),
                "drift_seconds": drift,
                "allowed_skew_seconds": settings.SSO_CLOCK_SKEW_SECONDS,
            },
        )
    expired = [key for key, expires_at in _seen_nonces.items() if expires_at <= now_ts]
    for key in expired:
        _seen_nonces.pop(key, None)
    nonce_key = f"{path}:{nonce}"
    if nonce_key in _seen_nonces:
        raise SsoError(
            401,
            "sso_nonce_replayed",
            "X-SSO-Nonce 已被使用（防重放）；请为每次请求生成新的随机 nonce",
            detail={"nonce": nonce},
        )
    _seen_nonces[nonce_key] = now_ts + settings.SSO_CLOCK_SKEW_SECONDS
    sign_text = "\n".join([method.upper(), path, timestamp, nonce, body_json])
    expected = hmac.new(secret.encode("utf-8"), sign_text.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise SsoError(
            401,
            "sso_invalid_signature",
            "SSO 请求签名校验失败：请确认问数侧 SSO_WENSHU_CLIENT_SECRET 与平台一致，且签名原文按 method\\npath\\ntimestamp\\nnonce\\nbody 拼接",
            detail={
                "signature_path": path,
                "server_time": _utc_iso(utc_now()),
            },
        )


async def _resolve_user(db: AsyncSession, payload: SsoTicketCreate) -> User:
    normalized = _normalize_sso_identity(payload)
    result = await db.execute(
        select(ExternalIdentity).where(
            ExternalIdentity.provider == payload.provider,
            ExternalIdentity.external_user_id == payload.external_user_id,
        )
    )
    identity = result.scalar_one_or_none()
    if identity:
        user = await db.get(User, identity.local_user_id)
        if user:
            if not _is_valid_local_username(user.username):
                user.username = await _available_sso_username(
                    db,
                    preferred=normalized.username,
                    provider=payload.provider,
                    external_user_id=payload.external_user_id,
                    exclude_user_id=user.id,
                )
                user.full_name = normalized.full_name
            if user.email and not re.fullmatch(EMAIL_PATTERN, user.email):
                user.email = None
            identity.external_username = _clean_text(payload.username) or None
            identity.external_email = _clean_text(payload.email) or None
            identity.external_mobile = _clean_text(payload.mobile) or None
            identity.last_login_at = utc_now()
            return user

    result = await db.execute(select(User).where(User.username == normalized.username))
    user = result.scalar_one_or_none()
    if user is None and normalized.email:
        result = await db.execute(select(User).where(User.email == normalized.email))
        user = result.scalar_one_or_none()
    if user is None:
        # 问数域管理员账号（datagov_{本地用户名}）是本平台账号在问数侧的镜像：先按
        # 「域管理员账号（+ 域）→ 本地用户」的既有绑定认人，避免同一个自然人在两边各建一个账号。
        user = await _local_user_for_smartqa_admin(db, payload.username, payload.domain_id)
    if user is None:
        local_username = await _available_sso_username(
            db,
            preferred=normalized.username,
            provider=payload.provider,
            external_user_id=payload.external_user_id,
        )
        user = User(
            username=local_username,
            email=normalized.email,
            password_hash=get_password_hash(secrets.token_urlsafe(24)),
            full_name=normalized.full_name,
            status="active",
            is_active=True,
            is_superuser=False,
            must_change_password=False,
            token_version=1,
        )
        db.add(user)
        await db.flush()

    db.add(
        ExternalIdentity(
            provider=payload.provider,
            external_user_id=payload.external_user_id,
            local_user_id=user.id,
            external_username=_clean_text(payload.username) or None,
            external_email=_clean_text(payload.email) or None,
            external_mobile=_clean_text(payload.mobile) or None,
            created_at=utc_now(),
            last_login_at=utc_now(),
        )
    )
    return user


async def _local_user_for_smartqa_admin(
    db: AsyncSession,
    external_username: str,
    domain_id: str | None = None,
) -> User | None:
    """按问数域管理员账号反查本地用户（口径见 docs/integration/2026-09-21-…方案.md）。

    问数侧同一账号可能属于多个域（用户名 + 域）：票据带 ``domain_id`` 时精确匹配，
    不带且命中多行时**不猜**（返回 None，退回常规 SSO 匹配/建号流程）。
    """

    login_code = _clean_text(external_username)
    if not login_code:
        return None
    try:
        from services.smartqa_domain_binding_service import SmartqaDomainBindingService

        binding = await SmartqaDomainBindingService(db).binding_for_admin_login_code(
            login_code, domain_id=domain_id
        )
    except Exception:  # SSO 主链路不能被建域模块的可选依赖拖垮
        return None
    if binding is None:
        return None
    return await db.get(User, binding.local_user_id)


async def _resolve_project_landing(db: AsyncSession, user: User, ticket: SsoTicket) -> str:
    """未显式指定落点时的项目落点：单项目直达，多项目进「选择项目」。"""

    from app.services.external_namespace_binding_service import (
        ExternalNamespaceBindingService,
    )

    projects = await ExternalNamespaceBindingService(db).list_manageable_projects(user)
    if len(projects) == 1:
        return f"/project/{int(projects[0]['id'])}/workbench"
    if len(projects) > 1:
        ticket.entry_type = "project"
        ticket.entry_context_id = "sso_ctx_" + secrets.token_urlsafe(32)
        ticket.entry_context_expires_at = utc_now() + timedelta(
            seconds=settings.SSO_ENTRY_CONTEXT_TTL_SECONDS
        )
        return f"/integrations/wenshu/projects?entry_context={ticket.entry_context_id}"
    return ticket.target_path or "/"


@router.post("/tickets", response_model=BaseResponse)
async def create_ticket(
    payload: SsoTicketCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_sso_client_id: str = Header(..., alias="X-SSO-Client-Id"),
    x_sso_timestamp: str = Header(..., alias="X-SSO-Timestamp"),
    x_sso_nonce: str = Header(..., alias="X-SSO-Nonce"),
    x_sso_signature: str = Header(..., alias="X-SSO-Signature"),
):
    secret = _client_secret(x_sso_client_id)
    body_json = await _raw_body(request)
    _verify_signature(
        method="POST",
        path=f"{settings.API_V1_PREFIX}/sso/tickets",
        timestamp=x_sso_timestamp,
        nonce=x_sso_nonce,
        body_json=body_json,
        signature=x_sso_signature,
        secret=secret,
    )
    missing = [
        field
        for field, value in (
            ("provider", payload.provider),
            ("external_user_id", payload.external_user_id),
            ("username", payload.username),
        )
        if not value
    ]
    if missing:
        raise SsoError(
            400,
            "sso_invalid_payload",
            "SSO 票据请求缺少必要字段：" + "、".join(missing),
            detail={"missing_fields": missing},
        )
    if payload.provider != "wenshu":
        raise SsoError(
            400,
            "sso_unsupported_provider",
            f"不支持的 SSO provider：{payload.provider}（当前仅支持 wenshu）",
            detail={"provider": payload.provider},
        )
    entry_context = _validated_entry_context(payload)
    try:
        frontend_base = resolve_sso_frontend_base_url(
            settings.SSO_FRONTEND_BASE_URL,
            str(request.base_url).rstrip("/"),
            debug=settings.DEBUG,
        )
    except SsoConfigurationError as exc:
        raise SsoError(
            500,
            "sso_server_misconfigured",
            f"平台 SSO 跳转地址配置无效：{exc}；请联系平台管理员检查 SSO_FRONTEND_BASE_URL",
        ) from exc
    user = await _resolve_user(db, payload)
    blocked = _account_status_error(user)
    if blocked is not None:
        # 临时锁定到期时 `_account_status_error` 会就地解除锁定，这里先把解除结果落库。
        await db.commit()
        raise blocked

    ticket = "sso_tkt_" + secrets.token_urlsafe(32)
    target_path = _safe_target_path(payload.target_path)
    db.add(
        SsoTicket(
            ticket=ticket,
            provider=payload.provider,
            external_user_id=payload.external_user_id,
            local_user_id=user.id,
            target_path=target_path,
            expires_at=utc_now() + timedelta(seconds=settings.SSO_TICKET_TTL_SECONDS),
            **entry_context,
        )
    )
    await db.commit()
    return BaseResponse.ok(data={
        "ticket": ticket,
        "expires_in": settings.SSO_TICKET_TTL_SECONDS,
        "redirect_url": f"{frontend_base}/sso/callback?ticket={ticket}",
    })


@router.post("/consume", response_model=BaseResponse)
async def consume_ticket(payload: SsoConsumeRequest, db: AsyncSession = Depends(get_db)):
    if not _clean_text(payload.ticket):
        raise SsoError(
            400,
            "sso_invalid_payload",
            "SSO 票据兑换请求缺少 ticket",
            detail={"missing_fields": ["ticket"]},
        )
    result = await db.execute(select(SsoTicket).where(SsoTicket.ticket == payload.ticket))
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise SsoError(
            404,
            "sso_ticket_not_found",
            "登录票据不存在或已被清理，请从问数平台重新进入",
        )
    if ticket.used_at:
        raise SsoError(
            409,
            "sso_ticket_used",
            "登录票据已被使用（每个票据只能登录一次），请从问数平台重新进入",
            detail={"used_at": _utc_iso(ticket.used_at)},
        )
    if ticket.expires_at < utc_now():
        raise SsoError(
            410,
            "sso_ticket_expired",
            (
                f"登录票据已过期（有效期 {settings.SSO_TICKET_TTL_SECONDS} 秒），"
                "请从问数平台重新进入"
            ),
            detail={
                "expires_at": _utc_iso(ticket.expires_at),
                "ttl_seconds": settings.SSO_TICKET_TTL_SECONDS,
            },
        )
    user = await db.get(User, ticket.local_user_id)
    if user is None:
        raise SsoError(
            401,
            "sso_user_not_found",
            "登录票据关联的平台账号不存在，请联系管理员",
        )
    blocked = _account_status_error(user)
    if blocked is not None:
        await db.commit()
        raise blocked
    ticket.used_at = utc_now()
    user.last_login_at = utc_now()
    target_path = ticket.target_path
    if ticket.entry_type == "ontology_modeling":
        ticket.entry_context_id = "sso_ctx_" + secrets.token_urlsafe(32)
        ticket.entry_context_expires_at = utc_now() + timedelta(
            seconds=settings.SSO_ENTRY_CONTEXT_TTL_SECONDS
        )
        resolution = await ExternalNamespaceBindingService(db).resolve_entry(ticket, user)
        target_path = resolution.target_path
    elif target_path == _DEFAULT_TARGET_PATH:
        # 问数侧没指定落点（或给了白名单外的路径）时，自动落到「本人的项目」：
        # 单项目直达工作台，多项目进「选择项目」页（一人多项目不猜）。
        target_path = await _resolve_project_landing(db, user, ticket)
    access_token = create_access_token(user.id, user.token_version, user.is_superuser)
    refresh_token = create_refresh_token(user.id, user.token_version)
    await db.commit()
    return BaseResponse.ok(data={
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "target_path": target_path,
        "user": {
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "email": user.email,
            "status": user.status,
            "is_superuser": user.is_superuser,
            "token_version": user.token_version,
        },
    })


@router.get("/project-entry/{entry_context_id}", response_model=BaseResponse)
async def get_project_entry_context(
    entry_context_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """「选择项目」页读取入口上下文：列出本人可进入的项目。

    一人多项目时不猜落点；单个项目时直接给工作台路径，页面无需再选。
    """

    ticket = await db.scalar(
        select(SsoTicket).where(SsoTicket.entry_context_id == entry_context_id)
    )
    if (
        ticket is None
        or ticket.used_at is None
        or ticket.entry_type != "project"
        or ticket.entry_context_expires_at is None
        or ticket.entry_context_expires_at < utc_now()
    ):
        raise UnauthorizedException("入口上下文无效或已过期")
    if ticket.local_user_id != current_user.id:
        raise ForbiddenException("入口上下文不属于当前登录用户")

    projects = await ExternalNamespaceBindingService(db).list_manageable_projects(current_user)
    return BaseResponse.ok(data={
        "entry_context": entry_context_id,
        "target_path": (
            f"/project/{int(projects[0]['id'])}/workbench" if len(projects) == 1 else None
        ),
        "projects": projects,
    })

