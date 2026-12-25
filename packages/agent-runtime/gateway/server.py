"""The model gateway: one LiteLLM SDK process for every model call of this deployment.

It serves two planes on separate loopback ports. The data plane answers OpenAI's Chat, Responses and
Embeddings APIs plus Anthropic's Messages API for the models a lease allows; the control plane issues
and revokes leases and lists a connection's models. Only the runtime reaches the control plane, and
the sandbox that runs an engine reaches nothing but the data plane.

Client requests never choose the upstream: the model name must be in the lease, and its address, key,
timeout and retries come from the lease's entry. Anything a client sends under those names is dropped.
The model's output limit is enforced here too: a request without one gets it, a larger one is cut to it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import math
import os
import signal
import socket
import sys
from pathlib import Path
from typing import AsyncIterator

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "true")

import litellm
import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from egress import Call, PreviewCaptured, TICKET_HEADER, install
from leases import LeaseStore, Model
from redaction import RedactingFormatter
from litellm.llms.anthropic.messages.adapters.handler import LiteLLMMessagesToCompletionTransformationHandler
from litellm.llms.anthropic.messages.adapters.transformation import AnthropicAdapter
from litellm.responses.main import _will_bridge_to_chat_completions
from litellm.types.utils import is_litellm_owned_kwarg

litellm.drop_params = True
litellm.suppress_debug_info = True
litellm.telemetry = False
install()

log = logging.getLogger("gateway")

REASONING_FIELDS = frozenset({"reasoning_effort", "reasoning", "thinking"})
LEASE_FIELDS = frozenset({
    "model", "api_key", "api_base", "base_url", "api_version", "api_type", "custom_llm_provider",
    "headers", "extra_headers", "timeout", "request_timeout", "max_retries", "num_retries", "dimensions",
})
_PROVIDER_DEFAULTS_PATH = Path(__file__).resolve().parents[2] / "contracts" / "src" / "model-provider-defaults.json"
DEFAULT_API_BASES: dict[str, str] = json.loads(_PROVIDER_DEFAULTS_PATH.read_text(encoding="utf-8"))
PROVIDER_AUTH_ERROR_CODE = "MODEL_PROVIDER_AUTH_REJECTED"
PROVIDER_AUTH_ERROR_MESSAGE = (
    "Model provider rejected authentication. Check the API key, API base URL, and model access in model settings."
)


def default_api_base(provider: str) -> str | None:
    return DEFAULT_API_BASES.get(provider)


def resolve_api_base(provider: str, api_base: object) -> str | None:
    if isinstance(api_base, str) and api_base.strip():
        return api_base.strip()
    return default_api_base(provider)


def is_provider_auth_error(error: BaseException) -> bool:
    status = getattr(error, "status_code", None)
    return (
        status in (401, 403)
        or isinstance(error, (litellm.AuthenticationError, litellm.PermissionDeniedError))
    )


class GatewayError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def error_body(error: BaseException) -> dict:
    if is_provider_auth_error(error):
        return {"error": {
            "message": PROVIDER_AUTH_ERROR_MESSAGE,
            "type": type(error).__name__,
            "code": PROVIDER_AUTH_ERROR_CODE,
        }}
    status = getattr(error, "status_code", None)
    return {"error": {
        "message": str(error),
        "type": type(error).__name__,
        "code": getattr(error, "code", None) or (f"HTTP_{status}" if status else "GATEWAY_ERROR"),
    }}


def error_status(error: BaseException) -> int:
    if is_provider_auth_error(error):
        return 502
    status = getattr(error, "status_code", None)
    return status if isinstance(status, int) and 400 <= status < 600 else 502


def failure(error: BaseException) -> JSONResponse:
    log.warning("model call failed: %s", error)
    return JSONResponse(error_body(error), status_code=error_status(error))


def dump(value: object) -> object:
    return value.model_dump() if hasattr(value, "model_dump") else value


def payload(value: object) -> str:
    return json.dumps(dump(value))


def sse(data: str) -> bytes:
    return f"data: {data}\n\n".encode()


def authorized(request: Request) -> Model:
    """The lease's entry for the model this request names."""
    header = request.headers.get("authorization") or ""
    if not header.startswith("Bearer "):
        raise GatewayError(401, "A model lease token is required")
    lease = request.app.state.leases.by_token(header[len("Bearer "):])
    if lease is None:
        raise GatewayError(401, "Unknown or revoked model lease")
    return lease


def leased_model(lease, body: dict) -> Model:
    name = body.get("model")
    model = lease.models.get(name) if isinstance(name, str) else None
    if model is None:
        raise GatewayError(400, f"The lease does not include the model {name!r}")
    return model


# The request fields that bound one call's output, per API; the first is filled in when none is sent.
OUTPUT_LIMITS = {
    "chat": ("max_tokens", "max_completion_tokens"),
    "responses": ("max_output_tokens",),
    "messages": ("max_tokens",),
}


def call_params(model: Model, body: dict, stream: bool, output_limits: tuple[str, ...]) -> dict:
    has_plan = "reasoning_plan" in model.model_info
    protected = LEASE_FIELDS | REASONING_FIELDS if has_plan else LEASE_FIELDS

    def forward_fields(fields: dict) -> dict:
        return {key: value for key, value in fields.items()
                if key not in protected and not is_litellm_owned_kwarg(key)}

    forwarded = forward_fields(body)
    if has_plan and isinstance(forwarded.get("output_config"), dict):
        output_config = {key: value for key, value in forwarded["output_config"].items() if key != "effort"}
        if output_config:
            forwarded["output_config"] = output_config
        else:
            forwarded.pop("output_config")
    extra = forwarded.get("extra_body")
    if extra is not None:
        if not isinstance(extra, dict):
            raise GatewayError(400, "extra_body must be a JSON object")
        forwarded["extra_body"] = forward_fields(extra)

    params = {key: value for key, value in model.litellm_params.items() if value is not None}
    prefix, _, _ = str(params["model"]).partition("/")
    resolved_base = resolve_api_base(prefix, params.get("api_base"))
    if resolved_base is not None:
        params["api_base"] = resolved_base
    params.update(forwarded)
    params["stream"] = stream
    limit = model.model_info.get("max_output_tokens")
    if isinstance(limit, int):
        sent = [key for key in output_limits if params.get(key) is not None]
        for key in sent:
            requested = params[key]
            params[key] = min(requested, limit) if isinstance(requested, int) else limit
        if not sent:
            params[output_limits[0]] = limit
    return params


def embedding_params(model: Model, body: dict) -> dict:
    params = {key: value for key, value in model.litellm_params.items() if value is not None}
    prefix, _, upstream = str(params["model"]).partition("/")
    resolved_base = resolve_api_base(prefix, params.get("api_base"))
    if resolved_base is not None:
        params["api_base"] = resolved_base
    # LiteLLM routes these providers' embedding endpoints through the OpenAI-compatible handler.
    if prefix in ("custom_openai", "bigmodel"):
        params["model"] = f"openai/{upstream}"
    params["input"] = body.get("input")
    if model.model_info.get("dimensions") is not None and model.model_info.get("send_dimensions", True):
        params["dimensions"] = model.model_info["dimensions"]
        # LiteLLM's OpenAI path drops dimensions for arbitrary model IDs unless explicitly allowed.
        if prefix in ("openai", "custom_openai", "bigmodel"):
            params["allowed_openai_params"] = ["dimensions"]
    return params


async def first_chunk(iterator: AsyncIterator) -> object | None:
    try:
        return await iterator.__anext__()
    except StopAsyncIteration:
        return None


def event_frame(event: dict) -> bytes:
    name = getattr(event.get("type"), "value", event.get("type"))
    return f"event: {name}\n".encode() + sse(json.dumps(event))


async def close(iterator: object) -> None:
    closer = getattr(iterator, "aclose", None)
    if closer is not None:
        await closer()


async def acreate_messages(**params):
    # Use LiteLLM's chat-bridged Anthropic Messages adapter rather than litellm.anthropic.messages.acreate:
    # in LiteLLM 1.110.2, the native and Responses-bridged streaming iterators unconditionally import
    # litellm.proxy (fastapi, orjson, soundfile, backoff, redis), which is excluded from the SDK-only image.
    # Routing through litellm.acompletion also aligns every provider's upstream endpoint with reasoning_plan.
    params["_is_async"] = True
    return await LiteLLMMessagesToCompletionTransformationHandler.anthropic_messages_handler(**params)


INVOKE = {
    "chat": litellm.acompletion,
    "responses": litellm.aresponses,
    "messages": acreate_messages,
}


def prepare(model: Model, body: dict, api: str) -> tuple[dict, Call]:
    downstream_stream = bool(body.get("stream"))
    info = model.model_info
    upstream_stream = downstream_stream and info.get("response_mode", "stream") != "complete"
    params = call_params(model, body, upstream_stream, OUTPUT_LIMITS[api])
    if api == "messages":
        if not isinstance(params.get("messages"), list):
            raise GatewayError(400, "messages is required")
        if not isinstance(params.get("max_tokens"), int):
            raise GatewayError(400, "max_tokens is required")
    plan = None
    if "reasoning_plan" in info:
        _, provider, _, api_base = litellm.get_llm_provider(model=params["model"], api_base=params.get("api_base"))
        endpoint = (
            {"anthropic": "anthropic-messages", "gemini": "google-generate-content"}
            .get(provider, "openai-chat-completions")
        )
        if api == "responses" and not _will_bridge_to_chat_completions(
            params["model"], provider, False, info, api_base,
        ):
            endpoint = "openai-responses"
        plan = info["reasoning_plan"][endpoint]
        if "error" in plan:
            log.info("%s: selected %s, sending no request", endpoint, plan["selected"])
            raise GatewayError(400, plan["error"])
        if plan["kind"] != "omit" and plan["selected"] != plan["actual"]:
            log.info("%s: selected %s, sending %s", endpoint, plan["selected"], plan["actual"])
        if plan["kind"] == "standard":
            if api == "responses":
                params["reasoning"] = {"effort": plan["actual"]}
            else:
                params["reasoning_effort"] = plan["actual"]
            if "levels" in plan:
                params["model_info"] = {"reasoning_effort_levels": plan["levels"]}
    wire = plan if plan and plan["kind"] == "wire" else None
    call = Call(
        wire, info.get("additional_request_parameters"),
        selected=plan.get("selected", "default") if plan else None,
        actual=plan.get("actual") if plan else None,
    )
    call.tag_headers(params)
    return params, call


def chat_terminal_chunks(response: dict):
    base = {key: value for key, value in response.items() if key not in {"object", "choices", "usage"}}
    first, ending = [], []
    for choice in response.get("choices", []):
        delta = {key: value for key, value in choice.items() if key not in {"message", "finish_reason"}}
        delta["delta"] = choice.get("message") or {}
        delta["finish_reason"] = None
        first.append(delta)
        ending.append({"index": choice.get("index", 0), "delta": {}, "finish_reason": choice.get("finish_reason")})
    yield {**base, "object": "chat.completion.chunk", "choices": first}
    yield {**base, "object": "chat.completion.chunk", "choices": ending}
    if response.get("usage") is not None:
        yield {**base, "object": "chat.completion.chunk", "choices": [], "usage": response["usage"]}


def responses_terminal_events(response: dict):
    created = {**response, "status": "in_progress", "output": []}
    yield {"type": "response.created", "response": created}
    for output_index, item in enumerate(response.get("output", [])):
        added = dict(item)
        if "status" in added:
            added["status"] = "in_progress"
        yield {"type": "response.output_item.added", "output_index": output_index, "item": added}
        if item.get("type") == "message":
            for content_index, part in enumerate(item.get("content", [])):
                if part.get("type") == "output_text":
                    yield {
                        "type": "response.output_text.delta", "output_index": output_index,
                        "content_index": content_index, "item_id": item.get("id"), "delta": part.get("text", ""),
                    }
        yield {"type": "response.output_item.done", "output_index": output_index, "item": item}
    yield {"type": "response.completed", "response": response}


def messages_terminal_events(response: dict):
    usage = response.get("usage") or {}
    start_usage = {**usage, "output_tokens": 0} if usage else {"input_tokens": 0, "output_tokens": 0}
    start = {**response, "content": [], "stop_reason": None, "stop_sequence": None, "usage": start_usage}
    yield {"type": "message_start", "message": start}
    for index, block in enumerate(response.get("content") or []):
        block_type = block.get("type")
        if block_type == "text":
            yield {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}}
            text = block.get("text", "")
            if text:
                yield {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": text}}
        elif block_type == "thinking":
            yield {"type": "content_block_start", "index": index, "content_block": {"type": "thinking", "thinking": ""}}
            thinking = block.get("thinking", "")
            if thinking:
                yield {
                    "type": "content_block_delta", "index": index,
                    "delta": {"type": "thinking_delta", "thinking": thinking},
                }
            signature = block.get("signature")
            if signature:
                yield {
                    "type": "content_block_delta", "index": index,
                    "delta": {"type": "signature_delta", "signature": signature},
                }
        elif block_type in ("tool_use", "server_tool_use"):
            yield {"type": "content_block_start", "index": index, "content_block": {**block, "input": {}}}
            yield {
                "type": "content_block_delta", "index": index,
                "delta": {"type": "input_json_delta", "partial_json": json.dumps(block.get("input", {}))},
            }
        else:
            yield {"type": "content_block_start", "index": index, "content_block": block}
        yield {"type": "content_block_stop", "index": index}
    yield {
        "type": "message_delta",
        "delta": {"stop_reason": response.get("stop_reason"), "stop_sequence": response.get("stop_sequence")},
        "usage": usage or {"output_tokens": 0},
    }
    yield {"type": "message_stop"}


def terminal_stream(result: object, api: str) -> StreamingResponse:
    response = dump(result)

    async def frames() -> AsyncIterator[bytes]:
        if api == "chat":
            for chunk in chat_terminal_chunks(response):
                yield sse(json.dumps(chunk))
            yield sse("[DONE]")
        elif api == "responses":
            for event in responses_terminal_events(response):
                yield event_frame(event)
        else:
            for event in messages_terminal_events(response):
                yield event_frame(event)

    return StreamingResponse(frames(), media_type="text/event-stream")


async def complete(request: Request, api: str) -> Response:
    body = await request.json()
    model = leased_model(authorized(request), body)
    params, call = prepare(model, body, api)
    is_chat = api == "chat"
    invoke = INVOKE[api]
    downstream_stream = bool(body.get("stream"))
    try:
        with call.active():
            result = await invoke(**params)
            if not downstream_stream:
                call.check()
                return JSONResponse(dump(result))
            if not params["stream"]:
                call.check()
                return terminal_stream(result, api)
            head = []
            try:  # Close lazy provider streams that fail before opening the response.
                chunk = await first_chunk(result)
                if chunk is not None:
                    head.append(chunk)
                    if api == "messages":
                        # AnthropicSSEStream emits synthetic message_start before reading a lazy upstream stream.
                        nxt = await first_chunk(result)
                        if nxt is not None:
                            head.append(nxt)
                if api == "messages" and result.stream_failure is not None:
                    raise result.stream_failure
                call.check()
            except BaseException:
                await close(result)
                raise
    except Exception as error:  # noqa: BLE001 - before the first frame a status is still possible
        return failure(error)

    if is_chat:
        frame = lambda chunk: sse(payload(chunk))
    elif api == "responses":
        frame = lambda chunk: event_frame(chunk.model_dump())
    else:
        frame = lambda chunk: chunk

    async def frames() -> AsyncIterator[bytes]:
        try:
            for chunk in head:
                yield frame(chunk)
            while True:
                with call.active():
                    chunk = await first_chunk(result)
                if api == "messages" and result.stream_failure is not None:
                    raise result.stream_failure
                if chunk is None:
                    break
                yield frame(chunk)
        except Exception as error:  # noqa: BLE001 - the stream has started; report inside it
            log.warning("%s stream broke: %s", api, error)
            yield sse(payload(error_body(error))) if is_chat else event_frame({"type": "error", **error_body(error)})
        finally:
            with call.active():
                await close(result)
        if is_chat:
            yield sse("[DONE]")

    return StreamingResponse(frames(), media_type="text/event-stream")


async def chat(request: Request) -> Response:
    return await complete(request, "chat")


async def responses(request: Request) -> Response:
    return await complete(request, "responses")


async def messages(request: Request) -> Response:
    return await complete(request, "messages")


async def count_tokens(request: Request) -> Response:
    body = await request.json()
    model = leased_model(authorized(request), body)
    raw_messages = body.get("messages")
    if not isinstance(raw_messages, list) or not raw_messages:
        raise GatewayError(400, "messages must be a non-empty JSON array")
    upstream_model = str(model.litellm_params["model"])
    countable = {key: body[key] for key in ("messages", "system", "tools", "tool_choice") if key in body}
    translated = AnthropicAdapter().translate_completion_input_params({
        **countable, "model": upstream_model, "max_tokens": 1,
    })
    tool_choice = translated.get("tool_choice")
    count = litellm.token_counter(
        model=upstream_model,
        messages=translated.get("messages"),
        tools=translated.get("tools"),
        tool_choice=tool_choice if isinstance(tool_choice, dict) else None,
    )
    return JSONResponse({"input_tokens": count})


async def embeddings(request: Request) -> Response:
    body = await request.json()
    model = leased_model(authorized(request), body)
    call = Call(None, model.model_info.get("additional_request_parameters"))
    params = embedding_params(model, body)
    call.tag_headers(params)
    try:
        with call.active():
            response = await litellm.aembedding(**params)
            call.check()
    except Exception as error:  # noqa: BLE001
        return failure(error)
    return JSONResponse(response.model_dump())


async def transcriptions(request: Request) -> Response:
    lease = authorized(request)
    body = await request.json()
    model = leased_model(lease, body)
    if model.model_info.get("mode") != "transcription":
        raise GatewayError(400, "The lease does not allow transcription")
    wav = body.get("wav")
    if not isinstance(wav, str) or len(wav) > 2_570_000:
        raise GatewayError(400, "Invalid transcription input")
    try:
        audio = base64.b64decode(wav, validate=True)
    except (ValueError, binascii.Error):
        raise GatewayError(400, "Invalid WAV encoding") from None
    if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise GatewayError(400, "Invalid WAV file")
    params = model.litellm_params
    base = str(params["api_base"]).rstrip("/")
    call = Call(None, None)
    try:
        async with httpx.AsyncClient(timeout=float(params["timeout"])) as client:
            with call.active():
                reply = await client.post(base + "/audio/transcriptions",
                    headers={"Authorization": f"Bearer {params['api_key']}", TICKET_HEADER: call.ticket},
                    data={"model": str(params["model"]).partition("/")[2], "response_format": "json"},
                    files={"file": ("segment.wav", audio, "audio/wav")})
            call.check()
        reply.raise_for_status()
        result = reply.json()
        if isinstance(result, dict) and isinstance(result.get("text"), str) and len(result["text"]) <= 16_000:
            return JSONResponse({"text": result["text"]})
        raise GatewayError(502, "Invalid transcription response")
    except Exception as error:  # Do not expose upstream bodies or media in gateway logs.
        if isinstance(error, GatewayError):
            raise
        if is_provider_auth_error(error) or isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (401, 403):
            raise GatewayError(502, PROVIDER_AUTH_ERROR_MESSAGE) from None
        if isinstance(error, httpx.HTTPStatusError):
            raise GatewayError(502, f"Transcription provider returned HTTP {error.response.status_code}") from None
        raise GatewayError(502, "Transcription provider did not return a usable result") from None


async def rerank(request: Request) -> Response:
    body = await request.json()
    model = leased_model(authorized(request), body)
    if model.model_info.get("mode") != "rerank":
        raise GatewayError(400, "The leased model is not a reranker")
    query, documents = body.get("query"), body.get("documents")
    if not isinstance(query, str) or not query.strip() or not isinstance(documents, list) \
            or not documents or len(documents) > 50 or any(not isinstance(item, str) for item in documents):
        raise GatewayError(400, "Rerank requires a query and 1 to 50 text documents")
    params = model.litellm_params
    base = resolve_api_base(str(params["model"]).partition("/")[0], params.get("api_base"))
    if not base:
        raise GatewayError(400, "Reranker API base URL is not configured")
    endpoint = base.rstrip("/")
    if not endpoint.endswith("/v1"):
        endpoint += "/v1"
    endpoint += "/rerank"
    headers = {"Authorization": f"Bearer {params['api_key']}", "Content-Type": "application/json",
               **(params.get("extra_headers") or {})}
    call = Call(None, model.model_info.get("additional_request_parameters"))
    headers[TICKET_HEADER] = call.ticket
    payload_value = {"model": str(params["model"]).partition("/")[2], "query": query, "documents": documents}
    try:
        async with httpx.AsyncClient(timeout=float(params.get("timeout", 300))) as client:
            with call.active():
                response = await client.post(endpoint, headers=headers, json=payload_value)
            call.check()
        response.raise_for_status()
        data = response.json()
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise GatewayError(502, "Reranker returned an invalid results list")
        normalized = []
        for row in results:
            if not isinstance(row, dict) or not isinstance(row.get("index"), int) \
                    or not 0 <= row["index"] < len(documents):
                raise GatewayError(502, "Reranker returned an invalid candidate index")
            score = row.get("relevance_score", row.get("score"))
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1:
                raise GatewayError(502, "Reranker returned an invalid relevance score")
            if any(item["index"] == row["index"] for item in normalized):
                raise GatewayError(502, "Reranker returned a duplicate candidate index")
            normalized.append({"index": row["index"], "relevance_score": score})
        return JSONResponse({"results": normalized})
    except Exception as error:  # noqa: BLE001
        return failure(error)


async def preview(request: Request) -> Response:
    body = await request.json()
    model = Model(**body["entry"])
    api = body["api"]
    example = "Preview"
    if api == "embeddings":
        params = embedding_params(model, {"input": [example]})
        call = Call(None, model.model_info.get("additional_request_parameters"))
        invoke = litellm.aembedding
    else:
        sample = {"messages": [{"role": "user", "content": example}]} if api == "chat" else {"input": example}
        params, call = prepare(model, sample, api)
        invoke = litellm.acompletion if api == "chat" else litellm.aresponses
    params.pop("extra_headers", None)
    params.update(api_key="preview-key", max_retries=0)
    call.preview = True
    call.tag_headers(params)
    try:
        with call.active():
            await invoke(**params)
            call.check()
    except PreviewCaptured:
        return JSONResponse(call.projection)
    except Exception as error:
        raise GatewayError(502, "The model request could not be encoded for preview") from error


async def issue_lease(request: Request) -> Response:
    body = await request.json()
    models = {name: Model(**entry) for name, entry in body["models"].items()}
    lease = request.app.state.leases.issue(models)
    return JSONResponse({"id": lease.id, "token": lease.token})


async def replace_lease(request: Request) -> Response:
    body = await request.json()
    models = {name: Model(**entry) for name, entry in body["models"].items()}
    try:
        request.app.state.leases.replace(request.path_params["id"], models)
    except KeyError:
        raise GatewayError(404, "Unknown or revoked model lease")
    return Response(status_code=204)


async def revoke_lease(request: Request) -> Response:
    request.app.state.leases.revoke(request.path_params["id"])
    return Response(status_code=204)


async def discover(request: Request) -> Response:
    body = await request.json()
    connection = body["connection"]
    provider = connection["provider"]
    api_base = resolve_api_base(provider, connection.get("apiBase"))
    # LiteLLM's GeminiModelInfo.get_models appends /{api_version}/models (e.g. /v1beta/models) to api_base.
    if provider == "gemini" and api_base is not None:
        trimmed = api_base.rstrip("/")
        api_base = trimmed[:-len("/v1beta")] if trimmed.endswith("/v1beta") else trimmed
    # All model calls are async; listing models is the only sync call and runs in to_thread without patches.
    try:
        names = await asyncio.to_thread(
            litellm.get_valid_models,
            custom_llm_provider="openai" if provider == "custom_openai" else provider,
            api_base=api_base,
            api_key=connection["apiKey"],
            check_provider_endpoint=True,
        )
    except Exception as error:  # noqa: BLE001
        return failure(error)
    if names is None:
        raise GatewayError(502, "The provider returned no model list")
    return JSONResponse({"models": [{"id": name} for name in names]})


def refuse(request: Request, error: Exception) -> JSONResponse:
    return JSONResponse(error_body(error), status_code=error.status)


def app(routes: list, store: LeaseStore) -> Starlette:
    application = Starlette(routes=routes, exception_handlers={GatewayError: refuse})
    application.state.leases = store
    return application


DATA = [
    Route("/v1/chat/completions", chat, methods=["POST"]),
    Route("/v1/responses", responses, methods=["POST"]),
    Route("/v1/messages", messages, methods=["POST"]),
    Route("/v1/messages/count_tokens", count_tokens, methods=["POST"]),
    Route("/v1/embeddings", embeddings, methods=["POST"]),
    Route("/v1/audio/transcriptions", transcriptions, methods=["POST"]),
    Route("/v1/rerank", rerank, methods=["POST"]),
]
CONTROL = [
    Route("/leases", issue_lease, methods=["POST"]),
    Route("/leases/{id}", replace_lease, methods=["PUT"]),
    Route("/leases/{id}", revoke_lease, methods=["DELETE"]),
    Route("/discover", discover, methods=["POST"]),
    Route("/preview", preview, methods=["POST"]),
]


def listening() -> socket.socket:
    handle = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    handle.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    handle.bind(("127.0.0.1", 0))
    handle.listen(2048)
    return handle


async def serve(routes: list, store: LeaseStore, handle: socket.socket) -> uvicorn.Server:
    server = uvicorn.Server(uvicorn.Config(app(routes, store), log_config=None, lifespan="off"))
    asyncio.get_running_loop().create_task(server.serve(sockets=[handle]))
    while not server.started:
        await asyncio.sleep(0.01)
    return server


def configure_logging(stream=None, level: int = logging.INFO) -> logging.Handler:
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(RedactingFormatter("gateway %(levelname)s %(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    return handler


async def main() -> None:
    configure_logging()
    store = LeaseStore()
    control, data = listening(), listening()
    servers = [
        await serve(CONTROL, store, control),
        await serve(DATA, store, data),
    ]
    print(json.dumps({"control": control.getsockname()[1], "data": data.getsockname()[1]}), flush=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for received in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(received, stop.set)
    await stop.wait()
    for server in servers:
        await server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
