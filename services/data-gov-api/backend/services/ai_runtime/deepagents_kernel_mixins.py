"""DeepAgentsKernel method-family mixins (P0-3c kernel split).

Method families extracted verbatim from deepagents_kernel.py.  The kernel
class inherits these mixins, so self.* cross-calls keep resolving through the
MRO.  Self-less helpers referenced via the hardcoded class name
(DeepAgentsKernel._x(...)) resolve at call time through the module global
that deepagents_kernel injects right after its class definition.

Patchability rule: names that tests monkeypatch on the deepagents_kernel
module (create_deep_agent, RubricMiddleware, ResilientRubricMiddleware,
ProviderAwareSummarizationMiddleware, SummarizationToolMiddleware,
HarnessProfile, HarnessProfileConfig, LocalShellBackend, SkillAssetResolver,
get_model_provider, get_model_identifier) must be resolved from the kernel at
CALL time via a function-local import — a module-level binding here would not
see the test patch.  Names that tests never patch may be imported statically.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import replace
import json
import inspect
import logging
import os
from pathlib import Path
import re
import time
from copy import deepcopy
from typing import Annotated, Any, AsyncIterator, Awaitable, Callable, Literal, NotRequired

from jsonschema import Draft202012Validator
from pydantic import Discriminator, Field, create_model
from typing_extensions import TypedDict

from services.ai_runtime.contracts import (
    is_datasource_ingestion_task,
)

try:  # pragma: no cover - exercised by monkeypatch in unit tests.
    from deepagents import create_deep_agent
    from deepagents.backends import CompositeBackend, LocalShellBackend, StateBackend
    from deepagents.backends.filesystem import FilesystemBackend
    from deepagents.middleware.filesystem import FilesystemPermission
    from deepagents.middleware import (
        RubricMiddleware,
        SummarizationMiddleware as DeepAgentsSummarizationMiddleware,
        SummarizationToolMiddleware,
    )
    from deepagents.middleware.rubric import (
        RUBRIC_GRADER_MESSAGE_SOURCE,
        GraderResponse,
        RubricState,
    )
    from deepagents.profiles import (
        GeneralPurposeSubagentProfile,
        HarnessProfile,
        HarnessProfileConfig,
        register_harness_profile,
    )
    from deepagents._models import get_model_identifier, get_model_provider
    from langchain.agents import create_agent
    from langchain.agents.middleware import AgentMiddleware, TodoListMiddleware, hook_config
    from langchain.agents.middleware.types import AgentState, PrivateStateAttr
    from langchain_core.callbacks import AsyncCallbackHandler
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langgraph.types import Command
    from langgraph.types import Overwrite
except ImportError:  # pragma: no cover
    create_deep_agent = None  # type: ignore[assignment]
    CompositeBackend = None  # type: ignore[assignment]
    FilesystemBackend = None  # type: ignore[assignment]
    LocalShellBackend = None  # type: ignore[assignment]
    FilesystemPermission = None  # type: ignore[assignment]
    StateBackend = None  # type: ignore[assignment]
    RubricMiddleware = None  # type: ignore[assignment]
    RUBRIC_GRADER_MESSAGE_SOURCE = "rubric_grader"
    GraderResponse = None  # type: ignore[assignment]
    RubricState = dict  # type: ignore[assignment,misc]
    DeepAgentsSummarizationMiddleware = None  # type: ignore[assignment]
    SummarizationToolMiddleware = None  # type: ignore[assignment]
    HarnessProfile = None  # type: ignore[assignment]
    HarnessProfileConfig = None  # type: ignore[assignment]
    GeneralPurposeSubagentProfile = None  # type: ignore[assignment]
    register_harness_profile = None  # type: ignore[assignment]
    get_model_identifier = None  # type: ignore[assignment]
    get_model_provider = None  # type: ignore[assignment]
    create_agent = None  # type: ignore[assignment]
    AgentMiddleware = object  # type: ignore[assignment,misc]
    TodoListMiddleware = None  # type: ignore[assignment]
    hook_config = None  # type: ignore[assignment]
    AgentState = dict  # type: ignore[assignment,misc]
    PrivateStateAttr = object  # type: ignore[assignment,misc]
    AsyncCallbackHandler = object  # type: ignore[assignment,misc]
    AIMessage = None  # type: ignore[assignment]
    HumanMessage = None  # type: ignore[assignment]
    ToolMessage = None  # type: ignore[assignment]
    Command = None  # type: ignore[assignment]
    Overwrite = None  # type: ignore[assignment]

from services.ai_runtime.deepagents_event_adapter import DeepAgentsEventAdapter
from services.ai_runtime.deepagents_tool_adapter import DeepAgentsToolAdapter
# P0-3g: 质量事件 mixin 仍保留 output-contract 模块里搬走的历史裸名引用
# （运行时的完成门禁已在 2026-09-16 退役，见 docs/lessons/bugs.md）。
from services.ai_runtime.deepagents_kernel_output_contract import (
    _rubric_stream_payload,
)
# P0-3f: the middleware-assembly mixin keeps historical bare-name references
# to the rubric base class and the discovery tool set now owned by the
# middleware module (no import cycle: middleware does not import mixins).
from services.ai_runtime.deepagents_kernel_middleware import (
    _NATIVE_RUBRIC_MIDDLEWARE,
    _DEEPAGENTS_DISCOVERY_TOOLS,
    InvalidToolCallRecoveryMiddleware,
    PhysicalModelCallCallback,
    QualityReviewerModelCallback,
    RuntimeBuiltinToolScopeMiddleware,
    SuspendPlanMiddleware,
    SkillToolExposureMiddleware,
    LineAddressableToolResultMiddleware,
    OpenAICompatibleToolMessageMiddleware,
    LegacyReasoningStateCleanupMiddleware,
    RepeatedReadGuardMiddleware,
)
from services.ai_runtime.context_budget import (
    CURRENT_CONTEXT_BUDGET_REPORT,
    ContextBudgetLimits,
    ContextBudgetExceededError,
    ProviderContextBudgetMiddleware,
    estimate_provider_input_tokens,
    observed_ceiling_key,
)
from services.ai_runtime.finalization import (
    build_quality_review_skipped_event,
    quality_review_required,
)
from services.ai_runtime.harness_context import HarnessSessionContext
from services.ai_runtime.message_content import strip_legacy_reasoning_markers
from services.ai_runtime.prompt_composer import default_harness_prompt_composer
from services.ai_runtime.quality_policy import (
    QUALITY_CRITERION_CONTRACT_ID,
    QUALITY_CRITERION_CONTRACT_LABEL,
    QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS,
    QUALITY_REVIEW_MAX_ITERATIONS,
    compile_quality_tool_keys,
    compile_runtime_quality_policy,
)
from services.ai_runtime.reasoning import build_reasoning_request_options
from services.ai_runtime.runtime_metadata import enrich_runnable_config
from services.ai_runtime.resource_limited_shell import ResourceLimitedLocalShellBackend
from services.ai_runtime.skill_assets import SkillAssetResolver
from services.ai_runtime.tools.definitions import ToolContext
from services.ai_runtime.tools.gateway import ToolGateway


logger = logging.getLogger(__name__)


def _business_question_execution_guidance(entry: Any) -> str:
    """Keep small business-question aggregations on a short, verifiable path."""

    if (
        str(getattr(entry, "module", "") or "").strip().lower()
        != "data_governance"
        or str(getattr(entry, "stage", "") or "").strip().lower()
        != "business_question"
    ):
        return ""
    return (
        "本轮是数据问数：如果用户已经给出目标物理表名和本次统计所需的全部实际字段名，"
        "先确认数据源 ID，"
        "再按原名直接调用 `export_source_rows`（传 `schema_name`、`table_name` 和"
        " `columns`），让导出工具校验字段；此时跳过 `fetch_schemas`。表名/字段名不完整、"
        "有歧义或导出明确报字段错误时才查 Schema。已经拿到字段明细时不要重复调用"
        " `fetch_schemas`；只导出计算必需的列，并先检查导出是否完整。"
        "单表分组、计数和占比等小型聚合，使用一次 `execute` 的 Python heredoc 直接读取"
        " `export_source_rows` 回执中的文件路径并输出校验过的结果；不要先用 `write_file`"
        " 创建临时脚本，也不要为寻找工作区路径反复调用 `ls`。只有首次执行明确返回"
        "路径或脚本错误时才修正并重试。"
    )

# Injected by deepagents_kernel at the end of its module, after the class
# definition: the hardcoded DeepAgentsKernel._x(...) references in the moved
# methods resolve through this global at call time.
DeepAgentsKernel: Any = None  # type: ignore[assignment]

# 这些旧工具仍有实现（供调用/审计/兼容），但不再逐行注入 system prompt：
def _fetch_schemas_full_batch_hint(window_tokens: int) -> int:
    """与 fetch_schemas 的窗口分级保持一致（system prompt 只做提示）。"""

    window = int(window_tokens or 0)
    if window <= 0:
        return 3
    if window <= 64_000:
        return 3
    if window <= 128_000:
        return 5
    if window <= 256_000:
        return 8
    return 12


def _abbreviate_tool_description(description: str, limit: int = 96) -> str:
    """把工具描述压缩到单行，供工具摘要注入 system prompt 时控制 token。

    顺带剥掉 TOOL.md 的首个 Markdown 标题（`# 调整本体建模范围`）与紧随其后的
    display name —— 它只是把标题重复了一遍，白占摘要预算且不增加区分度。
    """
    text = str(description or "").strip()
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    while lines and lines[0].startswith("#"):
        lines.pop(0)
    collapsed = " ".join(" ".join(lines).split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


class KernelParsingMixin:
    """Parsing/coercion helpers for entry payloads and schema-change ids."""

    async def _auto_close_schema_change_fusion(
        self,
        ctx: HarnessSessionContext,
        successful_tool_results: dict[str, Any],
    ) -> AsyncIterator[dict[str, Any]]:
        """Close explicit schema-change fusion tasks when the model omits the final commit tool."""

        if self.tool_gateway is None:
            return
        if "commit_ontology_change_set" in successful_tool_results:
            return
        schema_change_ids = self._schema_change_ids_from_entry(ctx)
        if not schema_change_ids:
            return
        if not self._has_schema_change_mutation(successful_tool_results):
            return

        emitted_events: list[dict[str, Any]] = []
        previous_sink = getattr(self.tool_gateway, "event_sink", None)
        setattr(self.tool_gateway, "event_sink", emitted_events.append)
        try:
            result = await self.tool_gateway.execute(
                tool_key="commit_ontology_change_set",
                args={
                    "change_type": "schema_change_fusion",
                    "summary": "结构变更已通过本体建模 Harness 链路融合并收口。",
                    "change_payload": {
                        "schema_change_ids": schema_change_ids,
                        "resolve_schema_changes": True,
                        "auto_close_reason": "harness_schema_change_fusion_postcondition",
                    },
                    "schema_change_ids": schema_change_ids,
                    "resolve_schema_changes": True,
                    "processed_by_name": "Harness Agent",
                },
                context=ToolContext(
                    conversation_id=ctx.session_id,
                    execution_id=ctx.turn_id,
                    source_message_id=ctx.entry.source_message_id,
                    project_id=ctx.project_id,
                    user_id=ctx.user_id,
                    module=ctx.module,
                    stage=ctx.stage,
                    user_text=str(getattr(ctx.entry, "user_input", "") or getattr(ctx.entry, "content", "") or ""),
                    page_context=ctx.page_context_pack,
                    structured_input=ctx.entry.structured_input,
                    workspace_root=(
                        ctx.workspace_pack.get("workspace_root")
                        or ctx.workspace_pack.get("root")
                        or ctx.workspace_pack.get("path")
                    ),
                    skill_pack_ref=self._first_skill_key(ctx),
                    # 平台内部后置条件：commit_ontology_change_set 已从模型可见面退役
                    # （写工具自动登记变更集、完成校验自动提交），但这条自动收口仍必须能执行。
                    internal_call=True,
                ),
            )
        finally:
            setattr(self.tool_gateway, "event_sink", previous_sink)
        if result.success:
            successful_tool_results["commit_ontology_change_set"] = result.model_dump(
                mode="json"
            )
        for event in emitted_events:
            yield event

    @staticmethod
    def _schema_change_ids_from_entry(ctx: HarnessSessionContext) -> list[int]:
        payloads = [
            (
                ctx.entry.structured_input
                if isinstance(ctx.entry.structured_input, dict)
                else {}
            ),
            ctx.entry.page_context if isinstance(ctx.entry.page_context, dict) else {},
        ]
        values: list[Any] = []
        for payload in payloads:
            values.extend(
                [
                    payload.get("schema_change_ids"),
                    payload.get("change_ids"),
                    payload.get("schema_change_id"),
                    payload.get("change_id"),
                ]
            )
            page_context = payload.get("page_context")
            if isinstance(page_context, dict):
                values.extend(
                    [
                        page_context.get("schema_change_ids"),
                        page_context.get("change_ids"),
                        page_context.get("schema_change_id"),
                        page_context.get("change_id"),
                    ]
                )
        result: list[int] = []
        for value in values:
            for item in DeepAgentsKernel._coerce_int_list(value):
                if item not in result:
                    result.append(item)
        return result

    @staticmethod
    def _coerce_int_list(value: Any) -> list[int]:
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text[0] == "[":
                try:
                    return DeepAgentsKernel._coerce_int_list(json.loads(text))
                except json.JSONDecodeError:
                    return []
            value = [part.strip() for part in text.split(",")]
        if not isinstance(value, (list, tuple, set)):
            value = [value]
        result: list[int] = []
        for item in value:
            try:
                parsed = int(item)
            except (TypeError, ValueError):
                continue
            if parsed > 0:
                result.append(parsed)
        return result

    @staticmethod
    def _has_schema_change_mutation(successful_tool_results: dict[str, Any]) -> bool:
        mutation_tools = {
            "write_ontology",
            "assign_entities_to_domains",
            "persist_ontology_modeling_report",
        }
        return bool(mutation_tools.intersection(successful_tool_results))



class KernelMemoryMaintenanceMixin:
    """Turn-end memory maintenance helpers."""

    async def _maintain_memory_after_turn(
        self,
        ctx: HarnessSessionContext,
        final_assistant_text: str,
    ) -> AsyncIterator[dict[str, Any]]:
        if self.tool_gateway is None:
            return
        candidate = self._explicit_memory_candidate(ctx)
        if candidate is None:
            return
        tool_pack = ctx.tool_pack if isinstance(ctx.tool_pack, dict) else {}
        registered_tool_keys = {
            str(value or "").strip()
            for value in (
                tool_pack.get("registered_tool_keys")
                or tool_pack.get("tool_keys")
                or []
            )
            if str(value or "").strip()
        }
        if "retain" not in registered_tool_keys:
            return
        if self._assistant_refused_memory(final_assistant_text):
            return
        emitted_events: list[dict[str, Any]] = []
        previous_sink = getattr(self.tool_gateway, "event_sink", None)
        setattr(self.tool_gateway, "event_sink", emitted_events.append)
        try:
            result = await self.tool_gateway.execute(
                tool_key="retain",
                args={
                    "content": candidate["content"],
                    "dimension": candidate["dimension"],
                    "memory_type": candidate["memory_type"],
                    "metadata": {
                        "source": "post_turn_memory_maintenance",
                        "visibility": "user_visible",
                    },
                    "tags": candidate["tags"],
                },
                context=ToolContext(
                    conversation_id=ctx.session_id,
                    execution_id=ctx.turn_id,
                    source_message_id=ctx.entry.source_message_id,
                    project_id=ctx.project_id,
                    user_id=ctx.user_id,
                    module=ctx.module,
                    stage=ctx.stage,
                    user_text=str(getattr(ctx.entry, "user_input", "") or getattr(ctx.entry, "content", "") or ""),
                    page_context=ctx.page_context_pack,
                    structured_input=ctx.entry.structured_input,
                    workspace_root=(
                        ctx.workspace_pack.get("workspace_root")
                        or ctx.workspace_pack.get("root")
                        or ctx.workspace_pack.get("path")
                    ),
                    skill_pack_ref=self._first_skill_key(ctx),
                    allowed_memory_scopes=list(
                        (ctx.authorization_pack or {}).get("allowed_memory_scopes")
                        or []
                    ),
                ),
            )
        finally:
            setattr(self.tool_gateway, "event_sink", previous_sink)
        for event in emitted_events:
            yield event
        if result.success:
            memory_id = (
                (result.data or {}).get("memory_id")
                if isinstance(result.data, dict)
                else None
            )
            yield {
                "event_type": "memory_maintenance",
                "status": "completed",
                "summary": "已保存 1 条长期记忆",
                "memory_action": "retain",
                "memory_id": memory_id,
                "dimension": candidate["dimension"],
                "memory_type": candidate["memory_type"],
                "visible": True,
            }
        else:
            yield {
                "event_type": "memory_maintenance",
                "status": "skipped",
                "summary": "记忆维护未写入",
                "memory_action": "retain",
                "reason": result.summary or result.status,
                "visible": True,
            }

    @staticmethod
    def _explicit_memory_candidate(ctx: HarnessSessionContext) -> dict[str, Any] | None:
        text = str(ctx.entry.user_input or ctx.entry.content or "").strip()
        if not text:
            return None
        lowered = text.lower()
        markers = (
            "记住",
            "记一下",
            "以后",
            "后续",
            "默认",
            "偏好",
            "remember",
            "preference",
        )
        if not any(marker in lowered for marker in markers):
            return None
        content = DeepAgentsKernel._clean_memory_candidate_text(text)
        if not content or len(content) < 6 or len(content) > 500:
            return None
        if DeepAgentsKernel._looks_sensitive_memory(content):
            return None
        dimension = (
            "project"
            if ctx.project_id is not None
            else "user" if ctx.user_id is not None else "session"
        )
        allowed = set((ctx.authorization_pack or {}).get("allowed_memory_scopes") or [])
        if allowed and dimension not in allowed:
            if "session" not in allowed:
                return None
            dimension = "session"
        tags = ["source:post_turn"]
        if ctx.module:
            tags.append(f"module:{ctx.module}")
        if ctx.stage:
            tags.append(f"stage:{ctx.stage}")
        return {
            "content": content,
            "dimension": dimension,
            "memory_type": (
                "procedural"
                if any(marker in content for marker in ("默认", "以后", "后续", "偏好"))
                else "semantic"
            ),
            "tags": tags,
        }

    @staticmethod
    def _clean_memory_candidate_text(text: str) -> str:
        content = str(text or "").strip()
        prefixes = ("请记住：", "请记住:", "记住：", "记住:", "记一下：", "记一下:")
        for prefix in prefixes:
            if content.startswith(prefix):
                content = content[len(prefix) :].strip()
                break
        return content

    @staticmethod
    def _looks_sensitive_memory(content: str) -> bool:
        lowered = content.lower()
        sensitive_markers = (
            "password",
            "passwd",
            "token",
            "secret",
            "api_key",
            "apikey",
            "密钥",
            "密码",
            "身份证",
            "银行卡",
        )
        return any(marker in lowered for marker in sensitive_markers)

    @staticmethod
    def _assistant_refused_memory(final_assistant_text: str) -> bool:
        text = str(final_assistant_text or "")
        return any(
            marker in text
            for marker in ("不能保存", "不会保存", "无法保存", "不应保存")
        )



class KernelContextAssemblyMixin:
    """Model context assembly and compaction helpers (P0-3d split)."""

    @staticmethod
    def _conversation_messages(ctx: HarnessSessionContext) -> list[dict[str, Any]]:
        pack = ctx.conversation_pack if isinstance(ctx.conversation_pack, dict) else {}
        messages = pack.get("messages") or []
        if not isinstance(messages, list):
            return []
        return [message for message in messages if isinstance(message, dict)][-12:]

    @staticmethod
    def _historical_conversation_messages(
        ctx: HarnessSessionContext,
    ) -> list[dict[str, str]]:
        source_message_id = str(ctx.entry.source_message_id or "").strip()
        historical: list[dict[str, str]] = []
        for message in DeepAgentsKernel._conversation_messages(ctx):
            message_id = str(message.get("message_id") or "").strip()
            if source_message_id and message_id == source_message_id:
                continue
            content = str(message.get("content") or "").strip()
            if not content:
                continue
            role = str(message.get("role") or "user").strip().lower()
            if role not in {"user", "assistant"}:
                role = "assistant"
            historical.append({"role": role, "content": content})
        return historical[-12:]

    @staticmethod
    def _context_message(ctx: HarnessSessionContext) -> str:
        payload = {
            "system_prompt_context": {
                "platform": "intelligent_data_governance",
                "runtime": "harness_agent",
                "turn_boundary": {
                    "historical_conversation": "reference_only",
                    "previous_execution_contract": "not_active",
                    "current_user_message": "authoritative",
                },
                # Self-routing turns keep the full authorized registry in
                # ``registered_tool_keys`` while leaving the initial native
                # binding empty.  That is still a usable tool context.
                "can_use_tools": bool(
                    (ctx.tool_pack or {}).get("tool_keys")
                    or (ctx.tool_pack or {}).get("registered_tool_keys")
                ),
                "principles": [
                    "no_full_source_storage",
                    "evidence_first",
                    "deterministic_persistence",
                ],
                "user_visible_boundaries": {
                    "visible_entry_policy": "explicit_context_or_artifact_only",
                    "internal_identifier_policy": {
                        "examples": [
                            "report_id",
                            "artifact_id",
                            "bundle_id",
                            "execution_snapshot_id",
                            "qr_",
                        ],
                        "rule": "not_user_lookup_entry",
                    },
                    "completion_reply_policy": "mention_visible_location_only_when_explicit",
                },
                "context_priority": [
                    "current_user_intent",
                    "explicit_turn_action",
                    "verified_project_facts",
                    "conversation_history",
                    "passive_page_context",
                ],
                "page_context_policy": "use_only_when_required_by_current_turn",
            },
            "session": {
                "conversation_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "project_id": ctx.project_id,
                "user_id": ctx.user_id,
                "module": ctx.module,
                "stage": ctx.stage,
                "action": ctx.entry.action,
                # Page actions may carry schema previews or multi-file
                # metadata. Bound this copy so the dedicated file_context
                # (which contains authoritative read_path values) survives.
                "structured_input": DeepAgentsKernel._compact_pack(
                    DeepAgentsKernel._model_structured_input(ctx), max_chars=6000
                ),
            },
            "conversation": DeepAgentsKernel._conversation_context_summary(ctx),
            "page_context": DeepAgentsKernel._compact_pack(
                DeepAgentsKernel._model_page_context(ctx), max_chars=2500
            ),
            "file_context": DeepAgentsKernel._compact_file_pack(
                ctx.file_pack, max_chars=2500
            ),
            "workspace_context": DeepAgentsKernel._compact_workspace_pack(
                ctx.workspace_pack, max_chars=2500
            ),
            "artifact_context": DeepAgentsKernel._compact_pack(
                ctx.artifact_pack, max_chars=2500
            ),
            "skill_pack": DeepAgentsKernel._model_context_skill_pack(ctx),
            "tool_pack": DeepAgentsKernel._model_context_tool_pack(ctx),
            "rule_pack": DeepAgentsKernel._compact_pack(ctx.rule_pack, max_chars=4000),
            "memory_pack": DeepAgentsKernel._memory_context_summary(ctx),
        }
        current = (ctx.page_context_pack or {}).get("verified_ontology_working_copy")
        if current:
            # This is read server-side for this turn, not part of passive navigation hints.
            payload["system_prompt_context"]["current_ontology_working_copy"] = current
            payload["system_prompt_context"]["working_copy_policy"] = (
                "讨论当前模型或询问重建范围时，以本轮草稿事实为准；历史消息、发布版本、旧报告和源表数量不能代表当前对象。"
                "预览不是完整清单。未给出的数量和发布阻断需读取最新状态，未核实时不要报数。"
                "本轮若已修改模型，请在确认范围前重新读取。"
            )
        context_text = DeepAgentsKernel._to_json(payload, max_chars=32000)
        try:
            compact_payload = json.loads(context_text)
        except json.JSONDecodeError:
            compact_payload = {"truncated_context": context_text}
        template = DeepAgentsKernel._runtime_prompt(ctx, "context_envelope")
        if template:
            return default_harness_prompt_composer.render(
                template,
                {"context_json": compact_payload},
            )
        return default_harness_prompt_composer.compose_context_message(compact_payload)

    @staticmethod
    def _model_structured_input(ctx: HarnessSessionContext) -> dict[str, Any]:
        structured = (
            deepcopy(ctx.entry.structured_input)
            if isinstance(ctx.entry.structured_input, dict)
            else {}
        )
        denied_keys = {
            "pagecontext",
            "verifiedontologyworkingcopy",
            "selection",
            "runtimesummary",
            "navigation",
            "routepath",
            "routename",
            "available rail tabs",
            "availablerailtabs",
            "selectednodetitle",
            "selectedtreekey",
            "drawertablabel",
            "activerailtablabel",
        }

        def project(value: Any) -> Any:
            if isinstance(value, dict):
                projected: dict[str, Any] = {}
                for key, item in value.items():
                    normalized = (
                        str(key or "")
                        .strip()
                        .lower()
                        .replace("_", "")
                        .replace("-", "")
                    )
                    if normalized in denied_keys:
                        continue
                    projected[str(key)] = project(item)
                return projected
            if isinstance(value, list):
                return [project(item) for item in value]
            return value

        projected = project(structured)
        if not isinstance(projected, dict):
            return {}

        params = projected.get("params")
        action = str(
            ctx.entry.action
            or projected.get("action")
            or (params.get("action") if isinstance(params, dict) else "")
            or ""
        ).strip()
        if action == "ingest_uploaded_file_datasources":
            projected = DeepAgentsKernel._compact_uploaded_file_context(projected)
        return projected

    @staticmethod
    def _compact_uploaded_file_context(value: dict[str, Any]) -> dict[str, Any]:
        """Keep upload references while dropping parse previews from the model view.

        The authoritative file and datasource records remain in the runtime
        entry for ToolGateway execution. Only the context message sent to the
        model is compacted; paths and IDs needed for governed reads are kept.
        """
        reference_keys = {
            "kind",
            "file_id",
            "file_name",
            "original_filename",
            "file_type",
            "file_path",
            "object_key",
            "workspace_path",
            "read_path",
            "registration_path",
            "registration_file_path",
            "datasource_id",
            "datasource_name",
            "datasource_type",
            "knowledge_job_id",
            "knowledge_source_id",
        }

        def compact(value: Any, *, in_upload_refs: bool = False) -> Any:
            if isinstance(value, list):
                return [compact(item, in_upload_refs=in_upload_refs) for item in value]
            if not isinstance(value, dict):
                return value
            if in_upload_refs:
                return {
                    str(key): compact(item)
                    for key, item in value.items()
                    if str(key) in reference_keys
                    and item not in (None, "", [], {})
                }
            result: dict[str, Any] = {}
            for key, item in value.items():
                key_text = str(key)
                if key_text in {"uploaded_file_datasources", "uploaded_file_refs"}:
                    if isinstance(item, list):
                        result[key_text] = [
                            compact(ref, in_upload_refs=True)
                            for ref in item
                            if isinstance(ref, dict)
                        ]
                    continue
                result[key_text] = compact(item)
            return result

        return compact(value)

    @staticmethod
    def _model_page_context(ctx: HarnessSessionContext) -> dict[str, Any]:
        page_context = (
            ctx.page_context_pack if isinstance(ctx.page_context_pack, dict) else {}
        )
        projected: dict[str, Any] = {}

        project = page_context.get("project")
        if isinstance(project, dict):
            project_identity = {
                key: project.get(key)
                for key in ("id", "name", "status")
                if project.get(key) not in (None, "")
            }
            if project_identity:
                projected["project"] = project_identity

        aliases = (
            ("project_id", ("project_id", "projectId")),
            ("project_name", ("project_name", "projectName")),
            ("surface", ("surface",)),
            ("module", ("module", "page_module")),
            ("active_view", ("active_view",)),
            ("active_rail_tab", ("active_rail_tab",)),
        )
        for target_key, source_keys in aliases:
            value = next(
                (
                    page_context.get(source_key)
                    for source_key in source_keys
                    if page_context.get(source_key) not in (None, "")
                ),
                None,
            )
            if value is not None:
                projected[target_key] = value

        if "project_id" not in projected and ctx.project_id is not None:
            projected["project_id"] = ctx.project_id
        if "module" not in projected and ctx.module:
            projected["module"] = ctx.module

        structured = (
            ctx.entry.structured_input
            if isinstance(ctx.entry.structured_input, dict)
            else {}
        )
        context_refs = structured.get("context_refs")
        has_explicit_focus = bool(
            ctx.entry.source == "page_action"
            or ctx.entry.action
            or (isinstance(context_refs, list) and context_refs)
            or structured.get("entity_id")
            or structured.get("entityId")
        )
        if not has_explicit_focus:
            return projected

        projected["action"] = ctx.entry.action or structured.get("action")
        entity_type = (
            structured.get("entity_type")
            or structured.get("entityType")
            or page_context.get("entity_type")
            or page_context.get("entityType")
        )
        entity_id = (
            structured.get("entity_id")
            or structured.get("entityId")
            or page_context.get("entity_id")
            or page_context.get("entityId")
        )
        if entity_type not in (None, ""):
            projected["entity_type"] = entity_type
        if entity_id not in (None, ""):
            projected["entity_id"] = entity_id
        if isinstance(context_refs, list) and context_refs:
            projected["context_refs"] = context_refs[:20]
        return {key: value for key, value in projected.items() if value is not None}

    @staticmethod
    def _model_context_skill_pack(ctx: HarnessSessionContext) -> dict[str, Any]:
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        agent_self_routing = skill_pack.get("agent_self_routing") is True
        available_skill_keys = list(
            skill_pack.get("available_skill_keys")
            or skill_pack.get("skill_keys")
            or []
        )
        return {
            "agent_self_routing": agent_self_routing,
            "available_skill_count": len(available_skill_keys),
            "active_skill_keys": list(skill_pack.get("active_skill_keys") or []),
            "primary_skill_key": skill_pack.get("primary_skill_key"),
            "routing_preference_keys": list(
                skill_pack.get("routing_preference_keys") or []
            ),
            "guidance_candidate_count": len(
                skill_pack.get("guidance_candidates") or []
            ),
            "has_output_contract": bool(skill_pack.get("output_contract")),
            "has_rubric": bool(
                skill_pack.get("rubric") or skill_pack.get("rubric_criteria")
            ),
            "deepagents_skill_sources": "mounted_under_/skills_for_agent_discovery",
        }

    @staticmethod
    def _model_context_tool_pack(ctx: HarnessSessionContext) -> dict[str, Any]:
        tool_pack = ctx.tool_pack if isinstance(ctx.tool_pack, dict) else {}
        tool_keys = [str(key) for key in tool_pack.get("tool_keys") or [] if key]
        registered_tool_keys = [
            str(key) for key in tool_pack.get("registered_tool_keys") or [] if key
        ]
        available_tool_keys = registered_tool_keys or tool_keys
        return {
            "tools_bound_natively": True,
            "tool_count": len(available_tool_keys),
            "registered_tool_count": len(available_tool_keys),
            "tool_exposure_mode": tool_pack.get("tool_scope") or "global_runtime_policy",
        }

    @staticmethod
    def _conversation_context_summary(ctx: HarnessSessionContext) -> dict[str, Any]:
        pack = ctx.conversation_pack if isinstance(ctx.conversation_pack, dict) else {}
        latest_execution = (
            pack.get("latest_execution")
            if isinstance(pack.get("latest_execution"), dict)
            else None
        )
        previous_execution = None
        if latest_execution is not None:
            previous_execution = {
                "execution_snapshot_id": latest_execution.get(
                    "execution_snapshot_id"
                ),
                "execution_status": latest_execution.get("execution_status"),
                "runtime_id": latest_execution.get("runtime_id"),
                "scope": "previous_turn_reference",
            }
        return {
            "message_count": pack.get("message_count", 0),
            "previous_turn_summary": pack.get("current_summary"),
            "previous_execution": previous_execution,
            "recent_message_count_in_payload": len(
                DeepAgentsKernel._historical_conversation_messages(ctx)
            ),
            "note": "历史对话仅作为上一轮参考；当前 Skill、Tool 和执行目标以本轮上下文及最后一条用户消息为准。",
        }

    @staticmethod
    def _memory_context_summary(ctx: HarnessSessionContext) -> dict[str, Any]:
        memory_pack = ctx.memory_pack if isinstance(ctx.memory_pack, dict) else {}
        items = (
            memory_pack.get("items")
            if isinstance(memory_pack.get("items"), list)
            else []
        )
        return {
            "memory_item_count": len(items),
            "retrieval_order": list(memory_pack.get("retrieval_order") or []),
            "dimension_breakdown": dict(
                (memory_pack.get("summary") or {}).get("dimension_breakdown") or {}
            ),
            "deepagents_memory_sources": ["/memory/AGENTS.md"] if items else [],
            "note": "记忆正文通过 DeepAgents memory/files 注入；这里仅保留治理摘要。",
            # 本轮实际注入的记忆条目（供前端「AI 记忆」浮框展示具体内容，
            # 对齐 DeepSeek Harness 让用户看到注入了什么记忆）。content 有界截断。
            "items": DeepAgentsKernel._memory_display_items(items),
        }

    @staticmethod
    def _memory_display_items(items: list[Any]) -> list[dict[str, Any]]:
        """把注入的记忆条目投影成用户可见的轻量视图（有界截断）。"""
        display: list[dict[str, Any]] = []
        for index, item in enumerate(items or [], start=1):
            if not isinstance(item, dict):
                continue
            dimension = str(item.get("dimension") or "").strip()
            memory_type = str(item.get("memory_type") or "").strip()
            domain = str(item.get("domain") or "").strip()
            title = str(
                item.get("title") or item.get("name") or f"记忆 {index}"
            ).strip()
            content = str(
                item.get("content") or item.get("summary") or item.get("text") or ""
            ).strip()
            if not content and not title:
                continue
            display.append({
                "dimension": dimension,
                "memory_type": memory_type,
                "domain": domain,
                "title": title,
                "content": content[:240] + ("…" if len(content) > 240 else ""),
            })
        return display

    @staticmethod
    def _compact_pack(value: Any, *, max_chars: int) -> Any:
        text = DeepAgentsKernel._to_json(value or {}, max_chars=max_chars)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"truncated_text": text}

    @staticmethod
    def _compact_file_pack(value: Any, *, max_chars: int) -> dict[str, Any]:
        """Keep model-readable paths ahead of verbose file metadata.

        A raw character slice can cut a JSON object in the middle of a path,
        leaving the Agent with names but no usable workspace location. The
        compact view intentionally contains only the fields needed to locate
        and register a file, and limits the list without breaking JSON.
        """
        pack = value if isinstance(value, dict) else {}
        raw_files = pack.get("readable_files")
        if not isinstance(raw_files, list):
            raw_files = pack.get("files") if isinstance(pack.get("files"), list) else []
        source_priority = {
            "current_turn_attachment": 0,
            "datasource_file_mirror": 1,
            "selected_context_file": 2,
            "workspace_file": 2,
            "conversation_attachment": 3,
        }
        raw_files = [
            item
            for _, item in sorted(
                enumerate(raw_files),
                key=lambda pair: (
                    source_priority.get(
                        str(pair[1].get("source") or ""),
                        2,
                    ),
                    pair[0],
                ),
            )
            if isinstance(item, dict)
        ]
        readable_files: list[dict[str, Any]] = []
        for item in raw_files:
            compact_item = {
                key: item.get(key)
                for key in (
                    "file_id",
                    "file_name",
                    "read_path",
                    "workspace_path",
                    "registration_path",
                    "source",
                )
                if item.get(key) is not None
            }
            if compact_item.get("read_path"):
                readable_files.append(compact_item)
        unreadable_files = pack.get("unreadable_files")
        if not isinstance(unreadable_files, list):
            unreadable_files = [
                {
                    key: item.get(key)
                    for key in ("file_id", "file_name", "file_path", "read_error")
                    if item.get(key) is not None
                }
                for item in raw_files
                if isinstance(item, dict)
                and (item.get("read_error") or not item.get("read_path"))
            ]

        def fits(items: list[dict[str, Any]]) -> bool:
            candidate = {
                "readable_files": items,
                "unreadable_files": unreadable_files,
                "current_turn_uploads_dir": pack.get("current_turn_uploads_dir"),
                "current_turn_file_count": pack.get("current_turn_file_count", 0),
                "selected_file_count": len(raw_files),
            }
            return len(DeepAgentsKernel._to_json(candidate, max_chars=10**9)) <= max_chars

        while readable_files and not fits(readable_files):
            readable_files.pop()
        compact = {
            "readable_files": readable_files,
            "unreadable_files": unreadable_files,
            "current_turn_uploads_dir": pack.get("current_turn_uploads_dir"),
            "current_turn_file_count": pack.get("current_turn_file_count", 0),
            "selected_file_count": len(raw_files),
            "omitted_file_count": max(0, len(raw_files) - len(readable_files)),
        }
        return compact

    @staticmethod
    def _compact_workspace_pack(value: Any, *, max_chars: int) -> dict[str, Any]:
        """Expose the virtual/physical path contract before optional details."""
        pack = value if isinstance(value, dict) else {}
        runtime = pack.get("script_runtime") if isinstance(pack.get("script_runtime"), dict) else {}
        env_contract = runtime.get("env_contract") if isinstance(runtime.get("env_contract"), dict) else {}
        compact = {
            "workspace_root": pack.get("workspace_root"),
            "workspace_ready": pack.get("workspace_ready", True),
            "workspace_errors": pack.get("workspace_errors") or [],
            "virtual_root": pack.get("virtual_root", "/"),
            "inputs_dir": pack.get("inputs_dir", "/inputs"),
            "current_turn_uploads_dir": pack.get("current_turn_uploads_dir"),
            "uploads_dir": pack.get("uploads_dir", "/uploads"),
            "work_dir": pack.get("work_dir", "/work"),
            "scripts_dir": pack.get("scripts_dir", "/scripts"),
            "internal_artifacts_dir": pack.get("internal_artifacts_dir", "/artifacts/internal"),
            "deliverables_dir": pack.get("deliverables_dir", "/artifacts/deliverables"),
            "path_contract": pack.get("path_contract"),
            "script_runtime": {
                "env_contract": env_contract,
                "agent_paths_module": runtime.get("agent_paths_module") or {},
            },
        }
        if len(DeepAgentsKernel._to_json(compact, max_chars=10**9)) <= max_chars:
            return compact
        compact["script_runtime"]["env_contract"] = {
            key: env_contract.get(key)
            for key in (
                "AGENT_WORKSPACE",
                "AGENT_INPUTS_DIR",
                "AGENT_TURN_UPLOADS_DIR",
                "AGENT_UPLOADS_DIR",
                "AGENT_WORK_DIR",
                "AGENT_SCRIPTS_DIR",
            )
            if env_contract.get(key)
        }
        compact["path_contract"] = str(pack.get("path_contract") or "")[:600]
        return compact

    @staticmethod
    def _to_json(value: Any, *, max_chars: int) -> str:
        try:
            text = json.dumps(
                value, ensure_ascii=False, default=str, separators=(",", ":")
            )
        except TypeError:
            text = json.dumps(str(value), ensure_ascii=False)
        if len(text) <= max_chars:
            return text
        return text[: max_chars - 80] + "...<truncated>"


class KernelNextStepMixin:
    """Turn-end UI-guide next-action helpers (P0-3d split)."""

    # 主模型在同一轮回复末尾以单行结构化标记输出下一步建议（可点击追问按钮）。
    # 后端在此行抽取建议并把它从正文剥离，前端用 done.suggested_next_questions 渲染。
    _SUGGESTED_NEXT_RE = re.compile(r"(?im)^[ \t]*NEXT_QUESTIONS:[ \t]*(.+?)[ \t]*$")

    @staticmethod
    def _next_actions(
        successful_tool_results: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        seen: set[str] = set()
        for result in (successful_tool_results or {}).values():
            candidates = (
                result.get("next_actions") if isinstance(result, dict) else None
            )
            if not isinstance(candidates, list):
                continue
            for action in candidates:
                if not isinstance(action, dict):
                    continue
                if str(action.get("type") or "") != "ui_guide":
                    continue
                if action.get("auto_execute") is not True:
                    continue
                key = json.dumps(
                    action, ensure_ascii=False, sort_keys=True, default=str
                )
                if key in seen:
                    continue
                seen.add(key)
                actions.append(action)
                if len(actions) >= 3:
                    return actions
        return actions

    @staticmethod
    def _extract_suggested_next_questions(
        text: str,
        *,
        _marker_re: re.Pattern | None = None,
    ) -> tuple[list[str], str]:
        """从最终回复末尾抽取 `NEXT_QUESTIONS: [...]` 标记行，返回 (建议列表, 去标清洗文本)。

        标记行格式（大小写不敏感、允许行首/行尾空格）：
            NEXT_QUESTIONS: ["问题1", "问题2", "问题3"]

        如果解析成功，从文本移除全部匹配行；解析失败时仍移除标记行但不返回建议。
        """
        pattern = _marker_re or KernelNextStepMixin._SUGGESTED_NEXT_RE
        cleaned = str(text or "")
        questions: list[str] = []
        matches = list(pattern.finditer(cleaned))
        if not matches:
            return questions, cleaned
        cleaned = pattern.sub("", cleaned).strip()
        candidate_text = str(matches[-1].group(1) or "").strip()
        if not candidate_text:
            return questions, cleaned
        try:
            parsed = json.loads(candidate_text)
        except (ValueError, TypeError):
            return questions, cleaned
        if not isinstance(parsed, list):
            return questions, cleaned
        seen: set[str] = set()
        for item in parsed:
            value = str(item or "").strip()
            if not value or value in seen:
                continue
            seen.add(value)
            questions.append(value)
            if len(questions) >= 4:
                break
        return questions, cleaned


class KernelQualityEventMixin:
    """Quality-review event buffering, runtime error synthesis and tool event
    enrichment (P0-3e split).
    """

    def _buffer_quality_model_event(self, raw_event: dict[str, Any]) -> None:
        if isinstance(raw_event, dict):
            self._quality_model_event_buffer.append(raw_event)
            ready = self._quality_model_event_ready
            loop = self._quality_model_event_loop
            if ready is not None and loop is not None and loop.is_running():
                try:
                    loop.call_soon_threadsafe(ready.set)
                except RuntimeError:
                    pass

    def _buffer_quality_evaluation_start(
        self,
        grading_run_id: str,
        iteration: int,
    ) -> None:
        self._buffer_quality_model_event(
            {
                "event": "on_chain_stream",
                "name": "rubric_evaluation",
                "metadata": {"data_gov_agent_role": "quality"},
                "data": {
                    "chunk": {
                        "type": "rubric_evaluation_start",
                        "grading_run_id": grading_run_id,
                        "iteration": iteration,
                    }
                },
            }
        )

    def _buffer_quality_evaluation_end(self, evaluation: dict[str, Any]) -> None:
        self._record_quality_evaluation(evaluation)
        self._buffer_quality_model_event(
            {
                "event": "on_chain_stream",
                "name": "rubric_evaluation",
                "metadata": {"data_gov_agent_role": "quality"},
                "data": {
                    "chunk": {
                        "type": "rubric_evaluation_end",
                        **dict(evaluation),
                    }
                },
            }
        )

    def _quality_review_started_event(
        self, raw_event: Any
    ) -> dict[str, Any] | None:
        payload = _rubric_stream_payload(raw_event)
        if payload is not None and str(payload.get("type") or "") == "rubric_evaluation_start":
            grading_run_id = str(payload.get("grading_run_id") or "").strip()
            try:
                iteration = max(int(payload.get("iteration") or 0), 0)
            except (TypeError, ValueError):
                iteration = 0
        else:
            metadata = (
                raw_event.get("metadata")
                if isinstance(raw_event, dict)
                and isinstance(raw_event.get("metadata"), dict)
                else {}
            )
            is_quality_model_start = (
                isinstance(raw_event, dict)
                and str(raw_event.get("event") or "") == "on_chat_model_start"
                and str(metadata.get("data_gov_agent_role") or "").strip().lower()
                == "quality"
            )
            if not is_quality_model_start:
                return None
            canonical_grading_run_id = str(
                metadata.get("data_gov_grading_run_id") or ""
            ).strip()
            if not canonical_grading_run_id and self._quality_activity_notified_keys:
                return None
            grading_run_id = canonical_grading_run_id or str(
                raw_event.get("run_id") or "quality-model"
            ).strip()
            try:
                iteration = max(
                    int(metadata.get("data_gov_quality_iteration") or 0),
                    0,
                )
            except (TypeError, ValueError):
                iteration = 0
        key = (grading_run_id, iteration)
        if key in self._quality_activity_notified_keys:
            return None
        self._quality_activity_notified_keys.add(key)
        summary = "质检 Agent 已开始检查本轮结果"
        return {
            "event_type": "quality_agent_activity_changed",
            "status": "running",
            "grading_run_id": grading_run_id,
            "iteration": iteration,
            "summary": summary,
            "display": {
                "title": "质检 Agent 正在检查",
                "summary": summary,
                "block_kind": "state",
                "presentation_kind": "validation",
            },
        }

    async def _flush_quality_model_event_buffer(self) -> None:
        while self._quality_model_event_buffer:
            raw_event = self._quality_model_event_buffer.pop(0)
            await self._deliver_raw_event(raw_event)

    def _discard_provisional_quality_review(self) -> None:
        """Reset final-gate evidence for an output superseded by recovery.

        Raw child-transcript events are already durable execution history and are
        intentionally not retracted here.
        """

        self._quality_evaluation_status = None
        self._quality_evaluation_explanation = ""
        self._quality_evaluations = []
        self._quality_observed_raw_keys = set()
        self._quality_activity_notified_keys = set()
        self._quality_published_keys = set()
        self._quality_model_event_buffer = []
        self._quality_activity_event_queue = []

    async def _publish_authoritative_quality_review(
        self,
        ctx: HarnessSessionContext,
    ) -> AsyncIterator[dict[str, Any]]:
        """Publish exactly one final review after completion recovery and audit."""

        for activity in self._drain_quality_activity_events():
            yield activity
        if not self._quality_evaluations:
            skipped = self._quality_review_skipped_event(
                ctx,
                reason="quality_result_not_observed",
            )
            if skipped is not None:
                yield skipped
            return
        async for event in self._flush_quality_evaluation_events(ctx):
            for activity in self._drain_quality_activity_events():
                yield activity
            yield event
        for activity in self._drain_quality_activity_events():
            yield activity

    @staticmethod
    def _is_quality_raw_event(raw_event: dict[str, Any]) -> bool:
        if _rubric_stream_payload(raw_event) is not None:
            return True
        metadata = (
            raw_event.get("metadata")
            if isinstance(raw_event.get("metadata"), dict)
            else {}
        )
        role = str(metadata.get("data_gov_agent_role") or "").strip().lower()
        agent_name = str(metadata.get("lc_agent_name") or "").strip().lower()
        checkpoint_ns = str(
            metadata.get("langgraph_checkpoint_ns") or ""
        ).strip().lower()
        event_name = str(raw_event.get("name") or "").strip().lower()
        return bool(
            role == "quality"
            or agent_name in {"rubric_grader", "quality_agent"}
            or event_name in {"rubric_grader", "quality_agent"}
            or "rubricmiddleware.after_agent" in checkpoint_ns
            or "resilientrubricmiddleware.after_agent" in checkpoint_ns
        )

    def _drain_quality_activity_events(self) -> Iterator[dict[str, Any]]:
        while self._quality_activity_event_queue:
            yield self._quality_activity_event_queue.pop(0)

    def _observe_quality_event(self, raw_event: dict[str, Any]) -> None:
        payload = _rubric_stream_payload(raw_event)
        if payload is None:
            return
        if str(payload.get("type") or "") == "rubric_evaluation_end":
            self._quality_observed_raw_keys.add(self._quality_evaluation_key(payload))
            self._record_quality_evaluation(payload)

    @staticmethod
    def _quality_evaluation_key(evaluation: dict[str, Any]) -> tuple[str, int, str]:
        grading_run_id = str(evaluation.get("grading_run_id") or "").strip()
        try:
            iteration = max(int(evaluation.get("iteration") or 0), 0)
        except (TypeError, ValueError):
            iteration = 0
        result = str(evaluation.get("result") or "grader_error").strip().lower()
        return grading_run_id, iteration, result

    def _record_quality_evaluation(self, evaluation: dict[str, Any]) -> None:
        result = str(evaluation.get("result") or "grader_error").strip().lower()
        try:
            iteration = max(int(evaluation.get("iteration") or 0), 0)
        except (TypeError, ValueError):
            iteration = 0
        if (
            result == "needs_revision"
            and iteration + 1 >= self._active_quality_max_iterations
        ):
            result = "max_iterations_reached"
        self._quality_evaluation_status = result
        self._quality_evaluation_explanation = str(
            evaluation.get("explanation") or ""
        ).strip()
        normalized = dict(evaluation)
        normalized["result"] = result
        normalized["iteration"] = iteration
        normalized.setdefault(
            "grading_run_id",
            f"grading_{self.name or 'harness'}_{iteration}",
        )
        key = self._quality_evaluation_key(normalized)
        if not any(
            self._quality_evaluation_key(item) == key
            for item in self._quality_evaluations
        ):
            self._quality_evaluations.append(normalized)

    def _record_invalid_tool_call_failures(
        self,
        issues: list[dict[str, Any]],
    ) -> None:
        for issue in issues:
            if not isinstance(issue, Mapping):
                continue
            try:
                attempts = max(int(issue.get("attempts") or 1), 1)
            except (TypeError, ValueError):
                attempts = 1
            normalized = {
                "tool_name": str(issue.get("tool_name") or "(unknown)"),
                "tool_call_id": str(issue.get("tool_call_id") or ""),
                "reason": str(issue.get("reason") or "invalid_json"),
                "summary": str(issue.get("summary") or "工具参数无效"),
                "attempts": attempts,
            }
            self._invalid_tool_call_failures.append(normalized)
        if len(self._invalid_tool_call_failures) > 50:
            self._invalid_tool_call_failures = self._invalid_tool_call_failures[-50:]

    async def _flush_quality_evaluation_events(
        self, ctx: HarnessSessionContext
    ) -> AsyncIterator[dict[str, Any]]:
        authoritative = self._quality_evaluations[-1:]
        for evaluation in authoritative:
            key = self._quality_evaluation_key(evaluation)
            if key in self._quality_published_keys:
                continue
            if key not in self._quality_observed_raw_keys:
                grading_run_id, iteration, _result = key
                start_payload = {
                    "type": "rubric_evaluation_start",
                    "grading_run_id": grading_run_id,
                    "iteration": iteration,
                }
                end_payload = {
                    "type": "rubric_evaluation_end",
                    **evaluation,
                }
                await self._deliver_raw_event(
                    {
                        "event": "on_chain_stream",
                        "data": {"chunk": start_payload},
                    }
                )
                await self._deliver_raw_event(
                    {
                        "event": "on_chain_stream",
                        "data": {"chunk": end_payload},
                    }
                )
            self._quality_published_keys.add(key)
            result = str(evaluation.get("result") or "grader_error").strip().lower()
            passed = result == "satisfied"
            safe_summary = "本轮输出已通过质检" if passed else "本轮输出需要继续处理"
            yield {
                "event_type": "quality_review_evaluated",
                "agent_role": "quality",
                "passed": passed,
                "quality_status": result,
                "iteration": int(evaluation.get("iteration") or 0),
                "summary": safe_summary,
                "display": {
                    "title": "质检完成" if passed else "质检提醒",
                    "summary": safe_summary,
                    "block_kind": "state",
                    "presentation_kind": "validation",
                    "agent_role": "quality",
                },
            }

    @staticmethod
    def _tool_failure_tool_key(event: dict[str, Any]) -> str:
        tool_key = str(event.get("tool_key") or event.get("tool_name") or "").strip()
        if tool_key != "invoke_tool":
            return tool_key
        payload = event.get("result_payload") if isinstance(event.get("result_payload"), dict) else {}
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        for frame in (event, event.get("display"), data, data.get("display"), payload,
                      payload.get("data"), payload.get("display"), event.get("args")):
            if isinstance(frame, dict):
                inner = str(frame.get("invoked_tool_key") or "").strip()
                if frame is event.get("args"):
                    inner = inner or str(frame.get("tool_key") or "").strip()
                if inner and inner != "invoke_tool":
                    return inner
        return tool_key

    @staticmethod
    def _tool_validation_failure_fingerprint(
        event: dict[str, Any]
    ) -> tuple[str, str] | None:
        event_type = str(event.get("event_type") or "")
        if event_type not in {"tool_call_failed", "tool_call_finished"}:
            return None
        tool_key = DeepAgentsKernel._tool_failure_tool_key(event)
        if not tool_key:
            return None
        result_payload = (
            event.get("result_payload")
            if isinstance(event.get("result_payload"), dict)
            else event.get("data") if isinstance(event.get("data"), dict) else {}
        )
        result_error = (
            result_payload.get("error")
            if isinstance(result_payload.get("error"), dict)
            else {}
        )
        failed = bool(
            event_type == "tool_call_failed"
            or event.get("success") is False
            or result_payload.get("success") is False
            or str(event.get("status") or result_payload.get("status") or "").lower()
            in {"failed", "error", "invalid", "blocked"}
        )
        if not failed:
            return None
        error = event.get("error") if isinstance(event.get("error"), dict) else {}
        # Inspect only known result wrappers, never the whole business result.
        # invoke_tool commonly wraps a specific business code in tool_error.
        frames = [error, result_payload, event.get("data")]
        seen: set[int] = set()
        payloads: list[dict[str, Any]] = []
        for frame in frames:
            if not isinstance(frame, dict) or id(frame) in seen:
                continue
            seen.add(id(frame))
            payloads.append(frame)
            if len(payloads) >= 16:
                break
            frames.extend(frame.get(key) for key in ("data", "detail", "error"))
        generic_codes = {"tool_error", "tool_failed", "business_failure", "failed", "error", "blocked", "validation_failed"}
        for frame in payloads:
            code = str(frame.get("error_code") or frame.get("code") or "").strip().lower()
            if code and code not in generic_codes:
                return tool_key, "validation_error" if code == "tool_validation_error" else code[:160]
        issue_codes: set[str] = set()
        for frame in payloads:
            validation = frame.get("validation")
            if isinstance(validation, dict):
                for issue in validation.get("issues") or []:
                    if isinstance(issue, dict) and str(issue.get("severity") or "error").lower() in {"error", "fatal"}:
                        code = str(issue.get("code") or "").strip().lower()
                        if code:
                            issue_codes.add(code)
        if issue_codes:
            codes = ",".join(sorted(issue_codes))
            if len(codes) > 160:
                import hashlib
                codes = codes[:140] + ":" + hashlib.sha256(codes.encode()).hexdigest()[:16]
            return tool_key, codes
        text = " ".join(
            str(value or "")
            for value in (
                error.get("code"),
                error.get("message"),
                error.get("technical_message"),
                result_error.get("code"),
                result_error.get("message"),
                result_payload.get("error_code"),
                result_payload.get("failure_stage"),
                event.get("summary"),
                result_payload.get("summary"),
            )
        ).lower()
        if any(
            marker in text
            for marker in (
                "tool_validation_error",
                "validation error",
                "field required",
                "input should be",
            )
        ):
            return tool_key, "validation_error"
        failure_message = error.get("technical_message") or error.get("message")
        if not failure_message:
            failure_message = next((frame.get("error") for frame in reversed(payloads)
                                    if isinstance(frame.get("error"), str) and frame["error"]), None)
        if not failure_message:
            failure_message = event.get("summary") or result_payload.get("summary")
        if failure_message:
            import hashlib
            normalized_message = " ".join(str(failure_message).split())
            return tool_key, "message:" + hashlib.sha256(normalized_message.encode()).hexdigest()[:16]
        code = str(
            error.get("code")
            or result_error.get("code")
            or result_payload.get("error_code")
            or result_payload.get("failure_stage")
            or result_payload.get("status")
            or event.get("status")
            or "business_failure"
        ).strip().lower()
        return tool_key, code[:160]

    @staticmethod
    def _should_reset_tool_validation_failure_loop(event: dict[str, Any]) -> bool:
        event_type = str(event.get("event_type") or "")
        if event_type != "tool_call_finished":
            return False
        result_payload = (
            event.get("result_payload")
            if isinstance(event.get("result_payload"), dict)
            else event.get("data") if isinstance(event.get("data"), dict) else {}
        )
        return bool(
            event.get("success") is not False
            and result_payload.get("success") is not False
            and str(event.get("status") or result_payload.get("status") or "").lower()
            not in {"failed", "error", "invalid", "blocked", "validation_failed"}
        )

    @staticmethod
    def _reset_tool_failure_counts_after_success(
        event: dict[str, Any],
        failure_counts: dict[tuple[str, str], int],
    ) -> None:
        if not DeepAgentsKernel._should_reset_tool_validation_failure_loop(event):
            return
        tool_key = DeepAgentsKernel._tool_failure_tool_key(event)
        if not tool_key:
            return
        for key in [key for key in failure_counts if key[0] == tool_key]:
            failure_counts.pop(key, None)

    @staticmethod
    def _repeated_tool_validation_failure_event(
        *, tool_key: str, count: int
    ) -> dict[str, Any]:
        return DeepAgentsKernel._repeated_tool_failure_event(
            tool_key=tool_key,
            failure_kind="validation_error",
            count=count,
        )

    @staticmethod
    def _repeated_tool_failure_event(
        *, tool_key: str, failure_kind: str, count: int
    ) -> dict[str, Any]:
        is_validation = failure_kind == "validation_error"
        summary = (
            f"工具 {tool_key} 的参数连续 {count} 次不符合要求，请核对错误与工具契约后继续。"
            if is_validation
            else f"工具 {tool_key} 在本轮出现 {count} 次相同业务失败，请核对错误、参数和业务事实后继续。"
        )
        return {
            "event_type": "tool_retry_exhausted",
            "status": "running",
            "summary": summary,
            "recovery": {
                "code": "tool_retry_exhausted",
                "tool_key": tool_key,
                "failure_kind": failure_kind,
                "count": count,
                "next_action": "switch_tool_or_request_evidence",
            },
            "display": {
                "title": "重复失败提示",
                "summary": summary,
                "block_kind": "state",
                "presentation_kind": "validation",
            },
        }

    @staticmethod
    def _runtime_error_event(
        exc: Exception, ctx: HarnessSessionContext
    ) -> dict[str, Any]:
        name = type(exc).__name__
        message = str(exc)
        model_request_id = str(getattr(exc, "model_request_id", "") or "").strip()
        if model_request_id:
            diagnostic_id = str(
                getattr(exc, "model_request_diagnostic_id", "") or ""
            ).strip()
            reason_code = str(
                getattr(exc, "model_request_reason_code", "unknown_model_error")
                or "unknown_model_error"
            )
            reason_summary = str(
                getattr(exc, "model_request_reason_summary", "模型请求未能完成")
                or "模型请求未能完成"
            )
            reason_status_code = getattr(exc, "model_request_status_code", None)
            reason_provider_message = str(
                getattr(exc, "model_request_provider_message", "") or ""
            ).strip()
            retryable = reason_code in {
                "connection_failed",
                "first_response_timeout",
                "rate_limited",
                "service_overloaded",
            }
            return {
                "event_type": "error",
                "status": "failed",
                "summary": reason_summary,
                "model_request_id": model_request_id,
                "diagnostic_id": diagnostic_id,
                "error": {
                    "code": reason_code,
                    "message": reason_summary,
                    "retryable": retryable,
                    "status_code": reason_status_code,
                    "provider_message": reason_provider_message,
                },
                "display": {
                    "hidden": True,
                    "title": "模型请求失败",
                    "summary": reason_summary,
                    "block_kind": "error",
                    "presentation_kind": "model_request",
                },
            }
        if isinstance(exc, ContextBudgetExceededError):
            report = exc.report.to_dict()
            summary = DeepAgentsKernel._context_overflow_error_summary(exc, report)
            return {
                "event_type": "error",
                "status": "failed",
                "summary": summary,
                "context_budget": report,
                "error": {
                    "code": "context_budget_exceeded",
                    "message": summary,
                    "technical_message": message,
                    "retryable": False,
                    "context_budget": report,
                    "provider_message": str(
                        getattr(exc, "provider_message", "") or ""
                    ).strip(),
                },
                "display": {
                    "title": "上下文超过模型上限",
                    "summary": summary,
                    "block_kind": "error",
                    "presentation_kind": "validation",
                },
            }
        if name == "GraphRecursionError" or "recursion limit" in message.lower():
            summary = (
                "Harness 执行图长时间未能正常收敛，已由框架技术保护终止。"
                "请检查是否存在持续重复的模型或工具调用。"
            )
            return {
                "event_type": "error",
                "status": "failed",
                "summary": summary,
                "error": {
                    "code": "harness_graph_not_converged",
                    "message": summary,
                    "technical_message": message,
                },
                "display": {
                    "title": "执行图未正常收敛",
                    "summary": summary,
                    "block_kind": "error",
                    "presentation_kind": "validation",
                },
            }
        interrupted = DeepAgentsKernel._interrupted_model_stream_summary(message)
        if interrupted:
            return {
                "event_type": "error",
                "status": "failed",
                "summary": interrupted,
                "error": {
                    "code": "model_stream_interrupted",
                    "message": interrupted,
                    "technical_message": message,
                    "retryable": True,
                },
                "display": {
                    "title": "模型连接中断",
                    "summary": interrupted,
                    "block_kind": "error",
                    "presentation_kind": "validation",
                },
            }
        transient = DeepAgentsKernel._transient_model_error_summary(message)
        if transient:
            return {
                "event_type": "error",
                "status": "failed",
                "summary": transient,
                "error": {
                    "code": "model_service_unavailable",
                    "message": transient,
                    "technical_message": message,
                    "retryable": True,
                },
                "display": {
                    "title": "模型服务繁忙",
                    "summary": transient,
                    "block_kind": "error",
                    "presentation_kind": "validation",
                },
            }
        summary = f"Harness Agent 执行失败：{message or name}"
        return {
            "event_type": "error",
            "status": "failed",
            "summary": summary,
            "error": {
                "code": "harness_runtime_error",
                "message": summary,
                "technical_message": message,
            },
            "display": {
                "title": "执行失败",
                "summary": summary,
                "block_kind": "error",
                "presentation_kind": "validation",
            },
        }

    @staticmethod
    def _context_overflow_error_summary(
        exc: Exception, report: dict[str, Any]
    ) -> str:
        """上下文超限的收尾文案：说清事实 + 给出可操作的一步。

        provider 拒绝（自动压缩后仍超）与平台预检拦截走同一条文案，区别只在
        有没有 provider 实测数字；两者都必须告诉用户「去哪儿改」——绝大多数现场
        是系统设置里的上下文窗口配得比模型真实窗口大（用户 2026-09-29 反馈）。
        """

        failing = int(getattr(exc, "failing_input_tokens", 0) or 0) or int(
            report.get("estimated_input_tokens") or 0
        )
        observed = int(getattr(exc, "observed_window_tokens", 0) or 0)
        configured = int(getattr(exc, "configured_window_tokens", 0) or 0) or int(
            report.get("context_window_tokens") or 0
        )
        facts: list[str] = []
        if failing:
            facts.append(f"本轮请求约 {failing} tokens")
        if observed:
            facts.append(f"模型实测上限约 {observed} tokens")
        summary = (
            f"本轮上下文超过模型可接受长度（{'，'.join(facts)}）。"
            if facts
            else "本轮上下文超过模型可接受长度。"
        )
        summary += "系统已自动压缩并重试一次，仍然超出。"
        if observed and configured and observed < configured:
            summary += (
                f"注意：系统设置里的上下文窗口是 {configured}，明显大于模型实际上限，"
                "请到「系统设置 → 大模型配置」把窗口改成模型真实大小。"
            )
        else:
            summary += "请缩小本轮处理范围，或分多轮继续，或在「系统设置 → 大模型配置」核对上下文窗口。"
        return summary

    @staticmethod
    def _transient_model_error_summary(message: str) -> str:
        normalized = str(message or "").lower()
        if any(
            marker in normalized
            for marker in (
                "serviceunavailable",
                "too many requests",
                "throttl",
                "capacity limits",
                "internalerror.algo",
                "<503>",
            )
        ):
            return "模型服务暂时繁忙或被限流，本轮没有完成执行。当前上下文已保存，请稍后重试。"
        return ""

    @staticmethod
    def _interrupted_model_stream_summary(message: str) -> str:
        normalized = str(message or "").lower()
        if any(
            marker in normalized
            for marker in (
                "incomplete chunked read",
                "peer closed connection",
                "server disconnected without sending a response",
                "connection reset by peer",
                "remoteprotocolerror",
            )
        ):
            return (
                "模型流式连接在响应完成前中断，本轮没有完整执行。"
                "已完成的上下文和工具结果已保存，请重新执行本轮。"
            )
        return ""

    @staticmethod
    def _is_terminal_runtime_error(event: dict[str, Any]) -> bool:
        if str(event.get("event_type") or "") != "error":
            return False
        if str(event.get("status") or "").lower() != "failed":
            return False
        if str(event.get("model_request_id") or "").strip():
            return True
        error = event.get("error") if isinstance(event.get("error"), dict) else {}
        code = str(error.get("code") or "").strip()
        return code in {
            "model_service_unavailable",
            "model_stream_interrupted",
            "harness_runtime_error",
            "harness_graph_not_converged",
        }

    @staticmethod
    def _enrich_tool_event(
        ctx: HarnessSessionContext, event: dict[str, Any]
    ) -> dict[str, Any]:
        if not str(event.get("event_type") or "").startswith("tool_call_"):
            return event
        tool_key = str(event.get("tool_key") or event.get("tool_name") or "").strip()
        if not tool_key:
            return event
        definitions = (
            ctx.tool_pack.get("definitions") if isinstance(ctx.tool_pack, dict) else {}
        )
        definition = (
            definitions.get(tool_key) if isinstance(definitions, dict) else None
        )
        if not isinstance(definition, dict):
            return event
        enriched = dict(event)
        display = dict(enriched.get("display") or {})
        display_title = display.get("title")
        if not display_title or display_title in {"执行工具", tool_key}:
            title = definition.get("display_name") or definition.get("name")
            if title:
                display["title"] = str(title)
        if definition.get("tool_layer") and display.get("presentation_kind") in {
            None,
            "",
            "external",
        }:
            display["presentation_kind"] = str(definition["tool_layer"])
        if definition.get("capability_domain") and display.get("capability_domain") in {
            None,
            "",
            "平台工具",
        }:
            display["capability_domain"] = str(definition["capability_domain"])
        if definition.get("module") and display.get("business_domain") in {
            None,
            "",
            "通用数据治理",
        }:
            display["business_domain"] = str(definition["module"])
        if display:
            display.setdefault("block_kind", "tool")
            enriched["display"] = display
        metadata = dict(enriched.get("metadata") or {})
        if "display_name" not in metadata:
            display_name = definition.get("display_name") or definition.get("name")
            if display_name:
                metadata["display_name"] = str(display_name)
        for key in (
            "tool_key",
            "category",
            "toolset",
            "module",
            "stage",
            "tool_layer",
            "capability_domain",
            "operation_type",
            "availability_scope",
            "suspends_run",
            "may_interrupt",
            "safety",
            "mutates_business_state",
            "business_refresh_events",
            "artifact_types",
        ):
            if key in definition and key not in metadata:
                value = definition[key]
                metadata[key] = list(value) if isinstance(value, list) else value
        if metadata:
            enriched["metadata"] = metadata
        return enriched


class KernelMiddlewareAssemblyMixin:
    """Middleware/rubric/quality-model assembly helpers (P0-3f split)."""

    def _middleware(
        self,
        ctx: HarnessSessionContext,
        *,
        model: Any = None,
    ) -> tuple[Any, ...]:
        middleware: list[Any] = []
        rubric_middleware: Any | None = None

        def configure_dynamic_quality_contract(
            _skill_key: str,
            _activation: dict[str, Any],
        ) -> None:
            if rubric_middleware is not None:
                self._configure_dynamic_quality_middleware(rubric_middleware, ctx)

        if not self._uses_profile_message_guard():
            middleware.extend(
                (
                    LegacyReasoningStateCleanupMiddleware(),
                    OpenAICompatibleToolMessageMiddleware(),
                )
            )
        middleware.append(LineAddressableToolResultMiddleware())
        middleware.append(RepeatedReadGuardMiddleware())
        skill_tool_exposure = self._skill_tool_exposure_middleware(
            ctx,
            on_skill_contract_activated=configure_dynamic_quality_contract,
        )
        if skill_tool_exposure is not None:
            middleware.append(skill_tool_exposure)
        builtin_tool_scope = self._builtin_tool_scope_middleware(ctx)
        if builtin_tool_scope is not None:
            middleware.append(builtin_tool_scope)
        # deepagents 0.7.13 起 TodoListMiddleware 不再在 create_deep_agent 默认栈，
        # 只存在于 harness profile 的 _openai_codex 变体；这里显式挂载以恢复
        # write_todos 工具（SuspendPlanMiddleware 依赖它做可恢复计划门禁）。
        if TodoListMiddleware is not None:
            middleware.append(TodoListMiddleware())
        middleware.append(SuspendPlanMiddleware())
        middleware.append(
            InvalidToolCallRecoveryMiddleware(
                on_unresolved=self._record_invalid_tool_call_failures,
            )
        )
        summarization_middleware = self._provider_summarization_middleware(
            ctx,
            model=model,
        )
        if summarization_middleware is not None:
            middleware.append(summarization_middleware)
        summarization_tool_middleware = self._summarization_tool_middleware(
            summarization_middleware,
        )
        if summarization_tool_middleware is not None:
            middleware.append(summarization_tool_middleware)
        rubric_middleware = self._rubric_middleware(ctx)
        if rubric_middleware is not None:
            middleware.append(rubric_middleware)
        middleware.append(self._context_budget_middleware(ctx, agent_role="primary"))
        return tuple(middleware)

    @staticmethod
    def _builtin_tool_scope_middleware(ctx: HarnessSessionContext) -> Any:
        # 原生文件/工作区工具是运行时能力，默认全量可见（见
        # _DEEPAGENTS_DISCOVERY_TOOLS 的注释），不再按 Skill 声明渐进解锁。
        return RuntimeBuiltinToolScopeMiddleware(
            allowed_tool_names=list(_DEEPAGENTS_DISCOVERY_TOOLS),
        )

    def _skill_tool_exposure_middleware(
        self,
        ctx: HarnessSessionContext,
        *,
        on_skill_contract_activated: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> Any:
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        tool_pack = ctx.tool_pack if isinstance(ctx.tool_pack, dict) else {}
        contracts = skill_pack.get("skill_contracts")
        contracts = contracts if isinstance(contracts, dict) else {}
        # Interrupting tools cannot use invoke_tool: LangGraph must receive
        # their interrupt in the native tool frame. Keep the already-authorized
        # native tools visible even when portable Skills declare no tool keys.
        # registered_tool_keys has already intersected user/agent/intent scopes;
        # the gateway still enforces ownership and write authorization at call time.
        definitions = tool_pack.get("definitions") or {}
        native_interaction_keys = [
            str(key).strip()
            for key in (tool_pack.get("registered_tool_keys") or [])
            if isinstance(definitions.get(key), dict)
            and (definitions[key].get("suspends_run") is True or definitions[key].get("may_interrupt") is True)
        ]
        if skill_pack.get("agent_self_routing") is not True and not contracts:
            # 未解析到 Skill（无契约）时不再暴露全池：收敛为全局只读工具，
            # 写工具与 Skill 作用域工具不再一次性注入。模型通过
            # list_available_tools / invoke_tool 按需发现并调用只读工具。
            global_keys = [
                str(key).strip()
                for key in (tool_pack.get("globally_available_tool_keys") or [])
                if str(key).strip()
            ]
            return SkillToolExposureMiddleware(
                initial_tool_names=[*global_keys, *native_interaction_keys],
                tool_names=[
                    str(key).strip()
                    for key in (tool_pack.get("registered_tool_keys") or [])
                    if str(key).strip()
                ],
                skill_tool_names={},
                turn_id=str(getattr(ctx, "turn_id", None) or ""),
            )
        initial = [
            str(name).strip()
            for name in (tool_pack.get("initial_tool_keys") or [])
            if str(name).strip()
        ]
        initial = list(dict.fromkeys([*initial, *native_interaction_keys]))
        registered = [
            str(name).strip()
            for name in (tool_pack.get("registered_tool_keys") or [])
            if str(name).strip()
        ]
        contract_tool_names: dict[str, list[str]] = {}
        contract_write_tool_names: dict[str, list[str]] = {}
        contract_utility_tool_names: dict[str, list[str]] = {}
        contract_dependencies: dict[str, list[str]] = {}
        skill_activation_modes: dict[str, str] = {}
        for skill_key, contract in contracts.items():
            if not isinstance(contract, dict):
                continue
            policy = contract.get("tool_policy")
            policy = policy if isinstance(policy, dict) else {}
            names: list[str] = []
            for values in policy.values():
                if not isinstance(values, list):
                    continue
                for value in values:
                    name = str(value or "").strip()
                    if name and name not in names:
                        names.append(name)
            contract_tool_names[str(skill_key)] = names
            write_names: list[str] = []
            for layer in ("draft", "commit"):
                values = policy.get(layer)
                if not isinstance(values, list):
                    continue
                for value in values:
                    name = str(value or "").strip()
                    if name and name not in write_names:
                        write_names.append(name)
            contract_write_tool_names[str(skill_key)] = write_names
            contract_utility_tool_names[str(skill_key)] = [
                str(value).strip()
                for value in (policy.get("utility") or [])
                if str(value or "").strip()
            ]
            contract_dependencies[str(skill_key)] = [
                str(value).strip()
                for value in (contract.get("dependencies") or [])
                if str(value).strip()
            ]
            platform_support = contract.get("platform_support")
            platform_support = (
                platform_support if isinstance(platform_support, dict) else {}
            )
            activation_mode = str(
                platform_support.get("activation_mode") or ""
            ).strip()
            if activation_mode:
                skill_activation_modes[str(skill_key)] = activation_mode
        return SkillToolExposureMiddleware(
            initial_tool_names=initial,
            tool_names=registered,
            skill_tool_names={},
            skill_contract_tool_names=contract_tool_names,
            skill_contract_write_tool_names=contract_write_tool_names,
            skill_contract_utility_tool_names=contract_utility_tool_names,
            skill_contract_dependencies=contract_dependencies,
            skill_activation_modes=skill_activation_modes,
            preferred_skill_keys=[
                str(skill_key).strip()
                for skill_key in (skill_pack.get("routing_preference_keys") or [])
                if str(skill_key or "").strip()
            ]
            + [
                str(candidate.get("skill_key") or "").strip()
                for candidate in (skill_pack.get("guidance_candidates") or [])
                if isinstance(candidate, dict)
                and "llm_rerank:selected"
                in {
                    str(reason or "").strip()
                    for reason in (candidate.get("matched_reasons") or [])
                }
                and str(candidate.get("skill_key") or "").strip()
            ],
            guidance_skill_keys=[
                str(candidate.get("skill_key") or "").strip()
                for candidate in (skill_pack.get("guidance_candidates") or [])
                if isinstance(candidate, dict)
                and str(candidate.get("skill_key") or "").strip()
            ],
            initial_active_skill_keys=list(
                skill_pack.get("active_skill_keys") or []
            ),
            initial_primary_skill_key=str(
                skill_pack.get("primary_skill_key")
                or next(
                    iter(skill_pack.get("routing_preference_keys") or []),
                    "",
                )
                or ""
            ),
            primary_contract_locked=(
                bool(skill_pack.get("primary_skill_key"))
                and is_datasource_ingestion_task(
                    action=getattr(getattr(ctx, "entry", None), "action", None),
                    structured_input=getattr(
                        getattr(ctx, "entry", None), "structured_input", None
                    ),
                )
            ),
            turn_id=str(getattr(ctx, "turn_id", None) or ""),
            on_skill_loaded=lambda skill_key: self._activate_skill_contract(
                ctx,
                skill_key,
            ),
            on_supporting_skill_loaded=lambda skill_key: self._activate_skill_contract(
                ctx,
                skill_key,
                replace_primary=False,
            ),
            on_skill_contract_activated=on_skill_contract_activated,
        )

    def _configure_dynamic_quality_middleware(
        self,
        middleware: Any,
        ctx: HarnessSessionContext,
    ) -> None:
        """Apply the active Skill's immutable quality contract before grading."""

        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        runtime_policy = skill_pack.get("runtime_quality_policy")
        runtime_policy = runtime_policy if isinstance(runtime_policy, dict) else {}
        activation = runtime_policy.get("activation")
        activation = activation if isinstance(activation, dict) else {}
        triggered = activation.get("triggered") is True
        self._quality_evaluation_status = None
        self._quality_evaluation_explanation = ""
        self._discard_provisional_quality_review()
        quality_tools = self._quality_tools(ctx) if triggered else []
        readback = runtime_policy.get("readback")
        readback = readback if isinstance(readback, dict) else {}
        declared_required_readback_tools = [
            str(name).strip()
            for name in (readback.get("required_tool_keys") or [])
            if str(name or "").strip()
        ]
        if declared_required_readback_tools:
            # Keep unavailable required names in the contract so the readback
            # middleware fails closed instead of silently weakening review.
            required_readback_tool_names = list(
                dict.fromkeys(declared_required_readback_tools)
            )
        else:
            allowed_readback_tools = {
                str(name).strip()
                for name in (readback.get("tool_keys") or [])
                if str(name or "").strip()
            }
            required_readback_tool_names = [
                str(getattr(tool, "name", "") or "")
                for tool in quality_tools
                if str(getattr(tool, "name", "") or "")
                in allowed_readback_tools
            ]
        required_readback_tool_args = {
            str(name).strip(): dict(arguments)
            for name, arguments in (readback.get("required_tool_args") or {}).items()
            if str(name or "").strip() in required_readback_tool_names
            and isinstance(arguments, Mapping)
        }
        required_criteria = [
            dict(item)
            for item in (runtime_policy.get("criteria") or [])
            if isinstance(item, Mapping)
            and str(item.get("id") or "").strip()
            and str(item.get("statement") or "").strip()
        ]
        if not triggered:
            required_criteria = []
            required_readback_tool_names = []
            required_readback_tool_args = {}
        try:
            max_iterations = int(
                runtime_policy.get("max_iterations")
                or QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
            )
        except (TypeError, ValueError):
            max_iterations = QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
        self._active_quality_max_iterations = max(
            1,
            min(max_iterations, QUALITY_REVIEW_MAX_ITERATIONS),
        )
        configure = getattr(middleware, "configure_runtime_contract", None)
        if callable(configure):
            configure_kwargs: dict[str, Any] = {
                "tools": quality_tools,
                "required_criteria": required_criteria,
                "required_readback_tool_names": required_readback_tool_names,
                "max_iterations": self._active_quality_max_iterations,
                "report_only": DeepAgentsKernel._mutation_denied_by_user(ctx),
                "quality_turn_id": str(ctx.turn_id or ""),
            }
            if required_readback_tool_args:
                configure_kwargs["required_readback_tool_args"] = (
                    required_readback_tool_args
                )
            if triggered and (
                readback.get("require_all") is True
                or declared_required_readback_tools
            ):
                configure_kwargs["require_all_readback_tools"] = True
            configure(**configure_kwargs)
            return
        if getattr(middleware, "_grader", None) is not None:
            middleware._grader = None
        middleware._tools = list(quality_tools)
        middleware.required_criteria = required_criteria
        middleware.max_iterations = self._active_quality_max_iterations

    @staticmethod
    def _activate_skill_contract(
        ctx: HarnessSessionContext,
        loaded_skill_key: str,
        *,
        replace_primary: bool = True,
    ) -> dict[str, Any]:
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        contracts = skill_pack.get("skill_contracts")
        if not isinstance(contracts, dict):
            return {}
        normalized = str(loaded_skill_key or "").strip().lower().replace("_", "-")
        loaded_contract = contracts.get(normalized)
        if not isinstance(loaded_contract, dict):
            return {}
        loaded_key = str(
            loaded_contract.get("skill_key") or loaded_skill_key
        ).strip()
        if not loaded_key:
            return {}
        current_primary_key = str(skill_pack.get("primary_skill_key") or "").strip()
        routing_preferences = [
            str(value or "").strip()
            for value in (skill_pack.get("routing_preference_keys") or [])
            if str(value or "").strip()
        ]
        primary_key = (
            loaded_key
            if replace_primary or not current_primary_key
            else current_primary_key
        )
        if not replace_primary and not current_primary_key:
            primary_key = next(
                (
                    value
                    for value in routing_preferences
                    if isinstance(contracts.get(value.lower().replace("_", "-")), dict)
                ),
                loaded_key,
            )
        primary_normalized = primary_key.lower().replace("_", "-")
        primary_contract = contracts.get(primary_normalized)
        if not isinstance(primary_contract, dict):
            return {}
        active: list[str] = []
        active_normalized: set[str] = set()
        for value in [
            *(skill_pack.get("active_skill_keys") or []),
            # Composite entry actions declare supporting Skills before the
            # model reads their files. Preserve those declarations when a
            # later Skill becomes primary; otherwise its tools and contracts
            # disappear from the live turn.
            *(skill_pack.get("active_supporting_skill_keys") or []),
            primary_key,
            loaded_key,
        ]:
            value_text = str(value or "").strip()
            normalized_value = value_text.lower().replace("_", "-")
            if not value_text or normalized_value in active_normalized:
                continue
            active_normalized.add(normalized_value)
            active.append(value_text)

        # Supporting Skills extend the available capabilities without
        # redefining the primary task's output or quality contract.
        skill_pack["active_skill_keys"] = active
        skill_pack["primary_skill_key"] = primary_key
        active_supporting = [
            key
            for key in active
            if key.lower().replace("_", "-") != primary_normalized
        ]
        skill_pack["active_supporting_skill_keys"] = active_supporting

        field_defaults: dict[str, Any] = {
            "tool_policy": {},
            "output_contract": {},
            "response_format": {},
            "rubric": "",
            "rubric_criteria": [],
            "rubric_max_iterations": None,
            "quality_policy": {},
            "business_refresh_events": [],
            "artifact_types": [],
            "prompt_refs": [],
            "rule_refs": [],
            "subagents": [],
            "deepagents_memory_sources": [],
            "memory_profiles": [],
            "permissions": [],
            "recommended_tool_keys": [],
            "deepagents_builtin_tools": [],
        }
        for field, default in field_defaults.items():
            value = primary_contract.get(field, default)
            if value is None:
                value = default
            if isinstance(value, dict):
                skill_pack[field] = dict(value)
            elif isinstance(value, list):
                skill_pack[field] = list(value)
            else:
                skill_pack[field] = value
        skill_pack["primary_tool_policy"] = dict(
            primary_contract.get("tool_policy") or {}
        )

        def active_contracts() -> list[dict[str, Any]]:
            resolved: list[dict[str, Any]] = []
            seen: set[str] = set()
            ordered_keys = [primary_key, *active_supporting]
            for value in ordered_keys:
                normalized_value = str(value).strip().lower().replace("_", "-")
                item = contracts.get(normalized_value)
                if not isinstance(item, dict):
                    continue
                resolved_key = str(item.get("skill_key") or value).strip()
                normalized_resolved = resolved_key.lower().replace("_", "-")
                if not resolved_key or normalized_resolved in seen:
                    continue
                seen.add(normalized_resolved)
                resolved.append(item)
            return resolved

        def execution_tools(
            item: dict[str, Any],
            *,
            required: list[str] | None = None,
        ) -> list[str]:
            policy = item.get("tool_policy")
            policy = policy if isinstance(policy, dict) else {}
            trigger_tools: list[str] = []
            for layer in ("draft", "commit"):
                for value in policy.get(layer) or []:
                    tool_key = str(value or "").strip()
                    if tool_key and tool_key not in trigger_tools:
                        trigger_tools.append(tool_key)
            for value in required or []:
                tool_key = str(value or "").strip()
                if tool_key and tool_key not in trigger_tools:
                    trigger_tools.append(tool_key)
            return trigger_tools

        resolved_active_contracts = active_contracts()
        output_contracts: list[dict[str, Any]] = []
        for item in resolved_active_contracts:
            item_skill_key = str(item.get("skill_key") or "").strip()
            output_contract = item.get("output_contract")
            if isinstance(output_contract, dict) and output_contract:
                output_contracts.append(
                    {
                        "skill_key": item_skill_key,
                        "output_contract": dict(output_contract),
                        "trigger_tools": execution_tools(item),
                        "tool_policy": dict(item.get("tool_policy") or {}),
                    }
                )
        skill_pack["output_contract_tool_contracts"] = output_contracts

        # Self-routing starts with a catalog-only candidate pack. Once the
        # model actually reads a Skill, compile its immutable quality and
        # completion contracts from that Skill instead of retaining the
        # candidate's placeholder policy.
        entry = getattr(ctx, "entry", None)
        if entry is not None:
            try:
                runtime_quality_policy = compile_runtime_quality_policy(
                    entry=entry,
                    skill_pack={
                        **skill_pack,
                        "primary_skill_key": primary_key,
                        "active_supporting_skill_keys": active_supporting,
                        "packages": resolved_active_contracts,
                    },
                    tool_pack=(
                        ctx.tool_pack
                        if isinstance(getattr(ctx, "tool_pack", None), dict)
                        else {}
                    ),
                )
                skill_pack["runtime_quality_policy"] = runtime_quality_policy
                quality_policy = dict(skill_pack.get("quality_policy") or {})
                activation = runtime_quality_policy.get("activation") or {}
                quality_policy.update(
                    {
                        "mode": activation.get("mode"),
                        "triggered": activation.get("triggered") is True,
                        "trigger_reasons": list(
                            activation.get("trigger_reasons") or []
                        ),
                        "policy_hash": runtime_quality_policy.get("policy_hash"),
                    }
                )
                skill_pack["quality_policy"] = quality_policy
            except Exception:  # pragma: no cover - preserve model-driven routing
                logger.warning(
                    "Failed to compile dynamic Skill quality policy: skill=%s",
                    primary_key,
                    exc_info=True,
                )
        return {
            "primary_skill_key": primary_key,
            "active_skill_keys": active,
            "rubric": str(
                (
                    skill_pack.get("runtime_quality_policy") or {}
                ).get("rubric")
                or skill_pack.get("rubric")
                or ""
            )
            if (
                not isinstance(skill_pack.get("runtime_quality_policy"), dict)
                or (
                    skill_pack["runtime_quality_policy"].get("activation") or {}
                ).get("triggered") is True
            )
            else "",
        }

    @staticmethod
    def _uses_profile_message_guard() -> bool:
        # P0-3 split boundary: tests monkeypatch HarnessProfile on the kernel
        # module; resolve it from the kernel at call time so patches apply.
        from services.ai_runtime.deepagents_kernel import (
            HarnessProfile as _kernel_harness_profile,
        )

        return (
            _kernel_harness_profile is not None
            and register_harness_profile is not None
        )

    @staticmethod
    def _skills(ctx: HarnessSessionContext) -> list[str] | None:
        if DeepAgentsKernel._skill_source_root(ctx) is None:
            return None
        return ["/skills"]

    def _provider_summarization_middleware(
        self,
        ctx: HarnessSessionContext,
        *,
        model: Any = None,
    ) -> Any:
        # P0-3 split boundary: tests monkeypatch this class on the kernel
        # module; resolve it from the kernel at call time so patches apply.
        from services.ai_runtime.deepagents_kernel import (
            ProviderAwareSummarizationMiddleware as _provider_aware_summarization,
        )

        model = self.model if model is None else model
        if _provider_aware_summarization is None or model is None:
            return None
        if isinstance(model, str):
            return None
        backend = DeepAgentsKernel._backend(ctx)
        if backend is None:
            return None
        limits = ContextBudgetLimits.from_model(model)
        trigger_fraction = max(
            0.1,
            min(
                0.95,
                limits.soft_input_tokens / max(1, limits.hard_input_tokens),
            ),
        )
        # 对齐 DSH compaction 的 retainRatio≈0.16：压缩后保留最近 16% 的原文。
        # 历史值 0.10 保留太少，模型压缩后更容易「重新找状态」。
        keep_fraction = min(0.2, max(0.1, 0.16))
        # 摘要输入预算：DeepAgents 默认 trim_tokens_to_summarize=4000，只把历史尾部
        # 4K tokens 喂给摘要模型。200K 窗口下一次压缩要处理上百 K 历史，4K 摘要
        # 必然丢掉任务目标与已完成清单（实测摘要只剩页面上下文、模型从头重扫）。
        # 这里按模型硬输入上限给摘要留 55%，上限 96K；具体值仍受摘要模型窗口约束。
        summary_input_tokens = max(
            12_000,
            min(96_000, int(limits.hard_input_tokens * 0.55)),
        )
        from services.ai_runtime.deepagents_kernel import (
            _compaction_summary_prompt as _load_compaction_prompt,
        )

        summary_prompt = ""
        try:
            summary_prompt = str(_load_compaction_prompt() or "").strip()
        except Exception:  # pragma: no cover - 资产不可用时退回默认摘要
            logger.debug("compaction_summary_prompt_unavailable", exc_info=True)
        extra_kwargs: dict[str, Any] = {}
        if summary_prompt:
            extra_kwargs["summary_prompt"] = summary_prompt
        extra_kwargs["trim_tokens_to_summarize"] = summary_input_tokens
        # 动态校正（2026-10-27）：按该部署 (api_base, model) 学到的「估算/真实」
        # 比例折算 token_counter，缺失观测时等价于校准后的字符估算。用闭包绑定
        # 键而不是全局 ContextVar：不同模型/协议（OpenAI 兼容、DeepSeek、
        # Chat Template、responses）各自一套比例，互不污染。
        correction_key = observed_ceiling_key(model)

        def _provider_token_counter(
            messages: list[Any],
            tools: list[Any] | None = None,
        ) -> int:
            return estimate_provider_input_tokens(
                messages,
                tools=tools,
                correction_key=correction_key,
            )

        try:
            return _provider_aware_summarization(
                model=model,
                backend=backend,
                trigger=("fraction", trigger_fraction),
                keep=("fraction", keep_fraction),
                token_counter=_provider_token_counter,
                truncate_args_settings={
                    "trigger": ("fraction", trigger_fraction),
                    "keep": ("fraction", keep_fraction),
                },
                **extra_kwargs,
            )
        except (TypeError, ValueError):
            logger.debug(
                "Provider-aware summarization is unavailable for model type %s",
                type(model).__name__,
                exc_info=True,
            )
            return None

    @staticmethod
    def _summarization_tool_middleware(
        summarization_middleware: Any,
    ) -> Any:
        # P0-3 split boundary: tests monkeypatch SummarizationToolMiddleware on
        # the kernel module; resolve it from the kernel at call time.
        from services.ai_runtime.deepagents_kernel import (
            SummarizationToolMiddleware as _summarization_tool_middleware_cls,
        )

        if (
            _summarization_tool_middleware_cls is None
            or summarization_middleware is None
        ):
            return None
        return _summarization_tool_middleware_cls(summarization_middleware)

    def _rubric_middleware(self, ctx: HarnessSessionContext) -> Any:
        # P0-3 split boundary: tests monkeypatch these classes on the kernel
        # module; resolve them from the kernel at call time so patches apply.
        from services.ai_runtime.deepagents_kernel import (
            RubricMiddleware as _rubric_middleware_cls,
            ResilientRubricMiddleware as _resilient_rubric_middleware_cls,
        )

        if _rubric_middleware_cls is None or self.model is None:
            return None
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        dynamic_skill_routing = skill_pack.get("agent_self_routing") is True
        runtime_quality_policy = skill_pack.get("runtime_quality_policy")
        if dynamic_skill_routing:
            rubric = ""
            runtime_quality_policy = None
        elif isinstance(runtime_quality_policy, dict):
            activation = runtime_quality_policy.get("activation")
            activation = activation if isinstance(activation, dict) else {}
            if activation.get("triggered") is not True:
                return None
            rubric = str(runtime_quality_policy.get("rubric") or "").strip()
        else:
            rubric = self._rubric(ctx)
        if not rubric and not dynamic_skill_routing:
            return None
        quality_policy = (
            skill_pack.get("quality_policy")
            if isinstance(skill_pack.get("quality_policy"), dict)
            else {}
        )
        mode = str(quality_policy.get("mode") or "optional").strip().lower()
        if mode == "disabled" and not (
            dynamic_skill_routing
            and self._dynamic_quality_contract_available(skill_pack)
        ):
            return None
        explicitly_requested = bool(
            skill_pack.get("enable_rubric_middleware") is True
            or (ctx.entry.runtime_options or {}).get("enable_rubric_middleware") is True
            or (ctx.entry.runtime_options or {}).get("quality_review_requested") is True
        )
        if (
            not dynamic_skill_routing
            and runtime_quality_policy is None
            and mode != "required"
            and not explicitly_requested
        ):
            return None
        max_iterations = None
        if dynamic_skill_routing:
            max_iterations = max(
                [
                    int(
                        (contract.get("quality_policy") or {}).get(
                            "max_iterations"
                        )
                        or contract.get("rubric_max_iterations")
                        or 1
                    )
                    for contract in (skill_pack.get("skill_contracts") or {}).values()
                    if isinstance(contract, dict)
                ]
                or [QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS]
            )
        else:
            max_iterations = quality_policy.get("max_iterations")
            if max_iterations is None:
                max_iterations = skill_pack.get("rubric_max_iterations")
            if max_iterations is None:
                max_iterations = skill_pack.get("max_rubric_iterations")
            if max_iterations is None:
                max_iterations = QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
        try:
            max_iterations = int(max_iterations)
        except (TypeError, ValueError):
            max_iterations = QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
        if max_iterations <= 0:
            return None
        self._active_quality_max_iterations = max(
            1,
            min(max_iterations, QUALITY_REVIEW_MAX_ITERATIONS),
        )
        system_prompt = skill_pack.get("rubric_system_prompt")
        if not system_prompt:
            system_prompt = self._runtime_prompt(ctx, "rubric_reviewer")
        if not system_prompt:
            system_prompt = default_harness_prompt_composer.load("rubric_reviewer.md")
        process_narration_prompt = self._runtime_prompt(
            ctx,
            "rubric_process_narration",
        )
        if not process_narration_prompt:
            process_narration_prompt = default_harness_prompt_composer.load(
                "rubric_process_narration.md"
            )
        middleware_cls = (
            _resilient_rubric_middleware_cls
            if _rubric_middleware_cls is _NATIVE_RUBRIC_MIDDLEWARE
            and _resilient_rubric_middleware_cls is not None
            else _rubric_middleware_cls
        )
        quality_tools = self._quality_tools(ctx)
        middleware_kwargs: dict[str, Any] = {
            "model": self._quality_reviewer_model(
                self.model,
                raw_event_sink=(
                    self._buffer_quality_model_event
                    if self.raw_event_sink is not None
                    else None
                ),
            ),
            "system_prompt": str(system_prompt) if system_prompt else None,
            "tools": quality_tools,
            "max_iterations": self._active_quality_max_iterations,
            "on_evaluation": (
                self._buffer_quality_evaluation_end
                if middleware_cls is _resilient_rubric_middleware_cls
                else self._record_quality_evaluation
            ),
        }
        if middleware_cls is _resilient_rubric_middleware_cls:
            middleware_kwargs["on_evaluation_start"] = (
                self._buffer_quality_evaluation_start
            )
            middleware_kwargs["context_budget_middleware"] = (
                self._context_budget_middleware(ctx, agent_role="quality")
            )
            middleware_kwargs["process_narration_prompt"] = str(
                process_narration_prompt or ""
            ).strip()
            middleware_kwargs["required_criteria"] = [
                dict(item)
                for item in (
                    runtime_quality_policy.get("criteria") or []
                    if isinstance(runtime_quality_policy, dict)
                    else []
                )
                if isinstance(item, Mapping)
                and str(item.get("id") or "").strip()
                and str(item.get("statement") or "").strip()
            ]
            readback = (
                runtime_quality_policy.get("readback")
                if isinstance(runtime_quality_policy, dict)
                and isinstance(runtime_quality_policy.get("readback"), dict)
                else {}
            )
            if readback.get("required") is True:
                declared_required_readback_tools = [
                    str(name).strip()
                    for name in (readback.get("required_tool_keys") or [])
                    if str(name or "").strip()
                ]
                if declared_required_readback_tools:
                    # Required refs are a strict contract. Keep unavailable
                    # names so the readback middleware fails closed instead of
                    # silently substituting optional tools.
                    middleware_kwargs["required_readback_tool_names"] = list(
                        dict.fromkeys(declared_required_readback_tools)
                    )
                else:
                    allowed_readback = {
                        str(name).strip()
                        for name in (readback.get("tool_keys") or [])
                        if str(name or "").strip()
                    }
                    middleware_kwargs["required_readback_tool_names"] = [
                        str(getattr(tool, "name", "") or "")
                        for tool in quality_tools
                        if str(getattr(tool, "name", "") or "") in allowed_readback
                    ]
                middleware_kwargs["require_all_readback_tools"] = (
                    readback.get("require_all") is True
                    or bool(declared_required_readback_tools)
                )
                middleware_kwargs["required_readback_tool_args"] = {
                    str(name).strip(): dict(arguments)
                    for name, arguments in (
                        readback.get("required_tool_args") or {}
                    ).items()
                    if str(name or "").strip()
                    in middleware_kwargs.get("required_readback_tool_names", [])
                    and isinstance(arguments, Mapping)
                }
            middleware_kwargs["report_only"] = (
                DeepAgentsKernel._mutation_denied_by_user(ctx)
            )
            middleware_kwargs["quality_turn_id"] = str(ctx.turn_id or "")
        return middleware_cls(
            **middleware_kwargs,
        )

    @staticmethod
    def _dynamic_quality_contract_available(skill_pack: dict[str, Any]) -> bool:
        contracts = skill_pack.get("skill_contracts")
        if not isinstance(contracts, dict):
            return False
        for contract in contracts.values():
            if not isinstance(contract, dict):
                continue
            policy = contract.get("quality_policy")
            policy = policy if isinstance(policy, dict) else {}
            mode = str(policy.get("mode") or "optional").strip().lower()
            if mode != "disabled" and (
                str(contract.get("rubric") or "").strip()
                or policy
                or contract.get("rubric_criteria")
            ):
                return True
        return False

    @staticmethod
    def _quality_reviewer_model(
        model: Any,
        *,
        raw_event_sink: Callable[[dict[str, Any]], Awaitable[Any] | Any] | None = None,
    ) -> Any:
        """Clone a configured chat model with reasoning disabled for grading.

        Structured rubric output is implemented by LangChain as a forced tool
        call. Several reasoning-capable OpenAI-compatible endpoints reject
        forced tool choices while thinking is enabled. The primary model must
        keep its configured reasoning behavior, so only the grader receives a
        copied request configuration with the provider-neutral disabled form.
        """
        if model is None or isinstance(model, str):
            return model

        model_copy = getattr(model, "model_copy", None)
        original_kwargs = getattr(model, "model_kwargs", None)
        if not callable(model_copy) or not isinstance(original_kwargs, dict):
            return model

        model_name = getattr(model, "model", None) or getattr(model, "model_name", None)
        base_url = getattr(model, "api_base", None) or getattr(model, "base_url", None)
        reasoning = build_reasoning_request_options(
            model_name=str(model_name or ""),
            base_url=str(base_url or ""),
            configured_effort="none",
            enabled=False,
        )

        grader_kwargs = deepcopy(original_kwargs)
        grader_kwargs.pop("reasoning_effort", None)
        extra_body = grader_kwargs.get("extra_body")
        if not isinstance(extra_body, dict):
            extra_body = {}
        else:
            extra_body = deepcopy(extra_body)

        # Remove conflicting thinking flags before applying the resolved
        # provider-specific disabled representation.
        for key in ("thinking", "enable_thinking", "reasoning"):
            extra_body.pop(key, None)
        chat_template_kwargs = extra_body.get("chat_template_kwargs")
        if isinstance(chat_template_kwargs, dict):
            chat_template_kwargs = deepcopy(chat_template_kwargs)
            chat_template_kwargs["enable_thinking"] = False
            extra_body["chat_template_kwargs"] = chat_template_kwargs
        extra_body.update(deepcopy(reasoning.extra_body))
        if extra_body:
            grader_kwargs["extra_body"] = extra_body
        else:
            grader_kwargs.pop("extra_body", None)
        grader_kwargs.update(deepcopy(reasoning.chat_top_level))

        update: dict[str, Any] = {"model_kwargs": grader_kwargs}
        if raw_event_sink is not None:
            existing_callbacks = getattr(model, "callbacks", None)
            if isinstance(existing_callbacks, list):
                callbacks = list(existing_callbacks)
            elif existing_callbacks is not None and isinstance(
                getattr(existing_callbacks, "handlers", None), list
            ):
                callbacks = list(existing_callbacks.handlers)
            else:
                callbacks = []
            callbacks = [
                item
                for item in callbacks
                if not isinstance(item, PhysicalModelCallCallback)
            ]
            provider = ""
            if callable(get_model_provider):
                try:
                    provider = str(get_model_provider(model) or "")
                except Exception:
                    provider = ""
            callbacks.append(
                QualityReviewerModelCallback(
                    raw_event_sink,
                    provider=provider,
                    model_name=str(model_name or ""),
                )
            )
            update["callbacks"] = callbacks

        try:
            # Chat model clients may hold module/socket objects that cannot be
            # deep-copied. The request kwargs above are already independent,
            # so a shallow model copy is sufficient and preserves the client.
            return model_copy(deep=False, update=update)
        except (TypeError, ValueError):
            logger.debug("Unable to clone model for rubric grading", exc_info=True)
            return model

    @staticmethod
    def _mutation_denied_by_user(ctx: HarnessSessionContext) -> bool:
        authorization_pack = (
            getattr(ctx, "authorization_pack", None)
            if isinstance(getattr(ctx, "authorization_pack", None), dict)
            else {}
        )
        if authorization_pack.get("mutation_denied_by_user") is True:
            return True
        structured_input = (
            ctx.entry.structured_input
            if isinstance(ctx.entry.structured_input, dict)
            else {}
        )
        return bool(
            structured_input.get("mutation_denied_by_user")
            or structured_input.get("mutationDeniedByUser")
        )



class KernelCompletionGateMixin:
    """Output contracts, completion gates, recovery and required-tool
    derivation (P0-3g split).
    """

    @staticmethod
    @staticmethod
    def _quality_review_required(ctx: HarnessSessionContext | None) -> bool:
        if ctx is None:
            return False
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        return quality_review_required(skill_pack)

    @staticmethod
    def _quality_review_skipped_event(
        ctx: HarnessSessionContext,
        *,
        reason: str,
    ) -> dict[str, Any] | None:
        if not DeepAgentsKernel._quality_review_required(ctx):
            return None
        return build_quality_review_skipped_event(reason=reason)

    # 只读调用动词：提交层工具被这些 operation 调用时不算落库。
    _READ_ONLY_CALL_OPERATIONS = frozenset(
        {
            "get",
            "list",
            "read",
            "query",
            "detail",
            "summary",
            "search",
            "preview",
            "inspect",
            "check",
            "validate",
            "view",
            "fetch",
            "describe",
            "export",
        }
    )

    @staticmethod
    def _runtime_prompt(
        ctx: HarnessSessionContext | None,
        prompt_name: str,
    ) -> str:
        if ctx is None or not isinstance(ctx.prompt_pack, dict):
            return ""
        prompts = ctx.prompt_pack.get("runtime_prompts")
        if not isinstance(prompts, dict):
            return ""
        return str(prompts.get(prompt_name) or "").strip()

    @staticmethod
    def _first_skill_key(ctx: HarnessSessionContext) -> str | None:
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        primary = str(skill_pack.get("primary_skill_key") or "").strip()
        if primary:
            return primary
        active = skill_pack.get("active_skill_keys") or []
        if active:
            return str(active[0])
        if skill_pack.get("agent_self_routing") is True:
            return None
        raw_keys = skill_pack.get("skill_keys") or []
        raw_keys = raw_keys or skill_pack.get("selected_skill_keys") or []
        if not raw_keys:
            guidance_candidates = skill_pack.get("guidance_candidates") or []
            if guidance_candidates and isinstance(guidance_candidates[0], dict):
                return str(guidance_candidates[0].get("skill_key") or "") or None
            return None
        return str(raw_keys[0])

    @staticmethod
    def _loaded_skill_keys(ctx: HarnessSessionContext) -> list[str]:
        """本轮实际激活/加载的 Skill 键列表（供信息流「已加载 Skill」展示）。"""
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        active = [
            str(key).strip()
            for key in (skill_pack.get("active_skill_keys") or [])
            if str(key).strip()
        ]
        if active:
            return list(dict.fromkeys(active))
        primary = str(skill_pack.get("primary_skill_key") or "").strip()
        if primary:
            return [primary]
        return []

    @staticmethod
    def _business_refresh_events(
        ctx: HarnessSessionContext,
        successful_tool_results: dict[str, Any] | None = None,
    ) -> list[str]:
        successful_tool_results = successful_tool_results or {}
        if not successful_tool_results:
            return []
        tool_pack = ctx.tool_pack if isinstance(ctx.tool_pack, dict) else {}
        definitions = (
            tool_pack.get("definitions")
            if isinstance(tool_pack.get("definitions"), dict)
            else {}
        )
        refresh_events: list[str] = []

        def _add(event_key: Any) -> None:
            key = str(event_key or "").strip()
            if key and key not in refresh_events:
                refresh_events.append(key)

        for tool_key in successful_tool_results:
            definition = (
                definitions.get(tool_key) if isinstance(definitions, dict) else None
            )
            if isinstance(definition, dict):
                is_mutating = (
                    bool(definition.get("mutates_business_state"))
                    or str(definition.get("tool_layer") or "") == "commit"
                    or str(definition.get("operation_type") or "").lower()
                    in {"write", "delete"}
                )
                if is_mutating:
                    for event in definition.get("business_refresh_events") or []:
                        _add(event)
            # 「前端视图刷新」类工具（capability_domain=ui_refresh，如 refresh_workbench_view）
            # 在运行期决定要刷新的部分：以工具结果携带的 business_refresh_events 为准，
            # 不要求 mutates_business_state（它们只发前端刷新信号，不改业务状态）。
            # 会话结束后不再无条件刷新，只有这里显式声明的部分才会刷新。
            is_ui_refresh = (
                isinstance(definition, dict)
                and str(definition.get("capability_domain") or "").strip()
                == "ui_refresh"
            )
            if is_ui_refresh:
                result_data = successful_tool_results.get(tool_key)
                if isinstance(result_data, dict):
                    for event in result_data.get("business_refresh_events") or []:
                        _add(event)
        return refresh_events

    @staticmethod
    def _tool_result_data(event: dict[str, Any]) -> dict[str, Any]:
        result = event.get("result") if isinstance(event.get("result"), dict) else {}
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        if data:
            return data
        direct = event.get("data") if isinstance(event.get("data"), dict) else {}
        return direct



class KernelRuntimeAssemblyMixin:
    """Backend/workspace/shell/skill assembly and input/prompt assembly
    (P0-3h split, the final slice).
    """

    @staticmethod
    def _backend(ctx: HarnessSessionContext) -> Any:
        if FilesystemBackend is None:
            return None
        skill_backend = DeepAgentsKernel._skills_backend(ctx)
        memory_backend = (
            StateBackend()
            if StateBackend is not None
            and DeepAgentsKernel._memory_file_payload(ctx)
            else None
        )
        workspace_root = (
            ctx.workspace_pack.get("workspace_root")
            or ctx.workspace_pack.get("root")
            or ctx.workspace_pack.get("path")
        )
        if workspace_root:
            workspace_backend = DeepAgentsKernel._workspace_backend(
                ctx, str(workspace_root)
            )
        elif StateBackend is not None:
            workspace_backend = StateBackend()
        else:
            workspace_backend = None
        routes: dict[str, Any] = {}
        if skill_backend is not None:
            routes.update({"/skills/": skill_backend, "/skills": skill_backend})
        if memory_backend is not None:
            routes.update({"/memory/": memory_backend, "/memory": memory_backend})
        if not routes:
            return workspace_backend
        if CompositeBackend is None or workspace_backend is None:
            return skill_backend or memory_backend
        return CompositeBackend(
            default=workspace_backend,
            routes=routes,
        )

    @staticmethod
    def _workspace_backend(ctx: HarnessSessionContext, workspace_root: str) -> Any:
        # P0-3 split boundary: tests monkeypatch LocalShellBackend on the
        # kernel module; resolve it from the kernel at call time so the patch
        # (e.g. disabling the shell backend) applies.
        from services.ai_runtime.deepagents_kernel import (
            LocalShellBackend as _kernel_local_shell_backend,
        )

        if _kernel_local_shell_backend is not None:
            return _kernel_local_shell_backend(
                root_dir=str(workspace_root),
                virtual_mode=True,
                timeout=120,
                max_output_bytes=100_000,
                env=DeepAgentsKernel._shell_backend_env(ctx, workspace_root),
                inherit_env=False,
            )
        return FilesystemBackend(root_dir=str(workspace_root), virtual_mode=True)

    @staticmethod
    def _shell_backend_env(
        ctx: HarnessSessionContext, workspace_root: str
    ) -> dict[str, str]:
        keep = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "HOME",
            "USERPROFILE",
            "PYTHONPATH",
            "VIRTUAL_ENV",
            "SSL_CERT_FILE",
            "REQUESTS_CA_BUNDLE",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "no_proxy",
        }
        env = {key: value for key, value in os.environ.items() if key in keep}
        script_runtime = (
            ctx.workspace_pack.get("script_runtime")
            if isinstance(ctx.workspace_pack, dict)
            else {}
        )
        env_contract = (
            script_runtime.get("env_contract")
            if isinstance(script_runtime, dict)
            else {}
        )
        if isinstance(env_contract, dict):
            for key, value in env_contract.items():
                if value is None:
                    continue
                key_text = str(key)
                value_text = str(value)
                if key_text == "PYTHONPATH" and env.get("PYTHONPATH"):
                    existing = env["PYTHONPATH"]
                    parts = [part for part in existing.split(os.pathsep) if part]
                    if value_text not in parts:
                        env["PYTHONPATH"] = os.pathsep.join([value_text, *parts])
                    continue
                env[key_text] = value_text
        env.setdefault("AGENT_WORKSPACE", str(workspace_root))
        env.setdefault("AGENT_INPUTS_DIR", f"{workspace_root}/inputs")
        env.setdefault("AGENT_UPLOADS_DIR", f"{workspace_root}/uploads")
        env.setdefault("AGENT_WORK_DIR", f"{workspace_root}/work")
        env.setdefault("AGENT_SCRIPTS_DIR", f"{workspace_root}/scripts")
        env.setdefault(
            "AGENT_INTERNAL_ARTIFACTS_DIR", f"{workspace_root}/artifacts/internal"
        )
        env.setdefault(
            "AGENT_DELIVERABLES_DIR", f"{workspace_root}/artifacts/deliverables"
        )
        return env

    @staticmethod
    def _skills_backend(ctx: HarnessSessionContext) -> Any:
        # P0-3 split boundary: share the kernel module's skill backend cache.
        from services.ai_runtime.deepagents_kernel import (
            _SKILL_BACKEND_CACHE as _kernel_skill_backend_cache,
        )

        if FilesystemBackend is None:
            return None
        source_root = DeepAgentsKernel._skill_source_root(ctx)
        if source_root is None:
            return None
        cache_key = str(source_root.resolve())
        cached = _kernel_skill_backend_cache.get(cache_key)
        if cached is not None:
            return cached
        backend = FilesystemBackend(root_dir=str(source_root), virtual_mode=True)
        _kernel_skill_backend_cache[cache_key] = backend
        return backend

    @staticmethod
    def _skill_source_root(ctx: HarnessSessionContext) -> Any:
        # P0-3 split boundary: the cache and resolver live on the kernel module
        # (SkillAssetResolver is monkeypatched by tests there); resolve both
        # from the kernel at call time so patches and cache identity apply.
        from services.ai_runtime.deepagents_kernel import (
            _SKILL_BACKEND_CACHE as _kernel_skill_backend_cache,
            SkillAssetResolver as _kernel_skill_asset_resolver,
        )

        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        skill_keys = [str(key) for key in skill_pack.get("skill_keys") or [] if key]
        if not skill_keys:
            skill_keys = [
                str(key) for key in skill_pack.get("selected_skill_keys") or [] if key
            ]
        if not skill_keys:
            return None
        skill_revision = str(
            skill_pack.get("skill_snapshot_revision")
            or skill_pack.get("asset_snapshot_revision")
            or ""
        ).strip()
        cache_key = ("skill_source_root", skill_revision, tuple(skill_keys))
        cached = _kernel_skill_backend_cache.get(cache_key)
        if cached is not None:
            marker = Path(cached) / ".materialized"
            if marker.is_file():
                return cached
            _kernel_skill_backend_cache.pop(cache_key, None)
        source_root = _kernel_skill_asset_resolver().materialize(skill_keys)
        if source_root is not None:
            _kernel_skill_backend_cache[cache_key] = source_root
        return source_root

    @staticmethod
    def _with_checkpoint_identity(
        event: dict[str, Any], ctx: HarnessSessionContext
    ) -> dict[str, Any]:
        """给事件补上本轮 LangGraph thread 身份（用户 2026-09-30）。

        模型报错后点重试要**接着上次继续**，前提是失败轮次能找回自己的 thread；
        终态事件是唯一稳定的落点，所以 done/error（含图异常合成的 error）都要带。
        """

        if not isinstance(event, dict):
            return event
        configurable = dict(
            (getattr(ctx, "langgraph_config", None) or {}).get("configurable") or {}
        )
        thread_id = str(
            configurable.get("thread_id") or getattr(ctx, "session_id", "") or ""
        ).strip()
        if not thread_id:
            return event
        return {
            **event,
            "checkpoint_thread_id": thread_id,
            "checkpoint_ns": str(configurable.get("checkpoint_ns") or ""),
        }

    @staticmethod
    def _input_payload(ctx: HarnessSessionContext) -> Any:
        runtime_options = ctx.entry.runtime_options or {}
        if "resume" in runtime_options:
            if Command is None:
                raise RuntimeError(
                    "langgraph Command is unavailable; cannot resume interrupted Harness turn"
                )
            return Command(resume=runtime_options.get("resume"))

        user_content = ctx.entry.content or ctx.entry.user_input or ""
        messages: list[dict[str, Any]] = []
        history = DeepAgentsKernel._historical_conversation_messages(ctx)
        if history:
            messages.append(
                {
                    "role": "system",
                    "content": json.dumps(
                        {"historical_conversation_reference": history},
                        ensure_ascii=False,
                        default=str,
                        separators=(",", ":"),
                    ),
                }
            )

        context_content = DeepAgentsKernel._context_message(ctx)
        if context_content:
            messages.append({"role": "system", "content": context_content})
        structured_input = (
            ctx.entry.structured_input
            if isinstance(ctx.entry.structured_input, dict)
            else {}
        )
        if runtime_options.get("continue_from_checkpoint"):
            # 模型报错后用户点重试（用户 2026-09-30）：平台把上一轮的 checkpoint thread 原样接上，
            # 这里只负责把"接着干"说清楚——不要重新理解意图/重新盘点/重复已成功的读写。
            failure_summary = str(
                runtime_options.get("continue_failure_summary") or ""
            ).strip()
            failure_text = f"（失败原因：{failure_summary}）" if failure_summary else ""
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "这是一次**续跑**：上一次执行在本轮中途因为模型请求失败而中止"
                        f"{failure_text}。平台已经恢复上一轮的执行状态——你已经读到的依据、"
                        "已经产出的中间结果、已经成功的写入都还在，不需要重做。"
                        "请从**未完成的部分**接着执行：不要重新理解意图、不要重新盘点资源、"
                        "不要重复已经成功过的工具调用；只补没做完的步骤，最后照常给出结论。"
                    ),
                }
            )
        if structured_input.get("injected_continuation"):
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "本条消息是上一轮被打断任务的延续指令。上一轮已经加载的 Skill 方法论、"
                        "已经读取的依据（Schema/样本/知识/本体摘要/关系候选）都在会话历史里，"
                        "请直接复用它们继续执行，不要重新加载 Skill，也不要重复读取已经读过的依据；"
                        "把本条消息当作对当前任务的增量调整（例如改节奏、改范围、改方向），"
                        "从上一轮的进展处接着做。"
                    ),
                }
            )
        messages.append({"role": "user", "content": user_content})
        payload: dict[str, Any] = {"messages": messages}
        memory_files = DeepAgentsKernel._memory_file_payload(ctx)
        if memory_files:
            payload["files"] = memory_files
        rubric = DeepAgentsKernel._rubric(ctx)
        if rubric:
            payload["rubric"] = rubric
        return payload

    @staticmethod
    def _rubric(ctx: HarnessSessionContext) -> str:
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        rubric = skill_pack.get("rubric")
        if isinstance(rubric, str) and rubric.strip():
            return rubric.strip()
        criteria = skill_pack.get("rubric_criteria") or skill_pack.get("quality_gates")
        if isinstance(criteria, list):
            items = [str(item).strip() for item in criteria if str(item).strip()]
            if items:
                return "\n".join(f"- {item}" for item in items)
        output_contract = skill_pack.get("output_contract")
        if isinstance(output_contract, dict) and output_contract:
            required_fields = (
                output_contract.get("required_fields")
                or output_contract.get("required")
                or []
            )
            success_ids = output_contract.get("success_ids") or []
            facts = list(
                dict.fromkeys(
                    str(item).strip()
                    for item in [*required_fields, *success_ids]
                    if str(item or "").strip()
                )
            )
            if facts:
                return (
                    "最终回复必须用中文自然语言总结任务结果，并覆盖这些事实："
                    + "、".join(facts)
                    + "。不要向用户输出内部输出契约标题、契约字段名、评分标准或完整 JSON 契约；"
                    "结构化校验由平台内部完成。"
                )
            return (
                "最终回复必须用中文自然语言总结任务结果。不要向用户输出内部输出契约标题、"
                "契约字段名、评分标准或完整 JSON 契约；结构化校验由平台内部完成。"
            )
        return ""


    @staticmethod
    def _config(ctx: HarnessSessionContext) -> dict[str, Any]:
        # P0-3 split boundary: the recursion-limit constant lives on the kernel
        # module; resolve it at call time to keep a single fact source.
        from services.ai_runtime.deepagents_kernel import (
            _LANGGRAPH_EFFECTIVELY_UNBOUNDED_RECURSION_LIMIT as _recursion_limit,
        )

        config = dict(ctx.langgraph_config or {})
        configurable = dict(config.get("configurable") or {})
        configurable.setdefault("thread_id", ctx.session_id)
        if ctx.project_id is not None:
            configurable.setdefault("project_id", ctx.project_id)
        if ctx.user_id is not None:
            configurable.setdefault("user_id", ctx.user_id)
        config["configurable"] = configurable
        config["recursion_limit"] = _recursion_limit
        return enrich_runnable_config(config, ctx)

    @staticmethod
    def _context_budget_prompt(ctx: HarnessSessionContext, model: Any = None) -> str:
        """把当前模型的上下文预算显式告诉模型，供其自主选择读表批次。"""

        if model is None or isinstance(model, str):
            return ""
        try:
            limits = ContextBudgetLimits.from_model(model)
        except Exception:
            return ""
        model_name = str(
            getattr(model, "model", None)
            or getattr(model, "model_name", None)
            or ""
        ).strip()
        if not model_name:
            model_name = "当前模型"
        full_batch = _fetch_schemas_full_batch_hint(limits.context_window_tokens)
        return "\n".join(
            [
                "## 当前上下文预算",
                f"- 模型：{model_name}；窗口 {limits.context_window_tokens:,} tokens，"
                f"可用输入上限约 {limits.hard_input_tokens:,}，软上限约 {limits.soft_input_tokens:,}。",
                f"- 单条工具结果超过约 {limits.tool_result_inline_bytes:,} 字节或 "
                f"{limits.tool_result_inline_tokens:,} tokens 会被 offload；"
                "需要读大结构时优先分批，不要让结果被 offload 后再用脚本捞。",
                f"- `fetch_schemas(detail=full)` 本模型单批建议上限约 {full_batch} 张表："
                "上下文充足时按这个批量读，接近软上限时改用 `detail=fields/auto` 或减小 "
                "`table_names`；**不要固定每次只读 3 张，也不要一次拉全部表**。",
                "- `get_ontology_state` 回读对象/关系时可用 `limit`（默认 20，最大 100）："
                "上下文充足时一次多读，避免逐个对象查；小窗口用较小 limit。",
                "- 本体写入仍按对象簇/批次推进：写批大小受自动映射、事务和校验耗时保护，"
                "不因窗口大就一次灌几百个对象；写入后用返回的 auto_validation 自检。",
                "- 工具选择由你按当前上下文和任务规模决定；上下文越充足，越应减少往返次数。",
            ]
        )

    @staticmethod
    def _system_prompt(ctx: HarnessSessionContext, model: Any = None) -> str:
        base_prompt = default_harness_prompt_composer.compose_system_prompt(ctx)
        primary_skill_prompt = DeepAgentsKernel._preloaded_primary_skill_prompt(ctx)
        skill_catalog_prompt = DeepAgentsKernel._skill_catalog_prompt(ctx)
        context_budget_prompt = DeepAgentsKernel._context_budget_prompt(ctx, model=model)
        tool_summary = DeepAgentsKernel._build_tool_summary(ctx)
        goal_prompt = DeepAgentsKernel._goal_prompt(ctx)
        parts = [base_prompt.rstrip()]
        if primary_skill_prompt:
            parts.append(primary_skill_prompt.rstrip())
        if skill_catalog_prompt:
            parts.append(skill_catalog_prompt.rstrip())
        if goal_prompt:
            parts.append(goal_prompt.rstrip())
        if context_budget_prompt:
            parts.append(context_budget_prompt.rstrip())
        if tool_summary:
            parts.append(tool_summary.rstrip())
        return "\n\n".join(parts)

    @staticmethod
    def _goal_prompt(ctx: HarnessSessionContext) -> str:
        """把当前会话目标注入 system prompt（对齐 DSH same-session goal）。"""

        goal_pack = ctx.goal_pack if isinstance(ctx.goal_pack, dict) else {}
        objective = str(goal_pack.get("objective") or "").strip()
        if not objective:
            return ""
        phase = str(goal_pack.get("phase") or "active").strip()
        stage = str(goal_pack.get("stage") or "").strip()
        lines = [
            "## 当前会话目标",
            f"- 目标：{objective}",
        ]
        if stage:
            lines.append(f"- 阶段：{stage}")
        lines.append(f"- 状态：{phase}")
        phase_hint = {
            "paused": "（目标已暂停，用户要求继续时再 resume）",
            "complete": "（目标已完成，新请求请 set 新目标）",
            "blocked": "（目标已受阻，需用户澄清或调整范围）",
        }.get(phase, "")
        lines.append(
            "- 当用户新消息改变意图时，调用 conversation_goal(set) 替换目标；"
            "意图未变则继续当前目标，不要在过程中随意重设。" + phase_hint
        )
        return "\n".join(lines)

    @staticmethod
    def _skill_catalog_prompt(ctx: HarnessSessionContext) -> str:
        """把全量 Skill 目录注入 system prompt（对齐 DSH catalog）。

        明确路由与 self-routing 共用同一段 catalog：模型每轮都能看到「有哪些
        Skill 可用」并自主选择加载（通过 skill 工具），不依赖意图路由预先决定。
        """
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        catalog = skill_pack.get("skill_catalog")
        if not isinstance(catalog, list) or not catalog:
            return ""
        primary_key = str(skill_pack.get("primary_skill_key") or "").strip()
        recommended_key = str(skill_pack.get("recommended_skill_key") or "").strip()
        primary_normalized = primary_key.lower().replace("_", "-")
        recommended_normalized = recommended_key.lower().replace("_", "-")
        lines = [
            "## 可用 Skill 目录",
            "Skill 是可复用的能力说明；目录只给名称与用途，需要时调用 `skill` 工具加载完整说明（可加载多个）。",
            "- 触发：用户点名某个 Skill，或任务明显匹配其用途 → 必须使用；多个匹配时取最小集合并说明顺序。",
            "- 任务变化时重新选择 Skill，不要跨轮沿用；没有匹配的 Skill 时直接完成任务，不要为了用 Skill 而加载。",
            "- Skill 是能力说明，不是必须走完的流程；用户只要求其中一部分时，只做那一部分。",
        ]
        if recommended_key:
            # 页面/工作台上下文只给建议，不替模型路由，也不替用户扩大任务范围。
            lines.append(
                f"- 页面上下文建议（仅参考，不代替任务判断）：`{recommended_key}`。"
            )
        lines.extend(["", "<available_skills>"])
        for entry in catalog:
            skill_key = str(entry.get("skill_key") or entry.get("name") or "").strip()
            if not skill_key:
                continue
            normalized_key = skill_key.lower().replace("_", "-")
            desc = str(entry.get("description") or "").strip()
            if len(desc) > 160:
                desc = desc[:157] + "..."
            when = ", ".join(str(item) for item in (entry.get("when_to_use") or []) if str(item).strip())
            line = f"- `{skill_key}`: {desc}"
            if when and len(line) + len(when) + 6 < 280:
                line += f"（适用：{when}）"
            if normalized_key == primary_normalized:
                line += " ← 本轮入口推荐"
            elif normalized_key == recommended_normalized:
                line += " ← 当前页面建议"
            lines.append(line)
        lines.append("</available_skills>")
        return "\n".join(lines)

    @staticmethod
    def _build_tool_summary(ctx: HarnessSessionContext) -> str:
        """把注册平台工具按层分组注入 system prompt，供 AI 语义匹配发现。

        这是「Skill-Tool 解耦」的地基：Skill 只描述方法论（做什么），AI 读工具
        摘要（名称 + 简述 + 分层）后自行匹配工具，不再依赖 manifest 硬编码工具键。
        只读/草稿工具全量可见，写入工具标注「需授权」；完整 schema 由
        ``list_available_tools`` 按需返回。

        **不做按字符数截断**（历史教训：2400 字符硬上限按
        evidence→draft→commit→utility 顺序拼到超限就 return，实测 134 个已授权工具
        只有 19 个进得了 prompt，commit 组 50 个写入工具整组不可见 ——
        `create_skill` 就是这样变成一个「模型不知道存在」的工具，会话里让 Harness
        建 Skill 只能产出 markdown）。体积控制靠「每工具一行 + 描述压到单行」，
        **不靠丢工具**：工具目录是模型唯一的发现面，丢一条就是丢一个能力。
        """
        tool_pack = ctx.tool_pack if isinstance(ctx.tool_pack, dict) else {}
        definitions = (
            tool_pack.get("definitions")
            if isinstance(tool_pack.get("definitions"), dict)
            else {}
        )
        if not definitions:
            return ""

        # 当前会话关联的 Skill 推荐工具置顶标注：模型读到 SKILL.md 后不必靠
        # 关键词猜哪个工具是这条方法论的落点。
        try:
            from services.tools.registry import get_tool_registry

            skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
            primary_skill = str(skill_pack.get("primary_skill_key") or "").strip()
            registry = get_tool_registry()
            recommended_keys: set[str] = set()
            for skill_key in (
                [primary_skill]
                + [
                    str(key).strip()
                    for key in (skill_pack.get("skill_keys") or [])
                    if str(key).strip()
                ]
            ):
                if not skill_key:
                    continue
                recommended_keys.update(
                    str(key).strip()
                    for key in registry.get_skill_tool_reference_keys(skill_key)
                    if str(key).strip()
                )
        except Exception:  # noqa: BLE001 - 标注失败不影响目录本体
            recommended_keys = set()

        groups: dict[str, list[str]] = {
            "evidence": [],
            "draft": [],
            "commit": [],
            "utility": [],
        }
        for tool_key in sorted(definitions):
            definition = definitions.get(tool_key)
            if not isinstance(definition, dict):
                continue
            layer = str(definition.get("tool_layer") or "").strip()
            if layer not in groups:
                layer = (
                    "commit"
                    if definition.get("mutates_business_state") is True
                    else "evidence"
                )
            description = _abbreviate_tool_description(
                str(definition.get("description") or "").strip()
            )
            marker = " ★Skill推荐" if tool_key in recommended_keys else ""
            label = f"- {tool_key}：{description}{marker}" if description else f"- {tool_key}{marker}"
            groups[layer].append(label)

        layer_labels = {
            "evidence": "只读工具（可自由调用）",
            "draft": "草稿工具（可自由调用，不影响系统状态）",
            "commit": "写入/提交工具（需显式授权才可调用）",
            "utility": "辅助工具",
        }
        lines = [
            "## 可用平台工具（AI 驱动发现：按 Skill 方法论语义匹配，不硬编码工具键）",
            "完整目录如下（全量注入，不截断）。当前模型工具列表中已直接暴露的工具，"
            "按其工具 Schema 直接调用，不要再用 `list_available_tools` 重复查询契约；"
            "其他工具先用 `list_available_tools` 取完整参数契约，再用 `invoke_tool` 执行。",
        ]
        entry = getattr(ctx, "entry", None)
        business_question_guidance = _business_question_execution_guidance(entry)
        if business_question_guidance:
            lines.append(
                "查来源、表结构和数据行时，直接调用本轮已暴露的"
                " `fetch_datasources`、`fetch_schemas`、`export_source_rows` 工具及其"
                " Schema；不要为这三个工具调用 `list_available_tools` 或 `invoke_tool`。"
                + business_question_guidance
            )
        # 本体工具的首选入口：读现状/校验/关系候选/阶段归档各只有一个统一入口，
        # 避免模型在十几个近义读工具/校验工具之间反复试探（模型差异会被放大）。
        preferred: list[str] = []
        if "get_ontology_state" in definitions:
            preferred.append(
                "- `get_ontology_state`：**读本体现状的统一入口**，用 `scope` 取"
                "summary / entities / entity_detail / relationships / domains / "
                "revisions / evidence_analysis / modeling_report / decision_feedback / "
                "generation_context / unassigned_entities；不要逐个挑旧的读工具。"
            )
        if "write_ontology" in definitions:
            preferred.append(
                "- `write_ontology`：**本体写入统一入口**，用 `action` 取 batch_write / entities / "
                "attributes / relationships / domains / apply_operations / modeling_draft / "
                "field_mappings / phase_artifact / commit_revision；**对象簇/大库优先 `batch_write`："
                "AI 先判断哪些表/字段可写，把 objects+attributes+relationships 一次传入；工具不替 AI 选表、"
                "不自动生成对象**。一批写完就停，不要为同一批反复提交。"
            )
        if "validate_ontology_modeling_completion" in definitions:
            preferred.append(
                "- `validate_ontology_modeling_completion`：**阶段收口/发布前**的"
                "完成度校验；分阶段中期不要跑。需要分项时用 `validation_scope="
                "identity|relationship`，同一轮累计改完再重跑一次。"
            )
        if "manage_relationship_candidates" in definitions:
            preferred.append(
                "- `manage_relationship_candidates`：关系候选统一入口，用 `op` 取 "
                "profile / verify / list / resolve；不要分别挑四个旧候选工具。"
            )
        if "manage_ontology_release_write" in definitions:
            preferred.append(
                "- `manage_ontology_release_write`：**发布写面统一入口**，用 `action` 取 "
                "工具契约中与候选、历史 ID 策略或隔离全量同步对应的操作。需要会话确认的操作直接调用本工具，正式发布仍走独立入口。"
            )
        if "manage_ontology_release" in definitions:
            preferred.append(
                "- `manage_ontology_release`：**发布读面统一入口**，用 `op` 取 "
                "check / list；回答“能不能发布/还差什么”用 `op=check`，不要用建模"
                "完成校验的 `passed` 代替，也不要在每个建模批次后反复跑；创建候选/"
                "重新校验/正式发布仍走各自的专用工具。"
            )
        if preferred:
            lines.append("")
            lines.append("### 本体工具首选入口（优先用这些，不要逐个挑旧工具）")
            lines.extend(preferred)
        for layer in ("evidence", "draft", "commit", "utility"):
            items = groups.get(layer) or []
            if not items:
                continue
            lines.append(f"\n### {layer_labels[layer]}（{len(items)}）")
            lines.extend(items)
        return "\n".join(lines)

    @staticmethod
    def _preloaded_primary_skill_prompt(ctx: HarnessSessionContext) -> str:
        """明确入口的 primary Skill 提示（不预加载正文，对齐 DSH 主动加载）。

        页面动作确定主 Skill 后，只提示「请用 skill 工具加载完整指令」，正文由
        模型主动加载（skill 工具），不再把大段 SKILL.md 正文预加载进 system prompt。
        catalog 段（_skill_catalog_prompt）已标注「本轮入口推荐」。
        """

        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        if skill_pack.get("agent_self_routing") is True:
            return ""
        primary_skill_key = str(skill_pack.get("primary_skill_key") or "").strip()
        if not primary_skill_key:
            return ""
        return (
            "## 本轮入口主 Skill\n\n"
            f"本轮入口已确定主 Skill 为 `{primary_skill_key}`。"
            "请先调用 `skill` 工具加载其完整指令（SKILL.md 正文），再按该指令执行；"
            "包内附加资源不会自动进入上下文，须按 Reference 按需读取协议处理。"
        )
