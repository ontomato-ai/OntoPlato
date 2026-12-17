"""AI Runtime 运行态 Schema。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas_base import BaseSchema


class AuthorizationEnvelopeResponse(BaseSchema):
    """AI 授权快照响应。"""

    envelope_id: str
    is_synthetic: bool = False
    user_id: int
    project_id: Optional[int] = None
    organization_ids: List[int] = Field(default_factory=list)
    group_ids: List[int] = Field(default_factory=list)
    global_roles: List[str] = Field(default_factory=list)
    project_roles: List[str] = Field(default_factory=list)
    domain_ids: List[int] = Field(default_factory=list)
    permission_snapshot: Dict[str, Any] = Field(default_factory=dict)
    data_policy_snapshot: Dict[str, Any] = Field(default_factory=dict)
    runtime_tool_keys: List[str] = Field(default_factory=list)
    allowed_skill_keys: List[str] = Field(default_factory=list)
    allowed_memory_scopes: List[str] = Field(default_factory=list)
    allowed_memory_domains: List[str] = Field(default_factory=list)
    allowed_prompt_layers: List[str] = Field(default_factory=list)
    interaction_policy: Dict[str, Any] = Field(default_factory=dict)
    expires_at: Optional[datetime] = None
    created_at: datetime


class ConversationSessionBase(BaseSchema):
    """对话会话基础字段。"""

    project_id: Optional[int] = None
    module: str = "general_ai"
    stage: Optional[str] = None
    title: str
    related_entity_type: Optional[str] = None
    related_entity_id: Optional[str] = None
    # 会话绑定的专家 Agent（2026-11-02 恢复 Agent 平面）：None = 默认线（现状行为）
    agent_key: Optional[str] = None

    @field_validator("related_entity_id", mode="before")
    @classmethod
    def normalize_related_entity_id(cls, value):
        if value is None or value == "":
            return None
        return str(value)


class CreateConversationSessionRequest(ConversationSessionBase):
    """创建对话会话请求。"""

    initial_message: Optional[str] = None


class UpdateConversationSessionRequest(BaseModel):
    """更新对话会话请求。"""

    title: Optional[str] = None
    status: Optional[str] = None
    current_summary: Optional[str] = None
    is_pinned: Optional[bool] = None
    is_favorite: Optional[bool] = None

    @field_validator("status")
    @classmethod
    def validate_metadata_status(cls, value):
        if value is not None and value not in {"active", "archived"}:
            raise ValueError("会话元数据状态仅支持 active 或 archived")
        return value


class ConversationSessionResponse(ConversationSessionBase):
    """对话会话响应。"""

    conversation_id: str
    status: str
    owner_user_id: int
    current_summary: Optional[str] = None
    context_summary: Dict[str, Any] = Field(default_factory=dict)
    last_execution_status: Optional[str] = None
    runtime_status: Optional[str] = None
    read_state: str = "read"
    unread_count: int = 0
    has_unread: bool = False
    is_pinned: bool = False
    is_favorite: bool = False
    last_message_at: Optional[datetime] = None
    last_accessed_at: Optional[datetime] = None
    archived_at: Optional[datetime] = None
    created_at: datetime
    updated_at: Optional[datetime] = None


class CreateConversationMessageRequest(BaseModel):
    """新增对话消息请求。"""

    role: str = Field(..., description="user/assistant/system/tool")
    message_type: str = Field(default="plain", description="plain/summary/tool_result/error/notice")
    content: str
    structured_payload: Optional[Dict[str, Any]] = None
    is_pinned: bool = False


class PersistPartialAssistantMessageRequest(BaseModel):
    """保存被用户中断的 AI 部分回复。"""

    content: str = Field(..., min_length=1, description="已经输出到前端的部分回复内容")
    source_message_id: Optional[str] = Field(default=None, description="触发本轮回复的用户消息 ID")
    stream_message_id: Optional[str] = Field(default=None, description="前端流式临时消息 ID")
    reason: str = Field(default="user_stopped", description="中断原因")
    structured_payload: Optional[Dict[str, Any]] = Field(default=None, description="前端已收到的时间线和 Tool 元数据")


class StopConversationStreamRequest(BaseModel):
    """停止 AI Workbench 当前流式执行。"""

    message_id: Optional[str] = Field(default=None, description="触发本轮执行的用户消息 ID")
    reason: str = Field(default="user_stopped", description="停止原因")
    partial_content: Optional[str] = Field(default=None, description="前端已收到的部分回复内容")
    ask_request_id: Optional[str] = Field(default=None, description="需要取消的持久化询问请求 ID")


class ResumeConversationRequest(BaseModel):
    """恢复 Harness 中断请求，支持结构化问题回答和 legacy 字符串。"""

    ask_request_id: Optional[str] = None
    # Secure API onboarding cards never send a password/token through the
    # normal answer or user_input fields.  They persist it through the
    # project-scoped credentials endpoint and resume with this opaque ref.
    credential_ref: Optional[str] = None
    answer: Optional[Dict[str, Any]] = None
    attachments: Optional[List[Dict[str, Any]]] = None
    checkpoint_ns: Optional[str] = None
    checkpoint_thread_id: Optional[str] = None
    interrupt_id: Optional[str] = None
    message_id: Optional[str] = None
    param_name: Optional[str] = None
    request_id: Optional[str] = None
    resume: Any = None
    source_message_id: Optional[str] = None
    user_input: Any = None


class ConversationMessageResponse(BaseSchema):
    """对话消息响应。"""

    message_id: str
    conversation_pk_id: int
    role: str
    message_type: str
    content: str
    structured_payload: Optional[Dict[str, Any]] = None
    is_pinned: bool = False
    token_estimate: Optional[int] = None
    created_by: Optional[int] = None
    created_at: datetime


class ConversationRuntimeEventReplayResponse(BaseModel):
    """AI Runtime 服务端事件回放响应。"""

    conversation_id: str
    message_id: Optional[str] = None
    conversation_title: Optional[str] = None
    items: List[Dict[str, Any]] = Field(default_factory=list)
    next_sequence: int = 0
    has_more: bool = False
    view: str = "display"
    # 长会话分页（2026-09-30）：默认只回放**最近一窗**，更早的历史按需向上翻页。
    # `has_earlier` = 本窗之前还有更早的事件；`first_sequence` = 本窗最旧事件的 sequence
    # （前端用 before_sequence=first_sequence 继续往上取）。
    has_earlier: bool = False
    first_sequence: int = 0


class AddConversationAttachmentRequest(BaseModel):
    """新增对话附件请求。"""

    project_id: Optional[int] = None
    file_id: Optional[str] = None
    file_name: str
    file_type: str
    object_key: str = ""
    visibility: str = "private"
    domain: Optional[str] = None
    is_included_in_context: bool = False
    sensitivity_level: str = "low"
    summary: Optional[str] = None


class ConversationAttachmentResponse(BaseSchema):
    """对话附件响应。"""

    attachment_id: str
    conversation_pk_id: int
    project_id: Optional[int] = None
    uploader_user_id: int
    file_id: Optional[str] = None
    file_name: str
    file_type: str
    object_key: str
    workspace_path: Optional[str] = None
    workspace_object_key: Optional[str] = None
    preview_url: Optional[str] = None
    download_url: Optional[str] = None
    visibility: str
    domain: Optional[str] = None
    is_included_in_context: bool
    sensitivity_level: str
    summary: Optional[str] = None
    created_at: datetime


class ConversationAttachmentBatchUploadResponse(BaseModel):
    """多文件上传响应。上传只登记上下文，不触发业务处理。"""

    upload_batch_id: str
    conversation_id: str
    project_id: int
    source_message_id: Optional[str] = None
    files: List[ConversationAttachmentResponse] = Field(default_factory=list)
    success_count: int = 0
    failed_count: int = 0
    failures: List[Dict[str, Any]] = Field(default_factory=list)


class RuntimeArtifactPreviewResponse(BaseModel):
    """AI Runtime 通用产物预览响应。"""

    artifact_item_id: int
    bundle_id: str
    artifact_type: str
    mime_type: str
    title: str
    summary: Optional[str] = None
    preview: Any = None
    truncated: bool = False
    download_url: str


class CreateConversationContextItemRequest(BaseModel):
    """新增上下文项请求。"""

    item_type: str
    source: str
    scope: str = "session"
    visibility: str = "private"
    domain: Optional[str] = None
    related_entity_type: Optional[str] = None
    related_entity_id: Optional[str] = None
    normalized_content: Dict[str, Any] = Field(default_factory=dict)
    is_pinned: bool = False
    is_active: bool = True


class ConversationContextItemResponse(BaseSchema):
    """上下文项响应。"""

    context_item_id: str
    conversation_pk_id: int
    item_type: str
    source: str
    scope: str
    visibility: str
    domain: Optional[str] = None
    related_entity_type: Optional[str] = None
    related_entity_id: Optional[str] = None
    normalized_content: Dict[str, Any] = Field(default_factory=dict)
    is_pinned: bool
    is_active: bool
    created_by: Optional[int] = None
    created_at: datetime


class CreateConversationBranchRequest(BaseModel):
    """创建对话分支请求。"""

    branch_reason: Optional[str] = None
    title: Optional[str] = None


class ConversationBranchResponse(BaseSchema):
    """对话分支响应。"""

    branch_id: str
    source_conversation_pk_id: int
    target_conversation_pk_id: int
    branch_reason: Optional[str] = None
    created_by: Optional[int] = None
    created_at: datetime


class StreamChatRequest(BaseModel):
    """统一 Harness 对话请求。页面动作只能提供上下文依据，不能指定 Skill/Profile。"""

    message_id: Optional[str] = None
    content: Optional[str] = Field(default=None, description="用户消息内容（直接传入，无需先存 DB）")
    execution_context: Optional[Dict[str, Any]] = Field(default=None, description="页面动作传入的结构化执行上下文")


class ConversationContextSummaryResponse(BaseModel):
    """对话上下文摘要响应。"""

    conversation_id: str
    active_skill: Optional[str] = None
    active_rule_domains: List[str] = Field(default_factory=list)
    memory_summary_count: int = 0
    attachment_count: int = 0
    pinned_context_items: List[Dict[str, Any]] = Field(default_factory=list)
    current_summary: Optional[str] = None


class ExecutionContextSnapshotResponse(BaseModel):
    """执行上下文快照响应。"""

    id: int
    conversation_id: Optional[str] = None
    authorization_envelope_id: Optional[str] = None
    target_module: Optional[str] = None
    target_runtime: Optional[str] = None
    risk_level: str = "low"
    prompt_pack: Dict[str, Any] = Field(default_factory=dict)
    memory_pack: Dict[str, Any] = Field(default_factory=dict)
    rule_pack: Dict[str, Any] = Field(default_factory=dict)
    skill_pack: Dict[str, Any] = Field(default_factory=dict)
    tool_pack: Dict[str, Any] = Field(default_factory=dict)
    policy_pack: Dict[str, Any] = Field(default_factory=dict)
    context_summary: Dict[str, Any] = Field(default_factory=dict)
    runtime_id: Optional[str] = None
    runtime_type: Optional[str] = None
    execution_status: str = "draft"


class RuntimeExecutionResponse(BaseModel):
    """Runtime execution snapshot response."""

    execution_context: ExecutionContextSnapshotResponse
    runtime_id: str
    runtime_type: str
    status_url: str
    websocket_path: str
    execution_status: str
    target_module: Optional[str] = None
    target_runtime: Optional[str] = None
    risk_level: str = "low"
    should_execute_now: bool = False
    decision_summary: Optional[str] = None


class RuntimeEventPayload(BaseModel):
    """统一事件载荷。"""

    event_id: str
    event_type: str
    event_time: datetime
    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    session_id: Optional[str] = None
    stage: Optional[str] = None
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    summary: str
    payload: Dict[str, Any] = Field(default_factory=dict)


class TaskStateSnapshotDTO(BaseModel):
    """任务状态快照 DTO。"""

    task_id: Optional[str] = None
    task_type: Optional[str] = None
    status: Optional[str] = None
    current_stage: Optional[str] = None
    progress: Optional[float] = None
    related_entities: Dict[str, Any] = Field(default_factory=dict)
    runtime_id: Optional[str] = None
    runtime_type: Optional[str] = None
    execution_status: Optional[str] = None


class ConversationDetailResponse(BaseModel):
    """对话详情聚合响应。"""

    conversation: ConversationSessionResponse
    messages: List[ConversationMessageResponse] = Field(default_factory=list)
    attachments: List[ConversationAttachmentResponse] = Field(default_factory=list)
    context_items: List[ConversationContextItemResponse] = Field(default_factory=list)
    latest_execution: Optional[RuntimeExecutionResponse] = None


class ConversationGoalUpsertRequest(BaseModel):
    """创建/替换会话目标请求（GoalBar 人机操作 + Harness Goal 工具共用字段）。"""

    objective: str = Field(..., min_length=1, description="目标文本（用户请求的建模目标）")
    max_goal_rounds: Optional[int] = Field(default=None, ge=1, description="目标续跑轮次上限")
    stage: Optional[str] = Field(default=None, max_length=120, description="建模方法论当前阶段（如「2 核心对象」）")


class ConversationGoalUpdateRequest(BaseModel):
    """更新会话目标请求。action 与 objective/max_goal_rounds 二选一语义，见各端点。"""

    action: Optional[str] = Field(default=None, description="pause/resume/complete/clear")
    objective: Optional[str] = Field(default=None, min_length=1, description="替换目标文本")
    max_goal_rounds: Optional[int] = Field(default=None, ge=1, description="替换轮次上限")
    blocked_reason: Optional[str] = Field(default=None, description="blocked 时的受阻原因")

    @field_validator("action")
    @classmethod
    def validate_action(cls, value):
        if value is not None and value not in {"pause", "resume", "complete", "blocked", "clear"}:
            raise ValueError("action 仅支持 pause/resume/complete/blocked/clear")
        return value


class ConversationGoalResponse(BaseModel):
    """会话目标响应（对齐 DSH GoalSnapshot/GoalView 的核心字段）。"""

    goal_id: str
    conversation_id: str
    objective: str
    phase: str
    stage: Optional[str] = None
    blocked_reason: Optional[str] = None
    max_goal_rounds: int
    rounds_started: int
    revision: int
    created_at: datetime
    updated_at: datetime


class ConversationQueueItemCreateRequest(BaseModel):
    """入队一条消息。"""

    content: str = Field(..., min_length=1, description="排队消息文本")
    attachments: List[Dict[str, Any]] = Field(default_factory=list)
    execution_context: Optional[Dict[str, Any]] = Field(default=None, description="投递时注入的页面上下文")


class ConversationQueueItemUpdateRequest(BaseModel):
    """编辑排队消息。"""

    content: Optional[str] = Field(default=None, min_length=1)
    attachments: Optional[List[Dict[str, Any]]] = None


class ConversationQueueItemResponse(BaseSchema):
    """排队消息响应。"""

    queue_item_id: str
    conversation_id: str
    content: str
    attachments: List[Dict[str, Any]] = Field(default_factory=list)
    execution_context: Optional[Dict[str, Any]] = None
    placement: str
    created_at: datetime
    updated_at: datetime
