"""Trusted Harness interrupt for this particular requested scope transition."""

from services.tools.adapters.modeling_decision_input import (
    ask_bound_choice,
    AskContractError,
)
from services.modeling_operation_feedback import decision_ref
from services.ontology_modeling_scope import ModelingScopeError


async def ask_scope_decision(db, impact, user_id, session_id):
    project = impact["project_id"]
    feedback = impact["feedback"]
    # The authenticated resume endpoint checks the pending ask id. The structured
    # answer also includes this question id, bound to actor, thread, impact and TTL.
    refs = feedback["affected_refs"]
    labels = [
        str(
            i.get("target_key")
            or i.get("mapping_key")
            or i.get("field_name")
            or i["kind"]
        )
        for i in refs[:10]
    ]
    try:
        choice = ask_bound_choice(
            project=project,
            actor=user_id,
            thread=session_id,
            operation="scope",
            effect=impact["impact_hash"],
            header="调整建模范围",
            question=feedback["message"],
            detail="受影响的引用：" + "、".join(labels),
            options=[
                {"value": "keep_source", "label": "保留来源（不改范围）"},
                {"value": "review_references", "label": "先查看和改绑引用（暂不排除）"},
                {"value": "apply_with_pending", "label": "仍然排除，保留待处理引用"},
            ],
        )
    except AskContractError as error:
        raise ModelingScopeError("scope_impact_changed", str(error)) from error
    return choice, decision_ref(
        project, user_id, impact["impact_hash"]
    ) if choice == "apply_with_pending" else None
