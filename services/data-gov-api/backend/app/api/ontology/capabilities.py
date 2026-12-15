"""本体对象 Action / Function 的声明式 CRUD 接口。

Action 表示有副作用、需要授权的业务操作；Function 表示查询、计算或派生能力。
接口只维护能力声明和受治理的执行绑定，不在这里执行任意代码。
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, Literal, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models import (
    OntologyCapabilityDraftGenerationJob,
    OntologyAction,
    OntologyEntity,
    OntologyFunction,
    OntologyFunctionCodeGenerationJob,
    OntologyFunctionVersion,
    OntologyModel,
    User,
)
from app.schemas import (
    OntologyActionCreate,
    OntologyActionUpdate,
    OntologyFunctionCreate,
    OntologyFunctionUpdate,
)
from app.schemas_base import BaseResponse
from services.ontology_repository import OntologyRepository, validate_action_activation

from ._common import (
    _ensure_draft_or_downgrade,
    _ensure_global_ontology_edit,
    _get_ontology_or_404,
    verify_project_access,
)
from .core import _ensure_structured_or_rollback
from services.ontology_function_codegen_jobs import (
    create_codegen_job,
    get_codegen_job_payload,
    submit_codegen_job,
)
from services.ontology_capability_contract import (
    OntologyCapabilityContractError,
    capability_policy_for_purity,
)
from services.ontology_capability_draft_jobs import (
    capability_draft_job_scope_statement,
    create_capability_draft_job,
    get_capability_draft_job_payload,
    submit_capability_draft_job,
)
from services.ontology_capability_draft_generation import (
    sanitize_capability_draft_request_snapshot,
)
from services.ontology_function_runtime import (
    FunctionRuntimePolicyError,
    get_function_capability_contract,
    get_function_runtime_profile,
    resolve_server_runtime_profile,
    validate_function_source_for_purity,
)
from services.ontology_function_version_service import (
    OntologyFunctionVersionError,
    create_function_version,
    get_function_version,
    latest_revision,
    load_revision,
    publish_function_version,
    restore_function_version,
    serialize_function_version,
    validate_function_version,
)


router = APIRouter()


class FunctionVersionCreateRequest(BaseModel):
    ontology_revision_id: int = Field(..., gt=0)
    source_code: str = Field(..., min_length=1)
    dependency_spec: list[Dict[str, Any]] = Field(default_factory=list)
    capability_policy: Dict[str, Any] = Field(default_factory=dict)
    input_schema: Dict[str, Any] = Field(default_factory=dict)
    output_schema: Dict[str, Any] = Field(default_factory=dict)
    runtime_key: str | None = Field(default=None, max_length=120)
    runtime_profile: Dict[str, Any] | None = None
    change_summary: str = ""
    test_inputs: list[Dict[str, Any]] = Field(default_factory=list)


class GeneratedFunctionVersionCandidate(BaseModel):
    ontology_revision_id: int = Field(..., gt=0)
    source_code: str = Field(..., min_length=1)
    dependency_spec: list[Dict[str, Any]] = Field(default_factory=list)
    capability_policy: Dict[str, Any] = Field(default_factory=dict)
    input_schema: Dict[str, Any]
    output_schema: Dict[str, Any]
    purity: Literal["pure", "context_dependent"]
    runtime_key: str | None = Field(default=None, max_length=120)
    change_summary: str = Field(default="", max_length=2000)
    test_inputs: list[Dict[str, Any]] = Field(default_factory=list, max_length=10)


class OntologyFunctionCreateWithCode(OntologyFunctionCreate):
    generated_version: GeneratedFunctionVersionCandidate | None = None


class OntologyFunctionUpdateWithCode(OntologyFunctionUpdate):
    generated_version: GeneratedFunctionVersionCandidate | None = None


class FunctionCodeGenerationRequest(BaseModel):
    ontology_revision_id: int | None = Field(default=None, gt=0)
    instructions: str = Field(default="", max_length=12000)
    capability_policy: Dict[str, Any] = Field(default_factory=dict)
    input_schema: Dict[str, Any] | None = None
    output_schema: Dict[str, Any] | None = None


class FunctionRestoreRequest(BaseModel):
    ontology_revision_id: int | None = Field(default=None, gt=0)


class CapabilityDraftGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability_kind: Literal["action", "function"]
    instructions: str = Field(..., min_length=1, max_length=12000)
    mode: Literal["create", "edit"] = "create"
    current_draft: Dict[str, Any] = Field(default_factory=dict)


async def _resolve_capability_context(
    *,
    db: AsyncSession,
    project_id: int,
    ontology_id: int,
    class_name: str,
    current_user: User,
    edit: bool = False,
) -> Tuple[OntologyModel, OntologyEntity, OntologyRepository]:
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if edit:
        await _ensure_global_ontology_edit(db, current_user, project_id)
        _ensure_draft_or_downgrade(ontology)

    repo = OntologyRepository(db)
    # Historical JSON-only models must be materialized before resolving the
    # object; otherwise the first direct capability request incorrectly gets
    # a 404 before the structured fact source has been prepared.
    await _ensure_structured_or_rollback(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        repo=repo,
    )
    entity = await repo._get_entity_by_key(ontology_id=ontology_id, entity_key=class_name)
    if entity is None or int(entity.project_id) != int(project_id):
        raise NotFoundException("OntologyClass", class_name)
    return ontology, entity, repo


def _payload(model: Any, *, exclude: set[str] | None = None) -> Dict[str, Any]:
    return model.model_dump(exclude_unset=True, exclude=exclude or set())


def _ensure_action_activation(*, status: Any, execution_binding: Any) -> None:
    try:
        validate_action_activation(status, execution_binding)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc


def _validate_effects_reference_entity(effects: Any, attributes: Any) -> None:
    """Structured effects must reference real attributes of the bound object.

    Free-text paths are no longer accepted: every effect targets an existing
    attribute (``attr_key``) and must never rewrite the primary key. This is
    what turns ``effects`` from a decorative declaration into a checked rule.
    """

    if not isinstance(effects, list):
        return
    known: dict[str, bool] = {}
    for attr in attributes or []:
        if not isinstance(attr, dict):
            continue
        key = str(attr.get("attr_key") or "").strip()
        if key:
            known[key] = bool(attr.get("is_primary_key"))
    for index, item in enumerate(effects):
        if not isinstance(item, dict):
            continue
        target = str(item.get("path") or "").strip()
        if not target:
            continue
        root = target.split(".", 1)[0]
        if root not in known:
            raise BadRequestException(
                f"effects[{index}].path 引用了不存在的对象属性: {root}，请在效果编辑器中选择真实属性"
            )
        if known[root]:
            raise BadRequestException(f"effects[{index}].path 不能修改主键属性: {root}")


async def _save_generated_function_version(
    db: AsyncSession,
    *,
    function: OntologyFunction | None,
    candidate: GeneratedFunctionVersionCandidate,
    actor_id: int | None,
) -> Dict[str, Any]:
    if function is None:
        raise OntologyFunctionVersionError("Function 保存后未找到结构化能力记录")
    if str(getattr(function, "purity", "pure") or "pure").strip().lower() == "external":
        raise OntologyFunctionVersionError("外部计算 Function 不能保存本地代码候选，请配置受治理的执行方式")
    if dict(getattr(function, "execution_binding", None) or {}):
        raise OntologyFunctionVersionError("已绑定外部执行方式的 Function 不能同时保存本地代码候选")
    if dict(candidate.input_schema or {}) != dict(function.input_schema or {}):
        raise OntologyFunctionVersionError("代码候选的输入结构与当前 Function 配置不一致，请重新生成")
    if dict(candidate.output_schema or {}) != dict(function.output_schema or {}):
        raise OntologyFunctionVersionError("代码候选的输出结构与当前 Function 配置不一致，请重新生成")
    purity = str(getattr(function, "purity", "pure") or "pure").strip().lower()
    if candidate.purity != purity:
        raise OntologyFunctionVersionError("代码候选的计算方式与当前 Function 配置不一致，请重新生成")
    try:
        validate_function_source_for_purity(candidate.source_code, purity=purity)
    except FunctionRuntimePolicyError as exc:
        raise OntologyFunctionVersionError(str(exc)) from exc
    revision = await load_revision(
        db,
        project_id=int(function.project_id),
        ontology_id=int(function.ontology_id),
        revision_id=int(candidate.ontology_revision_id),
    )
    runtime_profile = resolve_server_runtime_profile(
        requested_runtime_key=candidate.runtime_key,
        requested_runtime_profile=None,
        server_profile=get_function_runtime_profile(),
    )
    capability_policy = capability_policy_for_purity(purity)
    version = await create_function_version(
        db,
        function=function,
        revision=revision,
        source_code=candidate.source_code,
        dependency_spec=candidate.dependency_spec,
        capability_policy=capability_policy,
        input_schema=function.input_schema,
        output_schema=function.output_schema,
        runtime_profile=runtime_profile,
        change_summary=candidate.change_summary or "AI 生成 Function 代码",
        test_inputs=candidate.test_inputs,
        created_by=actor_id,
        reuse_existing=False,
    )
    validation = await validate_function_version(db, version=version)
    if not validation.get("valid"):
        errors = validation.get("errors") or []
        message = str(errors[0].get("message") if errors else "Function 代码校验未通过")
        raise OntologyFunctionVersionError(message)
    return serialize_function_version(version)


async def _commit_or_conflict(db: AsyncSession, operation: Callable[[], Awaitable[Dict[str, Any]]]) -> Dict[str, Any]:
    try:
        result = await operation()
        await db.commit()
        return result
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictException("能力技术标识已存在") from exc
    except OntologyFunctionVersionError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    except OntologyCapabilityContractError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        raise ConflictException(str(exc)) from exc


@router.post(
    "/{ontology_id}/classes/{class_name}/capability-drafts",
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def generate_ontology_capability_draft(
    project_id: int,
    ontology_id: int,
    class_name: str,
    request: CapabilityDraftGenerationRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, _ = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=False,
    )
    await _ensure_global_ontology_edit(db, current_user, project_id)
    revision = None
    try:
        revision = await latest_revision(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
        )
    except OntologyFunctionVersionError:
        revision = None

    key_field = "action_key" if request.capability_kind == "action" else "function_key"
    job = await create_capability_draft_job(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        entity_id=entity.id,
        ontology_revision_id=getattr(revision, "id", None),
        capability_kind=request.capability_kind,
        capability_key=str(request.current_draft.get(key_field) or "").strip(),
        request_snapshot=sanitize_capability_draft_request_snapshot(
            request.model_dump(mode="json")
        ),
        created_by=current_user.id,
    )
    await db.commit()
    dispatch = submit_capability_draft_job(job)
    job.celery_task_id = dispatch.get("task_id")
    await db.commit()
    return BaseResponse.accepted(
        message="能力草稿生成任务已提交",
        data={**get_capability_draft_job_payload(job), "dispatch": dispatch},
    )


@router.get(
    "/{ontology_id}/classes/{class_name}/capability-drafts/{job_id}",
)
async def get_ontology_capability_draft_job(
    project_id: int,
    ontology_id: int,
    class_name: str,
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, _ = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=False,
    )
    job = await db.scalar(
        capability_draft_job_scope_statement(
            job_id=job_id,
            project_id=project_id,
            ontology_id=ontology_id,
            entity_id=entity.id,
            created_by=current_user.id,
        )
    )
    if job is None:
        raise NotFoundException("OntologyCapabilityDraftGenerationJob", job_id)
    return BaseResponse.ok(
        message="能力草稿生成任务已查询",
        data=get_capability_draft_job_payload(job),
    )


@router.get("/{ontology_id}/classes/{class_name}/actions")
async def list_ontology_actions(
    project_id: int,
    ontology_id: int,
    class_name: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
    )
    return BaseResponse.ok(data=await repo.list_actions(project_id=project_id, ontology_id=ontology_id, entity_id=entity.id))


@router.post("/{ontology_id}/classes/{class_name}/actions", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def create_ontology_action(
    project_id: int,
    ontology_id: int,
    class_name: str,
    payload: OntologyActionCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=True,
    )
    _ensure_action_activation(
        status=payload.status,
        execution_binding=payload.execution_binding,
    )
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=entity.id)
    _validate_effects_reference_entity(
        payload.effects,
        (detail or {}).get("attributes") or [],
    )
    result = await _commit_or_conflict(
        db,
        lambda: repo.create_action(
            project_id=project_id,
            ontology_id=ontology_id,
            entity_id=entity.id,
            payload=_payload(payload),
            created_by=current_user.id,
        ),
    )
    return BaseResponse.created(message="Action 创建成功", data=result)


@router.put("/{ontology_id}/classes/{class_name}/actions/{action_key}", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def update_ontology_action(
    project_id: int,
    ontology_id: int,
    class_name: str,
    action_key: str,
    payload: OntologyActionUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=True,
    )
    current = await db.scalar(
        select(OntologyAction).where(
            OntologyAction.project_id == int(project_id),
            OntologyAction.ontology_id == int(ontology_id),
            OntologyAction.entity_id == int(entity.id),
            OntologyAction.action_key == str(action_key),
        )
    )
    if current is None:
        raise NotFoundException("OntologyAction", action_key)
    _ensure_action_activation(
        status=payload.status if payload.status is not None else current.status,
        execution_binding=(
            payload.execution_binding
            if payload.execution_binding is not None
            else current.execution_binding
        ),
    )
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=entity.id)
    _validate_effects_reference_entity(
        payload.effects if payload.effects is not None else current.effects,
        (detail or {}).get("attributes") or [],
    )
    result = await _commit_or_conflict(
        db,
        lambda: repo.update_action(
            project_id=project_id,
            ontology_id=ontology_id,
            entity_id=entity.id,
            action_key=action_key,
            payload=_payload(payload),
            updated_by=current_user.id,
        ),
    )
    if result is None:
        raise NotFoundException("OntologyAction", action_key)
    return BaseResponse.ok(message="Action 更新成功", data=result)


@router.delete("/{ontology_id}/classes/{class_name}/actions/{action_key}", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def delete_ontology_action(
    project_id: int,
    ontology_id: int,
    class_name: str,
    action_key: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=True,
    )
    result = await _commit_or_conflict(
        db,
        lambda: repo.delete_action(
            project_id=project_id,
            ontology_id=ontology_id,
            entity_id=entity.id,
            action_key=action_key,
        ),
    )
    if not result.get("deleted"):
        raise NotFoundException("OntologyAction", action_key)
    return BaseResponse.ok(message="Action 删除成功", data=result)


@router.get("/{ontology_id}/classes/{class_name}/functions")
async def list_ontology_functions(
    project_id: int,
    ontology_id: int,
    class_name: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
    )
    return BaseResponse.ok(data=await repo.list_functions(project_id=project_id, ontology_id=ontology_id, entity_id=entity.id))


@router.post("/{ontology_id}/classes/{class_name}/functions", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def create_ontology_function(
    project_id: int,
    ontology_id: int,
    class_name: str,
    payload: OntologyFunctionCreateWithCode,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=True,
    )
    async def operation() -> Dict[str, Any]:
        result = await repo.create_function(
            project_id=project_id,
            ontology_id=ontology_id,
            entity_id=entity.id,
            payload=_payload(payload, exclude={"generated_version"}),
            created_by=current_user.id,
        )
        version_payload = payload.generated_version
        if version_payload is not None:
            function = await db.scalar(
                select(OntologyFunction)
                .where(OntologyFunction.id == int(result["id"]))
                .with_for_update()
            )
            result["function_version"] = await _save_generated_function_version(
                db,
                function=function,
                candidate=version_payload,
                actor_id=current_user.id,
            )
        return result

    result = await _commit_or_conflict(db, operation)
    return BaseResponse.created(message="Function 创建成功", data=result)


@router.put("/{ontology_id}/classes/{class_name}/functions/{function_key}", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def update_ontology_function(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    payload: OntologyFunctionUpdateWithCode,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=True,
    )
    async def operation() -> Dict[str, Any]:
        result = await repo.update_function(
            project_id=project_id,
            ontology_id=ontology_id,
            entity_id=entity.id,
            function_key=function_key,
            payload=_payload(payload, exclude={"generated_version"}),
            updated_by=current_user.id,
        )
        if result is None:
            return None
        version_payload = payload.generated_version
        if version_payload is not None:
            function = await db.scalar(
                select(OntologyFunction)
                .where(OntologyFunction.id == int(result["id"]))
                .with_for_update()
            )
            result["function_version"] = await _save_generated_function_version(
                db,
                function=function,
                candidate=version_payload,
                actor_id=current_user.id,
            )
        return result

    result = await _commit_or_conflict(db, operation)
    if result is None:
        raise NotFoundException("OntologyFunction", function_key)
    return BaseResponse.ok(message="Function 更新成功", data=result)


@router.delete("/{ontology_id}/classes/{class_name}/functions/{function_key}", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def delete_ontology_function(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, repo = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=True,
    )
    result = await _commit_or_conflict(
        db,
        lambda: repo.delete_function(
            project_id=project_id,
            ontology_id=ontology_id,
            entity_id=entity.id,
            function_key=function_key,
        ),
    )
    if not result.get("deleted"):
        raise NotFoundException("OntologyFunction", function_key)
    return BaseResponse.ok(message="Function 删除成功", data=result)


async def _resolve_function_for_version_api(
    *,
    db: AsyncSession,
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    current_user: User,
    edit: bool = False,
) -> tuple[OntologyModel, OntologyEntity, OntologyFunction]:
    ontology, entity, _ = await _resolve_capability_context(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        current_user=current_user,
        edit=edit,
    )
    function = await db.scalar(
        select(OntologyFunction).where(
            OntologyFunction.project_id == int(project_id),
            OntologyFunction.ontology_id == int(ontology_id),
            OntologyFunction.entity_id == int(entity.id),
            OntologyFunction.function_key == str(function_key),
        )
    )
    if function is None:
        raise NotFoundException("OntologyFunction", function_key)
    return ontology, entity, function


def _version_error(exc: OntologyFunctionVersionError) -> BadRequestException:
    return BadRequestException(str(exc))


@router.get(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/versions",
)
async def list_function_code_versions(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, _, function = await _resolve_function_for_version_api(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        function_key=function_key,
        current_user=current_user,
    )
    result = await db.execute(
        select(OntologyFunctionVersion)
        .where(OntologyFunctionVersion.function_id == int(function.id))
        .order_by(OntologyFunctionVersion.version_no.desc(), OntologyFunctionVersion.id.desc())
    )
    return BaseResponse.ok(
        message="Function 代码版本已查询",
        data={
            "function_id": function.id,
            "execution_mode": function.execution_mode or "http_api",
            "draft_version_id": function.draft_version_id,
            "published_version_id": function.published_version_id,
            "items": [serialize_function_version(item) for item in result.scalars().all()],
        },
    )


@router.post(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/versions",
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def create_function_code_version(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    request: FunctionVersionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, _, function = await _resolve_function_for_version_api(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        function_key=function_key,
        current_user=current_user,
        edit=True,
    )
    try:
        validate_function_source_for_purity(
            request.source_code,
            purity=getattr(function, "purity", "pure"),
        )
        revision = await load_revision(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            revision_id=request.ontology_revision_id,
        )
        version = await create_function_version(
            db,
            function=function,
            revision=revision,
            source_code=request.source_code,
            dependency_spec=request.dependency_spec,
            capability_policy=request.capability_policy,
            input_schema=request.input_schema,
            output_schema=request.output_schema,
            runtime_profile=resolve_server_runtime_profile(
                requested_runtime_key=request.runtime_key,
                requested_runtime_profile=request.runtime_profile,
                server_profile=get_function_runtime_profile(),
            ),
            change_summary=request.change_summary,
            test_inputs=request.test_inputs,
            created_by=current_user.id,
        )
        await db.commit()
        await db.refresh(version)
    except (FunctionRuntimePolicyError, OntologyFunctionVersionError, ValueError) as exc:
        await db.rollback()
        raise _version_error(OntologyFunctionVersionError(str(exc))) from exc
    return BaseResponse.created(message="Function 草稿版本已创建", data=serialize_function_version(version))


@router.get(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/versions/{version_id}",
)
async def get_function_code_version(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    version_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, _, function = await _resolve_function_for_version_api(
        db=db,
        project_id=project_id,
        ontology_id=ontology_id,
        class_name=class_name,
        function_key=function_key,
        current_user=current_user,
    )
    try:
        version = await get_function_version(db, function_id=function.id, version_id=version_id)
    except OntologyFunctionVersionError as exc:
        raise NotFoundException("OntologyFunctionVersion", version_id) from exc
    return BaseResponse.ok(message="Function 代码版本已查询", data=serialize_function_version(version))


@router.post(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/versions/{version_id}/validate",
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def validate_function_code_version(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    version_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, _, function = await _resolve_function_for_version_api(
        db=db, project_id=project_id, ontology_id=ontology_id, class_name=class_name,
        function_key=function_key, current_user=current_user, edit=True,
    )
    try:
        version = await get_function_version(db, function_id=function.id, version_id=version_id)
        report = await validate_function_version(db, version=version)
        await db.commit()
    except OntologyFunctionVersionError as exc:
        await db.rollback()
        raise _version_error(exc) from exc
    return BaseResponse.ok(message="Function 代码版本校验已完成", data={"version": serialize_function_version(version), "validation_report": report})


@router.post(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/versions/{version_id}/publish",
    dependencies=[Depends(require_permission("ontology.publish"))],
)
async def publish_function_code_version(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    version_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, entity, function = await _resolve_function_for_version_api(
        db=db, project_id=project_id, ontology_id=ontology_id, class_name=class_name,
        function_key=function_key, current_user=current_user, edit=True,
    )
    try:
        version = await get_function_version(db, function_id=function.id, version_id=version_id)
        revision = await load_revision(db, project_id=project_id, ontology_id=ontology_id, revision_id=version.ontology_revision_id)
        result = await publish_function_version(
            db,
            version=version,
            function=function,
            entity=entity,
            revision=revision,
            published_by=current_user.id,
        )
        await db.commit()
    except OntologyFunctionVersionError as exc:
        await db.rollback()
        raise _version_error(exc) from exc
    return BaseResponse.ok(message="Function 代码版本已发布", data=result)


@router.post(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/versions/{version_id}/restore",
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def restore_function_code_version(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    version_id: int,
    request: FunctionRestoreRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, _, function = await _resolve_function_for_version_api(
        db=db, project_id=project_id, ontology_id=ontology_id, class_name=class_name,
        function_key=function_key, current_user=current_user, edit=True,
    )
    try:
        source = await get_function_version(db, function_id=function.id, version_id=version_id)
        target_revision = await load_revision(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            revision_id=(request.ontology_revision_id if request and request.ontology_revision_id else source.ontology_revision_id),
        )
        version = await restore_function_version(db, source=source, function=function, revision=target_revision, created_by=current_user.id)
        await db.commit()
        await db.refresh(version)
    except (OntologyFunctionVersionError, ValueError) as exc:
        await db.rollback()
        raise _version_error(OntologyFunctionVersionError(str(exc))) from exc
    return BaseResponse.created(message="历史 Function 版本已恢复为新草稿", data=serialize_function_version(version))


@router.post(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/code-generation",
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def generate_function_code(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    request: FunctionCodeGenerationRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, _, function = await _resolve_function_for_version_api(
        db=db, project_id=project_id, ontology_id=ontology_id, class_name=class_name,
        function_key=function_key, current_user=current_user, edit=True,
    )
    try:
        revision = await (
            load_revision(db, project_id=project_id, ontology_id=ontology_id, revision_id=request.ontology_revision_id)
            if request.ontology_revision_id
            else latest_revision(db, project_id=project_id, ontology_id=ontology_id)
        )
        job = await create_codegen_job(
            db,
            function=function,
            revision=revision,
            request_snapshot=request.model_dump(mode="json"),
            created_by=current_user.id,
        )
        await db.commit()
        dispatch = submit_codegen_job(job)
        job.celery_task_id = dispatch.get("task_id")
        await db.commit()
    except (OntologyFunctionVersionError, ValueError) as exc:
        await db.rollback()
        raise _version_error(OntologyFunctionVersionError(str(exc))) from exc
    return BaseResponse.accepted(message="Function 代码生成任务已提交", data={**get_codegen_job_payload(job), "dispatch": dispatch})


@router.get(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/code-generation/{job_id}",
)
async def get_function_code_generation_job(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, _, function = await _resolve_function_for_version_api(
        db=db, project_id=project_id, ontology_id=ontology_id, class_name=class_name,
        function_key=function_key, current_user=current_user,
    )
    job = await db.scalar(
        select(OntologyFunctionCodeGenerationJob).where(
            OntologyFunctionCodeGenerationJob.job_id == str(job_id),
            OntologyFunctionCodeGenerationJob.function_id == int(function.id),
            OntologyFunctionCodeGenerationJob.project_id == int(project_id),
        )
    )
    if job is None:
        raise NotFoundException("OntologyFunctionCodeGenerationJob", job_id)
    return BaseResponse.ok(message="Function 代码生成任务已查询", data=get_codegen_job_payload(job))


@router.get(
    "/{ontology_id}/classes/{class_name}/functions/{function_key}/runtime-profile",
)
async def get_ontology_function_runtime_profile(
    project_id: int,
    ontology_id: int,
    class_name: str,
    function_key: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _resolve_function_for_version_api(
        db=db, project_id=project_id, ontology_id=ontology_id, class_name=class_name,
        function_key=function_key, current_user=current_user,
    )
    return BaseResponse.ok(
        message="Function 运行时 Profile 已查询",
        data={
            "profile": get_function_runtime_profile(),
            "capability_contract": get_function_capability_contract(),
        },
    )
