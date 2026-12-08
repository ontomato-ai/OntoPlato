"""Project raw Harness runtime events into user-facing timeline events."""

from __future__ import annotations

import uuid
from typing import Any, Dict, Iterable, List

from services.ai_runtime.deepagents_event_adapter import DeepAgentsEventAdapter
from services.ai_runtime.message_content import strip_legacy_reasoning_markers
from services.ai_runtime.model_request_events import MODEL_REQUEST_FAILURE_CODES
from services.ai_runtime.runtime_display_compaction import (
    finalize_builtin_tool_display,
    looks_internal_message,
)
from services.ai_runtime.runtime_event_catalog import (
    DISPLAY_RUNTIME_EVENTS,
    VISIBLE_RUNTIME_EVENTS,
)
from services.tools.registry import get_tool_registry
from services.tools.tool_result import sanitize_tool_error_message


SCRIPT_TOOLS = {
    "bash",
    "python",
    "run_script",
    "run_python_analysis_snippet",
}

SINGLETON_DISPLAY_TOOLS = {
    "fetch_schemas",
    "preview_data",
    "apply_datasource_operations",
    "inspect_mapping_context",
    "apply_mapping_operations",
    "get_ontology_entity_detail",
}

MULTI_INSTANCE_DISPLAY_TOOLS = {
    "apply_quality_report_operations",
    "profile_data_quality",
}

# VISIBLE_RUNTIME_EVENTS / DISPLAY_RUNTIME_EVENTS are imported from
# runtime_event_catalog — the single vocabulary fact source shared with the
# SSE contract and the frontend-generated catalog.

USER_HIDDEN_RUNTIME_KEYS = {
    "report_id",
    "artifact_id",
    "execution_snapshot_id",
    "agent_run_id",
    "root_trace_id",
    "trace_id",
}

def sanitize_user_visible_runtime_payload(value: Any) -> Any:
    """Remove runtime persistence identifiers from user-facing replay payloads."""
    if isinstance(value, dict):
        event_type = str(value.get("event_type") or "").strip()
        # Artifact-created events are the navigation contract: the frontend
        # needs this one identifier to open the persisted artifact. Keep it at
        # the event envelope while continuing to hide artifact IDs nested in
        # generic tool results and traces.
        preserve_artifact_id = event_type in {"artifact_created", "display_artifact"}
        cleaned = {
            str(key): sanitize_user_visible_runtime_payload(item)
            for key, item in value.items()
            if str(key) not in USER_HIDDEN_RUNTIME_KEYS
            or (str(key) == "artifact_id" and preserve_artifact_id)
        }
        if str(cleaned.get("event_type") or "") in {
            "assistant_message_delta",
            "done",
        }:
            for key in (
                "content",
                "delta",
                "summary",
                "final_summary",
                "contract_summary",
                "assistant_message",
            ):
                if isinstance(cleaned.get(key), str):
                    cleaned[key] = strip_legacy_reasoning_markers(cleaned[key])
            display = cleaned.get("display")
            if isinstance(display, dict) and isinstance(display.get("summary"), str):
                display["summary"] = strip_legacy_reasoning_markers(display["summary"])
        return cleaned
    if isinstance(value, list):
        return [sanitize_user_visible_runtime_payload(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_user_visible_runtime_payload(item) for item in value]
    return value


class RuntimeDisplayProjector:
    """Backend-owned presentation projector for AI Workbench replay/live display."""

    def __init__(self, *, tool_registry: Any | None = None) -> None:
        self._adapter = DeepAgentsEventAdapter()
        self._tool_registry = tool_registry or get_tool_registry()

    def project(self, events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        rows = [dict(event or {}) for event in events if isinstance(event, dict)]
        rows.sort(key=lambda item: int(item.get("sequence") or 0))
        rows = [event for event in rows if not self._is_suspending_tool_event(event)]
        def turn_tool_key(event: Dict[str, Any], key: str) -> tuple[str, str]:
            return (str(event.get("source_message_id") or event.get("message_id") or ""), key)

        terminal_tool_call_ids = {
            turn_tool_key(event, str(event.get("tool_call_id") or ""))
            for event in rows
            if str(event.get("event_type") or "") in {"tool_call_finished", "tool_call_failed"}
            and event.get("tool_call_id")
        }
        explicit_display_groups = {
            turn_tool_key(event, str(event.get("group_id") or ""))
            for event in rows
            if str(event.get("event_type") or "") == "display_tool_step"
            and event.get("group_id")
        }
        terminal_tool_keys = {
            turn_tool_key(event, self._tool_key(event))
            for event in rows
            if str(event.get("event_type") or "") in {"tool_call_finished", "tool_call_failed"}
            and self._tool_key(event)
        }
        # 显式 display_tool_step 里已经给出终态（completed/failed 等）的 tool_call_id。
        # 同一 tool_call_id 若同时存在 running 与 completed 两张卡片（旧数据里
        # group_id 为空、event_id 被持久化时加 :2 后缀导致无法合并），必须把
        # running 卡片收敛掉，否则会话里会残留一个一直转圈的卡片。
        terminal_display_tool_call_ids = {
            turn_tool_key(event, str(event.get("tool_call_id") or ""))
            for event in rows
            if str(event.get("event_type") or "") == "display_tool_step"
            and str(event.get("tool_call_id") or "")
            and self._display_status_is_terminal(str(event.get("status") or ""))
        }
        # 一个 tool_call_id 只要存在任一终态（raw finished/failed 或终态 display），
        # 就认为它已经结束：running 卡片据此收敛，raw started 也不再投影。
        all_terminal_tool_call_ids = terminal_tool_call_ids | terminal_display_tool_call_ids

        # 原生文件/搜索/命令工具的 **args 只在 started 事件上**（finished 事件没有 args），
        # 而原生工具的事件名决定投影只保留一张卡片：终态卡片因此拿不到目标文件，
        # 卡片就只能显示「读取文件 / 文件内容已读取」——同一轮读多个文件时几张卡看起来
        # 完全一样（用户 2026-09-28 报的"更新文件重复三张"就是这一类）。这里先把同一
        # tool_call_id 的 args 收集起来，投影时回填，卡片才能带上目标标识。
        args_by_tool_call_id: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            if not str(row.get("event_type") or "").startswith("tool_call_"):
                continue
            call_id = str(row.get("tool_call_id") or "").strip()
            args = row.get("args")
            if not call_id or call_id in args_by_tool_call_id or not isinstance(args, dict) or not args:
                continue
            args_by_tool_call_id[call_id] = dict(args)

        projected: List[Dict[str, Any]] = []
        seen_display_tool_keys: set[str] = set()
        seen_display_groups: set[tuple[str, str]] = set()
        for event in rows:
            event_type = str(event.get("event_type") or "")
            tool_key = self._tool_key(event)

            if event_type in DISPLAY_RUNTIME_EVENTS:
                if (
                    event_type == "display_tool_step"
                    and str(event.get("tool_call_id") or "")
                    and self._display_status_is_running(str(event.get("status") or ""))
                    and turn_tool_key(event, str(event.get("tool_call_id") or "")) in all_terminal_tool_call_ids
                ):
                    continue
                projected.append(self._ensure_display_defaults(event))
                continue

            if event_type.startswith("tool_call_"):
                display_group_id = self._display_group_id(event, tool_key)
                if display_group_id and turn_tool_key(event, display_group_id) in explicit_display_groups:
                    continue
                tool_call_id = str(event.get("tool_call_id") or "")
                if tool_call_id and turn_tool_key(event, tool_call_id) in terminal_display_tool_call_ids:
                    continue
                if event_type == "tool_call_started" and turn_tool_key(event, tool_call_id) in terminal_tool_call_ids:
                    continue
                if event_type == "tool_call_started" and turn_tool_key(event, tool_key) in terminal_tool_keys:
                    continue
                tool_step = self._project_tool_step(
                    event,
                    tool_key,
                    args_by_tool_call_id=args_by_tool_call_id,
                )
                if tool_step:
                    projected_group_id = str(tool_step.get("group_id") or "")
                    if projected_group_id and turn_tool_key(event, projected_group_id) in seen_display_groups:
                        continue
                    display_tool_key = str(tool_step.get("display_tool_key") or tool_key or "")
                    if display_tool_key and display_tool_key != tool_key and display_tool_key in seen_display_tool_keys:
                        continue
                    self._attach_debug_trace_id(tool_step, event)
                    projected.append(tool_step)
                    if projected_group_id:
                        seen_display_groups.add(turn_tool_key(event, projected_group_id))
                    if display_tool_key:
                        seen_display_tool_keys.add(display_tool_key)
                continue

            visible = self._project_visible_runtime_event(event)
            if visible:
                self._attach_debug_trace_id(visible, event)
                projected.append(visible)

        return sanitize_user_visible_runtime_payload(projected)

    @staticmethod
    def _attach_debug_trace_id(item: Dict[str, Any], event: Dict[str, Any]) -> None:
        """给每个可见投影项补「排查用 ID」（用户 2026-10-29：每轮结束可复制请求 ID）。

        ``USER_HIDDEN_RUNTIME_KEYS`` 会把 ``root_trace_id`` / ``agent_run_id`` 从用户
        可见 payload 里剔除（它们属于运行时持久化标识，不该出现在回放正文里）；
        但排查时需要把本轮执行链 ID 给用户复制，所以这里显式补一个**只用于展示/
        复制**的 ``debug_trace_id``：优先执行链 ``root_trace_id``，其次 ``agent_run_id``。
        它不参与鉴权、导航或任何业务判断，只是方便贴给管理员查执行链/监测中心。
        """
        if not isinstance(item, dict):
            return
        existing = str(item.get("debug_trace_id") or "").strip()
        if existing:
            return
        debug_id = str(event.get("root_trace_id") or "").strip() or str(
            event.get("agent_run_id") or ""
        ).strip()
        if debug_id:
            item["debug_trace_id"] = debug_id

    def _is_suspending_tool_event(self, event: Dict[str, Any]) -> bool:
        event_type = str(event.get("event_type") or "")
        if not (
            event_type.startswith("tool_call_")
            or event_type == "display_tool_step"
        ):
            return False
        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        if "suspends_run" in metadata:
            return metadata.get("suspends_run") is True
        tool_key = self._tool_key(event)
        if not tool_key:
            return False
        try:
            definition = self._tool_registry.get_active_tools().get(tool_key)
        except Exception:
            return False
        return bool(definition and getattr(definition, "suspends_run", False))

    @staticmethod
    def _file_target_detail(event: Dict[str, Any]) -> Dict[str, str] | None:
        """原生文件类工具的目标路径明细（读/写/编辑），供前端在收起态标出目标。"""
        from services.ai_runtime.runtime_display_compaction import (
            read_file_path_from_event,
        )

        path = read_file_path_from_event(event)
        if not path:
            return None
        return {"label": "文件", "value": str(path)}

    def _project_tool_step(
        self,
        event: Dict[str, Any],
        tool_key: str,
        *,
        args_by_tool_call_id: Dict[str, Dict[str, Any]] | None = None,
    ) -> Dict[str, Any] | None:
        # 终态事件没有 args：用同一 tool_call_id 上采集到的 args 回填，让标题/摘要/明细
        # 都能带上目标（读/写了哪个文件、grep 什么模式、执行了什么命令）。
        if args_by_tool_call_id:
            call_id = str(event.get("tool_call_id") or "").strip()
            cached_args = args_by_tool_call_id.get(call_id) if call_id else None
            current_args = event.get("args")
            if cached_args and not (isinstance(current_args, dict) and current_args):
                event = {**event, "args": dict(cached_args)}
        status = self._tool_status(event)
        result = self._result_payload(event)
        result = self._adapter._normalize_tool_result_payload(result)
        if status == "running":
            result = dict(result)
            result["status"] = "running"
            result.pop("success", None)
        display_tool_key = self._display_tool_key(tool_key, result)
        status = self._tool_status({**event, **result})
        display = self._adapter._display_for_tool(display_tool_key, status=status, result=result)
        event_display = event.get("display") if isinstance(event.get("display"), dict) else {}
        if event_display:
            event_display = self._adapter._sanitize_display(event_display)
            display = {**display, **{key: value for key, value in event_display.items() if value not in (None, "")}}
        if display_tool_key in SCRIPT_TOOLS:
            display["title"] = "运行代码"
            display["presentation_kind"] = "command"
            display["capability_domain"] = "DeepAgents 工作区"
            display["summary"] = self._safe_command_summary(event, result) or display.get("summary")
        elif display_tool_key == "task":
            display["title"] = display.get("title") or "委派子任务"
            display["block_kind"] = "subagent"
            display["presentation_kind"] = "delegation"
            display["capability_domain"] = "Harness 子任务"
        display["block_kind"] = display.get("block_kind") or "tool"
        display["summary"] = display.get("summary") or event.get("summary") or event.get("message") or ""
        # P1-3c: the backend is the single projection authority. Builtin tool
        # cards get their final title/summary here; the frontend renders the
        # precomputed payload verbatim.
        display = finalize_builtin_tool_display(
            {**event, "tool_key": tool_key, "status": status},
            display,
        )
        # 目标文件进 display.details：回放把 args 剥掉后，前端只有靠这条明细才能标出
        # 「读/写了哪个文件」，同一轮多文件才不会显示成几张一模一样的卡片。
        file_target = self._file_target_detail(event)
        if file_target:
            display["details"] = [
                file_target,
                *[
                    row
                    for row in (display.get("details") or [])
                    if str((row or {}).get("label") or "").strip() != "文件"
                ],
            ]
        display["details"] = display.get("details") or self._tool_detail_rows([event])
        artifacts = self._enrich_artifacts_for_tool_display(
            self._artifacts(event),
            result=result,
        )
        return self._display_event(
            event,
            event_type="display_tool_step",
            group_id=self._display_group_id(
                event,
                display_tool_key,
                artifacts=artifacts,
            ),
            display=display,
            extra={
                "tool_key": tool_key,
                "display_tool_key": display_tool_key,
                "tool_call_id": event.get("tool_call_id"),
                "status": status,
                "trace": self._tool_trace(event, result=result, display_tool_key=display_tool_key),
                "artifacts": artifacts,
                "files": self._files(event),
                "action_links": event.get("action_links") or [],
            },
        )

    @staticmethod
    def _display_group_id(
        event: Dict[str, Any],
        display_tool_key: str,
        *,
        artifacts: list[Any] | None = None,
    ) -> str:
        if display_tool_key in SINGLETON_DISPLAY_TOOLS:
            turn_id = str(
                event.get("source_message_id")
                or event.get("message_id")
                or event.get("execution_id")
                or event.get("conversation_id")
                or "runtime"
            ).strip()
            artifact_group_ids = RuntimeDisplayProjector._artifact_group_ids(artifacts or [])
            if artifact_group_ids:
                return f"{turn_id}:tool:{display_tool_key}:artifact_group:{artifact_group_ids[0]}"
            return f"{turn_id}:tool:{display_tool_key}"
        if display_tool_key in MULTI_INSTANCE_DISPLAY_TOOLS:
            return str(event.get("tool_call_id") or event.get("event_id") or "").strip()
        return str(event.get("tool_call_id") or event.get("event_id") or "")

    def _project_visible_runtime_event(self, event: Dict[str, Any]) -> Dict[str, Any] | None:
        event_type = str(event.get("event_type") or "")
        if event_type == "state_patch":
            return self._project_ask_state_patch(event)
        if event_type == "ontology_progress":
            # 控制信号：前端据此在工具完成时去抖刷新本体图谱（渐进涌现）。
            # 原样透传，不渲染成可见时间线条目。
            return dict(event)
        if event_type == "business_progress":
            # 控制信号：前端据此在工具完成时即时透出业务刷新事件（如
            # goal_updated，供 GoalBar 渐进刷新）。原样透传，不渲染成可见条目。
            return dict(event)
        if event_type not in VISIBLE_RUNTIME_EVENTS:
            return None
        event_display = event.get("display") if isinstance(event.get("display"), dict) else {}
        if event_display.get("hidden") is True:
            return None
        if event_type == "model_request_status":
            return self._project_model_request(event)
        projected = dict(event)
        display = dict(projected.get("display") or {})
        # P1-3c: internal assistant content never becomes a user-visible
        # bubble in the display view (the raw view keeps it for transcripts).
        if event_type == "assistant_message_delta" and any(
            looks_internal_message(projected.get(key))
            for key in ("content", "delta", "summary")
        ):
            return None
        if event_type == "artifact_created":
            display.setdefault("title", "产物已生成")
            display.setdefault("block_kind", "artifact")
            display.setdefault("presentation_kind", "artifact")
        elif event_type == "context_compaction":
            display.setdefault("title", "上下文已压缩")
            display.setdefault("summary", self._compaction_summary_text(event))
            display.setdefault("block_kind", "context_compaction")
            display.setdefault("presentation_kind", "context_compaction")
            display.setdefault("collapsible", True)
        elif event_type == "context_snapshot_created":
            loaded_skills = [
                str(key).strip()
                for key in (event.get("loaded_skills") or [])
                if str(key).strip()
            ]
            if not loaded_skills:
                # 兼容旧事件（只有 skill_key）与明确路由入口。
                skill_key = str(event.get("skill_key") or "").strip()
                if skill_key:
                    loaded_skills = [skill_key]
            if loaded_skills:
                display.setdefault("title", "已加载 Skill")
                display.setdefault("summary", "、".join(loaded_skills))
                display.setdefault("block_kind", "context_snapshot")
                display.setdefault("presentation_kind", "context_snapshot")
                display.setdefault("collapsible", True)
            else:
                # 无 Skill 加载（如「继续」未路由到 Skill）时不渲染成可见条目。
                return None
        elif event_type == "error":
            display.setdefault("title", "执行失败")
            display.setdefault("summary", self._error_message(event) or event.get("summary") or "")
            display.setdefault("block_kind", "error")
            display.setdefault("presentation_kind", "validation")
        elif event_type == "waiting_user_input":
            display.setdefault("title", "等待用户输入")
            display.setdefault("block_kind", "interaction")
            display.setdefault("presentation_kind", "user_input")
        elif event_type == "runtime_stage":
            runtime_stage = str(event.get("runtime_stage") or event.get("stage") or "").strip()
            titles = {
                "queued": "任务已排队",
                "preparing_context": "正在准备上下文",
                "waiting_first_token": "正在等待模型响应",
                "model_streaming": "正在生成回复",
                "tool_running": "正在处理任务",
                "quality_review": "正在检查结果",
                "finalizing": "正在整理结果",
            }
            display.setdefault("title", titles.get(runtime_stage, "正在执行"))
            display.setdefault("summary", "")
            display.setdefault("block_kind", "state")
            display.setdefault("presentation_kind", "state")
        elif event_type == "tool_retry_exhausted":
            display.setdefault("title", "重复失败提示")
            display.setdefault("summary", event.get("summary") or "工具重复调用失败，请核对错误和参数后继续。")
            display.setdefault("block_kind", "state")
            display.setdefault("presentation_kind", "validation")
        elif event_type in {
            "quality_agent_activity_changed",
            "quality_review_evaluated",
            "quality_review_skipped",
        }:
            if event_type in {"quality_review_evaluated", "quality_review_skipped"}:
                projected["event_type"] = "quality_agent_activity_changed"
            projected.setdefault("agent_role", "quality")
            if event_type == "quality_review_skipped":
                projected.setdefault("status", "skipped")
                display.setdefault("title", "质检未执行")
                display.setdefault(
                    "summary",
                    event.get("summary") or "本轮 required 质检未执行。",
                )
            else:
                display.setdefault("title", "质检 Agent 有新活动")
                display.setdefault("summary", event.get("summary") or "质检 Agent 的只读运行记录已更新。")
            display.setdefault("block_kind", "state")
            display.setdefault("presentation_kind", "validation")
            display.setdefault("agent_role", "quality")
        elif event_type.startswith("subagent_"):
            display.setdefault("title", "子任务")
            display.setdefault("summary", event.get("summary") or "")
            display.setdefault("block_kind", "subagent")
            display.setdefault("presentation_kind", "delegation")
        elif event_type == "done":
            failure = _done_model_failure_display(event)
            if failure:
                # 失败轮次的 done 事件以前一律投影成「执行完成」（用户 2026-10-30 反馈：
                # 429 限流那轮界面上看着"跑完了"，正文却是空的，看不出是限流）。
                display.setdefault("title", failure["title"])
                display.setdefault("summary", failure["summary"])
                display.setdefault("block_kind", "error")
                display.setdefault("presentation_kind", "validation")
                display.setdefault("state", "failed")
            else:
                display.setdefault("title", "执行完成")
                display.setdefault("block_kind", "state")
                display.setdefault("presentation_kind", "state")
        projected["display"] = display
        return projected

    @staticmethod
    def _project_ask_state_patch(event: Dict[str, Any]) -> Dict[str, Any] | None:
        """Expose only the user-input lifecycle from an internal state patch."""

        direct_patch = event.get("patch") if isinstance(event.get("patch"), dict) else {}
        structured_payload = event.get("structured_payload")
        structured_patch = (
            structured_payload.get("patch")
            if isinstance(structured_payload, dict)
            and isinstance(structured_payload.get("patch"), dict)
            else {}
        )
        patch = {**direct_patch, **structured_patch}
        nested_interrupt = patch.get("interrupt") if isinstance(patch.get("interrupt"), dict) else {}

        def text_value(*values: Any) -> str:
            for value in values:
                text = str(value or "").strip()
                if text:
                    return text
            return ""

        ask_request_id = text_value(
            event.get("ask_request_id"),
            event.get("request_id"),
            patch.get("ask_request_id"),
            patch.get("request_id"),
            nested_interrupt.get("ask_request_id"),
            nested_interrupt.get("request_id"),
        )
        interrupt_id = text_value(
            event.get("interrupt_id"),
            event.get("interruptId"),
            patch.get("interrupt_id"),
            patch.get("interruptId"),
            nested_interrupt.get("interrupt_id"),
            nested_interrupt.get("interruptId"),
        )
        ask_status = text_value(
            event.get("ask_status"),
            event.get("askStatus"),
            patch.get("ask_status"),
            patch.get("askStatus"),
            nested_interrupt.get("ask_status"),
            nested_interrupt.get("askStatus"),
        ).lower()
        has_interrupt_replacement = isinstance(patch.get("interrupt"), dict)
        if has_interrupt_replacement and not ask_status:
            ask_status = "pending"
        if not ask_status or not (ask_request_id or interrupt_id or has_interrupt_replacement):
            return None

        safe_interrupt: Dict[str, Any] = {}
        safe_interrupt_keys = (
            "ask_request_id",
            "request_id",
            "interrupt_id",
            "interruptId",
            "source_message_id",
            "sourceMessageId",
            "question",
            "summary",
            "param_name",
            "param_type",
            "options",
            "questions",
            "context",
            "blocking",
            "interaction_kind",
            "credential_required",
            "draft_id",
            "credential_endpoint",
            "fields",
            "checkpoint_thread_id",
            "checkpoint_ns",
            "ask_status",
        )
        for key in safe_interrupt_keys:
            if key in nested_interrupt and nested_interrupt[key] is not None:
                safe_interrupt[key] = nested_interrupt[key]
        if ask_request_id:
            safe_interrupt.setdefault("ask_request_id", ask_request_id)
        if interrupt_id:
            safe_interrupt.setdefault("interrupt_id", interrupt_id)
        if ask_status:
            safe_interrupt.setdefault("ask_status", ask_status)

        safe_patch: Dict[str, Any] = {}
        if "interrupt" in patch:
            safe_patch["interrupt"] = safe_interrupt if has_interrupt_replacement else None
        for key in (
            "ask_request_id",
            "request_id",
            "interrupt_id",
            "interruptId",
            "ask_status",
            "askStatus",
            "answer",
            "answer_content",
            "questions",
            "question",
            "summary",
            "param_name",
            "param_type",
            "options",
            "context",
            "blocking",
        ):
            if key in patch and patch[key] is not None:
                safe_patch[key] = patch[key]
        if ask_request_id:
            safe_patch.setdefault("ask_request_id", ask_request_id)
        if interrupt_id:
            safe_patch.setdefault("interrupt_id", interrupt_id)
        safe_patch.setdefault("ask_status", ask_status)
        if has_interrupt_replacement:
            for key in ("questions", "question", "summary", "param_name", "param_type", "options", "context", "blocking"):
                if key in safe_interrupt and key not in safe_patch:
                    safe_patch[key] = safe_interrupt[key]

        display_title = {
            "resolved": "用户已回复",
            "answered": "用户已回复",
            "submitted": "用户已提交",
            "cancelled": "询问已取消",
            "canceled": "询问已取消",
        }.get(ask_status, "等待用户输入")
        payload: Dict[str, Any] = {
            "event_id": event.get("event_id") or event.get("id"),
            "event_type": "state_patch",
            "visibility": "user_safe",
            "sequence": event.get("sequence"),
            "timestamp": event.get("timestamp") or event.get("created_at"),
            "created_at": event.get("created_at") or event.get("timestamp"),
            "conversation_id": event.get("conversation_id"),
            "message_id": event.get("message_id"),
            "source_message_id": event.get("source_message_id") or event.get("message_id"),
            "parent_message_id": event.get("parent_message_id") or event.get("source_message_id") or event.get("message_id"),
            "module": event.get("module"),
            "stage": event.get("stage"),
            "project_id": event.get("project_id"),
            "status": event.get("status"),
            "ask_request_id": ask_request_id,
            "interrupt_id": interrupt_id,
            "ask_status": ask_status,
            "patch": safe_patch,
            "display": {
                "title": display_title,
                "block_kind": "interaction",
                "presentation_kind": "user_input",
            },
        }
        answer = safe_patch.get("answer")
        if answer is not None:
            payload["answer"] = answer
        if safe_patch.get("answer_content") is not None:
            payload["answer_content"] = safe_patch["answer_content"]
        return sanitize_user_visible_runtime_payload(
            {key: value for key, value in payload.items() if value is not None}
        )

    def _project_model_request(self, event: Dict[str, Any]) -> Dict[str, Any] | None:
        model_request_id = str(event.get("model_request_id") or "").strip()
        if not model_request_id:
            return None
        state = str(event.get("state") or "waiting").strip().lower()
        phase = str(event.get("phase") or "waiting_first_chunk").strip().lower()
        retry_count = self._safe_int(event.get("retry_count"), 0)
        max_retries = self._safe_int(event.get("max_retries"), 0)
        attempt = max(1, self._safe_int(event.get("attempt"), retry_count + 1))
        max_attempts = max(1, self._safe_int(event.get("max_attempts"), max_retries + 1))
        reason = event.get("reason") if isinstance(event.get("reason"), dict) else {}
        reason_code = str(reason.get("code") or "unknown_model_error")
        reason_summary = str(reason.get("summary") or "模型请求未能完成")
        reason_status_code = reason.get("status_code")
        reason_provider_message = str(reason.get("provider_message") or "").strip()
        diagnostic_id = str(event.get("diagnostic_id") or "").strip()
        display_key = f"model-request:{model_request_id}"

        display: Dict[str, Any] = {
            "display_key": display_key,
            "operation": "upsert",
            "block_kind": "model_request",
            "presentation_kind": "model_request",
        }
        # 上下文压缩摘要透传：前端主对话流据此展示"已做上下文压缩"的用户可见提示。
        context_compaction = event.get("context_compaction")
        if isinstance(context_compaction, dict) and context_compaction:
            display["context_compaction"] = dict(context_compaction)
        display_state = state
        if state == "completed" and retry_count <= 0:
            display.update(
                {
                    "operation": "remove",
                    "title": "模型请求已完成",
                    "summary": "",
                    "state": "completed",
                }
            )
        elif state in {"completed", "recovered"} and retry_count > 0:
            display_state = "recovered"
            display.update(
                {
                    "title": "模型请求已恢复",
                    "summary": f"自动重试 {retry_count} 次",
                    "compact_label": "已恢复",
                    "compact_summary": f"重试 {retry_count} 次",
                    "state": "recovered",
                }
            )
        elif state == "retrying":
            delay_ms = max(0, self._safe_int(event.get("next_delay_ms"), 0))
            delay_text = self._duration_seconds_text(delay_ms)
            summary = reason_summary
            if delay_ms > 0:
                summary += f" · 第 {attempt} 次请求将在 {delay_text}后开始"
            display.update(
                {
                    "title": "模型响应异常，正在重试",
                    "summary": summary,
                    "compact_label": "重试中",
                    "compact_summary": f"第 {attempt} / {max_attempts} 次",
                    "state": "retrying",
                    "status_code": reason_status_code,
                    "provider_message": reason_provider_message,
                }
            )
        elif state == "compacting":
            # provider 报上下文超长后，平台会自动压缩并重试同一轮：这里明确告诉用户
            # 「正在压缩」，而不是把 provider 的 400 原文抛出来（用户 2026-09-29 反馈）。
            display.update(
                {
                    "title": "上下文超过模型上限，正在自动压缩",
                    "summary": (
                        reason_summary
                        or "本轮上下文超过模型可接受长度，平台正在压缩后重试"
                    ),
                    "compact_label": "压缩中",
                    "compact_summary": "压缩上下文后自动重试",
                    "state": "compacting",
                    "status_code": reason_status_code,
                    "provider_message": reason_provider_message,
                }
            )
        elif state == "streaming":
            display.update(
                {
                    "title": "模型正在生成回复",
                    "summary": "",
                    "compact_label": "生成中",
                    "compact_summary": "",
                    "state": "streaming",
                }
            )
        elif state == "failed":
            failed_summary = reason_summary
            if attempt > 1:
                # 已经历自动重试仍失败，明确告知用户请求次数，避免误以为平台未做任何恢复。
                failed_summary = f"{reason_summary}（已请求 {attempt} 次）"
            failed_detail_items: list[Dict[str, Any]] = [
                {"label": "失败位置", "value": self._model_request_phase_label(phase)},
                {"label": "失败原因", "value": reason_summary},
            ]
            if reason_status_code is not None:
                failed_detail_items.append(
                    {"label": "HTTP 状态码", "value": str(reason_status_code)}
                )
            if reason_provider_message:
                failed_detail_items.append(
                    {"label": "模型返回内容", "value": reason_provider_message}
                )
            failed_detail_items.extend(
                [
                    {"label": "请求次数", "value": f"{attempt} 次"},
                    {"label": "诊断编号", "value": diagnostic_id or "未生成"},
                ]
            )
            display.update(
                {
                    "title": "模型请求失败",
                    "summary": failed_summary,
                    "compact_label": "请求失败",
                    "compact_summary": failed_summary,
                    "state": "failed",
                    "status_code": reason_status_code,
                    "provider_message": reason_provider_message,
                    "detail_items": failed_detail_items,
                    "actions": [
                        {
                            "key": "retry",
                            "label": "重新请求",
                            "source_message_id": event.get("parent_message_id")
                            or event.get("source_message_id")
                            or event.get("message_id"),
                        },
                        {
                            "key": "diagnostics",
                            "label": "测试模型链路",
                            "diagnostic_id": diagnostic_id,
                        },
                        {
                            "key": "execution_detail",
                            "label": "查看执行详情",
                            "model_request_id": model_request_id,
                            "execution_ref": str(event.get("root_trace_id") or "").strip(),
                        },
                    ],
                }
            )
        else:
            waited_ms = max(0, self._safe_int(event.get("waited_ms"), 0))
            display.update(
                {
                    "title": "正在等待模型响应",
                    "summary": (
                        f"已等待 {self._duration_seconds_text(waited_ms)}"
                        if waited_ms > 0
                        else "正在连接模型"
                    ),
                    "compact_label": "等待响应",
                    "compact_summary": (
                        f"已等待 {self._duration_seconds_text(waited_ms)}"
                        if waited_ms > 0
                        else ""
                    ),
                    "state": "waiting",
                }
            )

        return self._display_event(
            event,
            event_type="display_model_request",
            group_id=display_key,
            display=display,
            extra={
                "model_request_id": model_request_id,
                "diagnostic_id": diagnostic_id,
                "state": display_state,
                "phase": phase,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "retry_count": retry_count,
                "max_retries": max_retries,
                "retryable": bool(event.get("retryable", False)),
                "reason": {
                    "code": reason_code,
                    "summary": reason_summary,
                    "status_code": reason_status_code,
                    "provider_message": reason_provider_message,
                }
                if state in {"retrying", "failed"}
                else None,
            },
        )

    @staticmethod
    def _safe_int(value: Any, fallback: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback

    @staticmethod
    def _duration_seconds_text(milliseconds: int) -> str:
        seconds = max(0, int(milliseconds)) / 1000
        if seconds.is_integer():
            return f"{int(seconds)} 秒"
        return f"{seconds:.1f} 秒"

    @staticmethod
    def _model_request_phase_label(phase: str) -> str:
        return {
            "connecting": "连接模型",
            "waiting_first_chunk": "等待首次响应",
            "waiting_first_content": "等待有效响应",
            "stream_silent": "生成过程中",
            "streaming": "生成过程中",
            "request_validation": "请求校验",
        }.get(str(phase or ""), "模型请求")

    @staticmethod
    def _compaction_summary_text(event: Dict[str, Any]) -> str:
        pruned = int(event.get("pruned_tool_result_count") or 0)
        artifact_count = int(event.get("artifact_count") or 0)
        offloaded = int(event.get("offloaded_user_message_count") or 0)
        summarized = int(event.get("summarized_message_count") or 0)
        saved_tokens = int(event.get("saved_estimated_tokens") or 0)
        parts: list[str] = []
        if summarized > 0:
            # 摘要式压缩（含 provider 报上下文超长后的自动压缩）用「几条 / 省多少」说清，
            # 对齐 DSH 的「已压缩 N 条历史记录（约 X tokens）」。
            text = f"已压缩 {summarized} 条历史记录"
            if saved_tokens > 0:
                text += f"（约省 {saved_tokens} tokens）"
            parts.append(text)
        if pruned > 0:
            parts.append(f"已裁剪 {pruned} 个历史工具结果")
        if artifact_count > 0:
            parts.append(f"已转存 {artifact_count} 个大结果")
        if offloaded > 0:
            parts.append(f"已转存 {offloaded} 条长消息")
        return "、".join(parts) if parts else "已压缩上下文"

    def _ensure_display_defaults(self, event: Dict[str, Any]) -> Dict[str, Any]:
        projected = dict(event)
        display = dict(projected.get("display") or {})
        display.setdefault("title", projected.get("summary") or "执行过程")
        display.setdefault("block_kind", "process" if projected.get("event_type") == "display_process_group" else "tool")
        if display.get("block_kind") == "skill":
            display.setdefault("presentation_kind", "context")
        else:
            display.setdefault("presentation_kind", "search" if display.get("block_kind") == "process" else "external")
        projected["display"] = display
        return projected

    def _display_event(
        self,
        source: Dict[str, Any],
        *,
        event_type: str,
        display: Dict[str, Any],
        group_id: str = "",
        extra: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        stable_id = group_id or str(source.get("event_id") or uuid.uuid4().hex[:16])
        payload = {
            "event_id": f"disp_{stable_id}"[:100],
            "event_type": event_type,
            "visibility": "user_safe",
            "sequence": source.get("sequence"),
            "timestamp": source.get("timestamp") or source.get("created_at"),
            "created_at": source.get("created_at") or source.get("timestamp"),
            "conversation_id": source.get("conversation_id"),
            "message_id": source.get("message_id"),
            "source_message_id": source.get("source_message_id") or source.get("message_id"),
            "parent_message_id": source.get("parent_message_id") or source.get("source_message_id") or source.get("message_id"),
            "module": source.get("module"),
            "stage": source.get("stage"),
            "project_id": source.get("project_id"),
            "group_id": group_id or None,
            "display": display,
        }
        if extra:
            payload.update(extra)
        return {key: value for key, value in payload.items() if value is not None}

    @staticmethod
    def _tool_key(event: Dict[str, Any]) -> str:
        return str(event.get("tool_key") or event.get("tool_name") or event.get("name") or "").strip()

    @staticmethod
    def _display_tool_key(tool_key: str, result: Dict[str, Any]) -> str:
        inner_key = str(result.get("tool_key") or "").strip() if isinstance(result, dict) else ""
        if inner_key and inner_key != tool_key and str(result.get("version") or "") == "v2":
            return inner_key
        return tool_key

    _TERMINAL_DISPLAY_STATUSES = {"completed", "success", "failed", "error", "skipped", "ended"}
    _RUNNING_DISPLAY_STATUSES = {"running", "pending", "queued", "waiting", "started", "in_progress", "tool_running"}

    @staticmethod
    def _display_status_is_running(status: str) -> bool:
        return str(status or "").strip().lower() in RuntimeDisplayProjector._RUNNING_DISPLAY_STATUSES

    @staticmethod
    def _display_status_is_terminal(status: str) -> bool:
        return str(status or "").strip().lower() in RuntimeDisplayProjector._TERMINAL_DISPLAY_STATUSES

    @staticmethod
    def _tool_status(event: Dict[str, Any]) -> str:
        if event.get("success") is False or str(event.get("event_type") or "") == "tool_call_failed":
            return "failed"
        if str(event.get("event_type") or "") == "tool_call_started":
            return "running"
        return "completed"

    @staticmethod
    def _result_payload(event: Dict[str, Any]) -> Dict[str, Any]:
        payload = event.get("result_payload") or event.get("result") or event.get("data")
        if isinstance(payload, dict):
            merged = dict(payload)
        else:
            merged = {}
        if event.get("summary") and not merged.get("summary"):
            merged["summary"] = event.get("summary")
        if isinstance(event.get("display"), dict):
            merged["display"] = event.get("display")
        if event.get("success") is not None:
            merged["success"] = event.get("success")
        return merged

    def _tool_detail_rows(self, events: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
        details = []
        for event in events:
            tool_key = RuntimeDisplayProjector._tool_key(event) or "工具"
            event_display = event.get("display") if isinstance(event.get("display"), dict) else {}
            label = str(event_display.get("title") or self._localized_tool_label(tool_key))
            status = {
                "tool_call_started": "开始",
                "tool_call_finished": "完成",
                "tool_call_failed": "失败",
            }.get(str(event.get("event_type") or ""), str(event.get("status") or ""))
            details.append({"label": label, "value": status})
        return details

    @staticmethod
    def _safe_command_summary(event: Dict[str, Any], result: Dict[str, Any]) -> str:
        status = RuntimeDisplayProjector._tool_status({**event, **result})
        if status == "running":
            return "正在通过 DeepAgents 工作区能力处理文件或运行必要命令。"
        if status == "failed":
            return "运行代码失败，已保留可查看的错误摘要。"
        files = RuntimeDisplayProjector._files({"result_payload": result})
        if files:
            return f"运行代码已完成，生成或更新 {len(files)} 个文件。"
        return "运行代码已完成。"

    @staticmethod
    def _tool_trace(event: Dict[str, Any], *, result: Dict[str, Any], display_tool_key: str) -> Dict[str, Any]:
        trace: Dict[str, Any] = {
            "tool_key": RuntimeDisplayProjector._tool_key(event),
            "display_tool_key": display_tool_key,
            "tool_call_id": event.get("tool_call_id"),
            "status": RuntimeDisplayProjector._tool_status({**event, **result}),
        }
        args = event.get("args")
        if isinstance(args, dict):
            trace["args"] = args
        if isinstance(result, dict) and result:
            trace["result_payload"] = RuntimeDisplayProjector._strip_user_hidden_error_details(result)
            data = result.get("data")
            if isinstance(data, dict):
                trace["data"] = data
            error = result.get("error")
            if error:
                trace["error"] = RuntimeDisplayProjector._safe_error_for_display(error)
            code_execution = result.get("code_execution")
            if isinstance(code_execution, dict):
                trace["code_execution"] = code_execution
        for key in ("stdout", "stderr", "exit_code", "execution_time_ms", "created_files"):
            if key in event and key not in trace:
                trace[key] = event.get(key)
            if isinstance(result, dict) and key in result and key not in trace:
                trace[key] = result.get(key)
        return sanitize_user_visible_runtime_payload(
            {key: value for key, value in trace.items() if value not in (None, "", [], {})}
        )

    @staticmethod
    def _safe_error_for_display(error: Any) -> Dict[str, Any] | str:
        if not isinstance(error, dict):
            return sanitize_tool_error_message(error).get("message", "工具执行失败，详情可展开查看。")
        sanitized = sanitize_tool_error_message(error)
        return {
            "code": str(sanitized.get("code") or error.get("code") or "tool_error"),
            "message": str(sanitized.get("message") or "工具执行失败，详情可展开查看。"),
        }

    @staticmethod
    def _strip_user_hidden_error_details(value: Any) -> Any:
        if isinstance(value, dict):
            cleaned: Dict[str, Any] = {}
            for key, item in value.items():
                if key in {"technical_message", "traceback", "stack", "stack_trace"}:
                    continue
                if key == "error":
                    cleaned[key] = RuntimeDisplayProjector._safe_error_for_display(item)
                else:
                    cleaned[key] = RuntimeDisplayProjector._strip_user_hidden_error_details(item)
            return cleaned
        if isinstance(value, list):
            return [RuntimeDisplayProjector._strip_user_hidden_error_details(item) for item in value]
        return value

    def _localized_tool_label(self, tool_key: str) -> str:
        key = str(tool_key or "").strip()
        asset_name = self._adapter._asset_display_name(key)
        if asset_name:
            return asset_name
        mapping = {
            "ls": "列出文件",
            "glob": "匹配文件",
            "grep": "搜索文本",
            "read_file": "读取文件",
            "write_file": "写入文件",
            "edit_file": "编辑文件",
            "write_todos": "更新任务列表",
        }
        return mapping.get(key, key or "工具调用")

    @staticmethod
    def _error_message(event: Dict[str, Any]) -> str:
        error = event.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("detail") or error.get("code") or "")
        return str(error or event.get("message") or event.get("summary") or "")

    @staticmethod
    def _artifacts(event: Dict[str, Any]) -> list[Any]:
        for key in ("artifacts", "artifact_refs"):
            value = event.get(key)
            if isinstance(value, list):
                return value
        for payload_key in ("result_payload", "result", "data"):
            payload = event.get(payload_key)
            if isinstance(payload, dict):
                value = payload.get("artifacts") or payload.get("artifact_refs")
                if isinstance(value, list):
                    return value
                nested_data = payload.get("data")
                if isinstance(nested_data, dict):
                    nested_value = nested_data.get("artifacts") or nested_data.get("artifact_refs")
                    if isinstance(nested_value, list):
                        return nested_value
        return []

    @staticmethod
    def _artifact_group_ids(artifacts: list[Any]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for artifact in artifacts:
            if not isinstance(artifact, dict):
                continue
            group_id = str(
                artifact.get("artifact_group_id")
                or artifact.get("bundle_id")
                or artifact.get("group_id")
                or ""
            ).strip()
            if not group_id or group_id in seen:
                continue
            seen.add(group_id)
            result.append(group_id)
        return result

    @staticmethod
    def _enrich_artifacts_for_tool_display(
        artifacts: list[Any],
        *,
        result: Dict[str, Any],
    ) -> list[Any]:
        if not artifacts:
            return []
        data = result.get("data") if isinstance(result.get("data"), dict) else result
        datasource_name = str(data.get("datasource_name") or "").strip() if isinstance(data, dict) else ""
        datasource_id = data.get("datasource_id") if isinstance(data, dict) else None
        summary = data.get("summary") if isinstance(data, dict) and isinstance(data.get("summary"), dict) else {}
        tables = data.get("tables") if isinstance(data, dict) and isinstance(data.get("tables"), list) else []
        issues = data.get("issues") if isinstance(data, dict) and isinstance(data.get("issues"), list) else []
        table_count = summary.get("total_tables") if isinstance(summary, dict) else None
        if table_count is None and tables:
            table_count = len(tables)
        issue_count = summary.get("issue_count") if isinstance(summary, dict) else None
        if issue_count is None:
            issue_count = len(issues)
        group_title = (
            f"{datasource_name} · 质量评估报告"
            if datasource_name
            else ""
        )
        summary_parts: list[str] = []
        try:
            if table_count is not None:
                summary_parts.append(f"{int(table_count)} 张表")
        except (TypeError, ValueError):
            pass
        try:
            normalized_issue_count = int(issue_count or 0)
            summary_parts.append(
                f"{normalized_issue_count} 项需处理问题"
                if normalized_issue_count
                else "未发现需处理问题"
            )
        except (TypeError, ValueError):
            pass
        group_summary = "，".join(summary_parts)

        enriched: list[Any] = []
        for artifact in artifacts:
            if not isinstance(artifact, dict):
                enriched.append(artifact)
                continue
            item = dict(artifact)
            artifact_type = str(item.get("artifact_type") or "").lower()
            is_quality_report = "quality_report" in artifact_type or "quality" in artifact_type
            if is_quality_report:
                if datasource_id is not None and item.get("datasource_id") is None:
                    item["datasource_id"] = datasource_id
                if datasource_name and not item.get("datasource_name"):
                    item["datasource_name"] = datasource_name
                if group_title and not item.get("group_title") and not item.get("bundle_title"):
                    item["group_title"] = group_title
                if group_summary and not item.get("group_summary") and not item.get("bundle_summary"):
                    item["group_summary"] = group_summary
                if table_count is not None and item.get("table_count") is None:
                    item["table_count"] = table_count
                if issue_count is not None and item.get("issue_count") is None:
                    item["issue_count"] = issue_count
            enriched.append(item)
        return enriched

    @staticmethod
    def _files(event: Dict[str, Any]) -> list[Any]:
        for key in ("files", "attachments"):
            value = event.get(key)
            if isinstance(value, list):
                return value
        for payload_key in ("result_payload", "result", "data"):
            payload = event.get(payload_key)
            if isinstance(payload, dict):
                value = payload.get("files") or payload.get("attachments")
                if isinstance(value, list):
                    return value
                nested_data = payload.get("data")
                if isinstance(nested_data, dict):
                    nested_value = nested_data.get("files") or nested_data.get("attachments")
                    if isinstance(nested_value, list):
                        return nested_value
        return []


def _done_model_failure_display(event: Dict[str, Any]) -> Dict[str, str] | None:
    """done 事件若是"模型请求失败"，返回面向用户的标题与说明。

    判据与 ``app.api.ai_runtime._done_event_is_model_failure`` 同源（失败码集合），
    区别只在可导入边界：投影层在 services，直接用 ``MODEL_REQUEST_FAILURE_CODES``。
    返回 None 表示这是正常收尾（或平台侧中断提示），按"执行完成"展示。
    """

    error = event.get("error")
    if not isinstance(error, dict) or not error:
        return None
    code = str(error.get("code") or "").strip().lower()
    if code not in MODEL_REQUEST_FAILURE_CODES:
        return None
    completion_state = str(event.get("completion_state") or "").strip().lower()
    if completion_state in {"interrupted", "stopped", "cancelled"} and code == "stream_interrupted":
        return None

    message = str(
        error.get("message")
        or event.get("summary")
        or event.get("final_summary")
        or ""
    ).strip()
    retryable = bool(error.get("retryable"))
    details = [message] if message else ["模型请求未能完成"]
    if retryable:
        details.append("本轮没有产出结果，可点「重新请求」继续。")
    else:
        details.append("本轮没有产出结果，请检查模型配置后重新请求。")
    return {"title": "执行未完成", "summary": "；".join(details)}
