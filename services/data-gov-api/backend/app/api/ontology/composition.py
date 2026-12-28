"""Native GeWu endpoints for the existing object-composition service."""
import hashlib
import hmac
import json
import time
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
    expected_preview_plan_digest: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_composition_digest: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class ObjectCompositionSaveRequest(ObjectCompositionRequest):
    platform_approval: str = Field(min_length=1, max_length=3000)


router = APIRouter()


def _payload(request: ObjectCompositionRequest, project_id: int) -> dict[str, Any]:
    if request.project_id is not None and request.project_id != project_id:
        raise BadRequestException("组合计划不属于当前项目")
    return {
        **request.model_dump(exclude_none=True, exclude={"platform_approval"}),
        "project_id": project_id,
    }


def _conversation(current_user: User, project_id: int) -> SimpleNamespace:
    return SimpleNamespace(project_id=project_id, user_id=current_user.id)


def _safe_refusal(result: dict, *, saving: bool) -> BadRequestException:
    # Engine/connector error prose can mention unavailable sources or physical
    # details. Only return fixed, actionable categories through the native API.
    message = str(result.get("error") or "")
    categories = (
        ("须重新预览", "GEWU_COMPOSITION_PREVIEW_CHANGED：组合计划或影响已变化，须重新预览"),
        ("共享组合草稿已变化", "GEWU_COMPOSITION_PREVIEW_CHANGED：共享组合草稿已变化，须重新预览"),
        ("缺少业务键", "GEWU_COMPOSITION_KEY_REQUIRED：缺少业务键，请核对组合输出"),
        ("not_visible", "GEWU_COMPOSITION_SOURCE_SCOPE：来源不在当前项目建模范围或不可见"),
        ("当前项目建模范围", "GEWU_COMPOSITION_SOURCE_SCOPE：来源不在当前项目建模范围或不可见"),
        ("组合来源不可见", "GEWU_COMPOSITION_SOURCE_SCOPE：组合来源不可见"),
        ("锁定", "GEWU_COMPOSITION_TARGET_LOCKED：目标对象或属性已锁定"),
        ("不能替换旧映射", "GEWU_COMPOSITION_REPLACEMENT_REFUSED：不能替换旧映射"),
    )
    for marker, safe in categories:
        if marker in message:
            return BadRequestException(safe)
    return BadRequestException("GEWU_COMPOSITION_REFUSED：组合" + ("应用" if saving else "预览")
                               + "未完成，请核对当前工作稿、来源表、业务键和转换规则")


def _verify_platform_approval(request: ObjectCompositionSaveRequest, project_id: int) -> None:
    from app.api.platform_bridge import _secret

    if not request.expected_preview_plan_digest:
        raise BadRequestException("必须先预览并确认同一逻辑组合计划")
    signature, _, body = request.platform_approval.partition(".")
    expected = hmac.new(_secret(), ("gewu.composition.v1:" + body).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        raise BadRequestException("平台确认无效")
    try:
        project, ontology, digest, expires = json.loads(body)
        now = time.time()
        if (type(project) is int and type(ontology) is int and type(expires) is int
                and (project, ontology, digest) == (project_id, request.ontology_id, request.expected_preview_plan_digest)
                and now < expires <= now + 120):
            return
    except (TypeError, ValueError):
        pass
    raise BadRequestException("确认目标不符或已过期")


@router.post(
    "/object-composition/preview", response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def preview_object_composition(
    project_id: int,
    request: ObjectCompositionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Preview the existing logical union/join without saving layout or mappings."""
    from .core import _ensure_global_ontology_edit

    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    result, _status, ok = await preview_composition(
        db, _payload(request, project_id), _conversation(current_user, project_id), native=True,
    )
    if not ok:
        raise _safe_refusal(result, saving=False)
    return BaseResponse.ok(data=result)


@router.post(
    "/object-composition/materialize",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def materialize_object_composition(
    project_id: int,
    request: ObjectCompositionSaveRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Apply the existing logical composition plan in one transaction."""
    from .core import _ensure_global_ontology_edit

    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    payload = _payload(request, project_id)
    _verify_platform_approval(request, project_id)
    try:
        result, _status, ok = await materialize(
            db, payload, _conversation(current_user, project_id), native=True,
        )
        if not ok:
            raise _safe_refusal(result, saving=True)
        if result.get("outcome") == "needs_confirmation":
            await db.rollback()
        else:
            await db.commit()
    except Exception:
        await db.rollback()
        raise
    return BaseResponse.ok(data=result)
