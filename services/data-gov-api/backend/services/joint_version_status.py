"""Read the dependency and publication evidence of an immutable extraction table."""
from __future__ import annotations

from sqlalchemy import cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB

from app.models import (DataSource, OntologyAttribute, OntologyEntity, OntologyFieldMapping,
                        OntologyRelationship, OntologyReleaseCandidate, TableSchema)
from app.schemas.field_mapping import MAPPING_DISPOSITION_STATUSES
from services.derived_instance_dataset import _load_extraction
from services.joint_instance_extraction import JointExtraction, read_joint_groups, joint_source_specs
from services.sample_evidence import digest
from services.sql_dataset_service import SqlDatasetError


async def _page(db, query, offset, limit):
    total = await db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    rows = (await db.execute(query.offset(offset).limit(limit))).mappings().all()
    return {"items": [dict(row) for row in rows], "total": total,
            "next_offset": offset + len(rows) if offset + len(rows) < total else None}


async def _downstream(db, project_id, datasource_id, table_name, offset, limit):
    mapping = OntologyFieldMapping
    working = select(mapping.mapping_key, mapping.ontology_id, mapping.entity_id, mapping.attribute_id,
                     mapping.field_name, OntologyEntity.name_zh.label('target_object'),
                     OntologyAttribute.name_zh.label('target_attribute')).outerjoin(
        OntologyEntity, OntologyEntity.id == mapping.entity_id).outerjoin(
        OntologyAttribute, OntologyAttribute.id == mapping.attribute_id).where(
        mapping.project_id == project_id,
        mapping.scope_suppressed.is_(False), or_(mapping.status.is_(None), mapping.status.not_in(MAPPING_DISPOSITION_STATUSES)),
    ).order_by(mapping.id)
    primary = working.where(mapping.datasource_id == datasource_id, mapping.table_name == table_name)
    lookup = cast(mapping.raw_payload, JSONB)["semantic_mapping"]["lookup"]
    keyed = working.where(or_(*[lookup.contains({"datasource_id": ds, "table": table_name})
                                for ds in (datasource_id, str(datasource_id))]))
    candidate = OntologyReleaseCandidate
    # Candidate schema context can list more tables than its executable source scans.
    sources = cast(candidate.publication_plan, JSONB)["sources"]
    frozen = select(candidate.id, candidate.ontology_id, candidate.version, candidate.status).where(
        candidate.project_id == project_id, or_(
            sources.contains([{"datasource_id": datasource_id, "table_name": table_name}]),
            sources.contains([{"datasource_id": str(datasource_id), "table_name": table_name}]),
        ),
    ).order_by(candidate.id.desc())
    relation = OntologyRelationship
    driver = cast(relation.relationship_rule, JSONB)['materialization_driver']
    refs = cast(relation.source_field_refs, JSONB)
    links = select(relation.relationship_key, relation.predicate_zh, relation.ontology_id).where(
        relation.project_id == project_id, relation.materialization_mode == 'source_backed', or_(
            *[driver.contains({'datasource_id': ds, 'table': table_name}) for ds in (datasource_id, str(datasource_id))],
            *[refs.contains([{'datasource_id': ds, 'table_name': table_name}]) for ds in (datasource_id, str(datasource_id))],
        )).order_by(relation.id)
    return {"working_relationships": await _page(db, links, offset, limit),
            "working_direct_field_mappings": await _page(db, primary, offset, limit),
            "working_keyed_lookup_mappings": await _page(db, keyed, offset, limit),
            "frozen_plan_references": await _page(db, frozen, offset, limit)}


async def _input_evidence(db, project_id, metadata, verify_inputs):
    plan = metadata["plan"]
    recorded = metadata["source_coverage"]
    joint = JointExtraction.model_validate(plan["joint_extraction"])
    upstream_ids = {entry["datasource_id"] for entry in recorded.values()}
    sources = {source.id: source for source in (await db.scalars(select(DataSource).where(
        DataSource.project_id == project_id, DataSource.id.in_(upstream_ids),
    ))).all()}
    roles = {}
    connections = {source.role: source.model_dump(mode="json", include={
        "parent_role", "driver_fields", "match_fields", "time_window", "required", "expected_rows",
    }, exclude_none=True) for source in joint.sources}
    for role, old in recorded.items():
        source = sources.get(old["datasource_id"])
        revision = source.current_data_revision_id if source else None
        snapshot = source.current_schema_snapshot_id if source else None
        prior = old.get("source_revision_id"), old.get("schema_snapshot_id")
        if not source:
            state = "source_missing"
        elif prior != (revision, snapshot):
            state = "datasource_revision_changed"
        elif revision is None:
            state = "revision_unavailable"
        else:
            state = "same_datasource_revision"
        roles[role] = {"datasource_id": old["datasource_id"], "table_name": old["table_name"],
                       "fields": old.get("fields"), "source_key_fields": old.get("source_key_fields"),
                       "frozen_read_rows": old["read_rows"], "frozen_participating_rows": old["participating_rows"],
                       "frozen_source_revision_id": prior[0], "current_source_revision_id": revision,
                       "frozen_schema_snapshot_id": prior[1], "current_schema_snapshot_id": snapshot,
                       "revision_signal": state, "connection": connections.get(role)}
    receipt = {"roles": roles, "rule_version_id": plan["extraction"].get("rule_version_id"),
               "verification": "projected_fields" if verify_inputs else "metadata",
               "status": "verification_available", "runtime_changed": None}
    try:
        step, _ = await _load_extraction(db, project_id=project_id, datasource_id=metadata["source_datasource_id"],
                                         table=metadata["source_table"], plan=plan)
        runtime = metadata.get("extraction_runtime_fingerprint")
        receipt["runtime_changed"] = runtime != step["cache_runtime_fingerprint"] if runtime else None
        if not verify_inputs:
            if receipt["runtime_changed"]:
                receipt["status"] = "runtime_changed"
            elif any(row["revision_signal"] == "source_missing" for row in roles.values()):
                receipt["status"] = "inputs_unavailable"
            elif any(row["revision_signal"] != "same_datasource_revision" for row in roles.values()):
                receipt["status"] = "verify_inputs"
            return receipt
        specs = joint_source_specs(metadata["source_table"], metadata["source_datasource_id"], plan, step, joint)
        # The creation path uses session-local join indexes. Roll back this savepoint to
        # release them immediately even when the Harness reuses the request transaction.
        savepoint = await db.begin_nested()
        try:
            async with read_joint_groups(db, project_id, specs, joint, plan["columns"], 262144,
                                         prefer_scope=bool(recorded["anchor"].get("scoped_read"))) as (groups, current):
                await groups.aclose()
        finally:
            await savepoint.rollback()
    except ValueError as exc:
        receipt.update(status="scope_unverified", reason=str(exc))
        return receipt
    fingerprint = "selected_scope_fingerprint" if joint.group_keys or joint.group_window else "scope_fingerprint"
    for role, old in recorded.items():
        now = current[role]
        roles[role].update(current_read_rows=now["read_rows"], current_participating_rows=now["participating_rows"],
                           changed_in_source_read=old["scope_fingerprint"] != now["scope_fingerprint"],
                           changed_in_frozen_scope=old[fingerprint] != now[fingerprint] if old.get(fingerprint) else None)
    if any(role["changed_in_frozen_scope"] for role in roles.values()) or receipt["runtime_changed"]:
        receipt["status"] = "refresh_recommended"
    elif any(role["changed_in_frozen_scope"] is None for role in roles.values()) or receipt["runtime_changed"] is None:
        receipt["status"] = "scope_unverified"
    else:
        receipt["status"] = "inputs_unchanged"
    return receipt


async def inspect_extraction_dependencies(db, *, project_id, datasource_id, table_name, verify_inputs=False,
                                          offset=0, limit=25):
    if not table_name or not (1 <= limit <= 100) or offset < 0:
        raise SqlDatasetError("请指定表名，依赖分页 offset ≥ 0、limit 为 1 到 100")
    schemas = (await db.scalars(select(TableSchema).join(DataSource, DataSource.id == TableSchema.data_source_id).where(
        DataSource.project_id == project_id, DataSource.id == datasource_id,
        or_(TableSchema.table_ref == table_name, TableSchema.table_name == table_name)).limit(2))).all()
    if len(schemas) > 1:
        raise SqlDatasetError("表名匹配多张表，请传入完整 table_ref")
    schema = schemas[0] if schemas else None
    aliases = (schema.table_name, schema.table_ref or schema.table_name) if schema else (table_name, table_name)
    # Find dependent versions by the original role declaration, including versions that use
    # this frozen result as an intermediate source. Count and page inside PostgreSQL.
    matches = text("""(EXISTS (SELECT 1 FROM jsonb_each(CAST(table_schemas.semantic_metadata AS jsonb)
        ->'instance_derivation'->'source_coverage') dep WHERE dep.value->>'datasource_id'=:ds_ref
        AND dep.value->>'table_name' IN (:table_name,:table_ref)) OR
        (CAST(table_schemas.semantic_metadata AS jsonb)->'instance_derivation'->'frozen_parent'->>'datasource_id'=:ds_ref
        AND CAST(table_schemas.semantic_metadata AS jsonb)->'instance_derivation'->'frozen_parent'->>'table_name'
        IN (:table_name,:table_ref)))""").bindparams(
            ds_ref=str(datasource_id), table_name=aliases[0], table_ref=aliases[1])
    upstream = select(TableSchema.data_source_id.label("datasource_id"), TableSchema.table_name, TableSchema.row_count,
                      TableSchema.table_comment.label("name")).join(DataSource, DataSource.id == TableSchema.data_source_id
    ).where(DataSource.project_id == project_id, matches).order_by(TableSchema.id.desc())
    table_name = aliases[0]
    draft_key = f"joint-{datasource_id}-{table_name}"
    receipt = {"mode": "extraction_dependencies", "datasource_id": datasource_id, "table_name": table_name,
               "draft_key": draft_key if len(draft_key) <= 200 else f"{draft_key[:150]}-{digest(table_name)[:32]}",
               "dependent_versions": await _page(db, upstream, offset, limit)}
    if schema is None:
        if receipt["dependent_versions"]["total"]:
            return {**receipt, "kind": "historical_source", "source_registered": False}
        raise SqlDatasetError("当前项目中没有该来源表或引用它的联合抽取版本")
    metadata = (schema.semantic_metadata or {}).get("instance_derivation") or {}
    if metadata.get('frozen_parent'):
        from services.joint_result_visibility import review_policy
        policy = await review_policy(db, project_id, metadata)
        return {**receipt, 'kind': 'frozen_member_version', 'frozen_parent': metadata['frozen_parent'],
                'projection_plan': None if policy.masked else metadata['plan'],
                'key_fields': metadata['key_fields'], 'frozen_result_rows': schema.row_count,
                'downstream': await _downstream(db, project_id, datasource_id, table_name, offset, limit)}
    if (metadata.get("plan") or {}).get("kind") != "joint_extract":
        return {**receipt, "kind": "source_table"}
    scope = metadata.get("materialization_scope") or {}
    keys = scope.get("group_keys") or []
    from app.exceptions import ForbiddenException
    from services.joint_result_visibility import review_policy
    try:
        policy = await review_policy(db, project_id, metadata)
        editable = not policy.masked
    except ForbiddenException:
        editable = False
    return {**receipt, "kind": "frozen_joint_version", "data_revision_id": metadata.get("data_revision_id"),
            "result_fingerprint": metadata["result_fingerprint"], "frozen_result_rows": schema.row_count,
            "key_fields": metadata["key_fields"],
            "preparation_plan": {"source_datasource_id": metadata["source_datasource_id"],
                                 "name": schema.table_comment or table_name, "instance_derivation": metadata["plan"],
                                 "key_fields": metadata["key_fields"]} if editable else None,
            "frozen_group_count": metadata.get("group_count"), "completeness": metadata.get("completeness"),
            "scope": {"kind": scope.get("kind", "full"), "group_fields": scope.get("group_fields"),
                      "selected_group_count": len(keys) if keys else None,
                      **({"group_window": scope["group_window"]} if scope.get("group_window") else {}),
                      "selected_group_ids": [digest(key) for key in keys[offset:offset + limit]],
                      "next_offset": offset + limit if offset + limit < len(keys) else None,
                      "absence_is_delete_evidence": False},
            "input_evidence": await _input_evidence(db, project_id, metadata, verify_inputs),
            "downstream": await _downstream(db, project_id, datasource_id, table_name, offset, limit),
            "refresh_preview": {"tool": "apply_datasource_operations", "arguments": {"op": "create_sql_dataset",
                                "source_datasource_id": datasource_id, "refresh_from_table": table_name, "dry_run": True}},
            "adoption": {"preview_tool": "preview_ontology_change_impact", "preview_parameter": "proposed_changes.remapping",
                         "apply_tool": "write_ontology", "action": "apply_operations",
                         "confirmation_parameter": "payload.expected_effect",
                         "keyed_lookup_preview": {"tool": "get_ontology_state", "scope": "keyed_lookup_preview"},
                         "keyed_lookup_apply": {"tool": "write_ontology", "action": "apply_keyed_lookup"},
                         "effect": "采纳新表时按稳定键预览局部重映射，凭同一份预览更新工作稿并发布。现有发布计划继续读取本表。"}}
