"""Responses API Transport — 统一 Responses 风格传输骨架。

api_mode = "responses"，为后续支持更强 reasoning/tool orchestration 的模型预留。

当前为骨架实现：定义接口 + normalize 逻辑框架。
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Dict, List

from app.log_config import get_logger
from app.schemas.ai_runtime_events import NormalizedRuntimeEvent, RuntimeLLMConfig
from services.ai_runtime.reasoning import build_reasoning_request_options

from .base import BaseTransport

logger = get_logger(__name__)


class ResponsesTransport(BaseTransport):
    """Responses API Transport（骨架）。"""

    def api_mode(self) -> str:
        return "responses"

    async def build_request_kwargs(
        self,
        llm_config: RuntimeLLMConfig,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
        *,
        provider_profile: Any = None,
    ) -> Dict[str, Any]:
        """构建 Responses API 请求参数。

        Responses API 使用 input（而非 messages），格式：
        {
            "model": "...",
            "input": [{"role": "...", "content": "..."}],
            "tools": [...],
            "reasoning": {"effort": "medium"},
            "max_output_tokens": 4096,
            "stream": true,
        }
        """
        kwargs: Dict[str, Any] = {
            "model": llm_config.model,
            "input": messages,
            "stream": True,
        }

        if tools:
            kwargs["tools"] = tools
        if llm_config.max_output_tokens:
            kwargs["max_output_tokens"] = llm_config.max_output_tokens
        reasoning = build_reasoning_request_options(
            model_name=llm_config.model,
            base_url=llm_config.base_url,
            configured_effort=llm_config.reasoning_effort,
            enabled=llm_config.reasoning_enabled,
        )
        if reasoning.responses_reasoning:
            kwargs["reasoning"] = dict(reasoning.responses_reasoning)
            if llm_config.reasoning_budget_tokens:
                kwargs["reasoning"]["max_output_tokens"] = llm_config.reasoning_budget_tokens

        if llm_config.temperature is not None and not reasoning.omit_sampling_parameters:
            kwargs["temperature"] = llm_config.temperature

        # Provider Profile final rewrite
        if provider_profile is not None:
            top_level, extra_body = provider_profile.build_request_extras(llm_config)
            kwargs.update(top_level)
            if extra_body:
                kwargs.setdefault("extra_body", {}).update(extra_body)

        return kwargs

    async def normalize_stream_events(
        self,
        llm_config: RuntimeLLMConfig,
        stream: Any,
        *,
        conversation_id: str,
        provider_profile: Any = None,
    ) -> AsyncIterator[NormalizedRuntimeEvent]:
        """将 Responses API SSE 流归一化为 NormalizedRuntimeEvent。

        Responses API 事件类型：
        - response.created
        - response.in_progress
        - response.output_item.added (tool call start)
        - response.content_part.added (text start)
        - response.output_text.delta (token)
        - response.output_item.done (tool call complete)
        - response.completed
        """
        import json

        reasoning_open = False

        async for sse_line in stream:
            if not sse_line or not sse_line.startswith("data: "):
                continue
            raw = sse_line[len("data: "):].strip()
            if raw == "[DONE]":
                continue

            try:
                event = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                continue

            event_type = event.get("type", "")
            response = event.get("response", {})
            item = event.get("item", {})

            # --- Token 增量 ---
            if event_type == "response.output_text.delta":
                delta = event.get("delta", "")
                if delta:
                    if reasoning_open:
                        reasoning_open = False
                        yield NormalizedRuntimeEvent(
                            event_type="assistant_reasoning_completed",
                            conversation_id=conversation_id,
                            message_type="reasoning",
                            visibility="user_safe",
                            structured_payload={
                                "source_kind": "provider_reasoning_summary",
                                "status": "completed",
                            },
                        )
                    yield NormalizedRuntimeEvent(
                        event_type="token",
                        conversation_id=conversation_id,
                        message_type="assistant_reply",
                        visibility="user_safe",
                        structured_payload={"token": delta},
                    )

            # --- Tool Call 开始 ---
            elif event_type == "response.output_item.added":
                if item.get("type") == "function_call":
                    yield NormalizedRuntimeEvent(
                        event_type="tool_call_started",
                        conversation_id=conversation_id,
                        message_type="tool_event",
                        visibility="user_safe",
                        structured_payload={
                            "tool_key": item.get("name", "unknown"),
                            "tool_call_id": item.get("id", ""),
                        },
                    )

            # --- Tool Call 完成 ---
            elif event_type == "response.output_item.done":
                if item.get("type") == "function_call":
                    yield NormalizedRuntimeEvent(
                        event_type="tool_call_finished",
                        conversation_id=conversation_id,
                        message_type="tool_event",
                        visibility="user_safe",
                        structured_payload={
                            "tool_key": item.get("name", "unknown"),
                            "tool_call_id": item.get("id", ""),
                            "tool_args_preview": str(item.get("arguments", ""))[:500],
                            "result_preview": str(item.get("output", ""))[:500],
                        },
                    )

            # --- 可公开的推理摘要 ---
            elif event_type == "response.reasoning_summary_text.delta":
                delta = event.get("delta", "")
                if delta:
                    reasoning_open = True
                    yield NormalizedRuntimeEvent(
                        event_type="assistant_reasoning_delta",
                        conversation_id=conversation_id,
                        message_type="reasoning",
                        visibility="user_safe",
                        structured_payload={
                            "delta": delta,
                            "content": delta,
                            "source_kind": "provider_reasoning_summary",
                            "status": "running",
                        },
                    )

            # --- 完成 ---
            elif event_type == "response.completed":
                if reasoning_open:
                    reasoning_open = False
                    yield NormalizedRuntimeEvent(
                        event_type="assistant_reasoning_completed",
                        conversation_id=conversation_id,
                        message_type="reasoning",
                        visibility="user_safe",
                        structured_payload={
                            "source_kind": "provider_reasoning_summary",
                            "status": "completed",
                        },
                    )
                usage = response.get("usage") or event.get("usage") or {}
                if usage:
                    yield NormalizedRuntimeEvent(
                        event_type="usage_summary",
                        conversation_id=conversation_id,
                        message_type="stage_event",
                        visibility="user_safe",
                        summary="模型用量已返回",
                        structured_payload={"usage_summary": usage},
                    )
                yield NormalizedRuntimeEvent(
                    event_type="execution_completed",
                    conversation_id=conversation_id,
                    message_type="stage_event",
                    visibility="user_safe",
                    structured_payload={
                        "status": response.get("status", "completed"),
                        "usage_summary": usage,
                    },
                )

    async def normalize_response(
        self,
        llm_config: RuntimeLLMConfig,
        response: Any,
        *,
        conversation_id: str,
        provider_profile: Any = None,
    ) -> List[NormalizedRuntimeEvent]:
        """非流式 Responses API 响应归一化（骨架）。"""
        return []
