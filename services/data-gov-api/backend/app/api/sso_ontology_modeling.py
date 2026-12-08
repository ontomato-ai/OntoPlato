"""Authenticated namespace binding endpoints for Wenshu ontology entries."""

from dataclasses import asdict

from fastapi import APIRouter, Depends
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_identity
from app.exceptions import ConflictException
from app.models import User
from app.schemas.sso_ontology_modeling import (
    NamespaceBindingCreate,
    NamespaceBindingRebind,
    NamespaceBindingStatusChange,
)
from app.schemas_base import BaseResponse
from app.services.external_namespace_binding_service import (
    EntryResolution,
    ExternalNamespaceBindingService,
)


router = APIRouter(
    prefix="/sso/ontology-modeling/entry-contexts",
    tags=["问数本体建模入口"],
)


def _resolution_data(resolution: EntryResolution) -> dict:
    return asdict(resolution)


@router.get("/{entry_context_id}", response_model=BaseResponse)
async def get_entry_context(
    entry_context_id: str,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    resolution = await ExternalNamespaceBindingService(db).get_entry_context(
        entry_context_id,
        current_user,
    )
    return BaseResponse.ok(data=_resolution_data(resolution))


@router.get("/{entry_context_id}/eligible-projects", response_model=BaseResponse)
async def list_eligible_projects(
    entry_context_id: str,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    items = await ExternalNamespaceBindingService(db).list_eligible_projects(
        entry_context_id,
        current_user,
    )
    return BaseResponse.ok(data={"items": items})


@router.post("/{entry_context_id}/binding", response_model=BaseResponse)
async def bind_namespace(
    entry_context_id: str,
    payload: NamespaceBindingCreate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    try:
        resolution = await ExternalNamespaceBindingService(db).bind(
            entry_context_id,
            current_user,
            payload.project_id,
            payload.metadata,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictException("命名空间已被绑定，请刷新后重试") from exc
    return BaseResponse.ok(message="绑定成功", data=_resolution_data(resolution))


@router.put("/{entry_context_id}/binding", response_model=BaseResponse)
async def rebind_namespace(
    entry_context_id: str,
    payload: NamespaceBindingRebind,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    resolution = await ExternalNamespaceBindingService(db).rebind(
        entry_context_id,
        current_user,
        payload.project_id,
        payload.version,
        payload.reason,
        payload.confirmed,
    )
    await db.commit()
    return BaseResponse.ok(message="改绑成功", data=_resolution_data(resolution))


@router.patch("/{entry_context_id}/binding/status", response_model=BaseResponse)
async def change_binding_status(
    entry_context_id: str,
    payload: NamespaceBindingStatusChange,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    resolution = await ExternalNamespaceBindingService(db).change_status(
        entry_context_id,
        current_user,
        payload.status,
        payload.version,
        payload.reason,
    )
    await db.commit()
    return BaseResponse.ok(message="状态已更新", data=_resolution_data(resolution))


@router.get("/{entry_context_id}/binding/history", response_model=BaseResponse)
async def get_binding_history(
    entry_context_id: str,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    items = await ExternalNamespaceBindingService(db).get_binding_history(
        entry_context_id,
        current_user,
    )
    return BaseResponse.ok(data={"items": items})
