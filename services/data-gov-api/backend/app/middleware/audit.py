"""API 审计日志中间件 - 记录所有 API 调用"""
import time
import uuid
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.log_config import get_logger

logger = get_logger(__name__)


class AuditLogMiddleware(BaseHTTPMiddleware):
    """审计日志中间件

    在每个请求结束后记录 API 调用日志到 api_usage_logs 表。
    这是一个轻量级的中间件，不阻塞请求。
    """

    # 需要审计的路径（对外 API）
    AUDITED_PATHS = {"/api/v1/query"}

    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # 只审计 API 路径
        if not any(path.startswith(p) for p in self.AUDITED_PATHS):
            return await call_next(request)

        # 提取 tenant/key 信息（如果已设置）
        tenant_id = "anonymous"
        key_id = "anonymous"
        client_id = None

        try:
            from app.middleware.api_platform import get_current_tenant, get_current_api_key
            tenant = get_current_tenant()
            api_key = get_current_api_key()
            if tenant:
                tenant_id = tenant.tenant_id
            if api_key:
                key_id = api_key.key_id
                client_id = api_key.client_id
        except Exception:
            pass

        start_time = time.time()
        status_code = 500

        try:
            response: Response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception as e:
            status_code = 500
            raise
        finally:
            duration_ms = int((time.time() - start_time) * 1000)
            request_id = getattr(request.state, "request_id", uuid.uuid4().hex)

            # 异步记录审计日志
            self._log_async(
                client_id=client_id,
                tenant_id=tenant_id,
                key_id=key_id,
                method=request.method,
                path=path,
                query_params=str(request.query_params),
                status_code=status_code,
                response_time_ms=duration_ms,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                request_id=request_id,
            )

    def _log_async(self, **kwargs):
        """异步记录日志（使用线程池避免阻塞）"""
        import asyncio
        from app.database import AsyncSessionLocal

        async def _write():
            try:
                from app.models.api_platform import APIUsageLog
                async with AsyncSessionLocal() as db:
                    log = APIUsageLog(**kwargs)
                    db.add(log)
                    await db.commit()
            except Exception as e:
                logger.error(f"Failed to write audit log: {e}")

        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                import concurrent.futures
                executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
                loop.run_in_executor(executor, lambda: asyncio.run(_write()))
            else:
                asyncio.run(_write())
        except Exception as e:
            logger.error(f"Failed to async log: {e}")
