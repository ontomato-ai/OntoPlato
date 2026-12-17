"""问数系统外部本体更新检查与应用接口。"""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import settings
from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, ForbiddenException
from app.models import ExternalOntologySyncState, OntologyRevision, User
from app.schemas_base import BaseResponse
from services.external_ontology_sync_service import build_snapshot_checksum
from services.external_ontology_sync_state_service import (
    apply_remote_snapshot,
    inspect_remote_snapshot,
)

from ._common import _get_ontology_or_404, verify_project_access

router = APIRouter()


class ExternalSyncInspectRequest(BaseModel):
    provider: str = Field(default="wenshu", min_length=1, max_length=50)
    namespace: str = Field(..., min_length=1, max_length=255)
    target_id: int | None = Field(default=None, gt=0)
    remote_api_version: str | None = None
    remote_snapshot: dict[str, Any] = Field(default_factory=dict)


class ExternalSyncApplyRequest(ExternalSyncInspectRequest):
    selected_identities: list[str] = Field(default_factory=list)


def _state_payload(state: ExternalOntologySyncState, diff: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": state.id,
        "project_id": state.project_id,
        "ontology_id": state.ontology_id,
        "provider": state.provider,
        "namespace": state.namespace,
        "target_id": state.target_id,
        "base_revision_id": state.base_revision_id,
        "last_applied_revision_id": state.last_applied_revision_id,
        "base_checksum": state.base_checksum,
        "local_checksum": state.local_checksum,
        "remote_checksum": state.remote_checksum,
        "diff": diff,
        "updated_at": state.updated_at,
    }


async def _inspect(
    *,
    project_id: int,
    ontology_id: int,
    payload: ExternalSyncInspectRequest,
    db,
    user_id: int | None,
):
    if not str(payload.namespace or "").strip():
        raise BadRequestException("问数 namespace 不能为空")
    state, diff = await inspect_remote_snapshot(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        provider=payload.provider.strip(),
        namespace=payload.namespace,
        remote_snapshot=payload.remote_snapshot,
        target_id=payload.target_id,
        remote_api_version=payload.remote_api_version,
        updated_by=user_id,
    )
    return state, diff


@router.post(
    "/{ontology_id}/external-sync/inspect",
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def inspect_external_sync(
    project_id: int,
    ontology_id: int,
    payload: ExternalSyncInspectRequest,
    current_user: User = Depends(get_current_user),
    db=Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    state, diff = await _inspect(
        project_id=project_id,
        ontology_id=ontology_id,
        payload=payload,
        db=db,
        user_id=current_user.id,
    )
    await db.commit()
    await db.refresh(state)
    return BaseResponse.ok(message="问数系统本体更新已检查", data=_state_payload(state, diff))


def _require_internal_token(token: str) -> None:
    expected = str(getattr(settings, "DATA_SYNC_INTERNAL_TOKEN", "") or "")
    if not expected or not hmac.compare_digest(str(token or ""), expected):
        raise ForbiddenException("无效的数据同步内部令牌")


@router.post("/{ontology_id}/external-sync/internal/inspect")
async def inspect_external_sync_internal(
    project_id: int,
    ontology_id: int,
    payload: ExternalSyncInspectRequest,
    x_data_sync_token: str = Header(default=""),
    db=Depends(get_db),
):
    _require_internal_token(x_data_sync_token)
    await _get_ontology_or_404(db, project_id, ontology_id)
    state, diff = await _inspect(
        project_id=project_id,
        ontology_id=ontology_id,
        payload=payload,
        db=db,
        user_id=None,
    )
    await db.commit()
    await db.refresh(state)
    return BaseResponse.ok(message="问数系统本体更新已检查", data=_state_payload(state, diff))


@router.post(
    "/{ontology_id}/external-sync/apply",
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def apply_external_sync(
    project_id: int,
    ontology_id: int,
    payload: ExternalSyncApplyRequest,
    current_user: User = Depends(get_current_user),
    db=Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    state, _diff = await _inspect(
        project_id=project_id,
        ontology_id=ontology_id,
        payload=payload,
        db=db,
        user_id=current_user.id,
    )
    result = await apply_remote_snapshot(
        db,
        state=state,
        remote_snapshot=payload.remote_snapshot,
        selected_identities=payload.selected_identities,
        user_id=current_user.id,
    )
    if not result.get("applied"):
        await db.rollback()
        raise HTTPException(status_code=409, detail=result)
    await db.commit()
    return BaseResponse.ok(message="问数系统更新已应用，本体工作区已刷新", data=result)


@router.post("/{ontology_id}/external-sync/internal/apply")
async def apply_external_sync_internal(
    project_id: int,
    ontology_id: int,
    payload: ExternalSyncApplyRequest,
    x_data_sync_token: str = Header(default=""),
    db=Depends(get_db),
):
    _require_internal_token(x_data_sync_token)
    await _get_ontology_or_404(db, project_id, ontology_id)
    state, _diff = await _inspect(
        project_id=project_id,
        ontology_id=ontology_id,
        payload=payload,
        db=db,
        user_id=None,
    )
    result = await apply_remote_snapshot(
        db,
        state=state,
        remote_snapshot=payload.remote_snapshot,
        selected_identities=payload.selected_identities,
        user_id=None,
    )
    if not result.get("applied"):
        await db.rollback()
        raise HTTPException(status_code=409, detail=result)
    await db.commit()
    return BaseResponse.ok(message="问数系统更新已应用，本体工作区已刷新", data=result)


@router.get("/{ontology_id}/external-sync/state")
async def get_external_sync_state(
    project_id: int,
    ontology_id: int,
    provider: str = "wenshu",
    namespace: str | None = None,
    current_user: User = Depends(get_current_user),
    db=Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    stmt = select(ExternalOntologySyncState).where(
        ExternalOntologySyncState.project_id == project_id,
        ExternalOntologySyncState.ontology_id == ontology_id,
        ExternalOntologySyncState.provider == provider,
    )
    if namespace is not None:
        stmt = stmt.where(ExternalOntologySyncState.normalized_namespace == namespace.strip())
    state = await db.scalar(stmt.order_by(ExternalOntologySyncState.updated_at.desc()).limit(1))
    return BaseResponse.ok(
        message="问数系统本体同步状态已查询",
        data=_state_payload(state, state.last_diff or {}) if state else None,
    )


__all__ = ["router"]
