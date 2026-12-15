"""Small declarative HTTP execution runtime shared by API providers."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional
from urllib.parse import urljoin

import httpx

from .security import OutboundSecurityPolicy


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_seconds: float = 0.25
    retry_statuses: frozenset[int] = frozenset({429, 500, 502, 503, 504})
    retry_business_codes: frozenset[int] = frozenset({51, 90000, 90001})


@dataclass(frozen=True)
class HttpRequestDefinition:
    method: str
    path: str
    headers: Mapping[str, Any] = field(default_factory=dict)
    query: Mapping[str, Any] = field(default_factory=dict)
    json_body: Any = None
    form_body: Any = None
    # ``None`` means the caller wants the raw JSON payload rather than a list
    # extracted for a datasource read.  Existing datasource reads continue to
    # use a string or tuple path and therefore retain their list contract.
    record_path: str | tuple[str, ...] | None = ""


@dataclass(frozen=True)
class HttpResult:
    records: list[Any]
    payload: Any
    status_code: int


class HttpRuntimeError(RuntimeError):
    pass


class HttpResponseTooLarge(HttpRuntimeError):
    """The decoded response exceeded the configured byte budget."""


class HttpBusinessError(HttpRuntimeError):
    pass


_EXACT_TEMPLATE = re.compile(r"^\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}$")


def _lookup(variables: Mapping[str, Any], path: str) -> Any:
    current: Any = variables
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            raise KeyError(f"template variable is missing: {path}")
        current = current[part]
    return current


def _render(value: Any, variables: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        match = _EXACT_TEMPLATE.match(value)
        if match:
            return _lookup(variables, match.group(1))
        return value
    if isinstance(value, Mapping):
        return {key: _render(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_render(item, variables) for item in value]
    return value


def _extract_deep(nodes: list[Any], parts: list[str]) -> list[Any] | None:
    """Walk a dot path over a list of candidate nodes, supporting ``[*]`` flatten.

    ``[*]`` expands every list-valued node into its elements so a nested
    collection such as ``data.sections[*].items`` resolves to the concatenation
    of every section's items.  Returns ``None`` when any step fails.
    """

    if not parts:
        return nodes
    part = parts[0]
    rest = parts[1:]
    if part == "[*]":
        expanded: list[Any] = []
        for node in nodes:
            if not isinstance(node, list):
                return None
            expanded.extend(node)
        return _extract_deep(expanded, rest)
    children: list[Any] = []
    for node in nodes:
        if not isinstance(node, Mapping) or part not in node:
            return None
        children.append(node[part])
    return _extract_deep(children, rest)


def _split_path(candidate: str) -> list[str]:
    """Split a dot path into tokens, keeping ``[*]`` as its own token."""
    import re

    return [p for p in re.split(r"(\[\*\])|\.", str(candidate or "")) if p]


def _extract(payload: Any, path: str | tuple[str, ...], *, expected_type: type | None = None) -> Any:
    paths = path if isinstance(path, tuple) else (path,)
    for candidate in paths:
        nodes = _extract_deep([payload], _split_path(candidate))
        if nodes is None:
            continue
        # A ``[*]`` walk may leave one nested list per remaining node; flatten
        # one level so record paths and plain scalar paths share one result shape.
        result: list[Any] = []
        for node in nodes:
            if isinstance(node, list):
                result.extend(node)
            else:
                result.append(node)
        if expected_type is None or isinstance(result, expected_type):
            return result
    raise HttpRuntimeError(f"response path not found: {' or '.join(paths)}")


def _business_error_code(payload: Any) -> Optional[int]:
    if not isinstance(payload, Mapping):
        return None
    raw_code = payload.get("error_code")
    nested = payload.get("data")
    if raw_code is None and isinstance(nested, Mapping):
        raw_code = nested.get("error_code")
    try:
        return int(raw_code) if raw_code is not None else None
    except (TypeError, ValueError):
        return None


def _http_error_message(status_code: int, payload: Any = None) -> str:
    """Return an actionable, credential-safe message for HTTP failures."""

    if status_code == 401:
        return "HTTP 401：目标系统认证失败，请检查 API Key、Token 或用户名密码"
    if status_code == 403:
        return "HTTP 403：目标系统拒绝访问，请检查 API 用户角色和对象权限"
    if status_code == 404:
        return "HTTP 404：目标接口或资源不存在，请检查请求路径"
    if isinstance(payload, Mapping):
        detail = payload.get("message") or payload.get("detail") or payload.get("error")
        if detail:
            return f"HTTP {status_code}：{detail}"
    return f"HTTP {status_code}：目标系统未返回错误详情"


class DeclarativeHttpRuntime:
    def __init__(
        self,
        *,
        base_url: str,
        headers: Optional[Mapping[str, str]] = None,
        security: OutboundSecurityPolicy,
        retry_policy: RetryPolicy = RetryPolicy(),
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout_seconds: float = 30,
        max_response_bytes: int = 10 * 1024 * 1024,
    ) -> None:
        self.base_url = str(base_url).rstrip("/") + "/"
        self.headers = dict(headers or {})
        self.security = security
        self.retry_policy = retry_policy
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self._secret_values = [str(value) for value in self.headers.values() if value]
        self.security.validate_url(self.base_url)

    def _redact(self, value: Any) -> str:
        text = str(value)
        for secret in sorted(self._secret_values, key=len, reverse=True):
            text = text.replace(secret, "***")
        return text

    async def request(
        self,
        definition: HttpRequestDefinition,
        *,
        variables: Optional[Mapping[str, Any]] = None,
    ) -> HttpResult:
        values = dict(variables or {})
        url = urljoin(self.base_url, str(_render(definition.path, values)).lstrip("/"))
        outbound = self.security.prepare_request(url)
        rendered_headers = {
            str(key): item
            for key, item in {
                **self.headers,
                **_render(definition.headers, values),
            }.items()
            if str(key).lower() != "host"
        }
        headers = {
            **rendered_headers,
            "Host": outbound.host_header,
        }
        query = _render(definition.query, values)
        body = _render(definition.json_body, values)
        form_body = _render(definition.form_body, values)

        for attempt in range(1, max(1, self.retry_policy.max_attempts) + 1):
            try:
                async with httpx.AsyncClient(
                    transport=self.transport,
                    timeout=self.timeout_seconds,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    async with client.stream(
                        definition.method.upper(), outbound.url, headers=headers, params=query,
                        json=body if form_body is None else None, data=form_body,
                        extensions={"sni_hostname": outbound.sni_hostname},
                    ) as upstream:
                        if upstream.is_redirect:
                            raise HttpRuntimeError("cross-request redirects are disabled")
                        body_bytes = bytearray()
                        async for chunk in upstream.aiter_bytes(chunk_size=64 * 1024):
                            if len(body_bytes) + len(chunk) > self.max_response_bytes:
                                raise HttpResponseTooLarge("HTTP response exceeds configured size limit")
                            body_bytes.extend(chunk)
                        response = httpx.Response(upstream.status_code, content=bytes(body_bytes),
                                                  request=upstream.request)
                if response.is_redirect:
                    raise HttpRuntimeError("cross-request redirects are disabled")
                payload = None
                try:
                    payload = response.json()
                except (json.JSONDecodeError, ValueError) as exc:
                    if response.is_error:
                        retryable = response.status_code in self.retry_policy.retry_statuses
                        if retryable and attempt < self.retry_policy.max_attempts:
                            await asyncio.sleep(self.retry_policy.base_delay_seconds * (2 ** (attempt - 1)))
                            continue
                        raise HttpRuntimeError(_http_error_message(response.status_code)) from exc
                    raise HttpRuntimeError("HTTP response is not valid JSON") from exc
                code = _business_error_code(payload)
                retryable = response.status_code in self.retry_policy.retry_statuses or code in self.retry_policy.retry_business_codes
                if retryable and attempt < self.retry_policy.max_attempts:
                    await asyncio.sleep(self.retry_policy.base_delay_seconds * (2 ** (attempt - 1)))
                    continue
                if response.is_error:
                    raise HttpRuntimeError(self._redact(_http_error_message(response.status_code, payload)))
                if isinstance(payload, Mapping) and payload.get("success") is False:
                    raise HttpBusinessError(self._redact(payload.get("message") or payload))
                if definition.record_path is None:
                    return HttpResult(records=[], payload=payload, status_code=response.status_code)
                # 记录路径缺失不是空表证据：成功外壳可能来自缺视图/权限/请求参数。
                # 真正零行必须由配置路径上的显式空数组表示。
                records = _extract(payload, definition.record_path, expected_type=list)
                if records is None:
                    records = []
                if not isinstance(records, list):
                    raise HttpRuntimeError("configured record path did not resolve to a list")
                return HttpResult(records=records, payload=payload, status_code=response.status_code)
            except httpx.HTTPError as exc:
                if attempt < self.retry_policy.max_attempts:
                    await asyncio.sleep(self.retry_policy.base_delay_seconds * (2 ** (attempt - 1)))
                    continue
                raise HttpRuntimeError(self._redact(exc)) from exc
        raise HttpRuntimeError("HTTP request exhausted retries")
