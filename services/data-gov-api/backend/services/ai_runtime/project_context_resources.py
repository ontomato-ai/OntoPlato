"""Project-scoped resources that can be mentioned in AI chat."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import String, case, cast, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    AnalyticsSemanticAsset,
    ArtifactBundle,
    ArtifactItem,
    DataSource,
    File,
    OntologyAttribute,
    OntologyEntity,
    OntologyRelationship,
)
from app.models.business_question import BusinessQuestion
from app.models.ai_runtime import ConversationSession
from app.models.knowledge_v2 import (
    KnowledgeEvidence,
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeSource,
    KnowledgeTerm,
)
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion


DEFAULT_RESOURCE_TYPES = {
    "skill",
    "file",
    "artifact",
    "datasource",
    "ontology_object",
    "ontology_attribute",
    "ontology_relationship",
    "knowledge_object",
    "knowledge_term",
    "knowledge_rule",
    "knowledge_relation",
    "knowledge_flow",
    "source_material",
    "mapping_rule",
    "business_question",
    "analytics_semantic",
}

RESOURCE_TYPE_PRIORITY = (
    "skill",
    "file",
    "artifact",
    "datasource",
    "source_material",
    "ontology_object",
    "ontology_attribute",
    "ontology_relationship",
    "knowledge_object",
    "knowledge_term",
    "knowledge_rule",
    "knowledge_relation",
    "knowledge_flow",
    "mapping_rule",
    "business_question",
    "analytics_semantic",
)

_ARTIFACT_FILE_MODULES = {"workspace_output", "workspace_script"}

# 平台级 Skill 数量远超普通项目资源（当前 30+），且不属于某个项目；
# @ 引用时必须完整可见，不能套用项目资源的每类上限被挤占。
_SKILL_LIMIT = 100


def _text(value: Any) -> str:
    return str(value or "").strip()


def _isoformat(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _file_is_artifact(item: File) -> bool:
    metadata = item.extra_data if isinstance(item.extra_data, dict) else {}
    resource_kind = _text(
        metadata.get("resource_kind")
        or metadata.get("kind")
        or metadata.get("source_kind")
    ).lower()
    return (
        _text(item.module).lower() in _ARTIFACT_FILE_MODULES
        or _text(item.entity_type).lower() == "artifact"
        or resource_kind in {"artifact", "generated_artifact", "ai_generated"}
    )


def _artifact_file_name(item: ArtifactItem) -> str:
    summary = item.inline_summary if isinstance(item.inline_summary, dict) else {}
    explicit = _text(summary.get("file_name") or summary.get("filename"))
    if explicit:
        return PurePosixPath(explicit.replace("\\", "/")).name
    storage_name = PurePosixPath(_text(item.storage_uri).replace("\\", "/")).name
    if storage_name:
        return storage_name
    return f"{item.artifact_type or 'artifact'}-{item.id}"


def _matches_query(*values: Any, query: str) -> bool:
    if not query:
        return True
    needle = query.lower()
    return any(needle in _text(value).lower() for value in values)


def _entity_display_name(entity: Any) -> str:
    if entity is None:
        return ""
    return _text(getattr(entity, "name_zh", "") or getattr(entity, "name_en", "") or getattr(entity, "entity_key", ""))


def _mapping_target_labels(nodes: Any) -> list[str]:
    """从映射规则节点里提取「对象.属性」可读标签，避免只显示无意义的 mapping_definition_id。"""
    labels: list[str] = []
    seen: set[str] = set()
    for node in nodes or []:
        if _text(getattr(node, "node_type", "")) != "output":
            continue
        target_ref = getattr(node, "target_ref", None)
        if not isinstance(target_ref, dict):
            continue
        entity = _text(
            target_ref.get("entity_key")
            or target_ref.get("class_name")
            or target_ref.get("className")
            or target_ref.get("target_class")
        )
        attribute = _text(
            target_ref.get("attribute_key")
            or target_ref.get("attribute_name")
            or target_ref.get("attributeName")
        )
        if not entity:
            continue
        label = f"{entity}.{attribute}" if attribute else entity
        if label in seen:
            continue
        seen.add(label)
        labels.append(label)
    return labels


def _resource(
    *,
    resource_type: str,
    resource_id: Any,
    label: str,
    subtitle: str = "",
    metadata: dict[str, Any] | None = None,
    capabilities: list[str] | None = None,
) -> dict[str, Any]:
    canonical_id = str(resource_id)
    return {
        "type": resource_type,
        "id": canonical_id,
        "resource_key": f"{resource_type}:{canonical_id}",
        "label": label,
        "title": label,
        "subtitle": subtitle,
        "description": subtitle,
        "metadata": metadata or {},
        "capabilities": list(capabilities or ["reference"]),
    }


def _value_contains_query(value: Any, query: str) -> bool:
    if not query:
        return False
    if isinstance(value, dict):
        return any(_value_contains_query(item, query) for item in value.values())
    if isinstance(value, list):
        return any(_value_contains_query(item, query) for item in value)
    return query in _text(value).lower()


def _resource_match_score(item: dict[str, Any], query: str) -> int:
    if not query:
        return 0
    label = _text(item.get("label") or item.get("title")).lower()
    resource_id = _text(item.get("id")).lower()
    subtitle = _text(item.get("subtitle") or item.get("description")).lower()
    resource_type = _text(item.get("type")).lower()
    if label == query:
        return 120
    if label.startswith(query):
        return 100
    if query in label:
        return 90
    if resource_id == query:
        return 80
    if resource_id.startswith(query):
        return 70
    if query in resource_id:
        return 60
    if query in subtitle:
        return 40
    if query in resource_type:
        return 30
    if _value_contains_query(item.get("metadata") or {}, query):
        return 20
    return 1


def _per_type_limit(resource_type: str, limit_per_type: int) -> int:
    if resource_type == "skill":
        return _SKILL_LIMIT
    return limit_per_type


def _select_result_resources(
    resources: list[dict[str, Any]],
    *,
    query: str,
    selected_types: set[str],
    limit_per_type: int,
    truncate: bool = True,
) -> list[dict[str, Any]]:
    unique_resources: list[dict[str, Any]] = []
    seen: set[str] = set()
    type_counts: dict[str, int] = {}
    for item in resources:
        key = f"{item['type']}:{item['id']}"
        if key in seen:
            continue
        resource_type = str(item["type"])
        if type_counts.get(resource_type, 0) >= _per_type_limit(resource_type, limit_per_type):
            continue
        seen.add(key)
        type_counts[resource_type] = type_counts.get(resource_type, 0) + 1
        unique_resources.append(item)

    result_limit = max(limit_per_type * 4, 24)
    if query:
        unique_resources.sort(
            key=lambda item: _resource_match_score(item, query),
            reverse=True,
        )
        return unique_resources[:result_limit] if truncate else unique_resources

    # Skill 是平台级资产，不受「项目资源轮询」挤占：始终完整展示，
    # 其余类型按优先级轮询，最多再补 result_limit 个非 Skill 资源。
    skills = [item for item in unique_resources if item["type"] == "skill"]
    others = [item for item in unique_resources if item["type"] != "skill"]
    buckets = {
        resource_type: [
            item for item in others if item["type"] == resource_type
        ]
        for resource_type in RESOURCE_TYPE_PRIORITY
        if resource_type in selected_types and resource_type != "skill"
    }
    selected: list[dict[str, Any]] = list(skills)
    offset = 0
    while True:
        added = False
        for resource_type in RESOURCE_TYPE_PRIORITY:
            bucket = buckets.get(resource_type) or []
            if offset >= len(bucket):
                continue
            selected.append(bucket[offset])
            added = True
            if truncate and (len(selected) - len(skills)) >= result_limit:
                break
        if not added:
            break
        if truncate and (len(selected) - len(skills)) >= result_limit:
            break
        offset += 1
    return selected


def _source_material_file_id(source: KnowledgeSource) -> str | None:
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    nested_file = metadata.get("file") if isinstance(metadata.get("file"), dict) else {}
    value = metadata.get("file_id") or nested_file.get("file_id")
    return _text(value) or None


def _source_material_chunk_count(source: KnowledgeSource) -> int:
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    document_metadata = metadata.get("document_metadata") if isinstance(metadata.get("document_metadata"), dict) else {}
    for value in (metadata.get("chunk_count"), document_metadata.get("chunk_count")):
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            continue
    chunks = metadata.get("chunks") if isinstance(metadata.get("chunks"), list) else []
    return len(chunks) or (1 if _text(source.content) else 0)


async def _extraction_counts_by_source(
    db: AsyncSession,
    source_ids: list[int],
) -> dict[int, dict[str, int]]:
    """按 source_id 分组统计从各原始资料中抽出的结构化知识素材数量。"""
    if not source_ids:
        return {}
    rows = (
        await db.execute(
            select(
                KnowledgeEvidence.source_id,
                KnowledgeEvidence.knowledge_type,
                func.count(func.distinct(KnowledgeEvidence.knowledge_id)),
            )
            .where(
                KnowledgeEvidence.source_id.in_(source_ids),
            )
            .group_by(KnowledgeEvidence.source_id, KnowledgeEvidence.knowledge_type)
        )
    ).all()
    type_key_map = {
        "object": "objects_count",
        "term": "terms_count",
        "rule": "rules_count",
        "relation": "relations_count",
        "flow": "flows_count",
    }
    result: dict[int, dict[str, int]] = {}
    for source_id, knowledge_type, count in rows:
        bucket = result.setdefault(int(source_id), {})
        key = type_key_map.get(str(knowledge_type or ""))
        if key:
            bucket[key] = int(count or 0)
    return result


async def search_project_context_resources(
    db: AsyncSession,
    *,
    project_id: int,
    query: str = "",
    resource_types: list[str] | None = None,
    limit_per_type: int = 8,
    page: int = 1,
    page_size: int | None = None,
) -> dict[str, Any]:
    """Search project resources that are safe to reference as structured context.

    ``page_size`` 非空时启用服务端分页：先把每类候选取足（单类上限 200），
    再按 ``page``/``page_size`` 切分并返回 ``total``/``has_more``；为空时保持旧的
    每类限流行为，供资料库/菜单计数等调用方使用。
    """

    pid = int(project_id)
    selected_types = set(resource_types or []) & DEFAULT_RESOURCE_TYPES
    if not selected_types:
        selected_types = set(DEFAULT_RESOURCE_TYPES)
    paginate = page_size is not None
    if paginate:
        # 服务端分页需要跨页的完整候选；200 是单类上限，避免一次拉全库。
        limit_per_type = max(int(limit_per_type or 8), 200)
    normalized_query = _text(query)
    resources: list[dict[str, Any]] = []

    async def add_datasources() -> None:
        from services.datasource_catalog import filter_catalog_datasources

        rows = (await db.execute(
            select(DataSource)
            .where(DataSource.project_id == pid)
            .order_by(DataSource.updated_at.desc())
        )).scalars().all()
        matched = 0
        for item in filter_catalog_datasources(rows):
            if not _matches_query(item.name, item.type, query=normalized_query):
                continue
            resources.append(_resource(
                resource_type="datasource",
                resource_id=item.id,
                label=item.name,
                subtitle=f"数据源 / {item.type or 'unknown'} / {item.status or 'unknown'}",
                metadata={"status": item.status, "source_type": item.type},
            ))
            matched += 1
            if matched >= limit_per_type:
                break

    async def add_files() -> None:
        metadata_kind = func.lower(func.coalesce(
            func.nullif(File.extra_data["resource_kind"].as_string(), ""),
            func.nullif(File.extra_data["kind"].as_string(), ""),
            File.extra_data["source_kind"].as_string(),
            "",
        ))
        artifact_condition = or_(
            File.module.in_(_ARTIFACT_FILE_MODULES),
            func.lower(func.coalesce(File.entity_type, "")) == "artifact",
            metadata_kind.in_(("artifact", "generated_artifact", "ai_generated")),
        )
        search_condition = None
        search_rank = None
        if normalized_query:
            pattern = f"%{normalized_query}%"
            normalized_name = func.lower(File.file_name)
            normalized_needle = normalized_query.lower()
            search_condition = or_(
                File.file_name.ilike(pattern),
                File.file_type.ilike(pattern),
                File.module.ilike(pattern),
                File.entity_type.ilike(pattern),
                cast(File.extra_data, String).ilike(pattern),
            )
            search_rank = case(
                (normalized_name == normalized_needle, 0),
                (normalized_name.like(f"{normalized_needle}%"), 1),
                (normalized_name.like(f"%{normalized_needle}%"), 2),
                else_=3,
            )

        for resource_type in ("file", "artifact"):
            if resource_type not in selected_types:
                continue
            conditions = [
                File.project_id == pid,
                File.is_active == True,
                File.deleted_at.is_(None),
                artifact_condition if resource_type == "artifact" else not_(artifact_condition),
            ]
            if search_condition is not None:
                conditions.append(search_condition)
            statement = select(File).where(*conditions)
            if search_rank is not None:
                statement = statement.order_by(
                    search_rank,
                    File.created_at.desc(),
                    File.id.desc(),
                )
            else:
                statement = statement.order_by(File.created_at.desc(), File.id.desc())
            rows = (await db.execute(statement.limit(limit_per_type))).scalars().all()
            for item in rows:
                is_artifact = _file_is_artifact(item)
                if (resource_type == "artifact") != is_artifact:
                    continue
                kind_label = "工作区产物" if is_artifact else "项目文件"
                resources.append(_resource(
                    resource_type=resource_type,
                    resource_id=item.file_id,
                    label=item.file_name,
                    subtitle=f"{kind_label} / {item.module or 'general'}",
                    capabilities=["preview", "download", "reference"],
                    metadata={
                        "storage_kind": "file_record",
                        "resource_kind": "artifact" if is_artifact else "uploaded_file",
                        "file_id": item.file_id,
                        "file_type": item.file_type,
                        "file_size": item.file_size,
                        "module": item.module,
                        "entity_type": item.entity_type,
                        "entity_id": item.entity_id,
                        "created_by": item.uploader_id,
                        "version": item.version,
                        "checksum": item.checksum,
                        "created_at": _isoformat(item.created_at or item.uploaded_at),
                        # 会话归属（用户 2026-09-25）：AI 生成的工作区文件登记时会把会话写进 extra_data
                        "conversation_id": (
                            (item.extra_data or {}).get("conversation_id")
                            if isinstance(item.extra_data, dict)
                            else None
                        ),
                    # 预览走 /preview：内联字节 + 工作簿预览归一化；下载仍走 /download 原始字节
                    "preview_url": f"/api/v1/files/{item.file_id}/preview",
                    "download_url": f"/api/v1/files/{item.file_id}/download",
                    },
                ))

    async def add_artifacts() -> None:
        artifact_conditions = [
            ArtifactBundle.project_id == pid,
            ArtifactBundle.status == "completed",
            ArtifactItem.is_latest == True,
        ]
        artifact_search_condition = None
        artifact_search_rank = None
        if normalized_query:
            pattern = f"%{normalized_query}%"
            normalized_needle = normalized_query.lower()
            artifact_title = func.lower(func.coalesce(
                ArtifactItem.inline_summary["title"].as_string(),
                ArtifactItem.inline_summary["file_name"].as_string(),
                ArtifactItem.artifact_type,
                "",
            ))
            artifact_search_condition = or_(
                ArtifactItem.artifact_type.ilike(pattern),
                ArtifactItem.mime_type.ilike(pattern),
                ArtifactItem.storage_uri.ilike(pattern),
                ArtifactBundle.bundle_type.ilike(pattern),
                ArtifactBundle.analysis_run_id.ilike(pattern),
                cast(ArtifactItem.inline_summary, String).ilike(pattern),
                cast(ArtifactBundle.summary, String).ilike(pattern),
            )
            artifact_search_rank = case(
                (artifact_title == normalized_needle, 0),
                (artifact_title.like(f"{normalized_needle}%"), 1),
                (artifact_title.like(f"%{normalized_needle}%"), 2),
                else_=3,
            )
        ranked = (
            select(
                ArtifactItem.id.label("artifact_item_id"),
                func.row_number().over(
                    partition_by=(
                        ArtifactBundle.data_source_id,
                        ArtifactBundle.analysis_run_id,
                        ArtifactBundle.bundle_type,
                        ArtifactItem.artifact_type,
                    ),
                    order_by=(
                        ArtifactBundle.revision.desc(),
                        ArtifactBundle.created_at.desc(),
                        ArtifactItem.id.desc(),
                    ),
                ).label("resource_rank"),
            )
            .join(ArtifactBundle, ArtifactItem.bundle_id == ArtifactBundle.id)
            .where(*artifact_conditions)
            .subquery("ranked_project_artifacts")
        )
        artifact_query = (
            select(ArtifactItem, ArtifactBundle)
            .join(ArtifactBundle, ArtifactItem.bundle_id == ArtifactBundle.id)
            .join(ranked, ranked.c.artifact_item_id == ArtifactItem.id)
            .where(
                ranked.c.resource_rank == 1,
            )
        )
        if artifact_search_condition is not None:
            artifact_query = artifact_query.where(artifact_search_condition)
        if artifact_search_rank is not None:
            artifact_query = artifact_query.order_by(
                artifact_search_rank,
                ArtifactBundle.created_at.desc(),
                ArtifactItem.id.desc(),
            )
        else:
            artifact_query = artifact_query.order_by(
                ArtifactBundle.created_at.desc(),
                ArtifactItem.id.desc(),
            )
        artifact_query = artifact_query.limit(limit_per_type)
        rows = (await db.execute(artifact_query)).all()
        matched = 0
        seen_logical: set[tuple[Any, ...]] = set()
        for item, bundle in rows:
            inline_summary = item.inline_summary if isinstance(item.inline_summary, dict) else {}
            bundle_summary = bundle.summary if isinstance(bundle.summary, dict) else {}
            file_name = _artifact_file_name(item)
            title = _text(inline_summary.get("title")) or file_name
            logical_key = (
                bundle.data_source_id,
                bundle.analysis_run_id,
                bundle.bundle_type,
                item.artifact_type,
            )
            if logical_key in seen_logical:
                continue
            seen_logical.add(logical_key)
            group_title = _text(
                inline_summary.get("group_title")
                or bundle_summary.get("group_title")
                or bundle_summary.get("title")
                or bundle.bundle_type
            )
            resources.append(_resource(
                resource_type="artifact",
                resource_id=item.id,
                label=title,
                subtitle=f"项目产物 / {group_title or item.artifact_type}",
                capabilities=["preview", "download", "reference"],
                metadata={
                    "storage_kind": "artifact_item",
                    "resource_kind": "generated_artifact",
                    "artifact_id": item.id,
                    "artifact_type": item.artifact_type,
                    "artifact_version": item.artifact_version,
                    "artifact_group_id": bundle.bundle_id,
                    "bundle_id": bundle.bundle_id,
                    "bundle_type": bundle.bundle_type,
                    "analysis_run_id": bundle.analysis_run_id,
                    "created_by": bundle.created_by,
                    "datasource_id": bundle.data_source_id,
                    "datasource_name": (
                        inline_summary.get("datasource_name")
                        or bundle_summary.get("datasource_name")
                    ),
                    "group_title": group_title or None,
                    "group_summary": (
                        inline_summary.get("group_summary")
                        or bundle_summary.get("group_summary")
                        or bundle_summary.get("description")
                    ),
                    "file_name": file_name,
                    "file_type": item.mime_type,
                    "file_size": item.content_size,
                    "mime_type": item.mime_type,
                    "revision": bundle.revision,
                    "created_at": _isoformat(item.created_at or bundle.created_at),
                    "workspace_path": inline_summary.get("workspace_path"),
                    # 会话归属（用户 2026-09-25）：列表全展示但必须能看出是哪个会话产出的
                    "conversation_id": bundle.conversation_id,
                    "source_message_id": bundle.source_message_id,
                    "preview_url": f"/api/v1/ai/conversations/artifacts/{item.id}/download?resolution=exact",
                    "download_url": f"/api/v1/ai/conversations/artifacts/{item.id}/download?resolution=exact",
                },
            ))
            matched += 1
            if matched >= limit_per_type:
                break

    async def add_source_materials() -> None:
        rows = (await db.execute(
            select(KnowledgeSource)
            .where(KnowledgeSource.project_id == pid)
            .order_by(KnowledgeSource.created_at.desc())
            .limit(limit_per_type * 4)
        )).scalars().all()
        source_ids = [int(item.id) for item in rows]
        extraction_counts = await _extraction_counts_by_source(db, source_ids)
        for item in rows:
            if not _matches_query(
                item.source_name,
                item.source_uri,
                item.source_kind,
                item.content_type,
                query=normalized_query,
            ):
                continue
            chunk_count = _source_material_chunk_count(item)
            counts = extraction_counts.get(int(item.id), {})
            resources.append(_resource(
                resource_type="source_material",
                resource_id=item.id,
                label=item.source_name,
                subtitle=f"原始资料 / {item.source_kind or 'unknown'} / {chunk_count} 个片段",
                metadata={
                    "source_id": int(item.id),
                    "source_kind": item.source_kind,
                    "datasource_id": item.datasource_id,
                    "file_id": _source_material_file_id(item),
                    "source_uri": item.source_uri,
                    "content_type": item.content_type,
                    "chunk_count": chunk_count,
                    "extraction_counts": counts,
                },
            ))

    async def add_ontology_objects() -> None:
        rows = (await db.execute(
            select(OntologyEntity)
            .where(OntologyEntity.project_id == pid)
            .order_by(OntologyEntity.updated_at.desc())
            .limit(limit_per_type * 4)
        )).scalars().all()
        for item in rows:
            if _matches_query(item.name_zh, item.name_en, item.entity_key, item.description, query=normalized_query):
                resources.append(_resource(
                    resource_type="ontology_object",
                    resource_id=item.entity_key or item.id,
                    label=item.name_zh or item.name_en or item.entity_key,
                    subtitle=f"本体对象 / {item.entity_key}",
                    metadata={"ontology_id": item.ontology_id, "entity_id": item.id, "entity_key": item.entity_key},
                ))

    async def add_ontology_attributes() -> None:
        rows = (await db.execute(
            select(OntologyAttribute, OntologyEntity)
            .join(OntologyEntity, OntologyAttribute.entity_id == OntologyEntity.id)
            .where(OntologyEntity.project_id == pid)
            .order_by(OntologyAttribute.updated_at.desc())
            .limit(limit_per_type * 5)
        )).all()
        for attr, entity in rows:
            if _matches_query(attr.name_zh, attr.name_en, attr.attr_key, entity.name_zh, query=normalized_query):
                resources.append(_resource(
                    resource_type="ontology_attribute",
                    resource_id=f"{entity.entity_key}.{attr.attr_key}",
                    label=f"{entity.name_zh}.{attr.name_zh}",
                    subtitle=f"本体属性 / {attr.data_type or 'string'}",
                    metadata={
                        "ontology_id": attr.ontology_id,
                        "entity_id": entity.id,
                        "attribute_id": attr.id,
                        "entity_key": entity.entity_key,
                        "attr_key": attr.attr_key,
                    },
                ))

    async def add_ontology_relationships() -> None:
        rows = (await db.execute(
            select(OntologyRelationship)
            .options(
                selectinload(OntologyRelationship.source_entity),
                selectinload(OntologyRelationship.target_entity),
            )
            .where(OntologyRelationship.project_id == pid)
            .order_by(OntologyRelationship.updated_at.desc())
            .limit(limit_per_type * 4)
        )).scalars().all()
        for item in rows:
            source_name = _entity_display_name(item.source_entity)
            target_name = _entity_display_name(item.target_entity)
            predicate = str(item.predicate_zh or item.predicate_en or item.relationship_key or "").strip()
            if not _matches_query(
                predicate, item.relationship_key, item.description, source_name, target_name, query=normalized_query
            ):
                continue
            label = (
                f"{source_name} {predicate} {target_name}"
                if source_name and target_name and predicate
                else predicate or item.relationship_key
            )
            resources.append(_resource(
                resource_type="ontology_relationship",
                resource_id=item.relationship_key or item.id,
                label=label,
                subtitle=f"本体关系 / {item.cardinality or '未设基数'}",
                metadata={
                    "ontology_id": item.ontology_id,
                    "relationship_id": item.id,
                    "relationship_key": item.relationship_key,
                    "source_entity_key": item.source_entity.entity_key if item.source_entity else None,
                    "target_entity_key": item.target_entity.entity_key if item.target_entity else None,
                },
            ))

    async def add_knowledge_assets() -> None:
        knowledge_specs = [
            ("knowledge_object", KnowledgeObject, "canonical_name", "display_name", "definition"),
            ("knowledge_term", KnowledgeTerm, "term", "term", "definition"),
            ("knowledge_rule", KnowledgeRule, "name", "name", "description"),
            ("knowledge_flow", KnowledgeFlow, "name", "name", "description"),
        ]
        for resource_type, model, key_attr, label_attr, desc_attr in knowledge_specs:
            if resource_type not in selected_types:
                continue
            rows = (await db.execute(
                select(model)
                .where(model.project_id == pid)
                .order_by(model.updated_at.desc())
                .limit(limit_per_type * 4)
            )).scalars().all()
            for item in rows:
                if _matches_query(getattr(item, key_attr), getattr(item, label_attr), getattr(item, desc_attr), query=normalized_query):
                    resources.append(_resource(
                        resource_type=resource_type,
                        resource_id=item.id,
                        label=getattr(item, label_attr) or getattr(item, key_attr),
                        subtitle="知识素材",
                        metadata={"confidence": getattr(item, "confidence", None)},
                    ))
        if "knowledge_relation" in selected_types:
            rows = (await db.execute(
                select(KnowledgeRelation)
                .where(KnowledgeRelation.project_id == pid)
                .order_by(KnowledgeRelation.updated_at.desc())
                .limit(limit_per_type * 4)
            )).scalars().all()
            for item in rows:
                if _matches_query(item.predicate, item.description, item.relation_type, query=normalized_query):
                    resources.append(_resource(
                        resource_type="knowledge_relation",
                        resource_id=item.id,
                        label=item.predicate,
                        subtitle=f"知识关系 / {item.relation_type or 'relation'}",
                        metadata={"confidence": item.confidence},
                    ))

    async def add_mapping_rules() -> None:
        rows = (await db.execute(
            select(OntologyMappingRuleVersion)
            .options(selectinload(OntologyMappingRuleVersion.nodes))
            .where(OntologyMappingRuleVersion.project_id == pid)
            .order_by(OntologyMappingRuleVersion.updated_at.desc())
            .limit(limit_per_type * 4)
        )).scalars().all()
        for item in rows:
            # 从规则节点中提取“哪个对象.哪个属性”作为可读标签
            targets = _mapping_target_labels(item.nodes)
            label = ", ".join(targets) if targets else item.mapping_definition_id
            if not _matches_query(label, item.mapping_definition_id, item.summary, query=normalized_query):
                continue
            resources.append(_resource(
                resource_type="mapping_rule",
                resource_id=item.mapping_definition_id,
                label=label,
                subtitle=f"映射规则 / v{item.version_no} / {item.status}",
                metadata={"rule_version_id": item.id, "ontology_id": item.ontology_id, "mapping_type": item.mapping_type},
            ))

    async def add_business_questions() -> None:
        rows = (await db.execute(
            select(BusinessQuestion)
            .where(BusinessQuestion.project_id == pid)
            .order_by(BusinessQuestion.updated_at.desc())
            .limit(limit_per_type * 4)
        )).scalars().all()
        for item in rows:
            if _matches_query(item.title, item.question_text, item.question_id, query=normalized_query):
                resources.append(_resource(
                    resource_type="business_question",
                    resource_id=item.question_id,
                    label=item.title or item.question_text[:40],
                    subtitle=f"业务问题 / {item.priority} / {item.status}",
                    metadata={"question_pk": int(item.id), "question_type": item.question_type},
                ))

    async def add_analytics_semantics() -> None:
        rows = (await db.execute(
            select(AnalyticsSemanticAsset)
            .where(AnalyticsSemanticAsset.project_id == pid)
            .order_by(AnalyticsSemanticAsset.updated_at.desc())
            .limit(limit_per_type * 4)
        )).scalars().all()
        for item in rows:
            if _matches_query(item.name, item.description, item.asset_type, query=normalized_query):
                resources.append(_resource(
                    resource_type="analytics_semantic",
                    resource_id=item.id,
                    label=item.name,
                    subtitle=f"问数语义 / {item.asset_type} / {item.status}",
                    metadata={"asset_type": item.asset_type, "status": item.status, "confidence": item.confidence},
                ))

    async def add_skills() -> None:
        # Skill 是平台级资产，不属于某个项目；用户在对话框里 @ 引用 Skill 时
        # 始终可搜索到全部 active Skill，query 匹配 name/display_name/skill_key/
        # description/when_to_use，不按项目过滤。
        try:
            from services.ai_runtime.skill_packages import SkillPackageResolver

            packages = SkillPackageResolver().list_packages()
        except Exception:
            packages = []
        matched = 0
        for package in packages:
            if str(getattr(package, "status", "") or "").strip().lower() in {"deprecated", "disabled"}:
                continue
            skill_key = str(getattr(package, "skill_key", "") or "").strip()
            display_name = str(
                getattr(package, "display_name", "")
                or getattr(package, "name", "")
                or skill_key
            ).strip()
            description = str(getattr(package, "description", "") or "").strip()
            when_to_use = " ".join(
                _text(value)
                for value in (getattr(package, "when_to_use", None) or [])
                if _text(value)
            )
            if not _matches_query(
                skill_key, display_name, description, when_to_use, query=normalized_query
            ):
                continue
            resources.append(_resource(
                resource_type="skill",
                resource_id=skill_key,
                label=display_name or skill_key,
                subtitle=f"Skill / {description}" if description else "Skill / 平台能力",
                metadata={"skill_key": skill_key, "entry_actions": list(getattr(package, "entry_actions", None) or [])},
                capabilities=["reference", "skill"],
            ))
            matched += 1
            if matched >= _SKILL_LIMIT:
                break

    if "skill" in selected_types:
        await add_skills()
    if "datasource" in selected_types:
        await add_datasources()
    if "ontology_object" in selected_types:
        await add_ontology_objects()
    if "ontology_attribute" in selected_types:
        await add_ontology_attributes()
    if "ontology_relationship" in selected_types:
        await add_ontology_relationships()
    await add_knowledge_assets()
    if "mapping_rule" in selected_types:
        await add_mapping_rules()
    if "business_question" in selected_types:
        await add_business_questions()
    if "analytics_semantic" in selected_types:
        await add_analytics_semantics()
    if "source_material" in selected_types:
        await add_source_materials()
    if selected_types & {"file", "artifact"}:
        await add_files()
    if "artifact" in selected_types:
        await add_artifacts()

    deduped = _select_result_resources(
        resources,
        query=normalized_query,
        selected_types=selected_types,
        limit_per_type=limit_per_type,
        truncate=not paginate,
    )
    total = len(deduped)
    if paginate:
        safe_page_size = max(1, int(page_size or 8))
        safe_page = max(1, int(page or 1))
        offset = (safe_page - 1) * safe_page_size
        page_items = deduped[offset : offset + safe_page_size]
    else:
        safe_page_size = None
        safe_page = None
        page_items = deduped
    await _attach_conversation_labels(db, page_items)
    response: dict[str, Any] = {
        "project_id": pid,
        "query": normalized_query,
        "resources": page_items,
        "resource_count": len(page_items),
        "resource_type_counts": {
            resource_type: sum(1 for item in deduped if item["type"] == resource_type)
            for resource_type in sorted(selected_types)
        },
    }
    if paginate:
        response.update(
            {
                "total": total,
                "page": safe_page,
                "page_size": safe_page_size,
                "has_more": offset + safe_page_size < total,
            }
        )
    return response


async def _attach_conversation_labels(
    db: AsyncSession, resources: list[dict[str, Any]]
) -> None:
    """给资源补上「属于哪个会话」的展示信息（用户 2026-09-25 拍板：列表全展示 + 标注会话）。

    产物登记时会带 `conversation_id`（ArtifactBundle 上已有该列）；资料库/资源列表需要
    让用户区分“这份方案/报告是哪个会话产出的”，所以这里批量把会话标题查出来，
    写成 `metadata.conversation_title`（拿不到标题时前端退回显示会话 id）。
    """

    conversation_ids = sorted(
        {
            str((item.get("metadata") or {}).get("conversation_id") or "").strip()
            for item in resources
        }
        - {""}
    )
    if not conversation_ids:
        return
    titles: dict[str, str] = {}
    try:
        rows = (
            await db.execute(
                select(ConversationSession.conversation_id, ConversationSession.title).where(
                    ConversationSession.conversation_id.in_(conversation_ids)
                )
            )
        ).all()
        for conversation_id, title in rows:
            text = _text(title)
            if text:
                titles[str(conversation_id)] = text
    except Exception:  # pragma: no cover - 展示信息缺失不影响资源列表本身
        titles = {}
    for item in resources:
        metadata = item.get("metadata")
        if not isinstance(metadata, dict):
            continue
        conversation_id = str(metadata.get("conversation_id") or "").strip()
        if not conversation_id:
            continue
        metadata["conversation_title"] = titles.get(conversation_id) or ""
