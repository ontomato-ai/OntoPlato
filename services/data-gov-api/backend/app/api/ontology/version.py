"""本体建模版本快照路由。"""

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException
from app.models import (
    DataSource,
    SchemaSnapshot,
    SourceDataRevision,
    TableSchema,
    User,
)
from app.models.api_source_sync import ApiSourceResourceBinding
from app.schemas import OntologyResponse
from app.schemas_base import BaseResponse
from services.ontology_version_service import (
    OntologyVersionService,
    build_structure_change_intents,
    build_version_diff,
    serialize_version_record,
)
from services.ontology_repository import OntologyRepository
from services.ontology_version_read_freshness import mark_unproven_freshness, read_fingerprint
from services.release_validation_service import (
    build_schema_context_fingerprint,
    build_data_context_fingerprint,
    build_table_schema_fingerprint,
    build_version_freshness,
    # 第 7 维「本体结构」指纹（2026-09-30）
    build_ontology_context_fingerprint,
    coerce_positive_int,
    resolve_current_llm_runtime_fingerprint,
    resolve_current_prompt_fingerprint,
    resolve_current_target_context,
)

from ._common import (
    _ensure_global_ontology_edit,
    _get_ontology_or_404,
    verify_project_access,
)

router = APIRouter()


def _table_schema_fingerprint(columns: Any) -> str:
    return build_table_schema_fingerprint(columns)


async def _current_source_schema_fingerprint(
    db: AsyncSession,
    *,
    project_id: int,
    release_manifest: dict[str, Any],
) -> str | None:
    nested_manifest = release_manifest.get("mapping_snapshot")
    nested_manifest = nested_manifest if isinstance(nested_manifest, dict) else {}
    rollback_source = release_manifest.get("rollback_source_manifest")
    rollback_source = rollback_source if isinstance(rollback_source, dict) else {}
    rollback_nested = rollback_source.get("mapping_snapshot")
    rollback_nested = rollback_nested if isinstance(rollback_nested, dict) else {}
    source_refs = release_manifest.get("source_schema_refs")
    if not isinstance(source_refs, list) or not source_refs:
        source_refs = (
            nested_manifest.get("source_schema_refs")
            or nested_manifest.get("sources")
            or rollback_source.get("source_schema_refs")
            or rollback_nested.get("source_schema_refs")
            or rollback_nested.get("sources")
            or []
        )
    refs = [
        dict(item)
        for item in source_refs
        if isinstance(item, dict) and (
            str(item.get("schema_fingerprint") or "").strip()
            or item.get("datasource_id") is not None
            or str(item.get("table_name") or item.get("table_ref") or "").strip()
            or isinstance(item.get("source_ref"), dict)
        )
    ]
    if not refs:
        return None
    datasource_ids = sorted({
        value
        for item in refs
        for value in [coerce_positive_int(item.get("datasource_id"))]
        if value is not None
    })
    binding_ids = sorted({
        value
        for item in refs
        for value in [coerce_positive_int(
            (item.get("source_ref") or {}).get("resource_binding_id")
            if isinstance(item.get("source_ref"), dict)
            else None
        )]
        if value is not None
    })
    bindings: dict[int, ApiSourceResourceBinding] = {}
    if binding_ids:
        rows = await db.execute(
            select(ApiSourceResourceBinding).where(
                ApiSourceResourceBinding.project_id == int(project_id),
                ApiSourceResourceBinding.id.in_(binding_ids),
            )
        )
        bindings = {int(item.id): item for item in rows.scalars().all()}
    schemas: dict[tuple[int, str], TableSchema] = {}
    if datasource_ids:
        rows = await db.execute(
            select(TableSchema)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(
                DataSource.project_id == int(project_id),
                TableSchema.data_source_id.in_(datasource_ids),
            )
        )
        for item in rows.scalars().all():
            schemas[(int(item.data_source_id), str(item.table_name or "").strip().lower())] = item
            if str(item.table_ref or "").strip():
                schemas[(int(item.data_source_id), str(item.table_ref).strip().lower())] = item

    snapshot_fingerprints: dict[int, str] = {}
    if datasource_ids:
        snapshot_rows = await db.execute(
            select(SchemaSnapshot)
            .where(
                SchemaSnapshot.data_source_id.in_(datasource_ids),
                SchemaSnapshot.status == "accepted",
            )
            .order_by(SchemaSnapshot.id.desc())
        )
        for item in snapshot_rows.scalars().all():
            value = str(getattr(item, "fingerprint", "") or "").strip()
            if value:
                snapshot_fingerprints.setdefault(int(item.data_source_id), value)

    current_refs = []
    for ref in refs:
        # Legacy manifests did not capture a schema fingerprint.  Do not
        # compare a newly computed value against an absent historical fact.
        bound_fingerprint = str(ref.get("schema_fingerprint") or "").strip()
        if not bound_fingerprint:
            continue
        source_ref = ref.get("source_ref") if isinstance(ref.get("source_ref"), dict) else {}
        binding_id = coerce_positive_int(source_ref.get("resource_binding_id")) or 0
        binding = bindings.get(binding_id)
        datasource_id = coerce_positive_int(ref.get("datasource_id")) or 0
        table_name = str(ref.get("table_name") or ref.get("table_ref") or "").strip()
        fingerprint = str(getattr(binding, "schema_fingerprint", "") or "").strip()
        if not fingerprint:
            # 与发布侧同口径：优先用该数据源最新 accepted SchemaSnapshot 的指纹，
            # 没有快照才退回 TableSchema.columns 计算（两处口径不一致会误报「来源结构变化」）。
            schema = schemas.get((datasource_id, table_name.lower()))
            fingerprint = (
                snapshot_fingerprints.get(datasource_id)
                or (_table_schema_fingerprint(schema.columns) if schema is not None else "missing")
            )
        current_refs.append({
            "datasource_id": datasource_id or None,
            "table_name": table_name or None,
            "schema_fingerprint": fingerprint,
        })
    return build_schema_context_fingerprint(current_refs)


async def _current_source_data_fingerprint(
    db: AsyncSession,
    *,
    project_id: int,
    release_manifest: dict[str, Any],
) -> str | None:
    source_refs = release_manifest.get("source_schema_refs")
    if not isinstance(source_refs, list) or not source_refs:
        mapping_snapshot = release_manifest.get("mapping_snapshot")
        mapping_snapshot = mapping_snapshot if isinstance(mapping_snapshot, dict) else {}
        source_refs = mapping_snapshot.get("source_schema_refs") or mapping_snapshot.get("sources") or []
    datasource_ids = sorted({
        int(item.get("datasource_id"))
        for item in source_refs
        if isinstance(item, dict) and str(item.get("datasource_id") or "").isdigit() and int(item.get("datasource_id")) > 0
    })
    if not datasource_ids:
        return None
    execute = getattr(db, "execute", None)
    if not callable(execute):
        return None
    rows = await execute(
        select(SourceDataRevision)
        .where(
            SourceDataRevision.project_id == int(project_id),
            SourceDataRevision.datasource_id.in_(datasource_ids),
            SourceDataRevision.status == "accepted",
        )
        .order_by(SourceDataRevision.id.desc())
    )
    latest = {}
    for row in rows.scalars().all():
        latest.setdefault(int(row.datasource_id), row)
    current_refs = []
    for item in source_refs:
        if not isinstance(item, dict):
            continue
        datasource_id = int(item.get("datasource_id") or 0)
        revision = latest.get(datasource_id)
        if revision is None:
            # 不能把不完整来源集合的聚合指纹当作当前完整证据。
            return None
        current_refs.append({
            "datasource_id": datasource_id,
            "table_name": item.get("table_name") or item.get("table_ref"),
            "data_revision_id": revision.id,
            "data_fingerprint": revision.content_fingerprint,
        })
    return build_data_context_fingerprint(current_refs) or None


async def _working_mapping_manifest(db: AsyncSession, *, project_id: int, ontology_id: int, snapshot: dict) -> dict[str, Any]:
    """Use the same saved definitions, executable rule versions and schema references as publication."""
    from app.schemas.field_mapping import MappingDefinition, mapping_definition_is_inactive
    from app.services.ontology_mapping_service import ontology_mapping_service as mappings
    from app.services.ontology_mapping.publishing import _mapping_rule_ir_hash

    data = await OntologyRepository(db).list_field_mappings(
        project_id=project_id, ontology_id=ontology_id, prepare_legacy=False,
    )
    definitions = [MappingDefinition.model_validate(item).model_dump(exclude_none=True)
                   for item in data.get("mapping_definitions") or []]
    active = await mappings._attach_latest_mapping_rule_ir(
        db, project_id=project_id, ontology_id=ontology_id,
        definitions=[item for item in definitions if not mapping_definition_is_inactive(item)],
    )
    rules = []
    for rule in mappings._build_runtime_mapping_snapshot(active)["rules"]:
        if rule.get("rule_version_id") is not None:
            rules.append({**rule, "ir_hash": _mapping_rule_ir_hash(rule)})
    try:
        sources = await mappings._build_publication_source_scans(
            db, project_id=project_id, definitions=active, ontology_snapshot=snapshot, blockers_out=[],
        )
    except ValueError:
        # The release collector also leaves unresolved source scans out of the executable manifest.
        sources = []
    return {"definitions": definitions, "rules": rules, "sources": sources}


def _release_mapping_manifest(release_manifest: Any) -> dict[str, list[dict[str, Any]]]:
    """Project a release manifest without dropping its nested mapping snapshot."""

    manifest = release_manifest if isinstance(release_manifest, dict) else {}
    nested = manifest.get("mapping_snapshot")
    nested = nested if isinstance(nested, dict) else {}

    def _items(*values: Any) -> list[dict[str, Any]]:
        for value in values:
            if isinstance(value, list) and value:
                return [dict(item) for item in value if isinstance(item, dict)]
        for value in values:
            if isinstance(value, list):
                return [dict(item) for item in value if isinstance(item, dict)]
        return []

    return {
        "definitions": _items(
            manifest.get("mapping_definitions"),
            nested.get("mapping_definitions"),
        ) + _items(manifest.get("inactive_mapping_definitions")),
        "rules": _items(
            manifest.get("mapping_rule_versions"),
            manifest.get("mapping_rules"),
            nested.get("rules"),
            nested.get("mapping_rule_versions"),
        ),
        "sources": _items(
            manifest.get("source_schema_refs"),
            nested.get("source_schema_refs"),
            nested.get("sources"),
        ),
    }


@router.get("/{ontology_id}/versions")
async def list_ontology_versions(
    project_id: int,
    ontology_id: int,
    include_checkpoints: bool = Query(
        False,
        description="是否同时查看回退记录；默认只显示已固化版本",
    ),
    include_manifest: bool = Query(
        False,
        description="是否返回完整发布清单；默认折叠映射明细，避免大项目版本历史响应过大",
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前本体的不可变历史快照。"""
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    # 用户 2026-09-30：第 7 维「本体结构」——把**当前**本体指纹喂给 freshness，
    # 这样 AI/人工改完本体（属性/关系/身份规则）后，历史版本的结论会被判为 stale（并给出原因），
    # 而不是继续显示"新鲜"。老版本没记录 bound ⇒ 只标 unproven_dimensions，不追溯阻断。
    current_ontology_fingerprint = build_ontology_context_fingerprint(ontology)
    service = OntologyVersionService(db)
    published_versions = await service.list_published_releases(ontology_id=ontology_id)
    include_checkpoints = include_checkpoints is True
    versions = (
        await service.list_snapshots(ontology_id=ontology_id)
        if include_checkpoints
        else published_versions
    )
    current_version_id = published_versions[0].id if published_versions else None
    # 预览指纹包含源样本与可执行规则；fingerprint-only 仍会读取数据。
    # 现有持久化快照没有可验证的当前输入绑定，不能把最近快照冒充当前值。
    # 完整预览和真实发布检查继续按需执行，元数据列表只报告证据缺失。
    unavailable = {"data_preview": "preview_input_binding_unavailable"}
    current_target, target_error = await read_fingerprint(
        db, resolve_current_target_context, project_id=project_id,
    )
    current_target = current_target if isinstance(current_target, dict) else {}
    current_target_hash = str(current_target.get("fingerprint") or "").strip() or None
    if target_error or current_target.get("unavailable") or not current_target_hash:
        unavailable["target_context"] = target_error or "current_target_context_unavailable"
    current_llm_runtime_fingerprint, llm_error = await read_fingerprint(
        db, resolve_current_llm_runtime_fingerprint,
    )
    current_prompt_fingerprint, prompt_error = await read_fingerprint(
        db, resolve_current_prompt_fingerprint, project_id=project_id,
    )
    if llm_error or not current_llm_runtime_fingerprint:
        unavailable["llm_runtime"] = llm_error or "current_llm_runtime_unavailable"
    if prompt_error or not current_prompt_fingerprint:
        unavailable["prompt"] = prompt_error or "current_prompt_unavailable"
    payload = []
    for item in versions:
        manifest = item.release_manifest if isinstance(item.release_manifest, dict) else {}
        item_unavailable = dict(unavailable)
        resolved_schema_fingerprint, schema_error = await read_fingerprint(
            db, _current_source_schema_fingerprint,
            project_id=project_id, release_manifest=manifest,
        )
        resolved_data_fingerprint, data_error = await read_fingerprint(
            db, _current_source_data_fingerprint,
            project_id=project_id, release_manifest=manifest,
        )
        if schema_error or not resolved_schema_fingerprint:
            item_unavailable["source_schema"] = schema_error or "current_source_schema_unavailable"
        if data_error or not resolved_data_fingerprint:
            item_unavailable["source_data"] = data_error or "current_source_data_unavailable"
        if not current_ontology_fingerprint:
            item_unavailable["ontology_structure"] = "current_ontology_unavailable"
        freshness = build_version_freshness(
            item,
            current_schema_fingerprint=resolved_schema_fingerprint,
            current_data_fingerprint=resolved_data_fingerprint,
            current_target_hash=current_target_hash,
            current_preview_fingerprint=None,
            current_llm_runtime_fingerprint=current_llm_runtime_fingerprint,
            current_prompt_fingerprint=current_prompt_fingerprint,
            # 第 7 维：本体结构（见上面 build_ontology_context_fingerprint 的说明）
            current_ontology_fingerprint=current_ontology_fingerprint,
        )
        payload.append(serialize_version_record(
            item,
            current_version_id=current_version_id,
            freshness=mark_unproven_freshness(freshness, item_unavailable),
            include_release_manifest=include_manifest,
        ))
    return BaseResponse.ok(
        message="本体版本快照已查询",
        data=payload,
    )


@router.get("/{ontology_id}/versions/{version_id}")
async def get_ontology_version_snapshot(
    project_id: int,
    ontology_id: int,
    version_id: int,
    include_checkpoints: bool = Query(
        False,
        description="是否允许读取回退记录；默认只允许已固化版本",
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取一个已固化版本的只读本体快照。"""
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    service = OntologyVersionService(db)
    record = await (
        service.get_snapshot(ontology_id=ontology_id, version_id=version_id)
        if include_checkpoints is True
        else service.get_published_release(ontology_id=ontology_id, version_id=version_id)
    )
    payload = serialize_version_record(record, current_version_id=None)
    payload["snapshot"] = record.model_snapshot if isinstance(record.model_snapshot, dict) else {}
    payload["release_manifest"] = (
        record.release_manifest
        if isinstance(record.release_manifest, dict)
        else {}
    )
    return BaseResponse.ok(message="本体版本快照已查询", data=payload)


@router.post("/{ontology_id}/rollback")
async def rollback_ontology(
    project_id: int,
    ontology_id: int,
    target_version: Optional[str] = Query(None, description="目标版本号，如 v1.0"),
    target_version_id: Optional[int] = Query(None, description="目标版本快照 ID，优先于 target_version"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """将当前结构化本体恢复到指定版本快照。"""
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)

    if target_version_id is None and not str(target_version or "").strip():
        raise BadRequestException("恢复操作必须明确选择要恢复的已固化版本")

    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    service = OntologyVersionService(db)
    target = await service.get_published_release(
        ontology_id=ontology.id,
        version_id=target_version_id,
        version=target_version,
    )

    original_version = ontology.version
    rollback_record = await service.rollback_to_snapshot(
        project_id=project_id,
        ontology=ontology,
        record=target,
        user_id=current_user.id,
    )
    await db.commit()
    await db.refresh(ontology)

    return BaseResponse.ok(
        message="本体已恢复到指定版本快照",
        data={
            "ontology": OntologyResponse.model_validate(ontology).model_dump(),
            "ontology_id": ontology.id,
            "rolled_back_from": original_version,
            "rolled_back_to": target.version,
            "source_version_id": target.id,
            "rollback_version_id": rollback_record.id,
            "status": ontology.status,
        },
    )


@router.get("/{ontology_id}/diff")
async def diff_ontology(
    project_id: int,
    ontology_id: int,
    base_version: Optional[str] = Query(
        None,
        description="基准历史版本号；与 compare_version 一起使用可比较两个历史版本",
    ),
    base_version_id: Optional[int] = Query(
        None,
        description="基准历史版本快照 ID；与 compare_version_id 一起使用",
    ),
    compare_version: Optional[str] = Query(None, description="对比版本号，如 v2.0"),
    compare_version_id: Optional[int] = Query(None, description="对比版本快照 ID，优先于 compare_version"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """对比当前草稿与历史版本，或比较两个历史版本。"""
    await verify_project_access(project_id, current_user, db)

    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    service = OntologyVersionService(db)
    resolved_ontology_id = int(ontology_id)
    resolved_base_version = base_version if isinstance(base_version, str) else None
    resolved_compare_version = compare_version if isinstance(compare_version, str) else None
    resolved_base_version_id = base_version_id if isinstance(base_version_id, int) else None
    resolved_compare_version_id = compare_version_id if isinstance(compare_version_id, int) else None
    version_to_version = resolved_base_version_id is not None or bool(resolved_base_version)
    if version_to_version and resolved_compare_version_id is None and not resolved_compare_version:
        raise BadRequestException(
            "历史版本对比必须同时提供 base_version_id/base_version 与 compare_version_id/compare_version"
        )

    if version_to_version:
        base_record = await service.get_published_release(
            ontology_id=resolved_ontology_id,
            version_id=resolved_base_version_id,
            version=resolved_base_version,
        )
        compare_record = await service.get_published_release(
            ontology_id=resolved_ontology_id,
            version_id=resolved_compare_version_id,
            version=resolved_compare_version,
        )
        current_json = dict(base_record.model_snapshot or {})
        current_release_manifest = (
            base_record.release_manifest
            if isinstance(base_record.release_manifest, dict)
            else {}
        )
        current_json["mapping_manifest"] = _release_mapping_manifest(current_release_manifest)
        if current_release_manifest.get("release_quality_status") is not None:
            current_json["release_quality_status"] = current_release_manifest.get("release_quality_status")
    else:
        current_json = await service.snapshot_service.export_snapshot(project_id=project_id, ontology_id=ontology.id)
        current_json["mapping_manifest"] = await _working_mapping_manifest(
            db, project_id=project_id, ontology_id=ontology.id, snapshot=current_json,
        )
        compare_record = await service.get_published_release(
            ontology_id=resolved_ontology_id,
            version_id=resolved_compare_version_id,
            version=resolved_compare_version,
        )
    compare_json = dict(compare_record.model_snapshot or {})
    release_manifest = compare_record.release_manifest if isinstance(compare_record.release_manifest, dict) else {}
    compare_json["mapping_manifest"] = _release_mapping_manifest(release_manifest)
    if version_to_version and release_manifest.get("release_quality_status") is not None:
        compare_json["release_quality_status"] = release_manifest.get("release_quality_status")
    elif not version_to_version:
        # A working draft has no formal release verdict to compare.
        compare_json.pop("release_quality_status", None)
    diff = (
        build_version_diff(compare_json, current_json)
        if version_to_version
        else build_version_diff(current_json, compare_json)
    )
    is_same = not any(
        diff["changes"][group][kind]
        for group in (
            "domains",
            "classes",
            "attributes",
            "attribute_constraints",
            "relationships",
            "mapping_definitions",
            "mapping_rules",
            "source_schema",
            "release_quality",
        )
        for kind in ("added", "removed", "modified")
    )
    structure_changes = build_structure_change_intents(current_json, compare_json)
    return BaseResponse.ok(
        message="本体版本差异已计算",
        data={
            "source_ontology_id": ontology.id,
            "target_version_id": compare_record.id,
            "source_version": base_record.version if version_to_version else ontology.version,
            "target_version": compare_record.version,
            "comparison_mode": "version_to_version" if version_to_version else "working_copy_to_version",
            "base_version_id": base_record.id if version_to_version else None,
            "compare_version_id": compare_record.id,
            "is_same": is_same,
            "structure_changes": structure_changes,
            **diff,
        },
    )

