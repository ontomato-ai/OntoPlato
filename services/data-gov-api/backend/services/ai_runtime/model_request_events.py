"""User-safe model request lifecycle events for the unified AI runtime."""

from __future__ import annotations

import inspect
import re
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from app.log_config import get_logger
from services.ai_runtime.observability.redaction import redact_payload


logger = get_logger(__name__)

ModelRequestEventSink = Callable[[dict[str, Any]], Awaitable[Any] | Any]
_MODEL_REQUEST_EVENT_SINK: ContextVar[Optional[ModelRequestEventSink]] = ContextVar(
    "model_request_event_sink",
    default=None,
)

# 模型返回错误原文脱敏后用于用户可见展示的最大长度。
_PROVIDER_MESSAGE_MAX_CHARS = 240

#: `classify_model_request_error` 会产出的**模型请求失败码**（单一事实源）。
#: 用途：失败轮次不能把 provider 报错当成 AI 回复写进对话（见 ai_runtime._assistant_history_content）。
#: 改分类分支时必须同步这里。
MODEL_REQUEST_FAILURE_CODES = frozenset(
    {
        "model_idle_timeout",
        "first_response_timeout",
        "context_length_exceeded",
        "stream_interrupted",
        "authentication_failed",
        "protocol_incompatible",
        "rate_limited",
        "service_overloaded",
        "connection_failed",
        "invalid_response",
        "unknown_model_error",
    }
)


@dataclass(frozen=True)
class ModelRequestReason:
    code: str
    summary: str
    retryable: bool
    # 模型服务返回的 HTTP 状态码（可空；超时/连接类错误无状态码）。
    status_code: Optional[int] = None
    # 模型返回的具体错误内容（已脱敏、有界），供用户定位模型侧问题。
    provider_message: str = ""


def _safe_provider_message(exc: BaseException) -> str:
    """Extract a bounded, redacted provider error message for display.

    LiteLLM/OpenAI-compatible exceptions carry the provider's concrete error
    text in ``message`` (falling back to ``str(exc)``). We keep only a short,
    redacted excerpt so the user sees the real model error without leaking
    credentials or dumping a full response body into the timeline.
    """
    raw = ""
    current: Optional[BaseException] = exc
    visited: set[int] = set()
    for _ in range(5):
        if current is None or id(current) in visited:
            break
        visited.add(id(current))
        candidate = str(getattr(current, "message", "") or "").strip()
        if not candidate:
            candidate = str(current).strip()
        # 跳过纯类型名/空占位，优先取有业务含义的消息。
        if candidate and candidate.lower() not in {
            type(current).__name__.lower(),
            "none",
            "exception",
            "",
        }:
            raw = candidate
            break
        current = current.__cause__ or current.__context__
    if not raw:
        return ""
    redacted = " ".join(str(redact_payload(raw)).split())
    if len(redacted) > _PROVIDER_MESSAGE_MAX_CHARS:
        redacted = redacted[: _PROVIDER_MESSAGE_MAX_CHARS - 1] + "…"
    return redacted


def bind_model_request_event_sink(
    sink: ModelRequestEventSink,
) -> Token[Optional[ModelRequestEventSink]]:
    return _MODEL_REQUEST_EVENT_SINK.set(sink)


def reset_model_request_event_sink(
    token: Token[Optional[ModelRequestEventSink]],
) -> None:
    _MODEL_REQUEST_EVENT_SINK.reset(token)


async def emit_model_request_status(payload: dict[str, Any]) -> None:
    sink = _MODEL_REQUEST_EVENT_SINK.get()
    if sink is None:
        return
    event = {"event_type": "model_request_status", **dict(payload or {})}
    # 附加上下文压缩摘要（本轮模型调用前是否发生了裁剪/转存），
    # 供前端主对话流展示"已做上下文压缩"的用户可见提示（对齐 deepseek-harness）。
    context_compaction = _context_compaction_summary()
    if context_compaction is not None:
        event["context_compaction"] = context_compaction
    await _safe_emit(sink, event)
    # 首次 streaming（非重试的 recovered）时，额外发一次**持久**的
    # context_compaction 事件：它不走 model_request 的瞬态"移除"生命周期，
    # 而是作为独立 display 留在回复旁，供用户折叠查看（对齐 DSH 的 compaction 标记）。
    if context_compaction is not None and str(payload.get("state") or "") == "streaming":
        compaction_event = {
            "event_type": "context_compaction",
            **{
                key: event.get(key)
                for key in _COMPACTION_EVENT_PASSTHROUGH
                if event.get(key) is not None
            },
            **context_compaction,
        }
        await _safe_emit(sink, compaction_event)


_COMPACTION_EVENT_PASSTHROUGH: tuple[str, ...] = (
    "message_id",
    "conversation_id",
    "source_message_id",
    "parent_message_id",
    "project_id",
    "module",
    "stage",
    "sequence",
    "timestamp",
    "created_at",
)


async def _safe_emit(sink: ModelRequestEventSink, event: dict[str, Any]) -> None:
    try:
        result = sink(event)
        if inspect.isawaitable(result):
            await result
    except Exception as exc:  # Observability must not break the model request.
        logger.warning(
            "model_request_event_sink_failed error_type=%s",
            type(exc).__name__,
            exc_info=True,
        )


def _context_compaction_summary() -> dict[str, Any] | None:
    """Read the current turn's context-budget report and expose a user-facing
    compaction summary when the budget middleware actually pruned/offloaded."""
    try:
        from services.ai_runtime.context_budget import CURRENT_CONTEXT_BUDGET_REPORT

        budget = CURRENT_CONTEXT_BUDGET_REPORT.get()
    except Exception:  # pragma: no cover - defensive against import/contextvar drift
        return None
    if not isinstance(budget, dict):
        return None
    pruned = int(budget.get("pruned_tool_result_count") or 0)
    artifact_count = int(budget.get("artifact_count") or 0)
    offloaded = int(budget.get("offloaded_user_message_count") or 0)
    if pruned <= 0 and artifact_count <= 0 and offloaded <= 0:
        return None
    return {
        "pruned_tool_result_count": pruned,
        "artifact_count": artifact_count,
        "offloaded_user_message_count": offloaded,
        "saved_estimated_tokens": int(budget.get("saved_estimated_tokens") or 0),
    }


# ── 上下文超长（provider 侧）归一 ────────────────────────────────────────────
# provider 拒绝「上下文太长」时最常见的返回是 HTTP 400（有时 413），正文各式各样。
# 一旦被归成通用的「协议不兼容」，用户看到的就是一句和真实原因无关的报错，而且**不会**
# 触发自动压缩（用户 2026-09-29 反馈）。分类顺序对齐 deepseek-harness：
# 先判上下文超长，再落到通用 400/413（参考 packages/llm/llm/src/error.ts:54-89
# 的 CONTEXT_WINDOW_EXCEEDED 正则与 transport 里的判定顺序）。
_CONTEXT_OVERFLOW_PATTERNS: tuple[str, ...] = (
    r"context[\s_-](?:length|window)[\s_-](?:exceed(?:ed|s)?|overflow(?:ed)?|limit[\s_-]exceeded)",
    r"\b(?:request|prompt|input|messages?)\s+(?:is\s+|are\s+)?too\s+(?:large|long)\s+for\s+(?:(?:this|the)\s+)?(?:model(?:'s)?\s+)?context(?:\s+window)?\b",
    r"\b(?:input|prompt|request|messages?)\b.{0,40}\b(?:exceed(?:s|ed)?|overflows?|is\s+larger\s+than)\b.{0,40}\b(?:the\s+)?(?:model(?:'s)?\s+)?context(?:\s+(?:length|window))?\b",
    r"\b(?:maximum|max)\s+context\s+(?:length|window)\b",
    r"\b(?:input|prompt|request|messages?)\s+too\s+long\b",
    # "prompt is too long" / "input too long"：最常见的一类写法，不要求后面跟 context。
    r"\b(?:input|prompt|request|messages?)\s+(?:is\s+|are\s+)?too\s+(?:large|long)\b",
    r"\btoo\s+(?:large|long)\s+for\s+this\s+model\b",
    r"\breduce\s+the\s+length\s+of\s+the\s+(?:messages|prompt|input)\b",
    r"\bstring\s+too\s+long\b",
)
_CONTEXT_OVERFLOW_RE = re.compile("|".join(_CONTEXT_OVERFLOW_PATTERNS), re.IGNORECASE)

# provider 正文里「模型允许多少」的常见写法（用于把配置过大的窗口按实测收紧）。
_PROVIDER_CONTEXT_LIMIT_PATTERNS: tuple[str, ...] = (
    r"maximum\s+context\s+length\s+is\s+([\d,]+)\s*tokens",
    r"max(?:imum)?\s+context\s+(?:length|window)\s*(?:is|:)\s*([\d,]+)",
    r"context\s+(?:length|window)\s*(?:is|:)\s*([\d,]+)",
    r"supports?\s+(?:up\s+to\s+)?([\d,]+)\s*(?:tokens)?\s*(?:of\s+)?context",
    r"max_tokens\s*(?:is|:)\s*([\d,]+)",
)
# provider 正文里「这次请求实际多大」的常见写法。
_PROVIDER_PROMPT_TOKENS_PATTERNS: tuple[str, ...] = (
    r"(?:your\s+)?messages?\s+resulted\s+in\s+([\d,]+)\s*tokens",
    r"(?:your\s+)?(?:prompt|input|request)\s+(?:is|was|contains?|has)\s+([\d,]+)\s*tokens",
    r"([\d,]+)\s*tokens?\s+(?:in|for)\s+(?:your\s+)?(?:messages|prompt|input)",
)


@dataclass(frozen=True)
class ContextOverflowFacts:
    """从 provider 报错原文里能取到的上下文事实（取不到就是 None，不猜）。"""

    limit_tokens: Optional[int] = None
    prompt_tokens: Optional[int] = None
    raw_message: str = ""


def is_context_window_exceeded_error(exc: BaseException) -> bool:
    """判断异常链是否是「上下文超过模型上限」（含 provider 原始正文）。"""

    return bool(_CONTEXT_OVERFLOW_RE.search(_error_chain_text(exc)))


def parse_context_overflow_facts(exc: BaseException) -> ContextOverflowFacts:
    """解析 provider 报错里的模型上限与实际请求大小，用于自适应收紧预算。"""

    text = _error_chain_text(exc)

    def _first_match(patterns: tuple[str, ...]) -> Optional[int]:
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if not match:
                continue
            try:
                value = int(str(match.group(1)).replace(",", ""))
            except (TypeError, ValueError):
                continue
            if value > 0:
                return value
        return None

    over_limit_marker: Optional[int] = None
    # 「max_tokens is too large: N」这种描述的是单次输出上限，只有在同一句话里
    # 出现上下文措辞时才当成模型上限，避免把输出上限误当窗口。
    if "context" in text.lower():
        over_limit_marker = _first_match(_PROVIDER_CONTEXT_LIMIT_PATTERNS)
    return ContextOverflowFacts(
        limit_tokens=over_limit_marker,
        prompt_tokens=_first_match(_PROVIDER_PROMPT_TOKENS_PATTERNS),
        raw_message=_bounded_chain_text(exc),
    )


def _error_chain_text(exc: BaseException, *, max_depth: int = 5) -> str:
    """异常链（含 cause/context）的完整文本，用于正则分类。"""

    parts: list[str] = []
    current: Optional[BaseException] = exc
    visited: set[int] = set()
    for _ in range(max_depth):
        if current is None or id(current) in visited:
            break
        visited.add(id(current))
        candidate = str(getattr(current, "message", "") or "").strip()
        if not candidate:
            candidate = str(current).strip()
        if candidate:
            parts.append(candidate)
        current = current.__cause__ or current.__context__
    return "\n".join(parts)


def _bounded_chain_text(exc: BaseException, *, max_chars: int = 600) -> str:
    text = " ".join(_error_chain_text(exc).split())
    if len(text) > max_chars:
        return text[: max_chars - 1] + "…"
    return text


def classify_model_request_error(
    exc: BaseException,
    *,
    stream_started: bool,
) -> ModelRequestReason:
    model_timeout_code = str(getattr(exc, "model_timeout_code", "") or "")
    if model_timeout_code == "model_first_token_timeout":
        return ModelRequestReason(
            code="first_response_timeout",
            summary="等待模型首次有效响应超时",
            retryable=False,
        )
    if model_timeout_code == "model_idle_timeout":
        return ModelRequestReason(
            code="model_idle_timeout",
            summary="模型输出长时间没有进展",
            retryable=False,
        )
    status_codes: set[int] = set()
    first_status_code: Optional[int] = None
    type_names: set[str] = set()
    messages: list[str] = []
    current: Optional[BaseException] = exc
    visited: set[int] = set()
    for _ in range(5):
        if current is None or id(current) in visited:
            break
        visited.add(id(current))
        status_code = _error_status_code(current)
        if status_code is not None:
            status_codes.add(status_code)
            if first_status_code is None:
                first_status_code = status_code
        type_names.add(type(current).__name__.lower())
        messages.append(str(current).lower())
        current = current.__cause__ or current.__context__

    provider_message = _safe_provider_message(exc)
    message = " ".join(messages)

    def _reason(code: str, summary: str, retryable: bool) -> ModelRequestReason:
        return ModelRequestReason(
            code=code,
            summary=summary,
            retryable=retryable,
            status_code=first_status_code,
            provider_message=provider_message,
        )

    def _status_summary(fallback: str, pattern: str) -> str:
        # 有状态码时用「模型服务返回 HTTP xxx」的明确文案，否则回退旧文案。
        return pattern.format(first_status_code) if first_status_code else fallback

    if (
        "streamchunktimeouterror" in type_names
        or "no streaming chunk received" in message
    ):
        return _reason(
            "model_idle_timeout" if stream_started else "first_response_timeout",
            (
                "模型输出长时间没有进展"
                if stream_started
                else "等待模型首次有效响应超时"
            ),
            False,
        )
    # 上下文超长必须排在「连接中断」与通用 400/413 之前：它是**可恢复**的
    # （压缩后重试），归成 protocol_incompatible / stream_interrupted 就再也
    # 不会走压缩恢复路径（用户 2026-09-29 反馈的现场）。
    if is_context_window_exceeded_error(exc):
        return _reason(
            "context_length_exceeded",
            "本轮上下文超过模型可接受长度，正在自动压缩后重试",
            False,
        )

    if stream_started:
        return _reason("stream_interrupted", "生成过程中连接中断", False)

    if status_codes.intersection({401, 403}):
        return _reason(
            "authentication_failed",
            _status_summary("模型访问配置校验失败", "模型访问认证失败（HTTP {}）"),
            False,
        )
    if status_codes.intersection({400, 404, 405, 422}):
        return _reason(
            "protocol_incompatible",
            _status_summary(
                "当前模型服务的请求协议不兼容",
                "模型服务返回 HTTP {} 错误，请求未被接受",
            ),
            False,
        )
    if 429 in status_codes or "ratelimiterror" in type_names or "rate limit" in message:
        return _reason(
            "rate_limited",
            _status_summary("模型服务请求过多", "模型服务返回 HTTP {}（请求过多）"),
            True,
        )
    if status_codes.intersection({500, 502, 503, 504}) or any(
        marker in message
        for marker in ("service unavailable", "system_cpu_overloaded", "capacity limits")
    ):
        return _reason(
            "service_overloaded",
            _status_summary(
                "模型服务暂时繁忙",
                "模型服务返回 HTTP {} 错误（服务端异常）",
            ),
            True,
        )
    if status_codes.intersection({408, 425}) or type_names.intersection(
        {"apitimeouterror", "readtimeout", "timeouterror", "timeout"}
    ) or any(marker in message for marker in ("timed out", "timeout")):
        return _reason("first_response_timeout", "等待模型首次响应超时", True)
    if status_codes.intersection({409}) or type_names.intersection(
        {"apiconnectionerror", "connecterror", "connectionerror"}
    ) or any(
        marker in message
        for marker in (
            "connection refused",
            "connection reset",
            "connection terminated",
            "peer closed connection",
            "server disconnected",
        )
    ):
        return _reason("connection_failed", "无法连接模型服务", True)
    if any(
        marker in message
        for marker in ("invalid json", "invalid response", "response parse", "decode error")
    ):
        return _reason("invalid_response", "模型返回内容无法解析", False)
    return _reason("unknown_model_error", "模型请求未能完成", False)


def _error_status_code(exc: BaseException) -> Optional[int]:
    candidates = (
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    )
    for candidate in candidates:
        try:
            return int(candidate) if candidate is not None else None
        except (TypeError, ValueError):
            continue
    return None
