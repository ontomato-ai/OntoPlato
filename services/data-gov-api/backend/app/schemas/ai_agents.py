"""用户自定义 Agent 的 API 契约（`/api/v1/ai/agents`）。

方案 `docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md` §5。

字段语义（与 DB / 运行时快照一致，不得放宽）：

- `tool_keys` / `skill_keys`：**`null` = 全量**、`[]` = 不给、非空 = 白名单；
  更新时"字段不传 = 不改"，显式传 `null` = 改成全量（API 用 `exclude_unset` 区分）。
- `model_profile`：平台档位字符串（`default` / `reasoning` / `light` …），本层不强制枚举。
- `allowed_tool_layers` / `denied_*`：MVP 不做表单，但模型字段与 API 透传保留。
- 内置 Agent（`builtin_key` 非空）只读：写操作统一 403。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class AgentCreateRequest(BaseModel):
    """新建 Agent（草稿；发布后才能用于新会话）。"""

    name: str = Field(..., min_length=1, max_length=200)
    icon: str = ""
    summary: str = ""
    category: str = ""
    greeting: str = ""
    suggested_questions: list[str] = Field(default_factory=list)
    persona: str = ""
    instructions: str = ""
    domain_pack_key: Optional[str] = None
    skill_keys: Optional[list[str]] = None
    tool_keys: Optional[list[str]] = None
    allowed_tool_layers: Optional[list[str]] = None
    extra_allowed_tool_keys: list[str] = Field(default_factory=list)
    denied_tool_domain_prefixes: list[str] = Field(default_factory=list)
    denied_tool_keys: list[str] = Field(default_factory=list)
    denied_tool_key_patterns: list[str] = Field(default_factory=list)
    model_profile: str = "default"
    temperature: Optional[float] = None
    max_steps: int = Field(default=12, ge=1, le=64)
    allow_subagents: bool = False
    subagent_keys: list[str] = Field(default_factory=list)
    memory_scope: list[str] = Field(default_factory=list)
    knowledge_scope: list[str] = Field(default_factory=list)
    visibility: Literal["private", "project"] = "private"
    project_id: Optional[int] = None


class AgentUpdateRequest(BaseModel):
    """编辑草稿：字段全部可选，只改传了的（显式 null 对声明字段 = 全量）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    icon: Optional[str] = None
    summary: Optional[str] = None
    category: Optional[str] = None
    greeting: Optional[str] = None
    suggested_questions: Optional[list[str]] = None
    persona: Optional[str] = None
    instructions: Optional[str] = None
    domain_pack_key: Optional[str] = None
    skill_keys: Optional[list[str]] = None
    tool_keys: Optional[list[str]] = None
    allowed_tool_layers: Optional[list[str]] = None
    extra_allowed_tool_keys: Optional[list[str]] = None
    denied_tool_domain_prefixes: Optional[list[str]] = None
    denied_tool_keys: Optional[list[str]] = None
    denied_tool_key_patterns: Optional[list[str]] = None
    model_profile: Optional[str] = None
    temperature: Optional[float] = None
    max_steps: Optional[int] = Field(default=None, ge=1, le=64)
    allow_subagents: Optional[bool] = None
    subagent_keys: Optional[list[str]] = None
    memory_scope: Optional[list[str]] = None
    knowledge_scope: Optional[list[str]] = None
    visibility: Optional[Literal["private", "project"]] = None
    project_id: Optional[int] = None


class AgentPublishRequest(BaseModel):
    change_summary: str = ""


class AgentResponse(BaseModel):
    """Agent 列表/详情响应（`tool_keys`/`skill_keys` 全量时为 `null`）。"""

    id: Optional[int] = None
    agent_key: str
    slug: str = ""
    name: str
    icon: str = ""
    summary: str = ""
    category: str = ""
    greeting: str = ""
    suggested_questions: list[str] = Field(default_factory=list)
    persona: str = ""
    instructions: str = ""
    domain_pack_key: Optional[str] = None
    skill_keys: Optional[list[str]] = None
    tool_keys: Optional[list[str]] = None
    allowed_tool_layers: Optional[list[str]] = None
    extra_allowed_tool_keys: list[str] = Field(default_factory=list)
    denied_tool_domain_prefixes: list[str] = Field(default_factory=list)
    denied_tool_keys: list[str] = Field(default_factory=list)
    denied_tool_key_patterns: list[str] = Field(default_factory=list)
    model_profile: str = "default"
    temperature: Optional[float] = None
    max_steps: int = 12
    allow_subagents: bool = False
    subagent_keys: list[str] = Field(default_factory=list)
    memory_scope: list[str] = Field(default_factory=list)
    knowledge_scope: list[str] = Field(default_factory=list)
    visibility: str = "private"
    builtin_key: Optional[str] = None
    owner_user_id: Optional[int] = None
    project_id: Optional[int] = None
    status: str = "draft"
    published_version_id: Optional[int] = None
    published_content_hash: Optional[str] = None
    is_builtin: bool = False
    can_edit: bool = False
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class AgentVersionResponse(BaseModel):
    """发布版本快照元信息（`snapshot` 用于复现校验）。"""

    id: int
    agent_id: int
    version_no: int
    content_hash: str
    change_summary: str = ""
    status: str = "published"
    prompt_revision: str = ""
    skill_revision: str = ""
    tool_revision: str = ""
    published_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    snapshot: dict[str, Any] = Field(default_factory=dict)
