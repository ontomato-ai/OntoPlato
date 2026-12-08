"""不可变本体语义修订与映射包路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, NotFoundException
from app.models import OntologyMappingBundle, OntologyRevision, User
from app.schemas_base import BaseResponse
from services.ontology_revision_service import (
    build_mapping_bundle,
    build_semantic_snapshot,
    commit_revision,
    content_hash,
)
from services.ontology_repository import OntologyRepository
from services.ontology_snapshot_service import OntologySnapshotService

from ._common import _get_ontology_or_404, verify_project_access

router = APIRouter()


class RevisionCommitRequest(BaseModel):
    base_revision_id: int | None = Field(default=None, gt=0)
    change_set_id: int | None = Field(default=None, gt=0)


class MappingBundleCreateRequest(BaseModel):
    semantic_revision_id: int = Field(..., gt=0)
    manifest: dict[str, Any] = Field(default_factory=dict)
    source_schema_refs: list[dict[str, Any]] = Field(default_factory=list)


def _revision_payload(item: OntologyRevision) -> dict[str, Any]:
    return {
        "id": item.id,
        "ontology_id": item.ontology_id,
        "project_id": item.project_id,
        "revision_no": item.revision_no,
        "parent_revision_id": item.parent_revision_id,
        "content_hash": item.content_hash,
        "snapshot": item.snapshot or {},
        "change_set_id": item.change_set_id,
        "created_by": item.created_by,
        "created_at": item.created_at,
        "reused": bool(getattr(item, "_revision_reused", False)),
    }


def _bundle_payload(item: OntologyMappingBundle) -> dict[str, Any]:
    return {
        "id": item.id,
        "ontology_id": item.ontology_id,
        "project_id": item.project_id,
        "semantic_revision_id": item.semantic_revision_id,
        "bundle_no": item.bundle_no,
        "manifest": item.manifest or {},
        "source_schema_refs": item.source_schema_refs or [],
        "content_hash": item.content_hash,
        "status": item.status,
        "created_by": item.created_by,
        "created_at": item.created_at,
    }


async def _revision_scope(db: AsyncSession, project_id: int, ontology_id: int, revision_id: int) -> OntologyRevision:
    item = await db.scalar(select(OntologyRevision).where(
        OntologyRevision.id == revision_id,
        OntologyRevision.project_id == project_id,
        OntologyRevision.ontology_id == ontology_id,
    ))
    if item is None:
        raise NotFoundException("OntologyRevision", revision_id)
    return item


@router.get("/{ontology_id}/revisions")
async def list_revisions(
    project_id: int,
    ontology_id: int,
    include_snapshot: bool = True,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    result = await db.execute(select(OntologyRevision).where(
        OntologyRevision.project_id == project_id,
        OntologyRevision.ontology_id == ontology_id,
    ).order_by(OntologyRevision.revision_no.desc()))
    return BaseResponse.ok(
        message="本体语义修订已查询",
        data=[
            _revision_payload(item) if include_snapshot else {
                key: value
                for key, value in _revision_payload(item).items()
                if key != "snapshot"
            }
            for item in result.scalars().all()
        ],
    )


@router.post("/{ontology_id}/revisions/commit", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def commit_revision_route(project_id: int, ontology_id: int, request: RevisionCommitRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    snapshot = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(project_id=project_id, ontology_id=ontology_id)
    try:
        item = await commit_revision(db, project_id=project_id, ontology_id=ontology_id, snapshot=snapshot, base_revision_id=request.base_revision_id, change_set_id=request.change_set_id, created_by=current_user.id)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    await db.refresh(item)
    return BaseResponse.ok(message="本体语义修订已提交", data=_revision_payload(item))


@router.get("/{ontology_id}/revisions/{revision_id}")
async def get_revision(project_id: int, ontology_id: int, revision_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    item = await _revision_scope(db, project_id, ontology_id, revision_id)
    return BaseResponse.ok(message="本体语义修订已查询", data=_revision_payload(item))


@router.post("/{ontology_id}/mapping-bundles", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def create_mapping_bundle(project_id: int, ontology_id: int, request: MappingBundleCreateRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    await _revision_scope(db, project_id, ontology_id, request.semantic_revision_id)
    item = await build_mapping_bundle(db, project_id=project_id, ontology_id=ontology_id, semantic_revision_id=request.semantic_revision_id, manifest=request.manifest, source_schema_refs=request.source_schema_refs, created_by=current_user.id)
    await db.commit()
    await db.refresh(item)
    return BaseResponse.ok(message="本体映射包已提交", data=_bundle_payload(item))


@router.get("/{ontology_id}/mapping-bundles")
async def list_mapping_bundles(project_id: int, ontology_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    result = await db.execute(select(OntologyMappingBundle).where(
        OntologyMappingBundle.project_id == project_id,
        OntologyMappingBundle.ontology_id == ontology_id,
    ).order_by(OntologyMappingBundle.bundle_no.desc()))
    return BaseResponse.ok(message="本体映射包已查询", data=[_bundle_payload(item) for item in result.scalars().all()])
