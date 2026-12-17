"""Small, governed MCP JSON-RPC client for Harness capability discovery.

This client is intentionally separate from the batch ``http_api`` source
runtime. It discovers/invokes AI-facing tools; it does not turn MCP resources
into a scheduled source reader.
"""
from __future__ import annotations

import itertools
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx

from .security import OutboundSecurityPolicy, resolve_host_addresses


class McpClient:
    def __init__(
        self,
        endpoint: str,
        *,
        allowed_hosts: set[str],
        headers: Mapping[str, str] | None = None,
        address_resolver: Any | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30,
    ) -> None:
        parsed = urlsplit(str(endpoint or ""))
        host = str(parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme.lower() != "https":
            raise ValueError("MCP endpoint requires HTTPS")
        if not host:
            raise ValueError("MCP endpoint host is required")
        self.endpoint = str(endpoint)
        self.headers = {str(key): str(value) for key, value in dict(headers or {}).items()}
        self.transport = transport
        self.timeout_seconds = float(timeout_seconds or 30)
        self._ids = itertools.count(1)
        self._session_id = ""
        self._security = OutboundSecurityPolicy(
            allowed_hosts={str(item).lower().rstrip(".") for item in allowed_hosts},
            address_resolver=address_resolver or resolve_host_addresses,
        )
        self._prepared = self._security.prepare_request(self.endpoint)

    async def _request(self, method: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        request_id = next(self._ids)
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": dict(params or {}),
        }
        headers = {
            **self.headers,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Host": self._prepared.host_header,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        async with httpx.AsyncClient(
            transport=self.transport,
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.post(
                self._prepared.url,
                headers=headers,
                json=payload,
                extensions={"sni_hostname": self._prepared.sni_hostname},
            )
        if response.is_redirect:
            raise ValueError("MCP endpoint redirects are not allowed")
        if response.status_code >= 400:
            raise ValueError(f"MCP request failed: HTTP {response.status_code}")
        if response.headers.get("mcp-session-id"):
            self._session_id = response.headers["mcp-session-id"]
        body = response.json()
        if not isinstance(body, Mapping):
            raise ValueError("MCP response must be a JSON object")
        if body.get("error"):
            raise ValueError(str(body["error"]))
        result = body.get("result")
        return dict(result) if isinstance(result, Mapping) else {"value": result}

    async def initialize(self) -> dict[str, Any]:
        return await self._request("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "data-gov-api-onboarding", "version": "1.0"},
        })

    async def list_tools(self) -> list[dict[str, Any]]:
        await self.initialize()
        result = await self._request("tools/list")
        tools = result.get("tools")
        return [dict(item) for item in tools if isinstance(item, Mapping)] if isinstance(tools, list) else []

    async def call_tool(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        await self.initialize()
        result = await self._request("tools/call", {
            "name": str(name),
            "arguments": dict(arguments or {}),
        })
        return result


__all__ = ["McpClient"]
