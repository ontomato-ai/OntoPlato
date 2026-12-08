"""DeepAgents kernel middleware and model-call callbacks (P0-3 kernel split).

Extracted verbatim from deepagents_kernel.py without behavior changes.  The
kernel re-exports the historical symbol surface, so existing callers and
contract tests keep importing from deepagents_kernel unchanged.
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
import time
from copy import copy, deepcopy
from typing import Annotated, Any, AsyncIterator, Awaitable, Callable, Literal, NotRequired

from jsonschema import Draft202012Validator
from pydantic import Discriminator, Field, create_model
from typing_extensions import TypedDict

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
    from langchain.agents.middleware import AgentMiddleware, hook_config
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
from services.ai_runtime.context_budget import (
    CURRENT_CONTEXT_BUDGET_REPORT,
    ContextBudgetLimits,
    ContextBudgetExceededError,
    ProviderContextBudgetMiddleware,
    estimate_provider_input_tokens,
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
from services.ai_runtime.subagent_delegation import subagent_metadata_keys
from services.ai_runtime.tools.definitions import ToolContext
from services.ai_runtime.tools.gateway import ToolGateway


logger = logging.getLogger(__name__)
_NATIVE_RUBRIC_MIDDLEWARE = RubricMiddleware


class SkillToolExposureState(AgentState):
    """Checkpointable Skill activation facts for one Harness turn.

    The Skill file read is an observation, while these fields are the resulting
    runtime authorization. Keeping the authorization in graph state prevents
    summarization or process recovery from silently revoking tools that were
    already granted in the same turn. ``skill_activation_turn_id`` scopes the
    grant so a new user message never inherits the previous turn's writes.
    """

    skill_activation_turn_id: NotRequired[str]
    primary_skill_key: NotRequired[str]
    active_skill_keys: NotRequired[list[str]]


class ToolResultLedger:
    """Keep invocation-level Tool results and derive stable contract views.

    A Tool can be called more than once in one turn, for example persisting
    several knowledge batches and then refreshing the index. The latest call
    remains useful for ordinary follow-up behavior, but it must not erase
    contract fields produced by an earlier successful call. Timeline events
    remain the durable per-invocation audit trail; this ledger is the in-run
    representation used by completion and output contracts.
    """

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.latest_results: dict[str, Any] = {}
        self.latest_successful_results: dict[str, Any] = {}
        self._contract_results: dict[str, Any] = {}
        self._successful_contract_results: dict[str, Any] = {}

    def record(
        self,
        tool_key: str,
        result: Any,
        *,
        successful: bool,
        args: Any = None,
    ) -> None:
        key = str(tool_key or "").strip()
        if not key:
            return
        result_copy = deepcopy(result)
        self.records.append(
            {
                "tool_key": key,
                "successful": bool(successful),
                "result": result_copy,
                # 调用参数：完成门禁据此区分「提交层工具被用于只读读取」与真正的落库。
                "args": deepcopy(args) if isinstance(args, dict) else {},
            }
        )
        self.latest_results[key] = result_copy
        previous_contract_result = (
            self._successful_contract_results.get(key)
            if successful
            else self._contract_results.get(key)
        )
        self._contract_results[key] = self._merge_contract_result(
            previous_contract_result,
            result_copy,
        )
        if successful:
            self.latest_successful_results[key] = result_copy
            self._successful_contract_results[key] = self._merge_contract_result(
                self._successful_contract_results.get(key),
                result_copy,
            )

    def contract_results(self, *, successful_only: bool) -> dict[str, Any]:
        source = (
            self._successful_contract_results
            if successful_only
            else self._contract_results
        )
        return deepcopy(source)

    @classmethod
    def _merge_contract_result(cls, previous: Any, current: Any) -> Any:
        if not isinstance(previous, dict) or not isinstance(current, dict):
            return deepcopy(current)
        merged = deepcopy(previous)
        for key, value in current.items():
            if isinstance(merged.get(key), dict) and isinstance(value, dict):
                merged[key] = cls._merge_contract_result(merged[key], value)
            else:
                # Lists describe the current invocation's bounded result. Keep
                # the latest list rather than concatenating large evidence reads.
                merged[key] = deepcopy(value)
        return merged

class PhysicalModelCallCallback(AsyncCallbackHandler):
    """Forward one physical chat-model request, including bound tools."""

    def __init__(
        self,
        sink: Callable[[dict[str, Any]], Awaitable[Any] | Any],
        *,
        agent_role: str = "primary",
        provider: str = "",
        model_name: str = "",
        reasoning_enabled: bool | None = None,
    ) -> None:
        self._sink = sink
        self.agent_role = agent_role
        self._provider = provider
        self._model_name = model_name
        self._reasoning_enabled = reasoning_enabled
        self._stream_response_metadata: dict[str, dict[str, Any]] = {}

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: Any,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        data: dict[str, Any] = {"input": {"messages": messages}}
        context_budget = CURRENT_CONTEXT_BUDGET_REPORT.get()
        if isinstance(context_budget, dict):
            data["context_budget"] = deepcopy(context_budget)
        for key in ("invocation_params", "options"):
            value = kwargs.get(key)
            if value is not None:
                data[key] = value
        if self._reasoning_enabled is not None:
            # 让 span 如实记录本轮「思考开关」：思考关闭时 provider 仍可能回
            # reasoning_content（内网 OpenAI 兼容网关会忽略 enable_thinking=false），
            # 主 Agent 的实时链路按 reasoning_enabled 抑制推理块，子代理 transcript
            # 只有拿到同一个开关才能同口径抑制（见 execution_chain_query._agent_transcripts）。
            data["reasoning_enabled"] = bool(self._reasoning_enabled)
        await self._emit(
            {
                "event": "on_chat_model_start",
                "run_id": str(run_id),
                "name": self._event_name(serialized),
                "metadata": self._metadata(metadata),
                "data": data,
            }
        )

    async def on_llm_new_token(
        self,
        token: str,
        *,
        run_id: Any,
        chunk: Any = None,
        **kwargs: Any,
    ) -> None:
        run_key = str(run_id)
        stream_metadata = _callback_stream_metadata(chunk)
        if stream_metadata:
            self._stream_response_metadata[run_key] = _merge_callback_metadata(
                self._stream_response_metadata.get(run_key, {}),
                stream_metadata,
            )
        await self._emit(
            {
                "event": "on_chat_model_stream",
                "run_id": str(run_id),
                "name": self._event_name({}),
                "metadata": self._metadata(kwargs.get("metadata")),
                "data": {"chunk": chunk if chunk is not None else {"content": token}},
            }
        )

    async def on_llm_end(
        self,
        response: Any,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        run_key = str(run_id)
        output = _merge_callback_output_metadata(
            _quality_callback_output(response),
            self._stream_response_metadata.pop(run_key, {}),
        )
        await self._emit(
            {
                "event": "on_chat_model_end",
                "run_id": str(run_id),
                "name": self._event_name({}),
                "metadata": self._metadata(kwargs.get("metadata")),
                "data": {"output": output},
            }
        )

    async def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        self._stream_response_metadata.pop(str(run_id), None)
        await self._emit(
            {
                "event": "on_chat_model_error",
                "run_id": str(run_id),
                "name": self._event_name({}),
                "metadata": self._metadata(kwargs.get("metadata")),
                "data": {"error": error},
            }
        )

    async def _emit(self, event: dict[str, Any]) -> None:
        result = self._sink(event)
        if inspect.isawaitable(result):
            await result

    def _metadata(self, metadata: Any) -> dict[str, Any]:
        payload = dict(metadata) if isinstance(metadata, dict) else {}
        payload["data_gov_agent_role"] = self.agent_role
        # 子代理的模型 span 没有 LangGraph 命名空间，靠委派上下文（`task` 工具开始执行时
        # 写入的 ContextVar）带上自己的 agent_key，采集器才能精确归属；并行派发同角色
        # 子代理时角色不唯一，没有这个键就只能放弃归属。
        payload.update(subagent_metadata_keys())
        if self._provider:
            payload.setdefault("ls_provider", self._provider)
        if self._model_name:
            payload.setdefault("ls_model_name", self._model_name)
        return payload

    @staticmethod
    def _event_name(serialized: Any) -> str:
        if isinstance(serialized, dict):
            if serialized.get("name"):
                return str(serialized["name"])
            identifier = serialized.get("id")
            if isinstance(identifier, list) and identifier:
                return str(identifier[-1])
        return "quality_reviewer_model"


class QualityReviewerModelCallback(PhysicalModelCallCallback):
    """Compatibility wrapper for the RubricMiddleware grader model."""

    def __init__(
        self,
        sink: Callable[[dict[str, Any]], Awaitable[Any] | Any],
        *,
        provider: str = "",
        model_name: str = "",
    ) -> None:
        super().__init__(
            sink,
            agent_role="quality",
            provider=provider,
            model_name=model_name,
            # 质检/评分模型始终被 `_quality_reviewer_model` 关掉思考；这里必须把
            # 「本轮思考开关」如实记进 span。否则内网网关忽略关闭参数、照样回
            # reasoning_content 时，主 Agent 已按开关抑制展示，质检那条却仍显示
            # 思考（同口径问题，2026-10-27 随「关闭思考关不掉」一起修）。
            reasoning_enabled=False,
        )


def _quality_callback_output(response: Any) -> Any:
    generations = getattr(response, "generations", None)
    if isinstance(generations, list) and generations:
        first_group = generations[0]
        if isinstance(first_group, list) and first_group:
            generation = first_group[0]
            message = getattr(generation, "message", None)
            if message is not None:
                payload = _callback_value_payload(message)
                if not isinstance(payload, dict):
                    return message
                generation_info = _callback_value_payload(
                    getattr(generation, "generation_info", None)
                )
                llm_output = _callback_value_payload(getattr(response, "llm_output", None))
                if isinstance(generation_info, dict) and generation_info:
                    payload["generation_info"] = generation_info
                if isinstance(llm_output, dict) and llm_output:
                    payload["llm_output"] = llm_output
                response_metadata = payload.get("response_metadata")
                if not isinstance(response_metadata, dict):
                    response_metadata = {}
                finish_reason = (
                    payload.get("finish_reason")
                    or response_metadata.get("finish_reason")
                    or response_metadata.get("stop_reason")
                    or (
                        generation_info.get("finish_reason")
                        or generation_info.get("stop_reason")
                        if isinstance(generation_info, dict)
                        else None
                    )
                    or (
                        llm_output.get("finish_reason")
                        or llm_output.get("stop_reason")
                        if isinstance(llm_output, dict)
                        else None
                    )
                )
                if finish_reason:
                    payload["finish_reason"] = finish_reason
                    response_metadata.setdefault("finish_reason", finish_reason)
                if response_metadata:
                    payload["response_metadata"] = response_metadata
                return payload
    return response


def _callback_value_payload(value: Any) -> Any:
    if isinstance(value, dict) or value is None:
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(mode="json")
        except TypeError:
            return model_dump()
    raw = getattr(value, "__dict__", None)
    return dict(raw) if isinstance(raw, dict) else value


def _callback_stream_metadata(value: Any) -> dict[str, Any]:
    payload = _callback_value_payload(value)
    if not isinstance(payload, dict):
        return {}
    sources = [payload]
    metadata: dict[str, Any] = {}
    source_index = 0
    while source_index < len(sources) and source_index < 12:
        source = sources[source_index]
        source_index += 1
        for key in ("response_metadata", "generation_info", "usage_metadata"):
            item = _callback_value_payload(source.get(key))
            if isinstance(item, dict) and item:
                metadata[key] = _merge_callback_metadata(
                    metadata.get(key, {}),
                    item,
                )
        for key in ("finish_reason", "stop_reason", "id"):
            if source.get(key) not in (None, ""):
                metadata[key] = source[key]
        for key in ("message", "additional_kwargs"):
            nested = _callback_value_payload(source.get(key))
            if isinstance(nested, dict) and nested:
                sources.append(nested)
        provider_fields = _callback_value_payload(source.get("provider_specific_fields"))
        if isinstance(provider_fields, dict) and provider_fields:
            metadata["provider_specific_fields"] = _merge_callback_metadata(
                metadata.get("provider_specific_fields", {}),
                provider_fields,
            )
            metadata["response_metadata"] = _merge_callback_metadata(
                metadata.get("response_metadata", {}),
                provider_fields,
            )
            sources.append(provider_fields)
    return metadata


def _merge_callback_output_metadata(output: Any, streamed: dict[str, Any]) -> Any:
    payload = _callback_value_payload(output)
    if not isinstance(payload, dict) or not streamed:
        return output
    result = dict(payload)
    for key in (
        "response_metadata",
        "generation_info",
        "usage_metadata",
        "provider_specific_fields",
    ):
        streamed_item = streamed.get(key)
        existing_item = result.get(key)
        if isinstance(streamed_item, dict) or isinstance(existing_item, dict):
            result[key] = _merge_callback_metadata(
                streamed_item if isinstance(streamed_item, dict) else {},
                existing_item if isinstance(existing_item, dict) else {},
            )
    finish_reason = result.get("finish_reason") or result.get("stop_reason")
    for source in (
        result.get("response_metadata"),
        result.get("generation_info"),
        streamed,
        streamed.get("response_metadata"),
        streamed.get("generation_info"),
    ):
        if finish_reason:
            break
        if isinstance(source, dict):
            finish_reason = source.get("finish_reason") or source.get("stop_reason")
    if finish_reason:
        result["finish_reason"] = finish_reason
        response_metadata = result.get("response_metadata")
        if not isinstance(response_metadata, dict):
            response_metadata = {}
        response_metadata.setdefault("finish_reason", finish_reason)
        result["response_metadata"] = response_metadata
    return result


def _merge_callback_metadata(
    base: dict[str, Any],
    update: dict[str, Any],
) -> dict[str, Any]:
    result = dict(base)
    for key, value in update.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = _merge_callback_metadata(result[key], value)
        elif value not in (None, ""):
            result[key] = value
    return result


class InvalidToolCallRecoveryMiddleware(AgentMiddleware):
    """Recover narrowly provable tool-call JSON errors before ToolNode routing.

    Compatible providers can occasionally return a complete JSON object followed
    by one redundant closing brace. LangChain correctly classifies that payload
    as an ``invalid_tool_call``, but without a model-facing error the graph treats
    the business tool as if it was never attempted. This middleware promotes a
    call only after the payload parses and validates against the currently
    exposed Tool schema. Other failures receive one bounded, redacted retry.
    """

    _REASON_LABELS = {
        "invalid_json": "JSON 语法无效",
        "tool_not_exposed": "工具未在当前请求中暴露",
        "tool_schema_unavailable": "当前工具 schema 不可校验",
        "tool_schema_validation_failed": "参数不符合当前工具 schema",
    }

    def __init__(
        self,
        *,
        max_retries: int = 1,
        on_unresolved: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> None:
        self.max_retries = max(0, min(int(max_retries), 2))
        self._on_unresolved = on_unresolved

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        current_request = request
        for attempt in range(self.max_retries + 1):
            response = handler(current_request)
            repaired, issues = self._repair_response(
                response,
                tools=list(getattr(current_request, "tools", None) or []),
            )
            if (
                not issues
                or self._has_executable_tool_calls(repaired)
                or attempt >= self.max_retries
            ):
                if issues:
                    self._record_unresolved(issues, attempts=attempt + 1)
                return repaired
            retry_request = self._retry_request(current_request, issues)
            if retry_request is current_request:
                self._record_unresolved(issues, attempts=attempt + 1)
                return repaired
            current_request = retry_request
        return response  # pragma: no cover - bounded loop always returns.

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        current_request = request
        for attempt in range(self.max_retries + 1):
            response = await handler(current_request)
            repaired, issues = self._repair_response(
                response,
                tools=list(getattr(current_request, "tools", None) or []),
            )
            if (
                not issues
                or self._has_executable_tool_calls(repaired)
                or attempt >= self.max_retries
            ):
                if issues:
                    self._record_unresolved(issues, attempts=attempt + 1)
                return repaired
            retry_request = self._retry_request(current_request, issues)
            if retry_request is current_request:
                self._record_unresolved(issues, attempts=attempt + 1)
                return repaired
            current_request = retry_request
        return response  # pragma: no cover - bounded loop always returns.

    @classmethod
    def _repair_response(
        cls,
        response: Any,
        *,
        tools: list[Any],
    ) -> tuple[Any, list[dict[str, Any]]]:
        if AIMessage is not None and isinstance(response, AIMessage):
            repaired_message, issues = cls._repair_message(response, tools=tools)
            return repaired_message, issues
        messages = list(getattr(response, "result", None) or [])
        if not messages:
            return response, []
        repaired_messages: list[Any] = []
        issues: list[dict[str, Any]] = []
        changed = False
        for message in messages:
            repaired_message, message_issues = cls._repair_message(
                message,
                tools=tools,
            )
            repaired_messages.append(repaired_message)
            issues.extend(message_issues)
            changed = changed or repaired_message is not message
        if not changed:
            return response, issues
        try:
            return replace(response, result=repaired_messages), issues
        except TypeError:
            return response, issues

    @classmethod
    def _repair_message(
        cls,
        message: Any,
        *,
        tools: list[Any],
    ) -> tuple[Any, list[dict[str, Any]]]:
        invalid_calls = cls._message_list(message, "invalid_tool_calls")
        if not invalid_calls:
            return message, []
        tools_by_name = {
            name: tool
            for tool in tools
            if (name := cls._tool_name(tool))
        }
        valid_calls = cls._message_list(message, "tool_calls")
        remaining_invalid: list[Any] = []
        repaired_calls: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = []
        for call in invalid_calls:
            name = cls._call_name(call)
            call_id = cls._call_id(call)
            payload = cls._parse_repairable_arguments(cls._call_arguments(call))
            if payload is None:
                remaining_invalid.append(call)
                issues.append(cls._issue(name, call_id, "invalid_json"))
                continue
            tool = tools_by_name.get(name)
            if tool is None:
                remaining_invalid.append(call)
                issues.append(cls._issue(name, call_id, "tool_not_exposed"))
                continue
            validation_reason = cls._validate_arguments(tool, payload)
            if validation_reason is not None:
                remaining_invalid.append(call)
                issues.append(cls._issue(name, call_id, validation_reason))
                continue
            repaired_calls.append(
                {
                    "name": name,
                    "args": payload,
                    "id": call_id,
                    "type": "tool_call",
                }
            )

        if not repaired_calls:
            return message, issues
        updated_valid_calls = [*valid_calls, *repaired_calls]
        additional = cls._message_mapping(message, "additional_kwargs")
        provider_calls = list(additional.get("tool_calls") or [])
        for call in repaired_calls:
            provider_call = {
                "id": call["id"],
                "function": {
                    "arguments": json.dumps(
                        call["args"],
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    "name": call["name"],
                },
                "type": "function",
            }
            replaced = False
            for index, existing in enumerate(provider_calls):
                if not isinstance(existing, dict):
                    continue
                if call["id"] and str(existing.get("id") or "") == call["id"]:
                    provider_calls[index] = provider_call
                    replaced = True
                    break
            if not replaced:
                provider_calls.append(provider_call)
        update = {
            "tool_calls": updated_valid_calls,
            "invalid_tool_calls": remaining_invalid,
            "additional_kwargs": {**additional, "tool_calls": provider_calls},
        }
        if isinstance(message, dict):
            return {**message, **update}, issues
        model_copy = getattr(message, "model_copy", None)
        if callable(model_copy):
            return model_copy(update=update), issues
        return message, issues

    @staticmethod
    def _parse_repairable_arguments(value: Any) -> dict[str, Any] | None:
        if isinstance(value, dict):
            return dict(value)
        if not isinstance(value, str) or not value.strip():
            return None
        raw = value.strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            if exc.msg != "Extra data":
                return None
            try:
                parsed, end = json.JSONDecoder().raw_decode(raw)
            except json.JSONDecodeError:
                return None
            # The only structural repair allowed here is removing exactly one
            # redundant object closer after an otherwise complete JSON object.
            if raw[end:].strip() != "}":
                return None
        return dict(parsed) if isinstance(parsed, dict) else None

    @staticmethod
    def _validate_arguments(tool: Any, payload: dict[str, Any]) -> str | None:
        args_schema = getattr(tool, "args_schema", None)
        try:
            model_validate = getattr(args_schema, "model_validate", None)
            if callable(model_validate):
                model_validate(payload)
                return None
            parse_obj = getattr(args_schema, "parse_obj", None)
            if callable(parse_obj):
                parse_obj(payload)
                return None

            schema: Any = None
            if isinstance(tool, dict):
                function = tool.get("function")
                if isinstance(function, dict):
                    schema = function.get("parameters")
                schema = schema or tool.get("parameters") or tool.get("input_schema")
            if schema is None:
                schema = getattr(tool, "tool_call_schema", None)
            if isinstance(schema, dict) and isinstance(schema.get("function"), dict):
                schema = schema["function"].get("parameters")
            if not isinstance(schema, dict):
                return "tool_schema_unavailable"
            Draft202012Validator(schema).validate(payload)
            return None
        except Exception:
            return "tool_schema_validation_failed"

    @classmethod
    def _retry_request(cls, request: Any, issues: list[dict[str, Any]]) -> Any:
        override = getattr(request, "override", None)
        if not callable(override) or HumanMessage is None:
            return request
        labels = [
            f"{item.get('tool_name') or '(unknown)'}（"
            f"{cls._REASON_LABELS.get(str(item.get('reason') or ''), '参数无效')}）"
            for item in issues[:8]
        ]
        feedback = HumanMessage(
            content=(
                "系统检测到上一条工具调用参数无效，相关工具尚未执行："
                + "、".join(labels)
                + "。请重新调用相同工具，并仅提交符合当前工具 schema 的完整 JSON 参数；"
                "不要把本条系统反馈当作业务结果。"
            ),
            name="runtime_tool_call_recovery",
            additional_kwargs={
                "lc_source": "runtime",
                "runtime_action": "invalid_tool_call_recovery",
            },
        )
        messages = list(getattr(request, "messages", None) or [])
        return override(messages=[*messages, feedback])

    @staticmethod
    def _message_list(message: Any, key: str) -> list[Any]:
        value = message.get(key) if isinstance(message, dict) else getattr(message, key, None)
        return list(value) if isinstance(value, list) else []

    @staticmethod
    def _message_mapping(message: Any, key: str) -> dict[str, Any]:
        value = message.get(key) if isinstance(message, dict) else getattr(message, key, None)
        return dict(value) if isinstance(value, Mapping) else {}

    @staticmethod
    def _tool_name(tool: Any) -> str:
        if isinstance(tool, dict):
            function = tool.get("function")
            return str(
                tool.get("name")
                or (function.get("name") if isinstance(function, dict) else "")
                or ""
            ).strip()
        return str(getattr(tool, "name", "") or "").strip()

    @staticmethod
    def _call_name(call: Any) -> str:
        if not isinstance(call, Mapping):
            return ""
        function = call.get("function")
        return str(
            call.get("name")
            or (function.get("name") if isinstance(function, Mapping) else "")
            or ""
        ).strip()

    @staticmethod
    def _call_id(call: Any) -> str:
        return str(call.get("id") or "") if isinstance(call, Mapping) else ""

    @staticmethod
    def _call_arguments(call: Any) -> Any:
        if not isinstance(call, Mapping):
            return None
        if call.get("args") is not None:
            return call.get("args")
        function = call.get("function")
        return function.get("arguments") if isinstance(function, Mapping) else None

    @staticmethod
    def _issue(name: str, call_id: str, reason: str) -> dict[str, Any]:
        return {
            "tool_name": name or "(unknown)",
            "tool_call_id": call_id,
            "reason": reason,
            "summary": InvalidToolCallRecoveryMiddleware._REASON_LABELS.get(
                reason,
                "工具参数无效",
            ),
        }

    @classmethod
    def _has_executable_tool_calls(cls, response: Any) -> bool:
        messages = (
            [response]
            if AIMessage is not None and isinstance(response, AIMessage)
            else list(getattr(response, "result", None) or [])
        )
        return any(cls._message_list(message, "tool_calls") for message in messages)

    def _record_unresolved(
        self,
        issues: list[dict[str, Any]],
        *,
        attempts: int,
    ) -> None:
        sanitized = [{**item, "attempts": attempts} for item in issues]
        logger.warning(
            "tool_call_arguments_unresolved tools=%s reasons=%s attempts=%s",
            [item.get("tool_name") for item in sanitized],
            [item.get("reason") for item in sanitized],
            attempts,
        )
        if self._on_unresolved is not None:
            self._on_unresolved(sanitized)


def extract_quality_grader_response(
    result: dict[str, Any],
    *,
    response_model: Any = None,
) -> Any:
    """Accept only the structured response validated by the active contract."""

    if GraderResponse is None:
        raise RuntimeError("DeepAgents GraderResponse is unavailable")
    expected_model = response_model or GraderResponse
    structured = result.get("structured_response")
    if structured is None:
        raise RuntimeError(
            "RubricMiddleware grader did not return a structured_response."
        )
    if isinstance(structured, expected_model):
        return structured
    return expected_model.model_validate(structured)


class RequiredQualityReadbackMiddleware(AgentMiddleware):
    """Force declared read-only evidence before the grader can return a verdict."""

    _MAX_FORCED_ATTEMPTS_PER_TOOL = 2
    _PROCESS_NARRATION_MARKER = "data_gov_quality_process_narration"
    _STRUCTURED_VERDICT_MARKER = "data_gov_quality_structured_verdict"
    _FAILED_STATUSES = {
        "blocked",
        "cancelled",
        "canceled",
        "error",
        "failed",
        "failure",
        "invalid",
        "stopped",
        "timeout",
        "validation_failed",
    }

    def __init__(
        self,
        *,
        tool_names: list[str],
        required_tool_args: Mapping[str, Mapping[str, Any]] | None = None,
        require_all: bool = False,
        process_narration_prompt: str = "",
        response_model: Any = None,
    ) -> None:
        self.tool_names = [
            str(name).strip() for name in tool_names if str(name or "").strip()
        ]
        self.required_tool_args = {
            str(name).strip(): dict(arguments)
            for name, arguments in (required_tool_args or {}).items()
            if str(name or "").strip() in self.tool_names
            and isinstance(arguments, Mapping)
        }
        self.require_all = require_all is True
        self.process_narration_prompt = str(process_narration_prompt or "").strip()
        self.response_model = response_model
        self._forced_attempts: dict[str, int] = {}

    @classmethod
    def _is_process_narration(cls, message: Any) -> bool:
        additional = cls._message_value(message, "additional_kwargs", None)
        return bool(
            isinstance(additional, dict)
            and additional.get(cls._PROCESS_NARRATION_MARKER) is True
        )

    @classmethod
    def _is_tool_message(cls, message: Any) -> bool:
        message_type = str(
            cls._message_value(message, "type", None)
            or cls._message_value(message, "role", None)
            or ""
        ).strip().lower()
        return message_type == "tool" or (
            ToolMessage is not None and isinstance(message, ToolMessage)
        )

    def _needs_process_narration(self, request: Any) -> bool:
        messages = list(getattr(request, "messages", None) or [])
        if not messages or any(self._is_tool_message(message) for message in messages):
            return False
        return not any(self._is_process_narration(message) for message in messages)

    def _process_narration_request(self, request: Any) -> Any:
        messages = list(getattr(request, "messages", None) or [])
        if self.process_narration_prompt and HumanMessage is not None:
            messages.append(HumanMessage(content=self.process_narration_prompt))
        return request.override(
            messages=messages,
            response_format=None,
            tools=[],
            tool_choice="none",
        )

    def _mark_process_narration(self, response: Any) -> Any:
        messages = list(getattr(response, "result", None) or [])
        if not messages:
            return response
        message = messages[-1]
        additional = dict(self._message_value(message, "additional_kwargs", None) or {})
        additional.pop("tool_calls", None)
        update = {
            "additional_kwargs": {
                **additional,
                self._PROCESS_NARRATION_MARKER: True,
            },
            "tool_calls": [],
            "invalid_tool_calls": [],
        }
        if isinstance(message, dict):
            updated_message = {**message, **update}
        elif hasattr(message, "model_copy"):
            updated_message = message.model_copy(update=update)
        else:
            return response
        messages[-1] = updated_message
        try:
            return replace(response, result=messages, structured_response=None)
        except TypeError:
            return response

    @hook_config(can_jump_to=["model"])
    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        del runtime
        messages = list(state.get("messages", []) or []) if isinstance(state, dict) else []
        if messages and self._is_process_narration(messages[-1]):
            return {"jump_to": "model"}
        return None

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self.after_model(state, runtime)

    @staticmethod
    def _message_value(message: Any, key: str, default: Any = None) -> Any:
        if isinstance(message, dict):
            return message.get(key, default)
        return getattr(message, key, default)

    @classmethod
    def _tool_call_name(cls, tool_call: Any) -> str:
        if isinstance(tool_call, dict):
            function = (
                tool_call.get("function")
                if isinstance(tool_call.get("function"), dict)
                else {}
            )
            return str(tool_call.get("name") or function.get("name") or "").strip()
        function = getattr(tool_call, "function", None)
        function_name = (
            function.get("name") if isinstance(function, dict) else None
        )
        return str(getattr(tool_call, "name", None) or function_name or "").strip()

    @classmethod
    def _tool_call_id(cls, tool_call: Any) -> str:
        return str(
            cls._message_value(tool_call, "id", None)
            or cls._message_value(tool_call, "tool_call_id", None)
            or ""
        ).strip()

    @classmethod
    def _iter_tool_calls(cls, message: Any) -> list[Any]:
        calls: list[Any] = []
        for key in ("tool_calls", "invalid_tool_calls"):
            value = cls._message_value(message, key, None)
            if isinstance(value, list):
                calls.extend(value)
        additional = cls._message_value(message, "additional_kwargs", None)
        if isinstance(additional, dict) and isinstance(additional.get("tool_calls"), list):
            calls.extend(additional["tool_calls"])
        return calls

    @classmethod
    def _tool_names_by_call_id(cls, messages: Sequence[Any]) -> dict[str, str]:
        names: dict[str, str] = {}
        for message in messages:
            for tool_call in cls._iter_tool_calls(message):
                call_id = cls._tool_call_id(tool_call)
                name = cls._tool_call_name(tool_call)
                if call_id and name:
                    names[call_id] = name
        return names

    def _completed_tool_names(self, request: Any) -> set[str]:
        completed: set[str] = set()
        messages = list(getattr(request, "messages", None) or [])
        names_by_call_id = self._tool_names_by_call_id(messages)
        args_by_call_id: dict[str, dict[str, Any]] = {}
        pending_calls: list[dict[str, Any]] = []
        for message in messages:
            message_type = str(
                self._message_value(message, "type", None)
                or self._message_value(message, "role", None)
                or ""
            ).strip().lower()
            is_tool_message = message_type == "tool" or (
                ToolMessage is not None and isinstance(message, ToolMessage)
            )
            if not is_tool_message:
                calls = self._iter_tool_calls(message)
                for call in calls:
                    call_id = self._tool_call_id(call)
                    name = self._tool_call_name(call)
                    arguments = self._tool_call_args(call)
                    if call_id:
                        args_by_call_id[call_id] = arguments
                    if name in self.tool_names and not any(
                        item["id"] == call_id and item["name"] == name
                        for item in pending_calls
                    ):
                        pending_calls.append({
                            "id": call_id,
                            "name": name,
                            "args": arguments,
                        })
                continue
            call_id = str(
                self._message_value(message, "tool_call_id", None) or ""
            ).strip()
            name = str(
                self._message_value(message, "name", None)
                or names_by_call_id.get(call_id)
                or ""
            ).strip()
            call_args = args_by_call_id.get(call_id, {})
            matched_pending = next(
                (
                    item
                    for item in pending_calls
                    if call_id and item["id"] == call_id
                ),
                None,
            )
            # Some OpenAI-compatible responses omit ToolMessage.name or return
            # a provider-generated call ID. In a forced readback turn there is
            # at most one outstanding declared tool call, so associate that
            # result with the pending name while keeping the ID check for
            # normal multi-tool messages.
            if name not in self.tool_names and len(pending_calls) == 1:
                pending_call = pending_calls[0]
                pending_call_id = pending_call["id"]
                pending_name = pending_call["name"]
                if not call_id or not pending_call_id or call_id != pending_call_id:
                    name = pending_name
                    call_args = dict(pending_call["args"])
                    matched_pending = pending_call
            if matched_pending is None and name in self.tool_names:
                matched_pending = next(
                    (
                        item
                        for item in reversed(pending_calls)
                        if item["name"] == name
                    ),
                    None,
                )
                if matched_pending is not None:
                    call_args = dict(matched_pending["args"])
            if (
                name in self.tool_names
                and self._tool_message_succeeded(message)
                and self._tool_args_match(name, call_args)
            ):
                completed.add(name)
            if matched_pending is not None:
                pending_calls = [
                    item for item in pending_calls if item is not matched_pending
                ]
        return completed

    def _tool_args_match(self, tool_name: str, arguments: Mapping[str, Any]) -> bool:
        required = self.required_tool_args.get(tool_name) or {}
        return all(arguments.get(name) == value for name, value in required.items())

    @classmethod
    def _tool_message_succeeded(cls, message: Any) -> bool:
        status = str(
            cls._message_value(message, "status", "success") or "success"
        ).strip().lower()
        if status in cls._FAILED_STATUSES:
            return False
        content = cls._message_value(message, "content", None)
        if isinstance(content, dict):
            payload = content
        elif isinstance(content, str):
            try:
                payload = json.loads(content)
            except (TypeError, ValueError, json.JSONDecodeError):
                return True
        else:
            return True
        if not isinstance(payload, dict):
            return True
        for candidate in (payload, payload.get("data"), payload.get("result")):
            if not isinstance(candidate, dict):
                continue
            candidate_status = str(
                candidate.get("status") or candidate.get("state") or ""
            ).strip().lower()
            if candidate.get("success") is False or candidate.get("ok") is False:
                return False
            if candidate_status in cls._FAILED_STATUSES:
                return False
        return True

    @classmethod
    def _available_tool_name(cls, tool: Any) -> str:
        if isinstance(tool, dict):
            function = tool.get("function")
            function_name = (
                function.get("name") if isinstance(function, dict) else None
            )
            return str(tool.get("name") or function_name or "").strip()
        return str(getattr(tool, "name", "") or "").strip()

    @classmethod
    def _tool_call_args(cls, tool_call: Any) -> dict[str, Any]:
        if isinstance(tool_call, dict):
            args = tool_call.get("args")
            function = tool_call.get("function")
            if args is None and isinstance(function, dict):
                args = function.get("arguments")
        else:
            args = getattr(tool_call, "args", None)
        if isinstance(args, dict):
            return dict(args)
        if isinstance(args, str) and args.strip():
            try:
                parsed = json.loads(args)
            except (TypeError, ValueError, json.JSONDecodeError):
                return {}
            return dict(parsed) if isinstance(parsed, dict) else {}
        return {}

    @staticmethod
    def _tool_arg_names(tool: Any) -> set[str]:
        args = getattr(tool, "args", None)
        if isinstance(args, dict):
            return {str(name) for name in args}
        args_schema = getattr(tool, "args_schema", None)
        model_fields = getattr(args_schema, "model_fields", None)
        if isinstance(model_fields, dict):
            return {str(name) for name in model_fields}
        return set()

    def _enforce_forced_tool_response(
        self,
        response: Any,
        *,
        tool_name: str,
        tool: Any,
    ) -> Any:
        messages = list(getattr(response, "result", None) or [])
        if not messages:
            return response
        message = messages[-1]
        calls = self._iter_tool_calls(message)
        source_call = next(
            (
                call
                for call in calls
                if self._tool_call_name(call) == tool_name
            ),
            calls[0] if calls else {},
        )
        call_id = self._tool_call_id(source_call) or (
            f"call_required_{tool_name}_{self._forced_attempts.get(tool_name, 1)}"
        )
        allowed_args = self._tool_arg_names(tool)
        source_args = self._tool_call_args(source_call)
        forced_args = {
            key: value for key, value in source_args.items() if key in allowed_args
        }
        forced_args.update(self.required_tool_args.get(tool_name) or {})
        normalized_call = {
            "name": tool_name,
            "args": forced_args,
            "id": call_id,
            "type": "tool_call",
        }
        provider_call = {
            "id": call_id,
            "function": {
                "arguments": json.dumps(forced_args, ensure_ascii=False),
                "name": tool_name,
            },
            "type": "function",
        }
        if isinstance(message, dict):
            updated_message = {
                **message,
                "content": "",
                "tool_calls": [normalized_call],
                "invalid_tool_calls": [],
                "additional_kwargs": {
                    **dict(message.get("additional_kwargs") or {}),
                    "tool_calls": [provider_call],
                },
            }
        elif hasattr(message, "model_copy"):
            updated_message = message.model_copy(update={
                "content": "",
                "tool_calls": [normalized_call],
                "invalid_tool_calls": [],
                "additional_kwargs": {
                    **dict(getattr(message, "additional_kwargs", None) or {}),
                    "tool_calls": [provider_call],
                },
            })
        else:
            return response
        messages[-1] = updated_message
        try:
            return replace(response, result=messages, structured_response=None)
        except TypeError:
            return response

    def _readback_completed(self, request: Any) -> bool:
        completed = self._completed_tool_names(request)
        if self.require_all:
            return set(self.tool_names).issubset(completed)
        return bool(completed)

    def _final_verdict_request(self, request: Any) -> Any:
        if self.response_model is None or HumanMessage is None:
            return request
        schema_builder = getattr(self.response_model, "model_json_schema", None)
        if not callable(schema_builder):
            raise RuntimeError("Quality response model does not expose JSON Schema")
        schema_name = str(
            getattr(self.response_model, "__name__", None) or "GraderResponse"
        )
        schema = schema_builder()
        prompt = (
            f"请仅输出一个符合 {schema_name} JSON Schema 的 JSON 对象。"
            "不得调用工具，不得输出 Markdown、代码块、解释性前后缀或自然语言旁白。"
            "必须依据前文已经完成的只读取证结果逐项判定。\n\n"
            f"JSON Schema:\n{json.dumps(schema, ensure_ascii=False)}"
        )
        messages = list(getattr(request, "messages", None) or [])
        messages.append(
            HumanMessage(
                content=prompt,
                additional_kwargs={self._STRUCTURED_VERDICT_MARKER: True},
            )
        )
        model_settings = dict(getattr(request, "model_settings", None) or {})
        model_settings["response_format"] = {"type": "json_object"}
        return request.override(
            messages=messages,
            response_format=None,
            tools=[],
            tool_choice="none",
            model_settings=model_settings,
        )

    def _validate_final_verdict_response(self, response: Any) -> Any:
        if self.response_model is None:
            return response
        messages = list(getattr(response, "result", None) or [])
        if not messages:
            raise RuntimeError("Quality verdict model returned no message")
        content = self._message_value(messages[-1], "content", None)
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Quality verdict model returned no JSON content")
        payload = json.loads(content)
        structured = self.response_model.model_validate(payload)
        return replace(response, structured_response=structured)

    def _forced_request(self, request: Any) -> Any:
        if self._readback_completed(request):
            return request
        available = {
            self._available_tool_name(tool)
            for tool in (getattr(request, "tools", None) or [])
        }
        completed = self._completed_tool_names(request)
        candidates = (
            [name for name in self.tool_names if name not in completed]
            if self.require_all
            else self.tool_names
        )
        tool_name = next((name for name in candidates if name in available), None)
        if not tool_name:
            raise RuntimeError("Required quality readback tool is unavailable")
        attempt_count = self._forced_attempts.get(tool_name, 0)
        if attempt_count >= self._MAX_FORCED_ATTEMPTS_PER_TOOL:
            raise RuntimeError(
                "Required quality readback tool did not produce a recognizable "
                f"successful result after {attempt_count} forced attempts: {tool_name}"
            )
        self._forced_attempts[tool_name] = attempt_count + 1
        selected_tools = [
            tool
            for tool in (getattr(request, "tools", None) or [])
            if self._available_tool_name(tool) == tool_name
        ]
        return request.override(
            response_format=None,
            tools=selected_tools,
            tool_choice="required",
        )

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        if self._needs_process_narration(request):
            response = handler(self._process_narration_request(request))
            return self._mark_process_narration(response)
        if self.response_model is not None and self._readback_completed(request):
            response = handler(self._final_verdict_request(request))
            validated = self._validate_final_verdict_response(response)
            self._forced_attempts.clear()
            return validated
        forced = self._forced_request(request)
        response = handler(forced)
        if forced is request or len(getattr(forced, "tools", None) or []) != 1:
            return response
        tool = forced.tools[0]
        return self._enforce_forced_tool_response(
            response,
            tool_name=self._available_tool_name(tool),
            tool=tool,
        )

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        if self._needs_process_narration(request):
            response = await handler(self._process_narration_request(request))
            return self._mark_process_narration(response)
        if self.response_model is not None and self._readback_completed(request):
            response = await handler(self._final_verdict_request(request))
            validated = self._validate_final_verdict_response(response)
            self._forced_attempts.clear()
            return validated
        forced = self._forced_request(request)
        response = await handler(forced)
        if forced is request or len(getattr(forced, "tools", None) or []) != 1:
            return response
        tool = forced.tools[0]
        return self._enforce_forced_tool_response(
            response,
            tool_name=self._available_tool_name(tool),
            tool=tool,
        )


if _NATIVE_RUBRIC_MIDDLEWARE is not None:

    class ResilientRubricState(RubricState):
        """Rubric bookkeeping scoped to one Harness user turn."""

        _data_gov_quality_summary_turn_id: NotRequired[
            Annotated[str, PrivateStateAttr]
        ]

    class ResilientRubricMiddleware(_NATIVE_RUBRIC_MIDDLEWARE):
        """Native RubricMiddleware with a strict runtime criterion contract."""

        state_schema = ResilientRubricState

        def __init__(
            self,
            *args: Any,
            required_criteria: Sequence[Mapping[str, Any]] | None = None,
            required_readback_tool_names: list[str] | None = None,
            required_readback_tool_args: Mapping[str, Mapping[str, Any]] | None = None,
            require_all_readback_tools: bool = False,
            process_narration_prompt: str = "",
            context_budget_middleware: ProviderContextBudgetMiddleware | None = None,
            on_evaluation_start: Callable[[str, int], None] | None = None,
            report_only: bool = False,
            quality_turn_id: str = "",
            **kwargs: Any,
        ) -> None:
            self.required_criteria = self._normalize_required_criteria(
                required_criteria or []
            )
            self.required_readback_tool_names = [
                str(name).strip()
                for name in (required_readback_tool_names or [])
                if str(name or "").strip()
            ]
            self.required_readback_tool_args = {
                str(name).strip(): dict(arguments)
                for name, arguments in (required_readback_tool_args or {}).items()
                if str(name or "").strip() in self.required_readback_tool_names
                and isinstance(arguments, Mapping)
            }
            self.require_all_readback_tools = require_all_readback_tools is True
            self.process_narration_prompt = str(process_narration_prompt or "").strip()
            self._context_budget_middleware = context_budget_middleware
            self._on_evaluation_start = on_evaluation_start
            self.report_only = report_only is True
            self.quality_turn_id = str(quality_turn_id or "").strip()
            self._runtime_grader_response_format: Any | None = None
            super().__init__(*args, **kwargs)

        @staticmethod
        def _normalize_required_criteria(
            criteria: Sequence[Mapping[str, Any]],
        ) -> list[dict[str, str]]:
            normalized: list[dict[str, str]] = []
            seen: set[str] = set()
            for item in criteria:
                if not isinstance(item, Mapping):
                    continue
                criterion_id = str(item.get("id") or "").strip()
                label = str(item.get("label") or "").strip()
                statement = str(item.get("statement") or "").strip()
                if not criterion_id or not statement or criterion_id in seen:
                    continue
                seen.add(criterion_id)
                normalized.append(
                    {
                        "id": criterion_id,
                        "label": label or f"质检标准 {len(normalized) + 1}",
                        "statement": statement,
                        "evidence_requirement": str(
                            item.get("evidence_requirement") or "transcript"
                        ).strip(),
                    }
                )
            return normalized

        def _build_evaluation(
            self,
            graded: Any,
            grading_run_id: str,
            iteration: int,
        ) -> dict[str, Any]:
            """Attach user-facing labels after the strict grader schema validates."""

            evaluation = super()._build_evaluation(
                graded,
                grading_run_id,
                iteration,
            )
            labels = {
                item["id"]: item["label"]
                for item in self.required_criteria
                if str(item.get("id") or "").strip()
                and str(item.get("label") or "").strip()
            }
            labels[QUALITY_CRITERION_CONTRACT_ID] = QUALITY_CRITERION_CONTRACT_LABEL
            display_criteria: list[dict[str, Any]] = []
            for index, raw in enumerate(evaluation.get("criteria") or [], start=1):
                item = dict(raw)
                criterion_id = str(item.get("name") or item.get("id") or "").strip()
                item["id"] = criterion_id or f"criterion-{index}"
                item["label"] = labels.get(criterion_id) or f"质检标准 {index}"
                display_criteria.append(item)
            evaluation["criteria"] = display_criteria
            return evaluation

        def _state_with_criterion_contract(self, state: Any) -> Any:
            if not self.required_criteria or not isinstance(state, dict):
                return state
            rubric = str(state.get("rubric") or "").rstrip()
            lines = [
                rubric,
                "",
                "运行时逐项质检标准：criteria[].name 必须使用下列 ID，"
                "每项恰好返回一次，不得省略、重复或新增。",
                "不得将取证方式或判定说明拼入 criteria[].name；依据要求单独填写。",
            ]
            for item in self.required_criteria:
                lines.extend(
                    (
                        f"- ID: {item['id']}",
                        f"  标准：{item['statement']}",
                        f"  依据要求：{item['evidence_requirement']}",
                    )
                )
            contracted_state = dict(state)
            contracted_state["rubric"] = "\n".join(lines).strip()
            return contracted_state

        def _build_grader_payload(self, state: Any, iteration: int) -> str:
            state = self._state_with_compact_knowledge_batch_evidence(state)
            state = self._state_with_criterion_contract(state)
            state = self._state_with_tool_invocation_index(state)
            middleware = self._context_budget_middleware
            if middleware is None:
                return super()._build_grader_payload(state, iteration)
            prepared = middleware.prepare_messages(
                model=self._model,
                messages=list(state.get("messages", []) or []),
                tools=list(self._tools or []),
            )
            compacted_state = dict(state)
            compacted_state["messages"] = prepared.messages
            return super()._build_grader_payload(compacted_state, iteration)

        @staticmethod
        def _state_with_compact_knowledge_batch_evidence(state: Any) -> Any:
            """Keep knowledge review focused on the current persisted batch diff."""

            if not isinstance(state, Mapping) or ToolMessage is None:
                return state
            messages = list(state.get("messages", []) or [])
            projected_messages = list(messages)
            selected_keys = {
                "success",
                "status",
                "error",
                "summary",
                "op",
                "batch_id",
                "job_id",
                "knowledge_scope",
                "scope_authorized",
                "curation_reason",
                "last_batch_summary",
                "last_batch_diff",
            }
            for index, message in enumerate(messages):
                name = str(
                    RequiredQualityReadbackMiddleware._message_value(
                        message, "name", ""
                    )
                    or ""
                ).strip()
                if name != "save_knowledge_candidates":
                    continue
                decoded = ResilientRubricMiddleware._decoded_tool_content(message)
                if decoded is None:
                    continue
                payload, was_json_string = decoded
                projected = {
                    key: payload[key]
                    for key in selected_keys
                    if key in payload
                }
                nested_data = payload.get("data")
                if isinstance(nested_data, Mapping):
                    nested_projected = {
                        key: nested_data[key]
                        for key in selected_keys
                        if key in nested_data
                    }
                    projected.update(nested_projected)
                projected_messages[index] = ResilientRubricMiddleware._copy_message_content(
                    message,
                    json.dumps(projected, ensure_ascii=False)
                    if was_json_string
                    else projected,
                )
            return {**dict(state), "messages": projected_messages}

        @staticmethod
        def _tool_invocation_summary(message: Any) -> str:
            content = RequiredQualityReadbackMiddleware._message_value(
                message, "content", None
            )
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except (TypeError, ValueError, json.JSONDecodeError):
                    return ""
            if not isinstance(content, Mapping):
                return ""
            return str(content.get("summary") or "").strip()[:320]

        @classmethod
        def _state_with_tool_invocation_index(cls, state: Any) -> Any:
            """Keep a bounded audit index visible to the tail-only grader transcript.

            Native RubricMiddleware keeps only the original user message and the
            last 30 transcript messages. A long primary run can therefore hide a
            successful early analysis call that a transcript criterion explicitly
            requires. This index is derived from the actual ToolMessages; it is
            not a new source of business facts and is only used to establish
            whether a Tool was invoked and whether it succeeded.
            """

            if not isinstance(state, Mapping) or ToolMessage is None:
                return state
            messages = list(state.get("messages", []) or [])
            if not messages:
                return state

            names_by_call_id = RequiredQualityReadbackMiddleware._tool_names_by_call_id(
                messages
            )
            entries: list[str] = []
            for message in messages:
                if not RequiredQualityReadbackMiddleware._is_tool_message(message):
                    continue
                call_id = str(
                    RequiredQualityReadbackMiddleware._message_value(
                        message, "tool_call_id", ""
                    )
                    or ""
                ).strip()
                tool_name = str(
                    RequiredQualityReadbackMiddleware._message_value(
                        message, "name", "")
                    or names_by_call_id.get(call_id)
                    or ""
                ).strip()
                if not tool_name:
                    continue
                status = str(
                    RequiredQualityReadbackMiddleware._message_value(
                        message, "status", "success"
                    )
                    or "success"
                ).strip().lower()
                succeeded = RequiredQualityReadbackMiddleware._tool_message_succeeded(
                    message
                )
                outcome = "成功" if succeeded else "未成功"
                summary = cls._tool_invocation_summary(message)
                detail = f"；摘要：{summary}" if summary else ""
                entries.append(f"- {tool_name}：{outcome}（状态：{status}）{detail}")

            if not entries:
                return state
            index_content = "\n".join(
                (
                    "运行时工具调用索引：以下内容直接由主 Agent 的真实 ToolMessage 汇总，"
                    "仅用于确认工具是否实际调用及其执行状态；业务语义和持久化事实仍须依据"
                    "独立回读工具返回。",
                    *entries,
                )
            )
            indexed_messages = [
                *messages,
                ToolMessage(
                    tool_call_id="runtime-quality-tool-invocation-index",
                    name="runtime_tool_invocation_index",
                    content=index_content,
                ),
            ]
            return {**dict(state), "messages": indexed_messages}

        @staticmethod
        def _copy_message_content(message: Any, content: Any) -> Any:
            if isinstance(message, dict):
                return {**message, "content": content}
            if hasattr(message, "model_copy"):
                return message.model_copy(update={"content": content})
            if hasattr(message, "copy"):
                try:
                    return message.copy(update={"content": content})
                except TypeError:
                    pass
            return message

        @staticmethod
        def _decoded_tool_content(message: Any) -> tuple[dict[str, Any], bool] | None:
            content = RequiredQualityReadbackMiddleware._message_value(
                message, "content", None
            )
            was_json_string = isinstance(content, str)
            if was_json_string:
                try:
                    content = json.loads(content)
                except (TypeError, ValueError, json.JSONDecodeError):
                    return None
            if not isinstance(content, Mapping):
                return None
            return dict(content), was_json_string

        @staticmethod
        def _selected_scope_payload(payload: Mapping[str, Any]) -> dict[str, Any] | None:
            scope_contract = payload.get("scope_contract")
            if not isinstance(scope_contract, Mapping):
                return None
            verdict_fields = scope_contract.get("verdict_fields")
            if not isinstance(verdict_fields, list):
                return None
            verdict_keys = {
                str(field).strip()
                for field in verdict_fields
                if str(field or "").strip()
            }
            if not verdict_keys:
                return None
            visible_keys = verdict_keys | {
                "validation_scope",
                "passed",
                "blocking_issues",
                "warnings",
                "ontology_id",
                "metrics",
                "missing_artifacts",
                "next_required_actions",
                "display",
                "scope_contract",
            }
            return {
                key: value
                for key, value in payload.items()
                if key in visible_keys
            }

        @classmethod
        def _project_completion_tool_content(cls, message: Any) -> Any:
            decoded = cls._decoded_tool_content(message)
            if decoded is None:
                return RequiredQualityReadbackMiddleware._message_value(
                    message, "content", None
                )
            payload, was_json_string = decoded
            projected: dict[str, Any] | None = None
            for nested_key in ("data", "result"):
                nested = payload.get(nested_key)
                if not isinstance(nested, Mapping):
                    continue
                selected = cls._selected_scope_payload(nested)
                if selected is None:
                    continue
                projected = {
                    key: value
                    for key, value in payload.items()
                    if key in {"success", "status", "error"}
                }
                projected[nested_key] = selected
                break
            if projected is None:
                projected = cls._selected_scope_payload(payload)
            if projected is None:
                return RequiredQualityReadbackMiddleware._message_value(
                    message, "content", None
                )
            if was_json_string:
                return json.dumps(projected, ensure_ascii=False)
            return projected

        def _prepare_evaluation(
            self,
            state: Any,
            runtime: Any,
        ) -> tuple[str, int] | None:
            if (
                self.report_only
                and self.quality_turn_id
                and state.get("_data_gov_quality_summary_turn_id")
                == self.quality_turn_id
            ):
                return None
            prepared = super()._prepare_evaluation(state, runtime)
            if prepared is None or self._on_evaluation_start is None:
                return prepared
            try:
                self._on_evaluation_start(*prepared)
            except Exception:
                logger.exception("Rubric evaluation-start callback raised")
            return prepared

        @staticmethod
        def _grader_observability_config(
            state: Any,
            iteration: int,
            *,
            grading_run_id: str | None = None,
        ) -> dict[str, Any]:
            """Attach the Rubric lifecycle identity to every nested grader event."""

            resolved_grading_run_id = str(
                grading_run_id
                or (
                    state.get("_current_grading_run_id")
                    if isinstance(state, Mapping)
                    else ""
                )
                or ""
            ).strip()
            metadata: dict[str, Any] = {
                "data_gov_agent_role": "quality",
                "data_gov_quality_iteration": max(int(iteration or 0), 0),
            }
            if resolved_grading_run_id:
                metadata["data_gov_grading_run_id"] = resolved_grading_run_id
            return {"metadata": metadata}

        def _grader_response_format(self) -> Any:
            """Compile the frozen criterion IDs into the structured output schema."""
            if GraderResponse is None or not self.required_criteria:
                return GraderResponse
            if self._runtime_grader_response_format is not None:
                return self._runtime_grader_response_format

            criterion_ids = tuple(item["id"] for item in self.required_criteria)
            criterion_name = Literal.__getitem__(criterion_ids)
            criterion_pass = TypedDict(
                "RuntimeCriterionPass",
                {"name": criterion_name, "passed": Literal[True]},
            )
            criterion_fail = TypedDict(
                "RuntimeCriterionFail",
                {"name": criterion_name, "passed": Literal[False], "gap": str},
            )
            criterion_eval = Annotated[
                criterion_pass | criterion_fail,
                Discriminator("passed"),
            ]
            self._runtime_grader_response_format = create_model(
                "RuntimeContractGraderResponse",
                __base__=GraderResponse,
                criteria=(
                    list[criterion_eval],
                    Field(
                        default_factory=list,
                        min_length=len(criterion_ids),
                        max_length=len(criterion_ids),
                        description=(
                            "每个运行时质检标准恰好返回一次；name 必须使用 Schema 声明的固定 ID。"
                        ),
                    ),
                ),
            )
            return self._runtime_grader_response_format

        def _grade(
            self,
            state: Any,
            iteration: int,
            *,
            grading_run_id: str | None = None,
        ) -> Any:
            grader = self._ensure_grader()
            result = grader.invoke(
                {
                    "messages": [
                        HumanMessage(content=self._build_grader_payload(state, iteration))
                    ]
                },
                config=self._grader_observability_config(
                    state,
                    iteration,
                    grading_run_id=grading_run_id,
                ),
            )
            return self._extract_graded(result)

        async def _agrade(
            self,
            state: Any,
            iteration: int,
            *,
            grading_run_id: str | None = None,
        ) -> Any:
            grader = self._ensure_grader()
            result = await grader.ainvoke(
                {
                    "messages": [
                        HumanMessage(content=self._build_grader_payload(state, iteration))
                    ]
                },
                config=self._grader_observability_config(
                    state,
                    iteration,
                    grading_run_id=grading_run_id,
                ),
            )
            return self._extract_graded(result)

        def configure_runtime_contract(
            self,
            *,
            tools: Sequence[Any],
            required_criteria: Sequence[Mapping[str, Any]],
            required_readback_tool_names: Sequence[str],
            required_readback_tool_args: Mapping[str, Mapping[str, Any]] | None = None,
            require_all_readback_tools: bool = False,
            max_iterations: int,
            report_only: bool = False,
            quality_turn_id: str = "",
        ) -> None:
            """Bind a dynamically loaded Skill before the grader is created."""

            self._runtime_grader_response_format = None
            if self._grader is not None:
                # A free-form Harness turn can move to another Skill after an
                # earlier quality pass.  The grader captures its tools and
                # rubric at construction time, so rebuild it for the new
                # contract instead of retaining stale criteria.
                self._grader = None
            self._tools = list(tools)
            self.required_criteria = self._normalize_required_criteria(
                required_criteria
            )
            self.required_readback_tool_names = [
                str(name).strip()
                for name in required_readback_tool_names
                if str(name or "").strip()
            ]
            self.required_readback_tool_args = {
                str(name).strip(): dict(arguments)
                for name, arguments in (required_readback_tool_args or {}).items()
                if str(name or "").strip() in self.required_readback_tool_names
                and isinstance(arguments, Mapping)
            }
            self.require_all_readback_tools = require_all_readback_tools is True
            self.report_only = report_only is True
            self.quality_turn_id = str(quality_turn_id or "").strip()
            self.max_iterations = max(
                1,
                min(int(max_iterations), QUALITY_REVIEW_MAX_ITERATIONS),
            )

        def _enforce_required_criteria(self, graded: Any) -> Any:
            """Reject incomplete grader output before it can report success."""

            if not self.required_criteria or GraderResponse is None:
                return graded
            expected_ids = [item["id"] for item in self.required_criteria]
            expected_set = set(expected_ids)
            raw_criteria = [dict(item) for item in (graded.criteria or [])]
            by_name: dict[str, list[dict[str, Any]]] = {}
            unknown_names: list[str] = []
            for item in raw_criteria:
                name = str(item.get("name") or "").strip()
                if name not in expected_set:
                    unknown_names.append(name or "(empty)")
                    continue
                by_name.setdefault(name, []).append(item)

            normalized: list[dict[str, Any]] = []
            missing: list[str] = []
            duplicates: list[str] = []
            for criterion_id in expected_ids:
                matches = by_name.get(criterion_id, [])
                if len(matches) == 1:
                    normalized.append(matches[0])
                    continue
                if not matches:
                    missing.append(criterion_id)
                    gap = "质检结果遗漏了该必检标准，必须逐项重新核验。"
                else:
                    duplicates.append(criterion_id)
                    gap = "质检结果重复返回该标准，无法形成唯一判定。"
                normalized.append(
                    {"name": criterion_id, "passed": False, "gap": gap}
                )

            if not missing and not duplicates and not unknown_names:
                return graded

            issue_parts: list[str] = []
            if missing:
                issue_parts.append(f"遗漏：{', '.join(missing)}")
            if duplicates:
                issue_parts.append(f"重复：{', '.join(duplicates)}")
            if unknown_names:
                issue_parts.append(f"未知：{', '.join(unknown_names)}")
                normalized.append(
                    {
                        "name": QUALITY_CRITERION_CONTRACT_ID,
                        "passed": False,
                        "gap": "质检返回了运行时未声明的标准，必须仅按必检 ID 逐项判断。",
                    }
                )
            explanation = str(graded.explanation or "").strip()
            integrity_explanation = "质检标准输出不完整（" + "；".join(issue_parts) + "）。"
            return GraderResponse(
                result=("failed" if graded.result == "failed" else "needs_revision"),
                explanation=" ".join(
                    part for part in (explanation, integrity_explanation) if part
                ),
                criteria=normalized,
            )

        def _finalize_evaluation(
            self,
            graded: Any,
            state: Any,
            runtime: Any,
            grading_run_id: str,
            iteration: int,
        ) -> dict[str, Any]:
            enforced = self._enforce_required_criteria(graded)
            update = super()._finalize_evaluation(
                enforced,
                state,
                runtime,
                grading_run_id,
                iteration,
            )
            if not self.report_only or HumanMessage is None:
                return update
            evaluation = (update.get("_rubric_evaluations") or [])[-1]
            summary_turn_id = self.quality_turn_id or grading_run_id
            return {
                **update,
                "_data_gov_quality_summary_turn_id": summary_turn_id,
                "messages": [
                    HumanMessage(
                        content=self._report_only_summary_prompt(evaluation),
                        name=RUBRIC_GRADER_MESSAGE_SOURCE,
                        additional_kwargs={
                            "lc_source": RUBRIC_GRADER_MESSAGE_SOURCE,
                            "data_gov_report_only": True,
                        },
                    )
                ],
                "jump_to": "model",
            }

        def _reset_for_new_rubric(self, state: Any) -> dict[str, Any] | None:
            if (
                self.report_only
                and self.quality_turn_id
                and state.get("_data_gov_quality_summary_turn_id")
                != self.quality_turn_id
            ):
                new_turn_state = dict(state)
                new_turn_state["_active_rubric"] = None
                update = super()._reset_for_new_rubric(new_turn_state) or {}
                update["_data_gov_quality_summary_turn_id"] = ""
                return update
            return super()._reset_for_new_rubric(state)

        @staticmethod
        def _report_only_summary_prompt(evaluation: Mapping[str, Any]) -> str:
            result = str(evaluation.get("result") or "grader_error").strip()
            explanation = str(evaluation.get("explanation") or "").strip()[:600]
            failed_criteria = [
                item
                for item in (evaluation.get("criteria") or [])
                if isinstance(item, Mapping) and item.get("passed") is False
            ]
            gaps = [
                str(item.get("gap") or "").strip()
                for item in failed_criteria
                if str(item.get("gap") or "").strip()
            ][:3]
            details = [
                f"质检结论：{result}。未通过标准数量：{len(failed_criteria)}。"
            ]
            if explanation:
                details.append(f"质检说明：{explanation}")
            if gaps:
                details.append("主要未通过项（最多 3 项）：" + "；".join(gaps))
            details.append(
                "这是用户限定的只读核验轮次。请以主 Agent 口吻用不超过 3 个短段落自然总结，"
                "只说明本轮请求范围内的结论、主要问题数量和需要用户授权的后续动作；"
                "不要逐项复述全部质检标准。不得修改任何治理产物，不得调用写工具，"
                "不得再次发起或模拟质检。完整报告已在质检 Agent TAB 中展示。"
            )
            return "\n\n".join(details)

        @hook_config(can_jump_to=["model"])
        def after_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
            prepared = self._prepare_evaluation(state, runtime)
            if prepared is None:
                return None
            grading_run_id, iteration = prepared
            try:
                graded = self._grade(
                    state,
                    iteration,
                    grading_run_id=grading_run_id,
                )
            except Exception as exc:
                return self._handle_grader_exception(
                    runtime,
                    state,
                    grading_run_id,
                    iteration,
                    exc,
                )
            return self._finalize_evaluation(
                graded,
                state,
                runtime,
                grading_run_id,
                iteration,
            )

        @hook_config(can_jump_to=["model"])
        async def aafter_agent(
            self, state: Any, runtime: Any
        ) -> dict[str, Any] | None:
            prepared = self._prepare_evaluation(state, runtime)
            if prepared is None:
                return None
            grading_run_id, iteration = prepared
            try:
                graded = await self._agrade(
                    state,
                    iteration,
                    grading_run_id=grading_run_id,
                )
            except Exception as exc:
                return self._handle_grader_exception(
                    runtime,
                    state,
                    grading_run_id,
                    iteration,
                    exc,
                )
            return self._finalize_evaluation(
                graded,
                state,
                runtime,
                grading_run_id,
                iteration,
            )

        def _ensure_grader(self) -> Any:
            if self._grader is not None:
                return self._grader

            from deepagents._models import resolve_model
            from deepagents.middleware.rubric import RUBRIC_GRADER_MESSAGE_SOURCE
            from langchain.agents import create_agent

            grader_middleware: list[Any] = []
            if self.required_readback_tool_names:
                grader_middleware.append(
                    RequiredQualityReadbackMiddleware(
                        tool_names=self.required_readback_tool_names,
                        required_tool_args=self.required_readback_tool_args,
                        require_all=self.require_all_readback_tools,
                        process_narration_prompt=self.process_narration_prompt,
                        response_model=self._grader_response_format(),
                    )
                )
            grader_middleware.append(InvalidToolCallRecoveryMiddleware())
            grader_middleware.append(OpenAICompatibleToolMessageMiddleware())
            if self._context_budget_middleware is not None:
                grader_middleware.append(
                    self._context_budget_middleware.for_aggregated_user_payload()
                )

            self._grader = create_agent(
                model=resolve_model(self._model),
                system_prompt=self._system_prompt,
                tools=self._tools,
                middleware=grader_middleware,
                name=RUBRIC_GRADER_MESSAGE_SOURCE,
                response_format=self._grader_response_format(),
            )
            return self._grader

        def _extract_graded(self, result: dict[str, Any]) -> Any:
            return extract_quality_grader_response(
                result,
                response_model=self._grader_response_format(),
            )

        @staticmethod
        def _revision_prompt(evaluation: Any) -> str:
            feedback = _NATIVE_RUBRIC_MIDDLEWARE._revision_prompt(evaluation)
            return (
                f"{feedback}\n\n"
                "质检生命周期事实：当前反馈已经来自运行时创建的真实质检子运行。"
                "不要查找或调用创建质检 Agent 的工具，不要自行扮演质检 Agent，也不要生成"
                "第二份质检报告。你只需作为主 Agent 根据以上反馈修正当前任务结果；可以自然"
                "说明正在依据质检反馈修订，修订后的结论仍以主 Agent 口吻表达。\n\n"
                "质检返修边界：只修正当前任务契约覆盖的结果，只能使用已加载且经用户授权的相关 "
                "Skill 写工具。不得重新执行或改写无关阶段，不得新增与质检反馈无关的知识、对象、"
                "关系、映射、报告或其他范围外产物。质检反馈明确指出的结构缺口属于当前任务契约"
                "内的修复动作，允许在返修轮次直接补齐；Skill 已给出默认处置的常规决策按 Skill "
                "执行即可，不要逐项抛回用户确认。只有用户此前明确排除过相关资源、或修复需要"
                "改变用户已确认的业务范围决策时，才如实说明并交用户确认。若当前结果已持久化，"
                "但被真实样本、样例试跑、权限或外部依赖阻断，应如实说明阻断并结束，不得展开"
                "新的治理流程。"
            )

else:  # pragma: no cover - DeepAgents is required in production.
    ResilientRubricMiddleware = None  # type: ignore[assignment,misc]




# ---------------------------------------------------------------------------
# P0-3b slice: remaining kernel middleware classes moved verbatim.
# The two DeepAgents builtin-tool sets are only consumed by these classes,
# so they moved together with their consumers.
# ---------------------------------------------------------------------------

_DEEPAGENTS_BUILTIN_TOOLS = {
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "glob",
    "grep",
    "execute",
    "write_todos",
}
_DEEPAGENTS_ALWAYS_AVAILABLE_CONTROL_TOOLS = {"write_todos"}
# 原生文件/工作区工具是运行时能力，默认全量可见（对齐「Skill 不声明工具键名、
# 只读/草稿工具全量暴露」的地基架构），不再由 Skill 的 deepagents_builtin_tools
# 声明渐进解锁。execute 的历史死循环风险由 ResourceLimitedLocalShellBackend 沙箱
# 与建模 rubric 的「禁止用 execute/Python 解析大工具结果文件」明文约束兜底。
_DEEPAGENTS_DISCOVERY_TOOLS = {
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "glob",
    "grep",
    "execute",
}


class SuspendPlanMiddleware(AgentMiddleware):
    """Require a durable active plan before a declared tool pauses a run.

    This has no business-stage knowledge. It uses the Tool contract's
    ``suspends_run`` flag and native DeepAgents todo state, so every Harness
    interaction uses the same recoverable-plan rule.
    """

    _TERMINAL_TODO_STATUSES = {
        "completed",
        "complete",
        "success",
        "succeeded",
        "done",
        "cancelled",
        "canceled",
        "failed",
        "error",
    }

    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        if self._requires_active_plan(request):
            return self._plan_required_message(request)
        return handler(request)

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        if self._requires_active_plan(request):
            return self._plan_required_message(request)
        return await handler(request)

    @classmethod
    def _requires_active_plan(cls, request: Any) -> bool:
        tool = getattr(request, "tool", None)
        metadata = getattr(tool, "metadata", None)
        if not isinstance(metadata, Mapping) or metadata.get("suspends_run") is not True:
            return False
        return not cls._has_open_todo(getattr(request, "state", None))

    @classmethod
    def _has_open_todo(cls, state: Any) -> bool:
        todos = (
            state.get("todos")
            if isinstance(state, Mapping)
            else getattr(state, "todos", None)
        )
        if not isinstance(todos, list):
            return False
        for todo in todos:
            status = (
                str(todo.get("status") or todo.get("state") or "pending")
                if isinstance(todo, Mapping)
                else str(getattr(todo, "status", "pending") or "pending")
            ).strip().lower()
            if status not in cls._TERMINAL_TODO_STATUSES:
                return True
        return False

    @staticmethod
    def _plan_required_message(request: Any) -> Any:
        tool_call = getattr(request, "tool_call", None) or {}
        name = str(tool_call.get("name") or "")
        return ToolMessage(
            content=(
                "当前工具会暂停任务等待用户输入。请先调用 write_todos 写入真实、可恢复的"
                "执行计划，并保留等待用户输入及其后的实际工作步骤为 pending 或 in_progress；"
                "不要编造步骤。完成后再调用此工具。"
            ),
            tool_call_id=str(tool_call.get("id") or "suspend_plan_required"),
            name=name or None,
            status="error",
        )


class RepeatedReadGuardMiddleware(AgentMiddleware):
    """Block the same read-only tool call from being repeated more than twice.

    实测 200K/GLM 会话里模型会反复 `read_file` 同一段、`grep` 同一个词、
    `get_ontology_state` 同一个 scope；每次都是一次完整模型往返，直接加速压缩。
    这里做模型无关的运行时护栏：同参读工具第 3 次起只回提示；任何写/提交工具
    成功后会清空计数（写完再读同一入口是合理的）。
    """

    _READ_TOOL_NAMES = frozenset({
        "read_file",
        "read_artifact",
        "read_knowledge",
        "read_conversation_history",
        "grep",
        "ls",
        "get_ontology_state",
        "fetch_schemas",
        "list_available_tools",
    })
    _ALLOWANCE = 2

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], int] = {}

    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        blocked = self._blocked_message(request)
        if blocked is not None:
            return blocked
        return handler(request)

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        blocked = self._blocked_message(request)
        if blocked is not None:
            return blocked
        return await handler(request)

    @staticmethod
    def _is_mutating(request: Any) -> bool:
        tool = getattr(request, "tool", None)
        metadata = getattr(tool, "metadata", None)
        if not isinstance(metadata, Mapping):
            return False
        return bool(metadata.get("mutates_business_state")) or str(
            metadata.get("tool_layer") or ""
        ).strip() == "commit"

    def _blocked_message(self, request: Any) -> Any | None:
        tool_call = getattr(request, "tool_call", None) or {}
        name = str(tool_call.get("name") or "").strip()
        if not name:
            return None
        if name not in self._READ_TOOL_NAMES:
            # 只有真正写/提交工具才重置：写完再读同一入口是合理的；
            # write_todos/skill 这类非写入调用不应重置读计数。
            if self._is_mutating(request):
                self._seen.clear()
            return None
        args = tool_call.get("args")
        try:
            key = (name, json.dumps(args, ensure_ascii=False, sort_keys=True, default=str))
        except (TypeError, ValueError):
            key = (name, str(args))
        count = self._seen.get(key, 0) + 1
        self._seen[key] = count
        if count <= self._ALLOWANCE:
            return None
        return ToolMessage(
            content=(
                f"[系统护栏] 你已经用相同参数调用 `{name}` {count - 1} 次，"
                "结果与上次相同，本轮不再重复返回内容。请直接基于已读到的内容继续下一步；"
                "需要不同结果时请改参数（例如不同 offset/limit、table_names）或先写入再回读。"
            ),
            tool_call_id=str(tool_call.get("id") or "repeated_read_blocked"),
            name=name,
            status="success",
        )


class RuntimeBuiltinToolScopeMiddleware(AgentMiddleware):
    """Limit native workspace tools to the capabilities configured by the runtime."""

    def __init__(
        self,
        *,
        allowed_tool_names: list[str],
    ) -> None:
        self.allowed_tool_names = set(allowed_tool_names) & _DEEPAGENTS_BUILTIN_TOOLS
        self.allowed_tool_names.update(_DEEPAGENTS_ALWAYS_AVAILABLE_CONTROL_TOOLS)

    def _filter_request(self, request: Any) -> Any:
        tools = getattr(request, "tools", None)
        if not isinstance(tools, list):
            return request
        filtered = [
            tool
            for tool in tools
            if self._tool_name(tool) not in _DEEPAGENTS_BUILTIN_TOOLS
            or self._tool_name(tool) in self.allowed_tool_names
        ]
        return request.override(tools=filtered)

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        return handler(self._filter_request(request))

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        return await handler(self._filter_request(request))

    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        if self._tool_call_allowed(request):
            return handler(request)
        return self._denied_tool_message(request)

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        if self._tool_call_allowed(request):
            return await handler(request)
        return self._denied_tool_message(request)

    def _tool_call_allowed(self, request: Any) -> bool:
        tool_call = getattr(request, "tool_call", None)
        name = str((tool_call or {}).get("name") or "")
        return (
            name not in _DEEPAGENTS_BUILTIN_TOOLS
            or name in self.allowed_tool_names
        )

    @staticmethod
    def _tool_name(tool: Any) -> str:
        if isinstance(tool, dict):
            return str(tool.get("name") or "")
        return str(getattr(tool, "name", "") or "")

    @staticmethod
    def _denied_tool_message(request: Any) -> Any:
        tool_call = getattr(request, "tool_call", None) or {}
        name = str(tool_call.get("name") or "")
        return ToolMessage(
            content=f"Tool '{name}' is unavailable in this workspace runtime.",
            tool_call_id=str(tool_call.get("id") or "runtime_tool_scope"),
            name=name or None,
            status="error",
        )


class SkillToolExposureMiddleware(AgentMiddleware):
    """Track loaded Skill guidance and present the runtime's initial native tool schemas.

    The ToolNode contains the authorized tools for this agent. Loading a Skill
    changes its guidance and completion checks, never its permission to call a tool.
    """

    state_schema = SkillToolExposureState

    def __init__(
        self,
        *,
        initial_tool_names: list[str],
        tool_names: list[str],
        skill_tool_names: dict[str, list[str]],
        skill_contract_tool_names: dict[str, list[str]] | None = None,
        skill_contract_write_tool_names: dict[str, list[str]] | None = None,
        skill_contract_utility_tool_names: dict[str, list[str]] | None = None,
        skill_contract_dependencies: dict[str, list[str]] | None = None,
        skill_activation_modes: dict[str, str] | None = None,
        preferred_skill_keys: list[str] | None = None,
        guidance_skill_keys: list[str] | None = None,
        initial_active_skill_keys: list[str] | None = None,
        initial_primary_skill_key: str = "",
        primary_contract_locked: bool = False,
        turn_id: str = "",
        on_skill_loaded: Callable[[str], dict[str, Any] | None] | None = None,
        on_supporting_skill_loaded: Callable[[str], dict[str, Any] | None] | None = None,
        on_skill_contract_activated: (
            Callable[[str, dict[str, Any]], None] | None
        ) = None,
    ) -> None:
        self.initial_tool_names = {
            str(name).strip() for name in initial_tool_names if str(name).strip()
        }
        self.tool_names = {
            str(name).strip() for name in tool_names if str(name).strip()
        }
        self.skill_contract_tool_names = {
            str(skill).strip().lower().replace("_", "-"): {
                str(name).strip()
                for name in names
                if str(name).strip() in self.tool_names
            }
            for skill, names in (skill_contract_tool_names or {}).items()
            if str(skill).strip() and isinstance(names, list)
        }
        self.skill_contract_write_tool_names = {
            str(skill).strip().lower().replace("_", "-"): {
                str(name).strip()
                for name in names
                if str(name).strip() in self.tool_names
            }
            for skill, names in (skill_contract_write_tool_names or {}).items()
            if str(skill).strip() and isinstance(names, list)
        }
        self.skill_contract_utility_tool_names = {
            str(skill).strip().lower().replace("_", "-"): {
                str(name).strip()
                for name in names
                if str(name).strip() in self.tool_names
            }
            for skill, names in (skill_contract_utility_tool_names or {}).items()
            if str(skill).strip() and isinstance(names, list)
        }
        self.skill_contract_dependencies = {
            str(skill).strip().lower().replace("_", "-"): {
                str(dependency).strip().lower().replace("_", "-")
                for dependency in dependencies
                if str(dependency).strip()
            }
            for skill, dependencies in (skill_contract_dependencies or {}).items()
            if str(skill).strip() and isinstance(dependencies, list)
        }
        self.skill_activation_modes = {
            str(skill).strip().lower().replace("_", "-"): str(mode or "")
            .strip()
            .lower()
            for skill, mode in (skill_activation_modes or {}).items()
            if str(skill).strip() and str(mode or "").strip()
        }
        self.preferred_skill_keys = {
            str(skill_key).strip().lower().replace("_", "-")
            for skill_key in (preferred_skill_keys or [])
            if str(skill_key).strip()
        }
        self.guidance_skill_keys = {
            str(skill_key).strip().lower().replace("_", "-")
            for skill_key in (guidance_skill_keys or [])
            if str(skill_key).strip()
        }
        self._tool_contract_owners: dict[str, set[str]] = {}
        for skill_key, names in self.skill_contract_tool_names.items():
            for name in names:
                self._tool_contract_owners.setdefault(name, set()).add(skill_key)
        self.on_skill_loaded = on_skill_loaded
        self.on_supporting_skill_loaded = on_supporting_skill_loaded
        self.on_skill_contract_activated = on_skill_contract_activated
        self.turn_id = str(turn_id or "").strip()
        self._activated_skill_keys: set[str] = {
            str(value).strip().lower().replace("_", "-")
            for value in (initial_active_skill_keys or [])
            if str(value).strip()
        }
        self._primary_skill_key = (
            str(initial_primary_skill_key or "")
            .strip()
            .lower()
            .replace("_", "-")
        )
        # 治理化接入任务（如非结构化文档抽取）锁定主契约，防止轮内动态
        # 激活替换掉入口声明的 primary skill（SSO 分支 c08cb4f8 同类修复）。
        self._primary_contract_locked = bool(primary_contract_locked)
        self._processed_skill_load_events: set[str] = set()
        self._state_contracts_hydrated = False

    def _visible_tool_names(self, request: Any) -> set[str]:
        return set(self.initial_tool_names)

    def _skill_read_can_activate(self, skill_key: str) -> bool:
        normalized = str(skill_key or "").strip().lower().replace("_", "-")
        if self.skill_activation_modes.get(normalized) != "primary_only":
            return True
        return bool(
            not self._primary_skill_key
            or self._primary_skill_key == normalized
            or normalized in self.preferred_skill_keys
        )

    def _state_primary_skill_key(self, request: Any) -> str:
        state = getattr(request, "state", None)
        if not isinstance(state, dict):
            return ""
        activation_turn_id = str(state.get("skill_activation_turn_id") or "").strip()
        if self.turn_id and activation_turn_id != self.turn_id:
            return ""
        return str(state.get("primary_skill_key") or "").strip().lower().replace("_", "-")

    def _state_skill_keys(self, request: Any) -> list[str]:
        state = getattr(request, "state", None)
        if not isinstance(state, dict):
            return []
        activation_turn_id = str(state.get("skill_activation_turn_id") or "").strip()
        if self.turn_id and activation_turn_id != self.turn_id:
            return []
        keys = list(state.get("active_skill_keys") or [])
        primary = str(state.get("primary_skill_key") or "").strip()
        if primary:
            keys.append(primary)
        normalized: list[str] = []
        for value in keys:
            skill_key = str(value or "").strip().lower().replace("_", "-")
            if skill_key and skill_key not in normalized:
                normalized.append(skill_key)
        return normalized

    def _loaded_skill_keys(self, request: Any) -> list[str]:
        loaded: list[str] = []
        for _event_key, skill_key in self._loaded_skill_events(request):
            if skill_key in loaded:
                loaded.remove(skill_key)
            loaded.append(skill_key)
        return loaded

    def _loaded_skill_events(self, request: Any) -> list[tuple[str, str]]:
        loaded: list[tuple[str, str]] = []
        messages = self._current_turn_messages(request)
        for message_index, message in enumerate(messages):
            for call_index, call in enumerate(self._message_tool_calls(message)):
                tool_name = str(call.get("name") or "").strip()
                # 1) 显式 skill 工具加载（对齐 DSH catalog）：skill(name) → 激活该 Skill。
                if tool_name == "skill":
                    if not self._tool_call_succeeded(
                        messages,
                        message_index,
                        call,
                        tool_name="skill",
                    ):
                        continue
                    args = call.get("args") if isinstance(call.get("args"), dict) else {}
                    skill_key = str(
                        args.get("name") or args.get("skill_name") or ""
                    ).strip().lower().replace("_", "-")
                    if not skill_key:
                        continue
                    call_id = str(call.get("id") or "").strip()
                    event_key = call_id or (
                        f"skill:{message_index}:{call_index}:{skill_key}"
                    )
                    loaded.append((event_key, skill_key))
                    continue
                # 2) 兼容旧路径：read_file 读 /skills/<name>/SKILL.md。
                if tool_name != "read_file":
                    continue
                if not self._tool_call_succeeded(
                    messages,
                    message_index,
                    call,
                    tool_name="read_file",
                ):
                    continue
                args = call.get("args") if isinstance(call.get("args"), dict) else {}
                path = str(
                    args.get("file_path")
                    or args.get("path")
                    or args.get("filename")
                    or ""
                ).strip().replace("\\", "/")
                parts = [part for part in path.split("/") if part]
                try:
                    skills_index = next(
                        index
                        for index, part in enumerate(parts)
                        if part.lower() == "skills"
                    )
                except StopIteration:
                    continue
                if skills_index + 2 >= len(parts):
                    continue
                if parts[skills_index + 2].lower() != "skill.md":
                    continue
                skill_key = (
                    parts[skills_index + 1]
                    .strip()
                    .lower()
                    .replace("_", "-")
                )
                if not skill_key:
                    continue
                call_id = str(call.get("id") or "").strip()
                event_key = call_id or (
                    f"read_file:{message_index}:{call_index}:{skill_key}"
                )
                loaded.append((event_key, skill_key))
        return loaded

    @staticmethod
    def _current_turn_messages(request: Any) -> list[Any]:
        messages = list(getattr(request, "messages", None) or [])
        latest_user_index = -1
        for index, message in enumerate(messages):
            if isinstance(message, dict):
                role = str(message.get("role") or message.get("type") or "").lower()
            else:
                role = str(
                    getattr(message, "role", None)
                    or getattr(message, "type", None)
                    or ""
                ).lower()
            if role in {"user", "human"} and not SkillToolExposureMiddleware._is_internal_message(message):
                latest_user_index = index
        if latest_user_index >= 0:
            messages = messages[latest_user_index + 1 :]
        return messages

    @staticmethod
    def _is_internal_message(message: Any) -> bool:
        """Keep quality/runtime callbacks inside the active user turn."""

        if isinstance(message, dict):
            name = str(message.get("name") or "").strip().lower()
            additional = message.get("additional_kwargs") or message.get("metadata") or {}
        else:
            name = str(getattr(message, "name", None) or "").strip().lower()
            additional = (
                getattr(message, "additional_kwargs", None)
                or getattr(message, "metadata", None)
                or {}
            )
        if not isinstance(additional, dict):
            additional = {}
        source = str(
            additional.get("lc_source")
            or additional.get("source")
            or additional.get("message_source")
            or ""
        ).strip().lower()
        return bool(
            source in {"rubric_grader", "quality_agent", "internal", "runtime"}
            or name in {"rubric_grader", "quality_agent"}
        )

    @staticmethod
    def _message_tool_calls(message: Any) -> list[dict[str, Any]]:
        if isinstance(message, dict):
            calls = message.get("tool_calls") or []
        else:
            calls = getattr(message, "tool_calls", None) or []
        return [call for call in calls if isinstance(call, dict)]

    @staticmethod
    def _tool_call_succeeded(
        messages: list[Any],
        call_index: int,
        call: dict[str, Any],
        *,
        tool_name: str,
    ) -> bool:
        call_id = str(call.get("id") or "").strip()
        for message in messages[call_index + 1 :]:
            if isinstance(message, dict):
                message_type = str(
                    message.get("role") or message.get("type") or ""
                ).lower()
                message_name = str(message.get("name") or "").strip()
                message_call_id = str(
                    message.get("tool_call_id") or message.get("id") or ""
                ).strip()
                status = str(message.get("status") or "").lower()
                content = message.get("content")
            else:
                message_type = str(
                    getattr(message, "role", None)
                    or getattr(message, "type", None)
                    or ""
                ).lower()
                message_name = str(getattr(message, "name", None) or "").strip()
                message_call_id = str(
                    getattr(message, "tool_call_id", None)
                    or getattr(message, "id", None)
                    or ""
                ).strip()
                status = str(getattr(message, "status", None) or "").lower()
                content = getattr(message, "content", None)
            if message_type != "tool":
                continue
            if call_id and message_call_id and message_call_id != call_id:
                continue
            if message_name and message_name != tool_name:
                continue
            if status in {"error", "failed", "failure"}:
                return False
            if isinstance(content, str):
                try:
                    parsed_content = json.loads(content)
                except (TypeError, ValueError, json.JSONDecodeError):
                    parsed_content = None
                if isinstance(parsed_content, dict):
                    content = parsed_content
            if isinstance(content, dict):
                if content.get("success") is False:
                    return False
                content_status = str(content.get("status") or "").lower()
                if content_status in {"error", "failed", "failure"}:
                    return False
            return True
        return False

    def _activate_loaded_skills(
        self,
        messages: list[Any],
        *,
        state: Any = None,
    ) -> dict[str, Any] | None:
        update: dict[str, Any] = {}
        request = type("SkillMessages", (), {"messages": messages})()
        state_request = type("SkillState", (), {"state": state})()
        if not self._state_contracts_hydrated:
            state_skill_keys = self._state_skill_keys(state_request)
            state_primary = self._state_primary_skill_key(state_request)
            ordered_state_keys = [
                key for key in state_skill_keys if key != state_primary
            ]
            if state_primary:
                ordered_state_keys.append(state_primary)
            for skill_key in ordered_state_keys:
                self._activate_skill(
                    skill_key,
                    update,
                    replace_primary=(
                        skill_key == state_primary or not self._primary_skill_key
                    ),
                )
            self._state_contracts_hydrated = True

        for event_key, skill_key in self._loaded_skill_events(request):
            if event_key in self._processed_skill_load_events:
                continue
            self._processed_skill_load_events.add(event_key)
            if not self._skill_read_can_activate(skill_key):
                continue
            # A first Skill read establishes the task contract.  Later reads
            # provide supporting evidence and tools unless the Agent reaches a
            # distinct write boundary (handled from the actual tool call).
            primary_only_selected = (
                self.skill_activation_modes.get(skill_key) == "primary_only"
                and skill_key in self.preferred_skill_keys
            )
            self._activate_skill(
                skill_key,
                update,
                replace_primary=(
                    not self._primary_skill_key or primary_only_selected
                ),
            )
        if update and self.turn_id:
            update["skill_activation_turn_id"] = self.turn_id
        return update or None

    def _activate_skill(
        self,
        skill_key: str,
        update: dict[str, Any],
        *,
        replace_primary: bool = True,
    ) -> None:
        normalized = str(skill_key or "").strip().lower().replace("_", "-")
        if not normalized:
            return
        self._activated_skill_keys.add(normalized)
        replace_primary = replace_primary or not self._primary_skill_key
        if replace_primary:
            self._primary_skill_key = normalized
        callback = (
            self.on_skill_loaded
            if replace_primary
            else self.on_supporting_skill_loaded
        )
        if callback is None:
            return
        activated = callback(normalized)
        if not isinstance(activated, dict):
            return
        update.update(activated)
        if self.on_skill_contract_activated is not None:
            self.on_skill_contract_activated(normalized, activated)

    def _activate_contract_for_model_tool_calls(
        self,
        state: Any,
    ) -> dict[str, Any] | None:
        if not isinstance(state, dict):
            return None
        messages = list(state.get("messages") or [])
        if not messages:
            return None
        latest = messages[-1]
        calls = self._message_tool_calls(latest)
        if not calls:
            return None

        state_request = type("SkillState", (), {"state": state})()
        message_request = type("SkillMessages", (), {"messages": messages})()
        active_skill_keys = {
            *self._activated_skill_keys,
            *self._state_skill_keys(state_request),
            *self._loaded_skill_keys(message_request),
        }
        owner_candidates: list[set[str]] = []
        for call in calls:
            tool_name = str(call.get("name") or "").strip()
            if not tool_name or tool_name not in self.tool_names:
                continue
            owners = self._tool_contract_owners.get(tool_name, set())
            if owners:
                owner_candidates.append(set(owners))
        if not owner_candidates:
            return None
        joint_owners = set.intersection(*owner_candidates)
        # One tool can be shared by several Skills. A batch of complementary
        # tool calls still identifies the active contract when their shared
        # owner is unique. When all remaining owners form one dependency chain,
        # the root Skill owns the task contract just as it does during static
        # dependency expansion. Disjoint or still-ambiguous batches remain
        # unrouted.
        current = self._primary_skill_key or self._state_primary_skill_key(
            state_request
        )
        current_owner = current if current in joint_owners else None
        preferred_owners = joint_owners.intersection(self.preferred_skill_keys)
        preferred_owner = (
            next(iter(preferred_owners)) if len(preferred_owners) == 1 else None
        )
        guidance_owners = joint_owners.intersection(self.guidance_skill_keys)
        guidance_owner = (
            next(iter(guidance_owners)) if len(guidance_owners) == 1 else None
        )
        active_owners = joint_owners.intersection(active_skill_keys)
        active_owner = next(iter(active_owners)) if len(active_owners) == 1 else None
        called_tool_names = {
            str(call.get("name") or "").strip()
            for call in calls
            if str(call.get("name") or "").strip()
        }
        write_owners = {
            skill_key
            for skill_key in joint_owners
            if called_tool_names.intersection(
                self.skill_contract_write_tool_names.get(skill_key, set())
            )
        }
        write_owner = next(iter(write_owners)) if len(write_owners) == 1 else None
        candidate_owner = preferred_owner or guidance_owner or active_owner
        specialized_owner = (
            candidate_owner
            if current_owner
            and candidate_owner
            and candidate_owner != current_owner
            and self._contract_depends_on(candidate_owner, current_owner)
            else None
        )
        selected_owner = (
            write_owner
            or specialized_owner
            or current_owner
            or candidate_owner
        )
        owner = selected_owner or self._root_contract_owner(joint_owners)
        if owner is None:
            return None
        if owner == current:
            return None
        update: dict[str, Any] = {}
        utility_only = bool(called_tool_names) and called_tool_names.issubset(
            self.skill_contract_utility_tool_names.get(owner, set())
        )
        # Candidate ranking alone cannot extend a live execution contract
        # when the observed call is still shared, read-only evidence.
        if current and utility_only and len(joint_owners) > 1:
            return None
        should_replace_primary = not current or (
            not utility_only
            and (
                owner == selected_owner
                or any(
                    str(call.get("name") or "").strip()
                    in self.skill_contract_write_tool_names.get(owner, set())
                    for call in calls
                )
            )
        )
        self._activate_skill(
            owner,
            update,
            replace_primary=(
                should_replace_primary and not self._primary_contract_locked
            ),
        )
        if update and self.turn_id:
            update["skill_activation_turn_id"] = self.turn_id
        return update or None

    def _contract_depends_on(self, owner: str, dependency: str) -> bool:
        pending = list(self.skill_contract_dependencies.get(owner, set()))
        visited: set[str] = set()
        while pending:
            candidate = pending.pop()
            if candidate == dependency:
                return True
            if candidate in visited:
                continue
            visited.add(candidate)
            pending.extend(self.skill_contract_dependencies.get(candidate, set()))
        return False

    def _root_contract_owner(self, owners: set[str]) -> str | None:
        if len(owners) == 1:
            return next(iter(owners))
        roots: set[str] = set()
        for owner in owners:
            pending = list(self.skill_contract_dependencies.get(owner, set()))
            dependencies: set[str] = set()
            while pending:
                dependency = pending.pop()
                if dependency in dependencies:
                    continue
                dependencies.add(dependency)
                pending.extend(
                    self.skill_contract_dependencies.get(dependency, set())
                )
            if not dependencies.intersection(owners):
                roots.add(owner)
        return next(iter(roots)) if len(roots) == 1 else None

    def before_model(
        self, state: Any, runtime: Any
    ) -> dict[str, Any] | None:  # noqa: ARG002
        messages = state.get("messages", []) if isinstance(state, dict) else []
        return self._activate_loaded_skills(list(messages or []), state=state)

    async def abefore_model(
        self, state: Any, runtime: Any
    ) -> dict[str, Any] | None:  # noqa: ARG002
        messages = state.get("messages", []) if isinstance(state, dict) else []
        return self._activate_loaded_skills(list(messages or []), state=state)

    def after_model(
        self, state: Any, runtime: Any
    ) -> dict[str, Any] | None:  # noqa: ARG002
        return self._activate_contract_for_model_tool_calls(state)

    async def aafter_model(
        self, state: Any, runtime: Any
    ) -> dict[str, Any] | None:  # noqa: ARG002
        return self._activate_contract_for_model_tool_calls(state)

    def _filter_request(self, request: Any) -> Any:
        visible = self._visible_tool_names(request)
        tools = getattr(request, "tools", None)
        if not isinstance(tools, list):
            return request
        filtered = [
            tool
            for tool in tools
            if isinstance(tool, dict)
            or not self._is_platform_tool(tool)
            or str(getattr(tool, "name", "") or "") in visible
        ]
        return request.override(tools=filtered)

    @staticmethod
    def _is_platform_tool(tool: Any) -> bool:
        metadata = getattr(tool, "metadata", None)
        return (
            isinstance(metadata, dict)
            and metadata.get("harness_tool") is True
            and metadata.get("harness_control_tool") is not True
        )

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        return handler(self._filter_request(request))

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        return await handler(self._filter_request(request))


    # ToolNode owns dispatch to the registered tools. Skill selection only supplies guidance.
    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        return handler(request)

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        return await handler(request)


class LineAddressableToolResultMiddleware(AgentMiddleware):
    """Make oversized JSON Tool results navigable by DeepAgents file tools.

    DeepAgents offloads oversized ToolMessage content to
    ``/large_tool_results/<tool_call_id>`` and tells the model to continue with
    line-based ``read_file`` offsets. Compact JSON is one physical line, so an
    otherwise valid offset fails. Formatting only oversized JSON with
    ``indent=0`` preserves the payload while adding the minimum line structure
    needed by the native offload/read_file contract.
    """

    _THRESHOLD = 20_000

    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        return self._make_line_addressable(handler(request))

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        return self._make_line_addressable(await handler(request))

    @classmethod
    def _make_line_addressable(cls, result: Any) -> Any:
        if ToolMessage is None or not isinstance(result, ToolMessage):
            return result
        content = result.content
        if (
            not isinstance(content, str)
            or len(content) < cls._THRESHOLD
            or "\n" in content
        ):
            return result
        try:
            payload = json.loads(content)
        except (TypeError, ValueError, json.JSONDecodeError):
            return result
        if not isinstance(payload, (dict, list)):
            return result
        formatted = json.dumps(
            payload,
            ensure_ascii=False,
            default=str,
            indent=0,
        )
        return result.model_copy(update={"content": formatted})


class OpenAICompatibleToolMessageMiddleware(AgentMiddleware):
    """Normalize tool result messages before OpenAI-compatible model calls."""

    _LARGE_TOOL_RESULT_THRESHOLD = 20_000
    _COMPACT_DATA_KEYS = (
        "project_id",
        "datasource_id",
        "ontology_id",
        "table_name",
        "table_names",
        "total_sampled",
        "sample_scope",
        "is_complete",
        "available_table_count",
        "sampled_table_count",
        "requested_table_count",
        "requested_sample_size",
        "sample_size",
        "method",
        "count",
        "counts",
        "validation_scope",
        "passed",
        # 建模范围契约：Agent 后续写对象/属性/关系/映射必须原样携带 scope_hash，
        # 压缩旧工具结果时绝不能把它丢进 available_data_keys 让 Agent 去回读大文件。
        "scope_revision",
        "scope_hash",
        "scope_summary",
        "modeling_scope_applied",
        # 来源绑定与规则身份：这些短字段标识「规则版本绑定的是哪个 Schema/数据修订、
        # 哪条映射定义」，后续生成/编译规则、样例试跑、发布预检都要原样引用，同样不能
        # 在压缩时被丢进 available_data_keys（否则 Agent 回读大结果拿指纹，重演
        # conv_76a944f58a34 的「必须绑定可验证的来源 Schema fingerprint」）。
        "schema_snapshot_id",
        "schema_fingerprint",
        "data_revision_id",
        "data_fingerprint",
        "mapping_definition_id",
        "version_no",
    )
    _COMPACT_ISSUE_KEYS = (
        "blocking_issues",
        "warnings",
    )
    _COMPACT_ISSUE_FIELDS = (
        "code",
        "severity",
        "message",
        "target_type",
        "target",
    )

    def before_model(
        self, state: Any, runtime: Any
    ) -> dict[str, Any] | None:  # noqa: ARG002
        return None

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        return handler(self._patch_model_request(request))

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        return await handler(self._patch_model_request(request))

    @classmethod
    def _patch_model_request(cls, request: Any) -> Any:
        messages = getattr(request, "messages", None)
        if not isinstance(messages, list) or not messages:
            return request
        patched = cls._patch_messages(messages)
        if patched is messages:
            return request
        return request.override(messages=patched)

    @classmethod
    def _patch_messages(cls, messages: list[Any]) -> list[Any]:
        patched: list[Any] = []
        changed = False
        index = 0
        while index < len(messages):
            message, message_content_changed = cls._sanitize_message_content(
                messages[index]
            )
            changed = changed or message_content_changed
            if cls._message_type(message) == "tool":
                changed = True
                index += 1
                continue
            patched.append(message)
            tool_call_ids = cls._tool_call_ids(message)
            index += 1
            if not tool_call_ids:
                continue

            following_tools: list[Any] = []
            while (
                index < len(messages) and cls._message_type(messages[index]) == "tool"
            ):
                tool_message, tool_content_changed = cls._sanitize_message_content(
                    messages[index]
                )
                following_tools.append(tool_message)
                changed = changed or tool_content_changed
                index += 1

            ordered_tools, reordered = cls._ordered_or_placeholder_tool_messages(
                message, tool_call_ids, following_tools
            )
            patched.extend(ordered_tools)
            changed = changed or reordered

        request_messages = patched if changed else messages
        compacted, compacted_changed = cls._compact_consumed_large_tool_results(
            request_messages
        )
        if compacted_changed:
            return compacted
        if not changed:
            return messages
        return patched

    @classmethod
    def _compact_consumed_large_tool_results(
        cls,
        messages: list[Any],
    ) -> tuple[list[Any], bool]:
        latest_tool_call_ids: set[str] = set()
        for message in reversed(messages):
            tool_call_ids = cls._tool_call_ids(message)
            if tool_call_ids:
                latest_tool_call_ids = set(tool_call_ids)
                break

        compacted_messages = list(messages)
        changed = False
        for index, message in enumerate(messages):
            if cls._message_type(message) != "tool":
                continue
            if cls._tool_message_call_id(message) in latest_tool_call_ids:
                continue
            compacted_content = cls._compact_tool_result_content(message)
            if compacted_content is None:
                continue
            compacted_messages[index] = cls._copy_message_with_content(
                message,
                compacted_content,
            )
            changed = True
        return compacted_messages, changed

    @classmethod
    def _compact_tool_result_content(cls, message: Any) -> str | None:
        content = cls._message_content(message)
        if not isinstance(content, str) or len(content) < cls._LARGE_TOOL_RESULT_THRESHOLD:
            return None
        try:
            payload = json.loads(content)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict):
            return None

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        compact_data = {
            key: data[key]
            for key in cls._COMPACT_DATA_KEYS
            if key in data
        }
        tool_key = str(
            payload.get("tool_key") or cls._tool_message_name(message) or ""
        ).strip()
        if tool_key == "get_ontology_evidence_analysis":
            latest = data.get("latest")
            if isinstance(latest, dict):
                compact_data["latest"] = latest
            compact_data["history_count"] = int(data.get("history_count") or 0)
            if data.get("scope_fallback"):
                compact_data["scope_fallback"] = data.get("scope_fallback")
        for key in cls._COMPACT_ISSUE_KEYS:
            if key in data:
                compact_data[key] = cls._compact_issue_items(data.get(key))
        compact_data.update(
            {
                "compacted_for_model_context": True,
                "original_char_count": len(content),
                "available_data_keys": sorted(str(key) for key in data.keys()),
                "recall_hint": "如需原始明细，请重新调用该只读工具并缩小查询范围。",
            }
        )
        compact_payload = {
            "version": payload.get("version") or "v2",
            "tool_key": payload.get("tool_key") or cls._tool_message_name(message),
            "status": payload.get("status"),
            "success": payload.get("success"),
            "summary": payload.get("summary") or "历史工具结果已压缩",
            "data": compact_data,
        }
        for key in ("display", "error", "metrics"):
            value = payload.get(key)
            if value not in (None, {}, []):
                compact_payload[key] = value
        return json.dumps(compact_payload, ensure_ascii=False, default=str)

    @classmethod
    def _compact_issue_items(cls, value: Any) -> list[Any]:
        if not isinstance(value, list):
            return []
        compacted: list[Any] = []
        for item in value[:20]:
            if isinstance(item, dict):
                compacted.append(
                    {
                        key: item[key]
                        for key in cls._COMPACT_ISSUE_FIELDS
                        if key in item
                    }
                )
            else:
                compacted.append(str(item)[:1000])
        if len(value) > 20:
            compacted.append(
                {
                    "truncated": True,
                    "omitted_count": len(value) - 20,
                }
            )
        return compacted

    @staticmethod
    def _tool_message_name(message: Any) -> str:
        if isinstance(message, dict):
            return str(message.get("name") or "tool").strip()
        return str(getattr(message, "name", "") or "tool").strip()

    @classmethod
    def _sanitize_message_content(cls, message: Any) -> tuple[Any, bool]:
        content = cls._message_content(message)
        normalized, changed = cls._normalize_openai_compatible_content(
            content,
            preserve_reasoning=cls._message_type(message) in {"ai", "assistant"},
        )
        if not changed:
            return message, False
        return cls._copy_message_with_content(message, normalized), True

    @staticmethod
    def _message_content(message: Any) -> Any:
        if isinstance(message, dict):
            return message.get("content")
        return getattr(message, "content", None)

    @classmethod
    def _copy_message_with_content(cls, message: Any, content: Any) -> Any:
        if isinstance(message, dict):
            copied = dict(message)
            copied["content"] = content
            return copied
        if hasattr(message, "model_copy"):
            return message.model_copy(update={"content": content})
        if hasattr(message, "copy"):
            try:
                return message.copy(update={"content": content})
            except TypeError:
                pass
        try:
            message.content = content
        except (
            Exception
        ):  # pragma: no cover - defensive for immutable third-party messages.
            return message
        return message

    @classmethod
    def _normalize_openai_compatible_content(
        cls,
        content: Any,
        *,
        preserve_reasoning: bool = False,
    ) -> tuple[Any, bool]:
        if isinstance(content, str) or content is None:
            return content, False
        if isinstance(content, list):
            if preserve_reasoning and any(
                isinstance(item, dict)
                and str(item.get("type") or "").strip().lower()
                in {"thinking", "reasoning", "redacted_thinking", "analysis"}
                for item in content
            ):
                normalized_blocks: list[Any] = []
                changed = False
                for item in content:
                    block_type = (
                        str(item.get("type") or "").strip().lower()
                        if isinstance(item, dict)
                        else ""
                    )
                    if block_type in {
                        "thinking",
                        "reasoning",
                        "redacted_thinking",
                        "analysis",
                    }:
                        normalized_blocks.append(item)
                        continue
                    text, item_changed = cls._content_part_to_text(item)
                    if item_changed:
                        changed = True
                        if text:
                            normalized_blocks.append({"type": "text", "text": text})
                    else:
                        normalized_blocks.append(item)
                return normalized_blocks, changed
            parts: list[str] = []
            changed = False
            for item in content:
                text, item_changed = cls._content_part_to_text(item)
                changed = changed or item_changed
                if text:
                    parts.append(text)
            return "\n".join(parts), (
                True if changed or not isinstance(content, str) else False
            )
        if isinstance(content, dict):
            text, _ = cls._content_part_to_text(content)
            return text, True
        return str(content), True

    @classmethod
    def _content_part_to_text(cls, part: Any) -> tuple[str, bool]:
        if isinstance(part, str):
            return part, False
        if not isinstance(part, dict):
            return str(part), True

        block_type = str(part.get("type") or "").strip().lower()
        if block_type in {"", "text", "input_text", "output_text", "markdown"}:
            for key in ("text", "content", "input_text", "output_text"):
                value = part.get(key)
                if isinstance(value, str):
                    return value, block_type not in {"text", ""}
            return json.dumps(part, ensure_ascii=False, default=str), True

        if block_type == "file":
            label = (
                part.get("filename")
                or part.get("file_name")
                or part.get("name")
                or part.get("file_id")
                or part.get("id")
                or part.get("path")
                or "file"
            )
            return f"[file omitted before model call: {label}]", True

        if block_type in {
            "thinking",
            "reasoning",
            "redacted_thinking",
            "analysis",
        }:
            return "", True

        label = part.get("name") or part.get("id") or block_type
        return f"[{block_type} content omitted before model call: {label}]", True

    @classmethod
    def _ordered_or_placeholder_tool_messages(
        cls,
        ai_message: Any,
        tool_call_ids: list[str],
        following_tools: list[Any],
    ) -> tuple[list[Any], bool]:
        by_id: dict[str, Any] = {}
        extras: list[Any] = []
        for tool_message in following_tools:
            tool_call_id = cls._tool_message_call_id(tool_message)
            if tool_call_id and tool_call_id not in by_id:
                by_id[tool_call_id] = tool_message
            else:
                extras.append(tool_message)

        ordered: list[Any] = []
        changed = False
        for tool_call_id in tool_call_ids:
            tool_message = by_id.get(tool_call_id)
            if tool_message is None:
                ordered.append(cls._placeholder_tool_message(ai_message, tool_call_id))
                changed = True
                continue
            ordered.append(tool_message)
        ordered.extend(extras)

        original_ids = [cls._tool_message_call_id(item) for item in following_tools]
        normalized_ids = [cls._tool_message_call_id(item) for item in ordered]
        return ordered, changed or original_ids != normalized_ids

    @classmethod
    def _placeholder_tool_message(cls, ai_message: Any, tool_call_id: str) -> Any:
        tool_name = "tool"
        for tool_call in cls._raw_tool_calls(ai_message):
            if (
                not isinstance(tool_call, dict)
                or str(tool_call.get("id") or "") != tool_call_id
            ):
                continue
            function_payload = (
                tool_call.get("function")
                if isinstance(tool_call.get("function"), dict)
                else {}
            )
            tool_name = str(
                tool_call.get("name") or function_payload.get("name") or tool_name
            )
            break
        content = f"Tool call {tool_name} with id {tool_call_id} was cancelled before it returned a result."
        if isinstance(ai_message, dict):
            return {
                "role": "tool",
                "content": content,
                "name": tool_name,
                "tool_call_id": tool_call_id,
            }
        return ToolMessage(
            content=content,
            name=tool_name,
            tool_call_id=tool_call_id,
        )

    @classmethod
    def _tool_call_ids(cls, message: Any) -> list[str]:
        if not isinstance(message, (AIMessage, dict)):
            return []
        result: list[str] = []
        for tool_call in cls._raw_tool_calls(message):
            if not isinstance(tool_call, dict):
                continue
            tool_call_id = str(tool_call.get("id") or "").strip()
            if tool_call_id:
                result.append(tool_call_id)
        return result

    @staticmethod
    def _message_type(message: Any) -> str:
        if (
            not isinstance(message, dict)
            and str(getattr(message, "tool_call_id", "") or "").strip()
        ):
            return "tool"
        if isinstance(message, dict):
            raw_type = str(message.get("type") or message.get("role") or "").lower()
            if raw_type in {"tool", "toolmessage", "toolmessagechunk"} or message.get(
                "tool_call_id"
            ):
                return "tool"
            return raw_type
        raw_type = str(
            getattr(message, "type", "") or getattr(message, "role", "") or ""
        ).lower()
        if raw_type in {"tool", "toolmessage", "toolmessagechunk"}:
            return "tool"
        return raw_type

    @staticmethod
    def _tool_message_call_id(message: Any) -> str:
        if isinstance(message, dict):
            return str(message.get("tool_call_id") or "").strip()
        return str(getattr(message, "tool_call_id", "") or "").strip()

    @staticmethod
    def _raw_tool_calls(message: Any) -> list[Any]:
        if isinstance(message, dict):
            tool_calls = message.get("tool_calls")
            if isinstance(tool_calls, list):
                return tool_calls
            additional_kwargs = message.get("additional_kwargs")
            if isinstance(additional_kwargs, dict) and isinstance(
                additional_kwargs.get("tool_calls"), list
            ):
                return additional_kwargs["tool_calls"]
            return []
        tool_calls = getattr(message, "tool_calls", None)
        if isinstance(tool_calls, list) and tool_calls:
            return tool_calls
        additional_kwargs = getattr(message, "additional_kwargs", None)
        if isinstance(additional_kwargs, dict) and isinstance(
            additional_kwargs.get("tool_calls"), list
        ):
            return additional_kwargs["tool_calls"]
        return []


class LegacyReasoningStateCleanupMiddleware(AgentMiddleware):
    """Migrate placeholders written by the former request compatibility hook."""

    def before_agent(
        self,
        state: Any,
        runtime: Any,
    ) -> dict[str, Any] | None:  # noqa: ARG002
        messages = state.get("messages") if isinstance(state, dict) else None
        if not isinstance(messages, list) or not messages or Overwrite is None:
            return None

        cleaned_messages: list[Any] = []
        cleaned_count = 0
        for message in messages:
            if OpenAICompatibleToolMessageMiddleware._message_type(message) not in {
                "ai",
                "assistant",
            }:
                cleaned_messages.append(message)
                continue
            content = OpenAICompatibleToolMessageMiddleware._message_content(message)
            if not isinstance(content, str):
                cleaned_messages.append(message)
                continue
            cleaned = strip_legacy_reasoning_markers(content)
            if cleaned == content:
                cleaned_messages.append(message)
                continue
            cleaned_messages.append(
                OpenAICompatibleToolMessageMiddleware._copy_message_with_content(
                    message,
                    cleaned,
                )
            )
            cleaned_count += 1

        if not cleaned_count:
            return None
        logger.info(
            "legacy_reasoning_state_cleaned message_count=%d",
            cleaned_count,
        )
        return {"messages": Overwrite(cleaned_messages)}
