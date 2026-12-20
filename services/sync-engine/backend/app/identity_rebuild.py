"""A full scan is still an upsert. Never send a changed identity generation to an old sink."""
import asyncio
import hashlib
import json
import re
from datetime import datetime, timezone

from app.pipeline.identity_attribute_contract import is_generated_identity_attribute
from app.publication.context import publication_namespace
from app.target_scope_baselines import incomplete_write
from app.targets.destination import digest, inspect_sql_tables, physical_location
from app.targets.field_writers import CAPABILITIES, field_writer

_NAME = re.compile(r"dg_rebuild_[0-9a-f]{18}\Z")


class IsolatedTargetRequired(ValueError):
    def __init__(self, generation, current_space, kind, collisions=()):
        self.generation = generation
        self.kind = kind
        self.current_space = current_space
        self.collisions = sorted(collisions)[:8]
        super().__init__(f"{kind} 目标空间「{current_space}」已有数据或归属其他身份版本。可在独立空间「{generation}」重建。")


class PostgresRebuildTargetRequired(IsolatedTargetRequired):
    def __init__(self, generation, current_schema, collisions=()):
        super().__init__(generation, current_schema, "PostgreSQL", collisions)


class FullScopeRequired(ValueError):
    """The target has no complete coverage for the requested incremental window."""

    code = "destination_scope_full_required"
    action = "read_full_scope"

    def __init__(self, message, *, missing_structure=()):
        super().__init__(message)
        self.missing_structure = sorted(missing_structure)


class IncompleteInitialScope(FullScopeRequired):
    code = "destination_scope_has_skips"
    action = "repair_selected_mappings"


class UnsupportedFieldWriters(FullScopeRequired):
    code = "target_field_writer_unsupported"
    action = "check_target_capabilities"

    def __init__(self, target, fields):
        self.fields = fields
        super().__init__(f"字段取值已编译，但 {target} 写入器尚不支持下列字段的维护语义：" + "、".join(fields))


class RequiredMappingsMissing(IncompleteInitialScope):
    code = "target_required_fields_unmapped"

    def __init__(self, fields):
        super().__init__("本次同步范围内下列必填属性没有可执行取值规则：" + "、".join(fields)
                         + "。请在映射中核对这些属性的来源或生成依据，更新映射后重新派发。")
        self.fields = fields


def validate_required_mappings(plan, selected, *, target_type=None, skips=None, skipped_scans=()):
    from app.pipeline.orchestrator import class_source_scans
    from app.targets.m3.schema import m3_field_name

    _, match_source = class_source_scans({"sources": plan.get("sources") or [], "classes": [], "class_table_raw": {}})
    skipped_attributes = (skips or {}).get("class_attributes") or {}
    inactive = set(skipped_scans)
    mapped = set()
    for rule in (plan.get("mapping") or {}).get("rules") or []:
        ir = rule.get("mapping_ir") or {}
        source = next(iter(ir.get("source_refs") or []), {})
        if (str(rule.get("status") or "").strip().lower() not in {"ready", "published"}
                or not isinstance(source, dict)
                or not all(source.get(key) for key in ("datasource_id", "table_name", "field_name"))
                or not (match_source(source["table_name"], source) - inactive)):
            continue
        dest = ir.get("target_ref") or {}
        if dest.get("field_name") not in skipped_attributes.get(dest.get("entity_key"), []):
            mapped.add((dest.get("entity_key"), dest.get("field_name")))
    missing = []
    unsupported = []
    for entity in (plan.get("ontology") or {}).get("classes") or []:
        name = entity.get("class_name") or entity.get("entity_key")
        if selected is not None and name not in selected:
            continue
        writer_fields = {}
        for attr in entity.get("attributes") or []:
            field = attr.get("field_name") or attr.get("attr_key")
            has_mapping = (name, field) in mapped or (entity.get("entity_key"), field) in mapped
            if target_type in {"m3", "onn"} and m3_field_name(field) == "id":
                continue
            writer = field_writer(plan, entity.get("entity_key") or name, attr, target_type)
            if writer:
                if has_mapping:
                    raise ValueError(f"{name}.{field} 同时存在来源映射与系统取值，请检查发布计划中的映射冲突。")
                if writer in writer_fields:
                    raise ValueError(f"{name}.{field} 与 {name}.{writer_fields[writer]} 重复声明系统维护语义 {writer}")
                writer_fields[writer] = field
                if target_type and writer not in CAPABILITIES.get(target_type, ()):
                    unsupported.append(f"{name}.{field} ({writer})")
                continue
            if (field and not is_generated_identity_attribute(attr)
                    and (attr.get("required") or attr.get("nullable") is False)
                    and not has_mapping):
                missing.append(f"{name}.{field}")
    if unsupported:
        raise UnsupportedFieldWriters(target_type, unsupported)
    if missing:
        raise RequiredMappingsMissing(missing)


def check_destination_mappings(plan, target, sync_scope, skips=None):
    from app.pipeline.mapping_ir import _class_identity_rule
    from app.pipeline.orchestrator import resolve_pipeline_scope
    from app.publication.quality import build_execution_skip_scope, data_sync_skip_receipts

    kind = target.get("target_type")
    if kind not in {"postgresql", "mysql", "dm", "dameng", "m3", "onn"} or sync_scope.get("write_data") is False:
        return
    classes = (plan.get("ontology") or {}).get("classes") or []
    if not (plan.get("mapping") or {}).get("system_field_writers") and not any(attr.get("required") or attr.get("nullable") is False or
               ((attr.get("constraint_spec") or {}).get("physical") or {}).get("postgresql_write_role")
               for cls in classes for attr in cls.get("attributes") or []):
        return
    if skips is None:
        skips = build_execution_skip_scope(data_sync_skip_receipts(plan, sync_scope=sync_scope))
    execution = resolve_pipeline_scope(plan, sync_scope, skips, validate_sources=False)
    scoped = execution["enabled_classes"]
    release = plan.get("release_scope") or {}
    if scoped is None and (release.get("scope_type") == "incremental" or release.get("source_tables") or release.get("source_revisions")):
        scoped = execution.get("source_backed_classes")
    selected = {cls.get("class_name") or cls.get("entity_key") for cls in classes
                if _class_identity_rule(cls).get("primary_source_table")} - set(skips.get("classes") or [])
    if kind == "postgresql" and any("postgresql_write_role" in ((attr.get("constraint_spec") or {}).get("physical") or {})
                                    for cls in classes for attr in cls.get("attributes") or []):
        from app.targets.sql.model import compile_sql_target_model
        compile_sql_target_model(plan, target_type=kind)
    validate_required_mappings(plan, selected if scoped is None else selected & scoped, target_type=kind, skips=skips,
                               skipped_scans=execution["skipped_scan_ids"])


class TargetInspectionUnavailable(ValueError):
    """A failed catalog read cannot establish whether a target is empty."""


def rebuild_destination(plan, target, *, namespace=None, inspected=False):
    generation = (plan.get("ontology") or {}).get("identity_rebuild_namespace")
    params = {}
    kind = str(target.get("target_type") or "").lower()
    if kind in {"m3", "onn", "file", "mql", "mql_file"}:
        actual = namespace if namespace is not None else (plan.get("ontology") or {}).get("publish_namespace") or (plan.get("ontology") or {}).get("namespace")
    elif kind == "postgresql":
        from app.targets.plugins.postgresql.driver import postgresql_connection_params
        params = postgresql_connection_params(target) if generation else {}
        actual = (target.get("config") or {}).get("schema", "public")
    elif kind == "mysql":
        from app.targets.plugins.mysql.driver import mysql_connection_params
        params = mysql_connection_params(target)
        actual = params.get("database")
    elif kind in {"dm", "dameng"}:
        from app.targets.plugins.dm.driver import dm_connection_params
        params = dm_connection_params(target)
        actual = params.get("schema") or params.get("user")
    elif kind == "platform":
        # The platform target (data-engine domain/sandbox) is provisioned separately as an isolated
        # write space; acceptance of the identity rebuild authorizes that namespace for this generation.
        actual = generation or str((target.get("config") or {}).get("sandbox_id")
                                   or (target.get("config") or {}).get("domain_id") or "")
    else:
        if generation:
            raise ValueError("该目标没有隔离全量重建能力，请选择独立 M3 命名空间或数据库目标。")
        return None
    if not generation:
        if _NAME.fullmatch(str(actual or "").lower()):
            raise ValueError("此目标空间专用于全量重建，不能写入旧版本或未绑定的工作稿。")
        return None
    if not _NAME.fullmatch(str(generation)) or (actual != generation and not inspected) or (kind in {"m3", "onn", "file", "mql", "mql_file"} and publication_namespace(plan) != actual):
        if kind == "postgresql" and _NAME.fullmatch(str(generation)):
            raise PostgresRebuildTargetRequired(generation, actual)
        raise ValueError(f"请为此次全量重建选择独立目标空间 {generation}，不可写入原目标空间。")
    location = physical_location(target, actual)
    if location:
        return generation + ":" + digest(location)
    return _legacy_key(generation, target, actual, params)


def _legacy_key(generation, target, actual, params):
    kind = target.get("target_type")
    parts = [target.get("id") or target.get("target_id"), "m3" if kind == "onn" else kind,
             target.get("endpoint"), actual, {k: v for k, v in params.items()
             if k in ("host", "server", "port", "database", "dbname", "unix_socket")}]
    return generation + ":" + hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _legacy_ownership(connection, project_id, generation, physical):
    """Adopt only the projections proved by the original frozen plan and connection."""
    from app.targets.secrets import runtime_release_target_snapshot
    from app.targets.destination import projected_names
    with connection() as conn:
        rows = conn.execute("""select b.target_summary, a.artifact_key, p.content
            from release_artifacts a join release_batches b on b.id=a.batch_id
            join release_artifacts p on p.batch_id=b.id and p.artifact_type='publication_plan_snapshot'
            where b.project_id=? and a.artifact_type='identity_rebuild_completed'
            and a.artifact_key like ?""", (project_id, generation + ":%")).fetchall()
    owned = set()
    for row in rows:
        prior = row["content"]
        if isinstance(prior, str):
            prior = json.loads(prior)
        if (prior.get("ontology") or {}).get("identity_rebuild_namespace") != generation:
            continue
        targets = row["target_summary"]
        for frozen in json.loads(targets) if isinstance(targets, str) else targets:
            target = runtime_release_target_snapshot(frozen)
            kind = target.get("target_type")
            from app.targets.plugins.postgresql.driver import postgresql_connection_params
            from app.targets.plugins.mysql.driver import mysql_connection_params
            from app.targets.plugins.dm.driver import dm_connection_params
            driver = {"postgresql": postgresql_connection_params, "mysql": mysql_connection_params,
                      "dameng": dm_connection_params, "dm": dm_connection_params}.get(kind)
            if physical_location(target, generation) != physical:
                continue
            if _legacy_key(generation, target, generation, driver(target) if driver else {}) == row["artifact_key"]:
                owned.update(projected_names(target, prior))
    return owned


def complete_scope(plan, sync_scope, skip_scope=None):
    scope = plan.get("release_scope") or {}
    classes = {c.get("class_name") or c.get("entity_key") for c in (plan.get("ontology") or {}).get("classes", [])}
    return (_full_input(plan, sync_scope, skip_scope)
            and not scope.get("api_source_sync") and not scope.get("api_source_dispatch_key")
            and all(not s.get("selected_classes") or set(s["selected_classes"]) == classes
                    for s in (scope, sync_scope)))


def require_initial_full(connection, project_id, key, complete):
    if not key or complete:
        return
    with connection() as conn:
        row = conn.execute("""select 1 from release_artifacts a join release_batches b on b.id=a.batch_id
            where b.project_id=? and a.artifact_type='identity_rebuild_completed' and a.artifact_key=? limit 1""", (project_id, key)).fetchone()
    if not row:
        raise ValueError("新目标空间尚无成功的全量重建记录，请先同步所有对象及关系，不要限定行数或选择增量。")


def record_full(connection, batch_id, key, complete, result, *, plan=None):
    if not (key and complete and result.get("write_outcome") == "completed" and not incomplete_write(result)
            and not result.get("skipped_api_relations")):
        return
    content = {"model_contract": _model_contract(plan or {}),
               "required_names": (result.get("destination_scope") or {}).get("required_names", []),
               "completed_scan_ids": sorted({row["scan_id"] for row in result.get("scan_reports") or []
                                             if row.get("scan_id") and not row.get("limited")
                                             and row.get("revision_verified", True)})}
    with connection() as conn:
        conn.execute("""insert into release_artifacts (batch_id,artifact_type,artifact_key,artifact_version,content,artifact_metadata,created_at)
            values (?,'identity_rebuild_completed',?,'v2',?,'{}',?)""", (batch_id, key, json.dumps(content), datetime.now(timezone.utc).isoformat()))


def _model_contract(plan):
    ontology = plan.get("ontology") or {}
    binding = plan.get("version_binding") or {}
    semantic = ontology.get("semantic_revision_hash") or binding.get("semantic_revision_hash")
    mapping = ontology.get("mapping_bundle_hash") or binding.get("mapping_bundle_hash")
    parts = [ontology.get("publish_namespace") or ontology.get("namespace"),
             semantic or [ontology.get("classes"), ontology.get("relationships")], mapping or plan.get("mapping")]
    if writers := (plan.get("mapping") or {}).get("system_field_writers"):
        parts.append(writers)
    return digest(parts)


def _api_bindings(api):
    return sorted({str(value) for value in (api.get("resource_binding_ids") or [api.get("resource_binding_id")]) if value})


def _scope_signature(plan, sync_scope, *, qualify_bindings=True):
    release = plan.get("release_scope") or {}
    api = release.get("api_source_sync") or {}
    classes = sorted(sync_scope.get("selected_classes") or release.get("selected_classes") or [])
    resources = api.get("resource_ids") or ([api["resource_id"]] if api.get("resource_id") else [])
    signature = [sorted(resources), classes, _model_contract(plan),
                 bool(sync_scope.get("include_related_classes", release.get("include_related_classes", True)))]
    bindings = _api_bindings(api)
    if qualify_bindings and bindings:
        signature.append(bindings)
    return digest(signature)


def _required_projection(target, plan, sync_scope, skips, execution=None):
    """Physical relations are native M3 edges, SQL link tables or FK columns."""
    from app.pipeline.orchestrator import resolve_pipeline_scope
    from app.targets.sql.identifiers import safe_identifier

    scope = execution or resolve_pipeline_scope(plan, sync_scope, skips, validate_sources=False)
    selected = scope["enabled_classes"]
    classes = [item for item in plan["ontology"]["classes"]
               if (selected is None or (item.get("class_name") or item.get("entity_key")) in selected)
               and (item.get("class_name") or item.get("entity_key")) not in (skips or {}).get("classes", [])]
    enabled = scope.get("enabled_relationship_keys")
    if enabled is None:
        from app.publication.context import is_materializable_relationship, waived_relationship_keys
        from app.publication.published_release import published_release_is_legacy
        ontology = plan["ontology"]
        waived = waived_relationship_keys(plan)
        legacy = published_release_is_legacy(ontology, plan.get("project_id"))
        enabled = {edge.get("relationship_key") or edge.get("edge_name")
                   for edge in ontology.get("relationships") or ontology.get("relations") or []
                   if is_materializable_relationship(edge, waived_relationship_keys=waived,
                                                     allow_legacy_published=legacy and not edge.get("relationship_definition"))}
    excluded = set(scope.get("skipped_api_relations") or []) | set((skips or {}).get("relationships") or [])
    kind = target["target_type"]
    if kind in {"m3", "onn"}:
        from app.targets.m3.mql import M3MQLContract
        from app.targets.m3.schema import m3_class_name

        contract = M3MQLContract(plan)
        tables = {m3_class_name(item) for item in classes}
        edges = {"edge:" + contract.relation_names[key] for key, rel in contract.relations.items()
                 if key not in excluded and (enabled is None or key in enabled)
                 and {m3_class_name(rel.get("from_class")), m3_class_name(rel.get("to_class"))} <= tables}
        return tables, edges

    from app.targets.sql.model import compile_sql_target_model
    tables = {safe_identifier(item.get("entity_key") or item["class_name"]) for item in classes}
    included = tables.copy()
    columns = set()
    model = compile_sql_target_model(plan, target_type=kind)
    physical_table = str
    physical_column = str
    if kind in {"dm", "dameng"}:
        from app.targets.plugins.dm.sink import DMSink
        physical_table = DMSink(target)._physical_table_name
    if kind == "postgresql":
        from app.targets.plugins.postgresql.identifiers import postgresql_physical_identifier
        physical_column = postgresql_physical_identifier
    for key, relation in model.relations.items():
        if key in excluded or (enabled is not None and key not in enabled):
            continue
        if {relation.from_table, relation.to_table} <= included:
            tables.add(relation.table)
            fields = (relation.from_column, relation.to_column) if relation.kind == "link" else (relation.column,)
            columns.update(f"{physical_table(relation.table)}.{physical_column(field)}" for field in fields)
    return {physical_table(name) for name in tables}, columns


def _incremental_input(plan):
    release = plan.get("release_scope") or {}
    api = release.get("api_source_sync") or {}
    return bool(release.get("scope_type") == "incremental"
                or any(scan.get("incremental_data_revision_id") or scan.get("incremental_data_revision_ids")
                       or scan.get("incremental_change_set_id") for scan in plan.get("sources") or [])
                or release.get("source_change_set_id") or release.get("source_revisions") or release.get("source_tables")
                or api.get("read_mode") == "incremental" or (api.get("window") or {}).get("lower_bound"))


def _full_input(plan, sync_scope, skips):
    release = plan.get("release_scope") or {}
    if (sync_scope.get("write_data") is False or any((skips or {}).values())
            or any(s.get("class_row_limits") for s in (release, sync_scope))
            or release.get("source_change_set_id")):
        return False
    api = release.get("api_source_sync")
    if api:
        return bool(release.get("api_source_dispatch_key") and api.get("read_mode") == "full"
                    and api.get('row_limit') is None and not (api.get("window") or {}).get("lower_bound"))
    return release.get("scope_type", "full") in {"full", "full_incremental"} and not _incremental_input(plan)


async def assess_destination(connection, project_id, plan, target, sync_scope, *, namespace=None,
                             skips=None, reserve_batch=None, check_required_fields=False):
    """Reserve a verified empty projection under the writer lock before the first DDL.

    A reservation survives partial commits but never certifies an incremental window.
    Preflight calls only read. Normal bulk writes never probe catalogs per row or batch.
    """
    ontology = plan.get("ontology") or {}
    generation = ontology.get("identity_rebuild_namespace")
    actual = namespace or ontology.get("publish_namespace") or ontology.get("namespace")
    if check_required_fields:
        check_destination_mappings(plan, target, sync_scope, skips)
    physical = physical_location(target, actual)
    if not physical:
        return rebuild_destination(plan, target, namespace=namespace), None
    location = digest(physical)
    with connection() as conn:
        owner = conn.execute("select project_id,generation,identity_namespace,owned_names from identity_destination_bindings "
                             "where location=?", (location,)).fetchone()
    if owner and (owner["project_id"] != project_id or owner["generation"] != generation
                  or owner["identity_namespace"] not in {None, actual}):
        if generation and owner["project_id"] == project_id:
            if physical[0] == "postgresql":
                raise PostgresRebuildTargetRequired(generation, physical[-1])
            raise IsolatedTargetRequired(generation, physical[-2] if physical[0] == "dm" else physical[-1], physical[0])
        raise ValueError("目标位置已被其他项目或身份版本占用，请使用独立目标空间。")
    rebuild_key = rebuild_destination(plan, target, namespace=namespace, inspected=True)
    incremental = _incremental_input(plan)
    if not generation and (not (ontology.get("relationships") or ontology.get("relations"))
                           or (reserve_batch is None and not incremental)):
        return rebuild_key, None
    # Ordinary targets share no ownership reservation. Their proofs still belong to one physical location.
    key = rebuild_key or f"projection:{project_id}:{location}"
    signature = _scope_signature(plan, sync_scope)
    scope_key = key + ":" + signature
    from app.pipeline.orchestrator import resolve_pipeline_scope
    execution = resolve_pipeline_scope(plan, sync_scope, skips, validate_sources=False)
    scoped_execution = execution
    release = plan.get("release_scope") or {}
    if execution["enabled_classes"] is None and (release.get("source_tables") or release.get("source_revisions")):
        scans = [s for s in plan.get("sources") or [] if s["scan_id"] not in execution["skipped_scan_ids"]]
        if scans and all("outputs" in (s.get("scope_coverage") or {}) for s in scans):
            outputs = {item for s in scans for item in s["scope_coverage"]["outputs"]}
            objects = {item[7:] for item in outputs if item.startswith("object:")}
            edges = {item[9:] for item in outputs if item.startswith("relation:")}
            for edge in ontology.get("relationships") or ontology.get("relations") or []:
                if (edge.get("relationship_key") or edge.get("edge_name")) in edges:
                    objects.update((edge.get("from_class"), edge.get("to_class")))
            scoped_execution = {**execution, "enabled_classes": objects, "enabled_relationship_keys": edges}
    required_names, required_members = _required_projection(target, plan, sync_scope, skips, scoped_execution)
    all_names, all_members = required_names, required_members
    if (reserve_batch is not None and owner) or (not generation and (reserve_batch is not None or not all_members)):
        all_names, all_members = _required_projection(
            target, {**plan, "release_scope": {}}, {}, {}, {"enabled_classes": None})
    if not generation and not all_members:
        return rebuild_key, None
    written_classes = execution["enabled_classes"]
    if written_classes is None:
        written_classes = execution.get("source_backed_classes", ())
    written_classes = sorted(set(written_classes) - set((skips or {}).get("classes") or []))
    api = (plan.get("release_scope") or {}).get("api_source_sync") or {}
    resource_scope = digest([sorted(api.get("resource_ids") or ([api["resource_id"]] if api.get("resource_id") else [])),
                             _api_bindings(api)])
    required = required_names | required_members
    bindings = _api_bindings((plan.get("release_scope") or {}).get("api_source_sync") or {})
    legacy_key = key + ":" + _scope_signature(plan, sync_scope, qualify_bindings=False) if bindings else None
    with connection() as conn:
        evidence = conn.execute("""select a.artifact_type, a.content from release_artifacts a
            join release_batches b on b.id=a.batch_id where b.project_id=? and
            ((a.artifact_type='identity_rebuild_completed' and a.artifact_key=? and a.content::jsonb->>'model_contract'=? and
                coalesce(a.content::jsonb->'completed_scan_ids','[]'::jsonb) @> ?::jsonb) or
             (a.artifact_type='identity_scope_completed' and (a.artifact_key=?
                 or (a.artifact_key like ? and a.content::jsonb->>'model_contract'=?
                     and a.content::jsonb->>'resource_scope'=? and a.content::jsonb->'classes' @> ?::jsonb
                     and a.content::jsonb->'required_names' @> ?::jsonb and a.content::jsonb->'required_members' @> ?::jsonb)
                 or (a.artifact_key=? and exists (
                 select 1 from release_artifacts p
                 cross join lateral (select p.content::jsonb->'release_scope'->'api_source_sync' api) frozen
                 where p.batch_id=a.batch_id and p.artifact_type='publication_plan_snapshot'
                 and array(select distinct binding from jsonb_array_elements_text(
                    case when jsonb_typeof(api->'resource_binding_ids')='array' and api->'resource_binding_ids'<>'[]'::jsonb
                         then api->'resource_binding_ids'
                         else jsonb_build_array(api->'resource_binding_id') end
                 ) binding where binding is not null order by binding)=?::text[])))))
            and not exists (select 1 from target_projection_invalidations drift
                where drift.destination_key=? and drift.member=any(?::text[]) and drift.receipt_boundary>a.id)
            order by a.id desc limit 1""",
            (project_id, key, _model_contract(plan), json.dumps(["binding-" + value for value in bindings]),
             scope_key, key + ":%", _model_contract(plan), resource_scope, json.dumps(written_classes),
             json.dumps(sorted(required_names)), json.dumps(sorted(required_members)),
             legacy_key, bindings, key, sorted(required))).fetchone()
        prior_loss = None
        if not generation and incremental and not evidence and required:
            prior_loss = conn.execute("""select 1 from target_projection_invalidations
                where destination_key=? and member=any(?::text[]) limit 1""", (key, sorted(required))).fetchone()
    if physical[0] == "m3":
        from app.targets.m3.builtin_namespaces import is_m3_builtin_namespace
        from app.targets.m3.client import M3Transport
        from app.targets.m3.mql import M3MQLContract
        if generation and is_m3_builtin_namespace(actual):
            raise ValueError("系统命名空间不可用于身份重建")
        contract = M3MQLContract(plan)
        planned = set(contract.classes)
        try:
            transport = await M3Transport.connect(target)
            try:
                fields, edge_names = await transport.fetch_schema(contract.namespace)
                present = writable = set(fields)
                present_members = {"edge:" + name for name in edge_names}
            finally:
                await transport.close()
        except Exception as exc:
            raise TargetInspectionUnavailable("无法读取所选 M3 服务的命名空间清单。请检查连接和读取类结构的权限。") from exc
        # Structure publication can reconcile the whole remote namespace.
        collisions = present
    else:
        try:
            planned, present, writable, present_members = await asyncio.to_thread(
                inspect_sql_tables, target, plan, all_members, bool(generation))
        except Exception as exc:
            raise TargetInspectionUnavailable(f"无法读取 {physical[0]} 目标的结构清单。请检查连接、目标库和目录读取权限。") from exc
        collisions = present
        if physical[0] == "dm" and physical[-1]:
            collisions = {name for name in present if name.startswith(physical[-1])}
    owned = set(owner["owned_names"] if owner else [])
    legacy = set()
    if generation and not owner and collisions:
        legacy = _legacy_ownership(connection, project_id, generation, physical)
        owned.update(legacy)
    unexpected = collisions - owned
    if generation and unexpected:
        space = physical[-2] if physical[0] == "dm" else physical[-1]
        if physical[0] == "postgresql":
            raise PostgresRebuildTargetRequired(generation, space, unexpected)
        raise IsolatedTargetRequired(generation, space, physical[0], unexpected)
    initial = _full_input(plan, sync_scope, skips)
    missing = (required_names - writable) | (required_members - present_members)
    if missing:
        evidence = None
    if reserve_batch is not None and (owner or not generation):
        if not generation:
            owned = all_names
        # DDL may repair a missing projection before a failed job gets a completion receipt.
        # Invalidate earlier proofs before opening the sink; keep independent scopes usable.
        # A SQL sink prepares the whole schema even when only one class will receive rows.
        # A repair outside the current data scope must not resurrect its old baseline.
        drift = (all_names & owned) - writable
        drift.update(member for member in all_members - present_members
                     if member.startswith("edge:") or member.split(".", 1)[0] in owned)
        if drift:
            with connection() as conn:
                # Compare in the receipt's own sequence. Deleting a failed task cannot restore an old baseline.
                conn.execute("""insert into target_projection_invalidations(destination_key,member,receipt_boundary)
                    select ?,member,nextval(pg_get_serial_sequence('release_artifacts','id'))
                    from unnest(?::text[]) member
                    on conflict(destination_key,member) do update
                    set receipt_boundary=excluded.receipt_boundary, invalidated_at=now()""", (key, sorted(drift)))
        if reserve_batch and required:
            from app.release_pipeline import publication_target_run_id
            with connection() as conn:
                stale_run = conn.execute("""select 1 from pipeline_runs r
                    where r.run_id=? and exists (select 1 from pipeline_sink_checkpoints c where c.run_id=r.run_id
                        and c.processed_rows>0) and exists (select 1 from target_projection_invalidations d
                        where d.destination_key=? and d.member=any(?::text[]) and d.invalidated_at>=r.created_at)""",
                    (publication_target_run_id(reserve_batch, target), key, sorted(required))).fetchone()
            if stale_run:
                raise FullScopeRequired("目标已丢失本批次确认写入时的结构。请新建同范围全量同步，重新写入受影响数据。")
    if not generation and not evidence and not missing and incremental:
        # 首次同步还没有任何回执：直接按全量建立基线。回执是内部实现，
        # 不该让用户先理解“完整回执”再手动改全量。
        incremental = False
        needs_full = False
    else:
        needs_full = (not initial and not evidence) if generation else (incremental and (missing or prior_loss) and not evidence)
    if needs_full and sync_scope.get("write_data") is not False:
        if any((skips or {}).values()) and _full_input(plan, sync_scope, {}):
            affected = [*(skips.get("classes") or []), *(skips.get("relationships") or []),
                        *(f"{name}.{field}" for name, fields in (skips.get("class_attributes") or {}).items()
                          for field in fields)]
            raise IncompleteInitialScope("本次已按全量读取，但选中范围内仍有跳过项，无法建立首次同步基线。"
                                    "请修正来源或映射后重新派发。涉及：" + "、".join(affected[:5]))
        if missing:
            raise FullScopeRequired("目标缺少本次同步依赖的结构：" + "、".join(sorted(missing)[:8])
                                    + "。请全量补写受影响范围，其他已有完整回执的范围可以继续同步。",
                                    missing_structure=missing)
        raise FullScopeRequired("该目标尚无本次对象和来源范围的完整回执，请按同一范围先执行全量读取。")
    if generation and reserve_batch is not None:
        with connection() as conn:
            claimed = conn.execute("""insert into identity_destination_bindings as binding
                (location,project_id,generation,identity_namespace,owned_names,first_batch_id) values (?,?,?,?,?::jsonb,?)
                on conflict(location) do update set owned_names=excluded.owned_names,identity_namespace=excluded.identity_namespace,updated_at=now()
                where binding.project_id=excluded.project_id and binding.generation=excluded.generation
                  and (binding.identity_namespace is null or binding.identity_namespace=excluded.identity_namespace)
                returning location""", (location, project_id, generation, actual, json.dumps(sorted(owned | planned)),
                                        reserve_batch)).fetchone()
            if not claimed:
                raise ValueError("目标绑定在预检后已改变，请重新检查目标。")
    return rebuild_key, {"scope_key": scope_key, "full_input": initial, "generation": generation, "model_contract": _model_contract(plan),
                 "state": "initialized" if evidence else "synchronizing" if not generation and incremental else "initializing",
                 "required_names": sorted(required_names), "required_members": sorted(required_members),
                 "classes": written_classes, "resource_scope": resource_scope, "resource_binding_ids": bindings}


def record_initialized_scope(connection, batch_id, admission, result):
    if not admission:
        return
    deferred = result.get("skipped_api_relations") or []
    receipt = {**admission, "deferred_relationships": deferred}
    clean = result.get("write_outcome") == "completed" and not incomplete_write(result)
    receipt["state"] = "initialized" if clean and admission["full_input"] else "partial" if not clean else "synchronized"
    result["destination_scope"] = receipt
    if batch_id and clean and admission["full_input"]:
        with connection() as conn:
            conn.execute("""insert into release_artifacts
                (batch_id,artifact_type,artifact_key,artifact_version,content,artifact_metadata,created_at)
                select ?,'identity_scope_completed',?,'v1',?,'{}',? where not exists
                (select 1 from release_artifacts where batch_id=? and artifact_type='identity_scope_completed' and artifact_key=?)""",
                (batch_id, admission["scope_key"], json.dumps(receipt, ensure_ascii=False),
                 datetime.now(timezone.utc).isoformat(), batch_id, admission["scope_key"]))
