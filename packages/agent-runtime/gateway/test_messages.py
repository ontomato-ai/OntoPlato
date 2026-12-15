"""Exercise the gateway's Anthropic Messages API and token counting up to the in-memory HTTP transport."""

import asyncio
import json
import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "true")

import httpx
import litellm

import egress
from leases import LeaseStore, Model
from server import CONTROL, DATA, app

CHAT = "openai-chat-completions"
ANTHROPIC = "anthropic-messages"
GEMINI = "google-generate-content"
STANDARD = {"kind": "standard", "selected": "low", "actual": "low", "levels": ["none", "low"]}
SAMPLE = {"max_tokens": 1024, "messages": [{"role": "user", "content": "test"}]}


def parse_sse(text: str) -> list[tuple[str | None, dict]]:
    parsed = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = None
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: "):]
            elif line.startswith("data: "):
                data_lines.append(line[len("data: "):])
        if data_lines:
            parsed.append((event_name, json.loads("\n".join(data_lines))))
    return parsed


def sse_lines(*items: dict, done: bool = False) -> httpx.Response:
    chunks = [f"data: {json.dumps(item)}\n\n" for item in items]
    if done:
        chunks.append("data: [DONE]\n\n")
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="".join(chunks))


def anthropic_sse(*events: dict) -> httpx.Response:
    text = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=text)


def reply(request: httpx.Request, body: dict) -> httpx.Response:
    path = request.url.path
    model = body.get("model", "gemini-2.5-flash")
    if path.endswith("/messages"):
        usage = {"input_tokens": 3, "output_tokens": 2}
        message = {
            "id": "msg_test", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": usage,
        }
        if body.get("stream"):
            return anthropic_sse(
                {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": usage},
                {"type": "message_stop"},
            )
        return httpx.Response(200, json=message)
    if ":generateContent" in path or ":streamGenerateContent" in path:
        result = {
            "candidates": [{"index": 0, "content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2, "totalTokenCount": 5},
        }
        if ":streamGenerateContent" in path:
            return sse_lines(result)
        return httpx.Response(200, json=result)
    base = {"id": "chatcmpl-test", "created": 1, "model": model}
    if body.get("stream"):
        return sse_lines(
            {**base, "object": "chat.completion.chunk",
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": "ok"}, "finish_reason": None}]},
            {**base, "object": "chat.completion.chunk",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}},
            done=True,
        )
    return httpx.Response(200, json={
        **base, "object": "chat.completion",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    })


class GatewayMessagesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = LeaseStore()
        self.upstream = []
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(litellm, "disable_aiohttp_transport", True))

        async def capture(transport, request):
            body = json.loads(request.content)
            self.upstream.append((request, body))
            return reply(request, body)

        self.stack.enter_context(patch.object(httpx.AsyncHTTPTransport, "handle_async_request", capture))
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app(DATA, self.store)),
            base_url="http://gateway.test",
        )
        self.addAsyncCleanup(self.client.aclose)

    def lease(self, name, *, plan=None, additional=None, info=None, **params):
        model_info = dict(info or {})
        if plan is not None:
            model_info["reasoning_plan"] = plan
        if additional is not None:
            model_info["additional_request_parameters"] = additional
        return self.store.issue({"public": Model(
            {"model": name, "api_key": "fixture-key", "max_retries": 0, **params}, model_info,
        )})

    async def post_messages(self, lease, *, auth_header="authorization", **body):
        headers = (
            {"Authorization": f"Bearer {lease.token}"} if auth_header == "authorization"
            else {"x-api-key": lease.token}
        )
        return await self.client.post("/v1/messages", headers=headers, json={**SAMPLE, "model": "public", **body})

    async def test_non_streaming_and_streaming_across_providers_with_additional_params(self):
        cases = (
            ("openai/gpt-5", "/chat/completions", {}),
            ("deepseek/deepseek-flash", "/chat/completions", {}),
            ("dashscope/qwen-max", "/chat/completions", {}),
            ("custom_openai/private-model", "/chat/completions", {"api_base": "https://custom.test/v1"}),
            ("anthropic/claude-sonnet-4-5", "/messages", {}),
            ("gemini/gemini-2.5-flash", ":generateContent", {}),
        )
        for stream in (False, True):
            for model_name, path_suffix, params in cases:
                with self.subTest(model=model_name, stream=stream):
                    self.upstream.clear()
                    lease = self.lease(model_name, additional={"test_marker": "gateway-extra"}, **params)
                    response = await self.post_messages(lease, stream=stream)
                    self.assertEqual(response.status_code, 200, response.text)

                    request, body = self.upstream[-1]
                    self.assertNotIn(egress.TICKET_HEADER, request.headers)
                    expected_suffix = ":streamGenerateContent" if path_suffix == ":generateContent" and stream else path_suffix
                    self.assertTrue(request.url.path.endswith(expected_suffix), str(request.url))
                    self.assertEqual(body["test_marker"], "gateway-extra")

                    if not stream:
                        self.assertIn("application/json", response.headers["content-type"])
                        data = response.json()
                        self.assertEqual(data["type"], "message")
                        self.assertEqual(data["role"], "assistant")
                        self.assertEqual(data["content"], [{"type": "text", "text": "ok"}])
                        self.assertEqual(data["stop_reason"], "end_turn")
                        self.assertEqual(data["usage"]["input_tokens"], 3)
                        self.assertEqual(data["usage"]["output_tokens"], 2)
                    else:
                        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
                        self.assertNotIn("data: [DONE]", response.text)
                        frames = parse_sse(response.text)
                        names = [name for name, _ in frames]
                        self.assertEqual(names[0], "message_start")
                        self.assertIn("content_block_delta", names)
                        self.assertIn("message_delta", names)
                        self.assertEqual(names[-1], "message_stop")
                        text_deltas = [
                            data["delta"]["text"] for name, data in frames
                            if name == "content_block_delta" and data["delta"].get("type") == "text_delta"
                        ]
                        self.assertEqual("".join(text_deltas), "ok")

    async def test_complete_response_mode_synthesizes_messages_sse_for_thinking_text_and_tools(self):
        async def rich_upstream(_transport, request):
            body = json.loads(request.content)
            self.upstream.append((request, body))
            return httpx.Response(200, json={
                "id": "msg_rich", "type": "message", "role": "assistant", "model": body["model"],
                "content": [
                    {"type": "thinking", "thinking": "plan first", "signature": "sig_1"},
                    {"type": "text", "text": "running tool"},
                    {"type": "tool_use", "id": "tu_1", "name": "read_file", "input": {"path": "a.py"}},
                ],
                "stop_reason": "tool_use", "stop_sequence": None,
                "usage": {"input_tokens": 11, "output_tokens": 7},
            })

        lease = self.lease("anthropic/claude-sonnet-4-5", info={"response_mode": "complete"})
        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", rich_upstream):
            streaming = await self.post_messages(lease, stream=True)
            complete_json = await self.post_messages(lease, stream=False)

        self.assertEqual(streaming.status_code, 200, streaming.text)
        self.assertTrue(streaming.headers["content-type"].startswith("text/event-stream"))
        self.assertIs(self.upstream[0][1].get("stream", False), False)

        frames = parse_sse(streaming.text)
        names = [name for name, _ in frames]
        self.assertEqual(names, [
            "message_start",
            "content_block_start", "content_block_delta", "content_block_delta", "content_block_stop",
            "content_block_start", "content_block_delta", "content_block_stop",
            "content_block_start", "content_block_delta", "content_block_stop",
            "message_delta", "message_stop",
        ])
        self.assertEqual(frames[0][1]["message"]["content"], [])
        self.assertIsNone(frames[0][1]["message"]["stop_reason"])
        self.assertEqual(frames[0][1]["message"]["usage"]["output_tokens"], 0)
        self.assertEqual(frames[2][1]["delta"], {"type": "thinking_delta", "thinking": "plan first"})
        self.assertEqual(frames[3][1]["delta"], {"type": "signature_delta", "signature": "sig_1"})
        self.assertEqual(frames[6][1]["delta"], {"type": "text_delta", "text": "running tool"})
        self.assertEqual(frames[8][1]["content_block"]["input"], {})
        self.assertEqual(frames[9][1]["delta"], {"type": "input_json_delta", "partial_json": '{"path": "a.py"}'})
        self.assertEqual(frames[11][1]["delta"]["stop_reason"], "tool_use")
        self.assertEqual(frames[11][1]["usage"]["output_tokens"], 7)

        self.assertEqual(complete_json.status_code, 200, complete_json.text)
        self.assertIn("application/json", complete_json.headers["content-type"])
        self.assertEqual(complete_json.json()["stop_reason"], "tool_use")

    async def test_auth_headers_lease_scope_output_limit_and_lease_protection(self):
        lease = self.lease(
            "openai/gpt-5", api_base="https://leased.test/v1", timeout=19,
            info={"max_output_tokens": 512}, plan={CHAT: {"kind": "omit"}},
        )

        # Missing or unknown token is rejected with 401.
        self.assertEqual((await self.client.post("/v1/messages", json={**SAMPLE, "model": "public"})).status_code, 401)
        self.assertEqual((await self.client.post(
            "/v1/messages", headers={"x-api-key": "wrong-token"}, json={**SAMPLE, "model": "public"},
        )).status_code, 401)

        # Model outside the lease is rejected with 400 and never reaches upstream.
        rejected = await self.post_messages(lease, model="not-in-lease")
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(self.upstream, [])

        # Both Bearer and x-api-key authenticate; max_tokens is clamped and lease fields cannot be overridden.
        for auth_header, requested_max in (("authorization", 4096), ("x-api-key", None)):
            with self.subTest(auth_header=auth_header, requested_max=requested_max):
                payload = {"messages": SAMPLE["messages"], "api_base": "https://evil.test", "api_key": "evil",
                           "_is_async": False, "extra_body": {"model": "other", "reasoning_effort": "high"}}
                if requested_max is not None:
                    payload["max_tokens"] = requested_max
                headers = (
                    {"Authorization": f"Bearer {lease.token}"} if auth_header == "authorization"
                    else {"x-api-key": lease.token}
                )
                response = await self.client.post("/v1/messages", headers=headers, json={"model": "public", **payload})
                self.assertEqual(response.status_code, 200, response.text)
                request, body = self.upstream[-1]
                self.assertEqual(request.url.host, "leased.test")
                self.assertEqual(request.headers["authorization"], "Bearer fixture-key")
                self.assertEqual(body["model"], "gpt-5")
                self.assertEqual(body["max_completion_tokens"], 512)
                self.assertNotIn("reasoning_effort", body)

        # Without max_output_tokens on the model, omitting max_tokens returns 400.
        unlimited = self.lease("openai/gpt-5")
        missing_max = await self.client.post(
            "/v1/messages", headers={"Authorization": f"Bearer {unlimited.token}"},
            json={"model": "public", "messages": SAMPLE["messages"]},
        )
        self.assertEqual(missing_max.status_code, 400)

    async def test_reasoning_plan_maps_and_strips_client_thinking(self):
        # Standard plan across Anthropic, OpenAI, DeepSeek, and Gemini strips client thinking/output_config.effort.
        cases = (
            ("anthropic/claude-sonnet-4-5", ANTHROPIC,
             lambda body: self.assertEqual(body["thinking"], {"type": "enabled", "budget_tokens": 1024})),
            ("openai/gpt-5", CHAT,
             lambda body: self.assertEqual(body["reasoning_effort"], "low")),
            ("deepseek/deepseek-flash", CHAT,
             lambda body: self.assertEqual(body["reasoning_effort"], "low")),
            ("gemini/gemini-2.5-flash", GEMINI,
             lambda body: self.assertEqual(body["generationConfig"]["thinkingConfig"]["thinkingBudget"], 1024)),
        )
        for model_name, endpoint, assert_wire in cases:
            with self.subTest(model=model_name):
                self.upstream.clear()
                lease = self.lease(model_name, plan={endpoint: STANDARD})
                response = await self.post_messages(
                    lease, max_tokens=2048,
                    thinking={"type": "disabled"},
                    output_config={"effort": "max"},
                )
                self.assertEqual(response.status_code, 200, response.text)
                assert_wire(self.upstream[-1][1])

        # Wire plan with clampToMaxTokens respects clamped max_tokens and strips client thinking.
        wire = {"kind": "wire", "actual": "low", "selected": "low", "mode": {
            "operations": [
                {"target": "thinking.type", "value": {"source": "literal", "value": "enabled"}},
                {"target": "thinking.budget_tokens", "value": {"source": "budget"}},
            ],
            "budget": {"min": 100, "max": 800, "clampToMaxTokens": True, "missing": {"type": "omit-mode"}},
        }}
        wired_lease = self.lease("anthropic/claude-sonnet-4-5", plan={ANTHROPIC: wire}, info={"max_output_tokens": 700})
        wired_resp = await self.post_messages(wired_lease, max_tokens=4000, thinking={"type": "disabled"})
        self.assertEqual(wired_resp.status_code, 200, wired_resp.text)
        self.assertEqual(self.upstream[-1][1]["max_tokens"], 700)
        self.assertEqual(self.upstream[-1][1]["thinking"], {"type": "enabled", "budget_tokens": 699})

        # Omit plan strips client thinking completely.
        self.upstream.clear()
        omitted = self.lease("anthropic/claude-sonnet-4-5", plan={ANTHROPIC: {"kind": "omit"}})
        omitted_resp = await self.post_messages(omitted, thinking={"type": "enabled", "budget_tokens": 500})
        self.assertEqual(omitted_resp.status_code, 200, omitted_resp.text)
        self.assertNotIn("thinking", self.upstream[-1][1])

        # Error plan rejects with 400 and sends no upstream request.
        self.upstream.clear()
        reason = "anthropic-messages cannot express reasoning level none"
        errored = self.lease("anthropic/claude-sonnet-4-5", plan={ANTHROPIC: {"selected": "none", "actual": None, "error": reason}})
        rejected = await self.post_messages(errored)
        self.assertEqual(rejected.status_code, 400)
        self.assertIn(reason, rejected.text)
        self.assertEqual(self.upstream, [])

    async def test_provider_auth_failures_return_502_with_normalized_code(self):
        cases = (
            ("openai/gpt-5", False),
            ("openai/gpt-5", True),
            ("anthropic/claude-sonnet-4-5", False),
            ("anthropic/claude-sonnet-4-5", True),
            ("deepseek/deepseek-flash", False),
            ("gemini/gemini-2.5-flash", False),
            ("gemini/gemini-2.5-flash", True),
        )
        for status in (401, 403):
            async def reject(_transport, request, code=status):
                return httpx.Response(code, json={"error": {"message": f"upstream rejected ({code})"}})

            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", autospec=True, side_effect=reject):
                for model_name, stream in cases:
                    with self.subTest(status=status, model=model_name, stream=stream):
                        lease = self.lease(model_name)
                        response = await self.post_messages(lease, stream=stream)
                        self.assertEqual(response.status_code, 502, response.text)
                        body = response.json()["error"]
                        self.assertEqual(body["code"], "MODEL_PROVIDER_AUTH_REJECTED")
                        self.assertIn("model settings", body["message"].lower())

    async def test_client_disconnect_closes_upstream_stream(self):
        first_body_sent = asyncio.Event()
        upstream_closed = asyncio.Event()
        received_chunks = []

        class HangingStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                chunk = {
                    "id": "chatcmpl-hang", "object": "chat.completion.chunk", "created": 1, "model": "gpt-5",
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": "hi"}, "finish_reason": None}],
                }
                yield f"data: {json.dumps(chunk)}\n\n".encode()
                await asyncio.Future()

            async def aclose(self):
                upstream_closed.set()

        async def hang(_transport, request):
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=HangingStream())

        lease = self.lease("openai/gpt-5")
        asgi_app = app(DATA, self.store)
        raw_body = json.dumps({**SAMPLE, "model": "public", "stream": True}).encode()
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": "/v1/messages", "raw_path": b"/v1/messages",
            "query_string": b"", "server": ("gateway.test", 80), "client": ("127.0.0.1", 12345),
            "headers": [
                (b"authorization", f"Bearer {lease.token}".encode()),
                (b"content-type", b"application/json"),
            ],
        }
        body_sent = False

        async def receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": raw_body, "more_body": False}
            await first_body_sent.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                received_chunks.append(message["body"])
                first_body_sent.set()

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", hang):
            await asyncio.wait_for(asgi_app(scope, receive, send), timeout=2)

        self.assertTrue(any(b"event: message_start" in chunk for chunk in received_chunks))
        await asyncio.wait_for(upstream_closed.wait(), timeout=2)

    async def test_client_cancel_before_first_chunk_cancels_upstream_request(self):
        upstream_started = asyncio.Event()
        upstream_cancelled = asyncio.Event()

        async def block(_transport, request):
            upstream_started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                upstream_cancelled.set()
                raise

        lease = self.lease("openai/gpt-5")
        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", block):
            task = asyncio.create_task(self.post_messages(lease, stream=True))
            await asyncio.wait_for(upstream_started.wait(), timeout=2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        await asyncio.wait_for(upstream_cancelled.wait(), timeout=2)

    async def test_count_tokens_and_preview(self):
        lease = self.lease("openai/gpt-5")

        # Count tokens works with ?beta=true and x-api-key without contacting any upstream.
        res = await self.client.post(
            "/v1/messages/count_tokens?beta=true",
            headers={"x-api-key": lease.token},
            json={
                "model": "public",
                "system": [{"type": "text", "text": "You are Claude."}],
                "tools": [{"name": "bash", "description": "Run shell", "input_schema": {"type": "object", "properties": {"cmd": {"type": "string"}}}}],
                "tool_choice": {"type": "tool", "name": "bash"},
                "messages": [{"role": "user", "content": [{"type": "text", "text": "list files"}]}],
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIsInstance(res.json()["input_tokens"], int)
        self.assertGreater(res.json()["input_tokens"], 0)
        self.assertEqual(self.upstream, [])

        # Validation and lease boundaries on count_tokens.
        self.assertEqual((await self.client.post(
            "/v1/messages/count_tokens", headers={"x-api-key": lease.token},
            json={"model": "public", "messages": []},
        )).status_code, 400)
        self.assertEqual((await self.client.post(
            "/v1/messages/count_tokens", headers={"x-api-key": lease.token},
            json={"model": "unknown", "messages": SAMPLE["messages"]},
        )).status_code, 400)
        self.assertEqual((await self.client.post(
            "/v1/messages/count_tokens", json={"model": "public", "messages": SAMPLE["messages"]},
        )).status_code, 401)

        # Control-plane /preview supports api="messages" without sending over transport.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app(CONTROL, self.store)),
            base_url="http://control.test",
        ) as control:
            preview = await control.post("/preview", json={"api": "messages", "entry": {
                "litellm_params": {"model": "anthropic/claude-sonnet-4-5", "api_key": "real-key"},
                "model_info": {"max_output_tokens": 2048, "reasoning_plan": {ANTHROPIC: STANDARD}},
            }})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["after"]["thinking"], {"type": "enabled", "budget_tokens": 1024})
        self.assertEqual(preview.json()["max_tokens"], 2048)
        self.assertEqual(self.upstream, [])
        self.assertIsNone(egress.current_call.get())
