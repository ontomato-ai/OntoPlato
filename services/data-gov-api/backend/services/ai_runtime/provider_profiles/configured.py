from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.schemas.ai_runtime_events import RuntimeLLMConfig
from services.ai_runtime.reasoning import build_reasoning_request_options

from .base import BaseProviderProfile


class ConfiguredProviderProfile(BaseProviderProfile):
    """Provider profile driven only by the system LLM configuration.

    The runtime must not branch on hard-coded vendor names. System Settings
    provides base_url/model/api_key/config; this profile only normalizes the
    common OpenAI-compatible request shape and resolves supported reasoning flags.
    """

    @property
    def provider_key(self) -> str:
        return "configured"

    def resolve_api_mode(self, llm_config: RuntimeLLMConfig) -> str:
        return llm_config.api_mode or "chat_completions"

    def build_request_extras(
        self,
        llm_config: RuntimeLLMConfig,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        top_level: Dict[str, Any] = {}
        extra_body: Dict[str, Any] = {}
        reasoning = build_reasoning_request_options(
            model_name=llm_config.model,
            base_url=llm_config.base_url,
            configured_effort=llm_config.reasoning_effort,
            enabled=llm_config.reasoning_enabled,
        )

        is_responses = llm_config.api_mode == "responses"
        if llm_config.max_output_tokens is not None:
            top_level[
                "max_output_tokens" if is_responses else "max_tokens"
            ] = llm_config.max_output_tokens

        if llm_config.temperature is not None and not reasoning.omit_sampling_parameters:
            top_level["temperature"] = llm_config.temperature

        if llm_config.stream_usage and not is_responses:
            top_level["stream_options"] = {"include_usage": True}

        provider_extra = dict(llm_config.provider_extra or {})
        provider_extra.pop("reasoning", None)
        provider_extra.pop("reasoning_effort", None)
        provider_extra.pop("enable_thinking", None)
        provider_extra.pop("think", None)
        provider_extra.pop("thinking", None)
        extra_body.update(provider_extra)

        if is_responses:
            if reasoning.responses_reasoning:
                top_level["reasoning"] = reasoning.responses_reasoning
        else:
            top_level.update(reasoning.chat_top_level)
            extra_body.update(reasoning.extra_body)

        return top_level, extra_body

    def sanitize_tools(
        self,
        tools: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        return tools
