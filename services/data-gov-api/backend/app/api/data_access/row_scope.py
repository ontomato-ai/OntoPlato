# -*- coding: utf-8 -*-
"""数据源「行范围」（按条件排除行）接口。

口径（2026-10-31）：前端以「排除」表达，存的是"要排除哪些行"；
读取层（SourceDataReader）编译成"保留谓词"后生效。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.models import User
from app.schemas.source_row_scope import RowScopePreviewRequest, RowScopeSaveRequest
from app.schemas_base import BaseResponse
from services.source_row_scope_service import SourceRowScopeService

from .helpers import verify_project_access

router = APIRouter(prefix="/sources/{datasource_id}/row-scope", tags=["数据源行范围"])


@router.get("")
async def get_row_scope(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    """读取行范围配置 + 每张表列清单与「排除软删除」预设建议。"""
    await verify_project_access(project_id, current_user, db)
    payload = await SourceRowScopeService(db).get_scope(
        project_id=project_id, datasource_id=datasource_id
    )
    return BaseResponse.ok(data=payload)


@router.put("")
async def save_row_scope(
    datasource_id: int,
    body: RowScopeSaveRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    """保存行范围配置（列名必须真实存在；空条件自动置为未启用）。"""
    await verify_project_access(project_id, current_user, db)
    payload = await SourceRowScopeService(db).save_scope(
        project_id=project_id,
        datasource_id=datasource_id,
        payload=body.model_dump(),
        user_id=int(getattr(current_user, "id", 0) or 0) or None,
    )
    return BaseResponse.ok(message="行范围已保存", data=payload)


@router.post("/preview")
async def preview_row_scope(
    datasource_id: int,
    body: RowScopePreviewRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    """影响预览：该表排除前/后各多少行（文件源精确，在线源不执行全表 COUNT）。"""
    await verify_project_access(project_id, current_user, db)
    payload = await SourceRowScopeService(db).preview_impact(
        project_id=project_id,
        datasource_id=datasource_id,
        table_name=body.table_name,
        exclusions=[item.model_dump() for item in body.exclusions],
        match_mode=body.match_mode,
    )
    return BaseResponse.ok(data=payload)
