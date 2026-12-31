"""本体建模核心路由"""
import json
import logging
import re
from typing import Any, Dict, List, Literal, Optional
from types import SimpleNamespace
from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, Body
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import select

from app.database import get_db
from app.models import User, OntologyModel, OntologyGraphLayout, DataSource, Project, TableSchema
from app.time_utils import utc_now

logger = logging.getLogger(__name__)
from app.schemas import (
    OntologyGenerateRequest,
    OntologyCreate,
    OntologyUpdate,
    OntologyResponse,
    OntologyAssessRequest,
    OntologyAssessResponse
)
from app.deps import get_current_user, require_permission
from app.schemas_base import BaseResponse
from app.exceptions import NotFoundException, BadRequestException, ForbiddenException
from services.ontology_service import ontology_service
from services.ontology_repository import OntologyRepository
from services.ontology_snapshot_service import OntologySnapshotService
from services.project_template_initialization import ensure_project_template_ontology
from utils.validators.ontology_checker import ontology_checker

from ._common import (
    verify_project_access,
    _get_ontology_or_404,
    _ensure_global_ontology_edit,
    _ensure_draft_or_downgrade,
)
router = APIRouter()


async def _ensure_structured_ontology(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    repo: Optional[OntologyRepository] = None,
) -> None:
    """Import legacy JSON into structured tables once and persist it."""
    active_repo = repo or OntologyRepository(db)
    result = await active_repo.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
    if not result.get("skipped"):
        await db.commit()


async def _ensure_structured_or_rollback(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    repo: Optional[OntologyRepository] = None,
) -> None:
    try:
        await _ensure_structured_ontology(db, project_id=project_id, ontology_id=ontology_id, repo=repo)
    except SQLAlchemyError:
        await db.rollback()
        logger.exception("Structured ontology preparation failed for ontology %s", ontology_id)
        raise


def _build_workbench_target(
    *,
    project_id: int,
    module: str = "ontology_modeling",
    intent: str,
    params: Optional[dict] = None,
    source: str = "ontology.api",
) -> dict:
    """Create a workbench launch payload; page/API intent is evidence, not routing."""
    import uuid as _uuid

    clean_params = dict(params or {})
    execution_context = {
        "source": source,
        "module": module,
        "project_id": project_id,
        "intent": intent,
        "params": clean_params,
    }
    return {
        "execution_status": "planned",
        "status": "planned",
        "project_id": project_id,
        "conversation_id": f"om-{project_id}-{_uuid.uuid4().hex[:8]}",
        "execution_context": execution_context,
        "workbench_target": {
            "module": module,
            "project_id": project_id,
            "execution_context": execution_context,
        },
    }


@router.get(
    "/",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def list_ontologies(
    project_id: int,
    status: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取项目的本体模型列表
    
    Args:
        project_id: 项目 ID
        status: 可选，按状态筛选（draft/submitted/approved/published）
    
    Returns:
        本体模型列表
    """
    await verify_project_access(project_id, current_user, db)
    
    # 构建查询
    query = select(OntologyModel).where(OntologyModel.project_id == project_id)
    
    if status:
        query = query.where(OntologyModel.status == status)
    
    # 当前工作副本按最近更新时间优先，避免旧草稿克隆残留影响默认选中。
    query = query.order_by(OntologyModel.updated_at.desc(), OntologyModel.id.desc())
    
    result = await db.execute(query)
    ontologies = result.scalars().all()
    from services.active_ontology import resolve_active_ontology
    active = await resolve_active_ontology(db, project_id)
    if active is not None:
        ontologies = sorted(ontologies, key=lambda item: item.id != active.id)
    
    repo = OntologyRepository(db)
    # 转换为响应格式
    ontology_list = []
    for ont in ontologies:
        await _ensure_structured_or_rollback(db, project_id=project_id, ontology_id=ont.id, repo=repo)
        summary = await repo.get_model_summary(project_id=project_id, ontology_id=ont.id)
        ontology_list.append({
            "id": ont.id,
            "project_id": ont.project_id,
            "name": ont.namespace or f"本体模型 {ont.id}",
            "description": "",
            "status": ont.status,
            "version": ont.version,
            "namespace": ont.namespace,
            "created_at": ont.created_at.isoformat() if ont.created_at else None,
            "updated_at": ont.updated_at.isoformat() if ont.updated_at else None,
            "stats": {
                "class_count": summary.get("entity_count", 0),
                "relationship_count": summary.get("relationship_count", 0),
                "domain_count": summary.get("domain_count", 0),
                "attribute_count": summary.get("attribute_count", 0),
                "unassigned_entity_count": summary.get("unassigned_entity_count", 0),
            },
        })
    
    return BaseResponse(
        code=200,
        message="success",
        data=ontology_list
    )


@router.post("/ensure-workspace", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.model.edit"))])
async def ensure_ontology_workspace(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确保项目存在一个可编辑的本体工作副本。"""
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)

    repo = OntologyRepository(db)
    existing = await repo.get_latest_model(project_id=project_id)
    created = False
    initialized_from_template = False
    if existing is None:
        project = await db.scalar(select(Project).where(Project.id == project_id))
        existing, initialized_from_template = await ensure_project_template_ontology(
            db,
            project=project,
            current_user=current_user,
        )
        if existing is None:
            namespace = f"project_{project_id}_ontology"
            existing = OntologyModel(
                project_id=project_id,
                namespace=namespace,
                model_json={"classes": [], "relationships": [], "domains": [], "metadata": {"created_by": "manual_workspace"}},
                version="v1.0",
                status="draft",
                confidence=None,
                created_by=current_user.id,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(existing)
            await db.flush()
        created = True

    if existing.status != "draft":
        _ensure_draft_or_downgrade(existing)

    await _ensure_structured_ontology(db, project_id=project_id, ontology_id=existing.id, repo=repo)
    await db.commit()
    await db.refresh(existing)
    summary = await repo.get_model_summary(project_id=project_id, ontology_id=existing.id)
    return BaseResponse.ok(
        message="本体工作副本已就绪",
        data={
            "id": existing.id,
            "project_id": existing.project_id,
            "namespace": existing.namespace,
            "version": existing.version,
            "status": existing.status,
            "created": created,
            "initialized_from_template": initialized_from_template,
            "stats": summary,
        },
    )


class OntologyWrite(BaseModel):
    """Bounded native modeling writes, including confirmed additive mappings."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["batch_write", "entities", "attributes", "relationships", "domains", "apply_operations", "field_mappings"]
    approval: str | None = Field(default=None, max_length=3000)
    payload: dict[str, Any]
    session_id: str = Field(min_length=1, max_length=160, pattern=r"^[a-zA-Z0-9_-]+$")


class StructurePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=160, pattern=r"^[a-zA-Z0-9_-]+$")
    operations: list[dict[str, Any]] = Field(min_length=1, max_length=100)


async def _structure_request(db, user, project, ontology, request, *, execute=False):
    from app.api.platform_bridge import _secret
    from app.exceptions import ForbiddenException
    from services.gewu_structure_store import structure_change
    from ._common import _has_project_permission

    async def authorize():
        await verify_project_access(project, user, db)
        await _ensure_global_ontology_edit(db, user, project)
        if not user.is_superuser and not await _has_project_permission(db, user, project, 'ontology.edit'):
            raise ForbiddenException('缺少结构编辑权限')

    if execute and (set(request.payload) != {'operations', 'expected_effect'} or
                    not request.approval or not isinstance(request.payload['expected_effect'], str)):
        raise BadRequestException('必须预览同一结构计划并由平台确认')
    try:
        result = await structure_change(
            db, project=project, ontology=ontology, actor=user.id, session=request.session_id,
            authorize=authorize, operations=request.payload['operations'] if execute else request.operations,
            expected=request.payload['expected_effect'] if execute else None,
            proof=request.approval if execute else None, secret=_secret() if execute else None,
        )
        if execute:
            await db.commit()
        return BaseResponse.ok(data=result)
    except (KeyError, ValueError) as exc:
        await db.rollback()
        if not execute:
            # Rejections are read-only results. Never forward exception prose to an Agent.
            import re
            from services.gewu_structure import StructureBlocked
            categories = {'identity_mismatch', 'physical_relationship', 'mapping_migration',
                          'dependency_migration', 'invalid_plan'}
            category = exc.category if isinstance(exc, StructureBlocked) and exc.category in categories else 'invalid_plan'
            targets = [{'kind': kind, 'key': key} for kind, key in getattr(exc, 'targets', ())
                       if kind in {'entity', 'attribute', 'relationship', 'domain'}
                       and isinstance(key, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,199}', key)]
            return BaseResponse.ok(data={'project_id': project, 'ontology_id': ontology,
                'outcome': 'blocked', 'zero_writes': True,
                'blocker': {'category': category, 'targets': targets[:100]}})
        raise BadRequestException(str(exc) if isinstance(exc, ValueError) else '工作稿存在失效引用，请重新核对') from exc
    except Exception:
        await db.rollback()
        raise


@router.post("/{ontology_id}/structure-impact", response_model=BaseResponse,
             dependencies=[Depends(require_permission("ontology.model.edit"))])
async def structure_impact(ontology_id: int, project_id: int, request: StructurePreview,
                           current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _structure_request(db, current_user, project_id, ontology_id, request)


@router.post("/{ontology_id}/write-ontology", response_model=BaseResponse,
             dependencies=[Depends(require_permission("ontology.model.edit"))])
async def write_ontology(
    ontology_id: int,
    project_id: int,
    request: OntologyWrite,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run the native writer, never the manual canvas compiler or a release action."""
    from services.active_ontology import resolve_active_ontology
    from services.modeling_operation_feedback import lock_modeling_write
    from services.ontology_locks import OntologyLockedError
    if request.action == 'apply_operations':
        return await _structure_request(db, current_user, project_id, ontology_id, request, execute=True)
    if request.action == 'field_mappings' and not request.approval:
        raise BadRequestException('显式字段映射必须经平台本人确认；未执行写入')
    if request.action != 'field_mappings' and request.approval is not None:
        raise BadRequestException('原子写入不接受结构确认凭据')
    from services.tools.adapters.ontology import adapter_write_ontology
    from app.gewu_session import session_key

    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    action, changes = request.action, request.payload
    collection = "objects" if action == "batch_write" else action
    allowed = {collection, "scope_hash"}
    if action in {"batch_write", "entities"}:
        allowed.update(("object_decisions", "boundary_decisions", "relationships"))
    if action == "batch_write":
        allowed.add("domains")
    if action == "attributes":
        allowed.add("entity_key")
    if action == "field_mappings":
        allowed.add("expected_revision")
    if set(changes) - allowed or not changes.get(collection):
        raise BadRequestException("请仅提供本次建模动作对应的业务字段")
    for key in set(changes) - {"scope_hash", "entity_key", "expected_revision"}:
        rows = changes[key]
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise BadRequestException(f"{key} 必须是结构化列表")

    def reject_markers(rows):
        for row in rows:
            if not isinstance(row, dict):
                continue
            if any(re.fullmatch(r'(?:(?:is)?(?:delete|deleted|remove|removed|destroy|drop)(?:flag|marker)?|op|operation|action)',
                                re.sub('[^a-z]', '', key.lower())) or
                   (key.lower() in {'enabled', 'enable', 'visible'} and value is not True) for key, value in row.items()):
                raise BadRequestException('禁止在普通写入中传删除标记，请预览局部结构计划')
            for field in ('attributes', 'relationships'):
                if isinstance(row.get(field), list):
                    reject_markers(row[field])

    for value in changes.values():
        if isinstance(value, list):
            reject_markers(value)
    await lock_modeling_write(db, project_id, ontology_id)
    if action == "field_mappings":
        from app.exceptions import ForbiddenException
        from ._common import _has_project_permission
        await verify_project_access(project_id, current_user, db)
        await _ensure_global_ontology_edit(db, current_user, project_id)
        if not current_user.is_superuser and not await _has_project_permission(db, current_user, project_id, 'ontology.edit'):
            raise ForbiddenException('缺少字段映射编辑权限')
        await db.get(Project, project_id, populate_existing=True)
    actor = current_user.id
    thread = session_key(actor, request.session_id)
    active = await resolve_active_ontology(db, project_id)
    if action == "field_mappings" and active is not None:
        await db.refresh(active)
    # Zero is create-only, never a request to silently pick the latest model.
    if active is None:
        if ontology_id != 0 or action not in {"entities", "batch_write"}:
            raise BadRequestException("当前项目没有对应的本体，请重新读取")
    elif ontology_id != active.id:
        logger.warning(
            "gewu write target mismatch session=%s expected_ontology_id=%s "
            "actual_ontology_id=%s actual_status=%s actual_version=%s",
            thread, ontology_id, active.id, active.status, active.version,
        )
        raise BadRequestException("当前可编辑本体已变化，请刷新后核对")
    if active is not None and active.status != "draft":
        previous_status = active.status
        try:
            # Published releases remain immutable OntologyVersion rows. Editing
            # again only moves the active working copy back to draft, matching
            # the other ontology edit routes.
            _ensure_draft_or_downgrade(active)
        except ForbiddenException:
            logger.warning(
                "gewu write status refused session=%s ontology_id=%s "
                "actual_status=%s actual_version=%s",
                thread, active.id, active.status, active.version,
            )
            raise
        logger.info(
            "gewu write opened working copy session=%s ontology_id=%s "
            "previous_status=%s actual_version=%s",
            thread, active.id, previous_status, active.version,
        )
    context = SimpleNamespace(project_id=project_id, owner_user_id=actor,
                              conversation_id=thread, module="ontology_modeling")
    args = {**changes, "project_id": project_id}
    if ontology_id:
        args["ontology_id"] = ontology_id
    try:
        # The native adapter commits individual chunks. Bind it to the locked
        # request transaction so no chunk can commit the outer connection.
        connection = await db.connection()
        async with AsyncSession(
            bind=connection, expire_on_commit=False, autoflush=False,
            join_transaction_mode="create_savepoint" if connection.dialect.name == "postgresql" else "rollback_only",
        ) as writer:
            if action == "field_mappings":
                from app.api.platform_bridge import _secret
                from services.gewu_native_mappings import write_mappings
                try:
                    result = await write_mappings(
                        writer, project_id=project_id, ontology_id=ontology_id, payload=changes,
                        conversation=context, session_id=thread, platform_session_id=request.session_id,
                        actor=actor, proof=request.approval, secret=_secret(), user=current_user)
                    status, ok = "completed", True
                except ValueError as error:
                    result, status, ok = {"success": False, "error": str(error),
                                         "validation_issues": getattr(error, "issues", [])}, "validation_failed", False
            else:
                result, status, ok = await adapter_write_ontology(
                    writer, payload={"action": action, "payload": args, "current_user_id": actor},
                    conversation=context, session_id=thread,
                )
            applied = ok and result.get("success") is not False and result.get("outcome") != "not_applied"
            if applied:
                await writer.commit()
    except OntologyLockedError as error:
        await db.rollback()
        return BaseResponse.fail(code=409, message=str(error), error_code="ontology_locked")
    except Exception:
        await db.rollback()
        raise
    if not applied:
        await db.rollback()
        if active is not None:
            try:
                await db.refresh(active)
            except Exception:
                pass
        detail = result.get("detail") if isinstance(result.get("detail"), dict) else result
        validation = detail.get("validation") or {}
        issues = validation.get("issues", []) if isinstance(validation, dict) else []
        message = str(result.get("error") or "本体变更未执行，请核对当前模型")
        if isinstance(issues, list) and any(
            isinstance(i, dict) and i.get("code") == "invalid_relationship_predicate" for i in issues
        ):
            message = ("关系谓词不能包含端点名称或其名词后缀。请只使用业务动词，"
                       "如「跟进 / follows」，不要拼接对象名；未经核实的基数请省略。")
        actual = {
            "expected_ontology_id": ontology_id,
            "actual_ontology_id": active.id if active is not None else None,
            "actual_status": active.status if active is not None else None,
            "actual_version": active.version if active is not None else None,
            "expected_revision": changes.get("expected_revision") or changes.get("expected_effect"),
            "scope_hash": changes.get("scope_hash"),
        }
        logger.warning(
            "gewu write not applied session=%s ontology_id=%s action=%s status=%s "
            "expected_revision=%s actual_version=%s",
            thread, ontology_id, action, status,
            actual["expected_revision"], actual["actual_version"],
        )
        return BaseResponse.fail(code=409, message="本次变更已整体回滚。" + message,
                                 error_code="not_applied" if ok else status,
                                 error_detail=json.dumps(actual, ensure_ascii=False))
    if not ontology_id:
        await db.get(Project, project_id, populate_existing=True)
        created = await resolve_active_ontology(db, project_id)
        if not created:
            await db.rollback()
            raise BadRequestException("未核实新建本体，请重新读取")
        ontology_id = created.id
    await db.commit()
    return BaseResponse.ok(data={**result, "success": True, "action": action,
                                 "project_id": project_id, "ontology_id": ontology_id})


@router.get("/{ontology_id}/mapping-diagnostic", response_model=BaseResponse,
            dependencies=[Depends(require_permission("ontology.view"))])
async def mapping_diagnostic(
    ontology_id: int, project_id: int, object_key: str | None = None,
    attribute_key: str | None = None, offset: int = 0, limit: int = 100,
    expected_revision: str | None = None,
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Inspect cached metadata in the active draft without source-value enrichment."""
    from services.active_ontology import resolve_active_ontology
    from services.gewu_mapping_contract import diagnose
    from services.gewu_native_mappings import load_snapshot

    await verify_project_access(project_id, current_user, db)
    active = await resolve_active_ontology(db, project_id)
    if active is None or active.id != ontology_id or active.status != "draft":
        raise BadRequestException("当前可编辑本体已变化，请重新读取")
    try:
        if offset > 0 and not expected_revision:
            raise ValueError("后续诊断页必须携带首屏版本，请重新读取")
        data = diagnose(await load_snapshot(db, project_id, ontology_id, user=current_user),
                        object_key=object_key, attribute_key=attribute_key, offset=offset, limit=limit)
        if expected_revision is not None and expected_revision != data["expected_revision"]:
            raise ValueError("诊断版本已变化，请从首屏重新读取")
    except ValueError as error:
        raise BadRequestException(str(error)) from error
    return BaseResponse.ok(data=data)


@router.post("/generate", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.generate"))])
async def generate_ontology(
    project_id: int,
    request: OntologyGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """创建本体建模 AI 工作台目标。

    本端点只创建统一 AI 工作台目标，由 Agent 根据 EntryEvent 依据和 Skill 说明自行规划。
    """
    await verify_project_access(project_id, current_user, db)
    if not request.datasource_ids:
        raise BadRequestException("至少需要选择一个数据源")

    for ds_id in request.datasource_ids:
        result = await db.execute(
            select(DataSource).where(
                DataSource.id == ds_id,
                DataSource.project_id == project_id
            )
        )
        if not result.scalar_one_or_none():
            raise NotFoundException("DataSource", ds_id)

    data = _build_workbench_target(
        project_id=project_id,
        intent="基于选定数据源进行本体建模",
        params={
            "datasource_ids": request.datasource_ids,
            "config": request.config or {},
        },
        source="ontology.generate_compat",
    )
    return BaseResponse.ok(message="本体建模已交由 AI 工作台执行", data=data)


@router.post("/assess", response_model=OntologyAssessResponse)
async def assess_ontology(
    project_id: int,
    request: OntologyAssessRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """清单评估"""
    project = await verify_project_access(project_id, current_user, db)

    # Get table schemas
    schemas = []
    for ds_id in request.datasource_ids:
        result = await db.execute(
            select(TableSchema)
            .join(DataSource)
            .where(DataSource.id == ds_id, DataSource.project_id == project_id)
        )
        schemas.extend(result.scalars().all())

    if not schemas:
        raise BadRequestException("No table schemas found")

    # Run assessment
    result = await ontology_service.assess_quality(schemas)

    return OntologyAssessResponse(**result)


@router.get(
    "/{ontology_id}",
    response_model=OntologyResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def get_ontology(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取本体模型详情"""
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(OntologyModel).where(
            OntologyModel.id == ontology_id,
            OntologyModel.project_id == project_id
        )
    )
    ontology = result.scalar_one_or_none()

    if not ontology:
        raise NotFoundException("OntologyModel", ontology_id)

    repo = OntologyRepository(db)
    await _ensure_structured_or_rollback(db, project_id=project_id, ontology_id=ontology.id, repo=repo)
    snapshot = await OntologySnapshotService(repo).export_snapshot(
        project_id=project_id,
        ontology_id=ontology.id,
        prepare_legacy=False,
        validate_relationships=False,
    )

    response_payload = {
        "id": ontology.id,
        "project_id": ontology.project_id,
        "namespace": ontology.namespace,
        "model_json": snapshot,
        "version": ontology.version,
        "status": ontology.status,
        "confidence": ontology.confidence,
        "created_at": ontology.created_at,
        "updated_at": ontology.updated_at,
    }
    return OntologyResponse.model_validate(response_payload)


@router.get("/{ontology_id}/structured/summary", response_model=BaseResponse)
async def get_ontology_structured_summary(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取结构化本体摘要。"""
    await verify_project_access(project_id, current_user, db)
    repo = OntologyRepository(db)
    await _ensure_structured_or_rollback(db, project_id=project_id, ontology_id=ontology_id, repo=repo)
    summary = await repo.get_model_summary(project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(data=summary)


@router.get("/{ontology_id}/structured/entities", response_model=BaseResponse)
async def search_ontology_structured_entities(
    project_id: int,
    ontology_id: int,
    q: str = "",
    domain_id: Optional[int] = None,
    quality_status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """分页检索结构化本体对象。"""
    await verify_project_access(project_id, current_user, db)
    repo = OntologyRepository(db)
    await _ensure_structured_or_rollback(db, project_id=project_id, ontology_id=ontology_id, repo=repo)
    data = await repo.search_entities(
        project_id=project_id,
        ontology_id=ontology_id,
        q=q,
        domain_id=domain_id,
        quality_status=quality_status,
        limit=limit,
        offset=offset,
    )
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/structured/domains", response_model=BaseResponse)
async def list_ontology_structured_domains(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取结构化本体业务域。"""
    await verify_project_access(project_id, current_user, db)
    repo = OntologyRepository(db)
    await _ensure_structured_or_rollback(db, project_id=project_id, ontology_id=ontology_id, repo=repo)
    data = await repo.list_domains(project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/structured/unassigned-entities", response_model=BaseResponse)
async def list_ontology_structured_unassigned_entities(
    project_id: int,
    ontology_id: int,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取结构化本体未分域对象。"""
    await verify_project_access(project_id, current_user, db)
    repo = OntologyRepository(db)
    await _ensure_structured_or_rollback(db, project_id=project_id, ontology_id=ontology_id, repo=repo)
    data = await repo.list_unassigned_entities(project_id=project_id, ontology_id=ontology_id, limit=limit)
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/structured/graph", response_model=BaseResponse)
async def get_ontology_structured_graph(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """导出结构化事实源生成的图谱 snapshot。"""
    await verify_project_access(project_id, current_user, db)
    repo = OntologyRepository(db)
    await _ensure_structured_or_rollback(db, project_id=project_id, ontology_id=ontology_id, repo=repo)
    snapshot = await repo.export_snapshot(project_id=project_id, ontology_id=ontology_id, prepare_legacy=False, validate_relationships=False)
    return BaseResponse.ok(data=snapshot)


@router.put("/{ontology_id}", response_model=OntologyResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def update_ontology(
    project_id: int,
    ontology_id: int,
    ontology_update: OntologyUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """更新本体模型"""
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)

    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)

    if ontology_update.namespace is not None:
        ontology.namespace = ontology_update.namespace
    if ontology_update.model_json is not None:
        snapshot = ontology_update.model_json.model_dump(mode="json", exclude_none=True)
        await OntologySnapshotService(OntologyRepository(db)).import_snapshot(
            project_id=project_id,
            ontology_id=ontology.id,
            snapshot=snapshot,
        )

    await db.commit()
    await db.refresh(ontology)

    return OntologyResponse.model_validate(ontology)


@router.get("/{ontology_id}/composition-drafts")
async def list_composition_drafts(
    project_id: int, ontology_id: int,
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Read saved intermediate-table lineage for the projection, in one metadata query."""
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    positions = await db.scalars(select(OntologyGraphLayout.node_positions).where(
        OntologyGraphLayout.project_id == project_id,
        OntologyGraphLayout.ontology_id == ontology_id,
        OntologyGraphLayout.view_key.startswith("manual-union-v1-"),
    ))
    plans = [nodes["union"] for nodes in positions if isinstance(nodes, dict) and isinstance(nodes.get("union"), dict)]
    return BaseResponse.ok(data={"plans": plans})


@router.put("/{ontology_id}/layout")
async def save_ontology_layout(
    project_id: int,
    ontology_id: int,
    layout: dict = Body(...),
    view_key: str = "default",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """保存本体图谱布局（节点位置+视口状态），不触发版本变更。

    用户 2026-11-25：新增 `view_key` 查询参数。本体画布有两种显示模式
    （关系图谱 / 业务流程），各自保存节点坐标与视图配置：
    关系图谱用 `default`，业务流程用 `process`。不传时仍是 `default`，
    与历史行为完全一致（老客户端不受影响）。
    """
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    repo = OntologyRepository(db)
    saved = await repo.save_graph_layout(
        project_id=project_id,
        ontology_id=ontology_id,
        layout=layout,
        view_key=(view_key or "default").strip() or "default",
    )
    await db.commit()

    return BaseResponse.ok(
        message="图谱布局已保存",
        data={"persisted": True, **saved},
    )


@router.get("/{ontology_id}/layout")
async def get_ontology_layout(
    project_id: int,
    ontology_id: int,
    view_key: str = "default",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """读取本体图谱布局（节点位置 + 视口）。

    用户 2026-09-29：此前只有 PUT 没有 GET，前端保存得再勤也读不回来，
    每次刷新都只能由布局算法重算 —— 这是"保存了却恢复不了"的根因。
    没保存过时返回空对象（前端据此走算法布局）。
    """
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    repo = OntologyRepository(db)
    layout = await repo.list_graph_layout(
        project_id=project_id,
        ontology_id=ontology_id,
        view_key=view_key or "default",
    )
    plan = (layout.get("nodes") or {}).get("union")
    if view_key.startswith("manual-union-v1-") and isinstance(plan, dict) and plan.get("target"):
        # The stored provenance and draft must agree. Names alone do not identify a snapshot.
        meta = TableSchema.semantic_metadata["composition"]
        candidates = (await db.execute(
            select(TableSchema.data_source_id, TableSchema.table_name, TableSchema.row_count, meta["plan"])
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == project_id, DataSource.type == "staging",
                   meta["ontology_id"].as_string() == str(ontology_id),
                   meta["view_key"].as_string() == view_key,
                   meta["target"].as_string() == plan.get("target"))
        )).all()
        layout["composition_snapshots"] = [
            {"datasource_id": ds, "table_name": table, "row_count": rows}
            for ds, table, rows, snapshot_plan in candidates if snapshot_plan == plan
        ]
    return BaseResponse.ok(data=layout)


@router.get("/modeling/tasks", response_model=BaseResponse)
async def list_modeling_tasks(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """列出项目的建模任务历史"""
    tasks = await ontology_service.list_modeling_tasks(project_id, db)
    return BaseResponse.ok(data=tasks)


@router.get("/modeling/tasks/{task_id}", response_model=BaseResponse)
async def get_modeling_task(
    task_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取本体建模任务状态"""
    task_info = await ontology_service.get_modeling_task_status(task_id, db)
    if not task_info:
        raise NotFoundException("ModelingTask", task_id)

    return BaseResponse.ok(data=task_info)

@router.post("/recognize-entities", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.generate"))])
async def recognize_entities(
    project_id: int,
    request: OntologyGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """创建“识别业务对象”AI 工作台目标；不再执行旧实体识别任务。"""
    await verify_project_access(project_id, current_user, db)
    if not request.datasource_ids:
        raise BadRequestException("至少需要选择一个数据源")

    for ds_id in request.datasource_ids:
        result = await db.execute(
            select(DataSource).where(DataSource.id == ds_id, DataSource.project_id == project_id)
        )
        if not result.scalar_one_or_none():
            raise NotFoundException("DataSource", ds_id)

    data = _build_workbench_target(
        project_id=project_id,
        intent="基于选定数据源识别本体业务对象和属性",
        params={
            "datasource_ids": request.datasource_ids,
            "config": request.config or {},
        },
        source="ontology.recognize_entities_compat",
    )
    return BaseResponse.ok(message="本体对象识别已交由 AI 工作台执行", data=data)

@router.post("/modeling/tasks/{task_id}/cancel")
async def cancel_modeling_task(
    task_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """取消本体建模任务"""
    result = await ontology_service.cancel_modeling_task(task_id)
    if not result:
        raise NotFoundException("ModelingTask", task_id)
    return BaseResponse.ok(message="建模任务已取消", data={"task_id": task_id})


@router.delete("/modeling/tasks/{task_id}")
async def delete_modeling_task(
    task_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """删除建模任务（仅已取消/失败/已完成的任务可删除）"""
    success = await ontology_service.delete_modeling_task(task_id)
    if not success:
        raise NotFoundException("ModelingTask", task_id)
    return BaseResponse.ok(message="建模任务已删除", data={"task_id": task_id})


@router.get("/modeling/status/{task_id}", response_model=BaseResponse)
async def get_modeling_status(
    task_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取建模进度（别名端点，兼容 CLAUDE.md 定义）"""
    task_info = await ontology_service.get_modeling_task_status(task_id, db)
    if not task_info:
        raise NotFoundException("ModelingTask", task_id)

    return BaseResponse.ok(data=task_info)


# ========== 本体类 CRUD ==========


@router.get("/{ontology_id}/quality-score")
async def get_quality_score(
    ontology_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """获取本体质量评分（优先从验证报告表读取，否则实时计算）"""
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)

    # 优先从 OntologyValidationReport 表读取已有报告
    try:
        from app.models import OntologyValidationReport
        from sqlalchemy import select
        result = await db.execute(
            select(OntologyValidationReport)
            .where(OntologyValidationReport.ontology_id == ontology_id)
            .order_by(OntologyValidationReport.created_at.desc())
            .limit(1)
        )
        report_record = result.scalar_one_or_none()
        if report_record:
            return BaseResponse(
                success=True,
                data={
                    "quality_score": round(report_record.quality_score, 1),
                    "passed_principles": len([
                        p for p in (report_record.principle_results or [])
                        if p.get("passed")
                    ]),
                    "total_principles": len(report_record.principle_results or []) or 12,
                    "scored_principles": sum(1 for item in (report_record.principle_results or []) if item.get("scored", True) and item.get("passed") is not None) if report_record.principle_results else 12,
                    "quality_level": report_record.quality_level or "unknown",
                    "quality_desc": _quality_level_desc(report_record.quality_level),
                    "issues": report_record.issues or [],
                    "warnings": [],
                    "suggestions": report_record.suggestions or [],
                    "ai_reasoning": report_record.ai_reasoning or "",
                    "checker_results": report_record.checker_results or [],
                    "source": "validation_report",
                }
            )
    except SQLAlchemyError:
        await db.rollback()
        logger.exception("Failed to load ontology validation report for ontology %s", ontology_id)
        raise
    except Exception:
        logger.exception("Failed to parse ontology validation report for ontology %s; falling back to live check", ontology_id)

    # 回退：实时计算（基于结构化事实源导出的只读快照）
    repo = OntologyRepository(db)
    model_json = await OntologySnapshotService(repo).export_snapshot(project_id=project_id, ontology_id=ontology.id)
    report = ontology_checker.get_validation_report(model_json)

    passed_count = report["passed_principles"]
    total_count = report["scored_principles"]
    quality_score = (passed_count / total_count) if total_count > 0 else 0

    if quality_score >= 0.9:
        quality_level = "excellent"
        quality_desc = "模型质量优秀"
    elif quality_score >= 0.75:
        quality_level = "good"
        quality_desc = "模型质量良好"
    elif quality_score >= 0.6:
        quality_level = "fair"
        quality_desc = "模型质量一般"
    else:
        quality_level = "poor"
        quality_desc = "模型质量较差"

    return BaseResponse(
        success=True,
        data={
            "quality_score": round(quality_score * 100, 1),
            "passed_principles": passed_count,
            "total_principles": report["total_principles"],
            "scored_principles": total_count,
            "quality_level": quality_level,
            "quality_desc": quality_desc,
            "issues": [e["message"] for e in report["errors"] if e["level"] == "error"],
            "warnings": [e["message"] for e in report["errors"] if e["level"] == "warning"],
            "governance_notes": [e["message"] for e in report["errors"] if e["principle"]["id"] == 9],
            "source": "realtime_check",
        }
    )


def _quality_level_desc(level: str) -> str:
    """质量等级描述映射"""
    return {
        "A": "模型质量优秀",
        "B": "模型质量良好",
        "C": "模型质量一般",
        "D": "模型质量较差",
        "excellent": "模型质量优秀",
        "good": "模型质量良好",
        "fair": "模型质量一般",
        "poor": "模型质量较差",
    }.get(level, "未评估")
