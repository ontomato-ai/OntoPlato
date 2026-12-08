"""User-safe runtime event for loaded Harness skills."""

from __future__ import annotations

from typing import Any, Dict, Optional


def build_skill_context_selected_event(
    *,
    skill_pack: Dict[str, Any],
    conversation_id: str,
    source_message_id: str,
    project_id: Optional[int] = None,
    module: str = "general_ai",
    stage: Optional[str] = None,
) -> Dict[str, Any] | None:
    """Build a compact, user-safe event describing selected Skill context."""

    if not isinstance(skill_pack, dict):
        return None
    skills = _selected_skill_summaries(skill_pack)
    if not skills:
        return None

    skill_names = [item["name"] for item in skills]
    summary = f"本轮选用 Skill：{_join_names(skill_names)}"

    payload: Dict[str, Any] = {
        "event_id": f"evt_skill_context_{conversation_id}_{source_message_id}"[:100],
        "event_type": "skill_context_selected",
        "conversation_id": conversation_id,
        "source_message_id": source_message_id,
        "parent_message_id": source_message_id,
        "module": module or "general_ai",
        "stage": stage,
        "visibility": "visible",
        "status": "completed",
        "summary": summary,
        "skills": skills,
        "display": {
            "title": "Skill 上下文",
            "summary": summary,
        },
    }
    if project_id is not None:
        payload["project_id"] = project_id
    return {key: value for key, value in payload.items() if value is not None}


def _selected_skill_summaries(skill_pack: Dict[str, Any]) -> list[Dict[str, Any]]:
    selected_keys = [str(key) for key in (skill_pack.get("selected_skill_keys") or skill_pack.get("skill_keys") or []) if key]
    if not selected_keys:
        return []
    refs = {
        str(item.get("skill_key") or ""): item
        for item in (skill_pack.get("skill_refs") or [])
        if isinstance(item, dict) and item.get("skill_key")
    }
    reasons = _candidate_reasons(skill_pack)
    result: list[Dict[str, Any]] = []
    seen: set[str] = set()
    for key in selected_keys:
        if key in seen:
            continue
        seen.add(key)
        ref = refs.get(key) or {}
        result.append(
            {
                "skill_key": key,
                "name": str(ref.get("name") or key),
                "description": str(ref.get("description") or ""),
                "reason": reasons.get(key, ""),
            }
        )
    return result


def _candidate_reasons(skill_pack: Dict[str, Any]) -> dict[str, str]:
    reasons: dict[str, str] = {}
    for item in skill_pack.get("guidance_candidates") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("skill_key") or "")
        if not key:
            continue
        matched = item.get("matched_reasons")
        if isinstance(matched, list):
            reason = "、".join(str(value) for value in matched if value)
        else:
            reason = str(matched or "")
        if reason:
            reasons[key] = reason
    return reasons


def _join_names(values: list[str]) -> str:
    return "、".join(value for value in values if value)
