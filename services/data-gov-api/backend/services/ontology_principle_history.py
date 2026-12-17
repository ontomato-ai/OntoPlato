"""Historical scores are audit history, not results of the v2 evaluator."""

from copy import deepcopy

CONTRACT = "ontology_principles/v2"


def retire_legacy_score(payload):
    if not isinstance(payload, dict):
        return payload
    old = payload.get("principle_validation") or {}
    summary = payload.get("summary") or {}
    metrics = payload.get("validation_summary") or {}
    if (
        not all(isinstance(x, dict) for x in (old, summary, metrics))
        or old.get("contract") == CONTRACT
    ):
        return payload
    if not (
        old
        or "principle_score" in summary
        or any(k.startswith("principle") for k in metrics)
    ):
        return payload
    result = deepcopy(payload)
    result["legacy_principle_assessment"] = {
        "validation": result.get("principle_validation"),
        "summary_score": summary.get("principle_score"),
        "metrics": {k: v for k, v in metrics.items() if k.startswith("principle")},
    }
    result["principle_validation"] = {
        "contract": CONTRACT,
        "status": "not_run",
        "score": None,
        "results": [],
        "reason": "legacy_score_not_comparable",
    }
    if "principle_score" in summary:
        result["summary"]["principle_score"] = None
    for k in result["legacy_principle_assessment"]["metrics"]:
        del result["validation_summary"][k]
    return result
