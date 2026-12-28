"""Native GeWu endpoints for the existing object-composition service."""
from types import SimpleNamespace
from typing import Any, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException
from app.models import User
from app.schemas_base import BaseResponse
from services.object_composition import materialize, preview_composition

from ._common import verify_project_access


class ObjectCompositionRequest(BaseModel):
    """Only the inputs consumed by the existing logical composition service."""

    model_config = ConfigDict(extra="forbid")

    project_id: Optional[int] = None
    ontology_id: int = Field(gt=0)
    composition_target: str = Field(min_length=1, max_length=200)
    composition_plan: Optional[dict[str, Any]] = None
    key_fields: Optional[List[str]] = None
    row_limit: Optional[int] = None
    replace_existing_mappings: bool = False
    expected_preview_plan_digest: Optional[str] = None
    expected_composition_digest: Optional[str] = None
    expected_effect_hash: Optional[str] = None
    idempotency_key: Optional[str] = None
    conversation_id: Optional[str] = None


router = APIRouter()


def _payload(request: ObjectCompositionRequest, project_id: int) -> dict[str, Any]:
    return {
        **request.model_dump(exclude_none=True),
        "project_id": project_id,
    }


def _conversation(current_user: User, project_id: int) -> SimpleNamespace:
    return SimpleNamespace(project_id=project_id, user_id=current_user.id)


@router.post("/object-composition/preview", response_model=BaseResponse)
async def preview_object_composition(
    project_id: int,
    request: ObjectCompositionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Preview the existing logical union/join without saving layout or mappings."""
    await verify_project_access(project_id, current_user, db)
    result, _status, ok = await preview_composition(
        db, _payload(request, project_id), _conversation(current_user, project_id)
    )
    if not ok:
        raise BadRequestException(str(result.get("error") or "组合预览失败"))
    return BaseResponse.ok(data=result)


@router.post(
    "/object-composition/materialize",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def materialize_object_composition(
    project_id: int,
    request: ObjectCompositionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Apply the existing logical composition plan in one transaction."""
    from .core import _ensure_global_ontology_edit

    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    try:
        result, _status, ok = await materialize(
            db, _payload(request, project_id), _conversation(current_user, project_id)
        )
        if not ok:
            await db.rollback()
            raise BadRequestException(str(result.get("error") or "组合应用失败"))
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return BaseResponse.ok(data=result)
