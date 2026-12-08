"""Project-scoped CRUD for visual API provider definitions."""
from __future__ import annotations

import copy
from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException, NotFoundException
from app.models import User
from app.models import DataSource
from app.models.api_source_sync import ApiProviderDefinition
from app.schemas_base import BaseResponse
from services.api_sources.definitions import (
    PROTOCOL,
    RUNTIME_KIND,
    definition_payload,
    definition_snapshot,
    generate_provider_key,
    normalize_capabilities,
    normalize_form_schema,
    normalize_provider_key,
    normalize_runtime_spec,
)

from .helpers import verify_project_access


router = APIRouter(prefix="/api-provider-definitions")


class ApiProviderDefinitionRequest(BaseModel):
    project_id: int
    label: str = Field(min_length=1, max_length=200)
    provider_key: Optional[str] = Field(default=None, max_length=100)
    protocol: str = Field(default=PROTOCOL, min_length=1, max_length=50)
    form_schema: dict[str, Any] = Field(default_factory=lambda: {"fields": []})
    runtime_spec: dict[str, Any] = Field(default_factory=dict)
    capabilities: list[str] = Field(default_factory=list)
    secret_values: dict[str, Any] = Field(default_factory=dict)


def _validated_payload(request: ApiProviderDefinitionRequest) -> dict[str, Any]:
    if str(request.protocol or "").strip().lower() != PROTOCOL:
        raise BadRequestException("首期仅支持 REST / JSON 接口协议")
    try:
        form_schema = normalize_form_schema(request.form_schema)
        runtime_spec = normalize_runtime_spec(request.runtime_spec)
        capabilities = normalize_capabilities(request.capabilities, runtime_spec)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    return {
        "label": str(request.label).strip(),
        "protocol": PROTOCOL,
        "runtime_kind": RUNTIME_KIND,
        "form_schema": form_schema,
        "runtime_spec": runtime_spec,
        "capabilities": capabilities,
    }


def _secret_values(request: ApiProviderDefinitionRequest, form_schema: dict[str, Any]) -> dict[str, Any]:
    allowed = {str(field.get("key")) for field in form_schema.get("fields") or [] if field.get("secret")}
    return {
        str(key): value
        for key, value in dict(request.secret_values or {}).items()
        if str(key) in allowed and value not in (None, "")
    }


@router.get("", response_model=BaseResponse)
async def list_api_provider_definitions(
    project_id: int,
    include_disabled: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    query = select(ApiProviderDefinition).where(
        ApiProviderDefinition.project_id == project_id,
    )
    if not include_disabled:
        query = query.where(ApiProviderDefinition.status == "active")
    rows = (await db.execute(query.order_by(
        ApiProviderDefinition.label.asc(),
        ApiProviderDefinition.id.asc(),
    ))).scalars().all()
    return BaseResponse.ok(data={"items": [definition_payload(row) for row in rows]})


@router.post("", response_model=BaseResponse)
async def create_api_provider_definition(
    request: ApiProviderDefinitionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    values = _validated_payload(request)
    secrets = _secret_values(request, values["form_schema"])
    try:
        provider_key = normalize_provider_key(request.provider_key or generate_provider_key())
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    if await db.scalar(select(ApiProviderDefinition.id).where(
        ApiProviderDefinition.project_id == request.project_id,
        ApiProviderDefinition.provider_key == provider_key,
    )):
        raise BadRequestException("当前项目中已存在相同接口提供方标识")
    row = ApiProviderDefinition(
        project_id=request.project_id,
        provider_key=provider_key,
        provider_version="1",
        status="active",
        created_by=current_user.id,
        updated_by=current_user.id,
        **values,
    )
    if secrets:
        from services.datasource_secret_service import DataSourceSecretService
        row.credential_ref = await DataSourceSecretService(db).store(
            project_id=request.project_id,
            connector_key="http_api",
            values=secrets,
            created_by=current_user.id,
        )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return BaseResponse.created(message="接口提供方已保存", data=definition_payload(row))


@router.put("/{definition_id}", response_model=BaseResponse)
async def update_api_provider_definition(
    definition_id: int,
    request: ApiProviderDefinitionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    row = await db.scalar(select(ApiProviderDefinition).where(
        ApiProviderDefinition.id == definition_id,
        ApiProviderDefinition.project_id == request.project_id,
    ).with_for_update())
    if row is None:
        raise NotFoundException("ApiProviderDefinition", definition_id)
    try:
        supplied_key = normalize_provider_key(request.provider_key or row.provider_key)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    if supplied_key != str(row.provider_key):
        raise BadRequestException("接口提供方标识创建后不能修改")
    values = _validated_payload(request)
    secrets = _secret_values(request, values["form_schema"])
    # 前端表单不展示 view_resolution；编辑其它字段时保留已经在使用的
    # 自动视图解析配置，避免一次普通保存就把默认视图解析能力丢掉。
    if "view_resolution" not in values["runtime_spec"]:
        existing_resolution = (row.runtime_spec or {}).get("view_resolution")
        if existing_resolution:
            values["runtime_spec"]["view_resolution"] = copy.deepcopy(existing_resolution)
    for key, value in values.items():
        setattr(row, key, value)
    try:
        row.provider_version = str(int(row.provider_version or "0") + 1)
    except ValueError:
        row.provider_version = "1"
    row.status = "active"
    row.updated_by = current_user.id
    if secrets:
        from services.datasource_secret_service import DataSourceSecretService
        row.credential_ref = await DataSourceSecretService(db).store(
            project_id=request.project_id,
            connector_key="http_api",
            values=secrets,
            existing_ref=row.credential_ref,
            created_by=current_user.id,
        )
    # 提供方定义更新后，把新快照同步到引用它的数据源，避免数据源继续使用
    # 过期快照（例如新增 schema 字段中文名映射后，结构识别仍走旧行级推断）。
    # provider_config（数据源专属凭据）保持不变，只刷新只读的 provider 定义快照。
    refreshed_snapshot = definition_snapshot(row)
    referencing_datasources = (
        await db.execute(
            select(DataSource).where(
                DataSource.project_id == request.project_id,
                DataSource.type == "http_api",
            )
        )
    ).scalars().all()
    for datasource in referencing_datasources:
        config = dict(datasource.config or {})
        if int(config.get("provider_definition_id") or 0) != int(row.id):
            continue
        config["provider_version"] = str(row.provider_version)
        config["provider_definition_snapshot"] = refreshed_snapshot
        datasource.config = config
    await db.commit()
    await db.refresh(row)
    return BaseResponse.ok(message="接口提供方已更新", data=definition_payload(row))


@router.delete("/{definition_id}", response_model=BaseResponse)
async def disable_api_provider_definition(
    definition_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    row = await db.scalar(select(ApiProviderDefinition).where(
        ApiProviderDefinition.id == definition_id,
        ApiProviderDefinition.project_id == project_id,
    ).with_for_update())
    if row is None:
        raise NotFoundException("ApiProviderDefinition", definition_id)
    row.status = "disabled"
    row.updated_by = current_user.id
    await db.commit()
    return BaseResponse.ok(message="接口提供方已停用", data={"id": definition_id})


__all__ = ["router"]
