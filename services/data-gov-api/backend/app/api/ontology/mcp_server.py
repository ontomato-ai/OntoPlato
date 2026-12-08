"""Authenticated MCP projection of one published ontology release."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.middleware.api_platform import verify_api_key
from app.models.api_platform import APIClient, APIKey
from app.exceptions import BadRequestException
from services.ontology_external_service_service import (
    ACTION_CONFIRM_SCOPE,
    SERVICE_INVOKE_SCOPE,
    SERVICE_READ_SCOPE,
    project_external_registry_package,
)
from services.ontology_manager_service import ManagerServiceError
from services.ontology_mcp_server import OntologyMcpServer
from services.ontology_service_catalog import OntologyServiceCatalogService
from services.ontology_service_catalog import project_external_service_catalog

from ._common import _get_ontology_or_404
from .service_catalog import OntologyServiceInvokeRequest, _invoke_ontology_service


router = APIRouter()


def _rpc_error(request_id: Any, code: int, message: str) -> JSONResponse:
    return JSONResponse({
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": int(code), "message": str(message)},
    })


@router.post("/{ontology_id}/services/versions/{ontology_version_id}/mcp")
async def ontology_mcp_endpoint(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int,
    payload: dict[str, Any],
    environment_key: str = Query(default="default", min_length=1, max_length=100),
    client_and_key: tuple[APIClient, APIKey] = Depends(verify_api_key),
    db: AsyncSession = Depends(get_db),
):
    """Serve MCP Resources and Tools from the same version-bound service gate."""

    request_id = payload.get("id") if isinstance(payload, dict) else None
    if not isinstance(payload, dict):
        return _rpc_error(request_id, -32600, "MCP 请求必须是 JSON 对象")
    client, api_key = client_and_key
    if client.project_id is None or int(client.project_id) != int(project_id):
        return _rpc_error(request_id, -32001, "API Client 未绑定当前项目")

    method = str(payload.get("method") or "")
    scopes = {str(item).strip() for item in (api_key.scopes or []) if str(item).strip()}
    if method in {"tools/list", "resources/list", "resources/read"} and not (
        SERVICE_READ_SCOPE in scopes
        or "ontology.registry.read" in scopes
    ):
        return _rpc_error(request_id, -32003, "API Key 缺少本体服务读取 Scope")
    if method == "tools/call" and SERVICE_INVOKE_SCOPE not in scopes:
        return _rpc_error(request_id, -32003, "API Key 缺少 ontology.services.invoke Scope")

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
        catalog = await service.load_catalog(
            project_id=project_id,
            ontology=ontology,
            ontology_version_id=ontology_version_id,
        )
    except ManagerServiceError as exc:
        return _rpc_error(request_id, -32004, str(exc))

    package = project_external_registry_package(package, binding=binding)

    async def invoke(values: dict[str, Any]):
        kind = str(values.get("capability_kind") or "").strip().lower()
        confirmed = bool(values.get("confirmed") is True)
        if kind == "action" and confirmed and ACTION_CONFIRM_SCOPE not in scopes:
            return {
                "status": "failed",
                "success": False,
                "error": {"code": "action_confirmation_scope_missing", "message": "API Key 缺少 Action 确认 Scope"},
            }
        request = OntologyServiceInvokeRequest(
            environment_key=environment_key,
            inputs=dict(values.get("inputs") or {}),
            entity_key=values.get("entity_key"),
            confirmed=confirmed,
            idempotency_key=values.get("idempotency_key"),
            execution_id=values.get("execution_id"),
        )
        response = await _invoke_ontology_service(
            capability_kind=kind,
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=ontology_version_id,
            capability_key=str(values.get("capability_key") or ""),
            request=request,
            client_and_key=client_and_key,
            db=db,
        )
        return response.data

    external_catalog = project_external_service_catalog(
        catalog,
        consumer_key=str(client.tenant_id),
        environment_key=environment_key,
    )
    server = OntologyMcpServer(
        package=package,
        catalog=external_catalog,
        invoke=invoke,
        consumer_key=str(client.tenant_id),
        environment_key=environment_key,
        granted_scopes=sorted(scopes),
    )
    try:
        result = await server.dispatch_async(payload)
    except (BadRequestException, ManagerServiceError, ValueError) as exc:
        return _rpc_error(request_id, -32005, str(exc))
    except Exception:
        # Do not leak provider, credential, or stack details through MCP.
        return _rpc_error(request_id, -32006, "本体服务执行失败，请查看调用审计")
    return JSONResponse(result)


__all__ = ["ontology_mcp_endpoint", "router"]
