"""逐批建模（walkthrough）服务。

口径见 `docs/architecture/2026-10-27-逐批建模与人机确认工作流.md`：
- 批次/条目是**人机推进队列**，不是第二套业务事实；
- 表/字段裁决折叠进 `ontology_modeling_drafts.payload.decisions`（复用 modeling_decisions 契约）；
- 关系候选复用 `relationship_candidate_reviews` / `source_relationship_facts`；
- 不在这里调用 LLM，也不另造 ontology 写入链路。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.models import (
    DataSource,
    ModelingBatch,
    ModelingBatchItem,
    ModelingWalkthrough,
    TableSchema,
)
from services.modeling_decisions import build_decision_list
from services.modeling_prescan import run_prescan
from services.ontology_modeling_draft import (
    read_draft,
    resolve_draft_ontology_id,
    save_draft,
)
from services.relationship_candidate_review import (
    list_review_candidates,
    resolve_review_candidates,
)

WALKTHROUGH_STATUSES = ("active", "paused", "completed")
BATCH_STATUSES = ("pending", "active", "completed", "skipped")
ITEM_STATUSES = ("pending", "accepted", "edited", "rejected", "deferred", "applied", "conflict")
ALLOWED_DIMENSIONS = ("source", "object", "field_mapping", "relation")
DEFAULT_BATCH_SIZE = 4
MAX_BATCH_SIZE = 20
DRAFT_KEY = "modeling-draft"

ITEM_TABLE_BOUNDARY = "table_boundary"
ITEM_FIELD_DISPOSITION = "field_disposition"
ITEM_RELATION_CANDIDATE = "relation_candidate"
ITEM_OBJECT_CANDIDATE = "object_candidate"
SUPPORTED_ITEM_TYPES = (
    ITEM_TABLE_BOUNDARY,
    ITEM_FIELD_DISPOSITION,
    ITEM_RELATION_CANDIDATE,
    ITEM_OBJECT_CANDIDATE,
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _target_key(target: Mapping[str, Any]) -> tuple:
    target = _as_mapping(target)
    return (
        _text(target.get("kind")) or "table",
        int(target.get("datasource_id") or 0),
        _text(target.get("table_name")),
        _text(target.get("field_name")),
    )


def _table_key(datasource_id: int, table_name: str) -> str:
    return f"table:{int(datasource_id or 0)}:{_text(table_name)}"


def _relation_key(review_key: str) -> str:
    return f"relation:{_text(review_key)}"


def _serialize_item(item: ModelingBatchItem) -> dict[str, Any]:
    return {
        "id": int(item.id),
        "item_type": item.item_type,
        "item_key": item.item_key,
        "source_refs": item.source_refs_json or [],
        "proposal": item.proposal_json or {},
        "evidence": item.evidence_json or {},
        "status": item.status,
        "decision": item.decision_json or {},
        "applied_ref": item.applied_ref,
        "revision": int(item.revision or 1),
        "note": item.note or "",
        "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
    }


def _serialize_batch(batch: ModelingBatch, items: Sequence[ModelingBatchItem] | None = None) -> dict[str, Any]:
    payload = {
        "id": int(batch.id),
        "batch_no": int(batch.batch_no),
        "batch_type": batch.batch_type,
        "title": batch.title,
        "target_refs": batch.target_refs_json or [],
        "status": batch.status,
        "summary": batch.summary_json or {},
        "applied_revision": int(batch.applied_revision or 0),
    }
    if items is not None:
        payload["items"] = [_serialize_item(item) for item in items]
    return payload


def _serialize_walkthrough(
    walkthrough: ModelingWalkthrough,
    *,
    batches: Sequence[ModelingBatch] = (),
    current_batch: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "walkthrough_id": walkthrough.walkthrough_id,
        "project_id": int(walkthrough.project_id or 0),
        "ontology_id": int(walkthrough.ontology_id or 0) or None,
        "dimension": walkthrough.dimension,
        "status": walkthrough.status,
        "batch_size": int(walkthrough.batch_size or DEFAULT_BATCH_SIZE),
        "current_batch_no": int(walkthrough.current_batch_no or 1),
        "revision": int(walkthrough.revision or 1),
        "scope": walkthrough.scope_json or {},
        "plan": walkthrough.plan_json or {},
        "summary": walkthrough.summary_json or {},
        "batches": [_serialize_batch(batch) for batch in batches],
        "current_batch": current_batch,
    }


async def _get_walkthrough(
    db: Any, *, project_id: int, walkthrough_id: str = ""
) -> ModelingWalkthrough | None:
    query = select(ModelingWalkthrough).where(ModelingWalkthrough.project_id == int(project_id))
    if walkthrough_id:
        query = query.where(ModelingWalkthrough.walkthrough_id == _text(walkthrough_id))
    else:
        query = query.where(ModelingWalkthrough.status == "active")
    query = query.order_by(ModelingWalkthrough.id.desc()).limit(1)
    return (await db.execute(query)).scalar_one_or_none()


async def _batches_of(db: Any, walkthrough: ModelingWalkthrough) -> list[ModelingBatch]:
    rows = (
        await db.execute(
            select(ModelingBatch)
            .where(ModelingBatch.walkthrough_pk == int(walkthrough.id))
            .order_by(ModelingBatch.batch_no.asc())
        )
    ).scalars().all()
    return list(rows)


async def _items_of(db: Any, batch: ModelingBatch) -> list[ModelingBatchItem]:
    rows = (
        await db.execute(
            select(ModelingBatchItem)
            .where(ModelingBatchItem.batch_pk == int(batch.id))
            .order_by(ModelingBatchItem.id.asc())
        )
    ).scalars().all()
    return list(rows)


async def _batch_summary(db: Any, batch: ModelingBatch) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(ModelingBatchItem.status, func.count(ModelingBatchItem.id))
            .where(ModelingBatchItem.batch_pk == int(batch.id))
            .group_by(ModelingBatchItem.status)
        )
    ).all()
    counts = {str(status): int(count) for status, count in rows}
    total = sum(counts.values())
    return {
        "total": total,
        "pending": counts.get("pending", 0),
        "accepted": counts.get("accepted", 0),
        "edited": counts.get("edited", 0),
        "rejected": counts.get("rejected", 0),
        "deferred": counts.get("deferred", 0),
        "applied": counts.get("applied", 0),
    }


async def get_walkthrough_state(
    db: Any, *, project_id: int, walkthrough_id: str = "", batch_no: int = 0
) -> dict[str, Any]:
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    batches = await _batches_of(db, walkthrough)
    target_no = int(batch_no or walkthrough.current_batch_no or 1)
    batch = next((item for item in batches if int(item.batch_no) == target_no), None)
    current = None
    if batch:
        items = await _items_of(db, batch)
        current = _serialize_batch(batch, items)
        current["summary"] = await _batch_summary(db, batch)
    return {
        "success": True,
        "walkthrough": _serialize_walkthrough(walkthrough, batches=batches, current_batch=current),
        "batch": current,
    }


async def list_walkthroughs(db: Any, *, project_id: int, status: str = "") -> dict[str, Any]:
    query = select(ModelingWalkthrough).where(ModelingWalkthrough.project_id == int(project_id))
    if status:
        query = query.where(ModelingWalkthrough.status == status)
    query = query.order_by(ModelingWalkthrough.id.desc()).limit(50)
    rows = (await db.execute(query)).scalars().all()
    return {"success": True, "items": [_serialize_walkthrough(row) for row in rows]}


def _source_title(datasource_name: str, first: int, last: int, total: int) -> str:
    name = datasource_name or "数据源"
    return f"{name} · 表 {first}-{last} / {total}"


async def _datasource_names(db: Any, project_id: int, datasource_ids: Iterable[int]) -> dict[int, str]:
    ids = [int(item) for item in datasource_ids if int(item or 0) > 0]
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(DataSource.id, DataSource.name).where(
                DataSource.project_id == int(project_id),
                DataSource.id.in_(ids),
            )
        )
    ).all()
    return {int(row[0]): _text(row[1]) for row in rows}


async def _build_source_batches(
    db: Any,
    *,
    walkthrough: ModelingWalkthrough,
    project_id: int,
    scan: Mapping[str, Any],
    batch_size: int,
) -> list[ModelingBatch]:
    table_plans = [dict(plan) for plan in _as_list(scan.get("table_plans")) if isinstance(plan, Mapping)]
    decision_by_target = {
        _target_key(item.get("target") or {}): dict(item)
        for item in _as_list(build_decision_list(scan).get("decisions"))
        if isinstance(item, Mapping)
    }
    names = await _datasource_names(db, project_id, {int(plan.get("datasource_id") or 0) for plan in table_plans})
    groups: dict[int, list[dict[str, Any]]] = {}
    for plan in table_plans:
        groups.setdefault(int(plan.get("datasource_id") or 0), []).append(plan)

    # 需要用户判断的表优先，其次机械直映，最后排除候选；组内保持扫描顺序。
    disposition_order = {"needs_ai": 0, "mechanical_direct": 1, "exclude_candidate": 2}

    batches: list[ModelingBatch] = []
    batch_no = 0
    for datasource_id, plans in groups.items():
        plans = sorted(plans, key=lambda plan: disposition_order.get(_text(plan.get("disposition")), 3))
        for start in range(0, len(plans), batch_size):
            chunk = plans[start:start + batch_size]
            batch_no += 1
            first = start + 1
            last = start + len(chunk)
            batch = ModelingBatch(
                walkthrough_pk=int(walkthrough.id),
                batch_no=batch_no,
                batch_type="source",
                title=_source_title(names.get(datasource_id, ""), first, last, len(plans)),
                target_refs_json=[
                    {
                        "kind": "table",
                        "datasource_id": datasource_id,
                        "table_name": _text(plan.get("table_name")),
                    }
                    for plan in chunk
                ],
                status="active" if batch_no == 1 else "pending",
                summary_json={},
            )
            db.add(batch)
            await db.flush()
            for plan in chunk:
                table_name = _text(plan.get("table_name"))
                target = {
                    "kind": "table",
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                }
                decision = decision_by_target.get(_target_key(target)) or {}
                boundary = _text(decision.get("boundary"))
                actions = [str(item) for item in _as_list(decision.get("actions")) if _text(item)]
                needs = [
                    {
                        "judgment": _text(item.get("judgment")),
                        "why": _text(item.get("why")),
                    }
                    for item in _as_list(plan.get("needs"))
                    if isinstance(item, Mapping)
                ]
                exclude_reasons = [
                    _text(item.get("message"))
                    for item in _as_list(plan.get("exclude_reasons"))
                    if isinstance(item, Mapping) and _text(item.get("message"))
                ]
                evidence = {
                    "disposition": _text(plan.get("disposition")),
                    "table_comment": _text(plan.get("table_comment")),
                    "column_count": int(plan.get("column_count") or 0),
                    "needs": needs,
                    "exclude_reasons": exclude_reasons,
                    "decision_evidence": _as_list(decision.get("evidence")),
                }
                db.add(ModelingBatchItem(
                    batch_pk=int(batch.id),
                    item_type=ITEM_TABLE_BOUNDARY,
                    item_key=_table_key(datasource_id, table_name),
                    source_refs_json=[target],
                    proposal_json={
                        "boundary": boundary,
                        "actions": actions,
                        "suggested_boundary": boundary or "",
                        "needs_user": not boundary,
                    },
                    evidence_json=evidence,
                    status="pending",
                ))
            batches.append(batch)
    return batches


async def _build_object_batches(
    db: Any,
    *,
    walkthrough: ModelingWalkthrough,
    project_id: int,
    scan: Mapping[str, Any],
    batch_size: int,
) -> list[ModelingBatch]:
    """对象/属性批次：一张源表 → 一个对象候选（带全部属性），用户在批内勾选属性。"""
    from services.ontology_modeling_draft import build_object_draft_from_table

    table_plans = [dict(plan) for plan in _as_list(scan.get("table_plans")) if isinstance(plan, Mapping)]
    decision_by_target = {
        _target_key(item.get("target") or {}): dict(item)
        for item in _as_list(build_decision_list(scan).get("decisions"))
        if isinstance(item, Mapping)
    }
    datasource_ids = sorted({int(plan.get("datasource_id") or 0) for plan in table_plans if plan.get("datasource_id")})
    schema_rows = []
    if datasource_ids:
        schema_rows = (
            await db.execute(
                select(TableSchema).where(TableSchema.data_source_id.in_(datasource_ids))
            )
        ).scalars().all()
    schemas = {(int(row.data_source_id), _text(row.table_name)): row for row in schema_rows}

    candidates: list[dict[str, Any]] = []
    for plan in table_plans:
        datasource_id = int(plan.get("datasource_id") or 0)
        table_name = _text(plan.get("table_name"))
        target = {"kind": "table", "datasource_id": datasource_id, "table_name": table_name}
        decision = decision_by_target.get(_target_key(target)) or {}
        boundary = _text(decision.get("boundary"))
        # 枚举内嵌/属性扩展/技术忽略/仅关系依据不生成独立对象候选；
        # 边界为空的表保留，交用户在批内判断。
        if boundary in ("enum_dictionary_merge", "attribute_extension", "technical_ignore", "relationship_evidence_only"):
            continue
        schema = schemas.get((datasource_id, table_name))
        if schema is None:
            continue
        primary_keys = {_text(item) for item in _as_list(getattr(schema, "primary_key", [])) if _text(item)}
        columns = []
        for raw in _as_list(getattr(schema, "columns", [])):
            if not isinstance(raw, Mapping):
                continue
            column = dict(raw)
            column["primary_key"] = bool(column.get("primary_key")) or _text(column.get("name")) in primary_keys
            columns.append(column)
        table = {
            "datasource_id": datasource_id,
            "table_name": table_name,
            "table_comment": _text(getattr(schema, "table_comment", "")),
            "columns": columns,
            "foreign_keys": _as_list(getattr(schema, "foreign_keys", [])),
        }
        built = build_object_draft_from_table(table, include_system_fields=True)
        object_draft = built.get("object") or {}
        if not object_draft.get("attributes"):
            continue
        candidates.append({
            "datasource_id": datasource_id,
            "table_name": table_name,
            "boundary": boundary,
            "object": object_draft,
            "excluded_columns": built.get("excluded_columns") or [],
            "plan": plan,
            "decision": decision,
        })

    batches: list[ModelingBatch] = []
    batch_no = 0
    for start in range(0, len(candidates), batch_size):
        chunk = candidates[start:start + batch_size]
        batch_no += 1
        batch = ModelingBatch(
            walkthrough_pk=int(walkthrough.id),
            batch_no=batch_no,
            batch_type="object",
            title=f"对象候选 {start + 1}-{start + len(chunk)} / {len(candidates)}",
            target_refs_json=[
                {
                    "kind": "table",
                    "datasource_id": candidate["datasource_id"],
                    "table_name": candidate["table_name"],
                }
                for candidate in chunk
            ],
            status="active" if batch_no == 1 else "pending",
            summary_json={},
        )
        db.add(batch)
        await db.flush()
        for candidate in chunk:
            object_draft = candidate["object"]
            target = {
                "kind": "table",
                "datasource_id": candidate["datasource_id"],
                "table_name": candidate["table_name"],
            }
            db.add(ModelingBatchItem(
                batch_pk=int(batch.id),
                item_type=ITEM_OBJECT_CANDIDATE,
                item_key=f"object:{candidate['datasource_id']}:{candidate['table_name']}",
                source_refs_json=[target],
                proposal_json={
                    "object": object_draft,
                    "attributes": object_draft.get("attributes") or [],
                    "boundary": candidate["boundary"],
                    "table_comment": _text((candidate["plan"] or {}).get("table_comment")),
                    "excluded_columns": candidate["excluded_columns"],
                },
                evidence_json={
                    "disposition": _text((candidate["plan"] or {}).get("disposition")),
                    "table_comment": _text((candidate["plan"] or {}).get("table_comment")),
                    "column_count": int((candidate["plan"] or {}).get("column_count") or 0),
                    "needs": _as_list((candidate["plan"] or {}).get("needs")),
                    "decision_evidence": _as_list((candidate["decision"] or {}).get("evidence")),
                },
                status="pending",
            ))
        batches.append(batch)
    return batches


def _mapped_field_keys(objects: Iterable[Mapping[str, Any]]) -> set[tuple[int, str, str]]:
    mapped: set[tuple[int, str, str]] = set()
    for obj in objects:
        for attribute in _as_list(obj.get("attributes")):
            if not isinstance(attribute, Mapping):
                continue
            refs = attribute.get("source_field_refs")
            refs = refs if isinstance(refs, list) else [refs]
            for ref in refs:
                if not isinstance(ref, Mapping):
                    continue
                mapped.add((
                    int(ref.get("datasource_id") or 0),
                    _text(ref.get("table_name")),
                    _text(ref.get("field_name")),
                ))
    return mapped


async def _build_field_batches(
    db: Any,
    *,
    walkthrough: ModelingWalkthrough,
    project_id: int,
    batch_size: int,
) -> list[ModelingBatch]:
    """字段映射批次：列出对象属性尚未覆盖的源字段，逐项决定忽略还是保留。"""
    ontology_id = await resolve_draft_ontology_id(
        db, project_id=int(project_id), ontology_id=int(walkthrough.ontology_id or 0), user_id=walkthrough.created_by
    )
    draft_state = await read_draft(db, ontology_id=ontology_id, project_id=int(project_id), draft_key=DRAFT_KEY)
    objects = [
        dict(item) for item in _as_list(((draft_state.get("draft") or {}).get("payload") or {}).get("objects"))
        if isinstance(item, Mapping)
    ]
    mapped = _mapped_field_keys(objects)
    all_targets: list[dict[str, Any]] = []
    for obj in objects:
        class_name = _text(obj.get("class_name"))
        if not class_name:
            continue
        object_tables = {_text(obj.get("table_name"))}
        for ref in _as_list(obj.get("source_refs")):
            if isinstance(ref, Mapping):
                object_tables.add(_text(ref.get("table_name")))
        for attribute in _as_list(obj.get("attributes")):
            if not isinstance(attribute, Mapping):
                continue
            attribute_name = _text(attribute.get("name_en"))
            if not attribute_name:
                continue
            all_targets.append({
                "class_name": class_name,
                "attribute_name": attribute_name,
                "attribute_alias": _text(attribute.get("name_zh")) or attribute_name,
                "tables": {name for name in object_tables if name},
                "names": {
                    _text(attribute.get("name_en")).lower(),
                    _text(attribute.get("name_zh")).lower(),
                },
            })
    schema_rows = (
        await db.execute(
            select(TableSchema)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == int(project_id))
            .order_by(TableSchema.data_source_id.asc(), TableSchema.table_name.asc())
        )
    ).scalars().all()
    candidates: list[dict[str, Any]] = []
    for schema in schema_rows:
        datasource_id = int(schema.data_source_id or 0)
        table_name = _text(schema.table_name)
        for raw in _as_list(getattr(schema, "columns", [])):
            if not isinstance(raw, Mapping):
                continue
            field_name = _text(raw.get("name"))
            if not field_name or (datasource_id, table_name, field_name) in mapped:
                continue
            lowered = field_name.lower()
            field_targets = []
            for target in all_targets:
                same_table = table_name in target["tables"]
                name_hit = lowered in target["names"] or any(
                    name and (name in lowered or lowered in name)
                    for name in target["names"]
                )
                if not (same_table or name_hit):
                    continue
                field_targets.append({
                    "class_name": target["class_name"],
                    "attribute_name": target["attribute_name"],
                    "attribute_alias": target["attribute_alias"],
                    "same_table": same_table,
                })
            field_targets.sort(key=lambda item: (not item["same_table"], item["class_name"], item["attribute_name"]))
            candidates.append({
                "datasource_id": datasource_id,
                "table_name": table_name,
                "field_name": field_name,
                "field_type": _text(raw.get("type")),
                "field_comment": _text(raw.get("comment")),
                "table_comment": _text(getattr(schema, "table_comment", "")),
                "target_candidates": field_targets[:8],
            })
    batches: list[ModelingBatch] = []
    batch_no = 0
    for start in range(0, len(candidates), batch_size):
        chunk = candidates[start:start + batch_size]
        batch_no += 1
        batch = ModelingBatch(
            walkthrough_pk=int(walkthrough.id),
            batch_no=batch_no,
            batch_type="field_mapping",
            title=f"未映射字段 {start + 1}-{start + len(chunk)} / {len(candidates)}",
            target_refs_json=[
                {
                    "kind": "field",
                    "datasource_id": candidate["datasource_id"],
                    "table_name": candidate["table_name"],
                    "field_name": candidate["field_name"],
                }
                for candidate in chunk
            ],
            status="active" if batch_no == 1 else "pending",
            summary_json={},
        )
        db.add(batch)
        await db.flush()
        for candidate in chunk:
            target = {
                "kind": "field",
                "datasource_id": candidate["datasource_id"],
                "table_name": candidate["table_name"],
                "field_name": candidate["field_name"],
            }
            db.add(ModelingBatchItem(
                batch_pk=int(batch.id),
                item_type="field_disposition",
                item_key=f"field:{candidate['datasource_id']}:{candidate['table_name']}:{candidate['field_name']}",
                source_refs_json=[target],
                proposal_json={
                    "suggested_action": "ignore",
                    "field_name": candidate["field_name"],
                    "field_type": candidate["field_type"],
                    "field_comment": candidate["field_comment"],
                    "table_comment": candidate["table_comment"],
                    "target_candidates": candidate["target_candidates"],
                    "needs_user": True,
                },
                evidence_json={
                    "table_name": candidate["table_name"],
                    "field_name": candidate["field_name"],
                    "field_type": candidate["field_type"],
                    "field_comment": candidate["field_comment"],
                    "table_comment": candidate["table_comment"],
                    "why": "该字段未被任何对象属性覆盖，需要确认忽略还是保留待映射",
                },
                status="pending",
            ))
        batches.append(batch)
    return batches


async def _build_relation_batches(
    db: Any,
    *,
    walkthrough: ModelingWalkthrough,
    project_id: int,
    batch_size: int,
) -> list[ModelingBatch]:
    review_state = await list_review_candidates(
        db,
        project_id=int(project_id),
        ontology_id=int(walkthrough.ontology_id or 0) or None,
        status="pending",
        limit=1000,
    )
    reviews = list(review_state.get("items") or [])
    batches: list[ModelingBatch] = []
    batch_no = 0
    for start in range(0, len(reviews), batch_size):
        chunk = reviews[start:start + batch_size]
        batch_no += 1
        batch = ModelingBatch(
            walkthrough_pk=int(walkthrough.id),
            batch_no=batch_no,
            batch_type="relation",
            title=f"关系候选 {start + 1}-{start + len(chunk)} / {len(reviews)}",
            target_refs_json=[
                {
                    "kind": "relation",
                    "review_key": _text(review.get("review_key")),
                }
                for review in chunk
            ],
            status="active" if batch_no == 1 else "pending",
            summary_json={},
        )
        db.add(batch)
        await db.flush()
        for review in chunk:
            review_key = _text(review.get("review_key")) or f"review_{review.get('id')}"
            source = review.get("source") or {}
            target = review.get("target") or {}
            db.add(ModelingBatchItem(
                batch_pk=int(batch.id),
                item_type=ITEM_RELATION_CANDIDATE,
                item_key=_relation_key(review_key),
                source_refs_json=[{
                    "kind": "relation",
                    "review_id": review.get("id"),
                    "review_key": review_key,
                    "source": source,
                    "target": target,
                }],
                proposal_json={
                    "action": "confirm",
                    "source": source,
                    "target": target,
                    "predicate": review.get("semantic_reason") or review.get("reason") or "",
                },
                evidence_json={
                    "review_id": review.get("id"),
                    "review_key": review_key,
                    "candidate_source": review.get("candidate_source"),
                    "reason": review.get("reason"),
                    "evidence": review.get("evidence") or {},
                },
                status="pending",
            ))
        batches.append(batch)
    return batches


async def create_walkthrough(
    db: Any,
    *,
    project_id: int,
    user_id: int | None = None,
    ontology_id: int = 0,
    dimension: str = "source",
    batch_size: int = DEFAULT_BATCH_SIZE,
    scope: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    dimension = _text(dimension) or "source"
    if dimension not in ALLOWED_DIMENSIONS:
        return {
            "success": False,
            "error": f"unsupported_dimension:{dimension}",
            "message": "支持 source / object / field_mapping / relation",
        }
    batch_size = max(1, min(int(batch_size or DEFAULT_BATCH_SIZE), MAX_BATCH_SIZE))
    scope = _as_mapping(scope)
    datasource_ids = [int(item) for item in _as_list(scope.get("datasource_ids")) if int(item or 0) > 0]
    max_tables = int(scope.get("max_tables") or 0)

    existing = await _get_walkthrough(db, project_id=int(project_id))
    if existing:
        return {
            "success": False,
            "error": "active_walkthrough_exists",
            "walkthrough_id": existing.walkthrough_id,
            "message": "该项目已有进行中的逐批建模，请先继续或关闭",
        }

    walkthrough = ModelingWalkthrough(
        walkthrough_id=uuid.uuid4().hex,
        project_id=int(project_id),
        ontology_id=int(ontology_id or 0) or None,
        dimension=dimension,
        status="active",
        batch_size=batch_size,
        scope_json={**scope, "datasource_ids": datasource_ids, "max_tables": max_tables},
        plan_json={},
        summary_json={},
        current_batch_no=1,
        revision=1,
        created_by=user_id,
    )
    db.add(walkthrough)
    await db.flush()

    if dimension in ("source", "object"):
        scan = await run_prescan(
            db,
            project_id=int(project_id),
            datasource_ids=datasource_ids,
            max_tables=max_tables,
        )
        if scan.get("success") is False:
            await db.rollback()
            return {"success": False, "error": "prescan_failed", "message": scan.get("error") or "建模扫描失败"}
        if dimension == "source":
            batches = await _build_source_batches(
                db,
                walkthrough=walkthrough,
                project_id=int(project_id),
                scan=scan,
                batch_size=batch_size,
            )
        else:
            batches = await _build_object_batches(
                db,
                walkthrough=walkthrough,
                project_id=int(project_id),
                scan=scan,
                batch_size=batch_size,
            )
        walkthrough.plan_json = {
            "scan_version": scan.get("scan_version") or "",
            "table_count": int((scan.get("summary") or {}).get("table_count") or 0),
            "batch_count": len(batches),
            "dimension": dimension,
            "object_candidate_count": sum(
                len(_as_list(batch.target_refs_json)) for batch in batches
            ) if dimension == "object" else 0,
        }
    elif dimension == "field_mapping":
        batches = await _build_field_batches(
            db,
            walkthrough=walkthrough,
            project_id=int(project_id),
            batch_size=batch_size,
        )
        walkthrough.plan_json = {
            "batch_count": len(batches),
            "dimension": dimension,
            "unmapped_field_count": sum(
                len(_as_list(batch.target_refs_json)) for batch in batches
            ),
        }
    else:
        batches = await _build_relation_batches(
            db,
            walkthrough=walkthrough,
            project_id=int(project_id),
            batch_size=batch_size,
        )
        walkthrough.plan_json = {
            "batch_count": len(batches),
            "dimension": dimension,
            "relation_candidate_count": sum(
                len(_as_list(batch.target_refs_json)) for batch in batches
            ),
        }

    if not batches:
        await db.rollback()
        return {"success": False, "error": "empty_walkthrough", "message": "没有可确认的批次"}

    walkthrough.summary_json = {
        "batch_count": len(batches),
        "item_count": sum(len(_as_list(batch.target_refs_json)) for batch in batches),
        "current_batch_no": 1,
    }
    await db.commit()
    await db.refresh(walkthrough)
    return await get_walkthrough_state(db, project_id=int(project_id), walkthrough_id=walkthrough.walkthrough_id)


async def _resolve_batch(db: Any, walkthrough: ModelingWalkthrough, batch_no: int = 0) -> ModelingBatch | None:
    query = select(ModelingBatch).where(ModelingBatch.walkthrough_pk == int(walkthrough.id))
    if batch_no:
        query = query.where(ModelingBatch.batch_no == int(batch_no))
    else:
        query = query.where(ModelingBatch.batch_no == int(walkthrough.current_batch_no or 1))
    return (await db.execute(query)).scalar_one_or_none()


async def get_batch(
    db: Any, *, project_id: int, walkthrough_id: str, batch_no: int = 0
) -> dict[str, Any]:
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    batch = await _resolve_batch(db, walkthrough, batch_no)
    if not batch:
        return {"success": False, "error": "batch_not_found"}
    items = await _items_of(db, batch)
    payload = _serialize_batch(batch, items)
    payload["summary"] = await _batch_summary(db, batch)
    batches = await _batches_of(db, walkthrough)
    return {
        "success": True,
        "batch": payload,
        "walkthrough": _serialize_walkthrough(walkthrough, batches=batches, current_batch=payload),
    }


async def stage_items(
    db: Any,
    *,
    project_id: int,
    walkthrough_id: str,
    items: Sequence[Mapping[str, Any]],
    user_id: int | None = None,
) -> dict[str, Any]:
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    batch = await _resolve_batch(db, walkthrough)
    if not batch:
        return {"success": False, "error": "batch_not_found"}
    if batch.status not in ("pending", "active"):
        return {"success": False, "error": "batch_not_open"}

    existing = {
        item.item_key: item
        for item in (await db.execute(
            select(ModelingBatchItem).where(ModelingBatchItem.batch_pk == int(batch.id))
        )).scalars().all()
    }
    staged = 0
    skipped = 0
    for raw in items:
        if not isinstance(raw, Mapping):
            skipped += 1
            continue
        item_type = _text(raw.get("item_type"))
        item_key = _text(raw.get("item_key"))
        if item_type not in SUPPORTED_ITEM_TYPES or not item_key:
            skipped += 1
            continue
        row = existing.get(item_key)
        if row and row.status not in ("pending", "deferred"):
            skipped += 1
            continue
        if row is None:
            row = ModelingBatchItem(
                batch_pk=int(batch.id),
                item_type=item_type,
                item_key=item_key,
                status="pending",
                created_by=user_id,
            )
            db.add(row)
            existing[item_key] = row
        row.item_type = item_type
        row.source_refs_json = _as_list(raw.get("source_refs"))
        row.proposal_json = _as_mapping(raw.get("proposal"))
        row.evidence_json = _as_mapping(raw.get("evidence"))
        row.status = "pending"
        row.revision = int(row.revision or 1) + 1
        staged += 1
    batch.summary_json = await _batch_summary(db, batch)
    walkthrough.revision = int(walkthrough.revision or 1) + 1
    await db.commit()
    return await get_batch(db, project_id=project_id, walkthrough_id=walkthrough_id, batch_no=int(batch.batch_no))


async def suggest_items(
    db: Any,
    *,
    project_id: int,
    walkthrough_id: str,
    suggestions: Sequence[Mapping[str, Any]],
    user_id: int | None = None,
) -> dict[str, Any]:
    """把 AI 建议挂到当前批次的 proposal.ai_suggestion；不改变 item 状态，不落本体。"""
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    batch = await _resolve_batch(db, walkthrough)
    if not batch:
        return {"success": False, "error": "batch_not_found"}
    if batch.status not in ("pending", "active"):
        return {"success": False, "error": "batch_not_open"}
    rows = {
        int(item.id): item
        for item in (await db.execute(
            select(ModelingBatchItem).where(ModelingBatchItem.batch_pk == int(batch.id))
        )).scalars().all()
    }
    by_key = {item.item_key: item for item in rows.values()}
    suggested = 0
    skipped = 0
    for raw in suggestions:
        if not isinstance(raw, Mapping):
            skipped += 1
            continue
        item = rows.get(int(raw.get("item_id") or 0)) or by_key.get(_text(raw.get("item_key")))
        if not item:
            skipped += 1
            continue
        suggestion = {
            "action": _text(raw.get("action")) or "accept",
            "boundary": _text(raw.get("boundary")),
            "target": _as_mapping(raw.get("target")),
            "excluded_fields": _as_list(raw.get("excluded_fields")),
            "reason": _text(raw.get("reason")),
            "confidence": float(raw.get("confidence") or 0),
            "evidence": _as_list(raw.get("evidence")),
            "source": "harness",
            "created_by": int(user_id or 0) or None,
        }
        proposal = dict(item.proposal_json or {})
        proposal["ai_suggestion"] = suggestion
        item.proposal_json = proposal
        item.revision = int(item.revision or 1) + 1
        suggested += 1
    walkthrough.revision = int(walkthrough.revision or 1) + 1
    await db.commit()
    state = await get_batch(
        db, project_id=int(project_id), walkthrough_id=walkthrough_id, batch_no=int(batch.batch_no)
    )
    return {"success": True, "suggested": suggested, "skipped": skipped, **_as_batch_payload(state)}


def _item_action_to_status(action: str) -> str | None:
    action = _text(action).lower()
    return {
        "accept": "accepted",
        "accepted": "accepted",
        "edit": "edited",
        "edited": "edited",
        "reject": "rejected",
        "rejected": "rejected",
        "defer": "deferred",
        "deferred": "deferred",
    }.get(action)


async def resolve_items(
    db: Any,
    *,
    project_id: int,
    walkthrough_id: str,
    decisions: Sequence[Mapping[str, Any]],
    user_id: int | None = None,
) -> dict[str, Any]:
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    batch = await _resolve_batch(db, walkthrough)
    if not batch:
        return {"success": False, "error": "batch_not_found"}
    if batch.status not in ("pending", "active"):
        return {"success": False, "error": "batch_not_open"}
    items = {
        int(item.id): item
        for item in (await db.execute(
            select(ModelingBatchItem).where(ModelingBatchItem.batch_pk == int(batch.id))
        )).scalars().all()
    }
    item_by_key = {item.item_key: item for item in items.values()}
    resolved = 0
    skipped = 0
    for raw in decisions:
        if not isinstance(raw, Mapping):
            skipped += 1
            continue
        item = items.get(int(raw.get("item_id") or 0)) or item_by_key.get(_text(raw.get("item_key")))
        if not item:
            skipped += 1
            continue
        status = _item_action_to_status(_text(raw.get("action")))
        if not status:
            skipped += 1
            continue
        item.status = status
        item.decision_json = {
            **_as_mapping(raw.get("decision")),
            "action": _text(raw.get("action")),
            "reason": _text(raw.get("reason")),
            "boundary": _text(raw.get("boundary")),
            "actions": _as_list(raw.get("actions")),
        }
        if _text(raw.get("proposal_json")):
            item.proposal_json = _as_mapping(raw.get("proposal_json"))
        item.note = _text(raw.get("reason")) or None
        item.resolved_by = user_id
        item.resolved_at = datetime.utcnow()
        item.revision = int(item.revision or 1) + 1
        resolved += 1
    batch.summary_json = await _batch_summary(db, batch)
    walkthrough.revision = int(walkthrough.revision or 1) + 1
    await db.commit()
    return {
        "success": True,
        "resolved": resolved,
        "skipped": skipped,
        **_as_batch_payload(await get_batch(
            db, project_id=project_id, walkthrough_id=walkthrough_id, batch_no=int(batch.batch_no)
        )),
    }


def _as_batch_payload(state: Mapping[str, Any]) -> dict[str, Any]:
    return {"batch": state.get("batch"), "walkthrough": state.get("walkthrough")}


async def _apply_table_decisions(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    user_id: int | None,
    items: Sequence[ModelingBatchItem],
) -> dict[str, Any]:
    resolved_ontology_id = await resolve_draft_ontology_id(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), user_id=user_id
    )
    draft_state = await read_draft(
        db, ontology_id=resolved_ontology_id, project_id=int(project_id), draft_key=DRAFT_KEY
    )
    draft = draft_state.get("draft") or {}
    current_revision = int(draft.get("revision") or 0)
    payload = _as_mapping(draft.get("payload"))
    existing = [
        dict(item) for item in _as_list(payload.get("decisions")) if isinstance(item, Mapping)
    ]
    by_key = {_target_key(item.get("target") or {}): item for item in existing}
    applied = 0
    for item in items:
        if item.item_type not in (ITEM_TABLE_BOUNDARY, ITEM_FIELD_DISPOSITION):
            continue
        if item.status not in ("accepted", "edited"):
            continue
        source = _as_mapping((item.source_refs_json or [{}])[0])
        proposal = _as_mapping(item.proposal_json)
        decision = _as_mapping(item.decision_json)
        target = _as_mapping(decision.get("target")) or source
        boundary = _text(decision.get("boundary")) or _text(proposal.get("boundary")) or _text(proposal.get("suggested_boundary"))
        actions = _as_list(decision.get("actions")) or _as_list(proposal.get("actions"))
        row = {
            "target": target,
            "boundary": boundary,
            "actions": [str(action) for action in actions if _text(action)],
            "state": "accepted",
            "sources": ["human"],
            "evidence": _as_list(proposal.get("evidence")) + _as_list((item.evidence_json or {}).get("decision_evidence")),
            "note": _text(decision.get("reason")) or _text(item.note),
        }
        by_key[_target_key(target)] = row
        item.status = "applied"
        item.applied_ref = f"draft:{resolved_ontology_id}:{current_revision + 1}"
        applied += 1
    merged = list(by_key.values())
    save_result = await save_draft(
        db,
        project_id=int(project_id),
        ontology_id=resolved_ontology_id,
        draft_key=DRAFT_KEY,
        payload={"decisions": merged},
        user_id=user_id,
        merge=True,
        expected_revision=current_revision,
    )
    if save_result.get("success") is False:
        return {"success": False, "error": "draft_conflict", "detail": save_result, "applied": 0}
    return {
        "success": True,
        "applied": applied,
        "ontology_id": resolved_ontology_id,
        "draft_revision": int((save_result.get("draft") or {}).get("revision") or current_revision + 1),
    }


def _field_source_ref(source: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "datasource_id": int(source.get("datasource_id") or 0),
        "table_name": _text(source.get("table_name")),
        "field_name": _text(source.get("field_name")),
        "mapping_type": "direct",
    }


def _new_attribute_payload(source: Mapping[str, Any], *, name_zh: str, field_type: str, used_names: set[str]) -> dict[str, Any]:
    from services.ontology_technical_identity import normalize_technical_identifier
    from services.technical_naming import unique_technical_name

    raw_name = _text(source.get("field_name")) or "field"
    name_en = normalize_technical_identifier(raw_name, fallback="field")
    name_en = unique_technical_name(name_en, used_names=used_names, identity=raw_name)
    used_names.add(name_en)
    return {
        "name_en": name_en,
        "name_zh": _text(name_zh) or raw_name,
        "governance_type": _text(field_type) or "varchar",
        "source_field_refs": [_field_source_ref(source)],
    }


async def _apply_field_decisions(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    user_id: int | None,
    items: Sequence[ModelingBatchItem],
) -> dict[str, Any]:
    """字段映射批次：选目标/新建对象或属性建立映射；未选目标的接受=忽略。"""
    resolved_ontology_id = await resolve_draft_ontology_id(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), user_id=user_id
    )
    draft_state = await read_draft(
        db, ontology_id=resolved_ontology_id, project_id=int(project_id), draft_key=DRAFT_KEY
    )
    draft = draft_state.get("draft") or {}
    current_revision = int(draft.get("revision") or 0)
    payload = _as_mapping(draft.get("payload"))
    objects = [
        dict(item) for item in _as_list(payload.get("objects")) if isinstance(item, Mapping)
    ]
    objects_by_class = {_text(obj.get("class_name")): obj for obj in objects}
    existing = [
        dict(item) for item in _as_list(payload.get("decisions")) if isinstance(item, Mapping)
    ]
    by_key = {_target_key(item.get("target") or {}): item for item in existing}
    applied = 0
    mapped = 0
    ignored = 0
    for item in items:
        if item.item_type != ITEM_FIELD_DISPOSITION or item.status not in ("accepted", "edited"):
            continue
        source = _as_mapping((item.source_refs_json or [{}])[0])
        proposal = _as_mapping(item.proposal_json)
        decision = _as_mapping(item.decision_json)
        target = _as_mapping(decision.get("target"))
        class_name = _text(target.get("class_name"))
        attribute_name = _text(target.get("attribute_name"))
        new_object = _as_mapping(target.get("new_object"))
        new_attribute = _as_mapping(target.get("new_attribute"))
        source_ref = _field_source_ref(source)
        if new_object:
            from services.ontology_technical_identity import normalize_technical_identifier
            from services.technical_naming import unique_technical_name

            raw_class = _text(new_object.get("name_en")) or _text(source.get("table_name")) or _text(source.get("field_name")) or "object"
            class_name = normalize_technical_identifier(raw_class, fallback="object")
            class_name = unique_technical_name(class_name, used_names=set(objects_by_class.keys()), identity=raw_class)
            name_zh = _text(new_object.get("name_zh")) or _text(proposal.get("field_comment")) or _text(source.get("field_name")) or class_name
            attribute = _new_attribute_payload(
                source,
                name_zh=_text(proposal.get("field_comment")) or _text(source.get("field_name")),
                field_type=_text(proposal.get("field_type")),
                used_names=set(),
            )
            obj = {
                "class_name": class_name,
                "name_zh": name_zh,
                "name_en": class_name,
                "table_name": _text(source.get("table_name")),
                "source_refs": [{
                    "datasource_id": int(source.get("datasource_id") or 0),
                    "table_name": _text(source.get("table_name")),
                }],
                "attributes": [attribute],
            }
            objects_by_class[class_name] = obj
            objects.append(obj)
            mapped += 1
        elif new_attribute:
            class_name = _text(new_attribute.get("class_name"))
            obj = objects_by_class.get(class_name)
            if not obj:
                return {"success": False, "error": "mapping_target_object_missing", "message": f"目标对象 {class_name} 不在草稿里"}
            used_names = {
                _text(attr.get("name_en"))
                for attr in _as_list(obj.get("attributes"))
                if isinstance(attr, Mapping) and _text(attr.get("name_en"))
            }
            attribute = _new_attribute_payload(
                source,
                name_zh=_text(new_attribute.get("name_zh")) or _text(proposal.get("field_comment")),
                field_type=_text(proposal.get("field_type")),
                used_names=used_names,
            )
            obj.setdefault("attributes", []).append(attribute)
            mapped += 1
        elif class_name and attribute_name:
            obj = objects_by_class.get(class_name)
            if not obj:
                return {"success": False, "error": "mapping_target_object_missing", "message": f"目标对象 {class_name} 不在草稿里"}
            attribute = next(
                (
                    attr for attr in _as_list(obj.get("attributes"))
                    if isinstance(attr, Mapping) and _text(attr.get("name_en")) == attribute_name
                ),
                None,
            )
            if not attribute:
                return {"success": False, "error": "mapping_target_attribute_missing", "message": f"目标属性 {class_name}.{attribute_name} 不在草稿里"}
            refs = attribute.get("source_field_refs")
            refs = refs if isinstance(refs, list) else ([refs] if isinstance(refs, Mapping) else [])
            if not any(
                _text(ref.get("table_name")) == source_ref["table_name"]
                and _text(ref.get("field_name")) == source_ref["field_name"]
                for ref in refs if isinstance(ref, Mapping)
            ):
                refs.append(source_ref)
            attribute["source_field_refs"] = refs
            mapped += 1
        else:
            row = {
                "target": source,
                "boundary": "",
                "actions": ["ignore_field"],
                "state": "accepted",
                "sources": ["human"],
                "evidence": [{"type": "human", "detail": "字段映射批次确认忽略"}],
                "note": _text(decision.get("reason")) or _text(item.note),
            }
            by_key[_target_key(source)] = row
            ignored += 1
        item.status = "applied"
        item.applied_ref = f"draft:{resolved_ontology_id}:{current_revision + 1}"
        applied += 1
    save_result = await save_draft(
        db,
        project_id=int(project_id),
        ontology_id=resolved_ontology_id,
        draft_key=DRAFT_KEY,
        payload={"objects": objects, "decisions": list(by_key.values())},
        user_id=user_id,
        merge=True,
        expected_revision=current_revision,
    )
    if save_result.get("success") is False:
        return {"success": False, "error": "draft_conflict", "detail": save_result, "applied": 0}
    return {
        "success": True,
        "applied": applied,
        "mapped": mapped,
        "ignored": ignored,
        "ontology_id": resolved_ontology_id,
        "draft_revision": int((save_result.get("draft") or {}).get("revision") or current_revision + 1),
    }

async def _apply_object_decisions(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    user_id: int | None,
    items: Sequence[ModelingBatchItem],
) -> dict[str, Any]:
    """对象/属性批次：接受的对象候选写入建模草稿 objects；被勾除字段记 ignore_field。"""
    resolved_ontology_id = await resolve_draft_ontology_id(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), user_id=user_id
    )
    draft_state = await read_draft(
        db, ontology_id=resolved_ontology_id, project_id=int(project_id), draft_key=DRAFT_KEY
    )
    draft = draft_state.get("draft") or {}
    current_revision = int(draft.get("revision") or 0)
    payload = _as_mapping(draft.get("payload"))
    existing_objects = [
        dict(item) for item in _as_list(payload.get("objects")) if isinstance(item, Mapping)
    ]
    objects_by_class = {_text(item.get("class_name")): item for item in existing_objects}
    existing_decisions = [
        dict(item) for item in _as_list(payload.get("decisions")) if isinstance(item, Mapping)
    ]
    decisions_by_key = {_target_key(item.get("target") or {}): item for item in existing_decisions}
    applied = 0
    for item in items:
        if item.item_type != ITEM_OBJECT_CANDIDATE or item.status not in ("accepted", "edited"):
            continue
        proposal = _as_mapping(item.proposal_json)
        object_draft = _as_mapping(proposal.get("object"))
        if not object_draft.get("class_name"):
            continue
        decision = _as_mapping(item.decision_json)
        excluded_fields = {
            _text(value) for value in _as_list(decision.get("excluded_fields")) if _text(value)
        }
        attributes = []
        for attribute in _as_list(object_draft.get("attributes")):
            if not isinstance(attribute, Mapping):
                continue
            source = _as_mapping(attribute.get("source_field_refs"))
            field_name = _text(source.get("field_name"))
            name_en = _text(attribute.get("name_en"))
            if field_name in excluded_fields or name_en in excluded_fields:
                target = {
                    "kind": "field",
                    "datasource_id": int(source.get("datasource_id") or 0),
                    "table_name": _text(source.get("table_name")),
                    "field_name": field_name,
                }
                decisions_by_key[_target_key(target)] = {
                    "target": target,
                    "boundary": "",
                    "actions": ["ignore_field"],
                    "state": "accepted",
                    "sources": ["human"],
                    "evidence": [{"type": "human", "detail": "对象候选确认时勾除"}],
                    "note": _text(decision.get("reason")) or "用户确认不纳入对象",
                }
                continue
            attributes.append(dict(attribute))
        if not attributes:
            return {
                "success": False,
                "error": "object_without_attributes",
                "message": f"{object_draft.get('class_name')} 没有保留任何属性",
            }
        object_draft["attributes"] = attributes
        identity_rule = _as_mapping(object_draft.get("identity_rule"))
        identity_fields = {_text(value) for value in _as_list(identity_rule.get("source_key_fields")) if _text(value)}
        if identity_fields and identity_fields.issubset(excluded_fields):
            return {
                "success": False,
                "error": "identity_field_excluded",
                "message": f"{object_draft.get('class_name')} 的身份字段被勾除，不能提交",
            }
        objects_by_class[_text(object_draft.get("class_name"))] = object_draft
        item.status = "applied"
        item.applied_ref = f"draft:{resolved_ontology_id}:{current_revision + 1}"
        applied += 1
    save_result = await save_draft(
        db,
        project_id=int(project_id),
        ontology_id=resolved_ontology_id,
        draft_key=DRAFT_KEY,
        payload={"objects": list(objects_by_class.values()), "decisions": list(decisions_by_key.values())},
        user_id=user_id,
        merge=True,
        expected_revision=current_revision,
    )
    if save_result.get("success") is False:
        return {"success": False, "error": "draft_conflict", "detail": save_result, "applied": 0}
    return {
        "success": True,
        "applied": applied,
        "ontology_id": resolved_ontology_id,
        "draft_revision": int((save_result.get("draft") or {}).get("revision") or current_revision + 1),
    }


async def _apply_relation_decisions(
    db: Any,
    *,
    project_id: int,
    user_id: int | None,
    items: Sequence[ModelingBatchItem],
) -> dict[str, Any]:
    decisions = []
    for item in items:
        if item.item_type != ITEM_RELATION_CANDIDATE:
            continue
        if item.status not in ("accepted", "edited", "rejected"):
            continue
        refs = _as_mapping((item.source_refs_json or [{}])[0])
        review_id = refs.get("review_id")
        if review_id is None:
            continue
        decisions.append({
            "review_id": int(review_id),
            "action": "confirm" if item.status in ("accepted", "edited") else "reject",
            "reason": _text((item.decision_json or {}).get("reason")) or _text(item.note),
        })
    if not decisions:
        return {"success": True, "applied": 0, "resolved": 0}
    result = await resolve_review_candidates(
        db, project_id=int(project_id), decisions=decisions, resolved_by=user_id
    )
    if result.get("success") is False or result.get("failed_count"):
        return {
            "success": False,
            "error": "relation_confirm_failed",
            "message": "关系候选确认写入来源事实失败",
            "detail": result,
        }
    resolved = 0
    for item in items:
        if item.item_type != ITEM_RELATION_CANDIDATE or item.status not in ("accepted", "edited", "rejected"):
            continue
        item.status = "applied"
        item.applied_ref = f"relationship-review:{item.item_key}"
        resolved += 1
    return {"success": True, "applied": resolved, "resolved": resolved, "result": result}


async def commit_batch(
    db: Any,
    *,
    project_id: int,
    walkthrough_id: str,
    user_id: int | None = None,
) -> dict[str, Any]:
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    batch = await _resolve_batch(db, walkthrough)
    if not batch:
        return {"success": False, "error": "batch_not_found"}
    if batch.status not in ("pending", "active"):
        return {"success": False, "error": "batch_not_open"}
    items = await _items_of(db, batch)
    unresolved = [item for item in items if item.status in ("pending", "deferred")]
    if unresolved:
        return {
            "success": False,
            "error": "unresolved_items",
            "message": f"本批还有 {len(unresolved)} 项未确认（接受/拒绝后才能提交；延后项需在本批内处理）",
            "unresolved_count": len(unresolved),
        }
    accepted = [item for item in items if item.status in ("accepted", "edited", "rejected")]
    if not accepted:
        return {"success": False, "error": "no_resolved_items", "message": "本批还没有确认/拒绝的条目"}

    results: list[dict[str, Any]] = []
    applied_refs: list[str] = []
    if batch.batch_type == "source":
        result = await _apply_table_decisions(
            db,
            project_id=int(project_id),
            ontology_id=int(walkthrough.ontology_id or 0),
            user_id=user_id,
            items=items,
        )
        if result.get("success") is False:
            await db.rollback()
            return {"success": False, "error": result.get("error") or "commit_failed", "detail": result}
        results.append(result)
        applied_refs.append(f"draft:{result.get('ontology_id')}:{result.get('draft_revision')}")
    elif batch.batch_type == "field_mapping":
        result = await _apply_field_decisions(
            db,
            project_id=int(project_id),
            ontology_id=int(walkthrough.ontology_id or 0),
            user_id=user_id,
            items=items,
        )
        if result.get("success") is False:
            await db.rollback()
            return {"success": False, "error": result.get("error") or "field_commit_failed", "message": result.get("message"), "detail": result}
        results.append(result)
        applied_refs.append(f"draft:{result.get('ontology_id')}:{result.get('draft_revision')}")
    elif batch.batch_type == "object":
        result = await _apply_object_decisions(
            db,
            project_id=int(project_id),
            ontology_id=int(walkthrough.ontology_id or 0),
            user_id=user_id,
            items=items,
        )
        if result.get("success") is False:
            await db.rollback()
            return {"success": False, "error": result.get("error") or "object_commit_failed", "message": result.get("message"), "detail": result}
        results.append(result)
        applied_refs.append(f"draft:{result.get('ontology_id')}:{result.get('draft_revision')}")
    elif batch.batch_type == "relation":
        result = await _apply_relation_decisions(
            db, project_id=int(project_id), user_id=user_id, items=items
        )
        if result.get("success") is False:
            await db.rollback()
            return {"success": False, "error": "relation_commit_failed", "detail": result}
        results.append(result)
        applied_refs.append("relationship-candidate-review")
    else:
        return {"success": False, "error": "unsupported_batch_type"}

    batch.status = "completed"
    batch.applied_revision = int((results[0] or {}).get("draft_revision") or (results[0] or {}).get("applied") or 1)
    batch.summary_json = await _batch_summary(db, batch)
    walkthrough.summary_json = {
        **_as_mapping(walkthrough.summary_json),
        "last_committed_batch": int(batch.batch_no),
        "last_applied_refs": applied_refs,
    }
    walkthrough.revision = int(walkthrough.revision or 1) + 1
    await db.commit()
    state = await get_walkthrough_state(
        db, project_id=int(project_id), walkthrough_id=walkthrough_id
    )
    return {"success": True, "commit": results, "applied_refs": applied_refs, **_as_batch_payload(state)}


async def advance_walkthrough(
    db: Any, *, project_id: int, walkthrough_id: str
) -> dict[str, Any]:
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    batch = await _resolve_batch(db, walkthrough)
    if not batch:
        return {"success": False, "error": "batch_not_found"}
    if batch.status not in ("completed", "skipped"):
        return {"success": False, "error": "batch_not_committed", "message": "当前批还没有确认落库，不能推进"}

    next_query = (
        select(ModelingBatch)
        .where(
            ModelingBatch.walkthrough_pk == int(walkthrough.id),
            ModelingBatch.batch_no > int(batch.batch_no),
        )
        .order_by(ModelingBatch.batch_no.asc())
        .limit(1)
    )
    next_batch = (await db.execute(next_query)).scalar_one_or_none()
    if next_batch:
        next_batch.status = "active"
        walkthrough.current_batch_no = int(next_batch.batch_no)
        walkthrough.revision = int(walkthrough.revision or 1) + 1
    else:
        walkthrough.status = "completed"
        walkthrough.revision = int(walkthrough.revision or 1) + 1
    walkthrough.summary_json = {
        **_as_mapping(walkthrough.summary_json),
        "current_batch_no": int(walkthrough.current_batch_no),
        "status": walkthrough.status,
    }
    await db.commit()
    return await get_walkthrough_state(
        db, project_id=int(project_id), walkthrough_id=walkthrough_id
    )


async def close_walkthrough(
    db: Any, *, project_id: int, walkthrough_id: str, status: str = "paused"
) -> dict[str, Any]:
    walkthrough = await _get_walkthrough(db, project_id=project_id, walkthrough_id=walkthrough_id)
    if not walkthrough:
        return {"success": False, "error": "walkthrough_not_found"}
    walkthrough.status = status if status in ("paused", "completed") else "paused"
    walkthrough.revision = int(walkthrough.revision or 1) + 1
    await db.commit()
    return await get_walkthrough_state(
        db, project_id=int(project_id), walkthrough_id=walkthrough_id
    )













