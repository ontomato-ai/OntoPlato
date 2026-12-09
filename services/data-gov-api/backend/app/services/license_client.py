"""产品授权适配服务客户端"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.config import settings


TRANSIENT_LICENSE_CODES = frozenset({
    "LICENSE_ADAPTER_DISABLED",
    "LICENSE_ADAPTER_HTTP_ERROR",
    "LICENSE_ADAPTER_INVALID_RESPONSE",
    "LICENSE_ADAPTER_UNAVAILABLE",
    "LICENSE_MACHINE_CODE_FAILED",
    "LICENSE_STATUS_UNAVAILABLE",
    "LICENSE_STATUS_UNCERTAIN",
    "SDK_UNAVAILABLE",
})


@dataclass
class LicenseClientResult:
    ok: bool
    code: str
    message: str
    data: dict[str, Any] | None = None

    @property
    def transient(self) -> bool:
        return str(self.code or "").strip().upper() in TRANSIENT_LICENSE_CODES


class LicenseClient:
    def __init__(self, base_url: str, timeout: float = 5.0, retries: int = 2) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = max(int(retries), 0)

    def _enabled(self) -> bool:
        return settings.LICENSE_PROVIDER_MODE == "embedded" or bool(settings.LICENSE_ADAPTER_URL) or bool(self.base_url)

    async def _request(self, method: str, path: str, json: dict[str, Any] | None = None) -> LicenseClientResult:
        if getattr(settings, "AUTHORIZATION_PROVIDER", "product") == "platform":
            # 融合部署：授权由平台（域成员与入口准入）负责，产品许可证不再参与判断。
            return LicenseClientResult(
                ok=True,
                code="PLATFORM_AUTHORIZED",
                message="授权由平台管理",
                data={"provider": "platform", "licensed": True},
            )
        if settings.LICENSE_PROVIDER_MODE == "embedded":
            try:
                from plugins.builtin.product_license.embedded import request
                payload = await request(path, json)
                return LicenseClientResult(ok=bool(payload.get("licensed", payload.get("success", False))),
                    code=str(payload.get("code", "OK")), message=str(payload.get("message", "")),
                    data=payload.get("data") or payload.get("raw") or payload)
            except Exception:
                # 故障不能降级成绕过授权，也不能静默重启远程 Java 进程。
                return LicenseClientResult(ok=False, code="SDK_UNAVAILABLE",
                    message="主服务内授权 SDK 暂不可用，请检查运行环境和授权状态")
        if not self._enabled():
            return LicenseClientResult(
                ok=False,
                code="LICENSE_ADAPTER_DISABLED",
                message="license adapter is disabled",
                data=None,
            )
        attempts = 1 + self.retries if method.upper() == "GET" else 1
        for attempt in range(attempts):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    request_path = path.replace("/api/license/", "/api/v1/license/", 1) if settings.LICENSE_PROVIDER_MODE == "host" else path
                    response = await client.request(method, f"{self.base_url}{request_path}", json=json)
                    response.raise_for_status()
                    payload = response.json()
                    if settings.LICENSE_PROVIDER_MODE == "host":
                        payload = payload.get("data") or {}
                return LicenseClientResult(
                    ok=bool(payload.get("licensed", payload.get("success", False))),
                    code=str(payload.get("code", "OK")),
                    message=str(payload.get("message", "")),
                    data=payload.get("data") or payload.get("raw") or payload,
                )
            except httpx.HTTPStatusError as exc:
                retryable = exc.response.status_code == 429 or exc.response.status_code >= 500
                if retryable and attempt + 1 < attempts:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                return LicenseClientResult(
                    ok=False,
                    code="LICENSE_ADAPTER_HTTP_ERROR",
                    message="授权服务返回异常，请检查产品授权服务后重试",
                    data={"status_code": exc.response.status_code, "error": str(exc)},
                )
            except httpx.HTTPError as exc:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                return LicenseClientResult(
                    ok=False,
                    code="LICENSE_ADAPTER_UNAVAILABLE",
                    message="授权服务不可用，请检查产品授权服务后重试",
                    data={"error": str(exc)},
                )
            except ValueError as exc:
                return LicenseClientResult(
                    ok=False,
                    code="LICENSE_ADAPTER_INVALID_RESPONSE",
                    message="授权服务响应格式异常，请检查产品授权服务后重试",
                    data={"error": str(exc)},
                )

        return LicenseClientResult(
            ok=False,
            code="LICENSE_ADAPTER_UNAVAILABLE",
            message="授权服务不可用，请检查产品授权服务后重试",
            data=None,
        )

    async def status(self) -> LicenseClientResult:
        return await self._request("GET", "/api/license/status")

    async def machine_code(self) -> LicenseClientResult:
        return await self._request("GET", "/api/license/machine-code")

    async def activate(
        self,
        lic: str,
    ) -> LicenseClientResult:
        return await self._request(
            "POST",
            "/api/license/activate",
            json={"lic": lic},
        )

    async def transfer(self) -> LicenseClientResult:
        return await self._request("POST", "/api/license/transfer")

    async def revoke(self) -> LicenseClientResult:
        return await self._request("POST", "/api/license/revoke")

    async def deployment_log(self) -> LicenseClientResult:
        return await self._request("GET", "/api/license/deployment-log")


license_client = LicenseClient(base_url=getattr(settings, "LICENSE_ADAPTER_URL", "") or "")
