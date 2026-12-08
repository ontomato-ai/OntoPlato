"""MCP projection for one published ontology service catalog.

The class is intentionally transport-neutral.  FastAPI supplies the
authenticated consumer and a governed invocation callback; this class only
implements the MCP JSON-RPC resource/tool projection.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urlsplit


MCP_PROTOCOL_VERSION = "2025-06-18"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


class OntologyMcpServer:
    def __init__(
        self,
        *,
        package: Mapping[str, Any],
        catalog: Mapping[str, Any],
        invoke: Callable[[dict[str, Any]], Awaitable[Mapping[str, Any]] | Mapping[str, Any]] | None = None,
        consumer_key: str = "",
        environment_key: str = "default",
        granted_scopes: list[str] | None = None,
    ) -> None:
        self.package = dict(package or {})
        self.catalog = dict(catalog or {})
        self.invoke = invoke
        self.consumer_key = str(consumer_key or "")
        self.environment_key = str(environment_key or "default") or "default"
        self.granted_scopes = list(granted_scopes or [])

    @property
    def ontology(self) -> dict[str, Any]:
        value = self.catalog.get("ontology") or self.package.get("ontology") or {}
        return dict(value) if isinstance(value, Mapping) else {}

    def _services(self) -> list[dict[str, Any]]:
        # Data services (semantic package / MCP gateway) are already exposed as
        # MCP Resources; only callable Action/Function entries become Tools.
        return [
            dict(item)
            for item in self.catalog.get("services", [])
            if isinstance(item, Mapping)
            and bool(item.get("callable"))
            and str(item.get("kind") or "").strip().lower() in {"action", "function"}
        ]

    @staticmethod
    def _tool_name(service: Mapping[str, Any]) -> str:
        return f"ontology.{service.get('kind')}.{service.get('key')}"

    def _tool(self, service: Mapping[str, Any]) -> dict[str, Any]:
        contract = service.get("contract") if isinstance(service.get("contract"), Mapping) else {}
        schema = contract.get("input_schema") if isinstance(contract.get("input_schema"), Mapping) else {"type": "object"}
        kind = str(service.get("kind") or "")
        tool = {
            "name": self._tool_name(service),
            "description": str(service.get("description") or service.get("display_name") or service.get("key") or ""),
            "inputSchema": dict(schema),
        }
        if kind == "function":
            tool["annotations"] = {"readOnlyHint": True, "destructiveHint": False}
        else:
            tool["annotations"] = {"readOnlyHint": False, "destructiveHint": True}
        return tool

    def _find_tool(self, name: str) -> dict[str, Any] | None:
        return next((item for item in self._services() if self._tool_name(item) == name), None)

    def dispatch(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """Dispatch synchronous MCP methods (initialize/list/read)."""

        method = str(request.get("method") or "")
        request_id = request.get("id")
        params = request.get("params") if isinstance(request.get("params"), Mapping) else {}
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": request_id, "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"resources": {"read": True, "listChanged": False}, "tools": {"listChanged": False}},
                "serverInfo": {"name": "data-gov-ontology", "version": "1.0"},
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "resources/list":
            ontology = self.ontology
            namespace = str(ontology.get("namespace") or ontology.get("id") or "ontology")
            version = str(ontology.get("version") or ontology.get("version_id") or "published")
            return {"jsonrpc": "2.0", "id": request_id, "result": {"resources": [
                {"uri": f"ontology://{namespace}/{version}/package", "name": "本体版本包", "mimeType": "application/json"},
                {"uri": f"ontology://{namespace}/{version}/catalog", "name": "本体服务目录", "mimeType": "application/json"},
            ]}}
        if method == "resources/read":
            uri = str(params.get("uri") or "")
            parsed = urlsplit(uri)
            path_parts = [item for item in parsed.path.split("/") if item]
            resource_kind = path_parts[-1] if path_parts else ""
            ontology = self.ontology
            expected_namespace = str(ontology.get("namespace") or ontology.get("id") or "")
            expected_version = str(ontology.get("version") or ontology.get("version_id") or "")
            if (
                parsed.scheme != "ontology"
                or resource_kind not in {"package", "catalog"}
                or len(path_parts) != 2
                or path_parts[0] != expected_version
                or parsed.netloc != expected_namespace
            ):
                return self._error(request_id, -32602, "不支持的本体 Resource URI")
            value = self.package if resource_kind == "package" else self.catalog
            return {"jsonrpc": "2.0", "id": request_id, "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": _json(value)}]}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": [self._tool(item) for item in self._services()]}}
        if method == "tools/call":
            # Async transport calls this through ``dispatch_async``.
            return self._error(request_id, -32000, "tools/call 必须使用异步 MCP 处理")
        if method == "notifications/initialized":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        return self._error(request_id, -32601, f"未知 MCP 方法：{method}")

    async def dispatch_async(self, request: Mapping[str, Any]) -> dict[str, Any]:
        method = str(request.get("method") or "")
        if method != "tools/call":
            return self.dispatch(request)
        request_id = request.get("id")
        params = request.get("params") if isinstance(request.get("params"), Mapping) else {}
        name = str(params.get("name") or "")
        service = self._find_tool(name)
        if service is None:
            return self._error(request_id, -32602, "指定的本体服务不存在或当前不可调用")
        if self.invoke is None:
            return self._error(request_id, -32000, "本体服务执行器未配置")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), Mapping) else {}
        values = dict(arguments)
        inputs = values.get("inputs") if isinstance(values.get("inputs"), Mapping) else values
        payload = {
            "project_id": int(self.ontology.get("project_id") or 0),
            "ontology_id": int(self.ontology.get("id") or 0),
            "ontology_version_id": int(self.ontology.get("version_id") or 0),
            "capability_kind": str(service.get("kind") or ""),
            "capability_key": str(service.get("key") or ""),
            "inputs": dict(inputs),
            "confirmed": bool(values.get("confirmed") is True),
            "idempotency_key": values.get("idempotency_key"),
            "source_consumer_key": self.consumer_key,
            "environment_key": self.environment_key,
            "_granted_permission_codes": list(self.granted_scopes),
        }
        result = self.invoke(payload)
        if inspect.isawaitable(result):
            result = await result
        result = dict(result or {})
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "content": [{"type": "text", "text": _json(result)}],
            "isError": not bool(result.get("success", False)),
        }}

    @staticmethod
    def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


__all__ = ["MCP_PROTOCOL_VERSION", "OntologyMcpServer"]
