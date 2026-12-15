"""Project runtime configuration projected onto ChatLiteLLM constructor options."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import os
from typing import Any

from app.schemas.ai_runtime_events import RuntimeLLMConfig


_OPENAI_COMPAT_PROVIDER_ALIASES = {
    "",
    "configured",
    "custom",
    "openai_compat",
    "openai-compatible",
    "openai_compatible",
    "private",
}

#: LiteLLM 版本升级时补面用（正常情况下前缀集合以 ``litellm.provider_list`` 为准）。
_FALLBACK_PROVIDER_PREFIXES = frozenset(
    {
        "anthropic",
        "azure",
        "bedrock",
        "cohere",
        "dashscope",
        "deepseek",
        "fireworks_ai",
        "gemini",
        "groq",
        "huggingface",
        "mistral",
        "moonshot",
        "nvidia_nim",
        "ollama",
        "openai",
        "openai_like",
        "openrouter",
        "together_ai",
        "vertex_ai",
        "voyage_ai",
        "xai",
        "zhipu",
    }
)


def prepare_litellm_environment() -> None:
    """Select the bundled cost map before LiteLLM imports its global registry."""
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")


# LiteLLM reads this variable during import, before its normal runtime knobs exist.
prepare_litellm_environment()


def configure_litellm_runtime() -> None:
    """Apply privacy-safe process defaults before creating LiteLLM clients."""
    prepare_litellm_environment()
    import litellm

    litellm.telemetry = False
    litellm.turn_off_message_logging = True
    litellm.suppress_debug_info = True


def resolve_runtime_api_key(config: RuntimeLLMConfig) -> str | None:
    """Allow explicitly selected private endpoints to run without authentication."""
    if config.api_key:
        return config.api_key
    if str(config.provider or "").strip().lower() in _OPENAI_COMPAT_PROVIDER_ALIASES:
        return "not-required"
    return None


def _provider_name(value: str | None) -> str:
    normalized = str(value or "").strip().lower()
    return "openai" if normalized in _OPENAI_COMPAT_PROVIDER_ALIASES else normalized


@lru_cache(maxsize=1)
def _known_provider_prefixes() -> frozenset[str]:
    """LiteLLM 认识的 provider 前缀（小写）。

    用来区分「模型名里的命名空间斜杠」和「用户显式写的 provider 前缀」：
    `Qwen/Qwen3.8-27B`（SiliconFlow 的模型 id）与 `openai/Qwen/Qwen3.8-27B`
    只差一个前缀，但前者会被 LiteLLM 当成 provider=qwen 直接报
    `LLM Provider NOT provided`（2026-10-30 真机）。
    """

    try:
        import litellm

        values = {
            str(getattr(provider, "value", provider)).strip().lower()
            for provider in (getattr(litellm, "provider_list", None) or [])
        }
    except Exception:  # pragma: no cover - LiteLLM 不可用时退回静态表
        values = set()
    return frozenset(values) | _FALLBACK_PROVIDER_PREFIXES


def _model_name(config: RuntimeLLMConfig) -> str:
    """把配置映射为 LiteLLM 的 `provider/model`，保留网关模型 ID。"""

    model = str(config.model or "").strip()
    configured_provider = str(config.provider or "").strip().lower()
    if configured_provider in _OPENAI_COMPAT_PROVIDER_ALIASES:
        # 网关模型 ID 可以包含 deepseek/ 等命名空间，连接协议才决定 SDK 路由。
        # 已有配置可能手动添加过 openai/，保留这一写法以免重复加前缀。
        return model if model.startswith("openai/") else f"openai/{model}"

    if not model:
        return f"{_provider_name(config.provider)}/"
    namespace, separator, _ = model.partition("/")
    if (
        separator
        and namespace.islower()
        and namespace in _known_provider_prefixes()
    ):
        return model
    return f"{_provider_name(config.provider)}/{model}"


def _reasoning_off(config: RuntimeLLMConfig) -> bool:
    """这一档模型请求是不是「关闭思考」。

    与 ``RuntimeLLMConfig.from_db_config`` 的 ``reasoning_enabled`` 同源；
    再多看一次 effort，兼容调用方只改了 effort 没同步 enabled 的旧数据。
    """
    if not config.reasoning_enabled:
        return True
    return str(config.reasoning_effort or "").strip().lower() in {"", "none", "off", "disabled"}


def _reasoning_effort(config: RuntimeLLMConfig) -> str | None:
    provider_extra = config.provider_extra or {}
    if config.request_profile == "chat_template_kwargs" or "chat_template_kwargs" in provider_extra:
        return None

    configured_provider = str(config.provider or "").strip().lower()
    if configured_provider in _OPENAI_COMPAT_PROVIDER_ALIASES:
        return None

    effort = str(config.reasoning_effort or "none").strip().lower()
    if effort != "maximum":
        return effort
    if configured_provider == "deepseek":
        return "max"
    if configured_provider == "openai":
        return "xhigh"
    return "high"


def build_chat_litellm_kwargs(
    config: RuntimeLLMConfig,
    *,
    max_retries: int = 1,
) -> dict[str, Any]:
    configure_litellm_runtime()
    provider_extra = deepcopy(config.provider_extra or {})
    configured_provider = str(config.provider or "").strip().lower()
    reasoning_off = _reasoning_off(config)
    if config.request_profile == "chat_template_kwargs":
        chat_template = provider_extra.get("chat_template_kwargs")
        if not isinstance(chat_template, dict):
            chat_template = {}
        else:
            chat_template = deepcopy(chat_template)
        chat_template["enable_thinking"] = not reasoning_off
        provider_extra["chat_template_kwargs"] = chat_template
    elif configured_provider == "deepseek":
        provider_extra["thinking"] = {
            "type": "disabled" if reasoning_off else "enabled"
        }
    model_kwargs: dict[str, Any] = {
        "parallel_tool_calls": bool(config.parallel_tool_calls),
    }
    if provider_extra:
        model_kwargs["extra_body"] = provider_extra

    effort = _reasoning_effort(config)
    if effort is not None:
        model_kwargs["reasoning_effort"] = effort

    kwargs: dict[str, Any] = {
        "model": _model_name(config),
        "api_base": config.base_url,
        "api_key": resolve_runtime_api_key(config),
        "streaming": True,
        "stream_options": {"include_usage": True} if config.stream_usage else None,
        "request_timeout": config.timeout_seconds,
        "max_tokens": config.max_output_tokens,
        "max_retries": max(0, int(max_retries)),
        "model_kwargs": model_kwargs,
    }
    if effort in {None, "none"} and config.temperature is not None:
        kwargs["temperature"] = config.temperature
    return kwargs


def build_completion_litellm_kwargs(
    config: RuntimeLLMConfig,
    *,
    max_retries: int = 1,
) -> dict[str, Any]:
    """Project runtime config onto LiteLLM SDK ``acompletion`` options."""
    chat_kwargs = build_chat_litellm_kwargs(config, max_retries=max_retries)
    model_kwargs = dict(chat_kwargs.pop("model_kwargs", {}) or {})
    request_timeout = chat_kwargs.pop("request_timeout", config.timeout_seconds)
    streaming = bool(chat_kwargs.pop("streaming", False))
    retries = chat_kwargs.pop("max_retries", max_retries)

    result = {
        **chat_kwargs,
        "timeout": request_timeout,
        "stream": streaming,
        "num_retries": retries,
    }
    for key in ("extra_body", "reasoning_effort", "parallel_tool_calls"):
        if key in model_kwargs:
            result[key] = model_kwargs[key]
    return {key: value for key, value in result.items() if value is not None}
