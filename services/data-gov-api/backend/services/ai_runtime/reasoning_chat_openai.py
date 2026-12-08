"""LangChain OpenAI-compatible client that preserves provider reasoning fields."""

from __future__ import annotations

import asyncio
import inspect
import time
from contextlib import suppress
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI

from app.log_config import get_logger
from services.ai_runtime.provider_message_content import sanitize_langchain_messages


logger = get_logger(__name__)


class ModelStreamTimeoutError(TimeoutError):
    """A physical model stream exceeded an activity deadline."""

    def __init__(self, *, phase: str, timeout_seconds: float) -> None:
        self.phase = phase
        self.timeout_seconds = float(timeout_seconds)
        self.model_timeout_code = (
            "model_first_token_timeout"
            if phase == "waiting_first_content"
            else "model_idle_timeout"
        )
        summary = (
            "模型在限定时间内没有返回有效响应"
            if phase == "waiting_first_content"
            else "模型输出长时间没有进展"
        )
        super().__init__(f"{summary}（{self.timeout_seconds:g} 秒）")


def _chunk_has_content(chunk: Any) -> bool:
    message = getattr(chunk, "message", chunk)
    content = getattr(message, "content", None)
    if isinstance(content, str) and content:
        return True
    if isinstance(content, list) and content:
        return True
    additional_kwargs = getattr(message, "additional_kwargs", None)
    reasoning_content = (
        additional_kwargs.get("reasoning_content")
        if isinstance(additional_kwargs, dict)
        else None
    )
    return bool(
        reasoning_content
        or getattr(message, "reasoning_content", None)
        or getattr(message, "tool_call_chunks", None)
        or getattr(message, "tool_calls", None)
    )


async def iterate_with_model_wait_logging(
    stream: Any,
    *,
    wait_log_interval_seconds: float = 15.0,
    first_content_timeout_seconds: float | None = None,
    idle_timeout_seconds: float | None = None,
    on_wait: Callable[[dict[str, Any]], Awaitable[Any] | Any] | None = None,
) -> AsyncIterator[Any]:
    """Observe a model stream and cancel physical requests that stop progressing."""
    interval = max(float(wait_log_interval_seconds or 15.0), 0.01)
    first_content_timeout = (
        max(float(first_content_timeout_seconds), 0.01)
        if first_content_timeout_seconds is not None
        else None
    )
    idle_timeout = (
        max(float(idle_timeout_seconds), 0.01)
        if idle_timeout_seconds is not None
        else None
    )
    iterator = stream.__aiter__()
    started_at = time.perf_counter()
    last_chunk_at = started_at
    last_progress_at = started_at
    chunk_count = 0
    first_content_received = False
    pending: asyncio.Task | None = None
    completed = False
    try:
        while True:
            if pending is None:
                pending = asyncio.create_task(anext(iterator))
            now = time.perf_counter()
            activity_timeout = idle_timeout if first_content_received else first_content_timeout
            activity_started_at = last_progress_at if first_content_received else started_at
            remaining = (
                max(activity_timeout - (now - activity_started_at), 0.0)
                if activity_timeout is not None
                else None
            )
            wait_seconds = interval if remaining is None else min(interval, remaining)
            done, _ = await asyncio.wait({pending}, timeout=wait_seconds)
            if not done:
                now = time.perf_counter()
                if (
                    activity_timeout is not None
                    and now - activity_started_at >= activity_timeout
                ):
                    phase = "stream_idle" if first_content_received else "waiting_first_content"
                    logger.error(
                        "model_stream_timeout phase=%s timeout_seconds=%s chunks=%s",
                        phase,
                        activity_timeout,
                        chunk_count,
                    )
                    raise ModelStreamTimeoutError(
                        phase=phase,
                        timeout_seconds=activity_timeout,
                    )
                phase = (
                    "waiting_first_chunk"
                    if chunk_count == 0
                    else "waiting_first_content"
                    if not first_content_received
                    else "stream_silent"
                )
                now = time.perf_counter()
                logger.info(
                    "model_stream_waiting phase=%s waited_ms=%s silence_ms=%s chunks=%s",
                    phase,
                    max(round((now - started_at) * 1000), 1),
                    max(round((now - last_chunk_at) * 1000), 1),
                    chunk_count,
                )
                if on_wait is not None:
                    try:
                        callback_result = on_wait(
                            {
                                "phase": phase,
                                "waited_ms": max(round((now - started_at) * 1000), 1),
                                "silence_ms": max(round((now - last_chunk_at) * 1000), 1),
                                "chunk_count": chunk_count,
                            }
                        )
                        if inspect.isawaitable(callback_result):
                            await callback_result
                    except Exception:
                        logger.warning(
                            "model_stream_wait_callback_failed",
                            exc_info=True,
                        )
                continue
            try:
                chunk = pending.result()
            except StopAsyncIteration:
                completed = True
                break
            except Exception as exc:
                phase = "waiting_first_chunk" if chunk_count == 0 else "streaming"
                logger.exception(
                    "model_stream_failed phase=%s duration_ms=%s chunks=%s error_type=%s",
                    phase,
                    round((time.perf_counter() - started_at) * 1000),
                    chunk_count,
                    type(exc).__name__,
                )
                raise
            finally:
                pending = None

            chunk_count += 1
            last_chunk_at = time.perf_counter()
            if chunk_count == 1:
                logger.info(
                    "model_stream_first_chunk_received first_chunk_ms=%s",
                    round((last_chunk_at - started_at) * 1000),
                )
            if _chunk_has_content(chunk):
                last_progress_at = last_chunk_at
                if not first_content_received:
                    first_content_received = True
                    logger.info(
                        "model_stream_first_content_received first_content_ms=%s chunks=%s",
                        round((last_chunk_at - started_at) * 1000),
                        chunk_count,
                    )
            yield chunk
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            with suppress(asyncio.CancelledError):
                await pending
        if completed:
            logger.info(
                "model_stream_completed duration_ms=%s chunks=%s content_received=%s",
                round((time.perf_counter() - started_at) * 1000),
                chunk_count,
                str(first_content_received).lower(),
            )


async def _log_model_http_request(request: httpx.Request) -> None:
    request.extensions["datagov_log_started_at"] = time.perf_counter()
    logger.info(
        "model_http_request_sent method=%s host=%s path=%s",
        request.method,
        request.url.host or "-",
        request.url.path or "/",
    )


async def _log_model_http_response(response: httpx.Response) -> None:
    started_at = response.request.extensions.get("datagov_log_started_at")
    duration_ms = (
        round((time.perf_counter() - float(started_at)) * 1000)
        if isinstance(started_at, (int, float))
        else -1
    )
    log_method = logger.warning if response.status_code >= 400 else logger.info
    log_method(
        "model_http_response_headers_received status_code=%s duration_ms=%s host=%s path=%s",
        response.status_code,
        duration_ms,
        response.request.url.host or "-",
        response.request.url.path or "/",
    )


def build_observed_http_async_client(
    *,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(max(float(timeout_seconds or 60), 1.0)),
        transport=transport,
        event_hooks={
            "request": [_log_model_http_request],
            "response": [_log_model_http_response],
        },
    )


class ReasoningCompatibleChatOpenAI(ChatOpenAI):
    """Round-trip DeepSeek reasoning content across tool-calling turns."""

    model_wait_log_interval_seconds: float = 15.0
    model_first_content_timeout_seconds: float = 300.0
    model_idle_timeout_seconds: float = 180.0
    # Expose the configured display policy to the Harness event adapter.
    reasoning_enabled: bool = True
    # 实际使用的模型档案 id（记账用；2026-10-08 会话级模型切换）。
    # 必须声明成字段：LangChain 的 ChatOpenAI 是 Pydantic 模型，动态赋值会抛
    # `object has no field ...`（真机踩过，见 docs/lessons/bugs.md 同日条目）。
    data_gov_model_config_id: int | None = None

    async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        async for chunk in iterate_with_model_wait_logging(
            super()._astream(*args, **kwargs),
            wait_log_interval_seconds=self.model_wait_log_interval_seconds,
            first_content_timeout_seconds=self.model_first_content_timeout_seconds,
            idle_timeout_seconds=self.model_idle_timeout_seconds,
        ):
            yield chunk

    def _create_chat_result(
        self,
        response: dict | Any,
        generation_info: dict | None = None,
    ):
        result = super()._create_chat_result(response, generation_info)
        response_dict = response if isinstance(response, dict) else response.model_dump()
        choices = response_dict.get("choices") or []
        for generation, choice in zip(result.generations, choices):
            reasoning_content = (choice.get("message") or {}).get("reasoning_content")
            if reasoning_content is not None:
                generation.message.additional_kwargs["reasoning_content"] = reasoning_content
        return result

    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict,
        default_chunk_class: type,
        base_generation_info: dict | None,
    ):
        generation_chunk = super()._convert_chunk_to_generation_chunk(
            chunk,
            default_chunk_class,
            base_generation_info,
        )
        choices = chunk.get("choices") or chunk.get("chunk", {}).get("choices") or []
        reasoning_content = (
            (choices[0].get("delta") or {}).get("reasoning_content") if choices else None
        )
        if generation_chunk is not None and reasoning_content is not None:
            generation_chunk.message.additional_kwargs["reasoning_content"] = reasoning_content
        return generation_chunk

    def _get_request_payload(
        self,
        input_: Any,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> dict:
        source_messages = sanitize_langchain_messages(
            self._convert_input(input_).to_messages()
        )
        payload = super()._get_request_payload(source_messages, stop=stop, **kwargs)
        request_messages = payload.get("messages")
        if not isinstance(request_messages, list):
            return payload

        for source, request_message in zip(source_messages, request_messages):
            if not isinstance(source, AIMessage) or not isinstance(request_message, dict):
                continue
            reasoning_content = source.additional_kwargs.get("reasoning_content")
            if reasoning_content is not None:
                request_message["reasoning_content"] = reasoning_content
        return payload
