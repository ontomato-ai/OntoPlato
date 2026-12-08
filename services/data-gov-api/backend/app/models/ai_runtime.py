"""AI Runtime 运行态模型。"""
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import backref, relationship

from app.database import Base


class AuthorizationEnvelope(Base):
    """AI Runtime 授权快照。

    该对象用于把当前用户、项目、权限、数据策略等统一固化为一次可审计的授权包。
    """

    __tablename__ = "authorization_envelopes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    envelope_id = Column(String(100), unique=True, nullable=False, index=True)

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)

    organization_ids = Column(JSON, default=list)
    group_ids = Column(JSON, default=list)
    global_roles = Column(JSON, default=list)
    project_roles = Column(JSON, default=list)
    domain_ids = Column(JSON, default=list)

    permission_snapshot = Column(JSON, default=dict)
    data_policy_snapshot = Column(JSON, default=dict)
    runtime_tool_keys = Column(JSON, default=list)
    allowed_skill_keys = Column(JSON, default=list)
    allowed_memory_scopes = Column(JSON, default=list)
    allowed_memory_domains = Column(JSON, default=list)
    allowed_prompt_layers = Column(JSON, default=list)

    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    user = relationship("User", backref="authorization_envelopes")
    project = relationship("Project", backref="authorization_envelopes")

    __table_args__ = (
        Index("idx_authorization_envelopes_user_project", "user_id", "project_id"),
    )


class ConversationSession(Base):
    """开放式 AI 对话会话容器。"""

    __tablename__ = "conversation_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(100), unique=True, nullable=False, index=True)

    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    module = Column(String(100), nullable=False, default="general_ai", index=True)
    stage = Column(String(100), nullable=True, index=True)
    title = Column(String(200), nullable=False)
    status = Column(
        String(30),
        default="active",
        nullable=False,
        index=True,
    )
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    related_entity_type = Column(String(50), nullable=True)
    related_entity_id = Column(String(100), nullable=True, index=True)

    # 会话级模型绑定（2026-10-08）：NULL = 跟随该场景的平台默认模型；
    # 非 NULL = 这个会话固定使用该 llm_configs 档案（下一轮生效）。
    model_config_id = Column(
        Integer,
        ForeignKey("llm_configs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # 会话级 Agent 绑定（2026-11-02 恢复 Agent 平面）：NULL = 默认线（现状行为，零回退）；
    # 非 NULL = 本会话固定使用该已发布 Agent 版本（运行时只认 ai_agent_versions.snapshot）。
    agent_key = Column(String(64), nullable=True, index=True)

    current_summary = Column(Text, nullable=True)
    last_execution_status = Column(String(50), nullable=True, index=True)
    is_pinned = Column(Boolean, default=False, nullable=False, index=True)
    is_favorite = Column(Boolean, default=False, nullable=False, index=True)
    last_message_at = Column(DateTime, nullable=True)
    last_accessed_at = Column(DateTime, nullable=True)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    # 项目删除由数据库级联处理，禁止 ORM 先将会话解绑成全局会话。
    project = relationship("Project", backref=backref("conversation_sessions", passive_deletes="all"))
    owner = relationship("User", foreign_keys=[owner_user_id], backref="owned_conversation_sessions")
    messages = relationship("ConversationMessage", back_populates="conversation", cascade="all, delete-orphan")
    attachments = relationship("ConversationAttachment", back_populates="conversation", cascade="all, delete-orphan")
    context_items = relationship("ConversationContextItem", back_populates="conversation", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_conversation_sessions_project_module", "project_id", "module"),
        Index("idx_conversation_sessions_owner_status", "owner_user_id", "status"),
    )


class ConversationMessage(Base):
    """对话消息。"""

    __tablename__ = "conversation_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    message_id = Column(String(100), unique=True, nullable=False, index=True)
    conversation_pk_id = Column(Integer, ForeignKey("conversation_sessions.id", ondelete="CASCADE"), nullable=False, index=True)

    role = Column(String(20), nullable=False, index=True)  # user, assistant, system, tool
    message_type = Column(String(30), nullable=False, default="plain", index=True)
    content = Column(Text, nullable=False)
    structured_payload = Column(JSON, nullable=True)
    is_pinned = Column(Boolean, default=False)
    token_estimate = Column(Integer, nullable=True)
    # 语义检索用向量嵌入（与 MemoryModel.embedding 一致，JSON 数组；懒索引缓存）。
    embedding = Column(JSON, nullable=True)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    conversation = relationship("ConversationSession", back_populates="messages")
    creator = relationship("User", foreign_keys=[created_by], backref="conversation_messages")

    __table_args__ = (
        Index("idx_conversation_messages_conv_created", "conversation_pk_id", "created_at"),
    )


class ConversationAttachment(Base):
    """对话附件。"""

    __tablename__ = "conversation_attachments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    attachment_id = Column(String(100), unique=True, nullable=False, index=True)
    conversation_pk_id = Column(Integer, ForeignKey("conversation_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    uploader_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    file_name = Column(String(255), nullable=False)
    file_type = Column(String(255), nullable=False, index=True)  # 增加长度到 255
    object_key = Column(String(255), nullable=False)
    file_id = Column(
        String(32),
        ForeignKey("files.file_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    visibility = Column(String(20), nullable=False, default="private", index=True)
    domain = Column(String(100), nullable=True, index=True)
    is_included_in_context = Column(Boolean, default=False, nullable=False)
    sensitivity_level = Column(String(20), nullable=False, default="low")
    summary = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.now, nullable=False)

    conversation = relationship("ConversationSession", back_populates="attachments")
    project = relationship("Project", backref="conversation_attachments")
    uploader = relationship("User", foreign_keys=[uploader_user_id], backref="conversation_attachments")
    file = relationship("File", backref="conversation_attachments")

    __table_args__ = (
        Index("idx_conversation_attachments_conv_visibility", "conversation_pk_id", "visibility"),
    )


class ConversationContextItem(Base):
    """可注入上下文的结构化条目。"""

    __tablename__ = "conversation_context_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    context_item_id = Column(String(100), unique=True, nullable=False, index=True)
    conversation_pk_id = Column(Integer, ForeignKey("conversation_sessions.id", ondelete="CASCADE"), nullable=False, index=True)

    item_type = Column(String(50), nullable=False, index=True)
    source = Column(String(50), nullable=False, index=True)
    scope = Column(String(20), nullable=False, default="session", index=True)
    visibility = Column(String(20), nullable=False, default="private", index=True)
    domain = Column(String(100), nullable=True, index=True)

    related_entity_type = Column(String(50), nullable=True)
    related_entity_id = Column(String(100), nullable=True, index=True)
    normalized_content = Column(JSON, default=dict, nullable=False)

    is_pinned = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False, index=True)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    conversation = relationship("ConversationSession", back_populates="context_items")
    creator = relationship("User", foreign_keys=[created_by], backref="conversation_context_items")

    __table_args__ = (
        Index("idx_context_items_conv_active", "conversation_pk_id", "is_active"),
    )


class ConversationBranch(Base):
    """对话分支关系。"""

    __tablename__ = "conversation_branches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    branch_id = Column(String(100), unique=True, nullable=False, index=True)
    source_conversation_pk_id = Column(Integer, ForeignKey("conversation_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    target_conversation_pk_id = Column(Integer, ForeignKey("conversation_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    branch_reason = Column(String(100), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    source_conversation = relationship("ConversationSession", foreign_keys=[source_conversation_pk_id], backref="outgoing_branches")
    target_conversation = relationship("ConversationSession", foreign_keys=[target_conversation_pk_id], backref="incoming_branches")
    creator = relationship("User", foreign_keys=[created_by], backref="conversation_branches")


class ExecutionContextSnapshot(Base):
    """Context Builder 最终装配结果与执行派发快照。"""

    __tablename__ = "execution_context_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    execution_context_id = Column(String(100), unique=True, nullable=False, index=True)
    authorization_envelope_id = Column(String(100), nullable=True, index=True)
    conversation_id = Column(String(100), nullable=True, index=True)

    runtime_id = Column(String(120), nullable=True, index=True)
    runtime_type = Column(String(60), nullable=True, index=True)
    execution_status = Column(String(30), nullable=False, default="draft", index=True)

    prompt_pack = Column(JSON, default=dict, nullable=False)
    memory_pack = Column(JSON, default=dict, nullable=False)
    rule_pack = Column(JSON, default=dict, nullable=False)
    skill_pack = Column(JSON, default=dict, nullable=False)
    tool_pack = Column(JSON, default=dict, nullable=False)
    policy_pack = Column(JSON, default=dict, nullable=False)
    context_summary = Column(JSON, default=dict, nullable=False)

    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_execution_context_conv_status", "conversation_id", "execution_status"),
        Index("idx_execution_context_runtime", "runtime_id", "runtime_type"),
    )


class TraceEvent(Base):
    """统一事件流记录。"""

    __tablename__ = "trace_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(100), unique=True, nullable=False, index=True)
    event_type = Column(String(120), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    conversation_id = Column(String(100), nullable=True, index=True)
    session_id = Column(String(100), nullable=True, index=True)
    stage = Column(String(100), nullable=True, index=True)
    entity_type = Column(String(50), nullable=True)
    entity_id = Column(String(100), nullable=True, index=True)
    summary = Column(Text, nullable=False)
    payload = Column(JSON, default=dict, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False, index=True)

    project = relationship("Project", backref="trace_events")


class ModuleExecutionRecord(Base):
    """跨模块 AI 执行结果持久化记录。

    将 AI Runtime 的模块执行结果（ModuleExecutionResult）落库，
    供 data_access / ontology_modeling / mapping_rule_design 等模块查询。
    """

    __tablename__ = "module_execution_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    record_id = Column(String(100), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    module = Column(String(64), nullable=False, index=True)
    execution_status = Column(String(32), default="draft", nullable=False, index=True)
    runtime_type = Column(String(64), nullable=True, index=True)

    # 关联的模块实体 ID
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True, index=True)
    session_id = Column(String(100), nullable=True, index=True)
    task_id = Column(String(100), nullable=True, index=True)
    conversation_id = Column(String(100), nullable=True, index=True)

    # 执行摘要与结构化结果
    summary = Column(Text, nullable=True)
    task_ref = Column(JSON, default=dict, nullable=False)
    artifact_ref = Column(JSON, default=dict, nullable=False)
    jump_target = Column(JSON, default=dict, nullable=False)
    suggested_actions = Column(JSON, default=list, nullable=False)

    should_execute_now = Column(Boolean, default=False, nullable=False)

    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    project = relationship("Project", backref="module_execution_records")

    __table_args__ = (
        Index("idx_module_exec_records_project_module", "project_id", "module"),
        Index("idx_module_exec_records_module_entity", "module", "datasource_id"),
        Index("idx_module_exec_records_conv", "conversation_id"),
    )


class ConversationTimelineEvent(Base):
    """对话时间线事件表（新架构）。

    存储 Harness Runtime 产生的结构化 TimelineItem，
    替代旧的 TraceEvent 压缩存储方案。
    """

    __tablename__ = "conversation_timeline_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(100), nullable=False, index=True)
    message_id = Column(String(100), nullable=True, index=True)
    sequence = Column(Integer, nullable=False)
    event_type = Column(String(120), nullable=False, index=True)
    event_data = Column(JSON, nullable=False)
    visibility = Column(String(20), nullable=False, default="user_safe", index=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    __table_args__ = (
        Index("idx_timeline_events_conv_seq", "conversation_id", "sequence"),
        Index("idx_timeline_events_msg_seq", "message_id", "sequence"),
        Index("idx_timeline_events_type", "event_type"),
    )


class ConversationGoal(Base):
    """会话级持久目标（对齐 DSH same-session goal）。

    由 Harness Agent 经 Goal 工具创建/更新（objective 是用户请求的建模目标，
    agent 理解后落库），用户侧经 GoalBar（REST API）编辑/暂停/恢复/清除。
    一个会话同一时刻至多一个当前目标（conversation_id 唯一）。
    """

    __tablename__ = "conversation_goals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    goal_id = Column(String(100), unique=True, nullable=False, index=True)
    conversation_id = Column(
        String(100),
        ForeignKey("conversation_sessions.conversation_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )

    objective = Column(Text, nullable=False)
    phase = Column(String(30), nullable=False, default="active", index=True)  # active/paused/blocked/complete
    stage = Column(String(120), nullable=True)  # 建模方法论当前阶段（如「2 核心对象」，由 Agent 经 conversation_goal 上报）
    blocked_reason = Column(Text, nullable=True)
    max_goal_rounds = Column(Integer, nullable=False, default=30)
    rounds_started = Column(Integer, nullable=False, default=0)
    revision = Column(Integer, nullable=False, default=1)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)


class ConversationQueueItem(Base):
    """会话排队消息。

    用户在选择「排队」发送方式时，消息先进入本表而非立即成为用户消息；
    排队项可编辑/删除，或经「插队（steer）」立即投递。被消费（steer 或自动
    排空）后由调用方生成 ConversationMessage 并删除本行（消息本身即持久事实）。
    """

    __tablename__ = "conversation_queue_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    queue_item_id = Column(String(100), unique=True, nullable=False, index=True)
    conversation_id = Column(
        String(100),
        ForeignKey("conversation_sessions.conversation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    content = Column(Text, nullable=False)
    attachments = Column(JSON, default=list, nullable=False)
    execution_context = Column(JSON, default=dict, nullable=True)
    placement = Column(String(20), nullable=False, default="queued", index=True)  # queued/steering

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)
