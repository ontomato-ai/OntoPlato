"""关系候选人工复核队列服务。

候选按项目/端点幂等；确认时复用 save_source_relationships 的确定性端点校验
写入带人工来源标记的项目级 source_relationship_facts，拒绝只记录理由。
本服务只做确定性编排与持久化，不调用大模型。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RelationshipCandidateReview
from app.time_utils import utc_now

_PENDING = "pending"
_CONFIRMED = "confirmed"
_REJECTED = "rejected"
_VALID_STATUSES = {_PENDING, _CONFIRMED, _REJECTED}
_MANUAL_ORIGIN = {"origin": "manual_confirmation"}


def _value(item: Any, *keys: str) -> Any:
    for key in keys:
        if isinstance(item, Mapping):
            candidate = item.get(key)
        else:
            candidate = getattr(item, key, None)
        if candidate not in (None, ""):
            return candidate
    return None


def _endpoint(item: Any, *, role: str) -> dict[str, Any]:
    endpoint = _value(item, role, f"{role}_endpoint") or {}
    if not isinstance(endpoint, Mapping):
        endpoint = {}
    datasource_id = _value(
        endpoint,
        "datasource_id",
        f"{role}_datasource_id",
        f"{'source' if role == 'source' else 'target'}_datasource_id",
    )
    table_name = _value(endpoint, "table_name", "table", f"{role}_table_name")
    field_name = _value(endpoint, "field_name", "column_name", f"{role}_field_name")
    try:
        normalized_datasource_id = int(datasource_id) if datasource_id not in (None, "") else None
    except (TypeError, ValueError):
        normalized_datasource_id = None
    return {
        "datasource_id": normalized_datasource_id,
        "table_name": str(table_name or "").strip(),
        "field_name": str(field_name or "").strip(),
    }


def review_key_for(project_id: int, source: Mapping[str, Any], target: Mapping[str, Any]) -> str:
    raw = json.dumps(
        [
            int(project_id),
            source.get("datasource_id"),
            source.get("table_name"),
            source.get("field_name"),
            target.get("datasource_id"),
            target.get("table_name"),
            target.get("field_name"),
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"rel_review_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"


def _payload(item: RelationshipCandidateReview) -> dict[str, Any]:
    return {
        "id": item.id,
        "project_id": item.project_id,
        "ontology_id": item.ontology_id,
        "review_key": item.review_key,
        "source": {
            "datasource_id": item.source_datasource_id,
            "table_name": item.source_table_name,
            "field_name": item.source_field_name,
        },
        "target": {
            "datasource_id": item.target_datasource_id,
            "table_name": item.target_table_name,
            "field_name": item.target_field_name,
        },
        "candidate_source": item.candidate_source,
        "evidence": dict(item.evidence or {}),
        "reason": item.reason or "",
        "status": item.status or _PENDING,
        "reject_reason": item.reject_reason or "",
        "origin_metadata": dict(item.origin_metadata or {}),
        "superseded": bool(item.superseded),
        "conversation_id": item.conversation_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
    }


async def upsert_review_candidates(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None = None,
    candidates: Sequence[Any],
    candidate_source: str = "verification_rejected",
    created_by: int | None = None,
    conversation_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """按端点幂等写入候选；pending 不重复，rejected 收到新依据时重新打开。"""
    if not candidates:
        return {"created": 0, "reopened": 0, "skipped": 0, "dropped": 0}
    existing_rows = (
        await db.execute(
            select(RelationshipCandidateReview).where(
                RelationshipCandidateReview.project_id == int(project_id)
            )
        )
    ).scalars().all()
    existing_by_key = {row.review_key: row for row in existing_rows}
    created = 0
    reopened = 0
    skipped = 0
    dropped = 0
    seen: set[str] = set()
    for raw in candidates:
        source = _endpoint(raw, role="source")
        target = _endpoint(raw, role="target")
        if (
            source["datasource_id"] is None
            or target["datasource_id"] is None
            or not source["table_name"]
            or not source["field_name"]
            or not target["table_name"]
            or not target["field_name"]
        ):
            dropped += 1
            continue
        review_key = review_key_for(int(project_id), source, target)
        if review_key in seen:
            skipped += 1
            continue
        seen.add(review_key)
        evidence = raw.get("evidence") if isinstance(raw, Mapping) else None
        if not isinstance(evidence, Mapping):
            evidence = {}
        reason = str(raw.get("reason") or "").strip()[:2000] or None
        existing = existing_by_key.get(review_key)
        if existing is not None:
            if existing.status == _CONFIRMED:
                skipped += 1
                continue
            if existing.status == _REJECTED:
                # 新依据到达时重新打开为 pending，供用户再次裁决。
                existing.status = _PENDING
                existing.reject_reason = None
                existing.resolved_by = None
                existing.resolved_at = None
                existing.evidence = dict(evidence)
                existing.reason = reason or existing.reason
                existing.candidate_source = str(candidate_source or "verification_rejected")[:40]
                reopened += 1
                continue
            skipped += 1
            continue
        db.add(
            RelationshipCandidateReview(
                project_id=int(project_id),
                ontology_id=int(ontology_id) if ontology_id else None,
                review_key=review_key,
                source_datasource_id=source["datasource_id"],
                source_table_name=source["table_name"],
                source_field_name=source["field_name"],
                target_datasource_id=target["datasource_id"],
                target_table_name=target["table_name"],
                target_field_name=target["field_name"],
                candidate_source=str(candidate_source or "verification_rejected")[:40],
                evidence=dict(evidence),
                reason=reason,
                status=_PENDING,
                created_by=created_by,
                conversation_id=str(conversation_id or "") or None,
                session_id=str(session_id or "") or None,
            )
        )
        created += 1
    await db.flush()
    return {"created": created, "reopened": reopened, "skipped": skipped, "dropped": dropped}


async def list_review_candidates(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None = None,
    status: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    query = select(RelationshipCandidateReview).where(
        RelationshipCandidateReview.project_id == int(project_id)
    )
    if ontology_id is not None:
        query = query.where(RelationshipCandidateReview.ontology_id == int(ontology_id))
    if status in _VALID_STATUSES:
        query = query.where(RelationshipCandidateReview.status == status)
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = (
        await db.execute(
            query.order_by(
                RelationshipCandidateReview.status.asc(),
                RelationshipCandidateReview.created_at.desc(),
                RelationshipCandidateReview.id.desc(),
            )
            .limit(max(1, min(int(limit or 200), 1000)))
            .offset(max(0, int(offset or 0)))
        )
    ).scalars().all()
    return {
        "items": [_payload(item) for item in rows],
        "total": total,
        "returned": len(rows),
        "status": status or "all",
    }


async def pending_review_count(db: AsyncSession, *, project_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count(RelationshipCandidateReview.id)).where(
                RelationshipCandidateReview.project_id == int(project_id),
                RelationshipCandidateReview.status == _PENDING,
                RelationshipCandidateReview.superseded.is_(False),
            )
        )
        or 0
    )


async def _resolve_one(
    db: AsyncSession,
    *,
    project_id: int,
    row: RelationshipCandidateReview,
    action: str,
    reason: str,
    semantic_reason: str | None,
    resolved_by: int | None,
    confirmed_in_review_ui: bool = False,
) -> dict[str, Any]:
    from services.source_relationship_facts import upsert_project_source_relationship_facts

    if action == "confirm":
        result = await upsert_project_source_relationship_facts(
            db,
            project_id=int(project_id),
            relationships=[
                {
                    "source": {
                        "datasource_id": row.source_datasource_id,
                        "table_name": row.source_table_name,
                        "field_name": row.source_field_name,
                    },
                    "target": {
                        "datasource_id": row.target_datasource_id,
                        "table_name": row.target_table_name,
                        "field_name": row.target_field_name,
                    },
                    "semantic_reason": str(semantic_reason or "").strip() or None,
                    "validation_evidence": dict(row.evidence or {}),
                    "origin_metadata": {
                        **_MANUAL_ORIGIN,
                        "review_id": row.id,
                    },
                }
            ],
        )
        if not result.get("success") and result.get("rejected_count"):
            return {
                "success": False,
                "review_id": row.id,
                "action": action,
                "error": "确认写入来源事实被端点校验拒绝",
                "rejections": result.get("rejections") or [],
            }
        row.status = _CONFIRMED
        row.reject_reason = None
        row.resolved_by = resolved_by
        row.resolved_at = utc_now()
        row.origin_metadata = {
            **(dict(row.origin_metadata or {})),
            **_MANUAL_ORIGIN,
            "confirmed_fact": bool(result.get("saved_count")),
            "confirmed_in_review_ui": confirmed_in_review_ui or bool((row.origin_metadata or {}).get("confirmed_in_review_ui")),
        }
        await db.flush()
        return {
            "success": True,
            "review_id": row.id,
            "action": action,
            "saved_fact": result,
        }

    if action == "reject":
        row.status = _REJECTED
        row.origin_metadata = {key: value for key, value in (row.origin_metadata or {}).items()
                               if key != 'confirmed_in_review_ui'}
        row.reject_reason = str(reason or "").strip()[:2000] or None
        row.resolved_by = resolved_by
        row.resolved_at = utc_now()
        await db.flush()
        return {"success": True, "review_id": row.id, "action": action}
    return {"success": False, "review_id": row.id, "action": action, "error": "action 只能是 confirm 或 reject"}


async def resolve_review_candidates(
    db: AsyncSession,
    *,
    project_id: int,
    decisions: Sequence[Any],
    resolved_by: int | None = None,
    confirmed_in_review_ui: bool = False,
) -> dict[str, Any]:
    """确认/拒绝候选；确认时把端点写为人工来源的来源事实。

    决策项：{"review_id": int} 用于存量候选；{"source": {...}, "target": {...}}
    表示用户在对话/页面直接给出的端点（manual 直接确认，先落队列再确认）。
    """
    results: list[dict[str, Any]] = []
    for raw in decisions or []:
        if not isinstance(raw, Mapping):
            results.append({"success": False, "error": "decision_not_object"})
            continue
        action = str(raw.get("action") or "").strip()
        reason = str(raw.get("reason") or "").strip()
        semantic_reason = str(raw.get("semantic_reason") or "").strip() or None
        review_id = raw.get("review_id")
        row = None
        if review_id is not None:
            row = (
                await db.execute(
                    select(RelationshipCandidateReview).where(
                        RelationshipCandidateReview.id == int(review_id),
                        RelationshipCandidateReview.project_id == int(project_id),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                results.append({"success": False, "review_id": review_id, "error": "review_not_found"})
                continue
        else:
            source = _endpoint(raw, role="source")
            target = _endpoint(raw, role="target")
            if (
                source["datasource_id"] is None
                or target["datasource_id"] is None
                or not source["table_name"]
                or not source["field_name"]
                or not target["table_name"]
                or not target["field_name"]
            ):
                results.append({"success": False, "error": "manual_endpoint_incomplete"})
                continue
            review_key = review_key_for(int(project_id), source, target)
            row = (
                await db.execute(
                    select(RelationshipCandidateReview).where(
                        RelationshipCandidateReview.project_id == int(project_id),
                        RelationshipCandidateReview.review_key == review_key,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                await upsert_review_candidates(
                    db,
                    project_id=int(project_id),
                    candidates=[raw],
                    candidate_source="manual",
                    created_by=resolved_by,
                )
                row = (
                    await db.execute(
                        select(RelationshipCandidateReview).where(
                            RelationshipCandidateReview.project_id == int(project_id),
                            RelationshipCandidateReview.review_key == review_key,
                        )
                    )
                ).scalar_one()
            elif row.status == _CONFIRMED:
                # 自愈：历史复核已确认，但来源事实可能已被删除（例如用户删除关系边后
                # 重新手工添加同一对端点）。此时按既有复核结论重建事实，而不是静默
                # 跳过，避免出现“提示已保存但画布没有新关系”的情况。
                from app.models import SourceRelationshipFact

                existing_fact = (
                    await db.execute(
                        select(SourceRelationshipFact).where(
                            SourceRelationshipFact.project_id == int(project_id),
                            SourceRelationshipFact.source_datasource_id == row.source_datasource_id,
                            SourceRelationshipFact.source_table_name == row.source_table_name,
                            SourceRelationshipFact.source_field_name == row.source_field_name,
                            SourceRelationshipFact.target_datasource_id == row.target_datasource_id,
                            SourceRelationshipFact.target_table_name == row.target_table_name,
                            SourceRelationshipFact.target_field_name == row.target_field_name,
                        )
                    )
                ).scalar_one_or_none()
                if existing_fact is None or (
                    confirmed_in_review_ui and not (row.origin_metadata or {}).get('confirmed_in_review_ui')
                ):
                    results.append(
                        await _resolve_one(
                            db,
                            project_id=int(project_id),
                            row=row,
                            action=action,
                            reason=reason,
                            semantic_reason=semantic_reason,
                            resolved_by=resolved_by,
                            confirmed_in_review_ui=confirmed_in_review_ui,
                        )
                    )
                    continue
                results.append({"success": True, "review_id": row.id, "action": action, "already_confirmed": True})
                continue
        results.append(
            await _resolve_one(
                db,
                project_id=int(project_id),
                row=row,
                action=action,
                reason=reason,
                semantic_reason=semantic_reason,
                resolved_by=resolved_by,
                confirmed_in_review_ui=confirmed_in_review_ui,
            )
        )
    if any(item.get('success') and not item.get('already_confirmed') for item in results):
        from services.object_relationship_service import refresh_project_identity_references

        await refresh_project_identity_references(db, project_id=project_id)
    return {
        "success": all(item.get("success") for item in results) if results else False,
        "results": results,
        "confirmed_count": sum(1 for item in results if item.get("success") and item.get("action") == "confirm"),
        "rejected_count": sum(1 for item in results if item.get("success") and item.get("action") == "reject"),
        "failed_count": sum(1 for item in results if not item.get("success")),
    }
