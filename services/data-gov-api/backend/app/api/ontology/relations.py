"""本体关系结构化 CRUD 路由。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import NotFoundException
from app.models import OntologyEntity, OntologyRelationship, User
from app.schemas import OntologyRelationCreate, OntologyRelationResponse, OntologyRelationUpdate
from app.schemas_base import BaseResponse
from services.ontology_repository import OntologyRepository
from services.ontology_relationship_lifecycle import (
    RelationshipLifecycleError,
    normalize_relationship_lifecycle,
)
from services.ontology_relation_naming import endpoint_relationship_key
from services.ontology_technical_identity import canonical_technical_key

from ._common import (
    _ensure_draft_or_downgrade,
    _ensure_global_ontology_edit,
    _get_ontology_or_404,
    finalize_ontology_write,
    verify_project_access,
)

router = APIRouter()


async def _object_relation_write(operation):
    """对象定义引用错误属于请求校验，不能变成500或暴露数据库栈。"""
    try:
        return await operation
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _relation_endpoint_name(rel: dict, side: str) -> str:
    """Resolve an endpoint label across compact and exported snapshot shapes."""

    prefix = "source" if side == "from" else "target"
    direct_keys = (
        f"{side}_class",
        f"{prefix}_entity_key",
        f"{prefix}_class",
        side,
    )
    for key in direct_keys:
        value = rel.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    nested = rel.get(f"{prefix}_entity")
    if isinstance(nested, dict):
        for key in ("entity_key", "class_name", "name_en", "name_zh", "name", "id"):
            value = nested.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    value = rel.get(f"{prefix}_entity_id")
    return str(value).strip() if value is not None else ""


def _enrich_snapshot_relationship_endpoints(
    snapshot: dict,
    relationship: dict,
) -> dict:
    """Resolve endpoint IDs when an exported snapshot omits class labels.

    Structured exports normally include ``from_class``/``to_class``. Older
    snapshot shapes only carried ``source_entity_id`` and ``target_entity_id``
    alongside an entity/class inventory; keep the CRUD response useful for
    those snapshots instead of exposing numeric database IDs as class names.
    """

    enriched = dict(relationship or {})
    inventories = []
    for key in ("classes", "entities", "objects", "ontology_classes"):
        value = snapshot.get(key)
        if isinstance(value, list):
            inventories.extend(item for item in value if isinstance(item, dict))
    by_id: dict[str, str] = {}
    for item in inventories:
        label = next(
            (
                str(item.get(key)).strip()
                for key in ("entity_key", "class_name", "name_en", "name", "name_zh")
                if item.get(key) is not None and str(item.get(key)).strip()
            ),
            "",
        )
        if not label:
            continue
        for key in ("id", "entity_id", "class_id", "ontology_entity_id"):
            value = item.get(key)
            if value is not None and str(value).strip():
                by_id[str(value).strip()] = label
    for side, prefix in (("from", "source"), ("to", "target")):
        named_keys = (
            f"{side}_class",
            f"{prefix}_entity_key",
            f"{prefix}_class",
            side,
        )
        if any(
            isinstance(enriched.get(key), str) and enriched.get(key).strip()
            for key in named_keys
        ):
            continue
        for key in (
            f"{prefix}_entity_id",
            f"{side}_entity_id",
            f"{prefix}_id",
            f"{side}_id",
        ):
            value = enriched.get(key)
            label = by_id.get(str(value).strip()) if value is not None else None
            if label:
                enriched[f"{side}_class"] = label
                break
    return enriched


def _relation_response(*, ontology_id: int, rel: dict) -> OntologyRelationResponse:
    rule = rel.get("relationship_rule") if isinstance(rel.get("relationship_rule"), dict) else {}
    driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), dict) else {}
    raw_source_fields = rel.get("source_field_refs") or []
    if isinstance(raw_source_fields, dict):
        raw_source_fields = raw_source_fields.get("fields") or [raw_source_fields]
    return OntologyRelationResponse(
        id=int(rel.get("id") or 0),
        ontology_id=ontology_id,
        relationship_key=rel.get("relationship_key"),
        binding_feedback=rel.get("binding_feedback"),
        cardinality_assessment=rel.get("cardinality_assessment"),
        edge_name=rel.get("predicate_en") or rel.get('edge_name') or rel.get("relationship_key"),
        edge_alias=rel.get("predicate_zh") or rel.get('edge_alias') or rel.get("relationship_key"),
        from_class=_relation_endpoint_name(rel, "from"),
        to_class=_relation_endpoint_name(rel, "to"),
        direction=rel.get("direction") or "forward",
        relationship_definition=rel.get('relationship_definition') or {},
        relationship_mapping=rel.get('relationship_mapping') or {},
        relationship_rule=rel.get("relationship_rule") or {},
        description=rel.get("description") or "",
        governance_spec=rel.get("governance_spec") or {},
        cardinality=rel.get("cardinality"),
        source_table=rel.get("source_table") or driver.get("table"),
        source_fields=[
            (
                str(item.get("field_name") or item.get("field") or "")
                if isinstance(item, dict)
                else str(item or "")
            )
            for item in raw_source_fields
            if str(
                item.get("field_name") or item.get("field") or ""
                if isinstance(item, dict)
                else item or ""
            ).strip()
        ],
        source_field_refs=raw_source_fields,
        lineage=rel.get("lineage"),
        evidence_refs=rel.get("evidence_refs") or [],
        materialization_mode=rel.get("materialization_mode") or "source_backed",
        materialization_status=rel.get("materialization_status") or "pending",
        semantic_strength=rel.get("semantic_strength") or "medium",
        decision_reason=rel.get("decision_reason"),
        source_scope_hash=rel.get("source_scope_hash"),
        schema_fingerprint=rel.get("schema_fingerprint"),
        created_at=rel.get("created_at") or datetime.now(timezone.utc),
        updated_at=rel.get("updated_at") or rel.get("created_at") or datetime.now(timezone.utc),
    )


async def _relationship_by_key(repo: OntologyRepository, *, project_id: int, ontology_id: int, relationship_key: str) -> dict | None:
    if hasattr(repo, "relationship_for_edit"):
        return await repo.relationship_for_edit(project_id=project_id, ontology_id=ontology_id, relationship_key=relationship_key)
    # Compatibility for read-only JSON repository adapters.
    snapshot = await repo.export_snapshot(project_id=project_id, ontology_id=ontology_id)
    requested_key = str(relationship_key)
    relationships = snapshot.get("relationships") or []

    # Older snapshots expose only source_entity_id/target_entity_id.  Resolve
    # those IDs against the exported class inventory before returning the row,
    # so the CRUD response remains usable by the editor.
    class_by_id: dict[str, str] = {}
    for cls in snapshot.get("classes") or snapshot.get("entities") or []:
        if not isinstance(cls, dict):
            continue
        label = next(
            (
                str(cls.get(key)).strip()
                for key in ("entity_key", "class_name", "name_en", "name_zh", "name")
                if cls.get(key) is not None and str(cls.get(key)).strip()
            ),
            "",
        )
        if not label:
            continue
        for key in ("id", "entity_id", "class_id"):
            if cls.get(key) is not None:
                class_by_id[str(cls[key])] = label

    def hydrate(item: dict) -> dict:
        result = dict(item)
        for side, prefix in (("from", "source"), ("to", "target")):
            class_key = f"{side}_class"
            if str(result.get(class_key) or "").strip():
                continue
            endpoint_id = result.get(f"{prefix}_entity_id")
            label = class_by_id.get(str(endpoint_id)) if endpoint_id is not None else None
            if label:
                result[class_key] = label
        return result

    exact = next(
        (
            hydrate(rel)
            for rel in relationships
            if str(rel.get("relationship_key") or "") == requested_key
        ),
        None,
    )
    if exact is not None:
        return _enrich_snapshot_relationship_endpoints(snapshot, exact)

    legacy_matches = [
        hydrate(rel)
        for rel in relationships
        if str(rel.get("edge_name") or "") == requested_key
    ]
    return (
        _enrich_snapshot_relationship_endpoints(snapshot, legacy_matches[0])
        if len(legacy_matches) == 1
        else None
    )


class RelationshipEditPreview(BaseModel):
    from_class: str
    to_class: str
    relationship_key: str | None = None
    include_sample: bool = False
    cardinality: str | None = None
    relationship_definition: dict
    relationship_mapping: dict | None = None


@router.post("/{ontology_id}/relationship-edit-preview", response_model=BaseResponse)
async def preview_ontology_relation(project_id: int, ontology_id: int, proposal: RelationshipEditPreview,
                                   current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from services.modeling_relationship_feedback import preview_relationship_edit
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    try:
        return BaseResponse.ok(data=await preview_relationship_edit(db, project_id, ontology_id, proposal.model_dump()))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{ontology_id}/relations", response_model=OntologyRelationResponse)
async def create_ontology_relation(
    project_id: int,
    ontology_id: int,
    relation_data: OntologyRelationCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)

    from services.relationship_scalar_contract import normalize_relationship_scalars

    try:
        normalize_relationship_scalars({"cardinality": relation_data.cardinality, "direction": relation_data.direction})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    repo = OntologyRepository(db)
    # L0 契约：端点引用与关系键收敛为全小写 snake_case；库内既有键保持原样
    if callable(getattr(db, "execute", None)):
        entity_map = await repo._entity_key_map(ontology_id=ontology_id)
        entity_keys = {str(item.entity_key or "").strip() for item in entity_map.values() if item.entity_key}
    else:
        # Lightweight repository/DB adapters used by API contract tests do not expose SQL.
        entity_keys = set()
    from_key = canonical_technical_key(relation_data.from_class, existing_keys=entity_keys)
    to_key = canonical_technical_key(relation_data.to_class, existing_keys=entity_keys)
    existing_relationship_keys = set()
    if callable(getattr(db, "execute", None)):
        existing_relationship_keys = {
            str(key or "").strip()
            for (key,) in (await db.execute(
                select(OntologyRelationship.relationship_key).where(
                    OntologyRelationship.project_id == int(project_id), OntologyRelationship.ontology_id == int(ontology_id),
                )
            )).all() if str(key or "").strip()
        }
    stable_relationship_key = canonical_technical_key(
        endpoint_relationship_key(from_key, relation_data.edge_name, to_key),
        existing_keys=existing_relationship_keys,
    )
    # Omitted mode is a legacy API call. Keep it conservative and pending;
    # callers that want a semantic-only edge must explicitly choose it and
    # provide the corresponding reason/evidence.
    materialization_mode = (
        relation_data.materialization_mode
        if "materialization_mode" in relation_data.model_fields_set
        else "source_backed"
    )
    try:
        lifecycle = normalize_relationship_lifecycle(
            {
                "materialization_mode": materialization_mode,
                "materialization_status": relation_data.materialization_status,
                "semantic_strength": relation_data.semantic_strength,
                "decision_reason": relation_data.decision_reason,
                "evidence_refs": relation_data.evidence_refs,
                "source_scope_hash": relation_data.source_scope_hash,
                "schema_fingerprint": relation_data.schema_fingerprint,
                "relationship_definition": relation_data.relationship_definition,
                "relationship_mapping": relation_data.relationship_mapping,
                "relationship_rule": relation_data.relationship_rule,
                "source_field_refs": relation_data.source_field_refs or relation_data.source_fields,
            },
            reject_weak=True,
        )
    except RelationshipLifecycleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    relationship_payload = {
            "relationship_key": stable_relationship_key,
            "source_entity_key": from_key,
            "target_entity_key": to_key,
            "predicate_zh": relation_data.edge_alias,
            "predicate_en": relation_data.edge_name,
            # 原始声明交仓储统一校验，非法值不能预先降为空值。
            "cardinality": relation_data.cardinality,
            "direction": relation_data.direction,
            "relationship_mapping": relation_data.relationship_mapping,
            "relationship_definition": lifecycle.get('relationship_definition') or {},
            "relationship_rule": lifecycle.get("relationship_rule") or {},
            "description": relation_data.description,
            "governance_spec": relation_data.governance_spec,
            "source_field_refs": lifecycle.get("source_field_refs") or [],
            "evidence_refs": lifecycle.get("evidence_refs") or [],
            "materialization_mode": lifecycle["materialization_mode"],
            "materialization_status": lifecycle["materialization_status"],
            "semantic_strength": lifecycle["semantic_strength"],
            "decision_reason": lifecycle.get("decision_reason"),
            "source_scope_hash": lifecycle.get("source_scope_hash"),
            "schema_fingerprint": lifecycle.get("schema_fingerprint"),
        }
    create_relationship = getattr(repo, "create_relationship", None)
    if callable(create_relationship):
        result = await _object_relation_write(create_relationship(
            project_id=project_id,
            ontology_id=ontology_id,
            relationship=relationship_payload,
        ))
    else:
        result = await _object_relation_write(repo.upsert_relationships(
            project_id=project_id,
            ontology_id=ontology_id,
            relationships=[relationship_payload],
            create_only=True,
        ))
    if not result.get("upserted"):
        raise NotFoundException("OntologyRelationEndpoint", f"{relation_data.from_class}->{relation_data.to_class}")
    relationship_key = (result.get("relationship_keys") or [stable_relationship_key])[0]
    # 手工新增关系后立刻补齐 join 键承载属性 + 直连映射 + 规则编译 + 定向样例试跑，
    # 并对这条关系做来源校验（否则来源关系会一直停在「尚未通过数据验证」）。
    await finalize_ontology_write(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        relationship_keys=[relationship_key],
    )
    await db.commit()
    rel = await _relationship_by_key(repo, project_id=project_id, ontology_id=ontology_id, relationship_key=relationship_key)
    if not rel:
        raise NotFoundException("OntologyRelation", relationship_key)
    return _relation_response(ontology_id=ontology_id, rel={
        **rel,
        "binding_feedback": (result.get("binding_feedback") or {}).get(relationship_key),
        "created_at": rel.get("created_at") or ontology.created_at,
        "updated_at": rel.get("updated_at") or ontology.updated_at,
    })


@router.put("/{ontology_id}/relations/{rel_id}", response_model=OntologyRelationResponse)
async def update_ontology_relation(
    project_id: int,
    ontology_id: int,
    rel_id: str,
    relation_update: OntologyRelationUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)

    repo = OntologyRepository(db)
    existing = await _relationship_by_key(repo, project_id=project_id, ontology_id=ontology_id, relationship_key=rel_id)
    if not existing:
        raise NotFoundException("OntologyRelation", rel_id)
    stable_relationship_key = str(existing.get("relationship_key") or rel_id)
    update_fields = relation_update.model_fields_set
    source_entity_key = (
        relation_update.from_class
        if "from_class" in update_fields
        else existing.get("from_class")
    )
    target_entity_key = (
        relation_update.to_class
        if "to_class" in update_fields
        else existing.get("to_class")
    )
    cardinality = (
        relation_update.cardinality
        if "cardinality" in update_fields
        else existing.get("cardinality")
    )
    direction = (
        relation_update.direction
        if "direction" in update_fields
        else existing.get("direction") or "forward"
    )
    relationship_rule = (
        relation_update.relationship_rule
        if "relationship_rule" in update_fields and relation_update.relationship_rule is not None
        else existing.get("relationship_rule") or {}
    )
    lifecycle_input = {
        "materialization_mode": (
            relation_update.materialization_mode
            if "materialization_mode" in update_fields
            else existing.get("materialization_mode") or "source_backed"
        ),
        "materialization_status": (
            relation_update.materialization_status
            if "materialization_status" in update_fields
            else existing.get("materialization_status")
        ),
        "semantic_strength": (
            relation_update.semantic_strength
            if "semantic_strength" in update_fields
            else existing.get("semantic_strength") or "medium"
        ),
        "decision_reason": (
            relation_update.decision_reason
            if "decision_reason" in update_fields
            else existing.get("decision_reason")
        ),
        "evidence_refs": (
            relation_update.evidence_refs
            if "evidence_refs" in update_fields
            else existing.get("evidence_refs") or []
        ),
        "source_scope_hash": (
            relation_update.source_scope_hash
            if "source_scope_hash" in update_fields
            else existing.get("source_scope_hash")
        ),
        "schema_fingerprint": (
            relation_update.schema_fingerprint
            if "schema_fingerprint" in update_fields
            else existing.get("schema_fingerprint")
        ),
        "relationship_definition": relation_update.relationship_definition if 'relationship_definition' in update_fields else existing.get('relationship_definition') or {},
        "relationship_rule": relationship_rule,
        "source_field_refs": (
            relation_update.source_field_refs
            if relation_update.source_field_refs is not None
            else relation_update.source_fields
            if relation_update.source_fields is not None
            else existing.get("source_field_refs") or existing.get("source_fields") or []
        ),
        "source_entity_key": source_entity_key,
        "target_entity_key": target_entity_key,
    }
    if lifecycle_input["materialization_mode"] == "semantic_only":
        # Switching modes is an explicit contract change.  Do not retain an
        # old source-backed rule/field binding merely because the edit form
        # omitted empty fields.
        lifecycle_input["relationship_rule"] = {}
        if "source_fields" not in update_fields and "source_field_refs" not in update_fields:
            lifecycle_input["source_field_refs"] = []
    try:
        lifecycle = normalize_relationship_lifecycle(
            lifecycle_input,
            existing=existing,
            reject_weak=True,
        )
    except RelationshipLifecycleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result = await _object_relation_write(repo.upsert_relationships(
        project_id=project_id,
        ontology_id=ontology_id,
        relationships=[{
            "relationship_key": stable_relationship_key,
            "source_entity_key": source_entity_key,
            "target_entity_key": target_entity_key,
            "predicate_zh": relation_update.edge_alias or existing.get("edge_alias"),
            "predicate_en": relation_update.edge_name or existing.get("edge_name"),
            "cardinality": cardinality,
            "direction": direction,
            "relationship_mapping": relation_update.relationship_mapping if "relationship_mapping" in update_fields else existing.get("relationship_mapping") or {},
            "relationship_definition": lifecycle.get('relationship_definition') or {},
            "relationship_rule": lifecycle.get("relationship_rule") or {},
            "description": relation_update.description if relation_update.description is not None else existing.get("description"),
            "governance_spec": (
                relation_update.governance_spec
                if "governance_spec" in update_fields
                else existing.get("governance_spec") or {}
            ),
            "source_field_refs": (
                lifecycle.get("source_field_refs") or []
            ),
            "evidence_refs": lifecycle.get("evidence_refs") or [],
            "materialization_mode": lifecycle["materialization_mode"],
            "materialization_status": lifecycle["materialization_status"],
            "semantic_strength": lifecycle["semantic_strength"],
            "decision_reason": lifecycle.get("decision_reason"),
            "source_scope_hash": lifecycle.get("source_scope_hash"),
            "schema_fingerprint": lifecycle.get("schema_fingerprint"),
        }],
    ))
    if not result.get("upserted"):
        raise NotFoundException(
            "OntologyRelationEndpoint",
            f"{relation_update.from_class or existing.get('from_class')}->{relation_update.to_class or existing.get('to_class')}",
        )
    # 手工改关系（join 键可能变了）后同样要补齐承载属性、规则与来源校验
    await finalize_ontology_write(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        relationship_keys=[stable_relationship_key],
    )
    await db.commit()
    updated = await _relationship_by_key(
        repo,
        project_id=project_id,
        ontology_id=ontology_id,
        relationship_key=stable_relationship_key,
    )
    return _relation_response(ontology_id=ontology_id, rel={
        **updated,
        "binding_feedback": (result.get("binding_feedback") or {}).get(stable_relationship_key),
        "created_at": updated.get("created_at") or ontology.created_at,
        "updated_at": updated.get("updated_at") or ontology.updated_at,
    })


@router.post("/{ontology_id}/relations/{rel_id}/validate", response_model=BaseResponse)
async def validate_ontology_relation(
    project_id: int,
    ontology_id: int,
    rel_id: str,
    relation_update: OntologyRelationUpdate | None = Body(default=None),
    check_scope: Literal["sample", "source_audit"] = "sample",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """启动或读取已保存关系的检查任务。"""
    if relation_update is not None and relation_update.model_fields_set:
        raise HTTPException(status_code=422, detail="请先保存关系定义，再检查已保存的版本。")
    return await _enqueue_relation_validation(project_id, ontology_id, rel_id, current_user, db, check_scope=check_scope)


async def _enqueue_relation_validation(project_id, ontology_id, rel_id, current_user, db, *, retry=False, check_scope="sample"):
    from services.relationship_validation_jobs import enqueue_relationship_validation

    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    job = await enqueue_relationship_validation(db, project_id=project_id, ontology_id=ontology_id,
                                                relationship_key=rel_id, retry=retry, check_scope=check_scope)
    if job is None:
        raise NotFoundException("OntologyRelation", rel_id)
    await db.commit()
    return BaseResponse.ok(data=job)


@router.get("/{ontology_id}/relations/{rel_id}/validate", response_model=BaseResponse)
async def get_ontology_relation_validation(project_id: int, ontology_id: int, rel_id: str,
                                           check_scope: Literal["sample", "source_audit"] = "sample",
                                           current_user: User = Depends(get_current_user),
                                           db: AsyncSession = Depends(get_db)):
    from services.relationship_validation_jobs import get_relationship_validation_job

    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    job = await get_relationship_validation_job(db, project_id=project_id, ontology_id=ontology_id,
                                                relationship_key=rel_id, check_scope=check_scope)
    return BaseResponse.ok(data=job)


@router.post("/{ontology_id}/relations/{rel_id}/validate/retry", response_model=BaseResponse)
async def retry_ontology_relation_validation(project_id: int, ontology_id: int, rel_id: str,
                                             check_scope: Literal["sample", "source_audit"] = "sample",
                                             current_user: User = Depends(get_current_user),
                                             db: AsyncSession = Depends(get_db)):
    return await _enqueue_relation_validation(project_id, ontology_id, rel_id, current_user, db, retry=True, check_scope=check_scope)


@router.delete("/{ontology_id}/relations/{rel_id}")
async def delete_ontology_relation(
    project_id: int,
    ontology_id: int,
    rel_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)
    result = await OntologyRepository(db).delete_relationship(project_id=project_id, ontology_id=ontology_id, relationship_key=rel_id)
    if not result.get("deleted"):
        raise NotFoundException("OntologyRelation", rel_id)
    await db.commit()
    await finalize_ontology_write(db, project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    return BaseResponse.ok(message="本体关系已删除", data=result)


class RelationshipReviewDecision(BaseModel):
    review_id: int | None = None
    action: str
    reason: str | None = None
    semantic_reason: str | None = None
    source: dict | None = None
    target: dict | None = None


class RelationshipReviewResolveRequest(BaseModel):
    decisions: list[RelationshipReviewDecision]


@router.get("/{ontology_id}/relationship-candidate-reviews", response_model=BaseResponse)
async def list_relationship_review_candidates(
    project_id: int,
    ontology_id: int,
    status: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """关系候选人工复核队列：验证未通过但端点完整的候选待用户确认/拒绝。"""
    from services.relationship_candidate_review import list_review_candidates

    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    data = await list_review_candidates(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        status=status,
        limit=limit or 200,
        offset=offset or 0,
    )
    return BaseResponse.ok(data=data)


@router.post("/{ontology_id}/relationship-candidate-reviews/resolve", response_model=BaseResponse)
async def resolve_relationship_review_candidates(
    project_id: int,
    ontology_id: int,
    request: RelationshipReviewResolveRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确认/拒绝关系候选；确认项写为人工来源的项目级来源事实。"""
    from services.relationship_candidate_review import resolve_review_candidates

    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    data = await resolve_review_candidates(
        db,
        project_id=project_id,
        decisions=[item.model_dump(exclude_none=True) for item in request.decisions],
        resolved_by=current_user.id,
        confirmed_in_review_ui=True,
    )
    if data.get("failed_count") and not data.get("confirmed_count") and not data.get("rejected_count"):
        raise HTTPException(status_code=422, detail=data)
    await db.commit()
    return BaseResponse.ok(message="关系候选复核已处理", data=data)


@router.put('/{ontology_id}/relations/{relationship_id}/bridge-declaration', response_model=BaseResponse)
async def confirm_bridge_declaration(project_id: int, ontology_id: int, relationship_id: int,
                                     declaration: dict = Body(...),
                                     current_user: User = Depends(get_current_user),
                                     db: AsyncSession = Depends(get_db)):
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail='需要管理员权限')
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    from services.relationship_bridge_governance import set_bridge_declaration
    try:
        result = await set_bridge_declaration(db, project_id=project_id, ontology_id=ontology_id,
            relationship_id=relationship_id, declaration=declaration, user_id=current_user.id)
        await db.commit()
    except LookupError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return BaseResponse.ok(data={'status': result['status']})


@router.delete('/{ontology_id}/relations/{relationship_id}/bridge-declaration', response_model=BaseResponse)
async def revoke_bridge_declaration_endpoint(project_id: int, ontology_id: int, relationship_id: int,
                                              current_user: User = Depends(get_current_user),
                                              db: AsyncSession = Depends(get_db)):
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail='需要管理员权限')
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    from services.relationship_bridge_governance import revoke_bridge_declaration
    try:
        await revoke_bridge_declaration(db, project_id=project_id, ontology_id=ontology_id,
                                        relationship_id=relationship_id)
        await db.commit()
    except LookupError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return BaseResponse.ok()
