"""API 平台中间件 - Tenant 路由 + API Key 认证"""
import hashlib
import hmac
import secrets
import time
import ipaddress
from typing import Optional, List
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import Request, HTTPException, Depends
from fastapi.security import APIKeyHeader
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.database import AsyncSessionLocal
from app.models.api_platform import APIClient, APIKey, generate_tenant_schema_name
from app.log_config import get_logger

logger = get_logger(__name__)

# ============ Context 变量（线程安全）============

_current_tenant: ContextVar[Optional["TenantContext"]] = ContextVar(
    "current_tenant", default=None
)
_current_api_key: ContextVar[Optional[APIKey]] = ContextVar(
    "current_api_key", default=None
)


@dataclass
class TenantContext:
    """Tenant 上下文"""
    tenant_id: str
    schema_name: str
    client_id: int
    plan: str
    query_quota_monthly: int
    rate_limit_rpm: int
    rate_limit_rpd: int


def get_current_tenant() -> Optional[TenantContext]:
    return _current_tenant.get()


def get_current_api_key() -> Optional[APIKey]:
    return _current_api_key.get()


# ============ 安全工具 ============


def hash_secret(secret: str, salt: str = "") -> str:
    """对 API Key secret 做 SHA-256 哈希"""
    combined = f"{secret}{salt}"
    return hashlib.sha256(combined.encode()).hexdigest()


def verify_secret(secret: str, hashed: str, salt: str = "") -> bool:
    """验证 API Key secret"""
    return hmac.compare_digest(hash_secret(secret, salt), hashed)


def generate_api_key_pair() -> tuple[str, str]:
    """生成 API Key ID + Secret 对"""
    key_id = f"ak_{secrets.token_hex(8)}"
    key_secret = secrets.token_urlsafe(32)
    return key_id, key_secret


def check_ip_whitelist(client_ip: str, allowed_ips: Optional[List[str]]) -> bool:
    """检查 IP 是否在白名单中"""
    if not allowed_ips:
        return True
    try:
        client = ipaddress.ip_address(client_ip)
        for allowed in allowed_ips:
            if "/" in allowed:
                network = ipaddress.ip_network(allowed, strict=False)
                if client in network:
                    return True
            else:
                if client == ipaddress.ip_address(allowed):
                    return True
        return False
    except ValueError:
        return False


# ============ API Key 认证依赖 ============


api_key_id_header = APIKeyHeader(
    name="X-API-Key-ID",
    scheme_name="ApiKeyId",
    auto_error=False,
)
api_key_secret_header = APIKeyHeader(
    name="X-API-Key-Secret",
    scheme_name="ApiKeySecret",
    auto_error=False,
)


async def verify_api_key(
    request: Request,
    key_id: Optional[str] = Depends(api_key_id_header),
    key_secret: Optional[str] = Depends(api_key_secret_header),
) -> tuple[APIClient, APIKey]:
    """验证 API Key，返回 (client, api_key)"""
    if not key_id or not key_secret:
        raise HTTPException(
            status_code=401,
            detail="Missing API credentials. Provide X-API-Key-ID and X-API-Key-Secret headers."
        )

    async with AsyncSessionLocal() as db:
        # 查找 key
        result = await db.execute(
            select(APIKey).where(APIKey.key_id == key_id)
        )
        api_key: Optional[APIKey] = result.scalar_one_or_none()

        if not api_key:
            logger.warning(f"API key not found: {key_id}")
            raise HTTPException(status_code=401, detail="Invalid API key")

        if not api_key.is_active:
            logger.warning(f"API key inactive: {key_id}")
            raise HTTPException(status_code=401, detail="API key is inactive")

        if api_key.expires_at and api_key.expires_at < datetime.now():
            logger.warning(f"API key expired: {key_id}")
            raise HTTPException(status_code=401, detail="API key has expired")

        # 验证 secret
        if not verify_secret(key_secret, api_key.key_secret_hash):
            logger.warning(f"API key secret mismatch: {key_id}")
            raise HTTPException(status_code=401, detail="Invalid API key")

        # 检查 IP 白名单
        client_ip = request.client.host if request.client else "unknown"
        if not check_ip_whitelist(client_ip, api_key.allowed_ips):
            logger.warning(f"API key IP not in whitelist: {key_id}, IP: {client_ip}")
            raise HTTPException(status_code=403, detail="IP address not allowed")

        # 查找 client
        result = await db.execute(
            select(APIClient).where(APIClient.id == api_key.client_id)
        )
        client: Optional[APIClient] = result.scalar_one_or_none()

        if not client:
            raise HTTPException(status_code=401, detail="Client not found")

        if not client.is_active:
            logger.warning(f"API client inactive: {client.tenant_id}")
            raise HTTPException(status_code=403, detail="Client account is inactive")

        # 更新调用统计
        api_key.total_calls += 1
        from datetime import datetime as dt
        api_key.last_called_at = dt.utcnow()
        await db.commit()

        # 设置 context
        tenant_ctx = TenantContext(
            tenant_id=client.tenant_id,
            schema_name=client.schema_name,
            client_id=client.id,
            plan=client.plan,
            query_quota_monthly=client.query_quota_monthly,
            rate_limit_rpm=client.rate_limit_rpm,
            rate_limit_rpd=client.rate_limit_rpd,
        )
        _current_tenant.set(tenant_ctx)
        _current_api_key.set(api_key)

        return client, api_key


def require_scope(*required_scopes: str):
    """Scope 权限检查装饰器工厂"""
    async def scope_checker(
        client_and_key: tuple[APIClient, APIKey] = Depends(verify_api_key),
    ):
        client, api_key = client_and_key
        key_scopes = set(api_key.scopes or [])
        for scope in required_scopes:
            if scope not in key_scopes:
                raise HTTPException(
                    status_code=403,
                    detail=f"Missing required scope: {scope}. Available: {list(key_scopes)}"
                )
        return client_and_key
    return scope_checker


# ============ Tenant 中间件 ============


class TenantMiddleware(BaseHTTPMiddleware):
    """Tenant 路由中间件

    在每个请求开始时设置 PostgreSQL search_path，
    使得后续 SQL 自动路由到正确的 tenant schema。
    """

    # 需要认证的 API 路径（对外 API）
    PROTECTED_PATHS = {"/api/v1/query", "/api/v1/usage"}

    # 平台管理路径（内部使用 JWT）
    ADMIN_PATHS = {"/api/v1/platform"}

    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # 对于受保护路径，由依赖注入处理认证
        # 中间件只做日志记录
        request_id = (
            getattr(request.state, "request_id", None)
            or request.headers.get("X-Request-ID")
            or secrets.token_hex(8)
        )
        request.state.request_id = request_id

        logger.debug(
            f"API Request: {request.method} {path} [req_id={request_id}]"
        )

        response: Response = await call_next(request)

        # 添加响应头
        response.headers["X-Request-ID"] = request_id

        # 清理 context
        _current_tenant.set(None)
        _current_api_key.set(None)

        return response


# ============ 配额检查 ============


async def check_quota(
    db: AsyncSession,
    client: APIClient,
    scope_type: str,
) -> bool:
    """检查月度配额是否超限"""
    from datetime import datetime
    current_month = datetime.now().strftime("%Y-%m")

    # 重置月度计数
    if client.current_month != current_month:
        client.current_month = current_month
        client.query_usage = 0
        await db.commit()

    if scope_type != "query":
        raise ValueError(f"不支持的 API 配额类型: {scope_type}")
    if client.query_quota_monthly == -1:
        return True  # 无限制
    return client.query_usage < client.query_quota_monthly


async def increment_usage(
    db: AsyncSession,
    client: APIClient,
    scope_type: str,
    rows: int = 0,
):
    """增加用量计数"""
    from datetime import datetime
    current_month = datetime.now().strftime("%Y-%m")

    if client.current_month != current_month:
        client.current_month = current_month
        client.query_usage = 0
    if scope_type != "query":
        raise ValueError(f"不支持的 API 用量类型: {scope_type}")
    client.query_usage += 1

    await db.commit()


from datetime import datetime
