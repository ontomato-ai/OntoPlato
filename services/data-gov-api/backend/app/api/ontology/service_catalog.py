"""Published ontology service catalog and version-bound consumer routes."""

from __future__ import annotations

import inspect
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException
from app.models import User
from app.models.api_platform import APIClient, APIKey
from app.middleware.api_platform import require_scope
from app.schemas_base import BaseResponse
from services.ontology_capability_executor import adapter_execute_ontology_capability
from services.ontology_manager_service import ManagerServiceError
from services.ontology_service_catalog import (
    OntologyServiceCatalogService,
    project_external_service_catalog,
)
from services.ontology_external_service_service import (
    REGISTRY_READ_SCOPE,
    project_external_registry_package,
)

from ._common import _get_ontology_or_404, verify_project_access


router = APIRouter()


class OntologyServiceInvokeRequest(BaseModel):
    """One authenticated application invocation pinned by the URL release."""

    environment_key: str = Field(default="default", min_length=1, max_length=100)
    inputs: dict[str, Any] = Field(default_factory=dict)
    entity_key: str | None = Field(default=None, max_length=200)
    confirmed: bool = False
    idempotency_key: str | None = Field(default=None, max_length=256)
    execution_id: str | None = Field(default=None, max_length=160)


async def _commit(db: Any) -> None:
    operation = getattr(db, "commit", None)
    if callable(operation):
        result = operation()
        if inspect.isawaitable(result):
            await result


async def _rollback(db: Any) -> None:
    operation = getattr(db, "rollback", None)
    if callable(operation):
        result = operation()
        if inspect.isawaitable(result):
            await result


async def _invoke_capability_with_independent_audit(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
) -> dict[str, Any]:
    async with AsyncSessionLocal() as audit_db:
        try:
            result = await adapter_execute_ontology_capability(db, audit_db=audit_db, payload=payload)
            await _commit(audit_db)
        except Exception:
            await _rollback(audit_db)
            raise
    return result


async def _service_context(
    *,
    db: AsyncSession,
    project_id: int,
    ontology_id: int,
    current_user: User,
):
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    return ontology, OntologyServiceCatalogService(db)


@router.get(
    "/{ontology_id}/services/catalog",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def get_ontology_service_catalog(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int = Query(gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the callable service view for one explicit published release."""

    ontology, service = await _service_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        current_user=current_user,
    )
    try:
        catalog = await service.load_catalog(
            project_id=project_id,
            ontology=ontology,
            ontology_version_id=ontology_version_id,
        )
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="本体服务目录已查询", data=catalog)


@router.get(
    "/{ontology_id}/services/versions/{ontology_version_id}/catalog",
    response_model=BaseResponse,
)
async def get_external_ontology_service_catalog(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int,
    environment_key: str = Query(default="default", min_length=1, max_length=100),
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope("ontology.services.read")),
    db: AsyncSession = Depends(get_db),
):
    """Return the same catalog through the application API-key boundary."""

    client, _api_key = client_and_key
    if client.project_id is None or int(client.project_id) != int(project_id):
        raise BadRequestException("API Client 未绑定当前项目，不能读取本体服务")
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    service = OntologyServiceCatalogService(db)
    try:
        await service.require_active_consumer_binding(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=ontology_version_id,
            consumer_key=str(client.tenant_id),
            environment_key=environment_key,
        )
        catalog = await service.load_catalog(
            project_id=project_id,
            ontology=ontology,
            ontology_version_id=ontology_version_id,
        )
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc
    external_catalog = project_external_service_catalog(
        catalog,
        consumer_key=str(client.tenant_id),
        environment_key=environment_key,
    )
    return BaseResponse.ok(message="本体服务目录已查询", data=external_catalog)


@router.get(
    "/{ontology_id}/services/versions/{ontology_version_id}/package",
    response_model=BaseResponse,
)
async def get_external_ontology_registry_package(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int,
    environment_key: str = Query(default="default", min_length=1, max_length=100),
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope(REGISTRY_READ_SCOPE)),
    db: AsyncSession = Depends(get_db),
):
    """Return one consumer-bound, immutable published ontology package."""

    client, _api_key = client_and_key
    if client.project_id is None or int(client.project_id) != int(project_id):
        raise BadRequestException("API Client 未绑定当前项目，不能读取本体版本包")
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    service = OntologyServiceCatalogService(db)
    try:
        binding = await service.require_active_consumer_binding(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=ontology_version_id,
            consumer_key=str(client.tenant_id),
            environment_key=environment_key,
        )
        package = await service.load_registry_package(
            project_id=project_id,
            ontology=ontology,
            ontology_version_id=ontology_version_id,
        )
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(
        message="已发布本体版本包已查询",
        data=project_external_registry_package(package, binding=binding),
    )


async def _invoke_ontology_service(
    *,
    capability_kind: Literal["action", "function"],
    project_id: int,
    ontology_id: int,
    ontology_version_id: int,
    capability_key: str,
    request: OntologyServiceInvokeRequest,
    client_and_key: tuple[APIClient, APIKey],
    db: AsyncSession,
):
    client, api_key = client_and_key
    if client.project_id is None or int(client.project_id) != int(project_id):
        raise BadRequestException("API Client 未绑定当前项目，不能调用本体服务")
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    service = OntologyServiceCatalogService(db)
    consumer_key = str(client.tenant_id or "").strip()
    if capability_kind == "action" and not str(request.idempotency_key or "").strip():
        raise BadRequestException("Action 对外服务调用必须提供 idempotency_key")
    key_scopes = {str(item).strip() for item in (api_key.scopes or []) if str(item).strip()}
    if capability_kind == "action" and request.confirmed and "ontology.services.action.confirm" not in key_scopes:
        raise HTTPException(
            status_code=403,
            detail="API Key 缺少 ontology.services.action.confirm Scope，不能确认执行 Action",
        )
    try:
        gated = await service.require_callable_service(
            project_id=project_id,
            ontology=ontology,
            ontology_version_id=ontology_version_id,
            consumer_key=consumer_key,
            environment_key=request.environment_key,
            capability_kind=capability_kind,
            capability_key=capability_key,
        )
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc

    catalog_service = gated["service"]
    payload = {
        "project_id": int(project_id),
        "ontology_id": int(ontology_id),
        "ontology_version_id": int(ontology_version_id),
        "capability_kind": capability_kind,
        "capability_key": str(capability_key),
        "inputs": dict(request.inputs or {}),
        "entity_key": request.entity_key or catalog_service.get("entity_key") or None,
        "confirmed": bool(request.confirmed),
        "idempotency_key": request.idempotency_key,
        "execution_id": request.execution_id,
        "source_consumer_key": consumer_key,
        "_granted_permission_codes": [str(item) for item in (api_key.scopes or [])],
        "_expected_capability_contract_digest": catalog_service["runtime_contract_digest"],
    }
    try:
        result = await _invoke_capability_with_independent_audit(db, payload=payload)
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.ok(message="本体服务调用已处理", data=result)


@router.post(
    "/{ontology_id}/services/versions/{ontology_version_id}/actions/{capability_key}:invoke",
    response_model=BaseResponse,
)
async def invoke_ontology_action_service(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int,
    capability_key: str,
    request: OntologyServiceInvokeRequest,
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope("ontology.services.invoke")),
    db: AsyncSession = Depends(get_db),
):
    return await _invoke_ontology_service(
        capability_kind="action",
        project_id=project_id,
        ontology_id=ontology_id,
        ontology_version_id=ontology_version_id,
        capability_key=capability_key,
        request=request,
        client_and_key=client_and_key,
        db=db,
    )


@router.post(
    "/{ontology_id}/services/versions/{ontology_version_id}/functions/{capability_key}:run",
    response_model=BaseResponse,
)
async def invoke_ontology_function_service(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int,
    capability_key: str,
    request: OntologyServiceInvokeRequest,
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope("ontology.services.invoke")),
    db: AsyncSession = Depends(get_db),
):
    return await _invoke_ontology_service(
        capability_kind="function",
        project_id=project_id,
        ontology_id=ontology_id,
        ontology_version_id=ontology_version_id,
        capability_key=capability_key,
        request=request,
        client_and_key=client_and_key,
        db=db,
    )


__all__ = [
    "OntologyServiceInvokeRequest",
    "get_ontology_service_catalog",
    "get_external_ontology_service_catalog",
    "get_external_ontology_registry_package",
    "invoke_ontology_action_service",
    "invoke_ontology_function_service",
    "router",
]
