"""Ontology manager control-plane API.

The manager is a consumer/governance surface over the structured ontology
fact source.  It does not create a second ontology model and it never lets an
application resolve an implicit ``latest`` release.
"""

from __future__ import annotations

import inspect
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, ConflictException
from app.models import User
from app.schemas_base import BaseResponse
from services.ontology_capability_executor import adapter_execute_ontology_capability
from services.ontology_manager_service import (
    ManagerServiceError,
    OntologyManagerService,
    ensure_release_contains_capability,
)
from services.ontology_consumer_client_service import OntologyConsumerClientService

from ._common import _get_ontology_or_404, verify_project_access


router = APIRouter()


class ApplicationBindingRequest(BaseModel):
    """One application/environment consumer of a published ontology release."""

    consumer_key: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    ontology_version_id: int | str | None = None
    mapping_bundle_id: int | None = Field(default=None, gt=0)
    consumer_type: str = Field(default="application", max_length=64)
    environment_key: str = Field(default="default", min_length=1, max_length=100)
    status: Literal["active", "paused", "retired"] = "active"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class BindingStatusRequest(BaseModel):
    status: Literal["active", "paused", "retired"]


class ConsumerServiceKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    scopes: list[str] = Field(min_length=1)
    allowed_ips: list[str] | None = None


class AppBlueprintCreateRequest(BaseModel):
    blueprint_key: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    ontology_version_id: int | str | None = None
    definition: dict[str, Any] = Field(default_factory=dict)
    description: str = Field(default="", max_length=10000)
    change_summary: str = Field(default="", max_length=10000)


class AppBlueprintVersionCreateRequest(BaseModel):
    ontology_version_id: int | str | None = None
    definition: dict[str, Any] = Field(default_factory=dict)
    change_summary: str = Field(default="", max_length=10000)


class ActionViewInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: dict[str, Any] = Field(default_factory=dict)
    confirmed: bool = False
    idempotency_key: str = Field(min_length=1, max_length=256)


class CapabilityInvokeRequest(BaseModel):
    """A version-bound Action/Function invocation without provider secrets."""

    ontology_version_id: int | str | None = None
    capability_kind: Literal["action", "function"]
    capability_key: str = Field(min_length=1, max_length=200)
    inputs: dict[str, Any] = Field(default_factory=dict)
    entity_key: str | None = Field(default=None, max_length=200)
    confirmed: bool = False
    idempotency_key: str | None = Field(default=None, max_length=256)
    source_consumer_key: str | None = Field(default=None, max_length=200)
    conversation_id: str | None = Field(default=None, max_length=100)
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
    """Persist the invocation observation before finalizing the main request.

    A provider failure is a governed outcome, not a reason to lose the audit
    record.  The executor receives the request session for its normal work and
    a dedicated session for the immutable observation; callers may then roll
    back their own request transaction without rolling the observation back.
    """

    async with AsyncSessionLocal() as audit_db:
        try:
            result = await adapter_execute_ontology_capability(
                db,
                audit_db=audit_db,
                payload=payload,
            )
            await _commit(audit_db)
        except Exception:
            await _rollback(audit_db)
            raise
    return result


async def _manager_context(
    *,
    db: AsyncSession,
    project_id: int,
    ontology_id: int,
    current_user: User,
):
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    return ontology, OntologyManagerService(db)


async def _mutate(operation):
    try:
        result = await operation()
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc
    except IntegrityError as exc:
        raise ConflictException("本体管理资产的稳定标识已存在") from exc
    return result


@router.get(
    "/{ontology_id}/manager/bindings",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def list_application_bindings(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    return BaseResponse.ok(
        message="应用绑定已查询",
        data=await service.list_bindings(project_id=project_id, ontology_id=ontology_id),
    )


@router.post(
    "/{ontology_id}/manager/bindings",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def save_application_binding(
    project_id: int,
    ontology_id: int,
    request: ApplicationBindingRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    try:
        result = await _mutate(
            lambda: service.save_binding(
                project_id=project_id,
                ontology_id=ontology_id,
                data=request.model_dump(exclude_unset=True),
                user_id=current_user.id,
            )
        )
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.created(message="应用绑定已保存", data=result)


@router.patch(
    "/{ontology_id}/manager/bindings/{binding_id}/status",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def set_application_binding_status(
    project_id: int,
    ontology_id: int,
    binding_id: int,
    request: BindingStatusRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    try:
        result = await _mutate(
            lambda: service.set_binding_status(
                project_id=project_id,
                ontology_id=ontology_id,
                binding_id=binding_id,
                status=request.status,
                user_id=current_user.id,
            )
        )
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.ok(message="应用绑定状态已更新", data=result)


@router.post(
    "/{ontology_id}/manager/bindings/{binding_id}/service-keys",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def create_consumer_service_key(
    project_id: int,
    ontology_id: int,
    binding_id: int,
    request: ConsumerServiceKeyRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Issue a one-time-visible key for an active ontology consumer binding."""

    await _manager_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        current_user=current_user,
    )
    service = OntologyConsumerClientService(db)
    try:
        result = await service.issue_key(
            project_id=project_id,
            ontology_id=ontology_id,
            binding_id=binding_id,
            name=request.name,
            scopes=request.scopes,
            allowed_ips=request.allowed_ips,
            actor_name=str(getattr(current_user, "username", "") or ""),
        )
        await _commit(db)
    except (ManagerServiceError, ValueError) as exc:
        await _rollback(db)
        raise BadRequestException(str(exc)) from exc
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.created(message="本体消费方服务凭据已创建（密钥只显示一次）", data=result)


@router.get(
    "/{ontology_id}/manager/impact",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def get_ontology_version_impact(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int | str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    try:
        result = await service.impact_summary(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=ontology_version_id,
        )
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="本体版本使用影响已查询", data=result)


@router.get("/{ontology_id}/manager/action-views", dependencies=[Depends(require_permission("ontology.view"))])
async def list_action_views(project_id: int, ontology_id: int, ontology_version_id: int, entity_key: str,
                            compare_version_id: int | None = None, current_user: User = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)):
    ontology, service = await _manager_context(db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user)
    try:
        result = await service.action_views(project_id=project_id, ontology=ontology, release_id=ontology_version_id,
                                            entity_key=entity_key, compare_id=compare_version_id)
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.post("/{ontology_id}/manager/action-views/{view_version_id}/invoke", dependencies=[Depends(require_permission("ontology.view"))])
async def invoke_action_view(project_id: int, ontology_id: int, view_version_id: int, request: ActionViewInputs,
                             current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    ontology, service = await _manager_context(db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user)
    try:
        binding = await service.resolve_product_action(project_id=project_id, ontology=ontology, view_version_id=view_version_id)
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc
    payload = {**request.model_dump(), **binding, "project_id": project_id, "ontology_id": ontology_id, "user_id": current_user.id}
    try:
        result = await _invoke_capability_with_independent_audit(db, payload=payload)
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.ok(data=result)


@router.get(
    "/{ontology_id}/manager/blueprints",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def list_app_blueprints(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    return BaseResponse.ok(
        message="应用蓝图已查询",
        data=await service.list_blueprints(project_id=project_id, ontology_id=ontology_id),
    )


@router.post(
    "/{ontology_id}/manager/blueprints",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def create_app_blueprint(
    project_id: int,
    ontology_id: int,
    request: AppBlueprintCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ontology, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    try:
        result = await _mutate(
            lambda: service.create_blueprint(
                project_id=project_id,
                ontology=ontology,
                data=request.model_dump(exclude_unset=True),
                user_id=current_user.id,
            )
        )
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.created(message="应用蓝图已创建", data=result)


@router.post(
    "/{ontology_id}/manager/blueprints/{blueprint_id}/versions",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def create_app_blueprint_version(
    project_id: int,
    ontology_id: int,
    blueprint_id: int,
    request: AppBlueprintVersionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ontology, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    try:
        result = await _mutate(
            lambda: service.create_blueprint_version(
                project_id=project_id,
                ontology=ontology,
                blueprint_id=blueprint_id,
                data=request.model_dump(exclude_unset=True),
                user_id=current_user.id,
            )
        )
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.created(message="应用蓝图版本已创建", data=result)


@router.post(
    "/{ontology_id}/manager/blueprints/{blueprint_id}/versions/{version_id}/publish",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.publish"))],
)
async def publish_app_blueprint_version(
    project_id: int,
    ontology_id: int,
    blueprint_id: int,
    version_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    try:
        result = await _mutate(
            lambda: service.publish_blueprint_version(
                project_id=project_id,
                ontology_id=ontology_id,
                blueprint_id=blueprint_id,
                version_id=version_id,
                user_id=current_user.id,
            )
        )
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.ok(message="应用蓝图版本已发布", data=result)


@router.get(
    "/{ontology_id}/manager/invocations",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def list_capability_invocations(
    project_id: int,
    ontology_id: int,
    ontology_version_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    return BaseResponse.ok(
        message="能力调用审计已查询",
        data=await service.list_invocations(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=ontology_version_id,
            limit=limit,
        ),
    )


@router.post(
    "/{ontology_id}/manager/capabilities/invoke",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def invoke_capability(
    project_id: int,
    ontology_id: int,
    request: CapabilityInvokeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Invoke a capability only after proving it belongs to an explicit release."""

    _, service = await _manager_context(
        db=db, project_id=project_id, ontology_id=ontology_id, current_user=current_user
    )
    try:
        version = await service.get_published_version(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=request.ontology_version_id,
        )
        ensure_release_contains_capability(
            version,
            capability_kind=request.capability_kind,
            capability_key=request.capability_key,
        )
    except ManagerServiceError as exc:
        raise BadRequestException(str(exc)) from exc

    payload = request.model_dump(exclude_none=True)
    payload.update(
        {
            "project_id": int(project_id),
            "ontology_id": int(ontology_id),
            "ontology_version_id": int(version.id),
            "user_id": int(current_user.id),
        }
    )
    try:
        result = await _invoke_capability_with_independent_audit(db, payload=payload)
        await _commit(db)
    except Exception:
        await _rollback(db)
        raise
    return BaseResponse.ok(message="本体能力调用已处理", data=result)


__all__ = [
    "AppBlueprintCreateRequest",
    "AppBlueprintVersionCreateRequest",
    "ApplicationBindingRequest",
    "BindingStatusRequest",
    "ConsumerServiceKeyRequest",
    "create_consumer_service_key",
    "CapabilityInvokeRequest",
    "invoke_capability",
    "router",
]
