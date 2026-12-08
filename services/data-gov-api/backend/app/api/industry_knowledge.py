"""行业知识素材包 API。"""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_identity
from app.api.project_routes.common import _ensure_project_member, _ensure_project_permission
from app.database import get_db
from app.deps import require_permission
from app.models import User
from app.schemas_base import BaseResponse
from services.industry_knowledge_generation import generate_industry_knowledge_pack_draft
from services.industry_knowledge_pack_service import industry_knowledge_pack_service


router = APIRouter(prefix="/industry-knowledge", tags=["Industry Knowledge"])


class BindIndustryPackRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    pack_id: int = Field(..., ge=1)
    reason: str | None = None
    priority: int = Field(100, ge=1, le=1000)


class UnbindIndustryPackRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    pack_id: int = Field(..., ge=1)


class AdoptIndustryAssetsRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    asset_ids: list[int] = Field(default_factory=list)
    reason: str | None = None


class ImportIndustryPackRequest(BaseModel):
    package: dict[str, Any]
    overwrite: bool = False


class UpdateIndustryPackRequest(BaseModel):
    industry_id: str | None = None
    name: str | None = None
    description: str | None = None
    status: str | None = None
    license_type: str | None = None
    license_summary: str | None = None
    source_summary: dict[str, Any] | None = None
    tags: list[str] | None = None


class UpsertIndustryAssetRequest(BaseModel):
    asset_key: str | None = None
    asset_type: str | None = None
    title: str | None = None
    canonical_name: str | None = None
    summary: str | None = None
    payload: dict[str, Any] | None = None
    evidence_refs: list[dict[str, Any]] | None = None
    confidence: float | None = None
    source_kind: str | None = None
    source_ref: str | None = None
    license_ref: str | None = None
    tags: list[str] | None = None
    status: str | None = None


class GenerateIndustryPackRequest(BaseModel):
    industry_id: str | None = None
    industry_name: str
    scenario: str | None = None
    source_policy: dict[str, Any] = Field(default_factory=dict)
    pack_key: str | None = None


class ApplyIndustryKnowledgeOperationRequest(BaseModel):
    op: str
    project_id: int | None = None
    pack_id: int | None = None
    asset_ids: list[int] = Field(default_factory=list)
    reason: str | None = None
    priority: int = Field(100, ge=1, le=1000)


@router.get("/packs", response_model=BaseResponse)
async def list_industry_knowledge_packs(
    include_assets: bool = Query(False),
    summary_only: bool = Query(False),
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    packs = await industry_knowledge_pack_service.list_packs(
        db,
        include_assets=include_assets and not summary_only,
    )
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材包列表", data={"packs": packs})


@router.post("/packs/import", response_model=BaseResponse)
async def import_industry_knowledge_pack(
    request: ImportIndustryPackRequest,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    try:
        result = await industry_knowledge_pack_service.import_pack_package(
            db,
            request.package,
            user_id=current_user.id,
            overwrite=request.overwrite,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材包已导入", data=result)


@router.get("/packs/{pack_id}/export", response_model=BaseResponse)
async def export_industry_knowledge_pack(
    pack_id: int,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    try:
        result = await industry_knowledge_pack_service.export_pack_package(db, pack_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材包导出内容", data=result)


@router.put("/packs/{pack_id}", response_model=BaseResponse)
async def update_industry_knowledge_pack(
    pack_id: int,
    request: UpdateIndustryPackRequest,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    changes = request.model_dump(exclude_unset=True)
    try:
        result = await industry_knowledge_pack_service.update_pack(db, pack_id, changes, user_id=current_user.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材包已更新", data=result)


@router.delete("/packs/{pack_id}", response_model=BaseResponse)
async def delete_industry_knowledge_pack(
    pack_id: int,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    try:
        result = await industry_knowledge_pack_service.delete_pack(db, pack_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材包已删除", data=result)


@router.post("/packs/{pack_id}/assets", response_model=BaseResponse)
async def create_industry_knowledge_asset(
    pack_id: int,
    request: UpsertIndustryAssetRequest,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    try:
        result = await industry_knowledge_pack_service.create_pack_asset(
            db,
            pack_id,
            request.model_dump(exclude_unset=True),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业素材已新增", data=result)


@router.put("/packs/{pack_id}/assets/{asset_id}", response_model=BaseResponse)
async def update_industry_knowledge_asset(
    pack_id: int,
    asset_id: int,
    request: UpsertIndustryAssetRequest,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    try:
        result = await industry_knowledge_pack_service.update_pack_asset(
            db,
            pack_id,
            asset_id,
            request.model_dump(exclude_unset=True),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业素材已更新", data=result)


@router.delete("/packs/{pack_id}/assets/{asset_id}", response_model=BaseResponse)
async def delete_industry_knowledge_asset(
    pack_id: int,
    asset_id: int,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    try:
        result = await industry_knowledge_pack_service.delete_pack_asset(db, pack_id, asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业素材已删除", data=result)


@router.post("/generation-jobs", response_model=BaseResponse)
async def generate_industry_knowledge_pack(
    request: GenerateIndustryPackRequest,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    try:
        result = await generate_industry_knowledge_pack_draft(
            db,
            industry_id=request.industry_id,
            industry_name=request.industry_name,
            scenario=request.scenario,
            source_policy=request.source_policy,
            pack_key=request.pack_key,
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材包草稿已生成", data=result)


@router.get("/generation-jobs/{job_key}", response_model=BaseResponse)
async def get_industry_knowledge_generation_job(
    job_key: str,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    job = await industry_knowledge_pack_service.get_generation_job(db, job_key)
    await db.commit()
    if not job:
        raise HTTPException(status_code=404, detail="行业知识素材生成任务不存在")
    return BaseResponse(success=True, message="行业知识素材生成任务", data={"job": job})


@router.get("/packs/{pack_id}", response_model=BaseResponse)
async def get_industry_knowledge_pack(
    pack_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _ = current_user
    pack = await industry_knowledge_pack_service.get_pack(db, pack_id)
    await db.commit()
    if not pack:
        raise HTTPException(status_code=404, detail="行业知识素材包不存在")
    return BaseResponse(success=True, message="行业知识素材包详情", data=pack)


@router.get("/projects/{project_id}/context", response_model=BaseResponse)
async def read_project_industry_knowledge_context(
    project_id: int,
    intent: str | None = Query(None),
    asset_types: list[str] | None = Query(None),
    limit: int = Query(30, ge=1, le=100),
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _ensure_project_member(db, project_id, current_user)
    context = await industry_knowledge_pack_service.read_project_context(
        db,
        project_id=project_id,
        intent=intent,
        asset_types=asset_types,
        limit=limit,
    )
    await db.commit()
    return BaseResponse(success=True, message="项目行业知识上下文", data=context)


@router.get("/projects/{project_id}/usage-summary", response_model=BaseResponse)
async def read_project_industry_knowledge_usage_summary(
    project_id: int,
    limit_per_pack: int = Query(5, ge=1, le=20),
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _ensure_project_member(db, project_id, current_user)
    summary = await industry_knowledge_pack_service.read_project_usage_summary(
        db,
        project_id=project_id,
        limit_per_pack=limit_per_pack,
    )
    await db.commit()
    return BaseResponse(success=True, message="项目行业知识素材使用摘要", data=summary)


@router.get("/projects/{project_id}/packs/{pack_id}/compare", response_model=BaseResponse)
async def compare_project_industry_knowledge_pack(
    project_id: int,
    pack_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _ensure_project_member(db, project_id, current_user)
    try:
        comparison = await industry_knowledge_pack_service.compare_project_with_pack(
            db,
            project_id=project_id,
            pack_id=pack_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材对照结果", data=comparison)


@router.post("/bindings", response_model=BaseResponse)
async def bind_industry_knowledge_pack(
    request: BindIndustryPackRequest,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _ensure_project_permission(db, current_user, request.project_id, "project.edit")
    result = await industry_knowledge_pack_service.bind_pack_to_project(
        db,
        project_id=request.project_id,
        pack_id=request.pack_id,
        user_id=current_user.id,
        reason=request.reason,
        priority=request.priority,
    )
    await db.commit()
    return BaseResponse(success=True, message="已绑定行业知识素材包", data=result)


@router.delete("/bindings", response_model=BaseResponse)
async def unbind_industry_knowledge_pack(
    request: UnbindIndustryPackRequest,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _ensure_project_permission(db, current_user, request.project_id, "project.edit")
    result = await industry_knowledge_pack_service.unbind_pack_from_project(
        db,
        project_id=request.project_id,
        pack_id=request.pack_id,
    )
    await db.commit()
    return BaseResponse(success=True, message="已停用项目行业知识素材包", data=result)


@router.post("/adoptions", response_model=BaseResponse)
async def adopt_industry_knowledge_assets(
    request: AdoptIndustryAssetsRequest,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _ensure_project_permission(db, current_user, request.project_id, "project.edit")
    if not request.asset_ids:
        raise HTTPException(status_code=400, detail="请选择要采纳的行业知识素材")
    result = await industry_knowledge_pack_service.adopt_assets_to_project(
        db,
        project_id=request.project_id,
        asset_ids=request.asset_ids,
        user_id=current_user.id,
        reason=request.reason,
    )
    await db.commit()
    return BaseResponse(success=True, message="已采纳行业知识素材为项目知识素材", data=result)


@router.post("/operations", response_model=BaseResponse)
async def apply_industry_knowledge_operation(
    request: ApplyIndustryKnowledgeOperationRequest,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    data: dict[str, Any]
    if request.op == "bind_pack_to_project":
        if not request.project_id or not request.pack_id:
            raise HTTPException(status_code=400, detail="绑定行业包需要 project_id 和 pack_id")
        await _ensure_project_permission(db, current_user, request.project_id, "project.edit")
        data = await industry_knowledge_pack_service.bind_pack_to_project(
            db,
            project_id=request.project_id,
            pack_id=request.pack_id,
            user_id=current_user.id,
            reason=request.reason,
            priority=request.priority,
        )
    elif request.op == "unbind_pack_from_project":
        if not request.project_id or not request.pack_id:
            raise HTTPException(status_code=400, detail="停用行业包需要 project_id 和 pack_id")
        await _ensure_project_permission(db, current_user, request.project_id, "project.edit")
        data = await industry_knowledge_pack_service.unbind_pack_from_project(
            db,
            project_id=request.project_id,
            pack_id=request.pack_id,
        )
    elif request.op in {"import_assets_to_project_knowledge", "adopt_asset_group_to_project_knowledge"}:
        if not request.project_id or not request.asset_ids:
            raise HTTPException(status_code=400, detail="采纳行业素材需要 project_id 和 asset_ids")
        await _ensure_project_permission(db, current_user, request.project_id, "project.edit")
        data = await industry_knowledge_pack_service.adopt_assets_to_project(
            db,
            project_id=request.project_id,
            asset_ids=request.asset_ids,
            user_id=current_user.id,
            reason=request.reason,
        )
    elif request.op == "compare_project_knowledge_with_pack":
        if not request.project_id or not request.pack_id:
            raise HTTPException(status_code=400, detail="对照行业包需要 project_id 和 pack_id")
        await _ensure_project_member(db, request.project_id, current_user)
        data = await industry_knowledge_pack_service.compare_project_with_pack(
            db,
            project_id=request.project_id,
            pack_id=request.pack_id,
        )
    else:
        raise HTTPException(status_code=400, detail=f"不支持的行业知识操作: {request.op}")
    await db.commit()
    return BaseResponse(success=True, message="行业知识素材操作已完成", data=data)
