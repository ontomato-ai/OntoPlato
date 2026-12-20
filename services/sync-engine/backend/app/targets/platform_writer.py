"""Client for the platform's explicit synchronization write channel.

The synchronization engine must not write target databases directly. These helpers send the four explicit
DataAdapter contracts (idempotent materialize, batch upsert, relation upsert, explicit-key delete) to the
data-engine write endpoints. Authentication is carried by the caller's service header; target/sandbox context is
also sent in the payload for the platform-side authorization bridge.
"""
from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping, Sequence

Sender = Callable[[str, bytes, Mapping[str, str], float], tuple[int, Any]]


class PlatformWriteError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _post_json(url: str, payload: Mapping[str, Any], headers: Mapping[str, str], timeout: float) -> tuple[int, Any]:
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=dict(headers), method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8") or "{}"
            return response.status, json.loads(raw)
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, {"success": False, "message": raw[:500]}
    except urllib.error.URLError as error:
        raise PlatformWriteError(f"platform write channel unreachable: {error.reason}") from error


class PlatformWriteClient:
    """Async facade over the data-engine explicit sync write endpoints."""

    def __init__(
        self,
        base_url: str,
        *,
        headers: Mapping[str, str] | None = None,
        service_token: str | None = None,
        sender: Sender | None = None,
        timeout: float = 120.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            **(dict(headers) if headers else {}),
        }
        if service_token:
            self._headers["X-Data-Sync-Write-Token"] = service_token
        self._sender = sender or _post_json
        self._timeout = float(timeout)

    async def _post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        status, data = await asyncio.to_thread(
            self._sender, f"{self._base_url}{path}", payload, self._headers, self._timeout
        )
        if status != 200 or not isinstance(data, dict) or data.get("success") is not True:
            message = data.get("message") if isinstance(data, dict) else None
            raise PlatformWriteError(message or f"platform write refused (HTTP {status})", status=status)
        return data

    async def materialize(
        self, *, class_names: Sequence[str], edge_types: Sequence[str], sandbox_id: str, domain_id: str
    ) -> dict[str, Any]:
        return await self._post(
            "/writeFunctionOperation/materializeSyncTarget",
            {"classNames": list(class_names), "edgeTypes": list(edge_types), "sandboxId": sandbox_id, "domainId": domain_id},
        )

    async def batch_upsert(
        self, *, class_name: str, objects: Sequence[Mapping[str, Any]], sandbox_id: str, domain_id: str
    ) -> int:
        payload = {"className": class_name, "objs": list(objects), "sandboxId": sandbox_id, "domainId": domain_id}
        return int((await self._post("/writeFunctionOperation/batchUpsert", payload)).get("count", 0))

    async def batch_delete(
        self, *, class_name: str, primary_keys: Sequence[str], sandbox_id: str, domain_id: str
    ) -> int:
        payload = {"className": class_name, "primaryKeys": list(primary_keys), "sandboxId": sandbox_id, "domainId": domain_id}
        return int((await self._post("/writeFunctionOperation/batchDelete", payload)).get("count", 0))

    async def upsert_relations(
        self, *, edges: Sequence[Mapping[str, Any]], sandbox_id: str, domain_id: str
    ) -> int:
        payload = {"edges": list(edges), "sandboxId": sandbox_id, "domainId": domain_id}
        return int((await self._post("/writeFunctionOperation/upsertRelations", payload)).get("count", 0))
