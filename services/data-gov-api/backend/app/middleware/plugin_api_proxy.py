"""Proxy API traffic claimed by remote plugin integration contracts."""
from __future__ import annotations

import json
import logging
from typing import Optional
from urllib.parse import urlparse, urlunparse

import httpx
from jose import JWTError, jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from app.config import settings
from plugins.contracts import match_api_proxy_claim
from plugins.remote_url import remote_localhost_candidates
from services.plugin_quality_feedback import observe_plugin_quality_response

logger = logging.getLogger(__name__)


class PluginApiProxyMiddleware(BaseHTTPMiddleware):
    """Routes host API prefixes to remote plugins according to manifest contracts."""

    async def dispatch(self, request: Request, call_next):
        plugins = self._remote_plugins()
        matched = match_api_proxy_claim(plugins, request.url.path, request.method)
        if not matched:
            return await call_next(request)

        plugin, claim, remote_path = matched
        body = await request.body()
        project_id = self._extract_project_id(request, body)
        platform_path = request.url.path.rstrip("/")
        binding_target = request.method == "POST" and platform_path == "/api/v1/application/targets/platform-auto"
        if request.method == "POST" and platform_path == "/api/v1/application/targets":
            try:
                target = json.loads(body)
            except (ValueError, TypeError):
                target = None
            if isinstance(target, dict) and str(target.get("target_type")).strip().lower() == "platform":
                if not settings.GEWU_NATIVE_PROJECT_ID or project_id != settings.GEWU_NATIVE_PROJECT_ID:
                    return JSONResponse(status_code=403, content={"message": "未开启原生目标"})
                binding_target = True
        platform_target = binding_target or platform_path == "/api/v1/application/targets/platform-datasource"
        if platform_target and (not project_id or request.query_params.getlist("project_id") != [str(project_id)]
                                or "projectId" in request.query_params):
            return JSONResponse(status_code=400, content={"success": False, "message": "请指定当前治理项目"})
        if settings.DATA_SYNC_INTERNAL_TOKEN or platform_target:
            user = await self._authenticated(request)
            if user is None:
                return JSONResponse(status_code=401, content={"code": 401, "success": False, "message": "请先登录再访问数据同步"})
            # Authenticated is not enough: the proxied sync-engine endpoints trust
            # this hop and filter only by the caller-supplied project_id. Verify the
            # project belongs to this reader before forwarding, using the same
            # project visibility rule as every first-party project-scoped API.
            if project_id is not None:
                from app.database import AsyncSessionLocal
                from app.exceptions import NotFoundException
                from app.services.authz.project_access import verify_project_access
                async with AsyncSessionLocal() as db:
                    try:
                        await verify_project_access(int(project_id), user, db)
                    except NotFoundException:
                        return JSONResponse(
                            status_code=404,
                            content={"code": 404, "success": False, "message": f"Project with id {project_id} not found"},
                        )
                    if binding_target:
                        from app.services.authz.authorization_service import AuthorizationService
                        from app.exceptions import ForbiddenException
                        try:
                            allowed = await AuthorizationService(db).has_permission(
                                user, "data_sync.manage", "project", int(project_id))
                        except ForbiddenException:
                            allowed = False
                        if not allowed:
                            return JSONResponse(status_code=403, content={"success": False, "message": "没有管理同步目标的权限"})
        request.scope['diagnostic_proxy_module'] = plugin.get('name')
        target_base = self._remote_api_base(plugin)
        if not target_base:
            return await call_next(request)

        for target_candidate in remote_localhost_candidates(target_base):
            proxied = await self._proxy(request, target_candidate, remote_path, plugin.get("name"), project_id, body)
            if proxied is not None:
                return proxied
        return JSONResponse(
            status_code=502,
            content={
                "code": 502,
                "success": False,
                "message": f"插件服务不可用：{claim.plugin_name}",
            },
        )

    async def _authenticated(self, request: Request):
        """只允许持有效登录令牌的读者触发插件代理；密钥不下发到浏览器。

        Returns the authenticated User on success, otherwise None. The caller
        additionally checks project visibility before proxying a project-scoped
        request.
        """
        header = str(request.headers.get("authorization") or "")
        if not header.lower().startswith("bearer "):
            return None
        token = header[7:].strip()
        if not token:
            return None
        try:
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            user_id = int(payload.get("sub"))
            token_version = int(payload.get("token_version", 1))
        except (JWTError, ValueError, TypeError):
            return None
        from app.database import AsyncSessionLocal
        from app.models import User
        from sqlalchemy import select
        async with AsyncSessionLocal() as db:
            user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None or not user.is_active or user.status != "active":
            return None
        if int(getattr(user, "token_version", 1) or 1) != token_version:
            return None
        return user

    def _remote_plugins(self) -> list[dict]:
        try:
            from plugins.remote_service import remote_plugin_service
        except Exception:
            return []
        return remote_plugin_service.list_plugins()

    def _remote_api_base(self, plugin: dict) -> Optional[str]:
        remote = plugin.get("remote") if isinstance(plugin.get("remote"), dict) else {}
        api_base = remote.get("api_base_url") or remote.get("base_url")
        return str(api_base).rstrip("/") if api_base else None

    def _extract_project_id(self, request: Request, body: bytes | None = None) -> Optional[int]:
        raw = request.query_params.get("project_id") or request.query_params.get("projectId")
        if raw is None:
            parts = [part for part in request.url.path.split("/") if part]
            if "projects" in parts:
                idx = parts.index("projects")
                raw = parts[idx + 1] if idx + 1 < len(parts) else None
        if raw is None and body:
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = None
            if isinstance(payload, dict):
                raw = payload.get("project_id") or payload.get("projectId")
        try:
            return int(raw) if raw is not None else None
        except (TypeError, ValueError):
            return None

    def _runtime_context_mode(self, request: Request) -> str:
        """Only execution requests may ask the host for materialized runtime data."""
        method = str(getattr(request, "method", "") or "").upper()
        path = str(getattr(getattr(request, "url", None), "path", "") or "").rstrip("/")
        release_execution = (
            "/application/releases/" in path
            and (path.endswith("/run") or path.endswith("/retry"))
        )
        direct_execution = path.endswith((
            "/application/onn-sync-runs",
            "/application/onn-sync-runs/preflight",
            "/application/manual-export/generate",
            "/application/ontology-sync/jsonrule/run",
        ))
        if method == "POST" and (release_execution or direct_execution):
            return "execution"
        return "preview"

    def _proxy_timeout_seconds(self, request: Request) -> float:
        # SQL 导出是流式大文件下载，可能跑几分钟到几十分钟；不能用普通 GET 的 60s。
        if self._is_sql_export_request(request):
            return 3600.0
        return 330.0 if self._runtime_context_mode(request) == "execution" else 60.0

    @staticmethod
    def _is_sql_export_request(request: Request) -> bool:
        path = str(getattr(getattr(request, "url", None), "path", "") or "").rstrip("/")
        return (
            str(getattr(request, "method", "") or "").upper() == "GET"
            and path.endswith("/export-sql")
        )

    async def _proxy(
        self,
        request: Request,
        target_base: str,
        remote_path: str,
        plugin_name: str | None,
        project_id: Optional[int],
        body: bytes | None,
    ) -> Optional[Response]:
        url = f"{target_base.rstrip('/')}{remote_path}"
        headers = {
            key: value
            for key, value in request.headers.items()
            if key.lower() not in {"host", "content-length"}
        }
        # 主服务已经校验过身份；同步引擎在独立形态下只接受内部令牌或独立访问密钥，
        # 浏览器拿不到内部令牌，因此由这一跳代持，避免把密钥下发到前端。
        if settings.DATA_SYNC_INTERNAL_TOKEN:
            headers["x-data-sync-token"] = settings.DATA_SYNC_INTERNAL_TOKEN
        if project_id and plugin_name:
            headers["x-plugin-runtime-context-url"] = self._runtime_context_url(
                request,
                target_base=target_base,
                plugin_name=plugin_name,
                project_id=project_id,
            )
            headers["x-plugin-runtime-context-contract"] = "PluginRuntimeContextV2"
            headers["x-plugin-runtime-project-id"] = str(project_id)
        # 把主后端这一跳的 request_id 透给数据同步服务，两侧日志才能按同一个号对上。
        request_id = str(getattr(request.state, "request_id", "") or "").strip()
        if request_id:
            headers["x-request-id"] = request_id
        if self._is_sql_export_request(request):
            return await self._proxy_download(
                url=url,
                request=request,
                headers=headers,
                timeout_seconds=self._proxy_timeout_seconds(request),
            )
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._proxy_timeout_seconds(request), connect=10.0),
                follow_redirects=False,
            ) as client:
                upstream = await client.request(
                    request.method,
                    url,
                    params=request.query_params,
                    content=body or None,
                    headers=headers,
                )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return None
        except httpx.TimeoutException:
            execution = self._runtime_context_mode(request) == "execution"
            message = (
                "数据同步插件执行超时，未自动重放请求以避免重复提交；请先查看同步历史确认实际状态。"
                if execution
                else "数据同步插件请求超时，请稍后重试。"
            )
            return self._proxy_error_response(
                status_code=504,
                error_code="plugin_execution_timeout" if execution else "plugin_request_timeout",
                message=message,
                plugin_name=plugin_name,
                retryable=not execution,
            )
        except httpx.RequestError:
            return self._proxy_error_response(
                status_code=502,
                error_code="plugin_response_interrupted",
                message="数据同步插件连接在响应完成前中断，未自动重放请求以避免重复提交；请查看同步历史确认实际状态。",
                plugin_name=plugin_name,
                retryable=False,
            )

        excluded_headers = {"content-encoding", "transfer-encoding", "connection", "content-length"}
        response_headers = {
            key: value
            for key, value in upstream.headers.items()
            if key.lower() not in excluded_headers
        }
        try:
            await observe_plugin_quality_response(
                plugin_name=plugin_name,
                project_id=project_id,
                remote_path=remote_path,
                method=request.method,
                status_code=upstream.status_code,
                content=upstream.content,
            )
        except Exception:
            logger.exception(
                "failed to persist plugin quality response: plugin=%s project=%s path=%s",
                plugin_name,
                project_id,
                remote_path,
            )
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers=response_headers,
            media_type=upstream.headers.get("content-type"),
        )

    async def _proxy_download(
        self,
        *,
        url: str,
        request: Request,
        headers: dict[str, str],
        timeout_seconds: float,
    ) -> Optional[Response]:
        """流式转发 SQL 下载，不把整个文件读进主服务内存。"""

        client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds, connect=10.0),
            follow_redirects=False,
        )
        try:
            upstream_request = client.build_request(
                request.method,
                url,
                params=request.query_params,
                headers=headers,
            )
            upstream = await client.send(upstream_request, stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            await client.aclose()
            return None
        except httpx.TimeoutException:
            await client.aclose()
            return self._proxy_error_response(
                status_code=504,
                error_code="plugin_download_timeout",
                message="数据同步 SQL 导出连接超时，请稍后重试。",
                plugin_name=None,
                retryable=True,
            )
        except httpx.RequestError:
            await client.aclose()
            return None

        excluded_headers = {"transfer-encoding", "connection"}
        response_headers = {
            key: value
            for key, value in upstream.headers.items()
            if key.lower() not in excluded_headers
        }

        async def stream_body():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        if upstream.status_code >= 400:
            content = await upstream.aread()
            await upstream.aclose()
            await client.aclose()
            return Response(
                content=content,
                status_code=upstream.status_code,
                headers=response_headers,
                media_type=upstream.headers.get("content-type"),
            )
        return StreamingResponse(
            stream_body(),
            status_code=upstream.status_code,
            headers=response_headers,
            media_type=upstream.headers.get("content-type"),
        )

    def _proxy_error_response(
        self,
        *,
        status_code: int,
        error_code: str,
        message: str,
        plugin_name: str | None,
        retryable: bool,
    ) -> JSONResponse:
        detail = {
            "code": error_code,
            "stage": "plugin_proxy",
            "message": message,
            "plugin": plugin_name,
            "retryable": retryable,
        }
        return JSONResponse(
            status_code=status_code,
            content={
                "code": status_code,
                "success": False,
                "message": message,
                "detail": detail,
            },
        )

    def _runtime_context_url(
        self,
        request: Request,
        *,
        target_base: str,
        plugin_name: str,
        project_id: int,
    ) -> str:
        """Build a runtime-context URL reachable from the selected remote plugin endpoint."""
        context_path = f"/plugins/runtime-context/{plugin_name}/projects/{project_id}"
        context_query = f"runtime_mode={self._runtime_context_mode(request)}"
        internal_base = str(getattr(settings, "PLUGIN_RUNTIME_CONTEXT_BASE_URL", "") or "").strip().rstrip("/")
        if internal_base:
            # 配置既允许服务根地址（http://backend:8080），也允许已经带 API 前缀
            # （http://127.0.0.1:18181/api/v1）。历史实现对后者会拼成
            # /api/v1/api/v1/...，导致数据同步概览里的 runtime context 上游 404。
            api_prefix = "" if internal_base.endswith("/api/v1") else "/api/v1"
            return f"{internal_base}{api_prefix}{context_path}?{context_query}"
        public_context_path = f"/api/v1{context_path}"
        context_url = str(request.url.replace(path=public_context_path, query=context_query))
        target = urlparse(str(target_base or ""))
        parsed = urlparse(context_url)
        if (
            target.hostname == "host.docker.internal"
            and parsed.hostname in {"localhost", "127.0.0.1"}
        ):
            netloc = parsed.netloc.replace(parsed.hostname, "host.docker.internal", 1)
            return urlunparse(parsed._replace(netloc=netloc))
        return context_url
