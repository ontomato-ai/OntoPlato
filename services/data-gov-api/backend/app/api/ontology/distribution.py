"""Ontology semantic package distribution control-plane routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException
from app.models import User
from app.schemas_base import BaseResponse
from services.ontology_distribution_service import DistributionError, OntologyDistributionService

from ._common import _get_ontology_or_404, verify_project_access


router = APIRouter()


class DistributionCreateRequest(BaseModel):
    ontology_version_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=200)
    destination_url: str = Field(min_length=1, max_length=1000)
    delivery_mode: Literal["webhook"] = "webhook"
    webhook_secret: str | None = Field(default=None, max_length=500)


class DistributionStatusRequest(BaseModel):
    status: Literal["active", "paused", "retired"]


async def _context(project_id: int, ontology_id: int, user: User, db: AsyncSession):
    await verify_project_access(project_id, user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    return OntologyDistributionService(db)


@router.get(
    "/{ontology_id}/manager/distributions",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def list_distributions(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = await _context(project_id, ontology_id, current_user, db)
    return BaseResponse.ok(message="语义包分发订阅已查询", data=await service.list_subscriptions(project_id=project_id, ontology_id=ontology_id))


@router.post(
    "/{ontology_id}/manager/distributions",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def create_distribution(
    project_id: int,
    ontology_id: int,
    request: DistributionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = await _context(project_id, ontology_id, current_user, db)
    try:
        result = await service.create_subscription(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=request.ontology_version_id,
            name=request.name,
            destination_url=request.destination_url,
            delivery_mode=request.delivery_mode,
            webhook_secret=request.webhook_secret,
            created_by=current_user.id,
        )
        await db.commit()
    except (DistributionError, ValueError) as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.created(message="语义包分发订阅已创建", data=result)


@router.patch(
    "/{ontology_id}/manager/distributions/{subscription_id}/status",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def set_distribution_status(
    project_id: int,
    ontology_id: int,
    subscription_id: int,
    request: DistributionStatusRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = await _context(project_id, ontology_id, current_user, db)
    try:
        result = await service.set_status(project_id=project_id, ontology_id=ontology_id, subscription_id=subscription_id, status=request.status)
        await db.commit()
    except DistributionError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="语义包分发订阅状态已更新", data=result)


@router.post(
    "/{ontology_id}/manager/distributions/{subscription_id}/deliver",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.publish"))],
)
async def deliver_distribution(
    project_id: int,
    ontology_id: int,
    subscription_id: int,
    preview: bool = Query(default=True),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = await _context(project_id, ontology_id, current_user, db)
    try:
        subscription = await service.load_subscription(project_id=project_id, subscription_id=subscription_id)
        if int(subscription.ontology_id) != int(ontology_id):
            raise DistributionError("分发订阅不属于当前本体")
        result = await service.deliver(subscription_id=subscription_id, project_id=project_id, actor_id=current_user.id, preview=preview)
        await db.commit()
    except DistributionError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="语义包分发预览完成" if preview else "语义包已投递", data=result)


__all__ = ["router"]
