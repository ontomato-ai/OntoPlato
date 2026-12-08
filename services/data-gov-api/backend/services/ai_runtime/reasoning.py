"""Provider-aware reasoning request options for configured general LLMs."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal

from services.ai_runtime.provider_resolution import resolve_configured_provider


ReasoningFamily = Literal["deepseek", "openai", "unknown"]
LogicalReasoningEffort = Literal[
    "none", "minimal", "low", "medium", "high", "maximum"
]

_EFFORT_ALIASES = {
    "off": "none",
    "disabled": "none",
    "max": "maximum",
    "xhigh": "maximum",
}
_SUPPORTED_EFFORTS = {"none", "minimal", "low", "medium", "high", "maximum"}
_OPENAI_REASONING_MODEL = re.compile(
    r"(?:^|[/_-])(?:gpt-5(?:[.\w-]*)?|chatgpt-5(?:[.\w-]*)?|o\d(?:[.\w-]*)?)(?:$|[/_-])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ReasoningRequestOptions:
    family: ReasoningFamily
    logical_effort: LogicalReasoningEffort
    enabled: bool
    chat_top_level: dict[str, Any] = field(default_factory=dict)
    extra_body: dict[str, Any] = field(default_factory=dict)
    responses_reasoning: dict[str, Any] | None = None
    omit_sampling_parameters: bool = False


def normalize_reasoning_effort(
    value: Any,
    *,
    scene: str = "default",
) -> LogicalReasoningEffort:
    """Normalize persisted UI values without exposing provider-specific names."""
    normalized_scene = (scene or "default").strip().lower()
    if normalized_scene == "embedding":
        return "none"
    normalized = str(value or "").strip().lower()
    normalized = _EFFORT_ALIASES.get(normalized, normalized)
    if normalized not in _SUPPORTED_EFFORTS:
        return "none"
    return normalized  # type: ignore[return-value]


def detect_reasoning_family(model_name: str, base_url: str | None = None) -> ReasoningFamily:
    model = (model_name or "").strip().lower()
    if resolve_configured_provider(None, base_url) == "deepseek":
        return "deepseek"
    if _OPENAI_REASONING_MODEL.search(model):
        return "openai"
    return "unknown"


def build_reasoning_request_options(
    *,
    model_name: str,
    base_url: str | None = None,
    configured_effort: Any = None,
    scene: str = "default",
    enabled: bool = True,
) -> ReasoningRequestOptions:
    effort = normalize_reasoning_effort(configured_effort, scene=scene)
    family = detect_reasoning_family(model_name, base_url)
    if (scene or "default").strip().lower() == "embedding":
        return ReasoningRequestOptions(
            family=family,
            logical_effort="none",
            enabled=False,
        )

    active = enabled and effort != "none" and family != "unknown"
    if not active:
        chat_top_level: dict[str, Any] = {}
        extra_body: dict[str, Any] = {}
        responses_reasoning: dict[str, Any] | None = None
        if family == "deepseek":
            extra_body = {"thinking": {"type": "disabled"}}
        elif family == "openai":
            chat_top_level = {"reasoning_effort": "none"}
            responses_reasoning = {"effort": "none"}
        return ReasoningRequestOptions(
            family=family,
            logical_effort=effort,
            enabled=False,
            chat_top_level=chat_top_level,
            extra_body=extra_body,
            responses_reasoning=responses_reasoning,
        )

    provider_effort = _provider_effort(family, effort)
    if family == "deepseek":
        return ReasoningRequestOptions(
            family=family,
            logical_effort=effort,
            enabled=True,
            chat_top_level={"reasoning_effort": provider_effort},
            extra_body={"thinking": {"type": "enabled"}},
            omit_sampling_parameters=True,
        )

    return ReasoningRequestOptions(
        family=family,
        logical_effort=effort,
        enabled=True,
        chat_top_level={"reasoning_effort": provider_effort},
        responses_reasoning={"effort": provider_effort},
        omit_sampling_parameters=True,
    )


def _provider_effort(
    family: ReasoningFamily,
    effort: LogicalReasoningEffort,
) -> str:
    if effort == "maximum":
        return "max" if family == "deepseek" else "xhigh"
    if family == "deepseek":
        return "high"
    return effort
