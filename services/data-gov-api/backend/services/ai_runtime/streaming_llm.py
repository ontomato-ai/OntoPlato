"""框架级 LLM 流式调用工具。

所有需要 LLM 的 tool adapter 统一调用 streaming_llm_chat()，
自动将每个 token 通过 runtime_progress_callback 推送到前端工具卡片，
实现流式显示 + 自动展开/收起。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


async def streaming_llm_chat(
    llm_manager: Any,
    request: Any,
    *,
    tool_key: str,
    progress_callback: Optional[Callable] = None,
    timeout_seconds: Optional[int] = None,
    first_token_notice_seconds: float = 30,
    first_token_notice_interval_seconds: float = 30,
) -> Any:
    """框架级 LLM 流式调用。

    - 有 progress_callback 时：流式调用 LLM，每个 token 通过 callback 推送到前端
    - 无 callback 时：普通非流式调用

    Args:
        llm_manager: LLMManager 实例
        request: LLMRequest
        tool_key: 当前工具名称（前端用于匹配工具卡片）
        progress_callback: runtime_progress_callback（async callable）
        timeout_seconds: 超时秒数；省略时使用当前选中模型槽位的 API 请求超时

    Returns:
        LLMResult
    """
    resolved_timeout_seconds = _resolve_timeout_seconds(
        llm_manager,
        request,
        timeout_seconds=timeout_seconds,
    )

    if not callable(progress_callback):
        try:
            return await asyncio.wait_for(llm_manager.chat(request), timeout=resolved_timeout_seconds)
        except asyncio.TimeoutError:
            return _timeout_result(request, timeout_seconds=resolved_timeout_seconds)

    first_token_seen = asyncio.Event()
    started_at = time.monotonic()

    async def _on_token(token: str):
        if not first_token_seen.is_set():
            first_token_seen.set()
            elapsed_ms = int((time.monotonic() - started_at) * 1000)
            try:
                usage = getattr(request, "metadata", None) or {}
                usage["first_token_latency_ms"] = elapsed_ms
            except Exception:
                pass
        await progress_callback({
            "type": "tool_llm_stream",
            "tool_key": tool_key,
            "delta": token,
        })

    async def _emit_first_token_wait_notice():
        notice_after = max(0.1, float(first_token_notice_seconds or 30))
        interval = max(1.0, float(first_token_notice_interval_seconds or notice_after))
        await asyncio.sleep(notice_after)
        while not first_token_seen.is_set():
            elapsed_seconds = int(time.monotonic() - started_at)
            await progress_callback({
                "type": "tool_execution_update",
                "tool_key": tool_key,
                "status": "running",
                "phase": "waiting_first_token",
                "message": f"模型仍在生成首包，已等待约 {elapsed_seconds} 秒",
                "progress_percent": 99,
            })
            await asyncio.sleep(interval)

    try:
        notice_task = asyncio.create_task(_emit_first_token_wait_notice())
        try:
            result = await asyncio.wait_for(
                llm_manager.stream_chat(request, on_token=_on_token),
                timeout=resolved_timeout_seconds,
            )
        finally:
            notice_task.cancel()
            try:
                await notice_task
            except asyncio.CancelledError:
                pass
        return result
    except asyncio.TimeoutError:
        return _timeout_result(request, timeout_seconds=resolved_timeout_seconds, streaming=True)
    except Exception:
        logger.exception("streaming_llm_chat failed for %s", tool_key)
        raise


def _timeout_result(request: Any, *, timeout_seconds: int, streaming: bool = False) -> Any:
    try:
        from utils.llm.manager import LLMResult

        return LLMResult(
            content="",
            provider="timeout",
            model="",
            usage={},
            latency_ms=float(timeout_seconds) * 1000,
            success=False,
            error=f"LLM call timed out after {timeout_seconds} seconds",
            raw_response={"timeout": True, "streaming": streaming},
        )
    except Exception:
        class _Result:
            content = ""
            provider = "timeout"
            model = ""
            usage = {}
            latency_ms = float(timeout_seconds) * 1000
            success = False
            error = f"LLM call timed out after {timeout_seconds} seconds"
            raw_response = {"timeout": True, "streaming": streaming}

        return _Result()


def _resolve_timeout_seconds(
    llm_manager: Any,
    request: Any,
    *,
    timeout_seconds: Optional[int],
) -> int:
    """Use the selected model's canonical timeout instead of a wrapper default."""
    candidate = timeout_seconds
    if candidate is None:
        resolver = getattr(llm_manager, "request_timeout_seconds", None)
        if callable(resolver):
            try:
                candidate = resolver(request)
            except Exception:
                logger.warning("Unable to resolve configured LLM timeout", exc_info=True)
    try:
        value = int(float(candidate))
    except (TypeError, ValueError, OverflowError):
        value = 300
    return max(30, min(value, 3600))
