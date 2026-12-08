"""Convert deepagents/LangGraph stream chunks into platform runtime events."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Iterable

from langgraph.errors import GraphBubbleUp

from services.ai_runtime.message_content import (
    is_legacy_reasoning_marker_fragment,
    split_legacy_reasoning_stream_buffer,
    strip_legacy_reasoning_markers,
)
from services.tools.assets import ToolAssetResolver
from services.tools.tool_result import sanitize_tool_error_message


BUILTIN_TOOL_DISPLAY_LABELS = {
    "ls": "列出文件",
    "glob": "匹配文件",
    "grep": "搜索文本",
    "read_file": "读取文件",
    "write_file": "写入文件",
    "edit_file": "编辑文件",
    "search_file": "搜索文件",
    "write_todos": "更新任务列表",
    "execute": "执行命令",
    "task": "委派子任务",
    "analyze_source_structure": "分析源数据结构",
    "register_as_data_source": "登记数据源",
    "persist_quality_report": "保存质量报告",
}

INTERNAL_RUNTIME_NAMES = {
    "ChatOpenAI",
    "AzureChatOpenAI",
    "ChatLiteLLM",
    "ObservedChatLiteLLM",
    "ChatAnthropic",
    "ChatGoogleGenerativeAI",
    "RunnableSequence",
    "RunnableLambda",
}

# 工具内部进度的自定义事件名：工具内 ``adispatch_custom_event(TOOL_PROGRESS_EVENT_NAME, {...})``
# 上报，kernel 的 astream_events 需要把它放进 include_types 才能透出来。
TOOL_PROGRESS_EVENT_NAME = "tool_progress"

# 子代理的中文短名：右侧 tab 的标题用它，而不是一长串委派文字。
SUBAGENT_DISPLAY_LABELS = {
    "general-purpose": "通用子代理",
    "ontology_researcher": "只读研究者",
    "ontology_reviewer": "只读评审者",
    "ontology_drafter": "受控写草稿者",
}


def _subagent_display_label(subagent_type: Any) -> str:
    key = str(subagent_type or "").strip()
    if not key or key == "_general":
        return "子代理"
    return SUBAGENT_DISPLAY_LABELS.get(key, f"子代理 · {key}")

MAX_REASONING_CHARS_PER_TURN = 8_000

# ── 工具卡「展开详情」的体积上限（2026-09-13）────────────────────────────────
# 前端展开按钮会把 result_payload 做 JSON.stringify(value, null, 2) 后塞进 <pre>，
# 没有任何上限。实测线上单条工具事件最大 2.2MB（get_ontology_modeling_source_evidence
# / invoke_tool），apply_datasource_operations 也有 139KB；点开即让浏览器卡死。
# 这里在**唯一的工具结果漏斗**上做系统性裁剪：所有工具一视同仁，不需要各自处理。
MAX_TOOL_DISPLAY_BYTES = 48_000      # 整个 result_payload 序列化后的上限
MAX_TOOL_DISPLAY_STRING_CHARS = 4_000  # 单个字符串字段的上限
MAX_TOOL_DISPLAY_ITEMS = 120          # 数组/对象键的数量上限
MAX_TOOL_DISPLAY_DEPTH = 8            # 递归深度上限
TOOL_DISPLAY_TRUNCATION_MARK = "truncated_for_display"


class DeepAgentsEventAdapter:
    """Small event adapter for the first DeepAgentsKernel slice."""

    def __init__(
        self,
        *,
        tool_asset_resolver: ToolAssetResolver | None = None,
        reasoning_enabled: bool | None = None,
    ) -> None:
        self.tool_asset_resolver = tool_asset_resolver or ToolAssetResolver()
        self.reasoning_enabled = reasoning_enabled
        self._internal_stream_parent_run_ids: set[str] = set()
        self._assistant_stream_buffer = ""
        self._legacy_reasoning_stream_buffer = ""
        self._suppressing_internal_summary_stream = False
        self._reasoning_stream_open = False
        self._reasoning_source_kind = ""
        self._reasoning_char_count = 0
        self._reasoning_truncated = False

    def events_from_stream_event(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        kind = str(event.get("event") or "")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        name = str(event.get("name") or "")
        events: list[dict[str, Any]] = []

        interrupt_events = self._interrupt_events(data.get("chunk"))
        if interrupt_events:
            return interrupt_events

        # 长耗时工具（GB 级 SQL dump 扫描、批量导入）在执行中主动上报的进度：走
        # langchain 自定义事件（工具内 adispatch_custom_event）到这里，投影成一条
        # 「进行中」状态行（display_key + upsert/remove，前端按 key 原地更新，不新增卡片）。
        if kind == "on_custom_event" and name == TOOL_PROGRESS_EVENT_NAME:
            progress_event = self._tool_progress_event(event, data)
            return [progress_event] if progress_event else []

        if kind == "on_chat_model_stream":
            if self._is_internal_summarization_stream_event(event):
                return events
            if self._is_internal_tool_stream_event(event):
                return events
            chunk = data.get("chunk")
            reasoning_event = self._reasoning_delta_event(chunk)
            if reasoning_event:
                events.append(reasoning_event)
            content = self._message_content(chunk)
            content = self._visible_assistant_stream_delta(content)
            if content:
                reasoning_completed = self.complete_reasoning_stream()
                if reasoning_completed:
                    events.append(reasoning_completed)
                events.append(
                    {
                        "event_type": "assistant_message_delta",
                        "content": str(content),
                        "delta": str(content),
                        "summary": str(content),
                    }
                )

        if kind == "on_tool_start":
            self._reset_assistant_stream_filter()
            tool_name = name or str(data.get("name") or "tool")
            if self._is_internal_stream_tool(tool_name):
                self._remember_internal_stream_parent(event)
            if self._is_internal_runtime_name(tool_name):
                return events
            display = self._display_for_tool(
                tool_name,
                status="running",
                result={"display": self._event_metadata_display(event)},
            )
            # invoke_tool 是两段式发现的转发入口：开始调用时卡片标题应显示内层被调用的
            # 工具名（如「批量写入关系」），而不是泛化的「按需调用平台工具」。
            if tool_name == "invoke_tool":
                invoke_args = data.get("input") if isinstance(data.get("input"), dict) else {}
                inner_key = str(invoke_args.get("tool_key") or "").strip()
                if inner_key:
                    inner_name = (
                        self._asset_display_name(inner_key)
                        or BUILTIN_TOOL_DISPLAY_LABELS.get(inner_key)
                        or inner_key
                    )
                    display["title"] = inner_name
                    display["summary"] = f"正在{inner_name}"
                    display["invoked_tool_key"] = inner_key
            events.append(
                {
                    "event_type": "tool_call_started",
                    "tool_call_id": self._run_id(event, tool_name),
                    "tool_name": tool_name,
                    "tool_key": tool_name,
                    "args": data.get("input") or {},
                    "status": "running",
                    "summary": f"开始{display['title']}",
                    "display": display,
                }
            )
            if tool_name == "task":
                subagent_event = self._subagent_lifecycle_event(event, data, "started")
                if subagent_event:
                    events.append(subagent_event)

        if kind == "on_tool_end":
            self._reset_assistant_stream_filter()
            tool_name = name or str(data.get("name") or "tool")
            if self._is_internal_runtime_name(tool_name):
                return events
            output = data.get("output")
            output_payload = self._tool_output_payload(output)
            # 展示面前统一裁剪：工具结果可能极大（实测单条 2.2MB），前端展开会卡死浏览器。
            # 放在规范化之后，保证「结构语义已解析完」再按展示需要瘦身。
            result_payload = self._bound_tool_result_for_display(
                self._normalize_tool_result_payload(output_payload, tool_name=tool_name)
            )
            success = result_payload.get("success") is not False
            display = self._display_for_tool(
                tool_name,
                status="completed" if success else "failed",
                result=result_payload,
            )
            events.append(
                {
                    "event_type": "tool_call_finished",
                    "tool_call_id": self._run_id(event, tool_name),
                    "tool_name": tool_name,
                    "tool_key": tool_name,
                    "status": "completed" if success else "failed",
                    "success": success,
                    "summary": display.get("summary") if tool_name == "read_file" else (result_payload.get("summary") or f"{display['title']}已完成"),
                    "display": display,
                    "data": result_payload.get("data") if isinstance(result_payload.get("data"), dict) else output_payload,
                    "result_payload": result_payload,
                    "error": result_payload.get("error") if isinstance(result_payload.get("error"), dict) else None,
                }
            )
            if self._is_internal_stream_tool(tool_name):
                self._forget_internal_stream_parent(event)
            if tool_name == "task":
                subagent_event = self._subagent_lifecycle_event(
                    event, data, "completed" if success else "failed"
                )
                if subagent_event:
                    events.append(subagent_event)

        if kind == "on_tool_error":
            self._reset_assistant_stream_filter()
            tool_name = name or str(data.get("name") or "tool")
            if isinstance(data.get("error"), GraphBubbleUp):
                return events
            if self._is_internal_runtime_name(tool_name):
                return events
            error_payload = self._tool_error_payload(data)
            display = self._display_for_tool(
                tool_name,
                status="failed",
                result={
                    "success": False,
                    "status": "failed",
                    "summary": error_payload.get("message") or f"{tool_name} 执行失败",
                    "error": error_payload,
                },
            )
            events.append(
                {
                    "event_type": "tool_call_failed",
                    "tool_call_id": self._run_id(event, tool_name),
                    "tool_name": tool_name,
                    "tool_key": tool_name,
                    "status": "failed",
                    "success": False,
                    "summary": error_payload.get("message") or f"{display['title']}执行失败",
                    "display": display,
                    "data": {},
                    "result_payload": {
                        "tool_key": tool_name,
                        "status": "failed",
                        "success": False,
                        "summary": error_payload.get("message") or f"{display['title']}执行失败",
                        "data": {},
                        "error": error_payload,
                        "retryable": True,
                    },
                    "error": error_payload,
                }
            )
            if self._is_internal_stream_tool(tool_name):
                self._forget_internal_stream_parent(event)
            if tool_name == "task":
                subagent_event = self._subagent_lifecycle_event(event, data, "failed")
                if subagent_event:
                    events.append(subagent_event)

        return events

    @staticmethod
    def _tool_progress_event(
        event: dict[str, Any],
        data: dict[str, Any],
    ) -> dict[str, Any] | None:
        """工具内部进度 → 一条可原地更新的「进行中」状态行。

        用 ``display_key`` + ``operation`` 的 upsert/remove 契约（与 model_request 状态同一
        套机制）：同一次工具调用的多次进度落在同一条时间线行上，结束时 remove 掉，
        不会像工具卡片那样出现「永远转圈的卡片」。
        """
        payload = data if isinstance(data, dict) else {}
        run_id = str(event.get("run_id") or "").strip()
        if not run_id:
            return None
        message = str(payload.get("message") or "").strip()
        done = bool(payload.get("done"))
        if not message and not done:
            return None
        label = str(payload.get("label") or "").strip() or "长耗时操作"
        display_key = f"tool-progress:{run_id}"
        return {
            "event_type": "display_tool_step",
            "event_id": f"disp_{display_key}"[:100],
            "group_id": display_key,
            "tool_key": str(payload.get("tool_key") or "").strip(),
            "status": "running",
            "summary": message,
            "display": {
                "display_key": display_key,
                "operation": "remove" if done else "upsert",
                "block_kind": "state",
                "presentation_kind": "state",
                "title": label,
                "summary": message,
                "status_text": "进行中",
            },
        }

    def events_from_chunk(self, chunk: Any) -> list[dict[str, Any]]:
        interrupt_events = self._interrupt_events(chunk)
        if interrupt_events:
            return interrupt_events
        events: list[dict[str, Any]] = []
        for message in self._messages_from_chunk(chunk):
            events.extend(self._events_from_message(message))
        return events

    @staticmethod
    def _interrupt_events(chunk: Any) -> list[dict[str, Any]]:
        if not isinstance(chunk, Mapping):
            return []
        raw_interrupts = chunk.get("__interrupt__")
        if not isinstance(raw_interrupts, (list, tuple)) or not raw_interrupts:
            return []
        interrupt_value = raw_interrupts[0]
        payload = getattr(interrupt_value, "value", None)
        if hasattr(payload, "model_dump"):
            payload = payload.model_dump(mode="json")
        payload = dict(payload) if isinstance(payload, Mapping) else {}
        credential_required = str(payload.get("type") or "").strip().lower() == "credential_required"
        credential_fields: list[dict[str, Any]] = []
        if credential_required:
            raw_fields = payload.get("fields") if isinstance(payload.get("fields"), list) else []
            for raw_field in raw_fields[:20]:
                if not isinstance(raw_field, Mapping):
                    continue
                field_id = str(raw_field.get("id") or raw_field.get("key") or "").strip()
                if not field_id:
                    continue
                credential_fields.append({
                    "id": field_id,
                    "label": str(raw_field.get("label") or raw_field.get("name") or field_id).strip(),
                    "required": raw_field.get("required") is not False,
                    "input_kind": "password",
                    "is_secret": True,
                })
        question = str(
            payload.get("question")
            or payload.get("description")
            or payload.get("message")
            or (
                "请在安全凭据卡中填写接口认证信息"
                if credential_required
                else "需要您的输入"
            )
        ).strip()
        options = payload.get("options")
        if not isinstance(options, list):
            options = []
        questions = payload.get("questions")
        if not isinstance(questions, list):
            questions = []
        event = {
            "event_type": "waiting_user_input",
            "status": "waiting_user_input",
            "ask_status": "pending",
            "interrupt_id": str(getattr(interrupt_value, "id", "") or ""),
            "question": question,
            "param_name": str(payload.get("param_name") or ""),
            "param_type": "credential_card" if credential_required else str(
                payload.get("param_type")
                or payload.get("input_kind")
                or "text"
            ),
            "options": options,
            "context": str(payload.get("context") or payload.get("detail") or ""),
            "summary": question,
        }
        ask_request_id = str(payload.get("ask_request_id") or payload.get("request_id") or "").strip()
        if ask_request_id:
            event["ask_request_id"] = ask_request_id
        if questions:
            event["questions"] = questions
        if "blocking" in payload:
            event["blocking"] = payload.get("blocking") is not False
        if credential_required:
            event.update({
                "interaction_kind": "credential_card",
                "credential_required": True,
                "draft_id": str(payload.get("draft_id") or "").strip(),
                "credential_endpoint": str(payload.get("credential_endpoint") or "").strip(),
                "fields": credential_fields,
            })
        return [event]

    def _events_from_message(self, message: Any) -> list[dict[str, Any]]:
        message_type = self._message_type(message)
        content = self._message_content(message)
        events: list[dict[str, Any]] = []

        if message_type in {"ai", "assistant"} and content:
            content = self.visible_assistant_text(content)
            if content:
                events.append(
                    {
                        "event_type": "assistant_message_delta",
                        "content": str(content),
                        "delta": str(content),
                        "summary": str(content),
                    }
                )

        if message_type in {"ai", "assistant"}:
            for tool_call in self._tool_calls(message):
                tool_name = str(tool_call.get("name") or tool_call.get("tool_name") or "tool")
                if self._is_internal_runtime_name(tool_name):
                    continue
                display = self._display_for_tool(tool_name, status="running")
                events.append(
                    {
                        "event_type": "tool_call_started",
                        "tool_call_id": str(tool_call.get("id") or tool_call.get("tool_call_id") or tool_name),
                        "tool_name": tool_name,
                        "tool_key": tool_name,
                        "args": tool_call.get("args") or {},
                        "status": "running",
                        "summary": f"开始{display['title']}",
                        "display": display,
                    }
                )

        if message_type == "tool":
            tool_name = self._read(message, "name") or self._read(message, "tool_name") or "tool"
            if self._is_internal_runtime_name(tool_name):
                return events
            content_payload = content if isinstance(content, dict) else {"value": content}
            result_payload = self._bound_tool_result_for_display(
                self._normalize_tool_result_payload(content_payload, tool_name=tool_name)
            )
            success = result_payload.get("success") is not False
            display = self._display_for_tool(
                tool_name,
                status="completed" if success else "failed",
                result=result_payload,
            )
            events.append(
                {
                    "event_type": "tool_call_finished",
                    "tool_call_id": self._read(message, "tool_call_id") or tool_name,
                    "tool_name": tool_name,
                    "tool_key": tool_name,
                    "status": "completed" if success else "failed",
                    "success": success,
                    "summary": display.get("summary") if tool_name == "read_file" else (result_payload.get("summary") or f"{display['title']}已完成"),
                    "display": display,
                    "data": result_payload.get("data") if isinstance(result_payload.get("data"), dict) else content_payload or {},
                    "result_payload": result_payload,
                    "error": result_payload.get("error") if isinstance(result_payload.get("error"), dict) else None,
                }
            )

        return events

    def flush_assistant_stream_buffer(self) -> dict[str, Any] | None:
        legacy_tail = strip_legacy_reasoning_markers(
            self._legacy_reasoning_stream_buffer
        )
        if legacy_tail and not is_legacy_reasoning_marker_fragment(legacy_tail):
            self._assistant_stream_buffer += legacy_tail
        content = self.visible_assistant_text(self._assistant_stream_buffer)
        self._reset_assistant_stream_filter()
        if not content:
            return None
        return {
            "event_type": "assistant_message_delta",
            "content": content,
            "delta": content,
            "summary": content,
        }

    def complete_reasoning_stream(self) -> dict[str, Any] | None:
        if not self._reasoning_stream_open:
            return None
        event = {
            "event_type": "assistant_reasoning_completed",
            "source_kind": self._reasoning_source_kind,
            "status": "completed",
            "truncated": self._reasoning_truncated,
        }
        self._reasoning_stream_open = False
        return event

    def reset_reasoning_stream(self) -> None:
        self._reasoning_stream_open = False
        self._reasoning_source_kind = ""
        self._reasoning_char_count = 0
        self._reasoning_truncated = False

    def _messages_from_chunk(self, chunk: Any) -> list[Any]:
        if isinstance(chunk, dict):
            messages = chunk.get("messages")
            if isinstance(messages, list):
                return messages
            if messages is not None:
                return [messages]
            nested_messages: list[Any] = []
            for value in chunk.values():
                if not isinstance(value, dict):
                    continue
                nested = value.get("messages")
                if isinstance(nested, list):
                    nested_messages.extend(nested)
                elif nested is not None:
                    nested_messages.append(nested)
            if nested_messages:
                return nested_messages
        return []

    def _tool_calls(self, message: Any) -> Iterable[dict[str, Any]]:
        tool_calls = self._read(message, "tool_calls") or []
        if not isinstance(tool_calls, list):
            return []
        return [item for item in tool_calls if isinstance(item, dict)]

    def _message_type(self, message: Any) -> str:
        raw_type = self._read(message, "type") or self._read(message, "role") or ""
        if raw_type:
            return str(raw_type).lower()
        class_name = type(message).__name__.lower()
        if "ai" in class_name:
            return "ai"
        if "tool" in class_name:
            return "tool"
        return class_name

    def _message_content(self, message: Any) -> Any:
        content = self._read(message, "content")
        if content is not None:
            normalized = self._normalize_message_content(content)
            if normalized:
                return normalized
        content_blocks = self._read(message, "content_blocks") or self._read(message, "contentBlocks")
        if content_blocks is not None:
            return self._normalize_message_content(content_blocks)
        return None

    def _reasoning_delta_event(self, message: Any) -> dict[str, Any] | None:
        if self.reasoning_enabled is False:
            return None
        delta, source_kind = self._reasoning_delta(message)
        if not delta or self._reasoning_truncated:
            return None
        remaining = MAX_REASONING_CHARS_PER_TURN - self._reasoning_char_count
        if remaining <= 0:
            self._reasoning_truncated = True
            return None
        clipped = delta[:remaining]
        self._reasoning_char_count += len(clipped)
        self._reasoning_truncated = len(clipped) < len(delta)
        self._reasoning_stream_open = True
        self._reasoning_source_kind = source_kind
        return {
            "event_type": "assistant_reasoning_delta",
            "delta": clipped,
            "content": clipped,
            "source_kind": source_kind,
            "status": "running",
            "truncated": self._reasoning_truncated,
        }

    def _reasoning_delta(self, message: Any) -> tuple[str, str]:
        additional = self._read(message, "additional_kwargs") or {}
        if isinstance(additional, dict):
            value = additional.get("reasoning_content")
            if isinstance(value, str) and value:
                return value, "provider_reasoning_content"

        content = self._read(message, "content")
        blocks = content if isinstance(content, list) else []
        parts: list[str] = []
        for block in blocks:
            if str(self._read(block, "type") or "").lower() != "reasoning":
                continue
            summary = self._read(block, "summary") or []
            if not isinstance(summary, list):
                continue
            for item in summary:
                if str(self._read(item, "type") or "").lower() != "summary_text":
                    continue
                text = self._read(item, "text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts), "provider_reasoning_summary" if parts else ""

    def _normalize_message_content(self, content: Any) -> Any:
        if isinstance(content, list):
            parts = [self._content_block_text(item) for item in content]
            return "".join(part for part in parts if part)
        if isinstance(content, dict):
            block_text = self._content_block_text(content)
            return block_text if block_text else content
        return content

    def _content_block_text(self, block: Any) -> str:
        if isinstance(block, str):
            return block
        block_type = str(self._read(block, "type") or "").lower()
        if block_type and block_type not in {"text", "output_text", "input_text", "markdown"}:
            return ""
        for key in ("text", "content", "output_text", "input_text"):
            value = self._read(block, key)
            if isinstance(value, str):
                return value
        return ""

    def _tool_output_payload(self, output: Any) -> dict[str, Any]:
        content = self._message_content(output)
        if isinstance(content, dict):
            return content
        if hasattr(output, "data") and isinstance(getattr(output, "data"), dict):
            return dict(getattr(output, "data"))
        if isinstance(output, dict):
            data = output.get("data")
            if isinstance(data, dict):
                return data
            return output
        return {"value": content if content is not None else output}

    def _tool_error_payload(self, data: dict[str, Any]) -> dict[str, Any]:
        error = data.get("error") or data.get("output") or data.get("chunk")
        if isinstance(error, dict):
            message = error.get("message") or error.get("detail") or error.get("error") or str(error)
            technical_message = str(message)
            sanitized = sanitize_tool_error_message(error, tool_key=str(data.get("name") or ""))
            return {
                **error,
                "code": str(sanitized.get("code") or error.get("code") or "tool_execution_failed"),
                "message": str(sanitized.get("message") or self._safe_text_summary(technical_message)),
                "technical_message": technical_message if len(technical_message) <= 2000 else technical_message[:2000],
            }
        if error is None:
            error = data.get("input")
        technical_message = str(error or "工具执行失败")
        sanitized = sanitize_tool_error_message(technical_message, tool_key=str(data.get("name") or ""))
        return {
            "code": str(sanitized.get("code") or "tool_execution_failed"),
            "message": str(sanitized.get("message") or self._safe_text_summary(technical_message)),
            "technical_message": technical_message if len(technical_message) <= 2000 else technical_message[:2000],
        }

    @classmethod
    def _bound_display_payload(cls, payload: Any, *, depth: int = 0) -> Any:
        """把工具结果裁剪成「可展开但不会拖垮前端」的形态（递归，按值就地裁剪）。

        设计取舍：
        - **保留结构**而不是整段替换成字符串，下游仍能按字段取值；
        - 只在**被裁掉的位置**插入可读省略标记，用户看得见「这里被截断了」；
        - 深度/条数/字符串长度/总字节四道闸，任何一道都能独立兜住极端 payload。
        """
        if depth > MAX_TOOL_DISPLAY_DEPTH:
            return "…（层级过深，已省略）"
        if isinstance(payload, str):
            if len(payload) <= MAX_TOOL_DISPLAY_STRING_CHARS:
                return payload
            return (
                payload[:MAX_TOOL_DISPLAY_STRING_CHARS]
                + f"\n…（已截断，原文 {len(payload)} 字符）"
            )
        if isinstance(payload, list):
            bounded = [
                cls._bound_display_payload(item, depth=depth + 1)
                for item in payload[:MAX_TOOL_DISPLAY_ITEMS]
            ]
            if len(payload) > MAX_TOOL_DISPLAY_ITEMS:
                bounded.append(f"…（其余 {len(payload) - MAX_TOOL_DISPLAY_ITEMS} 项已省略）")
            return bounded
        if isinstance(payload, dict):
            bounded_dict: dict[str, Any] = {}
            for index, (key, value) in enumerate(payload.items()):
                if index >= MAX_TOOL_DISPLAY_ITEMS:
                    bounded_dict[TOOL_DISPLAY_TRUNCATION_MARK] = (
                        f"…（其余 {len(payload) - MAX_TOOL_DISPLAY_ITEMS} 个字段已省略）"
                    )
                    break
                bounded_dict[str(key)] = cls._bound_display_payload(value, depth=depth + 1)
            return bounded_dict
        return payload

    @classmethod
    def _cap_display_payload_bytes(cls, payload: Any) -> Any:
        """最后一道闸：整份 payload 序列化后仍超限时，按「最重字段」瘦身。

        关键取舍：**宁可给「预告片」也不要整段丢掉**——一个超大字段如果只是被删掉，
        用户点开看到空白会更困惑；这里先递归裁剪，仍超预算就退化成带省略标记的
        字符串预览，保证「看得见开头 + 知道被截断了」。
        """
        def _size(value: Any) -> int:
            try:
                return len(json.dumps(value, ensure_ascii=False, default=str))
            except Exception:  # noqa: BLE001 - 不可序列化时按原样放行，交给下游
                return 0

        def _preview(value: Any, budget: int) -> str:
            try:
                text = json.dumps(value, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001
                text = str(value)
            return text[:budget] + f"\n…（已截断，原 {len(text)} 字符；完整内容见工具审计记录）"

        if _size(payload) <= MAX_TOOL_DISPLAY_BYTES:
            return payload
        if not isinstance(payload, dict):
            return _preview(payload, MAX_TOOL_DISPLAY_BYTES)

        per_key_budget = MAX_TOOL_DISPLAY_BYTES // 3
        ordered = sorted(payload.items(), key=lambda item: _size(item[1]), reverse=True)
        kept: dict[str, Any] = {}
        used = 0
        dropped: list[str] = []
        for key, value in ordered:
            size = _size(value)
            if size > per_key_budget:
                value = cls._bound_display_payload(value)
                size = _size(value)
            if size > per_key_budget:
                value = _preview(value, per_key_budget)
                size = _size(value)
            if used + size > MAX_TOOL_DISPLAY_BYTES:
                dropped.append(str(key))
                continue
            kept[str(key)] = value
            used += size
        if dropped:
            kept[TOOL_DISPLAY_TRUNCATION_MARK] = (
                f"…（以下字段因体积过大未展示：{'、'.join(dropped[:10])}"
                + ("等" if len(dropped) > 10 else "")
                + "；完整内容见工具审计记录）"
            )
        return kept

    @classmethod
    def _bound_tool_result_for_display(cls, payload: Any) -> Any:
        """工具结果进入展示面（事件 / result_payload）前的**统一裁剪入口**。"""
        return cls._cap_display_payload_bytes(cls._bound_display_payload(payload))

    def _normalize_tool_result_payload(
        self,
        payload: dict[str, Any],
        *,
        tool_name: str = "",
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            return {"data": {"value": payload}, "success": True}
        value = payload.get("value")
        if isinstance(value, str):
            failure = self._builtin_tool_failure(tool_name, value)
            if failure:
                return failure
            refusal = self._file_write_refusal(value)
            if refusal:
                return refusal
            parsed = self._parse_jsonish_string(value)
            if isinstance(parsed, dict):
                return parsed
            return {"data": payload, "success": True, "summary": self._safe_text_summary(value)}
        data = payload.get("data")
        nested_value = data.get("value") if isinstance(data, dict) else None
        if isinstance(nested_value, str):
            failure = self._builtin_tool_failure(tool_name, nested_value)
            if failure:
                return failure
            refusal = self._file_write_refusal(nested_value)
            if refusal:
                return refusal
            parsed = self._parse_jsonish_string(nested_value)
            if isinstance(parsed, dict):
                return parsed
        summary = payload.get("summary")
        if isinstance(summary, str):
            refusal = self._file_write_refusal(summary)
            if refusal:
                return refusal
            parsed = self._parse_jsonish_string(summary)
            if isinstance(parsed, dict):
                return parsed
            safe_summary = self._safe_text_summary(summary)
            if safe_summary != summary:
                normalized = dict(payload)
                normalized["summary"] = safe_summary
                return normalized
        if payload.get("version") == "v2" or "tool_key" in payload or "success" in payload:
            return payload
        return {"data": payload, "success": True}

    @classmethod
    def _builtin_tool_failure(cls, tool_name: str, value: str) -> dict[str, Any] | None:
        key = str(tool_name or "").strip().lower()
        text = str(value or "").strip()
        if not text:
            return None
        if key == "read_file" and text.lower().startswith("error:"):
            message = cls._safe_text_summary(text.removeprefix("Error:").strip()) or "读取文件失败"
            return {
                "data": {"value": text},
                "success": False,
                "status": "failed",
                "summary": f"读取文件失败：{message}",
                "error": {
                    "code": "file_read_failed",
                    "message": message,
                    "technical_message": text[:2000],
                    "retryable": True,
                },
                "retryable": True,
            }
        if key == "execute":
            exit_match = re.search(
                r"(?:Command failed with exit code|Exit code:)\s*(\d+)",
                text,
                flags=re.IGNORECASE,
            )
            exit_code = int(exit_match.group(1)) if exit_match else 0
            if exit_code > 0:
                return {
                    "data": {"value": text, "exit_code": exit_code},
                    "success": False,
                    "status": "failed",
                    "summary": f"命令执行失败（退出码 {exit_code}）",
                    "error": {
                        "code": "command_failed",
                        "message": f"命令执行失败（退出码 {exit_code}）",
                        "technical_message": text[:2000],
                        "exit_code": exit_code,
                        "retryable": True,
                    },
                    "retryable": True,
                }
        return None

    @staticmethod
    def _file_write_refusal(value: str) -> dict[str, Any] | None:
        text = str(value or "").strip()
        lowered = text.lower()
        if not (
            lowered.startswith("cannot write to ")
            and " because it already exists" in lowered
        ):
            return None
        message = "无法写入文件：目标文件已存在。请先读取后使用 edit_file 修改，或写入新的文件路径。"
        return {
            "data": {"value": text},
            "success": False,
            "status": "failed",
            "summary": message,
            "error": {
                "code": "file_already_exists",
                "message": message,
                "technical_message": text,
                "retryable": True,
            },
            "retryable": True,
        }

    @classmethod
    def _parse_jsonish_string(cls, value: str) -> dict[str, Any] | None:
        text = str(value or "").strip()
        candidates = [text]
        stripped = cls._strip_numbered_json_prefix(text)
        if stripped != text:
            candidates.append(stripped)
        for candidate in candidates:
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
        return None

    @staticmethod
    def _strip_numbered_json_prefix(value: str) -> str:
        text = str(value or "").strip()
        for marker in ("{", "["):
            index = text.find(marker)
            if index > 0 and text[:index].strip().isdigit():
                return text[index:].strip()
        return value

    @staticmethod
    def _safe_text_summary(value: str) -> str:
        text = DeepAgentsEventAdapter._normalize_workspace_path_text(str(value or "").strip())
        if not text:
            return ""
        if "validation error" in text.lower() or "Field required" in text or "Input should be" in text:
            return sanitize_tool_error_message(text).get("message", "工具参数格式不符合要求，请按工具说明传入结构化 JSON。")
        if '"code"' in text and '"message"' in text:
            parsed = DeepAgentsEventAdapter._parse_jsonish_string(text)
            if isinstance(parsed, dict):
                error = parsed.get("error") if isinstance(parsed.get("error"), dict) else {}
                message = parsed.get("summary") or parsed.get("message") or error.get("message")
                if message:
                    return str(message)[:500]
        if len(text) > 500:
            return text[:500]
        return text

    @staticmethod
    def _normalize_workspace_path_text(value: str) -> str:
        text = str(value or "")
        for marker in ("/workspace/", "\\workspace\\"):
            index = text.find(marker)
            if index >= 0 and "/app/storage/" in text[:index].replace("\\", "/"):
                prefix_end = index + len(marker)
                text = text[: text.rfind(" ", 0, index) + 1 if " " in text[:index] else 0] + "/" + text[prefix_end:].replace("\\", "/")
        return text

    @staticmethod
    def visible_assistant_text(value: Any) -> str:
        text = strip_legacy_reasoning_markers(str(value or "")).strip()
        if not text:
            return ""
        stripped = DeepAgentsEventAdapter._strip_internal_summary_sections(text).strip()
        if not stripped or DeepAgentsEventAdapter._is_internal_summary_content(stripped):
            return ""
        return stripped

    def _visible_assistant_stream_delta(self, value: Any) -> str:
        if value is None or self._suppressing_internal_summary_stream:
            return ""
        self._legacy_reasoning_stream_buffer += str(value)
        safe_text, legacy_remainder = split_legacy_reasoning_stream_buffer(
            self._legacy_reasoning_stream_buffer
        )
        self._legacy_reasoning_stream_buffer = legacy_remainder
        self._assistant_stream_buffer += safe_text
        visible, remainder, suppressing = self._split_visible_assistant_stream_buffer(
            self._assistant_stream_buffer
        )
        self._assistant_stream_buffer = remainder
        self._suppressing_internal_summary_stream = suppressing
        if visible and not visible.strip():
            return ""
        return visible

    def _reset_assistant_stream_filter(self) -> None:
        self._assistant_stream_buffer = ""
        self._legacy_reasoning_stream_buffer = ""
        self._suppressing_internal_summary_stream = False

    @classmethod
    def _split_visible_assistant_stream_buffer(cls, value: str) -> tuple[str, str, bool]:
        text = str(value or "")
        if not text:
            return "", "", False
        marker_index = cls._internal_summary_marker_index(text)
        if marker_index >= 0:
            visible = cls._strip_internal_summary_sections(text[:marker_index]).rstrip()
            return visible, "", True
        uppercase = text.upper()
        headings = (
            "SESSION INTENT",
            "SUMMARY",
            "NEXT STEPS",
            "ARTIFACTS",
            "CURRENT STATE",
            "CONVERSATION SUMMARY",
            "TASK SUMMARY",
        )
        partial_needles = tuple(
            prefix + ("#" * level) + " " + heading
            for heading in headings
            for level in range(1, 7)
            for prefix in ("", "\n")
        )
        max_suffix = min(len(text), max(len(item) for item in partial_needles) - 1)
        for size in range(max_suffix, 0, -1):
            suffix = uppercase[-size:]
            if any(needle.startswith(suffix) for needle in partial_needles):
                return text[:-size], text[-size:], False
        return text, "", False

    @staticmethod
    def _strip_internal_summary_sections(value: str) -> str:
        text = str(value or "")
        marker_index = DeepAgentsEventAdapter._internal_summary_marker_index(text)
        if marker_index < 0:
            return text
        return text[:marker_index].rstrip()

    @staticmethod
    def _internal_summary_marker_index(value: str) -> int:
        text = str(value or "")
        if not text:
            return -1
        marker_pattern = re.compile(
            r"(?im)(?:^|\n)#{1,6}\s*"
            r"(SESSION\s+INTENT|SUMMARY|NEXT\s+STEPS|ARTIFACTS|CURRENT\s+STATE|CONVERSATION\s+SUMMARY|TASK\s+SUMMARY)"
            r"\s*$"
        )
        match = marker_pattern.search(text)
        return match.start() if match else -1

    @staticmethod
    def _is_internal_summary_content(value: Any) -> bool:
        text = str(value or "").strip()
        if not text:
            return False
        normalized = text.lstrip("# \n\r\t").upper()
        internal_prefixes = (
            "SESSION INTENT",
            "SUMMARY",
            "TASK SUMMARY",
            "CONVERSATION SUMMARY",
            "CURRENT STATE",
        )
        if normalized.startswith(internal_prefixes):
            return True
        return (
            "SESSION INTENT" in normalized[:120]
            and ("SUMMARY" in normalized[:400] or "NEXT STEPS" in normalized[:800])
        )

    def _display_for_tool(
        self,
        tool_name: Any,
        *,
        status: str,
        result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        key = str(tool_name or "").strip()
        result = result if isinstance(result, dict) else {}
        raw_display = self._sanitize_display(result.get("display") if isinstance(result.get("display"), dict) else {})
        title = raw_display.get("title") or self._asset_display_name(key) or BUILTIN_TOOL_DISPLAY_LABELS.get(key) or key or "工具调用"
        metrics = self._normalize_display_metrics(
            raw_display.get("metrics") or result.get("metrics") or self._infer_metrics(key, result)
        )
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        summary = raw_display.get("summary") or result.get("summary") or ""
        if key == "read_file":
            summary = self._read_file_summary(result)
        if summary == f"{key} 执行完成":
            summary = ""
        if not summary and status == "running":
            summary = f"正在{title}"
        if not summary and key == "fetch_schemas":
            total = data.get("total_tables") or data.get("tables_total")
            if total is not None:
                summary = f"已读取 {total} 张表"
        if not summary and key == "apply_datasource_operations":
            total = data.get("tables_total") or data.get("total_tables")
            if total is not None:
                summary = f"已识别 {total} 张表"
        if not summary and status == "completed":
            summary = f"{title}已完成"
        normalized_details = self._normalize_display_details(
            raw_display.get("details") or self._infer_details(key, result)
        )
        # 用户 2026-09-30（真机证据 conv_1982156b6ebe）：工具**拒绝/失败**时若正文仍写「已完成」，
        # 时间线上会出现「管理数据源已完成」+ 红色「失败」自相矛盾的一条，用户以为整轮搞砸了就把会话停掉。
        # 这里按真实状态改口径：优先用工具给的真实理由（error / details 里的摘要·原因·错误），
        # 其次退回中性措辞，绝不在失败时保留"已完成"字样。
        if status in {"failed", "error"}:
            reason = str(result.get("error") or "").strip()
            if not reason:
                for item in (normalized_details or []):
                    label = str(item.get("label") or "").strip()
                    value = str(item.get("value") or "").strip()
                    if value and label in {"摘要", "原因", "错误", "说明"}:
                        reason = value
                        break
            summary = reason or f"{title}未完成"
        presentation_kind = raw_display.get("presentation_kind") or self._presentation_kind_for_tool(key)
        display = {
            **raw_display,
            "title": raw_display.get("title") or title,
            "summary": summary,
            "status_text": "执行中" if status == "running" else ("失败" if status in {"failed", "error"} else "完成"),
            "metrics": metrics,
            "details": normalized_details,
            "block_kind": raw_display.get("block_kind") or "tool",
        }
        if presentation_kind:
            display["presentation_kind"] = presentation_kind
        if raw_display.get("capability_domain"):
            display["capability_domain"] = raw_display["capability_domain"]
        if raw_display.get("business_domain"):
            display["business_domain"] = raw_display["business_domain"]
        return {
            key: value
            for key, value in display.items()
            if value is not None and value != ""
        }

    @staticmethod
    def _event_metadata_display(event: dict[str, Any]) -> dict[str, Any]:
        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        display: dict[str, Any] = {}
        display_name = metadata.get("display_name") or metadata.get("name")
        if display_name:
            display["title"] = str(display_name)
        if metadata.get("tool_layer"):
            display["presentation_kind"] = str(metadata["tool_layer"])
        if metadata.get("capability_domain"):
            display["capability_domain"] = str(metadata["capability_domain"])
        if metadata.get("module"):
            display["business_domain"] = str(metadata["module"])
        if display:
            display["block_kind"] = "tool"
        return display

    def _asset_display_name(self, tool_key: str) -> str:
        asset = self.tool_asset_resolver.resolve(tool_key)
        if asset is None:
            return ""
        return str(asset.metadata.get("name") or asset.metadata.get("display_name") or "").strip()

    @staticmethod
    def _sanitize_display(display: dict[str, Any]) -> dict[str, Any]:
        cleaned = dict(display)
        if cleaned.get("title") == "执行工具":
            cleaned.pop("title", None)
        if cleaned.get("summary") == "正在执行工具":
            cleaned.pop("summary", None)
        if isinstance(cleaned.get("summary"), str):
            cleaned["summary"] = DeepAgentsEventAdapter._safe_text_summary(cleaned["summary"])
        if isinstance(cleaned.get("details"), list):
            details = []
            for entry in cleaned["details"]:
                if not isinstance(entry, dict):
                    details.append(entry)
                    continue
                item = dict(entry)
                if isinstance(item.get("value"), str):
                    item["value"] = DeepAgentsEventAdapter._safe_text_summary(item["value"])
                details.append(item)
            cleaned["details"] = details
        return cleaned

    def _infer_metrics(self, key: str, result: dict[str, Any]) -> list[dict[str, Any]]:
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        source = {**result, **data}
        metrics: list[dict[str, Any]] = []
        artifact_count = len(source.get("artifacts") or []) if isinstance(source.get("artifacts"), list) else None
        metric_candidates = [
            ("表数量", source.get("tables_total") or source.get("total_tables") or source.get("table_count")),
            ("字段数量", source.get("fields_total") or source.get("total_fields") or source.get("field_count")),
            ("行数", source.get("rows") or source.get("row_count") or source.get("rows_total")),
            ("新增表", source.get("new_tables")),
            ("更新表", source.get("updated_tables")),
            ("产物数", artifact_count if artifact_count else None),
        ]
        for label, value in metric_candidates:
            if value is not None and value != "":
                metrics.append({"label": label, "value": value})
        return metrics[:6]

    def _infer_details(self, key: str, result: dict[str, Any]) -> list[dict[str, Any]]:
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        source = {**result, **data}
        details: list[dict[str, Any]] = []
        if key == "read_file":
            self._append_detail(details, "文件", self._read_file_path(source))
            content = source.get("content") or source.get("text") or source.get("value") or source.get("output")
            if isinstance(content, str) and content.strip():
                preview = re.sub(r"\s+", " ", content.strip())
                if len(preview) > 96:
                    preview = preview[:96].rstrip() + "..."
                self._append_detail(details, "内容预览", preview)
            return details
        self._append_detail(details, "状态", self._status_label(source.get("status"), source.get("success")))
        self._append_detail(details, "摘要", source.get("summary") or result.get("summary") or source.get("message"))
        self._append_detail(details, "数据源 ID", source.get("datasource_id") or source.get("data_source_id") or source.get("source_id"))
        self._append_detail(details, "项目 ID", source.get("project_id"))
        self._append_detail(details, "数据源名称", source.get("datasource_name") or source.get("name"))
        self._append_detail(details, "数据源类型", source.get("datasource_type") or source.get("type"))
        self._append_detail(details, "存储模式", source.get("storage_mode"))
        self._append_list_preview(details, "表", source.get("tables"), ("table_name", "name", "table_ref"))
        self._append_list_preview(details, "字段", source.get("fields"), ("field_name", "name"))
        self._append_list_preview(details, "产物", source.get("artifacts") or result.get("artifacts"), ("title", "file_name", "artifact_type"))
        return details

    @staticmethod
    def _normalize_display_metrics(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, dict):
            return [
                {"label": DeepAgentsEventAdapter._metric_label(key), "value": metric_value}
                for key, metric_value in value.items()
                if metric_value is not None and metric_value != ""
            ]
        if isinstance(value, list):
            normalized = []
            for item in value:
                if not isinstance(item, dict):
                    continue
                label = item.get("label") or item.get("name") or item.get("key")
                if not label:
                    continue
                normalized.append({"label": str(label), "value": item.get("value")})
            return normalized
        return []

    @staticmethod
    def _normalize_display_details(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, dict):
            return [
                {"label": DeepAgentsEventAdapter._metric_label(key), "value": detail_value}
                for key, detail_value in value.items()
                if detail_value is not None and detail_value != ""
            ]
        if isinstance(value, list):
            normalized = []
            for item in value:
                if not isinstance(item, dict):
                    continue
                label = item.get("label") or item.get("name") or item.get("key")
                detail_value = item.get("value")
                if not label or detail_value is None or detail_value == "":
                    continue
                normalized.append({"label": str(label), "value": detail_value})
            return normalized
        return []

    @staticmethod
    def _append_detail(details: list[dict[str, Any]], label: str, value: Any) -> None:
        if value is None or value == "":
            return
        details.append({"label": label, "value": value})

    @staticmethod
    def _append_list_preview(
        details: list[dict[str, Any]],
        label: str,
        value: Any,
        keys: tuple[str, ...],
    ) -> None:
        if not isinstance(value, list) or not value:
            return
        names: list[str] = []
        for item in value[:8]:
            if isinstance(item, dict):
                name = next((str(item[key]) for key in keys if item.get(key)), "")
                names.append(name or f"{len(item)} 个字段")
            elif item is not None:
                names.append(str(item))
        suffix = f" 等 {len(value)} 项" if len(value) > len(names) else ""
        if names:
            details.append({"label": label, "value": "、".join(names) + suffix})

    @staticmethod
    def _read_file_summary(result: dict[str, Any]) -> str:
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        source = {**result, **data}
        path = DeepAgentsEventAdapter._read_file_path(source)
        if path:
            file_name = str(path).replace("\\", "/").rstrip("/").split("/")[-1]
            if file_name:
                return f"已读取文件：{file_name}"
        status = str(source.get("status") or "").lower()
        if status in {"failed", "error"} or source.get("success") is False:
            return "读取文件失败"
        return "文件内容已读取"

    @staticmethod
    def _read_file_path(source: dict[str, Any]) -> str:
        for key in ("file_path", "path", "absolute_path", "relative_path", "filename", "file_name"):
            value = source.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
        return ""

    @staticmethod
    def _status_label(status: Any, success: Any) -> str:
        if success is True:
            return "成功"
        if success is False:
            return "失败"
        return {
            "completed": "成功",
            "success": "成功",
            "running": "执行中",
            "failed": "失败",
            "error": "失败",
        }.get(str(status or ""), "")

    @staticmethod
    def _metric_label(key: Any) -> str:
        return {
            "table_count": "表数量",
            "tables_total": "表数量",
            "total_tables": "表数量",
            "field_count": "字段数量",
            "fields_total": "字段数量",
            "total_fields": "字段数量",
            "row_count": "行数",
            "rows_total": "行数",
            "datasource_id": "数据源 ID",
            "data_source_id": "数据源 ID",
            "project_id": "项目 ID",
            "datasource_name": "数据源名称",
            "datasource_type": "数据源类型",
            "storage_mode": "存储模式",
            "summary": "摘要",
            "status": "状态",
            "success": "是否成功",
        }.get(str(key), str(key))

    @staticmethod
    def _presentation_kind_for_tool(key: str) -> str:
        if key == "read_file":
            return "file_read"
        if key == "write_file":
            return "file_write"
        if key in {"search_file", "grep"}:
            return "search"
        if key in {"run_script", "bash", "python"}:
            return "command"
        if key in {"fetch_schemas", "preview_data", "read_database"}:
            return "data_read"
        if key in {"write_artifact"}:
            return "artifact"
        if key.startswith("validate_") or key.startswith("assess_"):
            return "validation"
        if key.startswith("persist_") or key.startswith("commit_"):
            return "business_write"
        return "external"

    @staticmethod
    def _is_internal_runtime_name(name: Any) -> bool:
        return str(name or "").strip() in INTERNAL_RUNTIME_NAMES

    @staticmethod
    def _is_internal_stream_tool(name: Any) -> bool:
        return str(name or "").strip() == "task"

    def _subagent_lifecycle_event(
        self,
        event: dict[str, Any],
        data: dict[str, Any],
        lifecycle: str,
    ) -> dict[str, Any] | None:
        """Build a subagent_started / subagent_completed event for the ``task`` tool."""
        args = data.get("input") if isinstance(data.get("input"), dict) else {}
        subagent_type = str(args.get("subagent_type") or "").strip() or "_general"
        description = str(args.get("description") or args.get("prompt") or "").strip()
        subagent_id = self._run_id(event, "task")
        # tab 标题必须是可读短名，不能是一长串委派文字；委派内容单独作为
        # tab 里的第一条「派发内容」呈现。
        label = _subagent_display_label(subagent_type)
        delegation = str(args.get("prompt") or "").strip() or description
        status = "running" if lifecycle == "started" else (
            "completed" if lifecycle == "completed" else "failed"
        )
        payload: dict[str, Any] = {
            "event_type": f"subagent_{lifecycle}",
            "subagent_id": subagent_id,
            "subagent_type": subagent_type,
            "summary": label,
            "status": status,
            "display": {
                "block_kind": "subagent",
                "title": label,
                "summary": label,
                "presentation_kind": "delegation",
                "subagent_label": label,
            },
        }
        if lifecycle == "started":
            # 主 Agent 派发过去的内容：子 Agent tab 要能看到它收到了什么。
            if delegation:
                payload["display"]["subagent_delegation"] = delegation
        else:
            # `task` 工具的返回就是子代理的最终结论。以前这里只留委派描述、
            # 把结论丢掉，导致右侧子 Agent tab 打开是空的（2026-09-13 修）。
            # 注意：落库时**顶层自定义键会被剥掉，`display` 是整体透传的**，
            # 所以结论必须同时放进 display 才能在子 Agent tab 里看到。
            output_text = self._subagent_output_text(data.get("output"))
            if output_text:
                payload["content"] = output_text
                payload["subagent_transcript"] = output_text
                payload["display"]["subagent_transcript"] = output_text
        return payload

    @classmethod
    def _subagent_output_text(cls, output: Any) -> str:
        """从 `task` 工具输出里取出子代理的最终文本（兼容 str / dict / message）。"""
        if output is None:
            return ""
        if isinstance(output, str):
            return output.strip()
        content = cls._read(output, "content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = [
                str(cls._read(item, "text") or "")
                for item in content
                if isinstance(item, dict)
            ]
            joined = "".join(part for part in parts if part).strip()
            if joined:
                return joined
        messages = cls._read(output, "messages")
        if isinstance(messages, list) and messages:
            return cls._subagent_output_text(messages[-1])
        # LangGraph 的 `task` 工具常常返回 Command：真正的内容藏在 update.messages
        # 或 update 里的文本字段，直接取 content 会拿到空串（子 tab 就空了）。
        update = cls._read(output, "update")
        if isinstance(update, dict):
            update_messages = update.get("messages")
            if isinstance(update_messages, list) and update_messages:
                return cls._subagent_output_text(update_messages[-1])
            for key in ("content", "text", "output", "result", "summary"):
                value = update.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        text = cls._read(output, "text")
        return str(text).strip() if isinstance(text, str) else ""

    def _remember_internal_stream_parent(self, event: dict[str, Any]) -> None:
        run_id = str(event.get("run_id") or event.get("id") or "").strip()
        if run_id:
            self._internal_stream_parent_run_ids.add(run_id)

    def _forget_internal_stream_parent(self, event: dict[str, Any]) -> None:
        run_id = str(event.get("run_id") or event.get("id") or "").strip()
        if run_id:
            self._internal_stream_parent_run_ids.discard(run_id)

    def _is_internal_tool_stream_event(self, event: dict[str, Any]) -> bool:
        if not self._internal_stream_parent_run_ids:
            return False
        parent_ids = event.get("parent_ids")
        if not isinstance(parent_ids, list):
            metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
            parent_ids = metadata.get("parent_ids") if isinstance(metadata.get("parent_ids"), list) else []
        normalized_parent_ids = {str(item) for item in parent_ids if str(item or "").strip()}
        if not normalized_parent_ids:
            return True
        return bool(normalized_parent_ids.intersection(self._internal_stream_parent_run_ids))

    @staticmethod
    def _is_internal_summarization_stream_event(event: dict[str, Any]) -> bool:
        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        return str(metadata.get("lc_source") or "").strip().lower() == "summarization"

    @staticmethod
    def _run_id(event: dict[str, Any], fallback: str) -> str:
        return str(event.get("run_id") or event.get("id") or fallback)

    @staticmethod
    def _read(value: Any, key: str, default: Any = None) -> Any:
        if isinstance(value, dict):
            return value.get(key, default)
        return getattr(value, key, default)
