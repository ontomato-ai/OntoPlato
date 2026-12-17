"""AI Runtime v2 最小可用 ToolGateway。"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import time
from typing import Any, Awaitable, Callable

from langgraph.errors import GraphBubbleUp

from app.log_config import get_logger
from app.logging_context import push_log_context, reset_log_context
from services.ai_runtime.tools.definitions import (
    ToolContext,
    ToolDefinitionV2,
)
from services.ai_runtime.tools.attempt_ledger import ToolAttemptLedger
from services.ai_runtime.runtime_display_projector import (
    MULTI_INSTANCE_DISPLAY_TOOLS,
    SINGLETON_DISPLAY_TOOLS,
)
from services.ai_runtime.tool_schema_compiler import RUNTIME_INJECTED_FIELDS
from services.tools.assets import ToolAssetResolver
from services.tools.tool_result import ToolResultV2, normalize_tool_result_v2, sanitize_tool_error_message

AdapterFunc = Callable[..., Awaitable[Any] | Any]
EventSink = Callable[[dict[str, Any]], Awaitable[Any] | Any]
logger = get_logger(__name__)

# 页面/执行上下文里的「展示态」键：描述用户在页面上看到什么（当前筛选、选中、摘要、路由），
# **不是**工具入参。它们随 `structured_input` 一起进 payload 时，会跟同名业务参数撞车
# （真机 conv_1982156b6ebe：工作台页面的 filters 撞 preview_data 的 filters 行过滤列表，
# 每一次单表预览都 400）。这里显式列出，合并上下文时一律剔除；模型显式传的同名参数不受影响。
PAGE_STATE_CONTEXT_KEYS = frozenset(
    {
        "filters",
        "selection",
        "summary",
        "runtime_summary",
        "runtimeSummary",
        "route_name",
        "routeName",
        "route_path",
        "routePath",
        "page_module",
        "entity_type",
        "entityType",
        "entity_id",
        "entityId",
        "active_view",
        "active_rail_tab",
        "surface",
        "navigation",
        "project",
        "project_name",
    }
)

ADAPTER_MODULE_CANDIDATES = (
    "data_access",
    "knowledge",
    "ontology",
    "data_mapping",
    "workspace",
    "attachment",
    "data_quality",
    "analytics_semantics",
    "diagnostics",
    "source_analysis",
    "document_source",
    "partitioning",
    "harness_tools",
    "skill_scaffold",
)


class TurnAuthorizationViolation(RuntimeError):
    """Raised when a mutating tool is blocked by the current user authorization boundary."""


class UserConfirmationRequired(RuntimeError):
    """Raised when a tool/op needs an explicit user decision before it may run.

    不是权限错误：Agent 收到后应当用 ``ask`` 向用户确认，得到同意再带
    ``user_confirmed=true`` 重试。携带结构化 instruct 供工具结果直接回给模型。
    """

    def __init__(self, instruct: dict[str, Any]):
        self.instruct = dict(instruct or {})
        super().__init__(str(self.instruct.get("message") or "该操作需要用户确认"))


class ToolGateway:
    """执行现有业务 adapter，并归一化返回契约。"""

    def __init__(
        self,
        *,
        db: Any = None,
        conversation: Any = None,
        registry: Any = None,
        adapter_overrides: dict[str, AdapterFunc] | None = None,
        definitions: dict[str, Any] | None = None,
        event_sink: EventSink | None = None,
        db_session_factory: Callable[[], Any] | None = None,
        audit_session_factory: Callable[[], Any] | None = None,
        db_tool_semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self.db = db
        self.conversation = conversation
        self.registry = registry
        self.adapter_overrides = adapter_overrides or {}
        self.definitions = definitions or {}
        self.event_sink = event_sink
        self.db_session_factory = db_session_factory
        # A tool may opt into a second transaction for immutable audit facts.
        # The adapter only adds rows; the gateway owns commit/rollback.
        self.audit_session_factory = audit_session_factory
        self.db_tool_semaphore = db_tool_semaphore
        self.tool_asset_resolver = ToolAssetResolver()
        self.attempt_ledger = ToolAttemptLedger()
        # 2026-10-19 内网达梦：同一轮里连续两次"文本编码缺陷"后强制停手。
        # 编码问题来自源数据/模型输出，换一个字段名或再生成一版都不会变好；
        # 不做熔断时模型会一直换参数重试（recursion_limit 实际无上限）。
        self._encoding_defect_count = 0

    async def execute(
        self,
        *,
        tool_key: str,
        args: dict[str, Any],
        context: ToolContext,
    ) -> ToolResultV2:
        started_at = time.perf_counter()
        log_tokens = push_log_context(
            project_id=context.project_id,
            conversation_id=context.conversation_id,
            agent_run_id=context.execution_id,
        )
        arg_keys = ",".join(sorted(str(key) for key in (args or {}).keys())) or "-"
        logger.info(
            "harness_tool_started tool_key=%s module=%s stage=%s arg_keys=%s",
            tool_key,
            context.module or "-",
            context.stage or "-",
            arg_keys,
        )
        normalized_args = self._without_runtime_fields(
            self._normalize_tool_args(args or {})
        )
        payload = self._build_payload(args=args or {}, context=context, tool_key=tool_key)
        adapter_db = self.db
        close_adapter_db: Callable[[], Awaitable[None]] | None = None
        audit_db = None
        close_audit_db: Callable[[], Awaitable[None]] | None = None
        db_tool_slot_acquired = False
        isolated_session_open = False
        isolated_transaction_finalized = True
        audit_session_open = False
        audit_transaction_finalized = True
        try:
            definition = self._resolve_definition(tool_key)
            self._ensure_allowed_in_unified_runtime(
                definition,
                payload=payload,
                internal=bool(getattr(context, "internal_call", False)),
            )
            self._ensure_allowed_by_user_authorization(definition, context)
            self._ensure_user_confirmation(definition, payload)
            self._ensure_scheduled_task_pre_authorization(
                definition,
                context,
                payload,
            )
            adapter = self._resolve_adapter(definition)
            await self._emit_tool_event(
                "tool_call_started",
                tool_key=tool_key,
                context=context,
                summary=f"{tool_key} 开始执行",
            )
            blocked_result = self.attempt_ledger.preflight(
                tool_key=tool_key,
                args=normalized_args,
            )
            if blocked_result is not None:
                await self._emit_tool_event(
                    "tool_call_failed",
                    tool_key=tool_key,
                    context=context,
                    result=blocked_result,
                    summary=blocked_result.summary,
                )
                logger.warning(
                    "harness_tool_attempt_blocked tool_key=%s duration_ms=%s error_code=%s fact_revision=%s",
                    tool_key,
                    round((time.perf_counter() - started_at) * 1000),
                    str((blocked_result.error or {}).get("code") or "-"),
                    self.attempt_ledger.fact_revision,
                )
                return blocked_result
            if self._adapter_needs_db(adapter):
                if (
                    self.db_session_factory is not None
                    and self.db_tool_semaphore is not None
                ):
                    await self.db_tool_semaphore.acquire()
                    db_tool_slot_acquired = True
                adapter_db, close_adapter_db = await self._open_adapter_db()
                isolated_session_open = self.db_session_factory is not None
                isolated_transaction_finalized = not isolated_session_open
            else:
                adapter_db = None
            if self._adapter_needs_audit_db(adapter):
                audit_db, close_audit_db = await self._open_adapter_db(
                    factory=self.audit_session_factory or self.db_session_factory
                )
                audit_session_open = (
                    audit_db is not None
                    and audit_db is not adapter_db
                    and (self.audit_session_factory or self.db_session_factory) is not None
                )
                audit_transaction_finalized = not audit_session_open
            raw_result = self._call_adapter(
                adapter=adapter,
                db=adapter_db,
                audit_db=audit_db,
                payload=payload,
                context=context,
            )
            if inspect.isawaitable(raw_result):
                raw_result = await raw_result
            result = normalize_tool_result_v2(
                tool_key=tool_key,
                raw_result=raw_result,
                default_summary=f"{tool_key} 执行完成",
            )
            if result.success:
                await self._commit_if_possible(adapter_db)
                if audit_session_open:
                    await self._commit_if_possible(audit_db)
                    audit_transaction_finalized = True
            else:
                rollback_succeeded = await self._rollback_safely(
                    adapter_db,
                    tool_key=tool_key,
                    reason="tool_result_failed",
                )
                if isolated_session_open and rollback_succeeded:
                    isolated_transaction_finalized = True
                if audit_session_open:
                    audit_committed = await self._commit_audit_safely(
                        audit_db,
                        tool_key=tool_key,
                        reason="tool_result_failed",
                    )
                    if audit_committed:
                        audit_transaction_finalized = True
            if result.success and isolated_session_open:
                isolated_transaction_finalized = True
            result = self._apply_encoding_defect_guard(result)
            self.attempt_ledger.record(
                tool_key=tool_key,
                args=normalized_args,
                result=result,
                mutates_business_state=self._is_mutating_tool(definition),
            )
            await self._emit_tool_event(
                "tool_call_finished" if result.success else "tool_call_failed",
                tool_key=tool_key,
                context=context,
                result=result,
                summary=result.summary,
            )
            log_method = logger.info if result.success else logger.warning
            log_method(
                "harness_tool_finished tool_key=%s success=%s status=%s duration_ms=%s error_code=%s",
                tool_key,
                str(bool(result.success)).lower(),
                result.status,
                round((time.perf_counter() - started_at) * 1000),
                str((result.error or {}).get("code") or "-"),
            )
            return result
        except GraphBubbleUp:
            raise
        except UserConfirmationRequired as exc:
            # 需要用户决策：不执行、不写任何状态；把可执行指引回给模型（让它去 ask）。
            result = ToolResultV2(
                tool_key=tool_key,
                status="blocked",
                success=False,
                summary=str(exc),
                error=dict(exc.instruct),
                retryable=True,
            )
            self.attempt_ledger.record(
                tool_key=tool_key,
                args=normalized_args,
                result=result,
                mutates_business_state=False,
            )
            await self._emit_tool_event(
                "tool_call_failed",
                tool_key=tool_key,
                context=context,
                result=result,
                summary=str(exc),
            )
            logger.info(
                "harness_tool_needs_user_confirmation tool_key=%s op=%s duration_ms=%s",
                tool_key,
                str(exc.instruct.get("requested_operation") or "-"),
                round((time.perf_counter() - started_at) * 1000),
            )
            return result
        except TurnAuthorizationViolation as exc:
            rollback_succeeded = await self._rollback_safely(
                adapter_db,
                tool_key=tool_key,
                reason="authorization_violation",
            )
            if isolated_session_open and rollback_succeeded:
                isolated_transaction_finalized = True
            if audit_session_open:
                if await self._commit_audit_safely(
                    audit_db,
                    tool_key=tool_key,
                    reason="authorization_violation",
                ):
                    audit_transaction_finalized = True
            result = ToolResultV2(
                tool_key=tool_key,
                status="failed",
                success=False,
                summary=str(exc),
                error={"code": "turn_authorization_violation", "message": str(exc)},
                retryable=False,
            )
            self.attempt_ledger.record(
                tool_key=tool_key,
                args=normalized_args,
                result=result,
                mutates_business_state=False,
            )
            await self._emit_tool_event(
                "tool_call_failed",
                tool_key=tool_key,
                context=context,
                result=result,
                summary=str(exc),
            )
            logger.warning(
                "harness_tool_blocked tool_key=%s duration_ms=%s error_code=turn_authorization_violation",
                tool_key,
                round((time.perf_counter() - started_at) * 1000),
            )
            return result
        except Exception as exc:
            logger.exception(
                "harness_tool_failed tool_key=%s duration_ms=%s error_type=%s",
                tool_key,
                round((time.perf_counter() - started_at) * 1000),
                type(exc).__name__,
            )
            rollback_succeeded = await self._rollback_safely(
                adapter_db,
                tool_key=tool_key,
                reason="tool_exception",
            )
            if isolated_session_open and rollback_succeeded:
                isolated_transaction_finalized = True
            if audit_session_open:
                if await self._commit_audit_safely(
                    audit_db,
                    tool_key=tool_key,
                    reason="tool_exception",
                ):
                    audit_transaction_finalized = True
            sanitized = sanitize_tool_error_message(str(exc), tool_key=tool_key)
            error_code = str(sanitized.get("code") or "tool_execution_failed")
            if error_code == "tool_error":
                error_code = "tool_execution_failed"
            result = ToolResultV2(
                tool_key=tool_key,
                status="failed",
                success=False,
                summary=str(sanitized.get("message") or "工具执行失败，详情可展开查看。"),
                error={
                    "code": error_code,
                    "message": str(sanitized.get("message") or "工具执行失败，详情可展开查看。"),
                    **({"technical_message": sanitized["technical_message"]} if sanitized.get("technical_message") else {}),
                },
                retryable=True,
            )
            self.attempt_ledger.record(
                tool_key=tool_key,
                args=normalized_args,
                result=result,
                mutates_business_state=False,
            )
            await self._emit_tool_event(
                "tool_call_failed",
                tool_key=tool_key,
                context=context,
                result=result,
                summary=result.summary,
            )
            return result
        finally:
            try:
                try:
                    if close_adapter_db is not None or db_tool_slot_acquired:
                        await self._cleanup_adapter_resources(
                            tool_key=tool_key,
                            db=adapter_db,
                            close=close_adapter_db,
                            rollback_required=(
                                isolated_session_open and not isolated_transaction_finalized
                            ),
                            semaphore=(
                                self.db_tool_semaphore
                                if db_tool_slot_acquired
                                else None
                            ),
                        )
                finally:
                    if close_audit_db is not None and audit_db is not adapter_db:
                        await self._cleanup_adapter_resources(
                            tool_key=tool_key,
                            db=audit_db,
                            close=close_audit_db,
                            rollback_required=(
                                audit_session_open and not audit_transaction_finalized
                            ),
                            semaphore=None,
                        )
            finally:
                reset_log_context(log_tokens)

    def _build_payload(
        self,
        *,
        args: dict[str, Any],
        context: ToolContext,
        tool_key: str = "",
    ) -> dict[str, Any]:
        normalized_args = self._without_runtime_fields(
            self._normalize_tool_args(args or {})
        )
        structured_input = self._without_runtime_fields(
            self._normalize_tool_args(context.structured_input or {})
        )
        # 页面展示态（当前筛选/选中/摘要/路由）只说明"用户在页面上看到什么"，不是工具入参。
        # 未过滤时它会跟同名业务参数撞车：真机 conv_1982156b6ebe 里工作台页面的
        # filters={"relation_domain":null,"mapping_type":null} 被并进 preview_data 的
        # filters（受控行过滤条件列表）→ 该会话每一次单表 preview_data 都 400
        # 「filter #1: 缺少 column 字段名」，而同轮不吃 filters 的多表抽样全部成功。
        # 只过滤上下文；模型显式传的同名参数（args）不受影响。
        context_input = {
            key: value
            for key, value in structured_input.items()
            if str(key) not in PAGE_STATE_CONTEXT_KEYS
        }
        payload = {**context_input, **normalized_args}
        payload["_explicit_tool_arg_keys"] = sorted(str(key) for key in normalized_args)
        forced_fields = {
            "project_id": context.project_id,
            "user_id": context.user_id,
            "current_user_id": context.user_id,
            "conversation_id": context.conversation_id,
            "execution_id": context.execution_id,
            "source_message_id": context.source_message_id,
            "module": context.module,
            "stage": context.stage,
            "workspace_root": context.workspace_root,
            "knowledge_scope": context.knowledge_scope,
            "knowledge_scope_authorized": context.knowledge_scope_authorized,
            # Some tools intentionally expose both read-only Functions and
            # mutating Actions behind one governed adapter.  Keep the
            # per-turn authorization facts in the adapter payload so that
            # the adapter can apply the capability-specific boundary even
            # when static tool metadata is necessarily mixed.
            "mutation_denied_by_user": self._mutation_denied_by_user(context),
        }
        # 字段映射编译的意图授权门禁需要本轮用户请求；只给该工具有限透传，
        # 避免把运行时上下文字段扩散给所有业务工具入参。
        if tool_key == "batch_compile_field_mappings":
            forced_fields.update(
                {
                    "user_text": context.user_text,
                    "internal_call": context.internal_call,
                    "primary_skill_key": context.skill_pack_ref,
                }
            )
        for key, value in forced_fields.items():
            if value is not None:
                payload[key] = value
        if tool_key in {"list_available_tools", "invoke_tool"} and context.registered_tool_keys is not None:
            payload["_registered_tool_keys"] = list(context.registered_tool_keys)
        if context.allowed_memory_scopes:
            payload["allowed_memory_scopes"] = list(context.allowed_memory_scopes)
        if context.governed_model_prompts:
            payload["_governed_model_prompts"] = dict(
                context.governed_model_prompts
            )
        payload["_tool_attempts"] = self.attempt_ledger.attempts()
        # 耗时工具（GB 级 SQL dump 扫描、批量导入等）需要把「进行中」的进展报给前端，
        # 否则几分钟没有任何事件，用户会以为卡死并反复打断重来（现场 conv_0b9108dadbb1）。
        # 工具侧只依赖 payload 里的这一个回调，不需要知道事件通道细节。
        progress_callback = self._progress_callback(tool_key=tool_key, context=context)
        if progress_callback is not None:
            payload["runtime_progress_callback"] = progress_callback
        return payload

    def _progress_callback(self, *, tool_key: str, context: ToolContext):
        """给工具用的进度回调；没有事件通道或未知工具时返回 None（工具侧自动降级）。

        Harness 主链路走 ``context.runtime_progress_dispatch``（工具适配层注入的
        langchain 自定义事件通道）；自带 event_sink 的调用方退回到网关事件。
        """
        if not str(tool_key or "").strip():
            return None
        dispatch = getattr(context, "runtime_progress_dispatch", None)
        if callable(dispatch):

            async def emit_via_dispatch(progress: dict[str, Any]) -> None:
                await dispatch(
                    {
                        **dict(progress or {}),
                        # 事件适配层用它渲染状态行标题（内层工具名对 invoke_tool 尤其重要）。
                        "tool_key": str((progress or {}).get("tool_key") or tool_key),
                    }
                )

            return emit_via_dispatch
        if self.event_sink is None:
            return None

        async def emit(progress: dict[str, Any]) -> None:
            await self._emit_tool_progress(
                tool_key=tool_key, context=context, progress=progress
            )

        return emit

    async def _emit_tool_progress(
        self,
        *,
        tool_key: str,
        context: ToolContext,
        progress: dict[str, Any],
    ) -> None:
        """把工具内部进度转成时间线事件（同一 tool_call_id → 前端合并到进行中的卡片）。"""
        if self.event_sink is None:
            return
        message = str((progress or {}).get("message") or "").strip()
        if not message:
            return
        definition = self._definition_for_event(tool_key)
        display = self._display_for_event(tool_key, definition, result=None)
        display = {**display, "summary": message, "status_text": "进行中"}
        event: dict[str, Any] = {
            "event_type": "tool_execution_update",
            "tool_key": tool_key,
            "tool_call_id": f"{context.execution_id}:{tool_key}",
            "conversation_id": context.conversation_id,
            "execution_id": context.execution_id,
            "source_message_id": context.source_message_id,
            "project_id": context.project_id,
            "module": context.module,
            "stage": context.stage,
            "status": "running",
            "summary": message,
            "message": message,
            "phase": (progress or {}).get("phase") or "",
            "display": display,
        }
        percent = (progress or {}).get("progress_percent")
        if percent is not None:
            event["progress_percent"] = percent
        emitted = self.event_sink(event)
        if inspect.isawaitable(emitted):
            await emitted
        display_event = self._display_event_for_tool_event(event)
        if display_event is not None:
            emitted_display = self.event_sink(display_event)
            if inspect.isawaitable(emitted_display):
                await emitted_display

    @staticmethod
    def _without_runtime_fields(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in payload.items()
            if str(key) not in RUNTIME_INJECTED_FIELDS
        }

    @classmethod
    def _normalize_tool_args(cls, args: dict[str, Any]) -> dict[str, Any]:
        normalized = cls._plain_payload_value(dict(args or {}))
        for key, value in list(normalized.items()):
            if isinstance(value, str):
                parsed_value = cls._parse_json_value(value)
                if parsed_value is not None:
                    normalized[key] = parsed_value
        raw_payload = normalized.get("payload")
        if isinstance(raw_payload, str):
            parsed_payload = cls._parse_json_object(raw_payload)
            if parsed_payload is not None:
                normalized.pop("payload", None)
                normalized = {**parsed_payload, **normalized}
        elif isinstance(raw_payload, dict):
            normalized.pop("payload", None)
            normalized = {**raw_payload, **normalized}
        return normalized

    @classmethod
    def _plain_payload_value(cls, value: Any) -> Any:
        if hasattr(value, "model_dump") and callable(value.model_dump):
            try:
                # LangChain keeps nested dynamic Pydantic models in validated
                # tool arguments.  Those models use ``None`` only to express
                # that an optional JSON-Schema property was omitted; dumping
                # every default turns the omission into an explicit null and
                # prevents the canonical business model from applying its own
                # defaults (for example LLM structuring booleans and arrays).
                # Preserve fields explicitly supplied by the provider, including
                # an explicit null, and leave business defaults to the Tool.
                return cls._plain_payload_value(
                    value.model_dump(mode="json", exclude_unset=True)
                )
            except TypeError:
                return cls._plain_payload_value(
                    value.model_dump(exclude_unset=True)
                )
        if isinstance(value, dict):
            return {
                key: cls._plain_payload_value(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [cls._plain_payload_value(item) for item in value]
        if isinstance(value, tuple):
            return [cls._plain_payload_value(item) for item in value]
        return value

    @staticmethod
    def _parse_json_value(value: str) -> Any | None:
        text_value = str(value or "").strip()
        if not text_value:
            return None
        if not (text_value.startswith("{") or text_value.startswith("[")):
            return None
        try:
            return json.loads(text_value)
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _parse_json_object(value: str) -> dict[str, Any] | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _resolve_definition(self, tool_key: str) -> ToolDefinitionV2:
        raw_definition = self.definitions.get(tool_key)
        if raw_definition is not None:
            return self._coerce_definition(tool_key, raw_definition)

        if self.registry is not None:
            raw_definition = self._get_registry_tool(tool_key)
            if raw_definition is not None:
                return self._coerce_definition(tool_key, raw_definition)

        raise ValueError(f"Tool is not registered for Harness runtime: {tool_key}")

    def _coerce_definition(self, tool_key: str, raw_definition: Any) -> ToolDefinitionV2:
        if isinstance(raw_definition, ToolDefinitionV2):
            return raw_definition
        if hasattr(raw_definition, "to_summary") and callable(raw_definition.to_summary):
            raw_definition = raw_definition.to_summary()
        if isinstance(raw_definition, dict):
            raw_definition = dict(raw_definition)
            asset = self.tool_asset_resolver.resolve(tool_key)
            if asset is not None:
                raw_definition = {
                    **asset.metadata,
                    **raw_definition,
                    "description": raw_definition.get("description") or asset.model_prompt,
                    "input_schema": raw_definition.get("input_schema") or asset.input_schema,
                    "output_schema": raw_definition.get("output_schema") or asset.output_schema,
                    "asset_status": raw_definition.get("asset_status") or "loaded",
                    "asset_path": raw_definition.get("asset_path") or str(asset.root),
                }
            if "adapter_name" not in raw_definition:
                raw_definition = {**raw_definition, "adapter_name": tool_key}
            if "display_name" not in raw_definition:
                raw_definition = {
                    **raw_definition,
                    "display_name": raw_definition.get("name") or tool_key,
                }
            if "category" not in raw_definition:
                raw_definition = {
                    **raw_definition,
                    "category": raw_definition.get("toolset") or raw_definition.get("module") or "runtime",
                }
            if "toolset" not in raw_definition:
                raw_definition = {
                    **raw_definition,
                    "toolset": raw_definition.get("category") or "runtime",
                }
            if "enabled_for_harness" not in raw_definition:
                raw_definition = {**raw_definition, "enabled_for_harness": bool(raw_definition.get("enabled", True))}
            if "langchain_compatible" not in raw_definition:
                raw_definition = {**raw_definition, "langchain_compatible": True}
            if "source_scope" not in raw_definition:
                raw_definition = {**raw_definition, "source_scope": "business"}
            if bool(raw_definition.get("enabled_for_harness", True)):
                if str(raw_definition.get("asset_status") or "missing") != "loaded":
                    raise ValueError(
                        f"Harness tool definition must be backed by TOOL.md assets: {tool_key}"
                    )
                missing_governance = [
                    key
                    for key in ("source_scope", "tool_layer", "capability_domain")
                    if not str(raw_definition.get(key) or "").strip()
                ]
                if missing_governance:
                    raise ValueError(
                        "Harness tool definition must declare explicit governance metadata: "
                        f"{tool_key} missing {', '.join(missing_governance)}"
                    )
            return ToolDefinitionV2.model_validate(raw_definition)
        raise ValueError(f"Tool definition must use v2 dict contract: {tool_key}")

    def _get_registry_tool(self, tool_key: str) -> Any:
        if hasattr(self.registry, "get_active_tools"):
            return self.registry.get_active_tools().get(tool_key)
        if hasattr(self.registry, "load_all"):
            return self.registry.load_all().get(tool_key)
        if isinstance(self.registry, dict):
            return self.registry.get(tool_key)
        return None

    def _ensure_allowed_in_unified_runtime(
        self,
        definition: ToolDefinitionV2,
        *,
        payload: dict[str, Any],
        internal: bool = False,
    ) -> None:
        if not definition.enabled:
            raise ValueError(f"Tool is not enabled for Harness runtime: {definition.tool_key}")
        # internal=True 只用于内核自身的后置条件：这类调用不是模型动作，不受
        # 「是否对 Harness 暴露」限制（该开关管的是模型可见面，不管平台内部能力）。
        if not definition.enabled_for_harness and not internal:
            raise ValueError(f"Tool is not enabled for Harness runtime: {definition.tool_key}")
        if not definition.langchain_compatible:
            raise ValueError(f"Tool is not LangChain-compatible: {definition.tool_key}")
        if definition.contains_llm_call:
            governed_lightweight = (
                definition.governed_model_task
                and str(definition.model_scene or "").strip() == "lightweight"
                and not definition.requires_confirmation
            )
            governed_read_or_analysis = (
                governed_lightweight
                and str(definition.operation_type or "").strip().lower()
                in {"read", "analysis"}
                and not definition.mutates_business_state
                and str(definition.tool_layer.value).strip().lower()
                in {"evidence", "draft"}
            )
            requested_operation = str(
                payload.get("op") or payload.get("operation") or ""
            ).strip()
            governed_operations = {
                str(value).strip()
                for value in definition.governed_model_operations
                if str(value).strip()
            }
            governed_validated_write = (
                governed_lightweight
                and str(definition.operation_type or "").strip().lower() == "write"
                and definition.mutates_business_state
                and str(definition.tool_layer.value).strip().lower() == "commit"
                and bool(requested_operation)
                and bool(governed_operations)
                and bool(str(definition.governed_model_output_contract or "").strip())
            )
            if not (governed_read_or_analysis or governed_validated_write):
                raise ValueError(
                    "LLM-call tool is not allowed in unified runtime: "
                    f"{definition.tool_key}"
                )

    def _ensure_allowed_by_user_authorization(self, definition: ToolDefinitionV2, context: ToolContext) -> None:
        if not self._mutation_denied_by_user(context):
            return
        if not self._is_mutating_tool(definition):
            return
        raise TurnAuthorizationViolation(
            "用户本轮没有授权修改系统状态，"
            f"因此已阻止调用会改变系统状态的工具 {definition.tool_key}。"
        )

    def _ensure_user_confirmation(self, definition: ToolDefinitionV2, payload: dict[str, Any]) -> None:
        """需要用户决策的动作必须先取得用户确认（2026-09-17 明确的口径）。

        口径：风险等级**不等于**需人确认。高风险规则/映射由平台自动编译 + 定向 Dry Run，
        不阻塞；只有「不可逆 / 跨系统 / 需要业务判断而依据不足」的动作才抛给用户——
        会话里用 ``ask`` 问，页面上走确认弹框。

        这里只做确定性把关：
        · ``requires_confirmation=True`` 的工具：整工具需要用户确认；
        · ``confirmation_operations`` 命中的 op（同一工具里混合读写，例如
          ``manage_datasource`` 的 ``delete``）：该 op 需要用户确认。
        取得确认的方式是 Agent 在用户答复后带上 ``user_confirmed=true`` 重试（留痕在
        工具参数与审计里）。缺确认时返回可执行指引，而不是笼统的权限错误。
        """

        if not self._is_mutating_tool(definition):
            return
        confirmed = bool(payload.get("user_confirmed") or payload.get("userConfirmed"))
        if confirmed:
            return
        requested_operation = str(
            payload.get("op") or payload.get("operation") or ""
        ).strip()
        operation_needs_confirmation = requested_operation and requested_operation in {
            str(item).strip() for item in (definition.confirmation_operations or [])
        }
        if not definition.requires_confirmation and not operation_needs_confirmation:
            return
        scope = (
            f"操作 {requested_operation}"
            if operation_needs_confirmation
            else f"工具 {definition.tool_key}"
        )
        raise UserConfirmationRequired(
            {
                "code": "user_confirmation_required",
                "tool_key": definition.tool_key,
                "requested_operation": requested_operation or None,
                "message": (
                    f"{scope} 属于需要用户决策的动作（不可逆/跨系统），"
                    "请先用 ask 向用户确认；用户同意后带 user_confirmed=true 重试同一次调用。"
                ),
                "retry_with": {"user_confirmed": True},
            }
        )

    @staticmethod
    def _ensure_scheduled_task_pre_authorization(
        definition: ToolDefinitionV2,
        context: ToolContext,
        payload: dict[str, Any],
    ) -> None:
        structured_input = (
            context.structured_input
            if isinstance(context.structured_input, dict)
            else {}
        )
        scheduled = structured_input.get("scheduled_task")
        if not isinstance(scheduled, dict) or not scheduled.get("unattended"):
            return

        tool_key = str(definition.tool_key or "").strip().lower()
        capability_domain = str(
            getattr(definition, "capability_domain", "") or ""
        ).strip().lower()
        if (
            bool(getattr(definition, "suspends_run", False))
            or capability_domain == "interaction"
            or tool_key in {"ask", "request_confirmation"}
        ):
            raise TurnAuthorizationViolation(
                f"定时任务为无人值守执行，已阻止交互工具 {definition.tool_key}。"
            )

        required_capability = ToolGateway._scheduled_tool_capability(
            definition,
            payload,
        )
        if not required_capability:
            return
        authorized = {
            str(value or "").strip()
            for value in scheduled.get("authorized_capabilities") or []
            if str(value or "").strip()
        }
        if required_capability not in authorized:
            raise TurnAuthorizationViolation(
                "定时任务缺少显式无人值守预授权："
                f"{required_capability}（工具 {definition.tool_key}）。"
            )
        if (
            tool_key == "execute_ontology_capability"
            and str(payload.get("capability_kind") or "").strip().lower() == "action"
        ):
            # A persisted plan grant replaces interactive confirmation.
            payload["confirmed"] = True

    @staticmethod
    def _scheduled_tool_capability(
        definition: ToolDefinitionV2,
        payload: dict[str, Any],
    ) -> str | None:
        tool_key = str(definition.tool_key or "").strip().lower()
        operation = str(
            payload.get("op")
            or payload.get("operation")
            or getattr(definition, "operation_type", "")
            or ""
        ).strip().lower()
        if (
            tool_key == "execute_ontology_capability"
            and str(payload.get("capability_kind") or "").strip().lower() == "action"
        ):
            return "run_external_sync"
        if "delete" in tool_key or operation in {"delete", "remove", "drop"}:
            return "delete_project_resources"
        if "publish" in tool_key:
            return "publish_ontology"
        if "review" in tool_key:
            return "review_ontology_version"
        if "confirm" in tool_key:
            return "confirm_ontology_version"
        if "sync" in tool_key or "release_batch" in tool_key:
            return "run_external_sync"
        capability_domain = str(
            getattr(definition, "capability_domain", "") or ""
        ).strip().lower()
        if capability_domain in {"ontology_write", "ontology_mapping"}:
            return "modify_existing_structure"
        return None

    @staticmethod
    def _mutation_denied_by_user(context: ToolContext) -> bool:
        if context.mutation_denied_by_user:
            return True
        structured_input = context.structured_input if isinstance(context.structured_input, dict) else {}
        return bool(
            structured_input.get("mutation_denied_by_user")
            or structured_input.get("mutationDeniedByUser")
        )

    @staticmethod
    def _is_mutating_tool(definition: ToolDefinitionV2) -> bool:
        # 单一权威信号：mutates_business_state 或 commit 层写入。
        # operation_type/safety 不再作为"是否写"的重复判据（二者只是交互分类/展示元数据）。
        return bool(definition.mutates_business_state) or str(definition.tool_layer) == "commit"

    def _resolve_adapter(self, definition: ToolDefinitionV2) -> AdapterFunc:
        adapter_key = definition.adapter_name or definition.tool_key
        adapter = self.adapter_overrides.get(adapter_key) or self.adapter_overrides.get(definition.tool_key)
        if adapter is not None:
            return adapter

        adapter = self._import_adapter(definition=definition, adapter_key=adapter_key)
        if adapter is not None:
            return adapter

        if adapter_key != definition.tool_key:
            adapter = self._import_adapter(definition=definition, adapter_key=definition.tool_key)
            if adapter is not None:
                return adapter

        raise ValueError(f"Tool adapter not found: {definition.tool_key}")

    def _import_adapter(
        self,
        *,
        definition: ToolDefinitionV2,
        adapter_key: str,
    ) -> AdapterFunc | None:
        adapter_attr = adapter_key if adapter_key.startswith("adapter_") else f"adapter_{adapter_key}"
        module_names = self._candidate_adapter_modules(definition)
        for module_name in module_names:
            try:
                module = importlib.import_module(module_name)
            except ImportError:
                continue
            adapter = getattr(module, adapter_attr, None)
            if callable(adapter):
                return adapter
        return None

    def _candidate_adapter_modules(self, definition: ToolDefinitionV2) -> list[str]:
        raw_names = [
            definition.toolset,
            definition.category,
            definition.module if hasattr(definition, "module") else None,
            *ADAPTER_MODULE_CANDIDATES,
        ]
        module_names = []
        seen = set()
        for raw_name in raw_names:
            if not raw_name:
                continue
            module_name = f"services.tools.adapters.{raw_name}"
            if module_name in seen:
                continue
            seen.add(module_name)
            module_names.append(module_name)
        module_names.append("services.tools.adapters")
        return module_names

    def _call_adapter(
        self,
        *,
        adapter: AdapterFunc,
        db: Any,
        audit_db: Any,
        payload: dict[str, Any],
        context: ToolContext,
    ) -> Awaitable[Any] | Any:
        signature = inspect.signature(adapter)
        params = signature.parameters

        if (
            len(params) == 1
            and "context" in params
            and params["context"].kind
            in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
        ):
            return adapter(self._build_adapter_context(payload=payload, context=context))

        adapter_context = self._build_adapter_context(payload=payload, context=context)
        kwargs: dict[str, Any] = {}
        if "payload" in params:
            kwargs["payload"] = adapter_context
        if "audit_db" in params:
            kwargs["audit_db"] = audit_db
        if "conversation" in params:
            kwargs["conversation"] = self.conversation
        if "session_id" in params:
            kwargs["session_id"] = context.conversation_id
        if "context" in params and "payload" not in params:
            kwargs["context"] = adapter_context

        positional_params = [
            param
            for param in params.values()
            if param.kind
            in {
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            }
        ]
        if positional_params:
            return adapter(db, **kwargs)
        return adapter(**kwargs)

    @staticmethod
    def _adapter_needs_db(adapter: AdapterFunc) -> bool:
        params = inspect.signature(adapter).parameters
        if (
            len(params) == 1
            and "context" in params
            and params["context"].kind
            in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
        ):
            return False
        for param in params.values():
            if param.name in {"db", "audit_db"}:
                return True
            if param.kind in {
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            }:
                return True
        return False

    @staticmethod
    def _adapter_needs_audit_db(adapter: AdapterFunc) -> bool:
        return "audit_db" in inspect.signature(adapter).parameters

    def _build_adapter_context(
        self,
        *,
        payload: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        adapter_context = {**payload}
        optional_fields = {
            "workspace_root": context.workspace_root,
            "skill_pack_ref": context.skill_pack_ref,
        }
        for key, value in optional_fields.items():
            if value is not None:
                adapter_context[key] = value
        if context.page_context:
            adapter_context["page_context"] = context.page_context
        return adapter_context

    async def _open_adapter_db(
        self,
        *,
        factory: Callable[[], Any] | None = None,
    ) -> tuple[Any, Callable[[], Awaitable[None]]]:
        session_factory = factory or self.db_session_factory
        if session_factory is None:
            async def noop_close() -> None:
                return None

            return self.db, noop_close

        session = session_factory()
        entered = False
        if hasattr(session, "__aenter__"):
            session = await session.__aenter__()
            entered = True

        async def close_session() -> None:
            if entered and hasattr(session, "__aexit__"):
                await session.__aexit__(None, None, None)
                return
            close = getattr(session, "close", None)
            if close is None:
                return
            closed = close()
            if inspect.isawaitable(closed):
                await closed

        return session, close_session

    async def _cleanup_adapter_resources(
        self,
        *,
        tool_key: str,
        db: Any,
        close: Callable[[], Awaitable[None]] | None,
        rollback_required: bool,
        semaphore: asyncio.Semaphore | None,
    ) -> None:
        """Return an independent adapter session even when the tool is cancelled."""

        async def cleanup() -> None:
            try:
                if rollback_required:
                    try:
                        await self._rollback_if_possible(db)
                    except Exception:
                        logger.exception(
                            "harness_tool_cleanup_rollback_failed tool_key=%s",
                            tool_key,
                        )
                if close is not None:
                    try:
                        await close()
                    except Exception:
                        logger.exception(
                            "harness_tool_cleanup_close_failed tool_key=%s",
                            tool_key,
                        )
            finally:
                if semaphore is not None:
                    semaphore.release()

        cleanup_task = asyncio.create_task(cleanup())
        cancellation_requested = False
        while True:
            try:
                await asyncio.shield(cleanup_task)
                break
            except asyncio.CancelledError:
                cancellation_requested = True
        if cancellation_requested:
            raise asyncio.CancelledError()

    _ENCODING_DEFECT_MARKERS = ("乱码/非法字符", "乱码替换字符", "文本编码")

    def _apply_encoding_defect_guard(self, result: ToolResultV2) -> ToolResultV2:
        """同一轮连续两次文本编码缺陷后强制停手，避免无限重生成。"""

        if result.success:
            return result
        error = result.error if isinstance(result.error, dict) else {}
        message = str(error.get("message") or result.summary or "")
        if not any(marker in message for marker in self._ENCODING_DEFECT_MARKERS):
            return result
        self._encoding_defect_count += 1
        if self._encoding_defect_count < 2:
            return result
        return result.model_copy(update={
            "status": "blocked",
            "retryable": False,
            "summary": (
                "同一轮已连续遇到文本编码异常（乱码），继续重生成不会变好；"
                "请先修复源数据/模型输出编码，或改用技术名，必要时联系管理员。"
            ),
            "data": {
                **dict(result.data or {}),
                "recovery_required": True,
                "encoding_defect_count": self._encoding_defect_count,
            },
            "error": {
                **error,
                "code": "text_encoding_defect_repeated",
                "message": "同一轮已连续遇到文本编码异常，停止自动重试。",
                "deterministic": True,
                "retryable": False,
            },
        })

    async def _rollback_safely(self, db: Any, *, tool_key: str, reason: str) -> bool:
        try:
            await self._rollback_if_possible(db)
        except Exception:
            logger.exception(
                "harness_tool_rollback_failed tool_key=%s reason=%s",
                tool_key,
                reason,
            )
            return False
        return True

    async def _commit_if_possible(self, db: Any) -> None:
        commit = getattr(db, "commit", None)
        if commit is None:
            return
        result = commit()
        if inspect.isawaitable(result):
            await result

    async def _commit_audit_safely(
        self,
        db: Any,
        *,
        tool_key: str,
        reason: str,
    ) -> bool:
        try:
            await self._commit_if_possible(db)
        except Exception:
            logger.exception(
                "harness_tool_audit_commit_failed tool_key=%s reason=%s",
                tool_key,
                reason,
            )
            return False
        return True

    async def _rollback_if_possible(self, db: Any) -> None:
        rollback = getattr(db, "rollback", None)
        if rollback is None:
            return
        result = rollback()
        if inspect.isawaitable(result):
            await result

    async def _emit_tool_event(
        self,
        event_type: str,
        *,
        tool_key: str,
        context: ToolContext,
        result: ToolResultV2 | None = None,
        summary: str = "",
    ) -> None:
        if self.event_sink is None:
            return
        definition = self._definition_for_event(tool_key)
        display = self._display_for_event(tool_key, definition, result=result)
        event = {
            "event_type": event_type,
            "tool_key": tool_key,
            "tool_call_id": f"{context.execution_id}:{tool_key}",
            "conversation_id": context.conversation_id,
            "execution_id": context.execution_id,
            "source_message_id": context.source_message_id,
            "project_id": context.project_id,
            "module": context.module,
            "stage": context.stage,
            "summary": summary,
            "display": display,
            "metadata": self._metadata_for_event(definition),
        }
        if result is not None:
            event.update(
                {
                    "status": result.status,
                    "success": result.success,
                    "result": result.model_dump(mode="json"),
                }
            )
        emitted = self.event_sink(event)
        if inspect.isawaitable(emitted):
            await emitted
        display_event = self._display_event_for_tool_event(event)
        if display_event is not None:
            emitted_display = self.event_sink(display_event)
            if inspect.isawaitable(emitted_display):
                await emitted_display

    @staticmethod
    def _display_event_for_tool_event(event: dict[str, Any]) -> dict[str, Any] | None:
        event_type = str(event.get("event_type") or "")
        if event_type not in {
            "tool_call_started",
            "tool_call_finished",
            "tool_call_failed",
            # 长耗时工具的中间进度：与 started 用同一个 group_id，前端把进展合并到
            # 同一张「进行中」卡片上（否则卡片会一直停在「开始…」的样子）。
            "tool_execution_update",
        }:
            return None
        status = (
            "running"
            if event_type in {"tool_call_started", "tool_execution_update"}
            else ("failed" if event_type == "tool_call_failed" or event.get("success") is False else "completed")
        )
        tool_call_id = str(event.get("tool_call_id") or event.get("event_id") or "")
        tool_key = str(event.get("tool_key") or event.get("tool_name") or event.get("name") or "").strip()
        safe_result = None
        if event.get("result") is not None:
            safe_result = ToolGateway._strip_user_hidden_error_details(event.get("result"))
        group_id = ToolGateway._display_group_id_for_tool_event(event, tool_key=tool_key)
        stable_id = group_id or tool_call_id
        display = dict(event.get("display") or {})
        if event.get("summary"):
            display["summary"] = event.get("summary")
        display.setdefault("block_kind", "tool")
        display.setdefault("presentation_kind", "external")
        payload = {
            "event_id": f"disp_{stable_id}"[:100] if stable_id else "",
            "event_type": "display_tool_step",
            "visibility": "user_safe",
            "conversation_id": event.get("conversation_id"),
            "execution_id": event.get("execution_id"),
            "source_message_id": event.get("source_message_id"),
            "project_id": event.get("project_id"),
            "module": event.get("module"),
            "stage": event.get("stage"),
            "group_id": group_id,
            "tool_key": event.get("tool_key"),
            "display_tool_key": event.get("tool_key"),
            "tool_call_id": event.get("tool_call_id"),
            "status": status,
            "success": event.get("success"),
            "summary": event.get("summary"),
            "display": display,
        }
        if safe_result is not None:
            payload["result"] = safe_result
            payload["result_payload"] = safe_result
            artifacts = safe_result.get("artifacts") if isinstance(safe_result, dict) else None
            if isinstance(artifacts, list) and artifacts:
                payload["artifacts"] = artifacts
            files = safe_result.get("files") if isinstance(safe_result, dict) else None
            if isinstance(files, list) and files:
                payload["files"] = files
            action_links = safe_result.get("action_links") if isinstance(safe_result, dict) else None
            if isinstance(action_links, list) and action_links:
                payload["action_links"] = action_links
        return {key: value for key, value in payload.items() if value not in (None, "")}

    @staticmethod
    def _display_group_id_for_tool_event(event: dict[str, Any], *, tool_key: str) -> str:
        if tool_key in MULTI_INSTANCE_DISPLAY_TOOLS:
            return str(event.get("tool_call_id") or event.get("event_id") or "").strip()
        if tool_key not in SINGLETON_DISPLAY_TOOLS:
            # 非单例/非多实例工具（如 retain、read_file 等内置运行时工具）也按
            # tool_call_id 分组：started/finished 两次 display 事件必须落在同一个
            # group，否则前端无法把 running 卡片与 completed 卡片合并（会话里会
            # 残留一个一直转圈的卡片）。与 RuntimeDisplayProjector._display_group_id
            # 的兜底逻辑保持一致。
            return str(event.get("tool_call_id") or event.get("event_id") or "").strip()
        turn_id = str(
            event.get("source_message_id")
            or event.get("message_id")
            or event.get("execution_id")
            or event.get("conversation_id")
            or "runtime"
        ).strip()
        return f"{turn_id}:tool:{tool_key}" if turn_id else ""

    @staticmethod
    def _strip_user_hidden_error_details(value: Any) -> Any:
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for key, item in value.items():
                if key in {"technical_message", "traceback", "stack", "stack_trace"}:
                    continue
                if key == "error":
                    sanitized = sanitize_tool_error_message(item)
                    cleaned[key] = {
                        "code": str(sanitized.get("code") or "tool_error"),
                        "message": str(sanitized.get("message") or "工具执行失败，详情可展开查看。"),
                    }
                else:
                    cleaned[key] = ToolGateway._strip_user_hidden_error_details(item)
            return cleaned
        if isinstance(value, list):
            return [ToolGateway._strip_user_hidden_error_details(item) for item in value]
        return value

    def _definition_for_event(self, tool_key: str) -> ToolDefinitionV2 | None:
        try:
            return self._resolve_definition(tool_key)
        except Exception:
            return None

    @staticmethod
    def _display_for_event(
        tool_key: str,
        definition: ToolDefinitionV2 | None,
        *,
        result: ToolResultV2 | None,
    ) -> dict[str, Any]:
        result_display = result.display if result is not None and isinstance(result.display, dict) else {}
        title = (
            result_display.get("title")
            or (definition.display_name if definition is not None else "")
            or tool_key
        )
        display = {
            **result_display,
            "title": title,
        }
        if definition is not None:
            display.setdefault("block_kind", "tool")
            display.setdefault("presentation_kind", str(definition.tool_layer))
            display.setdefault("capability_domain", str(definition.capability_domain))
            display.setdefault("business_domain", definition.module or definition.category)
        return {key: value for key, value in display.items() if value is not None and value != ""}

    @staticmethod
    def _metadata_for_event(definition: ToolDefinitionV2 | None) -> dict[str, Any]:
        if definition is None:
            return {}
        return {
            "tool_key": definition.tool_key,
            "display_name": definition.display_name,
            "source_scope": str(definition.source_scope),
            "category": definition.category,
            "toolset": definition.toolset,
            "module": definition.module,
            "stage": definition.stage,
            "tool_layer": str(definition.tool_layer),
            "capability_domain": str(definition.capability_domain),
            "operation_type": definition.operation_type,
            "safety": definition.safety,
            "mutates_business_state": definition.mutates_business_state,
            "business_refresh_events": list(definition.business_refresh_events or []),
            "artifact_types": list(definition.artifact_types or []),
        }
