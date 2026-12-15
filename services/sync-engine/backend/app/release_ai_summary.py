"""Project LLM structuring facts into release detail responses."""

from __future__ import annotations

import json
from typing import Any


_EXECUTION_STATUSES = frozenset({
    "completed",
    "completed_with_row_failures",
    "failed",
    "skipped",
    "running",
    "not_executed",
})


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _execution_summary(value: Any) -> dict[str, Any] | None:
    payload = _mapping(value)
    if (
        str(payload.get("status") or "") in _EXECUTION_STATUSES
        and any(key in payload for key in ("processed_rows", "llm_call_count", "rule_count", "step_count"))
    ):
        return payload
    for key in ("llm_structuring", "ai_structuring", "llm_structuring_summary", "ai_structuring_summary"):
        summary = payload.get(key)
        if isinstance(summary, dict):
            return summary
    for key in ("records", "runtime_summary"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            summary = _execution_summary(nested)
            if summary:
                return summary
    return None


def _mapping_bundle(value: Any) -> dict[str, Any]:
    payload = _mapping(value)
    if payload.get("contract") == "data-sync-plan/v1":
        return _mapping(payload.get("mapping"))
    if payload.get("contract") == "mapping-ir-bundle/v1":
        return payload
    return {}


def _planned_summary(value: Any) -> dict[str, Any] | None:
    bundle = _mapping_bundle(value)
    if not bundle:
        return None
    rule_ids: set[str] = set()
    step_count = 0
    field_count = 0
    for rule in bundle.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        mapping_ir = _mapping(rule.get("mapping_ir"))
        for step in mapping_ir.get("execution_plan") or []:
            if not isinstance(step, dict) or str(step.get("type") or "").strip().lower() != "llm_structuring":
                continue
            rule_id = str(rule.get("mapping_definition_id") or "").strip()
            if rule_id:
                rule_ids.add(rule_id)
            output_contract = _mapping(step.get("output_contract"))
            fields = output_contract.get("fields")
            step_count += 1
            field_count += len(fields) if isinstance(fields, list) else 0
    if step_count <= 0:
        return None
    return {
        "status": "not_executed",
        "execution_status": "not_executed",
        "enabled": True,
        "requires_ai_structuring": True,
        "rule_count": len(rule_ids),
        "step_count": step_count,
        "field_count": field_count,
        "processed_rows": 0,
        "success_rows": 0,
        "failed_rows": 0,
        "fallback_rows": 0,
        "llm_call_count": 0,
        "message": "publication pipeline 已识别 LLM 结构化规则，但尚未记录执行摘要。",
    }


def _artifact_content(artifact: dict[str, Any]) -> Any:
    content = artifact.get("content")
    if not isinstance(content, str):
        return content
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return None


def extract_ai_structuring_summary(
    batch: dict[str, Any],
    tasks: list[dict[str, Any]],
    artifacts: list[dict[str, Any]],
) -> dict[str, Any] | None:
    for value in (
        batch,
        *(task.get("runtime_summary") for task in tasks if isinstance(task, dict)),
        *(_artifact_content(item) for item in artifacts if isinstance(item, dict)),
    ):
        summary = _execution_summary(value)
        if summary:
            return summary
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        summary = _planned_summary(_artifact_content(artifact))
        if summary:
            return summary
    return None


__all__ = ["extract_ai_structuring_summary"]
