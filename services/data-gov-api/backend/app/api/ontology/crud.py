"""本体对象、属性、业务域结构化 CRUD 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, NotFoundException
from app.models import OntologyAttribute, OntologyEntity, User, AuditLog
from app.schemas import (
    OntologyAttributeCreate,
    OntologyAttributeResponse,
    OntologyAttributeUpdate,
    OntologyClassCreate,
    OntologyClassResponse,
    OntologyClassUpdate,
    OntologyDomainCreate,
    OntologyDomainResponse,
    OntologyDomainUpdate,
)
from app.schemas_base import BaseResponse
from services.manual_ontology_identity_validation import validate_manual_identity_rule
from services.ontology_repository import EntitySourceOriginError, OntologyRepository, validate_entity_source_origin
from services.ontology_technical_identity import ProjectionNameConflict, TechnicalIdentifierError, canonical_technical_key

from ._common import (
    _ensure_domain_edit_for_identifier,
    _ensure_draft_or_downgrade,
    _ensure_global_ontology_edit,
    _get_ontology_or_404,
    finalize_ontology_write,
    verify_project_access,
)
from .core import _ensure_structured_or_rollback

router = APIRouter()


class ManualIdentityRuleValidationRequest(OntologyClassUpdate):
    """Validate an explicit manual identity selection without persisting it."""

    identity_rule: dict


def _as_list(value):
    return value if isinstance(value, list) else ([] if value is None else [value])


def _identity_rule_from_source_refs(source_refs) -> dict:
    if isinstance(source_refs, dict):
        rule = source_refs.get("identity_rule")
        return dict(rule) if isinstance(rule, dict) else {}
    for ref in _as_list(source_refs):
        if isinstance(ref, dict) and isinstance(ref.get("identity_rule"), dict):
            return dict(ref["identity_rule"])
    return {}


async def _upsert_class_entities(repo: OntologyRepository, **kwargs):
    try:
        return await repo.upsert_entities(**kwargs)
    except ProjectionNameConflict as exc:
        raise BadRequestException(exc.as_detail()) from exc
    except EntitySourceOriginError as exc:
        raise BadRequestException({"code": exc.code, "message": str(exc)}) from exc
    except TechnicalIdentifierError as exc:
        raise BadRequestException(str(exc)) from exc


async def _upsert_class_attributes(repo: OntologyRepository, **kwargs):
    try:
        return await repo.upsert_attributes(**kwargs)
    except ProjectionNameConflict as exc:
        detail = exc.as_detail()
        detail['parameter'] = 'name'
        detail['next_action'] = f"将属性技术名改为 {detail['suggested_key']} 或其他可用名称，再保存。"
        detail['message'] = f"{exc.issue['message']} {detail['next_action']}"
        raise BadRequestException(detail) from exc


def _source_tables_from_refs(source_refs, identity_rule: dict) -> list[str]:
    tables: list[str] = []
    if identity_rule.get("primary_source_table"):
        tables.append(str(identity_rule["primary_source_table"]))
    refs = [source_refs] if isinstance(source_refs, dict) else _as_list(source_refs)
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        table_name = ref.get("table_name") or ref.get("table")
        if table_name:
            tables.append(str(table_name))
    return list(dict.fromkeys([item for item in tables if item]))


def _class_response(*, ontology_id: int, entity: dict, attributes: list[dict] | None = None) -> OntologyClassResponse:
    source_refs = entity.get("source_refs") or []
    identity_rule = entity.get('identity_rule') or _identity_rule_from_source_refs(source_refs)
    source_tables = _source_tables_from_refs(source_refs, identity_rule)
    primary_key_fields = [
        str(item).strip()
        for item in _as_list(identity_rule.get("source_key_fields"))
        if str(item or "").strip()
    ]
    return OntologyClassResponse(
        id=int(entity["id"]),
        ontology_id=ontology_id,
        class_name=entity.get("name_en") or entity.get("entity_key"),
        class_alias=entity.get("name_zh") or entity.get("entity_key"),
        entity_type=entity.get("entity_type") or "business_entity",
        domain=str(entity.get("domain_id") or ""),
        semantic_layer="",
        description=entity.get("description") or "",
        source_table=source_tables[0] if source_tables else "",
        source_tables=source_tables,
        source_fields=[],
        source_doc="",
        lineage=None,
        source_refs=source_refs if isinstance(source_refs, list) else [source_refs],
        identity_rule=identity_rule or None,
        primary_key=identity_rule or None,
        primary_key_fields=primary_key_fields,
        source_change_feedback=entity.get("source_change_feedback"),
        parent_class=None,
        governance_spec=entity.get("governance_spec") or {},
        attributes=attributes or entity.get("attributes") or [],
        ai_confidence=None,
        source_type="manual",
        created_at=entity.get("created_at"),
        updated_at=entity.get("updated_at") or entity.get("created_at"),
    )


def _attribute_response(*, class_id: int, attr: dict, invalidated_rule_versions: int = 0, auto_mapping_count: int = 0) -> OntologyAttributeResponse:
    source_refs = attr.get("source_field_refs") or {}
    source_ref = {}
    if isinstance(source_refs, dict) and isinstance(source_refs.get("fields"), list):
        source_ref = next(
            (item for item in source_refs["fields"] if isinstance(item, dict)),
            {},
        )
    elif isinstance(source_refs, dict):
        source_ref = source_refs
    return OntologyAttributeResponse(
        id=int(attr["id"]),
        class_id=int(class_id),
        name=attr.get("name_en") or attr.get("attr_key"),
        alias=attr.get("name_zh") or attr.get("attr_key"),
        type=attr.get("data_type") or "string",
        description=attr.get("description") or "",
        nullable=not bool(attr.get("required")),
        enabled=bool(attr.get("enabled", True)),
        is_primary_key=False,
        is_foreign_key=False,
        source_table=attr.get("source_table") or source_ref.get("table_name") or source_ref.get("table"),
        source_field=attr.get("source_field") or source_ref.get("field_name") or source_ref.get("field"),
        lineage=None,
        constraint_spec=attr.get("constraint_spec") or {},
        generation_spec=attr.get("generation_spec") or {},
        governance_spec=attr.get("governance_spec") or {},
        created_at=attr.get("created_at"),
        updated_at=attr.get("updated_at") or attr.get("created_at"),
        invalidated_rule_versions=invalidated_rule_versions,
        auto_mapping_count=auto_mapping_count,
    )


@router.get("/{ontology_id}/deletion-impact", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def get_ontology_deletion_impact(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除本体前的影响面：级联会带走什么、会显式清掉什么、什么会保留。只读。

    2026-10-09 用户要求「一键删除本体」必须先把影响面摆出来，因此前端确认框先调这里。
    """
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    from services.ontology_purge import collect_ontology_deletion_impact

    impact = await collect_ontology_deletion_impact(
        db, project_id=int(project_id), ontology_id=int(ontology_id)
    )
    return BaseResponse.ok(data=impact)


@router.get("/{ontology_id}/classes/{class_name}", response_model=OntologyClassResponse)
async def get_ontology_class(
    project_id: int,
    ontology_id: int,
    class_name: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    repo = OntologyRepository(db)
    await _ensure_structured_or_rollback(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        repo=repo,
    )
    entity = await repo._get_entity_by_key(ontology_id=ontology_id, entity_key=class_name)
    if entity is None or int(entity.project_id) != int(project_id):
        raise NotFoundException("OntologyClass", class_name)
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=entity.id)
    return _class_response(
        ontology_id=ontology_id,
        entity=detail,
        attributes=detail.get("attributes") or [],
    )


@router.post("/{ontology_id}/classes", response_model=OntologyClassResponse, dependencies=[Depends(require_permission("ontology.model.edit"))])
async def create_ontology_class(
    project_id: int,
    ontology_id: int,
    class_data: OntologyClassCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_domain_edit_for_identifier(db, current_user, project_id, class_data.domain)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)

    repo = OntologyRepository(db)
    # L0 契约：对象技术键收敛为全小写 snake_case；库内既有键保持原样
    existing_entity_keys = {
        str(key or "").strip()
        for (key,) in (
            await db.execute(
                select(OntologyEntity.entity_key).where(
                    OntologyEntity.project_id == int(project_id),
                    OntologyEntity.ontology_id == int(ontology_id),
                )
            )
        ).all()
        if str(key or "").strip()
    }
    entity_key = canonical_technical_key(
        class_data.class_name,
        existing_keys=existing_entity_keys,
    )
    await _upsert_class_entities(
        repo,
        project_id=project_id,
        ontology_id=ontology_id,
        entities=[
            {
                "entity_key": entity_key,
                "class_name": class_data.class_name,
                "class_alias": class_data.class_alias,
                "entity_type": class_data.entity_type,
                "domain": class_data.domain,
                "description": class_data.description,
                "source_tables": class_data.source_tables or ([class_data.source_table] if class_data.source_table else []),
                "source_refs": class_data.source_refs,
                "identity_rule": class_data.identity_rule,
                "governance_spec": class_data.governance_spec,
                "_replace_source_refs": "source_refs" in class_data.model_fields_set,
            }
        ],
    )
    await db.commit()
    await repo.upsert_deterministic_build_report(project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=(await repo._get_entity_by_key(ontology_id=ontology_id, entity_key=entity_key)).id)
    return _class_response(ontology_id=ontology_id, entity=detail, attributes=detail.get("attributes") or [])


@router.post(
    "/{ontology_id}/classes/{class_name}/identity-impact",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def preview_class_identity_impact(
    project_id: int,
    ontology_id: int,
    class_name: str,
    class_update: OntologyClassUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from services.modeling_identity_feedback import preview_identity_edits

    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    await _ensure_domain_edit_for_identifier(
        db, current_user, project_id, class_update.domain
    )
    item = {
        **class_update.model_dump(exclude_unset=True),
        "entity_key": class_name,
        "_replace_source_refs": "source_refs" in class_update.model_fields_set,
    }
    from .identity_edit_confirmation import present_identity_edit

    try:
        validate_entity_source_origin(item)
        feedback = await preview_identity_edits(db, project_id, ontology_id, [item])
    except EntitySourceOriginError as exc:
        raise BadRequestException({"code": exc.code, "message": str(exc)}) from exc
    return BaseResponse.ok(
        data=present_identity_edit(feedback, project_id, current_user.id)
    )


@router.put(
    "/{ontology_id}/classes/{class_name}",
    response_model=OntologyClassResponse,
    dependencies=[Depends(require_permission("ontology.model.edit"))],
)
async def update_ontology_class(
    project_id: int,
    ontology_id: int,
    class_name: str,
    class_update: OntologyClassUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    await _ensure_domain_edit_for_identifier(
        db, current_user, project_id, class_update.domain
    )

    repo = OntologyRepository(db)
    existing = await repo._get_entity_by_key(
        ontology_id=ontology_id, entity_key=class_name
    )
    if not existing:
        raise NotFoundException("OntologyClass", class_name)
    item = {
        "entity_key": existing.entity_key,
        "class_name": existing.name_en,
        "class_alias": class_update.class_alias,
        **(
            {"entity_type": class_update.entity_type}
            if "entity_type" in class_update.model_fields_set
            else {}
        ),
        "domain": class_update.domain,
        "description": class_update.description,
        "source_tables": class_update.source_tables
        or ([class_update.source_table] if class_update.source_table else None),
        "source_refs": class_update.source_refs,
        "identity_rule": class_update.identity_rule,
        **(
            {"governance_spec": class_update.governance_spec}
            if "governance_spec" in class_update.model_fields_set
            else {}
        ),
        "_replace_source_refs": "source_refs" in class_update.model_fields_set,
    }
    if {
        "identity_rule",
        "source_refs",
        "source_table",
        "source_tables",
    } & class_update.model_fields_set:
        from services.modeling_operation_feedback import lock_modeling_write
        from services.modeling_identity_feedback import preview_identity_edits
        from .identity_edit_confirmation import require_identity_edit

        await lock_modeling_write(db, project_id, ontology_id)
        try:
            validate_entity_source_origin(item)
            feedback = await preview_identity_edits(db, project_id, ontology_id, [item])
        except EntitySourceOriginError as exc:
            raise BadRequestException({"code": exc.code, "message": str(exc)}) from exc
        require_identity_edit(feedback, project_id, current_user.id, class_update)
    if ontology.status != "draft":
        _ensure_draft_or_downgrade(ontology)
    result = await _upsert_class_entities(
        repo,
        project_id=project_id, ontology_id=ontology_id, entities=[item]
    )
    # 2026-10-15（用户拍板「按你的建议全部整改」）：**改了对象身份就把引用它的关系端点表达式一起对齐**。
    # 关系端点的 `from/to_id_expression` 必须复用对象当前身份规则（写入门禁同一判据）；这里是"事后改身份"
    # 最容易发生的入口（对象编辑里改唯一标识），不在这一步对齐，就会悬空到发布检查报
    # `relationship_endpoint_identity_mismatch` 并阻断发布，而用户对着"编辑关系"根本不知道该改什么。
    if "identity_rule" in class_update.model_fields_set and class_update.identity_rule:
        try:
            from services.relationship_identity_alignment import (
                align_relationship_identity_expressions,
            )

            await align_relationship_identity_expressions(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
            )
        except Exception as exc:  # noqa: BLE001 - 对齐失败不阻断对象保存，如实记日志
            import logging

            logging.getLogger(__name__).warning(
                "对象保存后的关系端点表达式对齐失败（对象已保存）：project=%s ontology=%s class=%s error=%s",
                project_id,
                ontology_id,
                class_name,
                exc,
            )
    await db.commit()
    await repo.upsert_deterministic_build_report(project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=existing.id)
    return _class_response(ontology_id=ontology_id, entity={
        **detail, "source_change_feedback": (result or {}).get("source_change_feedback"),
    }, attributes=detail.get("attributes") or [])


@router.post("/identity-rule/validate", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.model.edit"))])
async def validate_project_ontology_identity_rule(
    project_id: int,
    request: ManualIdentityRuleValidationRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """校验一条尚未落库的对象身份规则（项目级，object 名可还不存在）。

    校验只依赖 `identity_rule` + `source_refs` 与项目受控样本，不读本体模型；
    而 1:1 直映建模的首次写入场景里项目可能一个本体工作副本都还没有（写入侧
    会懒创建），此时 `{ontology_id}/classes/...` 路径无从取值。因此身份样本校验
    提供这条项目级入口，与写入侧「按项目解析/创建工作副本」的口径一致。
    """
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    result = await validate_manual_identity_rule(
        db,
        project_id=project_id,
        identity_rule=request.identity_rule,
        source_refs=request.source_refs or [],
    )
    return BaseResponse.ok(message="对象身份规则校验完成", data=result)


@router.post("/{ontology_id}/classes/{class_name}/identity-rule/validate", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.model.edit"))])
async def validate_manual_ontology_identity_rule(
    project_id: int,
    ontology_id: int,
    class_name: str,
    request: ManualIdentityRuleValidationRequest,
    persist: bool = True,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Check a manually configured identity against its declared source only.

    `persist=True`（默认）时把结论写回对象的身份规则
    （`source_refs[].identity_rule.sample_validation`）：唯一率/空值率/扫描范围是可复用依据，
    推荐、治理面与审计都要能回看（目标 ⑦，2026-10-10）。
    样本校验**不是保存门禁**，失败结论也照样落库（status=blocked + issues），
    供人判断"是数据问题还是规则问题"。
    """
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    result = await validate_manual_identity_rule(
        db,
        project_id=project_id,
        identity_rule=request.identity_rule,
        source_refs=request.source_refs or [],
    )
    if persist:
        from services.manual_ontology_identity_validation import (
            persist_identity_sample_validation,
        )

        persisted = await persist_identity_sample_validation(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            class_name=str(class_name),
            validation_result=result,
        )
        if persisted.get("persisted"):
            await db.commit()
        result = {**result, "persistence": persisted}
    return BaseResponse.ok(message="对象身份规则校验完成", data=result)


@router.delete("/{ontology_id}/classes/{class_name}", dependencies=[Depends(require_permission("ontology.edit"))])
async def delete_ontology_class(
    project_id: int,
    ontology_id: int,
    class_name: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)
    repo = OntologyRepository(db)
    existing = await repo._get_entity_by_key(ontology_id=ontology_id, entity_key=class_name)
    if not existing:
        raise NotFoundException("OntologyClass", class_name)
    await _ensure_domain_edit_for_identifier(db, current_user, project_id, str(existing.domain_id or ""))
    result = await repo.delete_entity(project_id=project_id, ontology_id=ontology_id, entity_key=class_name)
    await db.commit()
    await repo.upsert_deterministic_build_report(project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    return BaseResponse.ok(message="本体类已删除", data=result)


@router.post("/{ontology_id}/classes/{class_name}/attributes", response_model=OntologyAttributeResponse, dependencies=[Depends(require_permission("ontology.model.edit"))])
async def create_ontology_attribute(
    project_id: int,
    ontology_id: int,
    class_name: str,
    attr_data: OntologyAttributeCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)
    repo = OntologyRepository(db)
    entity = await repo._get_entity_by_key(ontology_id=ontology_id, entity_key=class_name)
    if not entity:
        raise NotFoundException("OntologyClass", class_name)
    # L0 契约：属性技术键收敛为全小写 snake_case 并避开跨库保留字；既有键保持原样
    existing_attr_keys = {
        str(key or "").strip()
        for (key,) in (
            await db.execute(
                select(OntologyAttribute.attr_key).where(
                    OntologyAttribute.ontology_id == int(ontology_id),
                    OntologyAttribute.entity_id == entity.id,
                )
            )
        ).all()
        if str(key or "").strip()
    }
    attr_key = canonical_technical_key(
        attr_data.name,
        existing_keys=existing_attr_keys,
        avoid_reserved=True,
    )
    await _upsert_class_attributes(
        repo, project_id=project_id,
        ontology_id=ontology_id,
        attributes=[{
            "entity_key": entity.entity_key,
            "attr_key": attr_key,
            "name": attr_data.name,
            "name_en": attr_data.name,
            "name_zh": attr_data.alias,
            "type": attr_data.type,
            "description": attr_data.description,
            "required": not attr_data.nullable,
            "constraint_spec": attr_data.constraint_spec,
            "generation_spec": attr_data.generation_spec,
            "governance_spec": attr_data.governance_spec,
            "enabled": attr_data.enabled,
            "source_field_refs": {"table_name": attr_data.source_table, "field_name": attr_data.source_field},
        }],
    )
    await db.commit()
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=entity.id)
    # upsert 会按业务名/技术名去重：同中文名再提交时命中既有行，attr_key 可能
    # 与本次提交的规范键不同。优先按提交键匹配，回退按中文业务名（去重契约）匹配，
    # 再回退按英文名匹配，避免对提交键做 next() 抛 StopIteration。
    attr = next(
        (
            item
            for item in detail["attributes"]
            if item["attr_key"] == attr_key
            or item.get("name_zh") == attr_data.alias
            or item.get("name_en") == attr_data.name
        ),
        None,
    )
    if not attr:
        raise NotFoundException("OntologyAttribute", attr_data.name)
    await finalize_ontology_write(db, project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=entity.id)
    attr = next(
        (
            item
            for item in detail["attributes"]
            if item["attr_key"] == attr_key
            or item.get("name_zh") == attr_data.alias
            or item.get("name_en") == attr_data.name
        ),
        None,
    )
    if not attr:
        raise NotFoundException("OntologyAttribute", attr_data.name)
    return _attribute_response(class_id=entity.id, attr=attr)


@router.put("/{ontology_id}/classes/{class_name}/attributes/{attr_name}", response_model=OntologyAttributeResponse, dependencies=[Depends(require_permission("ontology.model.edit"))])
async def update_ontology_attribute(
    project_id: int,
    ontology_id: int,
    class_name: str,
    attr_name: str,
    attr_update: OntologyAttributeUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    if attr_update.deleted:
        # 属性删除必须走 DELETE（会清理依赖的字段映射与映射规则并触发收尾）。
        # 显式报错而不是忽略这个标记：否则调用方会以为删掉了，实际只是原样更新了一次。
        raise BadRequestException(
            "删除本体属性请调用 DELETE /v1/ontology/{ontology_id}/classes/{class_name}"
            f"/attributes/{attr_name}（PUT 只更新属性字段，不接受删除标记）"
        )
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)
    repo = OntologyRepository(db)
    entity = await repo._get_entity_by_key(ontology_id=ontology_id, entity_key=class_name)
    if not entity:
        raise NotFoundException("OntologyClass", class_name)
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=entity.id)
    existing_attr = next(
        (item for item in detail["attributes"] if item["attr_key"] == attr_name),
        None,
    )
    if not existing_attr:
        raise NotFoundException("OntologyAttribute", attr_name)

    # Source mappings are owned by the mapping workspace; attribute edits retain them verbatim.
    upsert_result = await _upsert_class_attributes(
        repo, project_id=project_id,
        ontology_id=ontology_id,
        attributes=[{
            "entity_key": entity.entity_key,
            "attr_key": attr_name,
            "_identity_metadata_edit": True,
            "name": existing_attr.get("name_en") or attr_name,
            "alias": attr_update.alias if attr_update.alias is not None else existing_attr.get("name_zh"),
            "type": attr_update.type if attr_update.type is not None else existing_attr.get("data_type"),
            "description": (
                attr_update.description
                if attr_update.description is not None
                else existing_attr.get("description")
            ),
            "required": (
                not attr_update.nullable
                if attr_update.nullable is not None
                else bool(existing_attr.get("required"))
            ),
            "enabled": (
                attr_update.enabled
                if attr_update.enabled is not None
                else bool(existing_attr.get("enabled", True))
            ),
            "constraint_spec": (
                attr_update.constraint_spec
                if attr_update.constraint_spec is not None
                else existing_attr.get("constraint_spec") or {}
            ),
            "generation_spec": (
                attr_update.generation_spec
                if attr_update.generation_spec is not None
                else existing_attr.get("generation_spec") or {}
            ),
            "governance_spec": (
                attr_update.governance_spec
                if "governance_spec" in attr_update.model_fields_set
                else existing_attr.get("governance_spec") or {}
            ),
            # 本接口只编辑属性元信息；来源由映射入口维护，不能把已失效的旧来源当作新绑定重验。
            # 省略来源键会保留原声明及其待处理问题，不会自动重绑或伪造映射有效。
            "mapping_status": existing_attr.get("mapping_status") or "unmapped",
            "quality_status": existing_attr.get("quality_status") or "draft",
        }],
    )
    await db.commit()
    await finalize_ontology_write(db, project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    invalidated_rule_versions = int((upsert_result or {}).get("invalidated_rule_versions") or 0)
    auto_mapping_count = int((upsert_result or {}).get("auto_mapping_count") or 0)
    detail = await repo.get_entity_detail(project_id=project_id, entity_id=entity.id)
    attr = next((item for item in detail["attributes"] if item["attr_key"] == attr_name), None)
    if not attr:
        raise NotFoundException("OntologyAttribute", attr_name)
    return _attribute_response(
        class_id=entity.id,
        attr=attr,
        invalidated_rule_versions=invalidated_rule_versions,
        auto_mapping_count=auto_mapping_count,
    )


@router.delete("/{ontology_id}/classes/{class_name}/attributes/{attr_name}", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def delete_ontology_attribute(
    project_id: int,
    ontology_id: int,
    class_name: str,
    attr_name: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    repo = OntologyRepository(db)
    result = await repo.delete_attribute(project_id=project_id, ontology_id=ontology_id, entity_key=class_name, attr_key=attr_name)
    if not result.get("deleted"):
        raise NotFoundException("OntologyAttribute", attr_name)
    await db.commit()
    await finalize_ontology_write(db, project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    return BaseResponse.ok(message="本体属性已删除", data=result)


@router.post("/{ontology_id}/domains", response_model=OntologyDomainResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def create_ontology_domain(
    project_id: int,
    ontology_id: int,
    domain_data: OntologyDomainCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    repo = OntologyRepository(db)
    domain_key = domain_data.domain_key or domain_data.name
    await repo.upsert_domains(project_id=project_id, ontology_id=ontology_id, domains=[{
        "domain_key": domain_key,
        "name_zh": domain_data.name,
        "name_en": domain_key,
        "parent_domain_id": domain_data.parent_domain_id,
        "color": domain_data.color,
        "description": domain_data.description,
    }])
    await db.commit()
    await repo.upsert_deterministic_build_report(project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    domains = await repo.list_domains(project_id=project_id, ontology_id=ontology_id)
    domain = next(item for item in domains["items"] if item["domain_key"] == domain_key)
    return OntologyDomainResponse(
        id=domain["id"],
        ontology_id=ontology_id,
        domain_key=domain.get("domain_key") or domain_key,
        name=domain["name_zh"],
        color=domain["color"] or "#6366f1",
        description=domain.get("description"),
        parent_domain_id=domain.get("parent_domain_id"),
        parent_domain_key=domain.get("parent_domain_key"),
        created_at=(await _get_ontology_or_404(db, project_id, ontology_id)).created_at,
    )


@router.put("/{ontology_id}/domains/{domain_id}", response_model=OntologyDomainResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def update_ontology_domain(
    project_id: int,
    ontology_id: int,
    domain_id: str,
    domain_data: OntologyDomainUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    repo = OntologyRepository(db)
    domains = await repo.list_domains(project_id=project_id, ontology_id=ontology_id)
    existing = next((item for item in domains["items"] if str(item["id"]) == str(domain_id) or item["domain_key"] == domain_id), None)
    if not existing:
        raise BadRequestException(f"Domain with id {domain_id} not found")
    domain_payload = {
        "domain_key": existing["domain_key"],
        "name_zh": domain_data.name,
        "color": domain_data.color,
        "description": domain_data.description,
    }
    # Omitted means keep the existing hierarchy; an explicit empty value makes
    # the business domain a top-level domain.
    if "parent_domain_id" in domain_data.model_fields_set:
        domain_payload["parent_domain_id"] = domain_data.parent_domain_id
    await repo.upsert_domains(project_id=project_id, ontology_id=ontology_id, domains=[domain_payload])
    await db.commit()
    await repo.upsert_deterministic_build_report(project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    updated = next(item for item in (await repo.list_domains(project_id=project_id, ontology_id=ontology_id))["items"] if item["domain_key"] == existing["domain_key"])
    return OntologyDomainResponse(
        id=updated["id"],
        ontology_id=ontology_id,
        domain_key=updated.get("domain_key") or existing["domain_key"],
        name=updated["name_zh"],
        color=updated["color"] or "#6366f1",
        description=updated.get("description"),
        parent_domain_id=updated.get("parent_domain_id"),
        parent_domain_key=updated.get("parent_domain_key"),
        created_at=(await _get_ontology_or_404(db, project_id, ontology_id)).created_at,
    )


@router.delete("/{ontology_id}/domains/{domain_id}", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def delete_ontology_domain(
    project_id: int,
    ontology_id: int,
    domain_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    repo = OntologyRepository(db)
    result = await repo.delete_domain(project_id=project_id, ontology_id=ontology_id, domain_key=domain_id)
    if result.get("blocked_reason") == "domain_has_entities":
        raise BadRequestException(f"Cannot delete domain: it still has {result.get('entity_count')} classes assigned")
    if not result.get("deleted"):
        raise BadRequestException(f"Domain with id {domain_id} not found")
    await db.commit()
    await repo.upsert_deterministic_build_report(project_id=project_id, ontology_id=ontology_id)
    await db.commit()
    return BaseResponse.ok(message="Domain deleted successfully", data=result)


class BatchDeleteAttributeRef(BaseModel):
    entity_key: str
    attr_key: str


class OntologyBatchDeletePayload(BaseModel):
    entity_keys: list[str] = Field(default_factory=list)
    attribute_refs: list[BatchDeleteAttributeRef] = Field(default_factory=list)
    domain_keys: list[str] = Field(default_factory=list)
    relationship_keys: list[str] = Field(default_factory=list)


@router.post("/{ontology_id}/batch-delete", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def batch_delete_ontology(
    project_id: int,
    ontology_id: int,
    payload: OntologyBatchDeletePayload,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量删除本体对象、属性、业务域、关系（工作台资源树批量操作）。"""
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    if ontology.status not in ["draft"]:
        _ensure_draft_or_downgrade(ontology)
    repo = OntologyRepository(db)
    # 删除顺序：对象（级联清理关系/字段映射）→ 属性 → 关系 → 域（域下对象已清空才可删）。
    summary = {"entities": 0, "attributes": 0, "domains": 0, "relationships": 0}
    blocked: list[dict] = []
    for entity_key in payload.entity_keys:
        result = await repo.delete_entity(project_id=project_id, ontology_id=ontology_id, entity_key=entity_key)
        summary["entities"] += int(result.get("deleted") or 0)
    for ref in payload.attribute_refs:
        result = await repo.delete_attribute(
            project_id=project_id, ontology_id=ontology_id, entity_key=ref.entity_key, attr_key=ref.attr_key
        )
        summary["attributes"] += int(result.get("deleted") or 0)
    for relationship_key in payload.relationship_keys:
        result = await repo.delete_relationship(
            project_id=project_id, ontology_id=ontology_id, relationship_key=relationship_key
        )
        summary["relationships"] += int(result.get("deleted") or 0)
    for domain_key in payload.domain_keys:
        result = await repo.delete_domain(project_id=project_id, ontology_id=ontology_id, domain_key=domain_key)
        if result.get("blocked_reason") == "domain_has_entities":
            blocked.append({
                "kind": "domain",
                "key": domain_key,
                "reason": "domain_has_entities",
                "message": f"业务域「{domain_key}」下仍有对象，已跳过删除",
            })
            continue
        summary["domains"] += int(result.get("deleted") or 0)
    # 治理侧手动批量删除也要留变更集，便于在「本体变更历史」里追溯谁在何时删了什么。
    await repo.create_change_set(
        project_id=project_id,
        ontology_id=ontology_id,
        change_type="manual_delete",
        summary=(
            f"批量删除本体：对象 {summary['entities']} 个、属性 {summary['attributes']} 个、"
            f"业务域 {summary['domains']} 个、关系 {summary['relationships']} 个"
        ),
        change_payload={
            "entity_keys": payload.entity_keys,
            "attribute_refs": [ref.model_dump() for ref in payload.attribute_refs],
            "domain_keys": payload.domain_keys,
            "relationship_keys": payload.relationship_keys,
            "blocked": blocked,
        },
        created_by=current_user.id,
    )
    await db.commit()
    return BaseResponse.ok(
        message="批量删除完成",
        data={
            "deleted": summary,
            "blocked": blocked,
            "refresh_events": ["refresh_ontology", "refresh_mapping"],
        },
    )


@router.post("/{ontology_id}/mapping-rules/delete-all", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def delete_all_ontology_mapping_rules(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除当前本体的全部映射规则（字段映射 / 数据映射 / 规则画布版本）。"""
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion

    result = await db.execute(
        delete(OntologyMappingRuleVersion).where(OntologyMappingRuleVersion.ontology_id == ontology_id)
    )
    repo = OntologyRepository(db)
    await repo.create_change_set(
        project_id=project_id,
        ontology_id=ontology_id,
        change_type="manual_delete",
        summary=f"删除全部映射规则（{result.rowcount or 0} 条）",
        change_payload={"mapping_rules_deleted": result.rowcount or 0},
        created_by=current_user.id,
    )
    await db.commit()
    return BaseResponse.ok(
        message="全部映射规则已删除",
        data={"deleted": result.rowcount or 0, "refresh_events": ["refresh_mapping"]},
    )


@router.delete("/{ontology_id}", response_model=BaseResponse, dependencies=[Depends(require_permission("ontology.edit"))])
async def delete_ontology_model(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除整个本体模型（级联删除对象、属性、业务域、关系、映射规则等）。

    2026-10-09 起在删行之前先跑 `services.ontology_purge`：把 `ON DELETE SET NULL`
    的隐式残留（字段建模建议、本体质量校验报告、建模会话、只挂在 source_ref JSON 里的
    治理质量问题）显式清掉，避免「重新建模」时读到上个本体的旧结论。
    """
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    from services.ontology_purge import purge_ontology_dependents

    cleanup = await purge_ontology_dependents(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        user_id=current_user.id,
    )
    # 删除整个模型会级联清掉 OntologyChangeSet（ontology_id CASCADE），
    # 因此这里的留痕走独立审计日志，保证「谁在何时删了本体」始终可追溯。
    db.add(AuditLog(
        user_id=current_user.id,
        action="ontology.delete",
        module="ontology",
        resource_type="OntologyModel",
        resource_id=ontology_id,
        new_value={
            "project_id": project_id,
            "namespace": ontology.namespace,
            "status": ontology.status,
            "dependents_cleanup": cleanup,
        },
    ))
    await db.delete(ontology)
    await db.commit()
    return BaseResponse.ok(
        message="本体模型已删除",
        data={
            "deleted": 1,
            "cleanup": cleanup,
            "refresh_events": ["refresh_ontology", "refresh_mapping", "refresh_datasources"],
        },
    )
