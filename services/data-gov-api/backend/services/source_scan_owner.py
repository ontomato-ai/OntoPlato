"""Signed internal routing to the process that owns a native source cursor.

Each backend worker lazily exposes the token-protected source router on one
private ephemeral port. No source rows or credentials are shared via Redis.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import time
from contextlib import nullcontext
from typing import Any, Mapping

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from app.config import settings

_owner: dict[str, Any] | None = None
_server = None
_server_task: asyncio.Task | None = None
_start_lock = asyncio.Lock()
_MAX_OWNER_LIFETIME = 86_400


def _signature(claims: Mapping[str, Any]) -> str:
    key = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").encode()
    if not key:
        raise HTTPException(status_code=503, detail={"code": "source_scan_owner_token_missing"})
    data = json.dumps(dict(claims), sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(key, b"source-scan-owner/v1\x00" + data, hashlib.sha256).hexdigest()


def validate_owner(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise HTTPException(status_code=409, detail={"code": "source_scan_owner_invalid", "restart_required": True})
    claims = {key: raw.get(key) for key in ("host", "port", "instance", "issued_at", "expires_at")}
    try:
        address = ipaddress.ip_address(str(claims["host"]))
        valid_address = address.is_private and not (address.is_loopback or address.is_link_local
                                                   or address.is_unspecified or address.is_multicast)
        now = time.time()
        valid_time = (float(claims["issued_at"]) <= now + 30 < float(claims["expires_at"])
                      and 0 < float(claims["expires_at"]) - float(claims["issued_at"]) <= _MAX_OWNER_LIFETIME)
        valid_port = 1024 <= int(claims["port"]) <= 65535
    except (ValueError, TypeError):
        valid_address = valid_time = valid_port = False
    if (not valid_address or not valid_time or not valid_port
            or not hmac.compare_digest(str(raw.get("signature") or ""), _signature(claims))):
        raise HTTPException(status_code=409, detail={"code": "source_scan_owner_invalid", "restart_required": True})
    return claims


async def ensure_owner(router) -> dict[str, Any]:
    global _owner, _server, _server_task
    async with _start_lock:
        if _owner is not None and _server_task is not None and not _server_task.done():
            # Renew the signed routing lease for newly created scans.
            now = int(time.time())
            claims = {**_owner, "issued_at": now, "expires_at": now + _MAX_OWNER_LIFETIME}
            return {**claims, "signature": _signature(claims)}
        import uvicorn
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        app.include_router(router, prefix="/api/v1/data-access")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("0.0.0.0", 0))
            host = socket.gethostbyname(socket.gethostname())
            address = ipaddress.ip_address(host)
            if not address.is_private or address.is_loopback or address.is_link_local:
                raise RuntimeError("来源扫描owner未解析到可达内网地址")
            port = listener.getsockname()[1]
            config = uvicorn.Config(app, host="0.0.0.0", port=port, lifespan="off",
                                    access_log=False, log_level="warning")
            server = uvicorn.Server(config)
            server.install_signal_handlers = lambda: None
            server.capture_signals = nullcontext
            task = asyncio.create_task(server.serve(sockets=[listener]))
            for _ in range(500):
                if server.started:
                    break
                if task.done():
                    await task
                    raise RuntimeError("来源扫描owner未启动")
                await asyncio.sleep(0.01)
            else:
                raise TimeoutError("来源扫描owner启动超时")
            now = int(time.time())
            _owner = {"host": host, "port": port, "instance": secrets.token_hex(16),
                      "issued_at": now, "expires_at": now + _MAX_OWNER_LIFETIME}
            _server, _server_task = server, task
            task.add_done_callback(lambda _task: listener.close())
            return {**_owner, "signature": _signature(_owner)}
        except BaseException:
            listener.close()
            if "server" in locals():
                server.should_exit = True
            if "task" in locals() and not task.done():
                task.cancel()
            raise


async def forward_to_owner(cursor: Mapping[str, Any] | None, *, datasource_id: int,
                           endpoint: str, body: Mapping[str, Any], streaming: bool = False):
    if not cursor or not cursor.get("owner"):
        return None
    owner = validate_owner(cursor["owner"])
    if (_owner is not None and _server_task is not None and not _server_task.done()
            and owner["instance"] == _owner["instance"]
            and owner["host"] == _owner["host"] and owner["port"] == _owner["port"]):
        return None
    # Endpoint is a server-owned constant, never a client URL/path.
    if endpoint not in {"stream", "close", "relation-contexts/stream"}:
        raise ValueError("invalid source owner endpoint")
    url = f"http://{owner['host']}:{int(owner['port'])}/api/v1/data-access/internal/source-rows/{int(datasource_id)}/{endpoint}"
    client = httpx.AsyncClient(timeout=300, follow_redirects=False, trust_env=False)
    try:
        request = client.build_request("POST", url, json=dict(body),
                                       headers={"X-Data-Sync-Token": str(settings.DATA_SYNC_INTERNAL_TOKEN)})
        response = await client.send(request, stream=streaming)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(status_code=409, detail={"code": "source_scan_owner_unavailable", "restart_required": True}) from exc
    if streaming and response.status_code < 300:
        async def content():
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await response.aclose()
                await client.aclose()
        return StreamingResponse(content(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})
    try:
        await response.aread()
        return JSONResponse(status_code=response.status_code, content=response.json())
    finally:
        await response.aclose()
        await client.aclose()


async def shutdown_owner():
    """Application shutdown hook; also usable by isolated owner-routing tests."""
    global _owner, _server, _server_task
    if _server is not None:
        _server.should_exit = True
    if _server_task is not None:
        await _server_task
    _owner = _server = _server_task = None
