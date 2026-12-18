"""依赖注入"""
from typing import Callable, Optional
from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.config import settings
from app.database import get_db
from app.models import Permission, User
from app.exceptions import UnauthorizedException, ForbiddenException
from app.services.authz import AuthorizationService
from app.services.authz.constants import ACTIVE_USER_STATUSES, DEFAULT_ACTION
from app.services.authz.scope_resolver import normalize_scope

# OAuth2 scheme — auto_error=False so that API key headers can be checked first.
oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_PREFIX}/auth/login",
    auto_error=False,
)


async def _resolve_api_key_identity(
    request: Request,
    db: AsyncSession,
) -> User | None:
    """If X-API-Key-ID / X-API-Key-Secret headers are present and contain a valid
    API key with ontology.manage.* scope, resolve to the bound service user.

    Returns None when no API key headers present, or key not applicable.
    """
    from app.models.api_platform import APIClient, APIKey

    key_id = (request.headers.get("X-API-Key-ID") or "").strip()
    if not key_id:
        return None
    key_secret = (request.headers.get("X-API-Key-Secret") or "").strip()
    if not key_secret:
        return None

    # verify the key
    result = await db.execute(select(APIKey).where(APIKey.key_id == key_id))
    api_key: Optional[APIKey] = result.scalar_one_or_none()
    if api_key is None or not api_key.is_active:
        return None

    from app.middleware.api_platform import hash_secret, verify_secret
    from datetime import datetime as dt

    if api_key.expires_at and api_key.expires_at < dt.utcnow():
        return None
    if not verify_secret(key_secret, api_key.key_secret_hash):
        return None

    # the key must carry an ontology manage scope
    key_scopes = {str(s).strip() for s in (api_key.scopes or [])}
    if "ontology.manage.read" not in key_scopes and "ontology.manage.write" not in key_scopes:
        return None

    # resolve the service user via APIClient.source_ref → User.source_ref
    result = await db.execute(
        select(APIClient).where(APIClient.id == api_key.client_id)
    )
    client = result.scalar_one_or_none()
    if client is None or not client.is_active:
        return None
    client_tenant = str(client.tenant_id or "").strip()
    if not client_tenant:
        return None

    # look up service user by source_type + source_ref (= tenant_id)
    result = await db.execute(
        select(User).where(
            User.source_type == "ontology_integration",
            User.source_ref == client_tenant,
            User.is_active.is_(True),
            User.status == "active",
        )
    )
    service_user = result.scalar_one_or_none()
    return service_user


async def get_current_identity(
    request: Request = None,
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """获取当前身份——优先 API Key（ontology.manage.* Scope），否则 JWT。"""
    # 1) Try API key identity (only when request is available)
    if request is not None:
        service_user = await _resolve_api_key_identity(request, db)
        if service_user is not None:
            return service_user

    # 2) Fall back to JWT
    if not token:
        raise UnauthorizedException("请提供认证凭据（登录令牌或 API Key）")

    credentials_exception = UnauthorizedException("登录凭证无效")

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id = payload.get("sub")
        token_version = int(payload.get("token_version", 1))
        if not user_id:
            raise credentials_exception
    except (JWTError, ValueError):
        raise credentials_exception

    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()

    if user is None:
        raise credentials_exception
    if user.token_version != token_version:
        raise UnauthorizedException("登录状态已失效，请重新登录")
    if user.status not in ACTIVE_USER_STATUSES:
        raise ForbiddenException("当前账号不可访问系统")

    # 用户 2026-09-30（等保「身份鉴别」）：**会话空闲超时**。
    # 策略关闭时（默认）只做一次带缓存的开关判定，**完全不碰 Redis**，行为与以前一致。
    idle_enabled, idle_minutes = await _session_idle_policy(db)
    if idle_enabled:
        from services.session_guard import session_alive, touch_session

        if not await session_alive(user_id, token_version):
            raise UnauthorizedException("会话空闲超时，请重新登录")
        await touch_session(user_id, token_version, idle_minutes)

    from services.platform_model_runtime import (
        PlatformModelError,
        is_platform_model_mode,
        resolve_user_primary_domain_id,
        resolve_verified_domain_id,
        set_current_platform_domain_id,
    )

    if is_platform_model_mode():
        # Always reset request context first so no stale domain can leak across requests.
        set_current_platform_domain_id(None)
        raw_project_id = None
        if request is not None:
            raw_project_id = (
                request.path_params.get("project_id")
                or request.query_params.get("project_id")
            )
        if raw_project_id not in (None, "", "0", 0):
            try:
                domain_id = await resolve_verified_domain_id(
                    db,
                    project_id=int(raw_project_id),
                    user=user,
                )
                set_current_platform_domain_id(domain_id)
            except (PlatformModelError, ValueError):
                set_current_platform_domain_id(None)
        else:
            primary_domain = await resolve_user_primary_domain_id(db, user)
            set_current_platform_domain_id(primary_domain)

    return user


# 「会话空闲超时」策略的**进程内缓存**：策略是全局配置，允许秒级延迟，
# 这样开启后也不会每个请求都查一次库。
_IDLE_POLICY_CACHE: dict = {"checked_at": 0.0, "enabled": False, "minutes": 30}


async def _session_idle_policy(db: AsyncSession) -> tuple[bool, int]:
    """读取「会话空闲超时」开关与时长（10 秒进程内缓存；读取失败按"关闭"处理，不影响请求）。"""
    import time as _time

    now = _time.monotonic()
    if now - float(_IDLE_POLICY_CACHE.get("checked_at") or 0.0) < 10:
        return bool(_IDLE_POLICY_CACHE.get("enabled")), int(_IDLE_POLICY_CACHE.get("minutes") or 30)

    enabled, minutes = False, 30
    try:
        from services.security_policy import load_security_policy

        policy = await load_security_policy(db)
        enabled = bool(policy.get("session_timeout_enabled"))
        minutes = int(policy.get("session_idle_minutes") or 30)
    except Exception:
        enabled, minutes = False, 30

    _IDLE_POLICY_CACHE.update({"checked_at": now, "enabled": enabled, "minutes": minutes})
    return enabled, minutes


async def get_current_user(
    current_user: User = Depends(get_current_identity)
) -> User:
    """兼容旧命名，统一代理到新身份依赖"""
    return current_user


async def get_current_active_user(
    current_user: User = Depends(get_current_identity)
) -> User:
    """获取当前可访问系统的活跃身份"""
    return current_user


async def get_current_superuser(
    current_user: User = Depends(get_current_identity)
) -> User:
    """获取当前超级用户"""
    if not current_user.is_superuser:
        raise ForbiddenException("需要超级管理员权限")
    return current_user


def _resolve_scope_from_request(
    request: Request,
    scope_getter: Callable | tuple[str, int | None] | None,
) -> tuple[str | None, int | None]:
    """统一解析权限判定所需的作用域"""
    if scope_getter is None:
        return None, None
    if callable(scope_getter):
        return scope_getter(request)
    if isinstance(scope_getter, tuple) and len(scope_getter) == 2:
        return scope_getter
    raise ForbiddenException("无效的作用域解析配置")


def _request_project_id(request: Request) -> int | None:
    raw_project_id = request.path_params.get("project_id")
    if raw_project_id is None:
        raw_project_id = request.query_params.get("project_id")
    if raw_project_id is None:
        return None
    try:
        return int(raw_project_id)
    except (TypeError, ValueError):
        raise ForbiddenException("无效的项目作用域")


async def resolve_permission_scope(
    db: AsyncSession,
    request: Request,
    permission_code: str,
    scope_getter: Callable | tuple[str, int | None] | None,
) -> tuple[str, int | None]:
    """按显式配置或权限声明解析授权作用域。"""
    if scope_getter is not None:
        return normalize_scope(*_resolve_scope_from_request(request, scope_getter))

    result = await db.execute(
        select(Permission).where(
            Permission.code == permission_code,
            Permission.is_active.is_(True),
        )
    )
    permission = result.scalar_one_or_none()
    if permission is None:
        raise ForbiddenException(f"未定义权限: {permission_code}")

    if permission.scope_level == "system":
        return "system", None
    if permission.scope_level == "project":
        project_id = _request_project_id(request)
        if project_id is None:
            raise ForbiddenException(f"权限 {permission_code} 缺少项目作用域")
        return "project", project_id
    raise ForbiddenException(f"不支持的权限作用域: {permission.scope_level}")


def require_permission(
    permission_code: str,
    scope_getter: Callable | tuple[str, int | None] | None = None,
    action: str = DEFAULT_ACTION,
):
    """统一功能权限依赖"""

    async def checker(
        request: Request,
        current_user: User = Depends(get_current_identity),
        db: AsyncSession = Depends(get_db),
    ) -> User:
        scope_type, scope_id = await resolve_permission_scope(
            db,
            request,
            permission_code,
            scope_getter,
        )
        authz = AuthorizationService(db)
        allowed = await authz.has_permission(
            user=current_user,
            permission_code=permission_code,
            scope_type=scope_type,
            scope_id=scope_id,
            action=action,
        )
        if not allowed:
            raise ForbiddenException(f"缺少权限: {permission_code}")
        return current_user

    return checker


def require_role(_roles: list):
    """兼容旧调用，统一转向新授权体系"""
    raise RuntimeError("require_role 已废弃，请改用 require_permission")


def require_any_permission(
    permission_codes: list,
    scope_getter: Callable | tuple[str, int | None] | None = None,
    action: str = DEFAULT_ACTION,
):
    """任一权限命中即通过。

    用户 2026-10-10：用于"查看或管理"这类并列口径。场景：用户列表原来只认 `system.user.manage`，
    三员分立后安全管理员需要**看得到**账号锁定状态（新增 `system.user.view`），但既不能因此
    把老角色的入口收窄（只有 manage、没有 view 的自定义角色必须照旧能进），也不能让他拿到写权限。
    因此这里只放行"任意一个"，写操作仍然各自要求自己的权限点。
    """

    codes = [str(code) for code in (permission_codes or []) if code]

    async def checker(
        request: Request,
        current_user: User = Depends(get_current_identity),
        db: AsyncSession = Depends(get_db),
    ) -> User:
        authz = AuthorizationService(db)
        for code in codes:
            scope_type, scope_id = await resolve_permission_scope(db, request, code, scope_getter)
            allowed = await authz.has_permission(
                user=current_user,
                permission_code=code,
                scope_type=scope_type,
                scope_id=scope_id,
                action=action,
            )
            if allowed:
                return current_user
        raise ForbiddenException(f"缺少权限: {' 或 '.join(codes)}")

    return checker
