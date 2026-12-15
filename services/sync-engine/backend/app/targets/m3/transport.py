"""M3 target connection and HTTP transport helpers.

The data-sync service keeps all M3 protocol transport concerns in the target
adapter.  API handlers may provide a resolver when they need to be patched in
tests, but they do not own authentication or HTTP response parsing.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from ..http import http_endpoint_candidates
from ..secrets import normalize_runtime_auth_config

# 单条 MQL 的默认超时/重试口径（2026-10-21 结构发布真机：远端 M3 偶发连接重置，
# 一条失败就会让整步 failed；结构发布传入 attempts>1 做有限重试）。
M3_REQUEST_TIMEOUT_SECONDS = 30.0
M3_REQUEST_RETRY_BASE_DELAY_SECONDS = 1.0
M3_REQUEST_RETRY_MAX_DELAY_SECONDS = 8.0
# 传输层失败的文案标记（`_transport_error_message` 产出）——只对这类错误重试；
# M3 明确返回的业务错误（MQL/权限/结构不存在）绝不重试。
M3_TRANSPORT_ERROR_MARKERS = (
    "无法连接 M3",
    "M3 请求超时",
    "M3 网络请求失败",
    "M3 返回非 JSON",
)


def is_m3_transport_error(exc: BaseException) -> bool:
    """是否是「连接/传输」类失败（可重试）；业务错误返回 False。"""

    if isinstance(exc, httpx.HTTPError):
        return True
    message = str(exc or "")
    return any(marker in message for marker in M3_TRANSPORT_ERROR_MARKERS)


def _transport_error_message(endpoint: str, exc: BaseException) -> str:
    """Expose actionable transport failures without leaking request details."""

    label = str(endpoint or "M3/ONN 目标").strip() or "M3/ONN 目标"
    if isinstance(exc, httpx.TimeoutException):
        return f"{label}: M3 请求超时（请检查目标服务是否可达）"
    if isinstance(exc, httpx.ConnectError):
        return f"{label}: 无法连接 M3 服务（请检查地址、端口和网络）"
    if isinstance(exc, httpx.NetworkError):
        return f"{label}: M3 网络请求失败（{type(exc).__name__}）"
    return f"{label}: M3 请求失败（{type(exc).__name__}: {str(exc) or '无错误详情'}）"


def build_m3_auth_candidates(
    auth_config: dict[str, Any],
    config: dict[str, Any],
) -> list[str]:
    """Build the ordered Basic auth candidates accepted by M3/ONN."""

    merged = {
        **normalize_runtime_auth_config(config or {}),
        **normalize_runtime_auth_config(auth_config or {}),
    }
    username = str(merged.get("username") or merged.get("user") or "").strip()
    password = str(merged.get("password") or merged.get("pwd") or "").strip()
    token = str(merged.get("authorization") or merged.get("auth_header") or "").strip()
    if token:
        return [token if token.lower().startswith("basic ") else f"Basic {token}"]
    if not username:
        return []
    company = str(merged.get("company") or "").strip()
    companies: list[str] = []
    if company:
        companies.append(company)
    if "wecise" not in companies:
        companies.append("wecise")
    return [
        "Basic "
        + base64.b64encode(f"{item}.{username}:{password}".encode("utf-8")).decode("utf-8")
        for item in companies
    ]


async def m3_request(
    endpoint: str,
    auth_header: str,
    mql: str,
    client: httpx.AsyncClient | None = None,
    *,
    attempts: int = 1,
    retry_delay: float = M3_REQUEST_RETRY_BASE_DELAY_SECONDS,
    retry_stats: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Execute MQL and require the standard successful M3 response.

    ``attempts`` > 1 时对**传输层错误**（连接重置/超时等，``httpx.HTTPError``）做指数退避重试；
    M3 明确返回的业务错误（MQL 语法、already exists 等）不重试。
    调用方传入共享 ``client`` 可复用 keep-alive 连接（结构发布逐条建类时省掉每条 TLS 握手）。
    """

    url = f"{endpoint.rstrip('/')}/mxobject/mql"
    max_attempts = max(1, int(attempts))
    response: httpx.Response | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            if client is None:
                async with httpx.AsyncClient(
                    timeout=M3_REQUEST_TIMEOUT_SECONDS, verify=False
                ) as owned_client:
                    response = await owned_client.post(
                        url,
                        headers={"Authorization": auth_header},
                        data={"mql": mql, "meta": "true"},
                    )
            else:
                response = await client.post(
                    url,
                    headers={"Authorization": auth_header},
                    data={"mql": mql, "meta": "true"},
                )
            break
        except httpx.HTTPError as exc:
            if attempt >= max_attempts:
                raise RuntimeError(_transport_error_message(endpoint, exc)) from exc
            if retry_stats is not None:
                retry_stats["retries"] = int(retry_stats.get("retries") or 0) + 1
            await asyncio.sleep(
                min(retry_delay * (2 ** (attempt - 1)), M3_REQUEST_RETRY_MAX_DELAY_SECONDS)
            )
    assert response is not None
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"M3 返回非 JSON: HTTP {response.status_code} {response.text[:200]}；MQL: {mql[:500]}"
        ) from exc
    if response.status_code != 200 or data.get("status") != "ok":
        raise RuntimeError(
            f"M3 MQL 执行失败: HTTP {response.status_code} {data}；MQL: {mql[:500]}"
        )
    return data


async def resolve_m3_target(
    endpoint: str,
    auth_config: dict[str, Any],
    config: dict[str, Any],
) -> tuple[bool, str, str | None, str | None]:
    """Probe an M3/ONN target and return its usable endpoint and auth header."""

    endpoint_candidates = http_endpoint_candidates(endpoint)
    if not endpoint_candidates:
        if str(endpoint or "").strip():
            return (
                False,
                "M3/ONN 服务地址格式不正确，请填写 http(s)://host:port 或 host:port",
                None,
                None,
            )
        return False, "M3/ONN 服务地址不能为空", None, None

    timeout = httpx.Timeout(connect=5.0, read=15.0, write=15.0, pool=5.0)
    async with httpx.AsyncClient(timeout=timeout, verify=False) as client:
        last_error = ""
        for candidate_endpoint in endpoint_candidates:
            url = f"{candidate_endpoint.rstrip('/')}/mxobject/schema/class/list?id=%2F"
            for auth_header in build_m3_auth_candidates(auth_config, config):
                try:
                    response = await client.get(url, headers={"Authorization": auth_header})
                    try:
                        data = response.json()
                    except ValueError:
                        text = response.text[:160]
                        if "<html" in text.lower() or "<!doctype html" in text.lower():
                            last_error = (
                                f"{candidate_endpoint}: M3 返回 HTML 页面，不是 M3 JSON API；"
                                f"请确认填写的是 M3/ONN API 根地址。HTTP {response.status_code} {text}"
                            )
                        else:
                            last_error = (
                                f"{candidate_endpoint}: M3 返回非 JSON: "
                                f"HTTP {response.status_code} {text}"
                            )
                        continue
                    if response.status_code == 200 and data.get("status") == "ok":
                        return True, "M3 连接成功", auth_header, candidate_endpoint.rstrip("/")
                    last_error = (
                        f"{candidate_endpoint}: HTTP {response.status_code}: "
                        f"{response.text[:160]}"
                    )
                except httpx.HTTPError as exc:
                    last_error = _transport_error_message(candidate_endpoint, exc)
    return False, last_error or "M3 认证信息不足", None, None


async def get_m3_json(
    target: dict[str, Any],
    path: str,
    params: dict[str, Any] | None = None,
    *,
    resolver: Callable[[str, dict[str, Any], dict[str, Any]], Awaitable[tuple[bool, str, str | None, str | None]]] = resolve_m3_target,
) -> dict[str, Any]:
    """GET a JSON M3 API resource after resolving the target connection."""

    ok, message, auth_header, endpoint = await resolver(
        target.get("endpoint") or "",
        target.get("auth_config") or {},
        target.get("config") or {},
    )
    if not ok or not auth_header or not endpoint:
        raise RuntimeError(message)
    async with httpx.AsyncClient(timeout=20.0, verify=False) as client:
        response = await client.get(
            f"{endpoint}{path}",
            headers={"Authorization": auth_header},
            params=params or {},
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"M3 返回非 JSON: HTTP {response.status_code} {response.text[:160]}"
        ) from exc
    if response.status_code != 200 or data.get("status") not in {None, "ok"}:
        raise RuntimeError(f"M3 查询失败: HTTP {response.status_code} {data}")
    return data


__all__ = [
    "build_m3_auth_candidates",
    "get_m3_json",
    "m3_request",
    "resolve_m3_target",
]
