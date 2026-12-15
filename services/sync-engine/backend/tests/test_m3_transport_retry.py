from __future__ import annotations

import asyncio

import httpx

from app.targets.m3.client import M3Transport


def test_execute_retries_transient_remote_protocol_error():
    """2026-10-22 真机：M3 偶发 Server disconnected，下一次请求即成功。"""

    posts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"status": "ok", "message": []})
        posts["count"] += 1
        if posts["count"] == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return httpx.Response(200, json={"status": "ok", "message": []})

    async def run():
        transport = await M3Transport.connect(
            {
                "endpoint": "https://m3.example.test",
                "auth_config": {"authorization": "Basic test"},
            },
            transport=httpx.MockTransport(handler),
        )
        try:
            payload = await transport.execute("match('/x') return 'ok'")
        finally:
            await transport.close()
        assert payload["status"] == "ok"

    asyncio.run(run())
    assert posts["count"] == 2
