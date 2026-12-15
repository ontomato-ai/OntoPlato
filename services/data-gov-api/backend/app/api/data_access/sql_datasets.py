"""数据接入 - 只读 SQL 数据集路由（P1-a 第一块，2026-10-10）。

把一条受控 SELECT 物化成项目内的可建模来源：源库不给建视图权限、跨库 join、
按时间/地域分片的同构表 UNION、需要先 DISTINCT 再建对象——这些形态过去只能回源库改结构。

口径与安全边界见 `services/sql_dataset_service.py`：只允许单条 SELECT/WITH、
禁注释与一切写操作/DDL、行数上限由服务强制。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, NotFoundException
from app.models import DataSource, TableSchema, User
from app.schemas_base import BaseResponse
from services.joint_preparation_commands import EvidenceRequest, PreparationRequest, inspect_evidence, read_job, retry_job, start_job
from services.joint_evidence_read import JointReadError
from services.sql_dataset_service import (
    DATASET_HOST_CONFIG_KEY,
    DATASET_SOURCE_KIND,
    DOCUMENT_DATASET_SOURCE_KIND,
    SqlDatasetError,
    upsert_sql_dataset,
)

# 本端点管理**所有**由数据集机制产出的来源：只读 SQL 数据集 + 文档分块数据集
# （目标 ⑧"文档对象物化"）。以前只认 sql_dataset，加文档数据集时必须同步放宽，
# 否则新建的数据集会"建得出来但列表里看不到、也删不掉"。
_DATASET_SOURCE_KINDS = {DATASET_SOURCE_KIND, DOCUMENT_DATASET_SOURCE_KIND}

router = APIRouter(prefix="/sql-datasets", tags=["数据接入-只读SQL数据集"])


class SqlDatasetUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80, description="数据集名称（同名即刷新）")
    sql: str | None = Field(default=None, min_length=1, description="单条只读 SELECT/WITH 查询")
    instance_derivation: dict | None = None
    preview: bool = False
    expected_result: str | None = None
    issue_offset: int = Field(default=0, ge=0)
    source_datasource_id: int = Field(..., description="在哪个数据源上执行这条查询")
    key_fields: list[str] = Field(default_factory=list, description="稳定业务键列（可空；空则用物理行号）")
    row_limit: Optional[int] = Field(default=None, description="行数上限（服务上限 200000）")


async def _ensure_project_access(project_id: int, current_user: User, db: AsyncSession) -> None:
    # 与既有 data-access 路由同口径：项目作用域权限校验
    from app.api.data_access.helpers import verify_project_access  # noqa: PLC0415

    await verify_project_access(project_id, current_user, db)


@router.post('/joint-preparations/inspect', response_model=BaseResponse)
async def inspect_joint_preparation(
    request: EvidenceRequest, project_id: int = Query(..., gt=0), current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db), _: None = Depends(require_permission("datasource.manage")),
):
    await _ensure_project_access(project_id, current_user, db)
    try:
        return BaseResponse.ok(data=await inspect_evidence(db, project_id, request))
    except JointReadError as exc:
        raise BadRequestException(exc.detail) from exc
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc


@router.post('/joint-preparations', response_model=BaseResponse, status_code=202)
async def start_joint_preparation(
    request: PreparationRequest, project_id: int = Query(..., gt=0), current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db), _: None = Depends(require_permission("datasource.manage")),
):
    await _ensure_project_access(project_id, current_user, db)
    try:
        result = await start_job(db, project_id, current_user.id, request)
    except JointReadError as exc:
        raise BadRequestException(exc.detail) from exc
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(data=result)


@router.get('/joint-preparations/{run_id}', response_model=BaseResponse)
async def get_joint_preparation(
    run_id: int, project_id: int = Query(..., gt=0), offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission("datasource.manage")),
):
    await _ensure_project_access(project_id, current_user, db)
    try:
        return BaseResponse.ok(data=await read_job(db, project_id, run_id, offset, limit))
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc


@router.post('/joint-preparations/{run_id}/retry', response_model=BaseResponse, status_code=202)
async def retry_joint_preparation(
    run_id: int, project_id: int = Query(..., gt=0), current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db), _: None = Depends(require_permission("datasource.manage")),
):
    await _ensure_project_access(project_id, current_user, db)
    try:
        result = await retry_job(db, project_id, run_id)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(data=result)


@router.post("", response_model=BaseResponse)
async def upsert_sql_dataset_endpoint(
    project_id: int = Query(..., description="项目 ID"),
    request: SqlDatasetUpsertRequest = ...,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission("datasource.manage")),
):
    """创建或刷新一个只读 SQL 数据集（同名刷新 = 整表替换 + 新数据修订）。"""

    await _ensure_project_access(project_id, current_user, db)
    if request.instance_derivation is not None:
        from services.derived_instance_dataset import upsert_instance_dataset

        try:
            result = await upsert_instance_dataset(
                db, project_id=project_id, source_datasource_id=request.source_datasource_id,
                name=request.name, plan=request.instance_derivation, key_fields=request.key_fields,
                actor_id=current_user.id, preview=request.preview, expected_result=request.expected_result, issue_offset=request.issue_offset,
            )
        except ValueError as exc:
            raise BadRequestException(str(exc)) from exc
        if not request.preview:
            await db.commit()
        return BaseResponse.ok(data=result)
    if not request.sql or request.preview:
        raise BadRequestException("请提供只读 SQL 查询，或提交实例数据集定义")
    try:
        result = await upsert_sql_dataset(
            db,
            project_id=int(project_id),
            source_datasource_id=int(request.source_datasource_id),
            name=request.name,
            sql=request.sql,
            key_fields=request.key_fields,
            row_limit=request.row_limit,
            actor_id=int(getattr(current_user, "id", 0) or 0) or None,
        )
    except SqlDatasetError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(message=f"SQL 数据集已就绪：{result['row_count']} 行", data=result)


class JointRefreshRequest(BaseModel):
    preview: bool = True
    expected_result: str | None = None
    issue_offset: int = Field(default=0, ge=0)


@router.get('/{datasource_id}/instance-versions/{table_name}/dependencies', response_model=BaseResponse)
async def extraction_dependencies_endpoint(
    datasource_id: int, table_name: str, project_id: int = Query(..., gt=0), verify_inputs: bool = False,
    offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission('datasource.manage')),
):
    from services.joint_version_status import inspect_extraction_dependencies

    await _ensure_project_access(project_id, current_user, db)
    try:
        return BaseResponse.ok(data=await inspect_extraction_dependencies(
            db, project_id=project_id, datasource_id=datasource_id, table_name=table_name,
            verify_inputs=verify_inputs, offset=offset, limit=limit,
        ))
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc


@router.post('/{datasource_id}/instance-versions/{table_name}/refresh', response_model=BaseResponse)
async def refresh_instance_version_endpoint(
    datasource_id: int, table_name: str, request: JointRefreshRequest, project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission('datasource.manage')),
):
    from services.derived_instance_dataset import refresh_joint_version

    await _ensure_project_access(project_id, current_user, db)
    try:
        result = await refresh_joint_version(
            db, project_id=project_id, datasource_id=datasource_id, table_name=table_name, actor_id=current_user.id,
            preview=request.preview, expected_result=request.expected_result, issue_offset=request.issue_offset,
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    if not request.preview:
        await db.commit()
    return BaseResponse.ok(data=result)


@router.get('/extraction-versions', response_model=BaseResponse)
async def extraction_versions_endpoint(
    project_id: int = Query(..., gt=0),
    datasource_id: int = Query(..., gt=0),
    table_name: str = Query(..., min_length=1, max_length=500),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission('datasource.manage')),
):
    from services.derived_instance_dataset import list_extraction_versions

    await _ensure_project_access(project_id, current_user, db)
    versions = await list_extraction_versions(
        db, project_id=project_id, datasource_id=datasource_id, table=table_name,
    )
    return BaseResponse.ok(data=versions)


@router.get("", response_model=BaseResponse)
async def list_sql_datasets_endpoint(
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission("datasource.manage")),
):
    """列出当前项目的 SQL 数据集（从托管源的 schema 行反读，不额外存一份定义）。"""

    await _ensure_project_access(project_id, current_user, db)
    hosts = (
        await db.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.type == "staging",
            )
        )
    ).scalars().all()
    host_ids = [
        int(item.id)
        for item in hosts
        if isinstance(item.config, dict) and item.config.get(DATASET_HOST_CONFIG_KEY)
    ]
    if not host_ids:
        return BaseResponse.ok(data={"total": 0, "items": []})
    schemas = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id.in_(host_ids))
            .order_by(TableSchema.id.asc())
        )
    ).scalars().all()
    items: list[dict[str, Any]] = []
    for schema in schemas:
        meta = schema.semantic_metadata if isinstance(schema.semantic_metadata, dict) else {}
        if meta.get("source_object_kind") not in _DATASET_SOURCE_KINDS:
            continue
        dataset = meta.get("dataset") if isinstance(meta.get("dataset"), dict) else {}
        items.append(
            {
                "datasource_id": int(schema.data_source_id),
                "table_name": schema.table_name,
                "name": dataset.get("name") or schema.table_comment or schema.table_name,
                "sql": dataset.get("sql"),
                "source_datasource_id": dataset.get("source_datasource_id"),
                "source_datasource_name": dataset.get("source_datasource_name"),
                "key_fields": dataset.get("key_fields") or [],
                "row_count": int(schema.row_count or 0),
                "columns": [
                    str(column.get("name") or column.get("field_name") or "")
                    for column in (schema.columns or [])
                    if isinstance(column, dict)
                ],
            }
        )
    return BaseResponse.ok(data={"total": len(items), "items": items})


@router.delete("/{table_name}", response_model=BaseResponse)
async def delete_sql_dataset_endpoint(
    table_name: str,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission("datasource.manage")),
):
    """删除一个 SQL 数据集（连同它的行与 schema 行；数据集定义就在 schema 行里）。"""

    await _ensure_project_access(project_id, current_user, db)
    hosts = (
        await db.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.type == "staging",
            )
        )
    ).scalars().all()
    host_ids = [
        int(item.id)
        for item in hosts
        if isinstance(item.config, dict) and item.config.get(DATASET_HOST_CONFIG_KEY)
    ]
    if not host_ids:
        raise NotFoundException("当前项目还没有 SQL 数据集")
    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id.in_(host_ids),
                TableSchema.table_name == str(table_name).strip(),
            )
        )
    ).scalars().first()
    if schema is None:
        raise NotFoundException(f"SQL 数据集不存在：{table_name}")
    meta = schema.semantic_metadata if isinstance(schema.semantic_metadata, dict) else {}
    if meta.get("source_object_kind") not in _DATASET_SOURCE_KINDS:
        raise BadRequestException(f"{table_name} 不是数据集（只能删本接口创建的）")

    from services.sql_dataset_service import delete_dataset  # noqa: PLC0415

    try:
        removed = await delete_dataset(
            db,
            project_id=int(project_id),
            table_name=str(schema.table_name),
            actor_id=getattr(current_user, "id", None),
        )
    except SqlDatasetError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(
        message=f"数据集已删除：{table_name}",
        data={
            "table_name": removed["table_name"],
            "deleted_rows": removed["deleted_rows"],
            # 删除口径：依赖它的字段映射被标失效（不再当活跃事实，也不再阻断发布候选）
            "suppressed_mappings": removed["suppressed_mappings"],
        },
    )


__all__ = ["router"]
