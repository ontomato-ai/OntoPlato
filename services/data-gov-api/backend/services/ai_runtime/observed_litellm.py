"""Observable LiteLLM LangChain adapter used by the unified Harness runtime."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Mapping
from typing import Any, AsyncIterator

from services.ai_runtime.litellm_config import prepare_litellm_environment

prepare_litellm_environment()

from langchain_litellm import ChatLiteLLM

from app.log_config import get_logger
from services.ai_runtime.model_request_events import (
    classify_model_request_error,
    emit_model_request_status,
)
from services.ai_runtime.reasoning_chat_openai import iterate_with_model_wait_logging
from services.ai_runtime.provider_message_content import (
    merge_system_messages,
    sanitize_langchain_messages,
)


logger = get_logger(__name__)


class ObservedChatLiteLLM(ChatLiteLLM):
    model_wait_log_interval_seconds: float = 15.0
    model_first_content_timeout_seconds: float = 300.0
    model_idle_timeout_seconds: float = 180.0
    reasoning_enabled: bool = True
    retry_backoff_base_seconds: float = 2.0
    retry_backoff_max_seconds: float = 30.0
    # 实际使用的模型档案 id（记账用；2026-10-08 会话级模型切换）。
    # 必须声明成字段：ChatLiteLLM 是 Pydantic 模型，动态赋值会抛
    # `object has no field ...`，被工厂的宽 except 吞掉后表现为"统一 LLM 配置不可用"
    # （真机踩过，见 docs/lessons/bugs.md 同日条目）。
    data_gov_model_config_id: int | None = None
    # 严格 OpenAI 兼容网关只接受一条、且必须在开头的 system 消息（SiliconFlow 的
    # Qwen 端点实测 400）。默认合并；个别网关若需要保留原形状，可在模型档案
    # config 里显式置 `merge_system_messages=false`。
    merge_system_messages: bool = True

    def _create_message_dicts(
        self,
        messages: list[Any],
        stop: list[str] | None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        payload, params = super()._create_message_dicts(
            sanitize_langchain_messages(messages),
            stop,
        )
        if self.merge_system_messages:
            payload = merge_system_messages(payload)
        return payload, params

    async def acompletion_with_retry(
        self,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Any:
        # Streaming retries are owned by _astream so every physical request is observable.
        try:
            if kwargs.get("stream"):
                response = await self.client.acompletion(**kwargs)
            else:
                response = await super().acompletion_with_retry(
                    run_manager=run_manager,
                    **kwargs,
                )
        except Exception as exc:
            overflow = _recoverable_overflow_error(exc, model=self)
            if overflow is None:
                raise
            raise overflow from exc
        if not hasattr(response, "__aiter__"):
            return response
        return _enriched_completion_stream(response)

    async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        max_retries = max(0, min(int(self.max_retries or 0), 5))
        retry_index = 0
        request_token = uuid.uuid4().hex
        model_request_id = f"mrq_{request_token[:12]}"
        diagnostic_id = f"MR-{request_token[:8].upper()}"
        request_started_at = time.perf_counter()

        def event_payload(*, state: str, phase: str, **extra: Any) -> dict[str, Any]:
            return {
                "model_request_id": model_request_id,
                "diagnostic_id": diagnostic_id,
                "state": state,
                "phase": phase,
                "attempt": retry_index + 1,
                "max_attempts": max_retries + 1,
                "retry_count": retry_index,
                "max_retries": max_retries,
                "waited_ms": round((time.perf_counter() - request_started_at) * 1000),
                "visibility": "user_safe",
                **extra,
            }

        while True:
            stream_started = False
            await emit_model_request_status(
                event_payload(state="waiting", phase="waiting_first_chunk")
            )

            async def emit_wait_heartbeat(wait_state: dict[str, Any]) -> None:
                await emit_model_request_status(
                    event_payload(
                        state="waiting",
                        phase=str(wait_state.get("phase") or "waiting_first_chunk"),
                        waited_ms=int(wait_state.get("waited_ms") or 0),
                        silence_ms=int(wait_state.get("silence_ms") or 0),
                        chunk_count=int(wait_state.get("chunk_count") or 0),
                    )
                )

            try:
                async for chunk in iterate_with_model_wait_logging(
                    super()._astream(*args, **kwargs),
                    wait_log_interval_seconds=self.model_wait_log_interval_seconds,
                    first_content_timeout_seconds=self.model_first_content_timeout_seconds,
                    idle_timeout_seconds=self.model_idle_timeout_seconds,
                    on_wait=emit_wait_heartbeat,
                ):
                    if not stream_started:
                        stream_started = True
                        await emit_model_request_status(
                            event_payload(
                                state="recovered" if retry_index else "streaming",
                                phase="streaming",
                            )
                        )
                    yield chunk
                await emit_model_request_status(
                    event_payload(state="completed", phase="completed")
                )
                return
            except Exception as exc:
                reason = classify_model_request_error(exc, stream_started=stream_started)
                if reason.code == "context_length_exceeded":
                    # 上下文超长是可恢复的：不发 failed、不走重试，改成抛
                    # ContextOverflowError（ContextBudgetExceededError 的子类），
                    # 让 DeepAgents 的摘要中间件压缩同一轮对话后**立即重试**，
                    # 用户不会看到 provider 的 400 原文（用户 2026-09-29 反馈）。
                    await emit_model_request_status(
                        event_payload(
                            state="compacting",
                            phase="context_overflow",
                            reason=_reason_payload(reason),
                            retryable=False,
                        )
                    )
                    overflow = _recoverable_overflow_error(exc, model=self)
                    if overflow is None:
                        raise
                    raise overflow from exc
                if (
                    stream_started
                    or retry_index >= max_retries
                    or not reason.retryable
                ):
                    await emit_model_request_status(
                        event_payload(
                            state="failed",
                            phase="streaming" if stream_started else "waiting_first_chunk",
                            reason=_reason_payload(reason),
                            retryable=reason.retryable,
                        )
                    )
                    _attach_model_request_correlation(
                        exc,
                        model_request_id=model_request_id,
                        diagnostic_id=diagnostic_id,
                        reason_code=reason.code,
                        reason_summary=reason.summary,
                        reason_status_code=reason.status_code,
                        reason_provider_message=reason.provider_message,
                    )
                    raise
                retry_index += 1
                # 指数退避：base * 2^(n-1)，受 max 封顶，配合「AI 运行策略」可配置，
                # 给偶发波动的大模型服务器留出恢复时间。
                base = max(0.0, float(self.retry_backoff_base_seconds))
                cap = max(base, float(self.retry_backoff_max_seconds))
                delay_seconds = min(base * (2 ** (retry_index - 1)), cap) if base > 0 else 0.0
                logger.warning(
                    "model_stream_retrying attempt=%s max_attempts=%s delay_ms=%s "
                    "error_type=%s status_code=%s",
                    retry_index + 1,
                    max_retries + 1,
                    round(delay_seconds * 1000),
                    type(exc).__name__,
                    _stream_error_status_code(exc) or "-",
                )
                await emit_model_request_status(
                    event_payload(
                        state="retrying",
                        phase="waiting_first_chunk",
                        next_delay_ms=round(delay_seconds * 1000),
                        reason=_reason_payload(reason),
                        retryable=True,
                    )
                )
                await asyncio.sleep(delay_seconds)


async def _enriched_completion_stream(stream: Any) -> AsyncIterator[Any]:
    async for chunk in stream:
        yield _inject_stream_finish_reason(chunk)


def _recoverable_overflow_error(exc: Exception, *, model: Any = None) -> Exception | None:
    """兼容旧名：恢复逻辑已抽到 `context_overflow_recovery`（便于单测）。"""

    from services.ai_runtime.context_overflow_recovery import recoverable_overflow_error

    return recoverable_overflow_error(exc, model=model)


def _inject_stream_finish_reason(chunk: Any) -> Any:
    """Keep LiteLLM choice termination metadata through LangChain conversion."""
    payload = _mapping(chunk)
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return chunk
    choice = _mapping(choices[0])
    finish_reason = choice.get("finish_reason") or choice.get("stop_reason")
    if not finish_reason:
        return chunk
    delta = _mapping(choice.get("delta"))
    if not delta:
        return chunk
    provider_fields = _mapping(delta.get("provider_specific_fields"))
    provider_fields["finish_reason"] = finish_reason
    if choice.get("stop_reason"):
        provider_fields["stop_reason"] = choice["stop_reason"]
    delta["provider_specific_fields"] = provider_fields
    choice["delta"] = delta
    enriched_choices = list(choices)
    enriched_choices[0] = choice
    payload["choices"] = enriched_choices
    return payload


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        return dict(dumped) if isinstance(dumped, Mapping) else {}
    return {}


def _is_retryable_stream_start_error(exc: Exception) -> bool:
    retryable_statuses = {408, 409, 425, 429, 500, 502, 503, 504}
    retryable_types = {
        "APIConnectionError",
        "APITimeoutError",
        "InternalServerError",
        "RateLimitError",
        "ReadTimeout",
        "ServiceUnavailableError",
        "TimeoutError",
    }
    retryable_markers = (
        "connection reset",
        "connection refused",
        "connection terminated",
        "peer closed connection",
        "rate limit",
        "server disconnected",
        "service unavailable",
        "system_cpu_overloaded",
        "timed out",
        "timeout",
    )
    current: BaseException | None = exc
    visited: set[int] = set()
    for _ in range(5):
        if current is None or id(current) in visited:
            break
        visited.add(id(current))
        status_code = _stream_error_status_code(current)
        if status_code in retryable_statuses:
            return True
        if type(current).__name__ in retryable_types:
            return True
        message = str(current).lower()
        if any(marker in message for marker in retryable_markers):
            return True
        current = current.__cause__ or current.__context__
    return False


def _stream_error_status_code(exc: BaseException) -> int | None:
    candidates = [
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ]
    for value in candidates:
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            continue
    return None


def _reason_payload(reason: Any) -> dict[str, Any]:
    """Serialize a ModelRequestReason into the user-visible event payload.

    status_code / provider_message 帮助前端把「模型服务返回 502 且具体报错」
    直接展示给用户，避免只看到笼统的「协议不兼容 / 暂时繁忙」。
    """
    payload = {
        "code": str(getattr(reason, "code", "") or "unknown_model_error"),
        "summary": str(getattr(reason, "summary", "") or "模型请求未能完成"),
    }
    status_code = getattr(reason, "status_code", None)
    if status_code is not None:
        payload["status_code"] = int(status_code)
    provider_message = str(getattr(reason, "provider_message", "") or "").strip()
    if provider_message:
        payload["provider_message"] = provider_message
    return payload


def _attach_model_request_correlation(
    exc: BaseException,
    *,
    model_request_id: str,
    diagnostic_id: str,
    reason_code: str,
    reason_summary: str,
    reason_status_code: int | None = None,
    reason_provider_message: str = "",
) -> None:
    for key, value in (
        ("model_request_id", model_request_id),
        ("model_request_diagnostic_id", diagnostic_id),
        ("model_request_reason_code", reason_code),
        ("model_request_reason_summary", reason_summary),
        ("model_request_status_code", reason_status_code),
        ("model_request_provider_message", reason_provider_message),
    ):
        try:
            setattr(exc, key, value)
        except Exception:
            continue
