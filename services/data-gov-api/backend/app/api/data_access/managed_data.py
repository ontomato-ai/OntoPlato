"""Project-scoped CRUD for PostgreSQL-backed managed file data."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, ConflictException
from app.models import User
from app.schemas.managed_data import (
    ManagedBatchEditRequest,
    ManagedBatchRollbackRequest,
    ManagedRowCreateRequest,
    ManagedRowDeleteRequest,
    ManagedRowPatchRequest,
    ManagedRowRevisionRepairRequest,
    ReimportApplyRequest,
    ReimportPreviewRequest,
)
from app.schemas_base import BaseResponse
from services.managed_file_data_service import ManagedDataConflict, ManagedFileDataService
from services.managed_row_revision_repair import ManagedRowRevisionRepairService

from .helpers import verify_project_access


router = APIRouter(
    prefix="/sources/{datasource_id}/managed-tables",
    tags=["托管文件数据"],
)


def _conflict(exc: ManagedDataConflict) -> ConflictException:
    return ConflictException({
        "code": "managed_data_revision_conflict",
        "message": str(exc),
        "current": exc.current,
    })


@router.get("/{table_name}/rows")
async def list_managed_rows(
    datasource_id: int,
    table_name: str,
    project_id: int = Query(..., gt=0),
    after_row_key: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=1000),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """托管数据行分页读取。

    2026-10-14 用户要求：**不再做行级"有问题"判定**（预览/托管数据里的「状态」列与问题筛选已删除）——
    该判定对抽取类数据源几乎每行都报"有问题"，没有实际指导意义。底层字段校验仍用于文件准入与写入校验，
    只是不再从这里返回。`issue_filter`/`include_issues` 两个查询参数一并移除（前端已不再传）。
    """
    await verify_project_access(project_id, current_user, db)
    payload = await ManagedFileDataService(db).list_rows(
        project_id=project_id,
        datasource_id=datasource_id,
        table_name=table_name,
        after_row_key=after_row_key,
        limit=limit,
        page=page,
        page_size=page_size,
    )
    return BaseResponse.ok(data=payload)


@router.post("/{table_name}/rows")
async def create_managed_row(
    datasource_id: int,
    table_name: str,
    request: ManagedRowCreateRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedFileDataService(db).create_row(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            values=request.values,
            expected_data_revision=request.expected_data_revision,
            idempotency_key=request.idempotency_key,
            actor_id=current_user.id,
        )
    except ManagedDataConflict as exc:
        raise _conflict(exc) from exc
    except (ValueError, BadRequestException) as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.created(message="托管数据行已新增", data=payload)


@router.patch("/{table_name}/rows/{row_key}")
async def update_managed_row(
    datasource_id: int,
    table_name: str,
    row_key: str,
    request: ManagedRowPatchRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedFileDataService(db).update_row(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            row_key=row_key,
            expected_row_version=request.expected_row_version,
            patch=request.patch,
            idempotency_key=request.idempotency_key,
            actor_id=current_user.id,
        )
    except ManagedDataConflict as exc:
        raise _conflict(exc) from exc
    except (ValueError, BadRequestException) as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="托管数据行已更新", data=payload)


@router.delete("/{table_name}/rows/{row_key}")
async def delete_managed_row(
    datasource_id: int,
    table_name: str,
    row_key: str,
    request: ManagedRowDeleteRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedFileDataService(db).delete_row(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            row_key=row_key,
            expected_row_version=request.expected_row_version,
            idempotency_key=request.idempotency_key,
            actor_id=current_user.id,
        )
    except ManagedDataConflict as exc:
        raise _conflict(exc) from exc
    return BaseResponse.ok(message="托管数据行已标记删除", data=payload)


@router.post("/{table_name}/rows:batch")
async def apply_managed_batch(
    datasource_id: int,
    table_name: str,
    request: ManagedBatchEditRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedFileDataService(db).apply_batch(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            operations=[operation.model_dump(exclude_none=True) for operation in request.operations],
            expected_data_revision=request.expected_data_revision,
            idempotency_key=request.idempotency_key,
            actor_id=current_user.id,
        )
    except ManagedDataConflict as exc:
        raise _conflict(exc) from exc
    except (ValueError, BadRequestException) as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.accepted(message="托管数据批次已提交", data=payload)


@router.post("/{table_name}/batches/{batch_id}/rollback")
async def rollback_managed_batch(
    datasource_id: int,
    table_name: str,
    batch_id: str,
    request: ManagedBatchRollbackRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedFileDataService(db).rollback_batch(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            batch_id=batch_id,
            expected_data_revision=request.expected_data_revision,
            idempotency_key=request.idempotency_key,
            actor_id=current_user.id,
        )
    except ManagedDataConflict as exc:
        raise _conflict(exc) from exc
    except (ValueError, BadRequestException) as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.accepted(message="托管数据批次已回滚", data=payload)


@router.post("/{table_name}/reimport/preview")
async def preview_managed_reimport(
    datasource_id: int,
    table_name: str,
    request: ReimportPreviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    payload = await ManagedFileDataService(db).preview_reimport(
        project_id=request.project_id,
        datasource_id=datasource_id,
        table_name=table_name,
        raw_revision_id=request.raw_revision_id,
        source_rows=request.source_rows,
    )
    return BaseResponse.ok(data=payload)


@router.post("/{table_name}/reimport/apply")
async def apply_managed_reimport(
    datasource_id: int,
    table_name: str,
    request: ReimportApplyRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedFileDataService(db).apply_reimport(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            raw_revision_id=request.raw_revision_id,
            source_rows=request.source_rows,
            preview_id=request.preview_id,
            conflict_choices=request.conflict_choices,
            expected_data_revision=request.expected_data_revision,
            idempotency_key=request.idempotency_key,
            actor_id=current_user.id,
        )
    except ManagedDataConflict as exc:
        raise _conflict(exc) from exc
    except (ValueError, BadRequestException) as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.accepted(message="文件重导入对账批次已提交", data=payload)


@router.post("/{table_name}/revision-repair/preview")
async def preview_managed_row_revision_repair(
    datasource_id: int,
    table_name: str,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedRowRevisionRepairService(db).preview(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(data=payload)


@router.post("/{table_name}/revision-repair/apply")
async def apply_managed_row_revision_repair(
    datasource_id: int,
    table_name: str,
    request: ManagedRowRevisionRepairRequest,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        payload = await ManagedRowRevisionRepairService(db).apply(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            expected_preview_fingerprint=request.expected_preview_fingerprint,
            idempotency_key=request.idempotency_key,
            reason=request.reason,
            actor_id=current_user.id,
        )
    except ManagedDataConflict as exc:
        raise _conflict(exc) from exc
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="托管数据行修订已补登记", data=payload)


__all__ = ["router"]
