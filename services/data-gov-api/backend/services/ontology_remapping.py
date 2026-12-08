"""局部重映射。预览在保存点内执行与提交相同的校验和写入。"""
from pydantic import BaseModel, ConfigDict, Field

from app.schemas.field_mapping import MappingDefinition
from app.services.ontology_mapping_service import ontology_mapping_service
from services.modeling_identity_feedback import preview_identity_edits
from services.modeling_operation_feedback import lock_modeling_write
from services.ontology_repository import OntologyRepository
from services.ontology_revision_service import content_hash, ensure_revision_for_snapshot


class RemappingChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entities: list[dict] = Field(default_factory=list, max_length=50)
    attributes: list[dict] = Field(default_factory=list, max_length=500)
    relationships: list[dict] = Field(default_factory=list, max_length=50)
    field_mappings: list[MappingDefinition] = Field(default_factory=list, max_length=2000)
    remove_mapping_keys: list[str] = Field(default_factory=list, max_length=2000)


async def remap_ontology(db, *, project_id, ontology_id, changes, actor, preview, expected=None, confirm_identity=None):
    from services.tools.adapters.ontology import _modeling_scope_write_gate

    changes = RemappingChanges.model_validate(changes).model_dump(mode="json", exclude_none=True)
    await lock_modeling_write(db, project_id, ontology_id)
    repo = OntologyRepository(db)
    scope = dict(project_id=project_id, ontology_id=ontology_id)
    snapshot = await repo.export_snapshot(**scope, prepare_legacy=False, validate_relationships=False)
    if not snapshot:
        raise ValueError("指定本体不属于当前项目")
    current = await repo.list_field_mappings(**scope, prepare_legacy=False)
    from services.sample_evidence import digest

    effect = digest([project_id, ontology_id, content_hash(snapshot), current["mapping_definitions"], changes])
    if not preview and expected != effect:
        from sqlalchemy import select
        from app.models import OntologyChangeSet

        receipt = await db.scalar(select(OntologyChangeSet.change_payload).where(
            OntologyChangeSet.project_id == project_id,
            OntologyChangeSet.ontology_id == ontology_id,
            OntologyChangeSet.created_by == actor,
            OntologyChangeSet.change_type == "remapping",
            OntologyChangeSet.change_payload["effect"].as_string() == expected,
        ).order_by(OntologyChangeSet.id.desc()).limit(1)) if expected else None
        if receipt and receipt.get("changes_digest") == digest(changes):
            return {**receipt["result"], "replayed": True}
        raise ValueError("工作稿或本次变更已变化，请重新预览")
    gate = await _modeling_scope_write_gate(db, project_id=project_id, payload=changes)
    if gate:
        raise ValueError(gate[0].get("error") or "变更超出建模范围")
    from services.ontology_locks import ATTRIBUTE, assert_not_locked, attribute_target_key

    requested_keys = {item["id"] for item in changes["field_mappings"]} | set(changes["remove_mapping_keys"])
    targets = [item.get("target") or {} for item in current["mapping_definitions"] if item.get("id") in requested_keys]
    targets.extend(item.get("target") or {} for item in changes["field_mappings"])
    await assert_not_locked(db, ontology_id=ontology_id, targets=[
        (ATTRIBUTE, attribute_target_key(target["class_name"], target["attribute_name"]))
        for target in targets if target.get("class_name") and target.get("attribute_name")
    ])
    entities = changes.get("entities") or []
    existing_edges = {item["relationship_key"]: item for item in snapshot.get("relationships", [])}
    relationships = []
    for patch in changes["relationships"]:
        key = patch.get("relationship_key")
        if not key:
            raise ValueError("关系变更须指定稳定关系键")
        prior = existing_edges.get(key, {})
        item = {
            **{field: prior[field] for field in ("from_class", "to_class", "predicate_en", "predicate_zh") if field in prior},
            **patch,
        }
        if not (item.get("source_entity_key") or item.get("from_class")) or not (item.get("target_entity_key") or item.get("to_class")):
            raise ValueError(f"关系 {key} 缺少端点")
        relationships.append(item)
    attributes = changes.get("attributes") or []
    definitions = [MappingDefinition.model_validate(item) for item in changes.get("field_mappings") or []]
    remove_keys = changes.get("remove_mapping_keys") or []
    if not any((entities, relationships, attributes, definitions, remove_keys)):
        raise ValueError("没有要应用的局部变更")
    entity_keys = {item.get('entity_key') or item.get('class_name') for item in entities}
    dependent_edges = sorted({item['relationship_key'] for item in snapshot.get('relationships', [])
                              if item.get('from_class') in entity_keys or item.get('to_class') in entity_keys})
    identity = {**await preview_identity_edits(db, project_id, ontology_id, entities), "remapping_effect": effect}
    if not preview and identity.get("issues"):
        if confirm_identity is None:
            raise ValueError("请确认身份变更后再保存工作稿")
        confirm_identity(identity)
    savepoint = await db.begin_nested()
    try:
        removals = sorted(set(remove_keys) - {definition.id for definition in definitions})
        removed_mapping_keys = []
        if removals:
            # 属性更新可能自动替换映射，先按预览时的稳定键执行显式解绑。
            deletion = await ontology_mapping_service.delete_mapping_definitions(
                db, project_id, ontology_id, removals, updated_by=str(actor), commit_at_end=False,
            )
            if deletion['missing_mapping_keys']:
                raise ValueError('部分映射已变化，请刷新后重新选择。')
            removed_mapping_keys = deletion['removed_mapping_keys']
        entity_result = await repo.upsert_entities(**scope, entities=entities) if entities else {}
        entity_feedback = entity_result.get("source_change_feedback") or {}
        from services.manual_ontology_identity_validation import validate_manual_identity_rule

        identity_checks = []
        from sqlalchemy import select
        from app.models import OntologyEntity

        for item in entities:
            rule = item.get("identity_rule") or {}
            if not rule.get("primary_source_table"):
                continue
            entity_key = item.get('entity_key') or item.get('class_name') or item.get('name_en')
            entity = await db.scalar(select(OntologyEntity).where(
                OntologyEntity.project_id == project_id,
                OntologyEntity.ontology_id == ontology_id,
                OntologyEntity.entity_key == entity_key,
            ))
            persisted_rule = repo._bound_entity_identity_rule(entity) if entity is not None else {}
            validation = await validate_manual_identity_rule(
                db, project_id=project_id, identity_rule=persisted_rule or rule,
                source_refs=entity.source_refs if entity is not None else item.get('source_refs'),
            )
            identity_checks.append({"entity_key": item.get("entity_key") or item.get("class_name"), **validation})
        identity_errors = [issue for check in identity_checks if check.get("status") == "blocked"
                           for issue in check.get("issues", []) if issue.get("severity") != "info"]
        if identity_errors:
            raise ValueError("身份校验未通过：" + "；".join(str(issue.get("message") or issue.get("code")) for issue in identity_errors[:5]))
        if attributes:
            await repo.upsert_attributes(**scope, attributes=attributes)
        mapping = await ontology_mapping_service.replace_mapping_definitions(
            db, project_id, ontology_id, definitions, [],
            updated_by=str(actor), commit_at_end=False,
        ) if definitions else {}
        relationship = await repo.upsert_relationships(
            **scope, relationships=relationships, validate_predicates=False, defer_rule_compile=True,
        ) if relationships else {}
        requested_relationship_keys = {item['relationship_key'] for item in relationships}
        unapplied_relationship_keys = requested_relationship_keys - set(relationship.get('relationship_keys', []))
        if unapplied_relationship_keys:
            raise ValueError('以下关系未能应用，请检查端点：' + '、'.join(sorted(unapplied_relationship_keys)))
        from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service

        compiled = mapping.get("compile") or {}
        generated = list(compiled.get("generated_items", []))
        completion_ids = (relationship.get("deterministic_completion") or {}).get("attribute_ids", [])
        if completion_ids:
            from sqlalchemy import select
            from app.models import OntologyFieldMapping
            from app.schemas.field_mapping import mapping_definition_is_inactive

            rows = (await db.scalars(select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == ontology_id,
                OntologyFieldMapping.attribute_id.in_(completion_ids),
            ))).all()
            completed_keys = {row.mapping_key for row in rows if not mapping_definition_is_inactive(row)}
            completed_keys -= {item.id for item in definitions}
            if completed_keys:
                definitions_after = await repo.list_field_mappings(**scope, prepare_legacy=False)
                relationship_compile = await ontology_mapping_service.compile_selected_rule_canvases(
                    db, **scope, definitions=[item for item in definitions_after['mapping_definitions']
                                              if item['id'] in completed_keys and not item.get('has_executable_rule')],
                    updated_by=str(actor), commit_at_end=False,
                )
                if relationship_compile.get('rejected_items'):
                    raise ValueError('关系依赖的映射规则未通过编译')
                generated.extend(relationship_compile.get('generated_items', []))

        validations = []
        for item in generated:
            validation = await mapping_rule_canvas_service.validate_rule_canvas(
                db, **scope, mapping_definition_id=item["mapping_definition_id"], sample_rows=[],
                defer_commit=True, refresh_quality_report=False, persist_passed_sample_details=False,
            )
            summary = validation.get("summary") or {}
            if summary.get("failed_rows") or summary.get("status") in {"failed", "error"}:
                raise ValueError(f"映射 {item['mapping_definition_id']} 样例试跑失败")
            validations.append({"mapping_definition_id": item["mapping_definition_id"], "summary": summary})
        relationship_checks = []
        for key in sorted(requested_relationship_keys):
            check = await repo.validate_relationship(**scope, relationship_key=key)
            relationship_checks.append({
                "relationship_key": key,
                "materialization_status": check.get("materialization_status"),
                "instances_verified": check.get("instances_verified", False),
                "issues": check.get("issues", []),
            })
        final_mappings = (await repo.list_field_mappings(**scope, prepare_legacy=False))["mapping_definitions"]
        from app.schemas.field_mapping import mapping_definition_is_inactive

        affected_mapping_keys = {item.id for item in definitions} | set(removed_mapping_keys)
        affected_attributes = {
            (item.get('entity_key') or item.get('class_name'), item.get('attr_key') or item.get('name_en'))
            for item in attributes if 'source_field_refs' in item
        }
        mapped_attributes = set()
        for item in final_mappings:
            if mapping_definition_is_inactive(item):
                continue
            target = item.get('target') or {}
            attribute = (target.get('class_name'), target.get('attribute_name'))
            mapped_attributes.add(attribute)
            if attribute in affected_attributes:
                affected_mapping_keys.add(item['id'])
        unmapped_attributes = [
            {'entity_key': entity, 'attr_key': attribute}
            for entity, attribute in sorted(pair for pair in affected_attributes - mapped_attributes if all(pair))
        ]
        result = {
            "relationship_validation": relationship_checks,
            "identity_validation": identity_checks,
            "mapping_validation": validations,
            "outcome": "previewed" if preview else "applied",
            "effect": effect,
            "identity_feedback": identity,
            "mapping_keys": sorted(item['id'] for item in final_mappings
                                   if item['id'] in affected_mapping_keys and not mapping_definition_is_inactive(item)),
            "unmapped_attributes": unmapped_attributes,
            **({'next_action': '为未生成映射的属性提供明确的 field_mappings，重新预览后再提交。'}
               if unmapped_attributes else {}),
            "removed_mapping_keys": removed_mapping_keys,
            "affected_relationship_keys": sorted(set(dependent_edges) | set(relationship.get("relationship_keys", []))),
            "relationship_feedback": {**(entity_feedback.get("relationships") or {}), **relationship.get("binding_feedback", {})},
            "mapping_issues": entity_feedback.get("mapping_issues", []),
            "mapping_compile": mapping.get("compile", {}),
        }
        if preview:
            await savepoint.rollback()
        else:
            after = await repo.export_snapshot(**scope, prepare_legacy=False, validate_relationships=False)
            revision = await ensure_revision_for_snapshot(db, **scope, snapshot=after, created_by=actor)
            result["revision_id"] = revision.id
            await repo.create_change_set(
                **scope, change_type="remapping", summary="应用局部重映射",
                change_payload={"effect": effect, "changes_digest": digest(changes), "result": result},
                created_by=actor,
            )
            await savepoint.commit()
        return result
    except Exception:
        if savepoint.is_active:
            await savepoint.rollback()
        raise
