"""Harness session context contract."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from services.ai_runtime.agent_profiles import AgentProfile
from services.ai_runtime.contracts import EntryEvent


class HarnessSessionContext(BaseModel):
    entry: EntryEvent
    session_id: str
    turn_id: str
    project_id: int | None = None
    user_id: int | None = None
    module: str
    stage: str | None = None
    agent_profile: AgentProfile
    conversation_pack: dict[str, Any] = Field(default_factory=dict)
    page_context_pack: dict[str, Any] = Field(default_factory=dict)
    file_pack: dict[str, Any] = Field(default_factory=dict)
    workspace_pack: dict[str, Any] = Field(default_factory=dict)
    artifact_pack: dict[str, Any] = Field(default_factory=dict)
    skill_pack: dict[str, Any] = Field(default_factory=dict)
    tool_pack: dict[str, Any] = Field(default_factory=dict)
    rule_pack: dict[str, Any] = Field(default_factory=dict)
    memory_pack: dict[str, Any] = Field(default_factory=dict)
    goal_pack: dict[str, Any] = Field(default_factory=dict)
    authorization_pack: dict[str, Any] = Field(default_factory=dict)
    prompt_pack: dict[str, Any] = Field(default_factory=dict)
    langgraph_config: dict[str, Any] = Field(default_factory=dict)
    execution_snapshot_id: int | None = None
