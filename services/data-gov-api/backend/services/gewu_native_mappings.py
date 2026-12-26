"""Native mapping orchestration using existing DataGov save and compile services."""

from types import SimpleNamespace

from sqlalchemy import select

from app.models import (
    DataSource, ExternalIdentity, OntologyAttribute, OntologyChangeSet, OntologyDomain, OntologyEntity,
    OntologyFieldMapping, OntologyModel, OntologyRelationship, Project, TableSchema,
)
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
from app.schemas.field_mapping import MappingDefinition
from app.services.mapping_rule_canvas_service import MappingRuleCanvasService
from app.services.ontology_mapping_service import ontology_mapping_service
from services.gewu_mapping_contract import (
    diagnose, mapping_effect, plan_write, definition_signature, resolve_source, visible_source,
)
from services.ontology_locks import ATTRIBUTE, ENTITY, attribute_target_key, load_effective_locks
from services.ontology_modeling_scope import (
    OntologyModelingScopeService, build_scope_inventory, datasource_resource_key,
)
from services.ontology_repository import OntologyRepository, _is_generated_identity_attribute
from services.tools.adapters.ontology._executors import _validate_llm_structuring_profile


def normalize(definition, project_id):
    # The native envelope is canonical already. Preserve false, empty separators and all typed parameters.
    return MappingDefinition.model_validate(definition).model_dump(exclude_none=True)


def validate_native_definition(row):
    """Keep facts, evidence and conversion parameters inside the native contract."""
    import re

    if not isinstance(row, dict) or set(row) - {
        "id", "source", "source_fields", "target", "semantic_mapping",
        "evidence_refs", "semantic_extraction_profile"
    }:
        raise ValueError("unsupported native mapping definition fields")
    if not isinstance(row.get("id"), str) or not re.fullmatch(r"[\w-]{1,255}", row["id"]):
        raise ValueError("a stable canonical mapping ID is required")
    extras = row.get("source_fields", [])
    if not isinstance(extras, list):
        raise ValueError("source_fields must be an array")
    for source in [row.get("source"), *extras]:
        if not isinstance(source, dict) or set(source) - {"datasource_id", "table_name", "field_name"}:
            raise ValueError("mapping sources require physical datasource/table/field keys only")
        if type(source.get("datasource_id")) is not int or source["datasource_id"] <= 0:
            raise ValueError("invalid datasource ID")
    target = row.get("target")
    if not isinstance(target, dict) or set(target) != {"class_name", "attribute_name"}:
        raise ValueError("mapping targets require stable object and attribute keys only")
    semantic = row.get("semantic_mapping")
    if not isinstance(semantic, dict) or semantic.get("is_manual") or semantic.get("source_lineage_type"):
        raise ValueError("native mappings cannot impersonate manual or generated rules")
    # Validate all conversion parameters using the existing shared schema.
    MappingDefinition.model_validate(row)
    steps = semantic.get("steps") or []
    if semantic.get("mapping_type") == "llm_structuring" or (
        semantic.get("mapping_type") == "compound" and steps and steps[0].get("type") == "llm_structuring"
    ):
        issues = _validate_llm_structuring_profile(
            row.get("semantic_extraction_profile"), target_class=target["class_name"],
            target_attribute=target["attribute_name"])
        if issues:
            raise ValueError("invalid extraction contract: " + str(issues))
    from services.ontology_enum_contract import validate_enum_map_targets_readable
    checks = [(semantic.get("mapping_type"), semantic)] + [
        (step.get("type"), step.get("params") or {}) for step in steps]
    for kind, params in checks:
        if kind == "enum_map":
            error = validate_enum_map_targets_readable(
                params.get("enum_mappings") or params.get("mappings") or params.get("mapping"),
                output_kind=params.get("output_kind"))
            if error:
                raise ValueError(error)


class MetadataScopeService(OntologyModelingScopeService):
    """Reuse scope resolution while projecting only noncredential source metadata."""

    async def load_inventory(self, project_id, *, datasource_ids=None):
        query = select(DataSource.id, DataSource.name, DataSource.type).where(DataSource.project_id == project_id)
        if datasource_ids:
            query = query.where(DataSource.id.in_(datasource_ids))
        sources = (await self.db.execute(query.order_by(DataSource.id))).all()
        tables = (await self.db.execute(select(TableSchema).where(
            TableSchema.data_source_id.in_([s.id for s in sources])).order_by(TableSchema.id))).scalars().all()
        return build_scope_inventory(sources, tables)

    async def load_row_scope_rows(self, project_id):
        rows = (await self.db.execute(select(
            DataSource.id, DataSource.config["row_scope"].label("row_scope")
        ).where(DataSource.project_id == project_id).order_by(DataSource.id))).all()
        return [{"resource_key": datasource_resource_key(row.id), "datasource_id": row.id,
                 "match_mode": str(row.row_scope.get("match_mode") or "any"),
                 "exclusions": row.row_scope["exclusions"]} for row in rows
                if isinstance(row.row_scope, dict) and row.row_scope.get("enabled") is not False
                and row.row_scope.get("exclusions")]


async def load_snapshot(db, project_id, ontology_id, *, user):
    """Read metadata only. Do not import legacy models or enrich with source values."""
    from app.services.authz.project_access import verify_project_access
    # This service's source read boundary is project access, as in /data-access/sources.
    # Fail closed before querying cached sources when identity or membership is unproven.
    if user is None or not getattr(user, 'id', None):
        raise ValueError('trusted source reader is required')
    await verify_project_access(project_id, user, db)
    scope = await MetadataScopeService(db).resolve_project(project_id)
    locks = await load_effective_locks(db, ontology_id=ontology_id)
    entities = (await db.execute(select(OntologyEntity).where(
        OntologyEntity.project_id == project_id, OntologyEntity.ontology_id == ontology_id
    ).order_by(OntologyEntity.id))).scalars().all()
    entity_by_id = {e.id: e for e in entities}
    attrs = (await db.execute(select(OntologyAttribute).where(
        OntologyAttribute.ontology_id == ontology_id
    ).order_by(OntologyAttribute.id))).scalars().all()
    sources = (await db.execute(select(DataSource.id, DataSource.type,
        DataSource.config["storage_mode"].label("storage_mode"),
        DataSource.config["capabilities"].label("capabilities")).where(
        DataSource.project_id == project_id).order_by(DataSource.id))).all()
    types = {s.id: "document_source" if OntologyRepository._is_document_datasource(SimpleNamespace(
        type=s.type, config={"storage_mode": s.storage_mode, "capabilities": s.capabilities}
    )) else str(s.type or "").lower() for s in sources}
    schemas = (await db.execute(select(TableSchema).where(
        TableSchema.data_source_id.in_(types)).order_by(TableSchema.id))).scalars().all() if types else []
    schema_records = []
    for table in schemas:
        aliases = sorted({str(s).strip().casefold() for s in (
            table.table_name, table.table_ref, table.table_comment,
            f"{table.schema_name}.{table.table_name}" if table.schema_name else None) if s})
        raw_columns = table.columns or []
        if isinstance(raw_columns, dict):
            raw_columns = raw_columns.get("columns") or raw_columns.get("fields") or []
        if not isinstance(raw_columns, list):
            raise ValueError("cached source columns must be an array")
        columns = []
        for col in raw_columns:
            if not isinstance(col, dict):
                continue
            source_ref = col.get("source_ref") if isinstance(col.get("source_ref"), dict) else {}
            names = sorted({str(s).strip().casefold() for s in (
                col.get("name"), col.get("field_name"), col.get("column_name"),
                source_ref.get("original_name")) if s})
            name = col.get("name") or col.get("field_name") or col.get("column_name") or source_ref.get("original_name") or ""
            fields = [item for item in scope.inventory if item.target_type == "field"
                      and item.table_schema_id == table.id and str(item.field_name or "").casefold() in names]
            # Effective leaf state already incorporates field-level include exceptions.
            excluded = not fields or any(scope.is_excluded(item.resource_key) for item in fields)
            columns.append({"field_name": name, "aliases": names, "metadata": col, "excluded": excluded})
        schema_records.append({"datasource_id": table.data_source_id, "table_name": table.table_name,
                               "aliases": aliases, "columns": columns})
    versions = (await db.execute(select(OntologyMappingRuleVersion).where(
        OntologyMappingRuleVersion.project_id == project_id,
        OntologyMappingRuleVersion.ontology_id == ontology_id
    ).order_by(OntologyMappingRuleVersion.version_no.desc(), OntologyMappingRuleVersion.id.desc()))).scalars().all()
    latest = {}
    for version in versions:
        latest.setdefault(version.mapping_definition_id, version)
    canvas = MappingRuleCanvasService()
    mappings = (await db.execute(select(OntologyFieldMapping).where(
        OntologyFieldMapping.project_id == project_id, OntologyFieldMapping.ontology_id == ontology_id
    ).order_by(OntologyFieldMapping.id))).scalars().all()
    mapping_records = []
    for m in mappings:
        version = latest.get(m.mapping_key)
        readiness = await canvas._version_execution_readiness(db, version)
        ir_snapshot = version.ir_snapshot if version and isinstance(version.ir_snapshot, dict) else {}
        ir = ir_snapshot.get("mapping_ir")
        ir_issues = canvas.mapping_ir_contract_issues(ir) if isinstance(ir, dict) and ir else [
            {"code": "mapping_ir_missing", "message": "No executable mapping IR is stored."}]
        if ir_issues:
            readiness = {"executable": False, "issues": [*(readiness.get("issues") or []), *ir_issues]}
        raw = m.raw_payload if isinstance(m.raw_payload, dict) else {}
        if any(raw.get(key) is not None and not isinstance(raw[key], dict)
               for key in ("source", "semantic_mapping")):
            raise ValueError("historical mapping source and semantics must be objects")
        # Preserve every historical conversion parameter for revision and readback guards.
        definition = {**raw, "id": m.mapping_key,
                      "source": {**(raw.get("source") or {}), "datasource_id": m.datasource_id,
                                 "table_name": m.table_name, "field_name": m.field_name},
                      "semantic_mapping": {**(raw.get("semantic_mapping") or {}), "mapping_type": m.mapping_type}}
        mapping_records.append({
            "key": m.mapping_key, "attribute_id": m.attribute_id, "definition": definition,
            "status": str(m.status or "").lower(), "suppressed": bool(m.scope_suppressed),
            "rule_readiness": {**readiness, "version_id": version.id if version else None,
                               "validation": version.validation_summary if version else None,
                               "freshness": "not_evaluated"},
            "updated_at": str(m.updated_at),
            "rule_revision": {"updated_at": str(version.updated_at), "schema": version.schema_fingerprint,
                              "data": version.data_fingerprint, "policy": version.policy_revision,
                              "status": version.status, "id": version.id,
                              "graph": version.graph_snapshot, "ir": version.ir_snapshot} if version else None,
        })
    attribute_records = []
    for a in attrs:
        entity = entity_by_id.get(a.entity_id)
        if entity is None:
            raise ValueError("attribute entity is outside the current project/model")
        entity_lock = locks.get((ENTITY, entity.entity_key)) or {}
        attribute_records.append({
            "id": a.id, "object_key": entity.entity_key, "attribute_key": a.attr_key,
            "data_type": a.data_type, "enabled": a.enabled is not False,
            "sources": [ref for ref in OntologyRepository._attribute_source_field_records(a.source_field_refs) if ref],
            "simple_source": OntologyRepository._direct_attribute_source_field(a.source_field_refs),
            "identity": (_is_generated_identity_attribute(a) or bool(
                a.source_field_refs.get("identity_rule") if isinstance(a.source_field_refs, dict) else False)),
            "constraints": a.constraint_spec or {}, "evidence_refs": a.evidence_refs or [],
            "locked": ((ATTRIBUTE, attribute_target_key(entity.entity_key, a.attr_key)) in locks
                       or bool(entity_lock and entity_lock.get("cascade", True))),
            "source_field_refs": a.source_field_refs, "description": a.description,
            "updated_at": str(a.updated_at),
        })
    # Relationship-binding refresh in the reused saver must not mutate unrelated structure.
    structure = {}
    for model in (OntologyEntity, OntologyAttribute, OntologyDomain, OntologyRelationship):
        rows = (await db.execute(select(*model.__table__.columns).where(
            model.ontology_id == ontology_id).order_by(model.id))).mappings().all()
        structure[model.__tablename__] = [dict(row) for row in rows]
    model = await db.get(OntologyModel, ontology_id, populate_existing=True)
    if model is None or model.project_id != project_id or model.status != "draft":
        raise ValueError("current editable ontology changed")
    return {"project_id": project_id, "ontology_id": ontology_id, "scope_hash": scope.scope_hash,
            "model": {"version": model.version, "status": model.status, "updated_at": str(model.updated_at)},
            "scope_revision": scope.revision, "attributes": attribute_records, "mappings": mapping_records,
            "preserved_structure": structure,
            "datasource_types": types, "schemas": schema_records,
            "entities": [{"key": e.entity_key, "source_refs": e.source_refs, "evidence_refs": e.evidence_refs,
                          "identity_rule": OntologyRepository(db)._bound_entity_identity_rule(e),
                          "updated_at": str(e.updated_at)} for e in entities]}


async def write_mappings(db, *, project_id, ontology_id, payload, conversation, session_id,
                         platform_session_id, actor, proof, secret, user):
    """Save additions atomically, then expose compilation and readback separately."""
    # Check the raw envelope before the shared schema supplies optional defaults.
    if set(payload) - {"field_mappings", "expected_revision", "scope_hash"}:
        raise ValueError("unsupported native mapping payload")
    rows = payload.get("field_mappings")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError("field_mappings must contain 1 to 200 definitions")
    for row in rows:
        validate_native_definition(row)
    normalized = [normalize(row, project_id) for row in rows]
    if user is None or user.id != actor:
        raise ValueError('trusted source reader does not match the writer')
    before = await load_snapshot(db, project_id, ontology_id, user=user)
    for row in normalized:
        for source in [row["source"], *row.get("source_fields", [])]:
            if visible_source(before, source) is None:
                raise ValueError('source visibility is unverified; request access and diagnose again')
            column, error = resolve_source(before, source)
            if error:
                raise ValueError(error)
            source.update(table_name=column["table_name"], field_name=column["field_name"])
    additions, unchanged = plan_write(before, {**payload, "field_mappings": normalized})
    from services.gewu_structure_store import verify_proof
    effect = mapping_effect(project_id, ontology_id, platform_session_id, payload)
    approval = verify_proof(proof, secret, project_id, ontology_id, platform_session_id, effect,
                            prefix="gewu.mapping.v1:")
    current_project = await db.get(Project, project_id, populate_existing=True)
    domain = str((current_project.config or {}).get("platform_domain_id") or "") if current_project else ""
    if not domain:
        raise ValueError("missing platform domain binding")
    identity_query = select(ExternalIdentity.external_user_id).where(
        ExternalIdentity.provider == "ontoplato", ExternalIdentity.local_user_id == actor,
        ExternalIdentity.external_user_id.startswith(domain + ":", autoescape=True))
    identities = (await db.scalars(identity_query.with_for_update())).all()
    if len(identities) != 1 or identities[0] != domain + ":" + approval["user"] or approval["domain"] != domain:
        raise ValueError("platform confirmation identity does not match the current actor")
    existing_payloads = (await db.execute(select(OntologyChangeSet.change_payload).where(
        OntologyChangeSet.project_id == project_id, OntologyChangeSet.ontology_id == ontology_id,
        OntologyChangeSet.change_type == "gewu_mapping").order_by(OntologyChangeSet.id))).scalars().all()
    if any(isinstance(item, dict) and item.get("intent") == approval["intent"] for item in existing_payloads):
        raise ValueError("mapping confirmation already executed; read back without resubmitting")
    if additions:
        await ontology_mapping_service.save_mapping_definitions(
            db, project_id, [MappingDefinition.model_validate(row) for row in additions],
            ontology_id=ontology_id, updated_by=str(conversation.owner_user_id), commit_at_end=False)
        await db.flush()
    # Verify full submitted semantics in the same project and ontology, before compilation.
    saved = await load_snapshot(db, project_id, ontology_id, user=user)
    by_key = {m["key"]: m for m in saved["mappings"]}
    if any(row["id"] not in by_key or definition_signature(row) !=
           definition_signature(by_key[row["id"]]["definition"]) for row in normalized):
        raise ValueError("mapping semantic readback failed")
    def verify_preserved(snapshot):
        current = {m["key"]: m for m in snapshot["mappings"]}
        expected_keys = {m["key"] for m in before["mappings"]} | {row["id"] for row in additions}
        if set(current) != expected_keys or any(snapshot[k] != before[k]
                                               for k in ("attributes", "entities", "preserved_structure")):
            raise ValueError("unrelated model structure or mapping set changed; rolling back the entire batch")
        for old in before["mappings"]:
            row = current.get(old["key"])
            if row is None or any(row[k] != old[k] for k in ("attribute_id", "status", "suppressed", "rule_revision", "updated_at")) or (
                definition_signature(row["definition"]) != definition_signature(old["definition"])
            ):
                raise ValueError("unrelated mapping changed; rolling back the entire batch")

    verify_preserved(saved)
    compile_summary = {"skipped": "unchanged_request", "generated_count": 0, "rejected_count": 0}
    if additions:
        from services.tools.adapters.ontology import _auto_compile_mapping_rules_after_write
        attribute_ids = sorted({by_key[row["id"]]["attribute_id"] for row in additions})
        # The existing adapter returns compile/trial rejections explicitly.
        # Unexpected transaction failures propagate to the outer request rollback.
        compile_summary = await _auto_compile_mapping_rules_after_write(
            db, project_id=project_id, ontology_id=ontology_id, conversation=conversation,
            session_id=session_id, attribute_ids=attribute_ids, complete_results=True, raise_on_error=True)
        if not isinstance(compile_summary, dict) or compile_summary.get("error"):
            raise ValueError("unexpected mapping compilation failure; rolling back the entire batch")
    after = await load_snapshot(db, project_id, ontology_id, user=user)
    verify_preserved(after)
    final_keys = {m["key"]: m for m in after["mappings"]}
    if any(row["id"] not in final_keys or definition_signature(row) !=
           definition_signature(final_keys[row["id"]]["definition"]) for row in normalized):
        raise ValueError("post-compile mapping semantic readback failed")
    diagnostic = diagnose(after)
    audit = None
    if additions:
        audit = await OntologyRepository(db).create_change_set(
            project_id=project_id, ontology_id=ontology_id, change_type="gewu_mapping",
            summary="格物字段映射增量保存、规则编译和定向验证",
            change_payload={**approval, "effect": effect, "expected_revision": payload["expected_revision"],
                            "scope_hash": payload["scope_hash"], "field_mappings": additions,
                            "saved_mapping_count": len(additions)},
            created_by=actor, conversation_id=conversation.conversation_id, agent_run_id=approval["run"],
        )
    return {"success": True, "outcome": "applied" if additions else "unchanged",
            **({"change_set_id": audit["change_set_id"]} if audit else {}),
            "saved_mapping_count": len(additions), "unchanged_mapping_keys": unchanged,
            "verification": {"verified": True, "requested_mapping_count": len(normalized),
                             "verified_mapping_keys": [row["id"] for row in normalized]},
            "deterministic_completion": {"compile": compile_summary},
            "mapping_diagnostic": diagnostic, "sync_readiness": "not_evaluated",
            "refresh_events": ["refresh_mapping"]}
