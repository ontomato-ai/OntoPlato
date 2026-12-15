"""逐批建模（walkthrough）API。

口径见 `docs/architecture/2026-10-27-逐批建模与人机确认工作流.md`。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from services.modeling_walkthrough import (
    advance_walkthrough,
    close_walkthrough,
    commit_batch,
    create_walkthrough,
    get_batch,
    get_walkthrough_state,
    list_walkthroughs,
    resolve_items,
    stage_items,
)

from ._common import verify_project_access

router = APIRouter()


class WalkthroughCreateRequest(BaseModel):
    project_id: int
    ontology_id: int = 0
    dimension: str = "source"
    batch_size: int = Field(default=4, ge=1, le=20)
    scope: dict[str, Any] = Field(default_factory=dict)


class WalkthroughItemsRequest(BaseModel):
    project_id: int
    items: list[dict[str, Any]] = Field(default_factory=list)


class WalkthroughDecisionsRequest(BaseModel):
    project_id: int
    decisions: list[dict[str, Any]] = Field(default_factory=list)


class WalkthroughCloseRequest(BaseModel):
    project_id: int
    status: str = "paused"


@router.post("/modeling-walkthroughs", response_model=BaseResponse)
async def create_modeling_walkthrough(
    request: WalkthroughCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    data = await create_walkthrough(
        db,
        project_id=int(request.project_id),
        user_id=int(current_user.id),
        ontology_id=int(request.ontology_id or 0),
        dimension=request.dimension,
        batch_size=request.batch_size,
        scope=request.scope,
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("message") or data.get("error") or "创建失败")
    return BaseResponse.ok(message="逐批建模已创建", data=data)


@router.get("/modeling-walkthroughs", response_model=BaseResponse)
async def list_modeling_walkthroughs(
    project_id: int = Query(...),
    status: str = Query(""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    data = await list_walkthroughs(db, project_id=int(project_id), status=status)
    return BaseResponse.ok(data=data)


@router.get("/modeling-walkthroughs/{walkthrough_id}", response_model=BaseResponse)
async def get_modeling_walkthrough(
    walkthrough_id: str,
    project_id: int = Query(...),
    batch_no: int = Query(0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    data = await get_walkthrough_state(
        db, project_id=int(project_id), walkthrough_id=walkthrough_id, batch_no=int(batch_no or 0)
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=404, message=data.get("error") or "未找到")
    return BaseResponse.ok(data=data)


@router.get("/modeling-walkthroughs/{walkthrough_id}/batches/{batch_no}", response_model=BaseResponse)
async def get_modeling_batch(
    walkthrough_id: str,
    batch_no: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    data = await get_batch(db, project_id=int(project_id), walkthrough_id=walkthrough_id, batch_no=int(batch_no))
    if data.get("success") is False:
        return BaseResponse.fail(code=404, message=data.get("error") or "未找到")
    return BaseResponse.ok(data=data)


@router.post("/modeling-walkthroughs/{walkthrough_id}/stage-items", response_model=BaseResponse)
async def stage_modeling_items(
    walkthrough_id: str,
    request: WalkthroughItemsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    data = await stage_items(
        db,
        project_id=int(request.project_id),
        walkthrough_id=walkthrough_id,
        items=request.items,
        user_id=int(current_user.id),
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("message") or data.get("error") or "写入待确认项失败")
    return BaseResponse.ok(message="待确认项已更新", data=data)


@router.post("/modeling-walkthroughs/{walkthrough_id}/resolve-items", response_model=BaseResponse)
async def resolve_modeling_items(
    walkthrough_id: str,
    request: WalkthroughDecisionsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    data = await resolve_items(
        db,
        project_id=int(request.project_id),
        walkthrough_id=walkthrough_id,
        decisions=request.decisions,
        user_id=int(current_user.id),
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("message") or data.get("error") or "保存裁决失败")
    return BaseResponse.ok(message="裁决已保存", data=data)


@router.post("/modeling-walkthroughs/{walkthrough_id}/commit-batch", response_model=BaseResponse)
async def commit_modeling_batch(
    walkthrough_id: str,
    request: WalkthroughCloseRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    data = await commit_batch(
        db,
        project_id=int(request.project_id),
        walkthrough_id=walkthrough_id,
        user_id=int(current_user.id),
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("message") or data.get("error") or "提交本批失败")
    return BaseResponse.ok(message="本批已确认落库", data=data)


@router.post("/modeling-walkthroughs/{walkthrough_id}/advance", response_model=BaseResponse)
async def advance_modeling_walkthrough(
    walkthrough_id: str,
    request: WalkthroughCloseRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    data = await advance_walkthrough(
        db, project_id=int(request.project_id), walkthrough_id=walkthrough_id
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("message") or data.get("error") or "推进失败")
    return BaseResponse.ok(message="已推进到下一批", data=data)


@router.post("/modeling-walkthroughs/{walkthrough_id}/close", response_model=BaseResponse)
async def close_modeling_walkthrough(
    walkthrough_id: str,
    request: WalkthroughCloseRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    data = await close_walkthrough(
        db,
        project_id=int(request.project_id),
        walkthrough_id=walkthrough_id,
        status=request.status,
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("message") or data.get("error") or "关闭失败")
    return BaseResponse.ok(message="逐批建模已关闭", data=data)



