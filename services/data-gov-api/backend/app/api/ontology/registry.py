"""Published ontology registry read API.

Consumers receive a version-bound semantic contract. This route never exposes
the editable working copy as an implicit ``latest`` version.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import NotFoundException
from app.models import User
from app.schemas_base import BaseResponse
from services.ontology_registry_service import build_registry_package
from services.ontology_version_service import OntologyVersionService

from ._common import _get_ontology_or_404, verify_project_access


router = APIRouter()


@router.get(
    "/{ontology_id}/registry",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def get_published_ontology_registry(
    project_id: int,
    ontology_id: int,
    version_id: Optional[int] = None,
    version: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return a version-bound ontology contract for downstream consumers."""
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    service = OntologyVersionService(db)
    if version_id is not None or version:
        record = await service.get_published_release(
            ontology_id=ontology.id,
            version_id=version_id,
            version=version,
        )
    else:
        record = await service.get_latest_published_release(ontology_id=ontology.id)
        if record is None:
            raise NotFoundException("PublishedOntologyVersion", ontology.id)
    package = build_registry_package(ontology=ontology, version_record=record)
    return BaseResponse.ok(message="已发布本体消费契约已查询", data=package)


__all__ = ["router"]
