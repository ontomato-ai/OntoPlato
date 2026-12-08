from __future__ import annotations

from pydantic import BaseModel, Field, field_validator
from typing import Any, Dict, List, Literal, Optional

# ---------------------------------------------------------------------------
# RuntimeLLMConfig
# ---------------------------------------------------------------------------

class RuntimeLLMConfig(BaseModel):
    """从 DB LLMConfig + 场景上下文投影出的运行时 LLM 配置。"""

    provider: str = "openai_compat"
    request_profile: Literal["standard", "chat_template_kwargs"] = "standard"
    model: str
    base_url: Optional[str] = None
    api_key: Optional[str] = None

    api_mode: Literal[
        "chat_completions",
        "responses",
        "anthropic_messages",
        "gemini_compat",
    ] = "chat_completions"

    temperature: Optional[float] = 0.7
    max_output_tokens: Optional[int] = None
    timeout_seconds: int = 300

    # --- reasoning / thinking ---
    reasoning_effort: Literal[
        "none", "minimal", "low", "medium", "high", "maximum"
    ] = "none"
    reasoning_enabled: bool = Field(default_factory=lambda data: data["reasoning_effort"] != "none")
    reasoning_budget_tokens: Optional[int] = None

    # --- tool-calling ---
    stream_usage: bool = True
    tool_choice_mode: Literal["auto", "required", "none"] = "auto"
    parallel_tool_calls: bool = True

    # --- 消息序列化兼容 ---
    # 严格 OpenAI 兼容网关（如 SiliconFlow 的 Qwen 端点）只接受一条、且必须在开头的
    # system 消息；Harness 每轮会发多条 system，默认合并成一条再发。
    merge_system_messages: bool = True

    # --- provider-specific passthrough (already sanitized by profile) ---
    provider_extra: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("reasoning_effort", mode="before")
    @classmethod
    def normalize_reasoning_effort_value(cls, value: Any) -> str:
        from services.ai_runtime.reasoning import normalize_reasoning_effort

        return normalize_reasoning_effort(value)

    @classmethod
    def from_db_config(
        cls,
        db_config: Dict[str, Any],
        *,
        scene: str = "default",
        overrides: Optional[Dict[str, Any]] = None,
        policy: Optional[Dict[str, Any]] = None,
    ) -> "RuntimeLLMConfig":
        """从 llm_service 返回的配置字典构建运行时配置。

        ``db_config`` 的 ``config`` 子字段会经 Profile 层面再做精简，
        这里只做基础字段映射。

        ``policy`` 是 AI 运行策略（`ai_runtime.timeout_policy`）；超时按
        「模型档案显式覆盖 → 策略 → 场景默认」解析（见
        `services.llm_service.resolve_llm_timeout_seconds`）。
        """
        extra = dict(db_config.get("config") or {})
        from services.ai_runtime.reasoning import normalize_reasoning_effort
        from services.ai_runtime.provider_resolution import resolve_compatibility_profile
        from services.llm_service import resolve_llm_timeout_seconds

        provider, request_profile = resolve_compatibility_profile(
            extra.get("compatibility_profile"),
            db_config.get("provider") or extra.get("provider"),
            db_config.get("base_url"),
        )

        reasoning_effort = normalize_reasoning_effort(
            extra.get("reasoning_effort"),
            scene=scene,
        )
        merged = {
            "provider": provider,
            "request_profile": request_profile,
            "model": db_config.get("model_name", "configured-model"),
            "base_url": db_config.get("base_url"),
            "api_key": db_config.get("api_key"),
            "temperature": extra.get("temperature", 0.7),
            "max_output_tokens": extra.get("max_tokens"),
            "timeout_seconds": resolve_llm_timeout_seconds(extra, scene=scene, policy=policy),
            "reasoning_enabled": reasoning_effort != "none",
            "reasoning_effort": reasoning_effort,
            "api_mode": extra.get("api_mode", "chat_completions"),
            "stream_usage": extra.get("stream_usage", True),
            "parallel_tool_calls": extra.get("parallel_tool_calls", True),
            "merge_system_messages": extra.get("merge_system_messages", True),
            "provider_extra": extra.get("provider_extra", {}),
        }
        if overrides:
            merged.update(overrides)
        return cls(**merged)


# ---------------------------------------------------------------------------
# RuntimeMessage
# ---------------------------------------------------------------------------

class RuntimeMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    name: Optional[str] = None
    tool_call_id: Optional[str] = None
    extra: Dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# ExecutionRuntimeRequest
# ---------------------------------------------------------------------------

class ExecutionRuntimeRequest(BaseModel):
    """业务层传给 Harness Runtime 的统一请求对象。"""

    conversation_id: str
    project_id: Optional[int] = None
    module: str = "default"
    user_id: Optional[int] = None
    user_input: str
    stage: Optional[str] = None
    related_entity_type: Optional[str] = None
    related_entity_id: Optional[str] = None

    system_prompt: Optional[str] = None
    history_messages: List[RuntimeMessage] = Field(default_factory=list)

    # --- pack keys（当前阶段暂不全部落地，先预留） ---
    tool_pack_key: Optional[str] = None
    skill_pack_key: Optional[str] = None
    rule_pack_key: Optional[str] = None
    memory_pack_key: Optional[str] = None
    policy_pack_key: Optional[str] = None

    # --- LLM ---
    llm_scene: str = "default"
    reasoning_mode: str = "summary_only"
    stream_mode: str = "sse"


# ---------------------------------------------------------------------------
# NormalizedRuntimeEvent
# ---------------------------------------------------------------------------

class NormalizedRuntimeEvent(BaseModel):
    event_type: str
    conversation_id: str
    message_type: Optional[str] = None
    step_key: Optional[str] = None
    agent_key: Optional[str] = None
    summary: Optional[str] = None
    visibility: Literal["user_safe", "internal", "debug_only"] = "user_safe"
    structured_payload: Dict[str, Any] = Field(default_factory=dict)
    event_index: int = 0  # 单调递增序号，每个 SSE 事件一个
