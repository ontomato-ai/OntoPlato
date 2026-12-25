"""Exercise the gateway and LiteLLM encoders up to the original in-memory HTTP transport."""

import asyncio
import importlib.metadata
import json
import os
import ssl
import unittest
from contextlib import ExitStack
from unittest.mock import patch

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "true")

import aiohttp
import httpx
import litellm

import egress
from leases import LeaseStore, Model
from server import CONTROL, DATA, app

CHAT = "openai-chat-completions"
RESPONSES = "openai-responses"
ANTHROPIC = "anthropic-messages"
GEMINI = "google-generate-content"
STANDARD = {"kind": "standard", "selected": "low", "actual": "low", "levels": ["none", "low"]}
SAMPLES = {
    "chat": {"messages": [{"role": "user", "content": "test"}]},
    "responses": {"input": "test"},
    "embeddings": {"input": ["test"]},
}
PATHS = {
    "chat": "/v1/chat/completions",
    "responses": "/v1/responses",
    "embeddings": "/v1/embeddings",
}


def events(*items):
    return httpx.Response(
        200, headers={"content-type": "text/event-stream"},
        text="".join(f"data: {json.dumps(item)}\n\n" for item in items) + "data: [DONE]\n\n",
    )


def reply(request, body):
    path = request.url.path
    model = body.get("model", "gemini-2.5-flash")
    if path.endswith("/embeddings"):
        return httpx.Response(200, json={
            "object": "list", "model": model,
            "data": [{"object": "embedding", "index": 0, "embedding": [0.0]}],
            "usage": {"prompt_tokens": 1, "total_tokens": 1},
        })
    if path.endswith("/responses"):
        response = {
            "id": "resp_test", "object": "response", "created_at": 1,
            "model": model, "status": "completed",
            "output": [{
                "id": "msg_test", "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": "ok", "annotations": []}],
            }],
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        }
        if body.get("stream"):
            complete = {"type": "response.completed", "response": response}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"event: response.completed\ndata: {json.dumps(complete)}\n\n")
        return httpx.Response(200, json=response)
    if path.endswith("/messages"):
        usage = {"input_tokens": 1, "output_tokens": 1}
        message = {
            "id": "msg_test", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": usage,
        }
        if body.get("stream"):
            return events(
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
            "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
        }
        if ":streamGenerateContent" in path:
            return events(result)
        return httpx.Response(200, json=result)
    base = {"id": "chatcmpl-test", "created": 1, "model": model}
    message = {"role": "assistant", "content": "ok"}
    if body.get("stream"):
        return events({
            **base, "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": message, "finish_reason": "stop"}],
        })
    return httpx.Response(200, json={
        **base, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    })


class GatewayEgressTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.assertEqual(importlib.metadata.version("litellm"), "1.110.2")
        self.store = LeaseStore()
        self.upstream = []
        self.retry_count = 0
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(litellm, "disable_aiohttp_transport", True))

        async def capture(transport, request):
            body = json.loads(request.content)
            self.upstream.append((request, body, transport))
            if body.get("test_marker") == "retry" and self.retry_count == 0:
                self.retry_count += 1
                await asyncio.sleep(0)
                return httpx.Response(500, headers={"retry-after-ms": "1"}, json={"error": {"message": "retry"}})
            return reply(request, body)

        self.stack.enter_context(patch.object(httpx.AsyncHTTPTransport, "handle_async_request", capture))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app(DATA, self.store)),
                                        base_url="http://gateway.test")
        self.addAsyncCleanup(self.client.aclose)

    def lease(self, name, *, plan=None, additional=None, **params):
        info = {}
        if plan is not None:
            info["reasoning_plan"] = plan
        if additional is not None:
            info["additional_request_parameters"] = additional
        return self.store.issue({"public": Model(
            {"model": name, "api_key": "fixture-key", "max_retries": 0, **params}, info,
        )})

    async def call(self, lease, api="chat", **body):
        return await self.client.post(PATHS[api], headers={"Authorization": f"Bearer {lease.token}"},
                                      json={**SAMPLES[api], "model": "public", **body})

    async def test_five_routes_stream_and_json_merge(self):
        cases = [
            ("openai/gpt-5", "chat", CHAT, "/chat/completions"),
            ("openai/gpt-5", "responses", RESPONSES, "/responses"),
            ("custom_openai/private-model", "responses", CHAT, "/chat/completions"),
            ("anthropic/claude-sonnet-4-5", "chat", ANTHROPIC, "/messages"),
            ("gemini/gemini-2.5-flash", "chat", GEMINI, ":generateContent"),
        ]
        for stream in (False, True):
            for name, api, endpoint, path in cases:
                with self.subTest(name=name, api=api, stream=stream):
                    plan = STANDARD
                    patch_body = {"test_marker": [False, None]}
                    extra = {"stop": ["before"]} if api == "chat" else {}
                    if endpoint == CHAT:
                        plan = {"kind": "wire", "actual": "low", "selected": "low", "mode": {"operations": [{
                            "target": "reasoning_effort", "value": {"source": "effort"},
                        }]}}
                        patch_body.update(reasoning_effort="medium", stop=["after"], stream_options=None)
                    elif endpoint == RESPONSES:
                        patch_body["reasoning"] = {"effort": "medium"}
                    elif endpoint == ANTHROPIC:
                        patch_body["thinking"] = {"budget_tokens": None}
                    else:
                        patch_body["generationConfig"] = {"thinkingConfig": {"thinkingBudget": 77}}
                    params = {"api_base": "https://custom.test/v1"} if name.startswith("custom_openai/") else {}
                    lease = self.lease(name, plan={endpoint: plan}, additional=patch_body, **params)
                    response = await self.call(
                        lease, api, stream=stream, reasoning={"effort": "high"}, reasoning_effort="high",
                        model_info={"reasoning_effort_levels": ["high"]}, allowed_openai_params=["thinking"],
                        extra_body={"reasoning": {"effort": "high"}, "thinking": {"type": "disabled"}}, **extra,
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    if stream:
                        self.assertNotIn('"type": "error"', response.text)
                        if api == "responses":
                            self.assertIn("event: response.completed", response.text)
                        else:
                            self.assertIn("data: [DONE]", response.text)
                    request, actual, _ = self.upstream[-1]
                    self.assertEqual(request.method, "POST")
                    self.assertNotIn(egress.TICKET_HEADER, request.headers)
                    expected_path = ":streamGenerateContent" if endpoint == GEMINI and stream else path
                    self.assertTrue(request.url.path.endswith(expected_path), str(request.url))
                    self.assertEqual(actual["test_marker"], [False, None])
                    if endpoint == CHAT:
                        self.assertEqual(actual["reasoning_effort"], "medium")
                        self.assertEqual(actual["stop"], ["after"])
                        self.assertNotIn("stream_options", actual)
                        self.assertNotIn("thinking", actual)
                    elif endpoint == RESPONSES:
                        self.assertEqual(actual["reasoning"], {"effort": "medium"})
                    elif endpoint == ANTHROPIC:
                        self.assertEqual(actual["thinking"], {"type": "enabled"})
                    else:
                        self.assertEqual(actual["generationConfig"]["thinkingConfig"],
                                         {"thinkingBudget": 77, "includeThoughts": True})

    async def test_native_responses_and_standard_deepseek_bridge(self):
        for name, params, endpoint, expected in (
            ("azure/gpt-5", {"api_base": "https://azure.test"}, RESPONSES, {"reasoning": {"effort": "low"}}),
            ("bigmodel/glm-5", {}, RESPONSES, {"reasoning": {"effort": "low"}}),
            ("volcengine/doubao-seed-1-6", {}, RESPONSES, {"reasoning": {"effort": "low"}}),
            ("deepseek/deepseek-flash", {}, CHAT, {"reasoning_effort": "low", "thinking": {"type": "enabled"}}),
        ):
            with self.subTest(model=name):
                plan = STANDARD if name.startswith(("azure/", "deepseek/")) else {
                    "kind": "wire", "actual": "low", "selected": "low", "mode": {"operations": [{
                        "target": "reasoning.effort", "value": {"source": "effort"},
                    }]},
                }
                lease = self.lease(name, plan={endpoint: plan}, **params)
                response = await self.call(lease, "responses")
                self.assertEqual(response.status_code, 200, response.text)
                request, body, _ = self.upstream[-1]
                suffix = "/responses" if endpoint == RESPONSES else "/chat/completions"
                self.assertTrue(request.url.path.endswith(suffix), str(request.url))
                for key, value in expected.items():
                    self.assertEqual(body[key], value)

    async def test_engine_controls_cannot_override_lease_or_litellm_kwargs(self):
        lease = self.lease("openai/gpt-5", api_base="https://leased.test/v1", timeout=17,
                           plan={CHAT: {"kind": "omit"}},
                           additional={"api_base": "json-only", "client": {"json_only": True}})
        response = await self.call(
            lease, api_base="https://ignored.test", api_key="engine-key", timeout=1,
            client={}, mock_response="ignored", extra_body={"model": "other", "reasoning_effort": "high"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        request, body, _ = self.upstream[-1]
        self.assertEqual(request.url.host, "leased.test")
        self.assertEqual(request.headers["authorization"], "Bearer fixture-key")
        self.assertEqual(request.extensions["timeout"]["read"], 17)
        self.assertEqual(body["model"], "gpt-5")
        self.assertEqual(body["api_base"], "json-only")
        self.assertEqual(body["client"], {"json_only": True})
        self.assertNotIn("reasoning_effort", body)

    async def test_engine_extensions_reach_upstream_without_litellm_controls(self):
        lease = self.lease("openai/gpt-5", plan={CHAT: {"kind": "omit"}})
        controls = {
            "model_info": {"reasoning_effort_levels": ["high"]},
            "client": {},
            "allowed_openai_params": ["thinking"],
            "mock_response": "engine mock",
        }
        response = await self.call(
            lease, client_metadata={"source": "engine"}, **controls,
            extra_body={"vendor_metadata": ["extra"], **controls},
        )
        self.assertEqual(response.status_code, 200, response.text)
        (_, body, _), = self.upstream
        self.assertEqual(body["client_metadata"], {"source": "engine"})
        self.assertEqual(body["vendor_metadata"], ["extra"])
        self.assertTrue(controls.keys().isdisjoint(body))

    async def test_missing_ticket_errors_before_the_post(self):
        lease = self.lease("openai/gpt-5", additional={"test_marker": "must-send"}, timeout=17)
        with patch.object(egress.Call, "tag_headers"):
            response = await self.call(lease)
        self.assertGreaterEqual(response.status_code, 400, response.text)
        self.assertIn("bypassed the gateway", response.text)
        self.assertEqual(self.upstream, [])
        self.assertIsNone(egress.current_call.get())

    async def test_ticket_from_another_call_is_rejected_before_transport(self):
        async def unreachable(request):
            self.fail("A request with a ticket outside its issuing call reached the transport")

        issued = egress.Call(None, None)
        headers = {egress.TICKET_HEADER: issued.ticket}
        async with httpx.AsyncClient(transport=httpx.MockTransport(unreachable)) as client:
            with egress.Call(None, None).active(), self.assertRaises(egress.MissingEgress):
                await client.post("https://upstream.test", headers=headers, json={})
            with self.assertRaises(egress.MissingEgress):
                await client.post("https://upstream.test", headers=headers, json={})

    async def test_ticket_is_stripped_and_lease_headers_reach_transport(self):
        for additional in ({"test_marker": "patched"}, None):
            with self.subTest(additional=additional):
                lease = self.lease("openai/gpt-5", additional=additional, extra_headers={"x-model-header": "leased"})
                response = await self.call(lease)
                self.assertEqual(response.status_code, 200, response.text)
                request, _, _ = self.upstream[-1]
                self.assertNotIn(egress.TICKET_HEADER, request.headers)
                self.assertEqual(request.headers["x-model-header"], "leased")

    async def test_concurrent_leases_existing_retry_and_context_reset(self):
        retry = self.lease("openai/gpt-5", additional={"test_marker": "retry"}, max_retries=1)
        other = self.lease("openai/gpt-5", additional={"test_marker": "other"})
        async def check_call(lease, **body):
            response = await self.call(lease, **body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsNone(egress.current_call.get())

        await asyncio.gather(check_call(retry, user="retry"), check_call(other, user="other", stream=True))
        sent = [(body["user"], body["test_marker"]) for _, body, _ in self.upstream]
        self.assertCountEqual(sent, [("retry", "retry"), ("retry", "retry"), ("other", "other")])
        self.assertIsNone(egress.current_call.get())
        blank = await self.call(self.lease("openai/gpt-5"))
        self.assertEqual(blank.status_code, 200, blank.text)
        self.assertNotIn("test_marker", self.upstream[-1][1])

    async def test_embeddings_and_empty_patch_preserve_bytes(self):
        patched = self.lease("openai/text-embedding-3-small", additional={"test_marker": 1, "encoding_format": None})
        response = await self.call(patched, "embeddings")
        self.assertEqual(response.status_code, 200, response.text)
        request, actual, _ = self.upstream[-1]
        self.assertNotIn(egress.TICKET_HEADER, request.headers)
        self.assertEqual(actual["test_marker"], 1)
        self.assertNotIn("encoding_format", actual)
        self.assertNotIn("reasoning_effort", actual)

        blank = self.lease("openai/text-embedding-3-small", additional={})
        with patch.object(egress, "encode_request", side_effect=AssertionError("empty patch was encoded")):
            response = await self.call(blank, "embeddings")
            self.assertEqual(response.status_code, 200, response.text)
        wrapped = self.upstream[-1][0].content
        await litellm.aembedding(model="openai/text-embedding-3-small", api_key="fixture-key", max_retries=0,
                                 timeout=16, **SAMPLES["embeddings"])
        self.assertEqual(wrapped, self.upstream[-1][0].content)

    async def test_transcription_is_limited_to_leased_models_and_strips_egress_ticket(self):
        wav = b"RIFF" + (36).to_bytes(4, "little") + b"WAVE" + b"fmt " + (16).to_bytes(4, "little")
        wav += (1).to_bytes(2, "little") + (1).to_bytes(2, "little") + (16_000).to_bytes(4, "little")
        wav += (32_000).to_bytes(4, "little") + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
        wav += b"data" + (0).to_bytes(4, "little")
        seen = []

        async def transcription(_transport, request):
            await request.aread()
            seen.append(request)
            return httpx.Response(200, json={"text": "spoken words"})

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", autospec=True, side_effect=transcription):
            lease = self.store.issue({"public": Model(
                {"model": "openai/funasr-paraformer-zh", "api_base": "https://upstream.test/v1", "api_key": "fixture-key", "timeout": 60},
                {"mode": "transcription"},
            )})
            response = await self.client.post("/v1/audio/transcriptions", headers={"Authorization": f"Bearer {lease.token}"},
                                              json={"model": "public", "wav": __import__("base64").b64encode(wav).decode()})
            self.assertEqual(response.status_code, 200, f"{response.text}; upstream_calls={len(seen)}")
            self.assertEqual(response.json(), {"text": "spoken words"})
            wrong_mode = self.store.issue({"public": Model({"model": "openai/gpt-4o", "api_key": "fixture-key"}, {"mode": "chat"})})
            refused = await self.client.post("/v1/audio/transcriptions", headers={"Authorization": f"Bearer {wrong_mode.token}"},
                                             json={"model": "public", "wav": __import__("base64").b64encode(wav).decode()})
            self.assertEqual(refused.status_code, 400, refused.text)
        self.assertEqual(len(seen), 1)
        self.assertEqual(str(seen[0].url), "https://upstream.test/v1/audio/transcriptions")
        self.assertNotIn(egress.TICKET_HEADER, seen[0].headers)
        self.assertIn(b'filename="segment.wav"', seen[0].content)
        self.assertIn(b'name="model"', seen[0].content)
        self.assertIn(b'funasr-paraformer-zh', seen[0].content)

    async def test_embedding_dimensions_follow_the_lease_switch(self):
        for info, expected in (
            ({"dimensions": 3}, True),
            ({"dimensions": 3, "send_dimensions": True}, True),
            ({"dimensions": 3, "send_dimensions": False}, False),
        ):
            with self.subTest(info=info):
                self.upstream.clear()
                lease = self.store.issue({"public": Model(
                    {"model": "openai/text-embedding-3-small", "api_key": "fixture-key", "max_retries": 0}, info,
                )})
                response = await self.call(lease, "embeddings")
                self.assertEqual(response.status_code, 200, response.text)
                (_, body, _), = self.upstream
                if expected:
                    self.assertEqual(body["dimensions"], 3)
                else:
                    self.assertNotIn("dimensions", body)

    async def test_complete_response_mode_adapts_chat_and_responses_streams(self):
        for api in ("chat", "responses"):
            for mode in ("complete", "stream"):
                with self.subTest(api=api, mode=mode):
                    self.upstream.clear()
                    info = {} if mode == "stream" else {"response_mode": "complete"}
                    lease = self.store.issue({"public": Model(
                        {"model": "openai/gpt-5", "api_key": "fixture-key", "max_retries": 0}, info,
                    )})

                    streaming = await self.call(lease, api, stream=True)
                    self.assertEqual(streaming.status_code, 200, streaming.text)
                    self.assertTrue(streaming.headers["content-type"].startswith("text/event-stream"))
                    self.assertIs(self.upstream[-1][1].get("stream", False), mode == "stream")
                    if mode == "stream":
                        self.assertIn("data: [DONE]" if api == "chat" else "event: response.completed", streaming.text)
                    elif api == "chat":
                        frames = [json.loads(line[5:]) for line in streaming.text.splitlines()
                                  if line.startswith("data: ") and line != "data: [DONE]"]
                        self.assertEqual(frames[0]["choices"][0]["delta"]["content"], "ok")
                        self.assertIsNone(frames[0]["choices"][0]["finish_reason"])
                        self.assertEqual(frames[1]["choices"][0], {"index": 0, "delta": {}, "finish_reason": "stop"})
                        self.assertEqual(frames[2]["choices"], [])
                        self.assertEqual(frames[2]["usage"]["total_tokens"], 2)
                        self.assertIn("data: [DONE]", streaming.text)
                    else:
                        positions = [streaming.text.index(f"event: {name}") for name in (
                            "response.created", "response.output_item.added", "response.output_text.delta",
                            "response.output_item.done", "response.completed",
                        )]
                        self.assertEqual(positions, sorted(positions))
                        self.assertIn('"delta": "ok"', streaming.text)
                        self.assertIn('"status": "completed"', streaming.text)

                    complete_json = await self.call(lease, api, stream=False)
                    self.assertEqual(complete_json.status_code, 200, complete_json.text)
                    self.assertIs(self.upstream[-1][1].get("stream", False), False)
                    self.assertIn("application/json", complete_json.headers["content-type"])

    async def test_egress_merge_has_no_stream_special_case(self):
        request = httpx.Request("POST", "https://upstream.test", content=json.dumps({"stream": True}))
        encoded = await egress.encode_request(request, egress.Call(None, {"stream": False}))
        self.assertIs(json.loads(encoded.content)["stream"], False)

    async def test_transport_options_and_pools_before_and_after_encoding(self):
        outcomes = []
        transports = []
        with (
            patch.dict(os.environ, {"HTTPS_PROXY": "http://proxy.test:8080", "NO_PROXY": ""}),
            patch.object(litellm, "ssl_verify", ssl.create_default_context()),
        ):
            for patched in (False, True):
                self.upstream.clear()
                for index, timeout in enumerate((15, 30)):
                    lease = self.lease(
                        "openai/gpt-5", timeout=timeout, api_key=f"transport-key-{index}",
                        additional={"test_marker": "patched"} if patched else None,
                    )
                    response = await self.call(lease)
                    self.assertEqual(response.status_code, 200, response.text)
                first, second = self.upstream
                self.assertIsNot(first[2]._pool, second[2]._pool)
                transports.append((first[2], second[2]))
                scopes = []
                for request, body, transport in self.upstream:
                    self.assertEqual(int(request.headers["content-length"]), len(request.content))
                    proxy = transport._pool._proxy_url
                    context = transport._pool._ssl_context
                    headers = dict(request.headers)
                    del headers["content-length"]
                    marker = body.pop("test_marker", None)
                    self.assertEqual(marker, "patched" if patched else None)
                    scopes.append((str(request.url), request.method, request.extensions["timeout"], headers, body,
                                   proxy.host, proxy.port, context.verify_mode, context.check_hostname,
                                   context.get_ca_certs()))
                outcomes.append(scopes)
        for original, patched in zip(*transports, strict=True):
            self.assertIs(original, patched)
        self.assertEqual(outcomes[0], outcomes[1])

    async def test_default_aiohttp_bytes(self):
        class Stop(BaseException):
            pass

        captured = []

        def capture(session, **kwargs):
            captured.append(kwargs)
            raise Stop

        lease = self.lease(
            "anthropic/claude-sonnet-4-5", plan={ANTHROPIC: STANDARD},
            additional={"thinking": {"budget_tokens": None}, "test_marker": "aiohttp"},
            api_base="https://aiohttp.test", timeout=28,
        )
        with (
            patch.object(litellm, "disable_aiohttp_transport", False),
            patch.object(aiohttp.ClientSession, "request", capture),
            self.assertRaises(Stop),
        ):
            await self.call(lease)
        upstream, = captured
        body = json.loads(upstream["data"])
        self.assertEqual(body["thinking"], {"type": "enabled"})
        self.assertEqual(body["test_marker"], "aiohttp")
        self.assertNotIn(egress.TICKET_HEADER, upstream["headers"])
        self.assertEqual(int(upstream["headers"]["content-length"]), len(upstream["data"]))

    async def test_preview_uses_formal_encoder_without_a_transport_send(self):
        info = {"reasoning_plan": {ANTHROPIC: STANDARD},
                "additional_request_parameters": {"thinking": {"budget_tokens": None}}}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(CONTROL, self.store)),
                                     base_url="http://control.test") as client:
            response = await client.post("/preview", json={"api": "chat", "entry": {
                "litellm_params": {"model": "anthropic/claude-sonnet-4-5", "api_key": "real-key",
                                   "extra_headers": {"x-private": "secret"}},
                "model_info": info,
            }})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["selected"], "low")
        self.assertEqual(response.json()["actual"], "low")
        self.assertEqual(response.json()["before"]["thinking"]["budget_tokens"], 1024)
        self.assertEqual(response.json()["after"]["thinking"], {"type": "enabled"})
        self.assertEqual(self.upstream, [])
        self.assertIsNone(egress.current_call.get())
        self.assertEqual((await self.client.post("/preview", json={})).status_code, 404)

    async def test_wire_budget_and_nested_replacement(self):
        wire = {"kind": "wire", "actual": "low", "selected": "low", "mode": {
            "operations": [
                {"target": "thinking.type", "value": {"source": "literal", "value": "enabled"}},
                {"target": "thinking.budget_tokens", "value": {"source": "budget"}},
            ],
            "budget": {"min": 100, "max": 800, "clampToMaxTokens": True, "missing": {"type": "omit-mode"}},
        }}
        lease = self.lease("anthropic/claude-sonnet-4-5", plan={ANTHROPIC: wire},
                           additional={"test_nested": {"remove": None, "keep": [None]}})
        response = await self.call(lease, max_tokens=700)
        self.assertEqual(response.status_code, 200, response.text)
        actual = self.upstream[-1][1]
        self.assertEqual(actual["thinking"]["budget_tokens"], 699)
        self.assertEqual(actual["test_nested"], {"keep": [None]})

    async def test_control_replacement_keeps_the_token_and_updates_only_subsequent_calls(self):
        lease = self.lease("openai/gpt-5", additional={"marker": "old"})
        path = f"/leases/{lease.id}"
        body = {"models": {"public": {
            "litellm_params": {"model": "openai/gpt-5", "api_key": "fixture-key", "max_retries": 0,
                              "extra_headers": {"x-model": "updated"}},
            "model_info": {"additional_request_parameters": {"marker": "new"}},
        }}}
        denied = await self.client.put(path, headers={"Authorization": f"Bearer {lease.token}"}, json=body)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual((await self.call(lease)).status_code, 200)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(CONTROL, self.store)),
                                     base_url="http://control.test") as client:
            self.assertEqual((await client.put(path, json=body)).status_code, 204)
        self.assertEqual((await self.call(lease)).status_code, 200)
        self.assertEqual([item[1]["marker"] for item in self.upstream], ["old", "new"])
        self.assertEqual(self.upstream[1][0].headers["x-model"], "updated")

    async def test_kimi_off_wire_and_unavailable_responses_level(self):
        lease = self.lease("moonshot/kimi-k3", plan={CHAT: {
            "kind": "wire", "selected": "none", "actual": "none",
            "mode": {"operations": [{"target": "reasoning_effort", "value": {"source": "literal", "value": "none"}}]},
        }})
        self.assertEqual((await self.call(lease)).status_code, 200)
        self.assertEqual(self.upstream[0][1]["reasoning_effort"], "none")

        reason = "openai-responses cannot express reasoning level none"
        unsupported = self.lease("azure/kimi-k3", api_base="https://deployment.test",
                                 plan={RESPONSES: {"selected": "none", "actual": None, "error": reason}})
        with self.assertLogs("gateway", level="INFO") as logs:
            rejected = await self.call(unsupported, "responses")
        self.assertEqual(rejected.status_code, 400)
        self.assertIn(reason, rejected.text)
        self.assertTrue(any("selected none, sending no request" in line for line in logs.output))
        self.assertEqual(len(self.upstream), 1)

    async def test_provider_auth_failures_return_502_never_401_or_403(self):
        cases = (
            ("openai/gpt-5", "chat"),
            ("moonshot/kimi-k3", "chat"),
            ("anthropic/claude-sonnet-4-5", "chat"),
            ("gemini/gemini-2.5-flash", "chat"),
            ("openai/gpt-5", "responses"),
            ("openai/text-embedding-3-small", "embeddings"),
            ("gemini/gemini-embedding-001", "embeddings"),
        )
        for status in (401, 403):
            async def reject(_transport, request, code=status):
                return httpx.Response(code, json={"error": {"message": f"upstream rejected ({code})"}})

            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", autospec=True, side_effect=reject):
                for model_name, api in cases:
                    with self.subTest(status=status, model=model_name, api=api):
                        lease = self.lease(model_name)
                        response = await self.call(lease, api)
                        self.assertEqual(response.status_code, 502, response.text)
                        body = response.json()["error"]
                        self.assertEqual(body["code"], "MODEL_PROVIDER_AUTH_REJECTED")
                        self.assertIn("model settings", body["message"].lower())

        # Gateway's own lease token check remains 401 so revoked/missing leases cannot call the data plane.
        unauthenticated = await self.client.post("/v1/chat/completions", json={"model": "public", **SAMPLES["chat"]})
        self.assertEqual(unauthenticated.status_code, 401)

    async def test_blank_api_base_uses_single_source_provider_defaults(self):
        from server import DEFAULT_API_BASES

        expected_chat_urls = {
            "openai": "https://api.openai.com/v1/chat/completions",
            "bigmodel": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
            "volcengine": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
            "deepseek": "https://api.deepseek.com/chat/completions",
            "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
            "moonshot": "https://api.moonshot.cn/v1/chat/completions",
            "anthropic": "https://api.anthropic.com/v1/messages",
            "gemini": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
        }
        self.assertEqual(set(DEFAULT_API_BASES.keys()), set(expected_chat_urls.keys()))
        for provider, expected_url in expected_chat_urls.items():
            with self.subTest(provider=provider):
                self.upstream.clear()
                model_id = "gemini-2.5-flash" if provider == "gemini" else "test-model"
                lease = self.lease(f"{provider}/{model_id}")
                response = await self.call(lease, "chat")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(str(self.upstream[0][0].url.copy_with(query=None)), expected_url)

    async def test_discover_uses_single_source_default_urls_without_duplicate_gemini_version(self):
        seen_urls = []

        def fake_sync(_transport, request):
            seen_urls.append(str(request.url.copy_with(query=None)))
            if "generativelanguage.googleapis.com" in str(request.url):
                return httpx.Response(200, json={"models": [{"name": "models/gemini-2.5-flash"}]})
            return httpx.Response(200, json={"data": [{"id": "gpt-4o"}]})

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(CONTROL, self.store)),
                                     base_url="http://control.test") as client:
            with patch.object(httpx.HTTPTransport, "handle_request", autospec=True, side_effect=fake_sync):
                openai_res = await client.post("/discover", json={"connection": {"provider": "openai", "apiKey": "k"}})
                gemini_res = await client.post("/discover", json={"connection": {"provider": "gemini", "apiKey": "k"}})

        self.assertEqual(openai_res.status_code, 200, openai_res.text)
        self.assertEqual(gemini_res.status_code, 200, gemini_res.text)
        self.assertEqual(seen_urls, [
            "https://api.openai.com/v1/models",
            "https://generativelanguage.googleapis.com/v1beta/models",
        ])
