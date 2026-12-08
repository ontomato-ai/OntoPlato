"""专家 Agent（用户自定义 Agent）配置与发布版本模型。

方案落点：`docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md` §5，
按 2026-11-02 用户拍板反转 2026-09-25「撤回 Agent 平面」的决定，重新支持用户自定义 Agent。

两条不变量（实现时不得放宽）：

1. **运行时只认已发布版本快照**（`ai_agent_versions.snapshot`），不读 `ai_agents` 行的
   "当前编辑值"；`content_hash` 是复现标识（会话头 / 运行记录 / 审计引用它）。
2. **Agent 只能收窄、不能提权**：生效能力 = agent 声明 ∩ 用户权限 ∩ 项目边界，
   真正的写动作仍然由 `ToolGateway` 的写门禁把关（提示词不是授权来源）。

`tool_keys` / `skill_keys` 的 NULL 语义：**NULL = 全量（不额外收窄）**，`[]` = 不给，
非空 = 白名单。内置默认线（`builtin_key` 非空）由代码事实源
`services/ai_runtime/agent_profiles.py` 幂等镜像进来，只读。
"""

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
from sqlalchemy.orm import relationship

from app.database import Base


class AiAgent(Base):
    """专家 Agent 的当前配置行（草稿 / 已发布 / 内置镜像）。

    - `builtin_key` 非空 = 平台内置（只读，修改路径是"复制为我的"）；
    - `visibility`：`builtin` / `private` / `project`（MVP 只做这三种；`team/org` 留给后续）；
    - `status`：`draft` / `published` / `archived` / `disabled`；
    - `published_version_id` 指向 `ai_agent_versions`，运行时按它取快照。
    """

    __tablename__ = "ai_agents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    #: Agent 平面公开键：内置线 `builtin:<slug>`，用户自建 `user:<owner_id>:<serial>`
    agent_key = Column(String(64), unique=True, nullable=False, index=True)
    slug = Column(String(64), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    icon = Column(String(64), nullable=False, default="")
    summary = Column(Text, nullable=False, default="")
    category = Column(String(64), nullable=False, default="")
    greeting = Column(Text, nullable=False, default="")
    suggested_questions = Column(JSON, default=list, nullable=False)
    #: 人设 / 指令：渲染期叠加在「基座 + 领域包」之后（提示词不是授权来源）
    persona = Column(Text, nullable=False, default="")
    instructions = Column(Text, nullable=False, default="")
    #: 引用的平台领域包（如 `domains/ontology_modeling`）；NULL = 只给基座
    domain_pack_key = Column(String(120), nullable=True)
    #: 技能声明：NULL = 全量；[] = 不给技能；非空 = 白名单
    skill_keys = Column(JSON, nullable=True)
    #: 工具声明：NULL = 全量；[] = 不给工具；非空 = 白名单
    tool_keys = Column(JSON, nullable=True)
    #: 按「层 + 域」声明的收窄（内置线口径；MVP 不做表单，但字段与 API 透传保留）
    allowed_tool_layers = Column(JSON, nullable=True)
    extra_allowed_tool_keys = Column(JSON, default=list, nullable=False)
    denied_tool_domain_prefixes = Column(JSON, default=list, nullable=False)
    denied_tool_keys = Column(JSON, default=list, nullable=False)
    denied_tool_key_patterns = Column(JSON, default=list, nullable=False)
    model_profile = Column(String(64), nullable=False, default="default")
    temperature = Column(Float, nullable=True)
    max_steps = Column(Integer, nullable=False, default=12)
    allow_subagents = Column(Boolean, nullable=False, default=False)
    subagent_keys = Column(JSON, default=list, nullable=False)
    memory_scope = Column(JSON, default=list, nullable=False)
    knowledge_scope = Column(JSON, default=list, nullable=False)
    visibility = Column(String(16), nullable=False, default="private", index=True)
    #: 非空 = 平台内置（只读）
    builtin_key = Column(String(64), nullable=True, index=True)
    owner_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    project_id = Column(
        Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    tenant_id = Column(Integer, nullable=True)
    status = Column(String(16), nullable=False, default="draft", index=True)
    published_version_id = Column(Integer, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    versions = relationship(
        "AiAgentVersion",
        back_populates="agent",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("idx_ai_agents_visibility_status", "visibility", "status"),
        Index("idx_ai_agents_owner_status", "owner_user_id", "status"),
        Index("idx_ai_agents_project_status", "project_id", "status"),
    )


class AiAgentVersion(Base):
    """专家 Agent 的发布版本快照（运行时唯一事实源）。

    `snapshot` 是完整装配 JSON（与 `AgentProfile` 同名字段），`content_hash` 是它的
    规范化 hash：同一版本在任意会话/回放里 hash 必须一致，因此发布后快照不可改写。
    """

    __tablename__ = "ai_agent_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    agent_id = Column(
        Integer, ForeignKey("ai_agents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_no = Column(Integer, nullable=False, default=1)
    snapshot = Column(JSON, default=dict, nullable=False)
    content_hash = Column(String(80), nullable=False, index=True)
    change_summary = Column(Text, nullable=False, default="")
    #: 组装时三份资产 revision（用于复现/体检：提示词、Skill、Tool）
    prompt_revision = Column(String(120), nullable=False, default="")
    skill_revision = Column(String(120), nullable=False, default="")
    tool_revision = Column(String(120), nullable=False, default="")
    status = Column(String(16), nullable=False, default="published", index=True)
    published_at = Column(DateTime, nullable=True)
    published_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    rollback_of_version_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    agent = relationship("AiAgent", back_populates="versions")

    __table_args__ = (
        Index("idx_ai_agent_versions_agent_version", "agent_id", "version_no", unique=True),
    )
