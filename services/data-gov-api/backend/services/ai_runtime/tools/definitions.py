"""AI Runtime v2 tool contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ToolLayer(StrEnum):
    EVIDENCE = "evidence"
    DRAFT = "draft"
    COMMIT = "commit"
    UTILITY = "utility"


class CapabilityDomain(StrEnum):
    FS = "fs"
    RUNTIME = "runtime"
    DB_READ = "db_read"
    DB_WRITE = "db_write"
    SEARCH = "search"
    CONTEXT = "context"
    VALIDATION = "validation"
    ARTIFACT = "artifact"
    BUSINESS_COMMIT = "business_commit"
    INTERACTION = "interaction"
    AGENT_OPS = "agent_ops"
    # 工具资产（backend/tools/*/metadata.json）早已声明、但枚举一直缺失的取值：
    # 缺一个值就有一类工具在用 ToolGateway 执行时被 ToolDefinitionV2 校验拦下
    # （报错文案还误导向"参数格式不符合要求"）。补齐只是放行既有声明，不改任何门禁语义。
    FILE_READ = "file_read"
    UI_REFRESH = "ui_refresh"
    ONTOLOGY_PERSIST = "ontology_persist"
    ONTOLOGY_RELATIONSHIP = "ontology_relationship"
    UI_NAVIGATION = "ui_navigation"
    ONTOLOGY_READ = "ontology_read"
    ONTOLOGY_WRITE = "ontology_write"
    ONTOLOGY_VALIDATE = "ontology_validate"
    ONTOLOGY_AUDIT = "ontology_audit"
    ONTOLOGY_MAPPING = "ontology_mapping"
    ONTOLOGY_SNAPSHOT = "ontology_snapshot"
    ONTOLOGY_REPORT = "ontology_report"
    ONTOLOGY_QUALITY = "ontology_quality"
    MODEL_TASK = "model_task"
    # 2026-11-25：同一类问题再次出现——7 个已上线工具（文档读取、本体发布、建模范围扫描）
    # 声明的取值一直不在枚举内，注册表加载不报错、第一次调用才在 _coerce_definition 崩。
    # 补齐放行既有声明，门禁语义不变。
    DOCUMENT = "document"
    ONTOLOGY_RELEASE = "ontology_release"
    ANALYSIS = "analysis"


class ToolSourceScope(StrEnum):
    SYSTEM = "system"
    PLATFORM = "platform"
    BUSINESS = "business"
    EXTERNAL = "external"


class ToolDefinitionV2(BaseModel):
    tool_key: str
    display_name: str
    description: str
    category: str
    toolset: str
    adapter_name: str
    module: str | None = None
    stage: str | None = None
    source_scope: ToolSourceScope = ToolSourceScope.BUSINESS
    tool_layer: ToolLayer = ToolLayer.EVIDENCE
    capability_domain: CapabilityDomain = CapabilityDomain.DB_READ
    skill_keys: list[str] = Field(default_factory=list)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    operation_type: str = "read"
    availability_scope: str = "skill"
    suspends_run: bool = False
    safety: str = "idempotent"
    requires_confirmation: bool = False
    # 同一工具里混合读写时按 op 细分（如 manage_datasource 的 delete）：命中的 op 需要用户确认。
    # **必须声明**：pydantic 默认 extra='ignore'，调用方（注册表 to_summary / 上下文装配）传进来
    # 的这个字段会被静默丢掉，而 ToolGateway._ensure_user_confirmation 直接属性访问 →
    # 任何「会改状态且未带 user_confirmed」的调用都会 AttributeError 崩在门禁上
    # （现场：conv_32b4608bc92a 的 apply_datasource_operations 被判成"工具执行层内部异常"）。
    confirmation_operations: list[str] = Field(default_factory=list)
    side_effect: str = "none"
    mutates_business_state: bool = False
    artifact_types: list[str] = Field(default_factory=list)
    required_context: list[str] = Field(default_factory=list)
    required_connector_capabilities_any: list[str] = Field(default_factory=list)
    business_refresh_events: list[str] = Field(default_factory=list)
    contains_llm_call: bool = False
    governed_model_task: bool = False
    model_scene: str | None = None
    governed_model_operations: list[str] = Field(default_factory=list)
    governed_model_output_contract: str = ""
    enabled_for_harness: bool = True
    langchain_compatible: bool = True
    artifact_policy: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = 120
    enabled: bool = True


class ToolContext(BaseModel):
    conversation_id: str
    execution_id: str
    source_message_id: str | None = None
    project_id: int | None = None
    user_id: int | None = None
    module: str
    stage: str | None = None
    #: 本轮用户原始请求。用于工具契约做**意图授权校验**（例如字段映射编译只在用户
    #: 要求映射/同步/发布时执行），不进入模型可见的工具入参。
    user_text: str = ""
    page_context: dict[str, Any] = Field(default_factory=dict)
    structured_input: dict[str, Any] = Field(default_factory=dict)
    governed_model_prompts: dict[str, str] = Field(default_factory=dict)
    workspace_root: str | None = None
    skill_pack_ref: str | None = None
    registered_tool_keys: list[str] | None = None
    allowed_memory_scopes: list[str] = Field(default_factory=list)
    mutation_denied_by_user: bool = False
    # 内核内部后置条件（如「结构变更融合自动收口」）复用同一个 Gateway 执行时置 True：
    # 允许调用「未对 Harness 暴露（enabled_for_harness=false）、但确实是平台确定性动作」的工具
    # （例如 commit_ontology_change_set 已从模型可见面退役，平台仍需自动提交变更集）。
    # 只由内核自己设置，模型链路永远为 False。
    internal_call: bool = False
    agent_role: str = "primary"
    knowledge_scope: str = "source_incremental"
    knowledge_scope_authorized: bool = False
    curation_reason: str = ""
    # 长耗时工具的进度上报通道：由 Harness 工具适配层注入（把工具内部进度转成
    # langchain 自定义事件，最终投影成时间线上的「进行中」状态行）。
    # 模型调用链之外的直接调用（测试/脚本）没有这个回调，工具侧自动降级。
    runtime_progress_dispatch: Any = None
