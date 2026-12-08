"""本体模型导出路由。

把本体模型序列化为可交换的定义文件（对象、属性、关系、动作、数据来源与映射），
支持 JSON 单文件与 ZIP 导出包两种格式。
"""

from __future__ import annotations

import json
from contextlib import aclosing
from typing import Literal
from secrets import token_urlsafe
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, get_db
from app.exceptions import ConflictException
from app.deps import get_current_user, require_permission
from app.models import DataSource, OntologyEntity, OntologyMappingBundle, OntologyRevision, OntologyVersion, User
from services.ontology_export_service import (
    build_export_artifacts,
    build_export_xlsx,
    build_export_zip,
)
from services.ontology_repository import OntologyRepository
from services.ndjson_stream import ndjson_chunks
from services.lineage_export_service import build_lineage_spec, iter_instance_lineage

from ._common import _get_ontology_or_404, verify_project_access

router = APIRouter()

EXPORT_FORMAT = Literal["json", "zip", "xlsx"]

_LINEAGE_SPEC_EXTENSION = ".lineage-spec.json"
_LINEAGE_INSTANCE_EXTENSION = ".lineage-instances.ndjson"

_CONTENT_TYPES: dict[str, str] = {
    "json": "application/json; charset=utf-8",
    "zip": "application/zip",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

_EXTENSIONS: dict[str, str] = {
    "json": ".json",
    "zip": ".zip",
    "xlsx": ".xlsx",
}


def _safe_filename(ontology_id: int, namespace: str, fmt: str) -> str:
    safe_ns = str(namespace or "").strip().replace("/", "-").replace("\\", "-") or "ontology"
    return f"{safe_ns}-{ontology_id}-ontology{_EXTENSIONS.get(fmt, '.zip')}"


def _safe_lineage_filename(ontology_id: int, namespace: str, extension: str) -> str:
    safe_ns = str(namespace or "").strip().replace("/", "-").replace("\\", "-") or "ontology"
    return f"{safe_ns}-{ontology_id}{extension}"


async def _lineage_context(*, project_id: int, ontology_id: int, db: AsyncSession):
    from services.ontology_version_service import OntologyVersionService

    version = await OntologyVersionService(db).get_latest_published_release(ontology_id=ontology_id)
    if not version or not version.semantic_revision_id or not version.mapping_bundle_id:
        raise ConflictException("请先发布含语义修订与映射包的正式版本，再导出第三方血缘。")
    binding = (await db.execute(select(OntologyRevision, OntologyMappingBundle).join(
        OntologyMappingBundle, OntologyMappingBundle.semantic_revision_id == OntologyRevision.id
    ).where(OntologyRevision.project_id == project_id, OntologyRevision.ontology_id == ontology_id,
            OntologyRevision.id == version.semantic_revision_id, OntologyMappingBundle.project_id == project_id,
            OntologyMappingBundle.ontology_id == ontology_id, OntologyMappingBundle.id == version.mapping_bundle_id))).one_or_none()
    if not binding:
        raise ConflictException("该版本缺少匹配的冻结修订或映射包，请重新发布。")
    revision, bundle = binding
    manifest = bundle.manifest or {}
    rules = {str(row.get("mapping_definition_id") or row.get("id")): row
             for row in (manifest.get("mapping_snapshot") or {}).get("rules", [])}
    definitions = []
    for definition in manifest.get("mapping_definitions", []):
        key = str(definition.get("id") or definition.get("mapping_definition_id") or definition.get("mapping_key") or "")
        rule = rules.get(key, {})
        definitions.append({**definition, "mapping_key": key, "mapping_ir": rule.get("mapping_ir") or {},
                            "rule_version_id": rule.get("rule_version_id"), "status": rule.get("status") or definition.get("status")})
    from services.object_identity_stability import identity_contract_snapshot
    datasource_ids = {int(item.get("source", {}).get("datasource_id")) for item in definitions
                      if isinstance(item.get("source"), dict) and item["source"].get("datasource_id")}
    datasource_ids.update(
        int(contract["datasource_id"])
        for contract in identity_contract_snapshot(revision.snapshot or {}).values()
        if str(contract.get("datasource_id") or "").isdigit()
    )
    datasource_names = {}
    if datasource_ids:
        rows = (await db.execute(select(DataSource.id, DataSource.name).where(
            DataSource.project_id == project_id, DataSource.id.in_(datasource_ids)))).all()
        datasource_names = {int(row.id): str(row.name or "") for row in rows}
    from services.identity_rekey import execution_identity_binding
    jobs, generation = await execution_identity_binding(
        db, project_id, ontology_id, revision.id, revision.snapshot, version.change_details or {})
    snapshot = {**revision.snapshot, "identity_alias_jobs": jobs, "release_version": version.version, "mapping_bundle_hash": bundle.content_hash,
                **({"identity_rebuild_namespace": generation} if generation else {}),
                "semantic_revision_hash": revision.content_hash}
    return snapshot, definitions, datasource_names, version


@router.get(
    "/{ontology_id}/lineage/spec",
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def export_lineage_spec(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    snapshot, mapping_definitions, datasource_names, latest_version = await _lineage_context(
        project_id=project_id,
        ontology_id=ontology_id,
        db=db,
    )
    payload = build_lineage_spec(
        project_id=project_id,
        ontology_id=ontology_id,
        snapshot=snapshot,
        mapping_definitions=mapping_definitions,
        datasource_names=datasource_names,
        semantic_revision_id=latest_version.semantic_revision_id if latest_version else None,
        mapping_bundle_id=latest_version.mapping_bundle_id if latest_version else None,
    )
    content = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    filename = _safe_lineage_filename(ontology_id, snapshot.get("namespace") or ontology.namespace, _LINEAGE_SPEC_EXTENSION)
    return Response(
        content=content,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _ticket_store():
    from redis.asyncio import Redis
    from app.config import settings
    return Redis.from_url(settings.REDIS_URL, decode_responses=True, socket_timeout=3)


@router.post("/{ontology_id}/lineage/instances/ticket")
async def prepare_lineage_download(project_id: int, ontology_id: int,
                                   current_user: User = Depends(require_permission("ontology.view")),
                                   db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    snapshot, _, _, version = await _lineage_context(project_id=project_id, ontology_id=ontology_id, db=db)
    from services.lineage_export_service import check_instance_lineage_sources
    await check_instance_lineage_sources(db, project_id=project_id, snapshot=snapshot, version=version.version)
    ticket = token_urlsafe(32)
    key = f"lineage-download:{project_id}:{ontology_id}:{ticket}"
    async with _ticket_store() as store:
        await store.set(key, json.dumps([current_user.id, current_user.token_version, version.id]), ex=90)
    return {"ticket": ticket}


@router.post("/{ontology_id}/lineage/instances/file")
async def consume_lineage_download(request: Request, project_id: int, ontology_id: int,
                                   ticket: str = Form(min_length=43, max_length=43),
                                   db: AsyncSession = Depends(get_db)):
    from app.exceptions import UnauthorizedException
    from app.services.authz.constants import ACTIVE_USER_STATUSES
    async with _ticket_store() as store:
        binding = await store.getdel(f"lineage-download:{project_id}:{ontology_id}:{ticket}")
    if not binding:
        raise UnauthorizedException("下载凭证已过期或已使用，请重新点击下载。")
    uid, token_version, version_id = json.loads(binding)
    user = await db.get(User, uid)
    if not user or user.status not in ACTIVE_USER_STATUSES or user.token_version != token_version:
        raise UnauthorizedException("登录状态已变更，请重新登录后下载。")
    await require_permission("ontology.view")(request, user, db)
    return await _instance_lineage_response(project_id, ontology_id, 0, 1000, user, db, version_id)


@router.get(
    "/{ontology_id}/lineage/instances",
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def export_instance_lineage(
    project_id: int,
    ontology_id: int,
    instance_limit: int = Query(default=0, ge=0),
    batch_size: int = Query(default=1000, ge=100, le=5000),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await _instance_lineage_response(project_id, ontology_id, instance_limit, batch_size, current_user, db)


async def _instance_lineage_response(project_id, ontology_id, instance_limit, batch_size, current_user, db,
                                     prepared_version_id=None):
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    snapshot, mapping_definitions, datasource_names, latest_version = await _lineage_context(
        project_id=project_id,
        ontology_id=ontology_id,
        db=db,
    )

    if prepared_version_id is not None and prepared_version_id != latest_version.id:
        raise ConflictException("正式版本已更新，请重新点击下载。")

    spec = build_lineage_spec(project_id=project_id, ontology_id=ontology_id, snapshot=snapshot,
                              mapping_definitions=mapping_definitions, datasource_names=datasource_names,
                              semantic_revision_id=latest_version.semantic_revision_id,
                              mapping_bundle_id=latest_version.mapping_bundle_id)

    from services.lineage_export_service import check_instance_lineage_sources
    if prepared_version_id is None:
        await check_instance_lineage_sources(db, project_id=project_id, snapshot=snapshot, version=latest_version.version)

    async def rows():
        async with AsyncSessionLocal() as stream_db:
            await stream_db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            records = iter_instance_lineage(
                stream_db, project_id=project_id, ontology_id=ontology_id, snapshot=snapshot,
                datasource_names=datasource_names, limit_per_object=instance_limit, batch_size=batch_size,
                binding={"semantic_revision_id": spec["semantic_revision_id"], "mapping_bundle_id": spec["mapping_bundle_id"],
                         "spec_checksum": spec["checksum"], "release_version": latest_version.version},
            )
            async with aclosing(records):
                async for chunk in ndjson_chunks(records):
                    yield chunk

    filename = _safe_lineage_filename(ontology_id, snapshot.get("namespace") or ontology.namespace, _LINEAGE_INSTANCE_EXTENSION)
    return StreamingResponse(
        rows(),
        media_type="application/x-ndjson; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=instances.ndjson; filename*=UTF-8''{quote(filename, safe='')}",
                 "Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/{ontology_id}/export",
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def export_ontology(
    project_id: int,
    ontology_id: int,
    format: EXPORT_FORMAT = Query(default="zip", description="导出格式：json | zip | xlsx"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """导出本体模型定义。

    - **json**：单文件本体定义清单（对象/属性/关系/动作/数据类型/中英文注释/
      数据来源表字段/映射关系，内置字段说明 fieldGlossary），便于程序/AI 解析。
    - **xlsx**：多 Sheet 的 Excel 表格（说明/对象/属性/关系/动作/函数/映射），便于人阅读。
    - **zip** ：上述 JSON + Excel + 全量结构化快照 + 使用说明 README 的完整导出包。
    """
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)

    repo = OntologyRepository(db)
    # 确保遗留 JSON 本体已导入结构化事实源并持久化（与 core.get_ontology_structured_graph 一致）
    structured = await repo.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
    if not structured.get("skipped"):
        await db.commit()
    snapshot = await repo.export_snapshot(project_id=project_id, ontology_id=ontology_id, prepare_legacy=False)
    mapping_data = await repo.list_field_mappings(project_id=project_id, ontology_id=ontology_id, prepare_legacy=False)
    mapping_definitions = mapping_data.get("mapping_definitions") or []

    # 富化上下文：对象类型（entity_type）与数据源名称，让导出清单自描述、可独立阅读。
    entity_rows = (await db.execute(
        select(OntologyEntity.entity_key, OntologyEntity.entity_type).where(
            OntologyEntity.ontology_id == ontology_id
        )
    )).all()
    entity_types = {str(row.entity_key): str(row.entity_type or "") for row in entity_rows if row.entity_key}

    datasource_ids = {
        int(item["source"]["datasource_id"])
        for item in mapping_definitions
        if isinstance(item, dict)
        and isinstance(item.get("source"), dict)
        and item["source"].get("datasource_id") not in (None, "")
    }
    datasource_names: dict[int, str] = {}
    if datasource_ids:
        datasource_rows = (await db.execute(
            select(DataSource.id, DataSource.name).where(
                DataSource.project_id == project_id,
                DataSource.id.in_(datasource_ids),
            )
        )).all()
        datasource_names = {int(row.id): str(row.name or "") for row in datasource_rows}

    filename = _safe_filename(ontology_id, snapshot.get("namespace") or ontology.namespace, format)

    if format == "zip":
        content = build_export_zip(
            snapshot,
            mapping_definitions,
            entity_types=entity_types,
            datasource_names=datasource_names,
        )
    elif format == "xlsx":
        content = build_export_xlsx(
            snapshot,
            mapping_definitions,
            entity_types=entity_types,
            datasource_names=datasource_names,
        )
    else:
        artifacts = build_export_artifacts(
            snapshot,
            mapping_definitions,
            entity_types=entity_types,
            datasource_names=datasource_names,
        )
        content = artifacts["ontology-manifest.json"].encode("utf-8")

    return Response(
        content=content,
        media_type=_CONTENT_TYPES.get(format, "application/json"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


__all__ = ["router"]
