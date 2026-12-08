from __future__ import annotations

import json
import time
from typing import Any, AsyncIterator, Dict, List

from langchain_openai import ChatOpenAI
from langchain_core.messages import AIMessage, ToolMessage

from app.log_config import get_logger
from app.schemas.ai_runtime_events import NormalizedRuntimeEvent, RuntimeLLMConfig
from services.ai_runtime.reasoning_chat_openai import ReasoningCompatibleChatOpenAI

from .base import BaseTransport

logger = get_logger(__name__)


class ChatCompletionsTransport(BaseTransport):
    """OpenAI Chat Completions API Transport。

    封装 langchain 的 ChatOpenAI，但通过 ProviderProfile 做参数改写，
    并将流式事件归一化为 NormalizedRuntimeEvent。
    """

    def api_mode(self) -> str:
        return "chat_completions"

    def _build_langchain_llm(
        self,
        llm_config: RuntimeLLMConfig,
        *,
        provider_profile: Any = None,
        tool_schemas: List[Dict[str, Any]] | None = None,
    ) -> ChatOpenAI:
        """构造带 provider-aware 参数的 ChatOpenAI 实例。"""
        top_level, extra_body = {}, {}
        if provider_profile is not None:
            top_level, extra_body = provider_profile.build_request_extras(llm_config)

        kwargs: Dict[str, Any] = {
            "model": llm_config.model,
            "api_key": llm_config.api_key,
            "base_url": llm_config.base_url,
            "streaming": True,
            "stream_usage": llm_config.stream_usage,
        }

        # temperature
        t = top_level.get("temperature", llm_config.temperature)
        if top_level.get("reasoning_effort") not in {None, "none"}:
            kwargs["temperature"] = None
        elif t is not None:
            kwargs["temperature"] = t

        # max_tokens
        mt = top_level.get("max_tokens") or top_level.get("max_completion_tokens")
        if mt is not None:
            kwargs["max_tokens"] = mt

        # timeout
        kwargs["timeout"] = llm_config.timeout_seconds or 60

        # stream_options / top_p 透传为 model_kwargs
        model_kwargs: Dict[str, Any] = {}
        if "stream_options" in top_level:
            model_kwargs["stream_options"] = top_level["stream_options"]
        if "top_p" in top_level:
            model_kwargs["top_p"] = top_level["top_p"]
        if "reasoning_effort" in top_level:
            kwargs["reasoning_effort"] = top_level["reasoning_effort"]

        # extra_body 合并
        if extra_body:
            kwargs["extra_body"] = dict(extra_body)

        if model_kwargs:
            kwargs["model_kwargs"] = model_kwargs

        # tool_choice: 当有 tools 时显式设置，确保模型调用 Tool
        if tool_schemas:
            kwargs["tool_choice"] = llm_config.tool_choice_mode or "auto"
            if llm_config.parallel_tool_calls is not None:
                model_kwargs.setdefault("parallel_tool_calls", llm_config.parallel_tool_calls)
            if model_kwargs:
                kwargs["model_kwargs"] = model_kwargs

        return ReasoningCompatibleChatOpenAI(**kwargs)

    async def build_request_kwargs(
        self,
        llm_config: RuntimeLLMConfig,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
        *,
        provider_profile: Any = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError(
            "ChatCompletionsTransport uses langchain ChatOpenAI internally; "
            "use stream_with_llm() instead of build_request_kwargs()."
        )

    async def normalize_stream_events(
        self,
        llm_config: RuntimeLLMConfig,
        stream: Any,
        *,
        conversation_id: str,
        provider_profile: Any = None,
    ) -> AsyncIterator[NormalizedRuntimeEvent]:
        """将 langchain ChatOpenAI 的 astream_events 流归一化。"""
        async for event in stream:
            kind = event.get("event", "")

            if kind == "on_chat_model_stream":
                chunk = event["data"]["chunk"]
                # 文本 token
                if hasattr(chunk, "content") and chunk.content:
                    text = chunk.content
                    if isinstance(text, str) and text:
                        yield NormalizedRuntimeEvent(
                            event_type="token",
                            conversation_id=conversation_id,
                            message_type="assistant_reply",
                            visibility="user_safe",
                            structured_payload={"token": text},
                        )

                # tool_call 参数增量
                if hasattr(chunk, "tool_call_chunks") and chunk.tool_call_chunks:
                    for tc in chunk.tool_call_chunks:
                        tc_dict = tc if isinstance(tc, dict) else {
                            "name": getattr(tc, "name", None),
                            "args": getattr(tc, "args", None),
                            "id": getattr(tc, "id", None),
                            "index": getattr(tc, "index", 0),
                        }
                        yield NormalizedRuntimeEvent(
                            event_type="tool_call_delta",
                            conversation_id=conversation_id,
                            message_type="tool_event",
                            visibility="user_safe",
                            structured_payload={"tool_call_chunk": tc_dict},
                        )

            elif kind == "on_chat_model_end":
                output = event["data"]["output"]
                if hasattr(output, "tool_calls") and output.tool_calls:
                    for tc in output.tool_calls:
                        tc_info = tc if isinstance(tc, dict) else {
                            "name": getattr(tc, "name", str(tc)),
                            "args": getattr(tc, "args", {}),
                            "id": getattr(tc, "id", ""),
                        }
                        yield NormalizedRuntimeEvent(
                            event_type="tool_call_planned",
                            conversation_id=conversation_id,
                            message_type="tool_event",
                            visibility="user_safe",
                            structured_payload={
                                "tool_key": tc_info.get("name", "unknown"),
                                "tool_args_preview": self._preview_tool_args(
                                    tc_info.get("args", {})
                                ),
                            },
                        )

            elif kind == "on_tool_end":
                output = event["data"]["output"]
                if isinstance(output, ToolMessage):
                    name = getattr(output, "name", "") or output.tool_call_id
                    content = getattr(output, "content", "")
                    is_error = (
                        content.startswith("Error:")
                        or content.startswith("\u9519\u8bef:")  # 错误
                        or "Traceback" in content[:100]
                    )
                    yield NormalizedRuntimeEvent(
                        event_type="tool_call_finished" if not is_error else "tool_call_failed",
                        conversation_id=conversation_id,
                        message_type="tool_event",
                        visibility="user_safe",
                        structured_payload={
                            "tool_key": name,
                            "result_preview": content[:300] if len(content) > 300 else content,
                            "status": "failed" if is_error else "success",
                            "summary": f"{name} \u6267\u884c{'失败' if is_error else '完成'}",
                        },
                    )

    async def normalize_response(
        self,
        llm_config: RuntimeLLMConfig,
        response: Any,
        *,
        conversation_id: str,
    ) -> List[NormalizedRuntimeEvent]:
        """非流式响应归一化。"""
        content = ""
        if hasattr(response, "content"):
            content = response.content or ""
        return [
            NormalizedRuntimeEvent(
                event_type="assistant_reply",
                conversation_id=conversation_id,
                message_type="assistant_reply",
                visibility="user_safe",
                structured_payload={"content": content},
            )
        ]

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _preview_tool_args(args: Any) -> Dict[str, Any]:
        """脱敏工具参数。"""
        if not isinstance(args, dict):
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    return {}
            else:
                return {}
        preview: Dict[str, Any] = {}
        for k, v in args.items():
            if isinstance(v, str) and len(v) > 100:
                preview[k] = v[:80] + "..."
            elif isinstance(v, list) and len(v) > 5:
                preview[k] = v[:5]
            else:
                preview[k] = v
        return preview
