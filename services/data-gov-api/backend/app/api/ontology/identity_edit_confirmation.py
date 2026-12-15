"""HTTP decision boundary shared by class, canvas and bulk editors. Never approves migration."""

from fastapi import HTTPException
from services.modeling_identity_feedback import identity_effect
from services.modeling_operation_feedback import (
    DecisionSigningUnavailable,
    decision_ref,
    valid_decision_ref,
)


def present_identity_edit(feedback, project, actor):
    if not feedback.get("issues"):
        return feedback
    try:
        return {
            **feedback,
            "decision_ref": decision_ref(project, actor, identity_effect(feedback)),
        }
    except DecisionSigningUnavailable as exc:
        raise HTTPException(
            503, detail={"code": "modeling_decision_unavailable", "message": str(exc)}
        ) from exc


def require_identity_edit(feedback, project, actor, request):
    if not feedback.get("issues"):
        return
    if request.identity_decision == "draft_only" and valid_decision_ref(
        request.identity_decision_ref, project, actor, identity_effect(feedback)
    ):
        return
    # Return the freshly computed impact to an older/stale editor, without executing any write.
    raise HTTPException(
        409,
        detail={
            "code": "identity_decision_required",
            "message": feedback["message"],
            "outcome": "not_applied",
            "feedback": present_identity_edit(feedback, project, actor),
        },
    )
