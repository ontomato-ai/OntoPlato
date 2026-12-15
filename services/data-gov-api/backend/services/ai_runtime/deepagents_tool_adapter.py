"""Wrap platform ToolGateway tools for deepagents."""

from __future__ import annotations

import json
import logging
import re
import inspect
from typing import Annotated, Any, Awaitable, Callable, Literal

from pydantic import (
    BeforeValidator,
    ConfigDict,
    Field,
    PrivateAttr,
    WithJsonSchema,
    create_model,
)
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.runnables.config import ensure_config
from langchain_core.tools import StructuredTool

from services.ai_runtime.deepagents_event_adapter import TOOL_PROGRESS_EVENT_NAME
from services.ai_runtime.harness_context import HarnessSessionContext
from services.ai_runtime.subagent_delegation import subagent_metadata_keys
from services.ai_runtime.tool_schema_compiler import (
    compile_model_tool_schema,
    runtime_schema_for_validation,
)
from services.ai_runtime.tools.definitions import ToolContext
from services.ai_runtime.tools.gateway import ToolGateway
from services.tools.assets import ToolAssetResolver


_ARGS_SCHEMA_CACHE: dict[tuple[str, str], type[Any]] = {}
_MODEL_SCHEMA_CACHE: dict[tuple[str, str], dict[str, Any]] = {}

logger = logging.getLogger(__name__)


def clear_tool_schema_cache() -> None:
    """Clear process-local compiled tool schema caches after tool assets mutate.

    Both caches are content-addressed (their keys embed the serialized schema),
    so a schema change naturally recompiles on next use. Explicit clearing only
    releases the stale entries so long-running workers do not accumulate dead
    Pydantic models / compiled schemas between tool reloads.
    """
    _ARGS_SCHEMA_CACHE.clear()
    _MODEL_SCHEMA_CACHE.clear()


def _short_model_tool_description(full: str, limit: int = 300) -> str:
    """从完整 TOOL.md 提取首个正文段落作为模型侧短描述。

    对齐 DSH：工具的模型可见面是「短描述 + JSON schema」，而不是整份 TOOL.md。
    整份 TOOL.md 是给人看/按需回读的治理文档（list_available_tools 的 detail
    模式返回全文）。这里取首个非标题段落（通常是「一句话说清工具做什么」），
    把每轮 native 工具 schema 的 description 从平均 ~750 字符压到 <300 字符，
    129 个工具可省约 60K 字符的每轮上下文。
    """
    text = str(full or "").strip()
    if not text:
        return ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        collapsed = " ".join(stripped.split())
        if len(collapsed) <= limit:
            return collapsed
        return collapsed[: limit - 1].rstrip() + "…"
    return ""


class DynamicAgentToolLifecycleCallback(AsyncCallbackHandler):
    """Forward nested Agent tool events into the shared DeepAgents trace."""

    def __init__(
        self,
        sink: Callable[[dict[str, Any]], Awaitable[Any] | Any],
        *,
        tool_key: str,
        metadata: dict[str, Any],
    ) -> None:
        self._sink = sink
        self._tool_key = tool_key
        self._metadata = dict(metadata)

    async def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: Any,
        inputs: Any = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        await self._emit(
            {
                "event": "on_tool_start",
                "run_id": str(run_id),
                "name": self._tool_key,
                "metadata": self._event_metadata(metadata),
                "data": {"input": inputs if inputs is not None else input_str},
            }
        )

    async def on_tool_end(
        self,
        output: Any,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        await self._emit(
            {
                "event": "on_tool_end",
                "run_id": str(run_id),
                "name": self._tool_key,
                "metadata": self._event_metadata(kwargs.get("metadata")),
                "data": {"output": output},
            }
        )

    async def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        **kwargs: Any,
    ) -> None:
        await self._emit(
            {
                "event": "on_tool_error",
                "run_id": str(run_id),
                "name": self._tool_key,
                "metadata": self._event_metadata(kwargs.get("metadata")),
                "data": {"error": error},
            }
        )

    async def _emit(self, event: dict[str, Any]) -> None:
        result = self._sink(event)
        if inspect.isawaitable(result):
            await result

    def _event_metadata(self, runtime_metadata: Any) -> dict[str, Any]:
        return {
            **(dict(runtime_metadata) if isinstance(runtime_metadata, dict) else {}),
            **self._metadata,
            # 子代理工具 span 的精确归属依据（命名空间之外的第二条确定性路径）：
            # 正在执行的那次委派的 agent_key。
            **subagent_metadata_keys(),
        }


class HarnessStructuredTool(StructuredTool):
    """StructuredTool with separate execution and model-facing schemas."""

    _model_tool_call_schema: dict[str, Any] = PrivateAttr(default_factory=dict)

    @property
    def tool_call_schema(self) -> Any:
        if self._model_tool_call_schema:
            return self._model_tool_call_schema
        return super().tool_call_schema


class DeepAgentsToolAdapter:
    """Create lightweight callable tools backed by ToolGateway."""

    def __init__(
        self,
        *,
        gateway: ToolGateway,
        raw_event_sink: Callable[[dict[str, Any]], Awaitable[Any] | Any] | None = None,
    ) -> None:
        self.gateway = gateway
        self.raw_event_sink = raw_event_sink

    def build_tools(
        self,
        ctx: HarnessSessionContext,
        *,
        tool_keys: list[str] | None = None,
        agent_role: str = "primary",
    ) -> list[StructuredTool]:
        keys = tool_keys if tool_keys is not None else self._tool_keys(ctx)
        return [
            self._build_tool(ctx, tool_key, agent_role=agent_role, registered_tool_keys=keys)
            for tool_key in keys
        ]

    def _build_tool(
        self,
        ctx: HarnessSessionContext,
        tool_key: str,
        *,
        agent_role: str = "primary",
        registered_tool_keys: list[str],
    ) -> StructuredTool:
        async def platform_tool(**kwargs: Any) -> dict[str, Any]:
            kwargs = self._normalize_model_tool_kwargs(
                tool_key,
                {key: value for key, value in kwargs.items() if value is not None},
            )
            # 在工具 runnable 上下文里先抓住 config：进度是在工具内部的独立任务（扫描进度泵）
            # 里上报的，任务创建时复制上下文，显式带上 config 比依赖 contextvar 更稳。
            progress_config = ensure_config()

            async def _dispatch_progress(progress: dict[str, Any]) -> None:
                """把工具内部进度转成 langchain 自定义事件（见 TOOL_PROGRESS_EVENT_NAME）。

                事件落在当前工具调用的 run 上，事件适配器据此生成一条可原地更新的
                「进行中」状态行 —— 耗时几分钟的工具（GB 级 SQL dump 扫描/导入）不会再
                长时间毫无反馈。
                """
                try:
                    await adispatch_custom_event(
                        TOOL_PROGRESS_EVENT_NAME,
                        dict(progress or {}),
                        config=progress_config,
                    )
                except Exception:  # noqa: BLE001 - 进度上报失败不能影响工具执行
                    logger.warning(
                        "tool progress dispatch failed tool_key=%s", tool_key, exc_info=True
                    )

            result = await self.gateway.execute(
                tool_key=tool_key,
                args=kwargs,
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
                    governed_model_prompts=self._governed_model_prompts(
                        ctx,
                        tool_key,
                    ),
                    workspace_root=(
                        ctx.workspace_pack.get("workspace_root")
                        or ctx.workspace_pack.get("root")
                        or ctx.workspace_pack.get("path")
                    ),
                    skill_pack_ref=self._first_skill_key(ctx),
                    allowed_memory_scopes=self._allowed_memory_scopes(ctx),
                    mutation_denied_by_user=self._mutation_denied_by_user(ctx),
                    registered_tool_keys=registered_tool_keys,
                    agent_role=agent_role,
                    knowledge_scope=ctx.entry.knowledge_scope,
                    knowledge_scope_authorized=ctx.entry.knowledge_scope_authorized,
                    curation_reason=str(
                        (ctx.entry.runtime_options or {}).get("curation_reason") or ""
                    ),
                    runtime_progress_dispatch=_dispatch_progress,
                ),
            )
            payload = result.model_dump()
            payload["display"] = self._result_display(ctx, tool_key, payload.get("display"))
            return payload

        description = self._tool_description(ctx, tool_key)
        metadata = self._tool_metadata(ctx, tool_key)
        metadata["data_gov_agent_role"] = agent_role
        tags = self._tool_tags(ctx, tool_key)
        callbacks = None
        if self.raw_event_sink is not None and agent_role != "primary":
            callbacks = [
                DynamicAgentToolLifecycleCallback(
                    self.raw_event_sink,
                    tool_key=tool_key,
                    metadata=metadata,
                )
            ]
        tool = HarnessStructuredTool(
            name=tool_key,
            description=description,
            args_schema=self._args_schema(ctx, tool_key),
            coroutine=platform_tool,
            metadata=metadata,
            tags=tags,
            callbacks=callbacks,
        )
        tool._model_tool_call_schema = self._model_args_schema(ctx, tool_key)
        return tool

    @staticmethod
    def _tool_keys(ctx: HarnessSessionContext) -> list[str]:
        tool_keys = [str(tool_key) for tool_key in ctx.tool_pack.get("tool_keys") or [] if tool_key]
        if not tool_keys:
            return []
        recommended = [str(tool_key) for tool_key in ctx.tool_pack.get("recommended_tool_keys") or [] if tool_key]
        recommended_set = set(recommended)
        prioritized = [tool_key for tool_key in recommended if tool_key in tool_keys]
        remaining = [tool_key for tool_key in tool_keys if tool_key not in recommended_set]
        return [*prioritized, *remaining]

    @staticmethod
    def _first_skill_key(ctx: HarnessSessionContext) -> str | None:
        skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
        primary = str(skill_pack.get("primary_skill_key") or "").strip()
        if primary:
            return primary
        active = skill_pack.get("active_skill_keys") or []
        if active:
            return str(active[0])
        keys = skill_pack.get("skill_keys") or skill_pack.get("selected_skill_keys") or []
        if not keys:
            candidates = skill_pack.get("guidance_candidates") or []
            if candidates and isinstance(candidates[0], dict):
                return str(candidates[0].get("skill_key") or "") or None
            return None
        return str(keys[0])

    @staticmethod
    def _mutation_denied_by_user(ctx: HarnessSessionContext) -> bool:
        authorization_pack = (
            ctx.authorization_pack if isinstance(ctx.authorization_pack, dict) else {}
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

    @staticmethod
    def _allowed_memory_scopes(ctx: HarnessSessionContext) -> list[str]:
        pack = ctx.authorization_pack if isinstance(ctx.authorization_pack, dict) else {}
        scopes = pack.get("allowed_memory_scopes") or pack.get("memory_scopes") or []
        if isinstance(scopes, str):
            scopes = [scopes]
        if not isinstance(scopes, list):
            return []
        return [str(scope) for scope in scopes if scope]

    @staticmethod
    def _collect_enum_values(schema: Any, *, max_values: int = 24) -> list[str]:
        """收集 JSON schema 顶层 properties 的直接枚举值（op/action/type 等判别字段）。

        用于把工具的「能力词表」附到模型侧短描述里，让模型一眼知道该工具支持哪些
        操作，而不是只知道「统一执行操作」。只取顶层字段的直接 enum，不钻 $defs/items
        里的字段级枚举（如 typeSemantics.family），避免把无关词表混进描述。
        """
        values: list[str] = []
        seen: set[str] = set()
        if not isinstance(schema, dict):
            return values
        props = schema.get("properties")
        if not isinstance(props, dict):
            return values
        for field_schema in props.values():
            if not isinstance(field_schema, dict):
                continue
            enum = field_schema.get("enum")
            if not isinstance(enum, list):
                continue
            for value in enum:
                text = str(value).strip()
                if text and text not in seen:
                    seen.add(text)
                    values.append(text)
                    if len(values) >= max_values:
                        return values
        return values

    @staticmethod
    def _tool_description(ctx: HarnessSessionContext, tool_key: str) -> str:
        definition = DeepAgentsToolAdapter._tool_definition(ctx, tool_key)
        if not isinstance(definition, dict):
            raise ValueError(f"Harness tool is missing model-facing TOOL.md description: {tool_key}")
        full = str(
            definition.get("tool_prompt")
            or definition.get("description")
            or ""
        ).strip()
        # 模型侧给「短描述 + 能力词表」：短描述取 TOOL.md 首个正文段落（做什么），
        # 能力词表取 schema 里的枚举值（能做什么/支持哪些 op），整份 TOOL.md 由
        # list_available_tools 的 detail 模式按需回读。对齐 DSH：description 简洁，
        # 参数/枚举语义由 schema 承载，不写进 Skill。
        short = _short_model_tool_description(full)
        enum_values = DeepAgentsToolAdapter._collect_enum_values(
            definition.get("input_schema")
        )
        if enum_values:
            hint = "支持：" + ", ".join(enum_values)
            short = f"{short} {hint}".strip() if short else hint
        if short:
            return short
        fallback = str(definition.get("name") or tool_key).strip()
        if fallback:
            return fallback
        raise ValueError(f"Harness tool is missing model-facing TOOL.md description: {tool_key}")

    @staticmethod
    def _tool_definition(ctx: HarnessSessionContext, tool_key: str) -> dict[str, Any]:
        definitions = ctx.tool_pack.get("definitions") or {}
        definition = definitions.get(tool_key) if isinstance(definitions, dict) else {}
        if isinstance(definition, dict) and definition:
            return definition
        asset = ToolAssetResolver().resolve(tool_key)
        if asset is None:
            return {}
        return {
            **asset.metadata,
            "tool_key": tool_key,
            "description": asset.model_prompt,
            "tool_prompt": asset.model_prompt,
            "input_schema": asset.input_schema,
            "output_schema": asset.output_schema,
            "asset_status": "loaded",
            "asset_path": str(asset.root),
        }

    @staticmethod
    def _governed_model_prompts(
        ctx: HarnessSessionContext,
        tool_key: str,
    ) -> dict[str, str]:
        prompt_pack = ctx.prompt_pack if isinstance(ctx.prompt_pack, dict) else {}
        governed_tasks = prompt_pack.get("governed_model_tasks")
        governed_tasks = governed_tasks if isinstance(governed_tasks, dict) else {}
        if tool_key == "invoke_tool":
            # invoke_tool 是两段式发现的转发入口：内层被调用的受治理工具（如
            # batch_compile_field_mappings）依赖 payload._governed_model_prompts
            # 里自己那份固定版本 Prompt。这里把全部受治理任务 prompt 一并转发，
            # 内层工具按自己的 tool_key 取用，避免经 invoke_tool 调用时缺 Prompt。
            return {
                str(key): str(value or "").strip()
                for key, value in governed_tasks.items()
                if str(value or "").strip()
            }
        definition = DeepAgentsToolAdapter._tool_definition(ctx, tool_key)
        if definition.get("governed_model_task") is not True:
            return {}
        prompt = str(governed_tasks.get(tool_key) or "").strip()
        return {tool_key: prompt} if prompt else {}

    @staticmethod
    def _tool_metadata(ctx: HarnessSessionContext, tool_key: str) -> dict[str, Any]:
        definition = DeepAgentsToolAdapter._tool_definition(ctx, tool_key)
        metadata: dict[str, Any] = {
            "tool_key": tool_key,
            "display_name": definition.get("display_name") or definition.get("name") or tool_key,
            "module": definition.get("module") or ctx.module,
            "stage": definition.get("stage") or ctx.stage,
            "harness_tool": True,
        }
        optional_keys = (
            "category",
            "toolset",
            "tool_layer",
            "capability_domain",
            "operation_type",
            "safety",
            "side_effect",
            "required_context",
            "business_refresh_events",
            "artifact_types",
            "mutates_business_state",
            "suspends_run",
            "may_interrupt",
        )
        for key in optional_keys:
            if key in definition:
                value = definition[key]
                if isinstance(value, list):
                    metadata[key] = list(value)
                else:
                    metadata[key] = value
        skill_key = DeepAgentsToolAdapter._first_skill_key(ctx)
        if skill_key:
            metadata["skill_key"] = skill_key
        return metadata

    @staticmethod
    def _result_display(ctx: HarnessSessionContext, tool_key: str, display: Any) -> dict[str, Any]:
        definition = DeepAgentsToolAdapter._tool_definition(ctx, tool_key)
        resolved = dict(display) if isinstance(display, dict) else {}
        resolved.setdefault("title", definition.get("display_name") or definition.get("name") or tool_key)
        for source_key, target_key in (
            ("tool_layer", "presentation_kind"),
            ("capability_domain", "capability_domain"),
            ("module", "business_domain"),
        ):
            value = definition.get(source_key)
            if value:
                resolved.setdefault(target_key, value)
        resolved.setdefault("block_kind", "tool")
        return resolved

    @classmethod
    def _tool_tags(cls, ctx: HarnessSessionContext, tool_key: str) -> list[str]:
        metadata = cls._tool_metadata(ctx, tool_key)
        values = [f"tool:{tool_key}"]
        for metadata_key, prefix in (
            ("module", "module"),
            ("tool_layer", "layer"),
            ("capability_domain", "domain"),
            ("skill_key", "skill"),
        ):
            value = metadata.get(metadata_key)
            if value:
                values.append(f"{prefix}:{value}")
        return [value for value in values if value and not value.endswith(":None")]

    @classmethod
    def _field_constraints(cls, schema: dict[str, Any]) -> dict[str, Any]:
        """把 JSON Schema 的数值/长度上下限映射成 pydantic 约束。

        历史问题（2026-09-29）：``_args_schema`` 只取了 default/description，
        schema 里声明的 ``minimum/maximum``（如 preview_data 的 limit ≤500）
        在运行时完全不生效，模型可以传超大值直达连接器。这里补上映射；
        只对有明确 type 的字段加约束，枚举（Literal）不受影响。
        """
        constraints: dict[str, Any] = {}
        json_type = schema.get("type")
        if isinstance(json_type, list):
            # JSON Schema 允许 `type` 是数组（联合类型，例如 ["integer","number"]）。
            # 以前这里直接 `json_type in {...}`，列表不可哈希 → TypeError，
            # 整个工具装配失败、整轮直接 harness_contract_failed（2026-09-30 真机复现：
            # apply_analytics_semantic_operations / commit_ontology_modeling_plan 等带联合类型
            # 的工具一进工具集就把这一轮打挂）。取第一个非 null 的具体类型即可。
            concrete_types = [item for item in json_type if item != "null"]
            json_type = concrete_types[0] if concrete_types else ""
        if not isinstance(json_type, str):
            json_type = ""
        if json_type in {"integer", "number"}:
            minimum = schema.get("minimum")
            maximum = schema.get("maximum")
            if isinstance(minimum, (int, float)) and not isinstance(minimum, bool):
                constraints["ge"] = minimum
            if isinstance(maximum, (int, float)) and not isinstance(maximum, bool):
                constraints["le"] = maximum
        elif json_type == "string":
            if isinstance(schema.get("minLength"), int):
                constraints["min_length"] = schema["minLength"]
            if isinstance(schema.get("maxLength"), int):
                constraints["max_length"] = schema["maxLength"]
        elif json_type == "array":
            if isinstance(schema.get("minItems"), int):
                constraints["min_length"] = schema["minItems"]
            if isinstance(schema.get("maxItems"), int):
                constraints["max_length"] = schema["maxItems"]
        return constraints

    @classmethod
    def _args_schema(cls, ctx: HarnessSessionContext, tool_key: str) -> type[Any]:
        definition = cls._tool_definition(ctx, tool_key)
        input_schema = definition.get("input_schema") if isinstance(definition, dict) else None
        if not isinstance(input_schema, dict):
            input_schema = {}
        input_schema = runtime_schema_for_validation(input_schema)
        cache_key = (tool_key, json.dumps(input_schema, ensure_ascii=False, sort_keys=True, default=str))
        cached = _ARGS_SCHEMA_CACHE.get(cache_key)
        if cached is not None:
            return cached
        properties = input_schema.get("properties") if isinstance(input_schema.get("properties"), dict) else {}
        required = set(input_schema.get("required") or [])
        fields: dict[str, tuple[Any, Any]] = {}
        for name, schema in properties.items():
            if not isinstance(name, str) or not name:
                continue
            schema = schema if isinstance(schema, dict) else {}
            field_type = cls._python_type(schema, model_name=f"{tool_key}_{name}")
            default = ... if name in required else None
            annotated_type = field_type if name in required else field_type | None
            if cls._needs_jsonish_container_validator(schema):
                # Providers occasionally emit a JSON-encoded container. Keep the
                # string branch at the adapter boundary so malformed payloads can
                # reach ToolGateway's canonical contract error, while overriding
                # the generated JSON schema to advertise only the declared
                # object/array contract to the model.
                container_or_raw_string = field_type | str
                if not name in required:
                    container_or_raw_string = container_or_raw_string | None
                annotated_type = Annotated[
                    container_or_raw_string,
                    BeforeValidator(cls._parse_jsonish_container),
                    WithJsonSchema(dict(schema), mode="validation"),
                ]
            fields[name] = (
                annotated_type,
                Field(
                    default=default,
                    description=str(schema.get("description") or ""),
                    **cls._field_constraints(schema),
                ),
            )
        model = create_model(
            _model_name(f"{tool_key}_args"),
            __config__=ConfigDict(
                extra=(
                    "allow"
                    if _allows_additional_properties(input_schema)
                    else "ignore"
                )
            ),
            **fields,
        )
        _ARGS_SCHEMA_CACHE[cache_key] = model
        return model

    @classmethod
    def _model_args_schema(
        cls,
        ctx: HarnessSessionContext,
        tool_key: str,
    ) -> dict[str, Any]:
        definition = cls._tool_definition(ctx, tool_key)
        input_schema = (
            definition.get("input_schema") if isinstance(definition, dict) else None
        )
        if not isinstance(input_schema, dict):
            input_schema = {}
        input_key = json.dumps(
            input_schema,
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
        cache_key = (tool_key, input_key)
        cached = _MODEL_SCHEMA_CACHE.get(cache_key)
        if cached is not None:
            return cached
        compiled = compile_model_tool_schema(input_schema)
        _MODEL_SCHEMA_CACHE[cache_key] = compiled
        return compiled

    @staticmethod
    def _python_type(schema: dict[str, Any], *, model_name: str = "tool_arg") -> Any:
        # ``anyOf``/``oneOf`` may refine an explicitly typed object (for
        # example, require at least one extraction-instruction field). Such a
        # constraint is not a type union and must not replace the base object
        # with the fallback ``str`` type used for untyped scalar schemas.
        if schema.get("type") is None and "const" not in schema:
            if isinstance(schema.get("anyOf"), list):
                return DeepAgentsToolAdapter._union_type(
                    schema["anyOf"], model_name=model_name
                )
            if isinstance(schema.get("oneOf"), list):
                return DeepAgentsToolAdapter._union_type(
                    schema["oneOf"], model_name=model_name
                )
        if "const" in schema:
            return Literal.__getitem__((schema.get("const"),))
        enum_values = schema.get("enum")
        if isinstance(enum_values, list) and enum_values:
            return Literal.__getitem__(tuple(enum_values))
        json_type = schema.get("type")
        if isinstance(json_type, list):
            concrete_types = [item for item in json_type if item != "null"]
            if len(concrete_types) > 1:
                typed_schemas = [{**schema, "type": item} for item in concrete_types]
                return DeepAgentsToolAdapter._union_type(typed_schemas, model_name=model_name)
            json_type = concrete_types[0] if concrete_types else "string"
        if json_type == "integer":
            return int
        if json_type == "number":
            return float
        if json_type == "boolean":
            return bool
        if json_type == "array":
            item_schema = schema.get("items") if isinstance(schema.get("items"), dict) else {}
            item_type = DeepAgentsToolAdapter._python_type(item_schema, model_name=f"{model_name}_item") if item_schema else Any
            return list[item_type]
        if json_type == "object":
            properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            if not properties:
                return dict[str, Any]
            required = set(schema.get("required") or [])
            fields: dict[str, tuple[Any, Any]] = {}
            for name, child_schema in properties.items():
                if not isinstance(name, str) or not name:
                    continue
                child_schema = child_schema if isinstance(child_schema, dict) else {}
                child_type = DeepAgentsToolAdapter._python_type(child_schema, model_name=f"{model_name}_{name}")
                default = ... if name in required else None
                fields[name] = (
                    child_type if name in required else child_type | None,
                    Field(default=default, description=str(child_schema.get("description") or "")),
                )
            extra_mode = "allow" if _allows_additional_properties(schema) else "ignore"
            return create_model(
                _model_name(model_name),
                __config__=ConfigDict(extra=extra_mode),
                **fields,
            )
        return str

    @classmethod
    def _union_type(cls, schemas: list[Any], *, model_name: str) -> Any:
        resolved: list[Any] = []
        for item in schemas:
            if not isinstance(item, dict) or item.get("type") == "null":
                continue
            item_type = cls._python_type(item, model_name=model_name)
            if item_type not in resolved:
                resolved.append(item_type)
        if not resolved:
            return Any
        result = resolved[0]
        for item_type in resolved[1:]:
            result = result | item_type
        return result

    @classmethod
    def _needs_jsonish_container_validator(cls, schema: dict[str, Any]) -> bool:
        json_type = schema.get("type")
        if isinstance(json_type, list):
            return any(item in {"array", "object"} for item in json_type)
        if json_type in {"array", "object"}:
            return True
        for key in ("anyOf", "oneOf"):
            variants = schema.get(key)
            if isinstance(variants, list) and any(
                isinstance(item, dict) and cls._needs_jsonish_container_validator(item)
                for item in variants
            ):
                return True
        return False

    @classmethod
    def _normalize_model_tool_kwargs(cls, tool_key: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        asset = ToolAssetResolver().resolve(tool_key)
        input_schema = asset.input_schema if asset is not None and isinstance(asset.input_schema, dict) else {}
        properties = input_schema.get("properties") if isinstance(input_schema.get("properties"), dict) else {}
        normalized = dict(kwargs or {})
        if tool_key in {"write_file", "edit_file", "read_file"}:
            if not normalized.get("file_path"):
                for alias in ("path", "filename", "target_path", "output_path"):
                    if normalized.get(alias):
                        normalized["file_path"] = normalized.pop(alias)
                        break
            for path_key in ("file_path", "path"):
                if isinstance(normalized.get(path_key), str):
                    normalized[path_key] = cls._normalize_workspace_relative_path(normalized[path_key])
        for name, schema in properties.items():
            if name not in normalized or not isinstance(schema, dict):
                continue
            value = normalized[name]
            json_type = schema.get("type")
            if isinstance(json_type, list):
                json_type = next((item for item in json_type if item != "null"), json_type[0] if json_type else None)
            if json_type in {"array", "object"} and isinstance(value, str):
                parsed = cls._parse_jsonish_value(value)
                if parsed is not None:
                    normalized[name] = parsed
        return normalized

    @staticmethod
    def _normalize_workspace_relative_path(value: str) -> str:
        text = str(value or "").strip().replace("\\", "/")
        virtual_prefixes = (
            "/inputs/",
            "/work/",
            "/scripts/",
            "/artifacts/",
            "/temp/",
            "/uploads/",
            "/outputs/",
        )
        if text.startswith(virtual_prefixes):
            return text.lstrip("/")
        return text

    @staticmethod
    def _parse_jsonish_value(value: str) -> Any | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _parse_jsonish_container(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        parsed = DeepAgentsToolAdapter._parse_jsonish_value(value)
        return parsed if parsed is not None else value


def _model_name(value: str) -> str:
    parts = [part for part in re.split(r"[^0-9a-zA-Z]+", value) if part]
    name = "".join(part[:1].upper() + part[1:] for part in parts) or "ToolArgs"
    if name[0].isdigit():
        name = f"Tool{name}"
    return name


def _allows_additional_properties(schema: dict[str, Any]) -> bool:
    additional_properties = schema.get("additionalProperties")
    return additional_properties is True or isinstance(additional_properties, dict)
