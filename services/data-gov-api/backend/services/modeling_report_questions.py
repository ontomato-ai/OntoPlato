"""Question support shared by validation writes and current report reads."""

from typing import Any, Dict


def _question_coverage_text(summary: Dict[str, Any]) -> str:
    total = int(summary.get("total") or 0)
    answerable = int(summary.get("answerable") or 0)
    partial = int(summary.get("partially_answerable") or summary.get("partial") or 0)
    not_answerable = int(summary.get("not_answerable") or 0)
    ambiguous = int(summary.get("ambiguous") or 0)
    average_score = summary.get("average_score")
    if not total:
        return "未验证到可用业务问题。"
    parts = [f"{total} 个问题中 {answerable} 个可回答"]
    if partial:
        parts.append(f"{partial} 个部分可回答")
    if not_answerable:
        parts.append(f"{not_answerable} 个不可回答")
    if ambiguous:
        parts.append(f"{ambiguous} 个存在歧义")
    if average_score is not None:
        parts.append(f"平均得分 {average_score}")
    return "，".join(parts) + "。"


def build_question_support(
    summary: Dict[str, Any], items: list[Dict[str, Any]]
) -> Dict[str, Any]:
    failed_statuses = {"not_answerable", "ambiguous", "partially_answerable"}
    failed_examples = [
        {
            "question_id": item.get("question_id"),
            "question_title": item.get("question_title"),
            "validation_status": item.get("validation_status"),
            "answerability_score": item.get("answerability_score"),
            "missing_entities": item.get("missing_entities") or [],
            "missing_relations": item.get("missing_relations") or [],
            "missing_attributes": item.get("missing_attributes") or [],
            "suggested_repairs": item.get("suggested_repairs") or [],
        }
        for item in items
        if item.get("validation_status") in failed_statuses
    ][:10]
    return {
        "summary": summary,
        "status": "not_run"
        if not summary.get("total")
        else ("pass" if not failed_examples else "warning"),
        "coverage_text": _question_coverage_text(summary),
        "failed_examples": failed_examples,
        "validated_items": items[:30],
    }
