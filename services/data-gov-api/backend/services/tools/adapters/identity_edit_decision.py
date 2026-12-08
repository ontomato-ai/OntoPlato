"""Prompt once per proposed historical key change, before any batch domains/attributes are written."""

from contextvars import ContextVar
from hashlib import sha256
import json
from services.tools.adapters.modeling_decision_input import (
    AskContractError,
    BoundDecisionExpired,
    ask_bound_choice,
)


# Internal call-stack state, never sourced from tool parameters. A batch authorization
# covers only the exact per-entity deltas that were actually shown to the user.
accepted_identity_edits = ContextVar("accepted_identity_edits", default=frozenset())


def choose_identity_edits(feedback, *, project, actor, thread):
    if not feedback or not feedback.get("issues"):
        return None, None

    def digest(value):
        return sha256(
            json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()
        ).hexdigest()

    edits = {
        digest(
            [
                actor,
                thread,
                project,
                feedback.get("ontology_id"),
                feedback.get("baseline_id"),
                *([feedback["remapping_effect"]] if feedback.get("remapping_effect") else []),
                i["target"],
                (feedback.get("before_contracts") or {}).get(i["target"]),
                i["details"],
            ]
        )
        for i in feedback["issues"]
    }
    if edits <= accepted_identity_edits.get():
        return None, None
    try:
        choice = ask_bound_choice(
            project=project,
            actor=actor,
            thread=thread,
            operation="identity",
            effect=digest(sorted(edits)),
            header="对象身份变化",
            question=feedback["message"],
            detail="；".join(i["reason"] for i in feedback["issues"]),
            options=[
                {"value": "cancel", "label": "暂不修改"},
                {"value": "draft", "label": "仅保存草稿，不迁移历史 ID"},
            ],
        )
    except BoundDecisionExpired as exc:
        return (
            {
                "success": False,
                "outcome": "not_applied",
                "code": exc.reason,
                "error": str(exc),
                "next_action": "重新预览同一份变更，使用新的 effect 发起提交，并请用户回答本轮确认卡。",
            },
            "decision_expired",
            False,
        ), None
    except AskContractError as exc:
        return ({"success": False, "outcome": "not_applied", "error": str(exc)}, "validation_failed", False), None
    if choice != "draft":
        return (
            {
                "success": True,
                "outcome": "not_applied",
                "feedback": feedback,
                "business_refresh_events": [],
            },
            "completed",
            True,
        ), None
    return None, accepted_identity_edits.set(accepted_identity_edits.get() | edits)
