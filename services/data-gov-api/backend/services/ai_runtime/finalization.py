"""Deterministic completion and quality policy helpers for Harness turns."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def build_quality_review_skipped_event(*, reason: str) -> dict[str, Any]:
    normalized_reason = str(reason or "quality_result_not_observed").strip()
    summaries = {
        "terminal_runtime_error": "运行时异常导致 required 质检未执行。",
        "user_cancelled": "用户停止本轮执行，required 质检未执行。",
        "system_error": "系统异常导致 required 质检未执行。",
        "client_disconnected": "执行流中断，required 质检未执行。",
        "runtime_interrupted": "执行服务中断，本轮质检未能完成。",
        "missing_terminal_event": "运行未形成正常终态，required 质检未执行。",
        "quality_result_not_observed": "本轮未观察到 required 质检结论。",
    }
    summary = summaries.get(normalized_reason, "本轮 required 质检未执行。")
    return {
        "event_type": "quality_review_skipped",
        "agent_role": "quality",
        "status": "skipped",
        "quality_status": "skipped",
        "reason": normalized_reason,
        "summary": summary,
        "display": {
            "title": "质检未执行",
            "summary": summary,
            "block_kind": "state",
            "presentation_kind": "validation",
            "agent_role": "quality",
        },
    }


def quality_review_required(skill_pack: Mapping[str, Any] | None) -> bool:
    policy = (skill_pack or {}).get("runtime_quality_policy")
    if not isinstance(policy, Mapping):
        return False
    activation = (
        policy.get("activation")
        if isinstance(policy.get("activation"), Mapping)
        else {}
    )
    failure_behavior = (
        policy.get("failure_behavior")
        if isinstance(policy.get("failure_behavior"), Mapping)
        else {}
    )
    return bool(
        activation.get("triggered") is True
        and (
            str(activation.get("mode") or "").strip().lower() == "required"
            or failure_behavior.get("blocking") is True
        )
    )
