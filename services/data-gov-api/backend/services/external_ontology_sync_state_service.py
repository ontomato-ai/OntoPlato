"""外部问数本体同步状态的持久化与应用服务。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from app.models import (
    DataSource,
    ExternalOntologySyncState,
    OntologyAttribute,
    OntologyChangeSet,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyMappingRuleNode,
    OntologyMappingRuleVersion,
    OntologyRevision,
    TableSchema,
)
from services.external_ontology_sync_service import (
    _relationship_identities,
    build_snapshot_checksum,
    classify_snapshot_diff,
    normalize_external_snapshot,
    snapshot_idempotency_key,
)
from services.ontology_revision_service import commit_revision
from services.ontology_snapshot_service import OntologySnapshotService
from services.ontology_repository import OntologyRepository


async def get_or_create_state(
    db,
    *,
    project_id: int,
    ontology_id: int,
    provider: str,
    namespace: str,
    target_id: int | None = None,
    updated_by: int | None = None,
) -> ExternalOntologySyncState:
    normalized_namespace = str(namespace or "").strip()
    state = await db.scalar(
        select(ExternalOntologySyncState).where(
            ExternalOntologySyncState.project_id == project_id,
            ExternalOntologySyncState.ontology_id == ontology_id,
            ExternalOntologySyncState.provider == provider,
            ExternalOntologySyncState.normalized_namespace == normalized_namespace,
        )
    )
    if state is None:
        state = ExternalOntologySyncState(
            project_id=project_id,
            ontology_id=ontology_id,
            provider=provider,
            namespace=namespace,
            normalized_namespace=normalized_namespace,
        )
        db.add(state)
        await db.flush()
    state.namespace = namespace
    if target_id is not None:
        state.target_id = target_id
    if updated_by is not None:
        state.updated_by = updated_by
    return state


async def inspect_remote_snapshot(
    db,
    *,
    project_id: int,
    ontology_id: int,
    provider: str,
    namespace: str,
    remote_snapshot: dict[str, Any],
    target_id: int | None = None,
    remote_api_version: str | None = None,
    updated_by: int | None = None,
) -> tuple[ExternalOntologySyncState, dict[str, Any]]:
    repo = OntologyRepository(db)
    local_snapshot = await OntologySnapshotService(repo).export_snapshot(project_id=project_id, ontology_id=ontology_id)
    state = await get_or_create_state(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        provider=provider,
        namespace=namespace,
        target_id=target_id,
        updated_by=updated_by,
    )
    local = normalize_external_snapshot(local_snapshot)
    remote = normalize_external_snapshot(remote_snapshot)
    base_was_missing = not bool(state.base_checksum or state.base_snapshot)
    base = normalize_external_snapshot(state.base_snapshot or local_snapshot)
    diff = classify_snapshot_diff(base, local, remote)
    state.local_snapshot = local
    state.remote_snapshot = remote
    state.local_checksum = build_snapshot_checksum(local)
    state.remote_checksum = build_snapshot_checksum(remote)
    state.base_checksum = build_snapshot_checksum(base)
    if base_was_missing:
        revision = await db.scalar(
            select(OntologyRevision)
            .where(
                OntologyRevision.project_id == project_id,
                OntologyRevision.ontology_id == ontology_id,
            )
            .order_by(OntologyRevision.revision_no.desc())
            .limit(1)
        )
        if revision is None:
            revision = await commit_revision(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                snapshot=local_snapshot,
                created_by=updated_by,
            )
        state.base_snapshot = base
        state.base_revision_id = revision.id
    state.last_diff = diff
    state.remote_api_version = remote_api_version or state.remote_api_version
    await db.flush()
    return state, diff


def _classes_by_name(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item.get("class_name")): item for item in snapshot.get("classes") or [] if item.get("class_name")}


def _contains_relationship_identity(value: Any, relationship_key: str) -> bool:
    """在映射规则/字段映射 JSON 中递归查找关系技术身份。"""
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key) in {"relationship_key", "relation_key", "relationshipKey", "relationKey"}:
                if str(item or "").strip() == relationship_key:
                    return True
            if _contains_relationship_identity(item, relationship_key):
                return True
    elif isinstance(value, list):
        return any(_contains_relationship_identity(item, relationship_key) for item in value)
    elif isinstance(value, str):
        return value.strip() == relationship_key
    return False


async def _relationship_impact(
    db,
    *,
    project_id: int,
    ontology_id: int,
    relationship_key: str,
) -> dict[str, Any]:
    mapping_rows = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == ontology_id,
            )
        )
    ).scalars().all()
    field_mapping_refs = [
        row
        for row in mapping_rows
        if _contains_relationship_identity(
            {"mapping_key": row.mapping_key, "raw_payload": row.raw_payload or {}},
            relationship_key,
        )
    ]
    node_rows = (
        await db.execute(
            select(OntologyMappingRuleNode)
            .join(
                OntologyMappingRuleVersion,
                OntologyMappingRuleNode.rule_version_id == OntologyMappingRuleVersion.id,
            )
            .where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == ontology_id,
            )
        )
    ).scalars().all()
    rule_node_refs = [
        node
        for node in node_rows
        if _contains_relationship_identity(
            {
                "node_key": node.node_key,
                "source_ref": node.source_ref or {},
                "target_ref": node.target_ref or {},
                "params": node.params or {},
            },
            relationship_key,
        )
    ]
    return {
        "field_mapping_count": len(field_mapping_refs),
        "rule_node_count": len(rule_node_refs),
        "rule_version_ids": sorted({int(node.rule_version_id) for node in rule_node_refs}),
    }


async def apply_remote_snapshot(
    db,
    *,
    state: ExternalOntologySyncState,
    remote_snapshot: dict[str, Any],
    selected_identities: list[str] | None = None,
    user_id: int | None = None,
    validate_predicates: bool = True,
) -> dict[str, Any]:
    repo = OntologyRepository(db)
    current_local = await OntologySnapshotService(repo).export_snapshot(project_id=state.project_id, ontology_id=state.ontology_id)
    base = normalize_external_snapshot(state.base_snapshot or current_local)
    local = normalize_external_snapshot(current_local)
    remote = normalize_external_snapshot(remote_snapshot)
    diff = classify_snapshot_diff(base, local, remote)
    if diff["conflicts"]:
        return {"applied": False, "code": "external_ontology_conflict", "conflicts": diff["conflicts"], "diff": diff}
    selected = set(selected_identities or [])
    candidates = diff["remote_only"] + diff["remote_deleted"]
    if selected:
        candidates = [item for item in candidates if item["identity"] in selected]
    deletes = [item for item in candidates if item["change_type"] == "delete"]
    blockers: list[dict[str, Any]] = []
    for item in deletes:
        identity = item["identity"]
        if identity.startswith("class:") and ".attribute:" not in identity:
            entity_key = identity.split(":", 1)[1]
            entity = await db.scalar(select(OntologyEntity).where(OntologyEntity.ontology_id == state.ontology_id, OntologyEntity.entity_key == entity_key))
            mapping_count = 0
            if entity is not None:
                mapping_count = int(await db.scalar(select(func.count(OntologyFieldMapping.id)).where(OntologyFieldMapping.project_id == state.project_id, OntologyFieldMapping.ontology_id == state.ontology_id, OntologyFieldMapping.entity_id == entity.id)) or 0)
            blockers.append({
                "identity": identity,
                "reason": "对象删除会联动删除问数侧实例数据，必须先确认影响范围。",
                "impact": {"field_mapping_count": mapping_count, "remote_data_cascade": True},
            })
        elif ".attribute:" in identity:
            class_name, attr_key = identity.split(":", 1)[1].split(".attribute:", 1)
            attribute = await db.scalar(
                select(OntologyAttribute)
                .join(OntologyEntity, OntologyAttribute.entity_id == OntologyEntity.id)
                .where(
                    OntologyAttribute.ontology_id == state.ontology_id,
                    OntologyEntity.entity_key == class_name,
                    OntologyAttribute.attr_key == attr_key,
                )
            )
            mapping_rows = []
            if attribute is not None:
                mapping_rows = (await db.execute(select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == state.project_id,
                    OntologyFieldMapping.ontology_id == state.ontology_id,
                    OntologyFieldMapping.attribute_id == attribute.id,
                ))).scalars().all()
            table_refs = {(row.datasource_id, row.table_name) for row in mapping_rows if row.datasource_id and row.table_name}
            non_empty = []
            for datasource_id, table_name in sorted(table_refs):
                schema = await db.scalar(
                    select(TableSchema)
                    .join(DataSource, TableSchema.data_source_id == DataSource.id)
                    .where(
                        DataSource.project_id == state.project_id,
                        TableSchema.data_source_id == datasource_id,
                        TableSchema.table_name == table_name,
                    )
                )
                if schema is None or schema.row_count is None or int(schema.row_count) > 0:
                    non_empty.append({"datasource_id": datasource_id, "table_name": table_name, "row_count": schema.row_count if schema else None})
            if mapping_rows or non_empty:
                blockers.append({
                    "identity": identity,
                    "reason": "属性仍有源字段映射，或所属源表存在数据，不能直接删除。",
                    "impact": {"field_mapping_count": len(mapping_rows), "non_empty_tables": non_empty},
                })
        elif identity.startswith("relationship:"):
            relationship_key = identity.split(":", 1)[1]
            impact = await _relationship_impact(
                db,
                project_id=state.project_id,
                ontology_id=state.ontology_id,
                relationship_key=relationship_key,
            )
            if impact["field_mapping_count"] or impact["rule_node_count"]:
                blockers.append({
                    "identity": identity,
                    "reason": "关系仍被字段映射或规则画布引用，删除后会使下游关系数据无法执行。请先移除引用并重新检查。",
                    "impact": impact,
                })
    if blockers:
        return {"applied": False, "code": "external_ontology_delete_blocked", "blockers": blockers, "diff": diff}

    remote_classes = _classes_by_name(remote)
    entities = []
    attributes = []
    for item in candidates:
        identity = item["identity"]
        value = item.get("value") or {}
        if identity.startswith("class:") and ".attribute:" not in identity and item["change_type"] != "delete":
            entities.append(value)
        elif ".attribute:" in identity and item["change_type"] != "delete":
            class_name = str(value.get("class_name") or identity.split(".attribute:", 1)[0].split(":", 1)[1])
            attributes.append({**value, "entity_key": class_name, "attr_key": value.get("name")})
    if entities:
        await repo.upsert_entities(project_id=state.project_id, ontology_id=state.ontology_id, entities=entities)
    if attributes:
        await repo.upsert_attributes(project_id=state.project_id, ontology_id=state.ontology_id, attributes=attributes)
    for item in deletes:
        identity = item["identity"]
        if identity.startswith("class:") and ".attribute:" not in identity:
            await repo.delete_entity(project_id=state.project_id, ontology_id=state.ontology_id, entity_key=identity.split(":", 1)[1])
        elif ".attribute:" in identity:
            class_name, attr_key = identity.split(":", 1)[1].split(".attribute:", 1)
            await repo.delete_attribute(project_id=state.project_id, ontology_id=state.ontology_id, entity_key=class_name, attr_key=attr_key)
        elif identity.startswith("relationship:"):
            # 关系身份按 JSONRule 口径解析成了 resolved edge name；真实 relationship_key
            # 在 value 载荷里（本地快照原样），删除要回落到它。
            value = item.get("value") or {}
            relationship_key = str(value.get("relationship_key") or identity.split(":", 1)[1]).strip()
            await repo.delete_relationship(project_id=state.project_id, ontology_id=state.ontology_id, relationship_key=relationship_key)
    if any(item["identity"].startswith("relationship:") for item in candidates if item["change_type"] != "delete"):
        candidate_identities = {c["identity"] for c in candidates}
        # 把远端关系（身份是 relationType）映射回本地真实 relationship_key，避免
        # 用 relationType 当主键新建出重复关系。
        local_key_by_identity = {
            identity: str(rel.get("relationship_key") or "").strip()
            for identity, rel in _relationship_identities(local)
        }
        relationships = []
        for identity, rel in _relationship_identities(remote):
            if identity not in candidate_identities:
                continue
            target = dict(rel)
            local_key = local_key_by_identity.get(identity)
            if local_key:
                target["relationship_key"] = local_key
            relationships.append(target)
        if relationships:
            await repo.upsert_relationships(project_id=state.project_id, ontology_id=state.ontology_id, relationships=relationships, validate_predicates=validate_predicates)

    updated_snapshot = await OntologySnapshotService(repo).export_snapshot(project_id=state.project_id, ontology_id=state.ontology_id)
    change = OntologyChangeSet(
        project_id=state.project_id,
        ontology_id=state.ontology_id,
        change_type="external_ontology_sync",
        summary="应用问数系统本体更新",
        change_payload={"provider": state.provider, "namespace": state.namespace, "diff": diff},
        created_by=user_id,
    )
    db.add(change)
    await db.flush()
    revision = await commit_revision(
        db,
        project_id=state.project_id,
        ontology_id=state.ontology_id,
        snapshot=updated_snapshot,
        base_revision_id=state.base_revision_id,
        change_set_id=change.id,
        created_by=user_id,
    )
    state.base_snapshot = remote
    state.local_snapshot = normalize_external_snapshot(updated_snapshot)
    state.remote_snapshot = remote
    state.base_checksum = build_snapshot_checksum(remote)
    state.local_checksum = build_snapshot_checksum(updated_snapshot)
    state.remote_checksum = build_snapshot_checksum(remote)
    state.base_revision_id = revision.id
    state.last_applied_revision_id = revision.id
    state.last_diff = {"remote_only": [], "remote_deleted": [], "local_only": [], "conflicts": []}
    state.last_idempotency_key = snapshot_idempotency_key(project_id=state.project_id, namespace=state.namespace, remote_checksum=state.remote_checksum)
    await db.flush()
    return {"applied": True, "revision_id": revision.id, "change_set_id": change.id, "diff": diff, "snapshot": state.local_snapshot}


__all__ = ["apply_remote_snapshot", "get_or_create_state", "inspect_remote_snapshot"]
