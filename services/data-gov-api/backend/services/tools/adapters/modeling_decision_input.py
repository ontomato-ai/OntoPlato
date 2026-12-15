"""Bind a real Harness answer to the actor, thread, operation, current effect and expiry."""

from hashlib import sha256
import time
from langgraph.types import interrupt
from services.ai_runtime.user_input_contract import (
    AskContractError,
    build_user_input_request,
    normalize_ask_answer,
)
from services.modeling_operation_feedback import (
    DecisionSigningUnavailable,
    decision_ref,
    valid_decision_ref,
)


class BoundDecisionExpired(AskContractError):
    """The prior confirmation cannot authorize this execution."""

    def __init__(self, reason):
        self.reason = reason
        message = ('确认超过 15 分钟有效期，本次未应用。' if reason == 'confirmation_expired'
                   else '确认与本次操作范围不匹配，本次未应用。')
        super().__init__(message)


def ask_bound_choice(
    *, project, actor, thread, operation, effect, header, question, options, detail=""
):
    if not actor or not thread:
        raise AskContractError("需从当前用户的建模对话确认本次操作。")
    binding = sha256(f"{operation}:{thread}:{effect}".encode()).hexdigest()
    prefix = operation + "_"
    try:
        qid = prefix + decision_ref(project, actor, binding)
    except DecisionSigningUnavailable as exc:
        raise AskContractError(str(exc)) from exc
    request = build_user_input_request(
        questions=[
            {
                "id": qid,
                "header": header,
                "question": question,
                "detail": detail,
                "input_kind": "single_choice",
                "options": options,
                "required": True,
            }
        ]
    )
    raw = interrupt(request)
    answers = raw.get("answers") if isinstance(raw, dict) else None
    item = (
        answers[0]
        if isinstance(answers, list)
        and len(answers) == 1
        and isinstance(answers[0], dict)
        else {}
    )
    received = str(item.get("id") or "")
    if not received.startswith(prefix) or not valid_decision_ref(
        received[len(prefix) :], project, actor, binding
    ):
        deadline = received[len(prefix):].partition('.')[0] if received.startswith(prefix) else ''
        reason = ('confirmation_expired' if deadline.isascii() and deadline.isdecimal()
                  and len(deadline) <= 12 and int(deadline) < int(time.time())
                  else 'confirmation_scope_changed')
        raise BoundDecisionExpired(reason)
    answer = normalize_ask_answer(
        raw, [{**request["questions"][0], "id": received}], allow_legacy=False
    )
    selected = answer["answers"][0]["selected"]
    return selected[0] if len(selected) == 1 else None
