"""Generic control-plane endpoints for API source providers."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException
from app.models import DataSource, User
from app.schemas_base import BaseResponse
from services.connector_manager import connector_manager
from services.connectors.base import normalize_preview_result, normalize_table_schema
from services.datasource_secrets import split_secret_config
from services.datasource_secret_service import (
    hydrate_datasource_config,
    merge_datasource_secret_values,
)
from services.api_sources.identity import (
    API_SOURCE_TYPE,
    is_api_source_type,
    is_canonical_api_source_type,
    normalize_api_source_identity,
)
from services.api_sources.definitions import prepare_api_datasource_config

from .helpers import verify_project_access


router = APIRouter()


class ApiSourceControlRequest(BaseModel):
    project_id: int
    datasource_id: Optional[int] = None
    connector_type: str = Field(min_length=1)
    config: dict[str, Any] = Field(default_factory=dict)
    resource_id: Optional[str] = None
    limit: int = Field(default=20, ge=1, le=1000)


async def _runtime_config(
    request: ApiSourceControlRequest,
    db: AsyncSession,
) -> dict[str, Any]:
    raw_connector_type = str(request.connector_type or "").strip().lower()
    raw_request_config = dict(request.config or {})
    if request.datasource_id is None:
        # New, unsaved API instances must use the generic connector boundary.
        # Legacy provider names remain valid only as read/control aliases for
        # already-persisted records below.
        if is_api_source_type(raw_connector_type) and not is_canonical_api_source_type(raw_connector_type):
            raise BadRequestException("API 控制面必须使用 http_api，具体系统请作为 Provider 配置")
        requested_type, request_config = normalize_api_source_identity(
            raw_connector_type,
            raw_request_config,
        )
        if requested_type != API_SOURCE_TYPE:
            raise BadRequestException("API 控制面只接受 http_api 连接器")
        try:
            request_config = await prepare_api_datasource_config(
                db,
                project_id=request.project_id,
                config=request_config,
            )
        except (LookupError, ValueError) as exc:
            raise BadRequestException(str(exc)) from exc
        request_public, request_secrets = split_secret_config(
            API_SOURCE_TYPE,
            request_config,
        )
        if request_public.get("secret_ref"):
            raise BadRequestException("创建前测试不能使用持久化 secret_ref，请提交凭据值")
        return request_config
    datasource = await db.scalar(select(DataSource).where(
        DataSource.id == request.datasource_id,
        DataSource.project_id == request.project_id,
    ))
    if datasource is None:
        raise BadRequestException("数据源不存在或不属于当前项目")
    datasource_type, datasource_config = normalize_api_source_identity(
        datasource.type,
        datasource.config or {},
    )
    if datasource_type != API_SOURCE_TYPE:
        raise BadRequestException("数据源不是 API 接口类型")
    datasource_provider = str(datasource_config.get("provider_key") or "").strip().lower()
    requested_provider = str(raw_request_config.get("provider_key") or "").strip().lower()
    if not requested_provider:
        # A partial control request must inherit the persisted Provider.  For
        # legacy connector aliases the alias itself is the provider identity.
        requested_provider = (
            datasource_provider
            if raw_connector_type == API_SOURCE_TYPE
            else str(
                normalize_api_source_identity(raw_connector_type, raw_request_config)[1].get("provider_key")
                or ""
            ).strip().lower()
        )
    requested_type, request_config = normalize_api_source_identity(
        raw_connector_type,
        raw_request_config,
        provider_key=requested_provider or None,
    )
    if requested_type != API_SOURCE_TYPE:
        raise BadRequestException("API 控制面只接受 http_api 连接器")
    request_public, request_secrets = split_secret_config(
        API_SOURCE_TYPE,
        request_config,
    )
    request_provider = str(request_config.get("provider_key") or "").strip().lower()
    if request_provider and datasource_provider and request_provider != datasource_provider:
        raise BadRequestException("接口提供方与已保存数据源不一致")
    if datasource_type != API_SOURCE_TYPE:
        raise BadRequestException("连接器类型与已保存数据源不一致")
    persisted = dict(datasource_config)
    secret_ref = persisted.get("secret_ref")
    if request_public.get("provider_config") is not None:
        persisted["provider_config"] = {
            **dict(persisted.get("provider_config") or {}),
            **dict(request_public.get("provider_config") or {}),
        }
    persisted.update({
        key: value
        for key, value in request_public.items()
        if key not in {"secret_ref", "has_secret", "provider_config"}
    })
    if secret_ref:
        persisted["secret_ref"] = secret_ref
    runtime = await hydrate_datasource_config(
        db,
        project_id=request.project_id,
        connector_key=API_SOURCE_TYPE,
        config=persisted,
        datasource_id=datasource.id,
    )
    # A newly entered write-only value is an ephemeral override for this
    # control-plane call. It is persisted only by the datasource update route.
    return merge_datasource_secret_values(
        API_SOURCE_TYPE,
        runtime,
        request_secrets,
    )


async def _connector(request: ApiSourceControlRequest, db: AsyncSession):
    connector_type, _config = normalize_api_source_identity(
        request.connector_type,
        request.config or {},
    )
    if connector_type != API_SOURCE_TYPE or not connector_manager.get_connector_class(connector_type):
        raise BadRequestException(f"Unsupported datasource type: {request.connector_type}")
    return connector_manager.get_connector(
        API_SOURCE_TYPE,
        await _runtime_config(request, db),
    )


@router.post("/sources/test-connection")
@router.post("/api-sources/test-connection")
async def test_api_source_connection(
    request: ApiSourceControlRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    connector = await _connector(request, db)
    try:
        connected = bool(await connector.connect())
        return BaseResponse.ok(data={"connected": connected, "status": "connected" if connected else "failed"})
    except Exception as exc:
        return BaseResponse.ok(data={"connected": False, "status": "failed", "message": str(exc)})
    finally:
        await connector.close()


@router.post("/api-sources/discover")
async def discover_api_source_resources(
    request: ApiSourceControlRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    connector = await _connector(request, db)
    try:
        resources = await connector.discover_resources()
        return BaseResponse.ok(data={"resources": [{
            "resource_id": item.resource_id,
            "name": item.name,
            "resource_type": item.resource_type,
            "metadata": dict(item.metadata or {}),
        } for item in resources]})
    finally:
        await connector.close()


@router.post("/api-sources/schema")
async def fetch_api_source_schema(
    request: ApiSourceControlRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    if not request.resource_id:
        raise BadRequestException("缺少 resource_id")
    connector = await _connector(request, db)
    try:
        schema = normalize_table_schema(await connector.fetch_schema(request.resource_id))
        return BaseResponse.ok(data=schema.to_record() if schema else None)
    finally:
        await connector.close()


@router.post("/api-sources/preview")
async def preview_api_source(
    request: ApiSourceControlRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    if not request.resource_id:
        raise BadRequestException("缺少 resource_id")
    connector = await _connector(request, db)
    try:
        preview = normalize_preview_result(
            await connector.preview_data(request.resource_id, limit=request.limit),
            limit=request.limit,
        )
        return BaseResponse.ok(data={
            "columns": preview.columns,
            "rows": preview.rows,
            "total_count": preview.total_count,
            "has_more": preview.has_more,
            "pagination_mode": "provider_cursor",
        })
    finally:
        await connector.close()
