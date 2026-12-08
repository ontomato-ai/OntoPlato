"""Project-level ontology modeling scope routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.ontology_modeling_scope import (
    ModelingScopeConflictResolutionRequest,
    ModelingScopeImpactRequest,
    ModelingScopeResponse,
    ModelingScopeStaleRuleResolutionRequest,
    ModelingScopeUpdateRequest,
)
from app.schemas_base import BaseResponse
from services.ontology_modeling_scope import ModelingScopeError, OntologyModelingScopeService

from ..support.permissions import verify_project_access


router = APIRouter()


async def _can_edit_scope(
    db: AsyncSession,
    user: User,
    project_id: int,
) -> bool:
    from services.ontology_modeling_scope import can_edit_modeling_scope
    return await can_edit_modeling_scope(db, user, project_id)


async def _require_scope_edit(db: AsyncSession, user: User, project_id: int) -> None:
    if not await _can_edit_scope(db, user, project_id):
        raise HTTPException(
            status_code=403,
            detail={"code": "modeling_scope_forbidden", "message": "缺少项目权限: datasource.manage"},
        )


def _raise_scope_error(error: ModelingScopeError) -> None:
    status_code = 409 if error.code in {
        "scope_revision_conflict",
        "scope_decision_required",
        "scope_impact_changed",
        "modeling_scope_stale",
        "source_out_of_modeling_scope",
    } else 422
    raise HTTPException(
        status_code=status_code,
        detail={"code": error.code, "message": error.message, "details": error.details},
    ) from error


@router.get("/modeling-scope", response_model=BaseResponse)
async def get_modeling_scope(
    project_id: int,
    datasource_ids: list[int] | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await verify_project_access(project_id, current_user, db)
    service = OntologyModelingScopeService(db)
    scope = await service.resolve_project(project_id, datasource_ids=datasource_ids)
    full_scope = scope if not datasource_ids else await service.resolve_project(project_id)
    conflicts = await service.list_conflicts(project_id)
    suppressed_mappings = await service.list_suppressed_mappings(
        project_id,
        resolved_scope=full_scope,
    )
    if datasource_ids:
        selected_ids = {int(item) for item in datasource_ids}
        suppressed_mappings = [
            item
            for item in suppressed_mappings
            if int(item.get("datasource_id") or 0) in selected_ids
        ]
    payload = {
        **scope.to_record(),
        "inline_preview": (getattr(project, "config", None) or {}).get("modeling_inline_preview", True) is not False,
        "can_edit": await _can_edit_scope(db, current_user, project_id),
        "conflicts": conflicts,
        "conflict_summary": {
            "total": len(conflicts),
            "blocking": sum(1 for item in conflicts if item.get("severity") == "blocking"),
        },
        "suppressed_mappings": suppressed_mappings,
    }
    validated = ModelingScopeResponse.model_validate(payload).model_dump()
    return BaseResponse.ok(data=validated)


@router.post("/modeling-scope/impact", response_model=BaseResponse)
async def preview_modeling_scope_impact(
    request: ModelingScopeImpactRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _require_scope_edit(db, current_user, project_id)
    try:
        impact = await OntologyModelingScopeService(db).preview_changes(
            project_id=project_id,
            expected_revision=request.expected_revision,
            changes=request.changes,
        )
    except ModelingScopeError as error:
        _raise_scope_error(error)
    if impact["feedback"]["disposition"] == "needs_decision":
        from services.modeling_operation_feedback import decision_ref, DecisionSigningUnavailable
        try:
            impact["decision_ref"] = decision_ref(project_id, current_user.id, impact["impact_hash"])
        except DecisionSigningUnavailable as exc:
            raise HTTPException(status_code=503, detail={"code": "modeling_decision_unavailable", "message": str(exc), "feedback": impact["feedback"]}) from exc
    return BaseResponse.ok(data=impact)


@router.patch("/modeling-scope", response_model=BaseResponse)
async def update_modeling_scope(
    request: ModelingScopeUpdateRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _require_scope_edit(db, current_user, project_id)
    try:
        result = await OntologyModelingScopeService(db).apply_changes(
            project_id=project_id,
            expected_revision=request.expected_revision,
            impact_hash=request.impact_hash,
            decision_ref=request.decision_ref if request.decision == "apply_with_pending" else None,
            changes=request.changes,
            user_id=current_user.id,
        )
        await db.commit()
    except ModelingScopeError as error:
        await db.rollback()
        _raise_scope_error(error)
    return BaseResponse.ok(message="本体建模范围已更新", data=result)


@router.post("/modeling-scope/conflicts/resolve", response_model=BaseResponse)
async def resolve_modeling_scope_conflicts(
    request: ModelingScopeConflictResolutionRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _require_scope_edit(db, current_user, project_id)
    try:
        result = await OntologyModelingScopeService(db).resolve_mapping_conflicts(
            project_id=project_id,
            expected_revision=request.expected_revision,
            action=request.action,
            mapping_ids=request.mapping_ids,
            reason=request.reason,
            user_id=current_user.id,
        )
        await db.commit()
    except ModelingScopeError as error:
        await db.rollback()
        _raise_scope_error(error)
    return BaseResponse.ok(message="范围冲突已处理", data=result)


@router.post("/modeling-scope/stale-rules/resolve", response_model=BaseResponse)
async def resolve_modeling_scope_stale_rule(
    request: ModelingScopeStaleRuleResolutionRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _require_scope_edit(db, current_user, project_id)
    try:
        result = await OntologyModelingScopeService(db).resolve_stale_rule(
            project_id=project_id,
            expected_revision=request.expected_revision,
            action=request.action,
            stale_rule_id=request.stale_rule_id,
            target=request.target,
            impact_hash=request.impact_hash,
            reason=request.reason,
            user_id=current_user.id,
        )
        await db.commit()
    except ModelingScopeError as error:
        await db.rollback()
        _raise_scope_error(error)
    return BaseResponse.ok(message="失效范围规则已处理", data=result)


__all__ = ["router"]
