"""Read-only modeling decision trace for governance surfaces.

The evidence archive is a decision log, not an evidence aggregation. This
module projects the slimmed decision sections (candidate adoption/rejection
matrix, isolated-object closures, enum merges and business trade-off blockers)
into a display contract for the governance UI. It never mutates the archive.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from services.tools.adapters.ontology import _effective_prewrite_evidence_analyses

_MATRIX_ITEM_LIMIT = 80
_TEXT_LIMIT = 300


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def _short(value: Any, limit: int = _TEXT_LIMIT) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…"


def _decision_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in _as_list(payload.get("evidence_decision_matrix"))[: _MATRIX_ITEM_LIMIT]:
        if not isinstance(item, dict):
            continue
        evidence = item.get("evidence") or item.get("evidence_refs") or item.get("source_evidence") or []
        evidence_list = evidence if isinstance(evidence, list) else [evidence]
        target = str(
            item.get("target_entity_key")
            or item.get("target_attribute_key")
            or item.get("attribute_owner")
            or item.get("downstream_target")
            or ""
        ).strip()
        items.append({
            "candidate_type": _short(item.get("candidate_type") or item.get("candidate_kind") or "候选", 40),
            "candidate": _short(
                item.get("candidate")
                or item.get("candidate_key")
                or item.get("candidate_name")
                or item.get("name")
                or "-",
                120,
            ),
            "decision": _short(
                item.get("decision")
                or item.get("adoption_decision")
                or item.get("outcome")
                or item.get("modeling_action")
                or "-",
                80,
            ),
            "target": _short(target, 120),
            "reason": _short(item.get("reason") or "", 300),
            "evidence": _short(
                "；".join(_short(entry, 120) for entry in evidence_list if str(entry or "").strip()),
                300,
            ),
        })
    return items


def _isolated_object_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in _as_list(payload.get("isolated_objects")):
        if not isinstance(item, dict):
            continue
        items.append({
            "entity_key": _short(item.get("entity_key") or "-", 120),
            "closure_decision": _short(item.get("closure_decision") or "-", 80),
            "closure_target": _short(item.get("closure_target") or "-", 120),
            "reason": _short(item.get("reason") or "", 300),
            "basis": _short("、".join(_as_list(item.get("independence_basis"))), 200),
        })
    return items


def _enum_merge_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in _as_list(payload.get("enum_merge_decisions")):
        if not isinstance(item, dict):
            continue
        items.append({
            "source": _short(
                f"{item.get('source_table') or ''}.{item.get('source_field') or ''}".strip(".") or "-",
                160,
            ),
            "decision": _short(item.get("decision") or "-", 80),
            "target": _short(
                ".".join(filter(None, [item.get("target_entity_key") or "", item.get("target_attribute_key") or ""])) or "-",
                160,
            ),
            "reason": _short(item.get("reason") or "", 300),
        })
    return items


def _blocker_items(commit_blockers: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in _as_list(commit_blockers):
        if isinstance(item, str):
            items.append({"blocker": _short(item, 160), "reason": "", "options": ""})
            continue
        if not isinstance(item, dict):
            continue
        items.append({
            "blocker": _short(item.get("blocker") or item.get("title") or "-", 160),
            "reason": _short(item.get("reason") or "", 300),
            "options": "、".join(_as_list(item.get("options"))),
        })
    return items


async def build_modeling_decision_trace(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> dict[str, Any]:
    """Project the effective modeling decision trace for a read-only display."""
    analyses = await _effective_prewrite_evidence_analyses(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        conversation_id=None,
        allow_cross_conversation_fallback=True,
    )
    if not analyses:
        return {
            "ontology_id": ontology_id,
            "available": False,
            "summary": "",
            "decision_count": 0,
            "isolated_object_count": 0,
            "enum_merge_count": 0,
            "blocker_count": 0,
            "decision_items": [],
            "isolated_objects": [],
            "enum_merge_decisions": [],
            "commit_blockers": [],
            "updated_at": None,
        }
    row = analyses[0]
    payload = dict(getattr(row, "analysis_payload", None) or {})
    decision_items = _decision_items(payload)
    isolated_objects = _isolated_object_items(payload)
    enum_merge_decisions = _enum_merge_items(payload)
    commit_blockers = _blocker_items(getattr(row, "commit_blockers", None))
    updated_at = getattr(row, "updated_at", None) or getattr(row, "created_at", None)
    return {
        "ontology_id": ontology_id,
        "available": True,
        "summary": _short(getattr(row, "summary", None) or payload.get("summary") or "", 500),
        "confidence": getattr(row, "confidence", None),
        "decision_count": len(decision_items),
        "isolated_object_count": len(isolated_objects),
        "enum_merge_count": len(enum_merge_decisions),
        "blocker_count": len(commit_blockers),
        "decision_items": decision_items,
        "isolated_objects": isolated_objects,
        "enum_merge_decisions": enum_merge_decisions,
        "commit_blockers": commit_blockers,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }
