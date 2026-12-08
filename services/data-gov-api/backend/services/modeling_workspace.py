"""Session-local modeling evidence. Captures are observations; only business tools can apply edits."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, text

from app.models import DataSource, TableSchema
from services.ai_runtime.workspace_paths import conversation_workspace_root

DIRECTORY = "outputs/modeling"


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                      separators=(",", ":")).encode("utf-8")


def scoped_path(root, relative, *, prefix=DIRECTORY):
    name = str(relative)
    # DeepAgents addresses the same workspace using virtual absolute paths.
    value = Path(name[1:] if name.startswith(f"/{prefix}/") else name)
    if value.is_absolute() or ".." in value.parts or value.drive or not value.is_relative_to(prefix):
        raise ValueError(f"文件必须位于当前会话的 {prefix}/")
    target = (root / value).resolve()
    if not target.is_relative_to(root / prefix):
        raise ValueError("文件超出会话目录")
    return target


def workspace_scope(conversation, session_id, payload):
    project = getattr(conversation, "project_id", None)
    thread = getattr(conversation, "conversation_id", None) or session_id
    if not project or not thread or str(payload.get("project_id") or project) != str(project):
        raise ValueError("工作文件需要当前会话绑定的项目和会话 ID")
    return int(project), str(thread), conversation_workspace_root(project, thread)


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{uuid4().hex}.tmp")
    try:
        with temp.open("xb") as handle:
            handle.write(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _write_working_json(path, data):
    # Keep lines addressable by Harness read_file/grep as well as JSON scripts.
    contents = json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n"
    _atomic(path, contents.encode("utf-8"))


def export_trial_examples(conversation, session_id, payload, trial):
    """Write only the authorized, redacted projection already returned by the trial reader."""
    project, _, root = workspace_scope(conversation, session_id, payload)
    header = {"record_type": "trial", "run_id": trial["run_id"], "project_id": project,
              "rule_version_id": trial.get("rule_version_id"), "detail_policy": trial.get("detail_policy")}
    contents = b"\n".join([_encoded(header), *(_encoded(row) for row in trial["examples"])]) + b"\n"
    fingerprint = hashlib.sha256(contents).hexdigest()
    file_key = hashlib.sha256(_encoded([project, trial["run_id"]])).hexdigest()
    relative = f"{DIRECTORY}/trials/{file_key}.jsonl"
    path = scoped_path(root, relative)
    reused = path.is_file() and _file_hash(path) == fingerprint
    if not reused:
        _atomic(path, contents)
    return {"workspace_path": "/" + relative, "sha256": fingerprint,
            "example_count": len(trial["examples"]), "reused": reused}


def _file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


async def source_stamp(db, project, source_id):
    ds = (await db.execute(select(DataSource.type, DataSource.current_data_revision_id, DataSource.updated_at)
                           .where(DataSource.id == source_id, DataSource.project_id == project))).one_or_none()
    if ds is None:
        raise ValueError("数据源不属于当前项目或已删除")
    schemas = await db.execute(select(TableSchema.id, TableSchema.updated_at).where(
        TableSchema.data_source_id == source_id).order_by(TableSchema.id))
    stamp = [ds.type, ds.current_data_revision_id, ds.updated_at, [list(row) for row in schemas]]
    if ds.type == "document_source":
        observed = await db.execute(text("SELECT count(*), max(updated_at) FROM document_chunks "
                                         "WHERE project_id=:p AND datasource_id=:s"), {"p": project, "s": source_id})
        stamp.append(list(observed.one()))
    return ds.type, hashlib.sha256(_encoded(stamp)).hexdigest()


async def model_stamp(db, project, ontology):
    # xmin identifies the visible row version including out-of-band edits and deletes.
    tables = ("ontology_domains", "ontology_entities", "ontology_attributes", "ontology_relationships",
              "ontology_actions", "ontology_functions", "ontology_graph_layouts", "ontology_field_mappings",
              "ontology_mapping_rule_versions", "ontology_quality_findings")
    parts = ["SELECT 'model' AS part, id, xmin::text AS version FROM ontology_models "
             "WHERE id=:oid AND project_id=:pid"]
    for table in tables:
        parts.append(f"SELECT '{table}', id, xmin::text FROM {table} WHERE ontology_id=:oid")
    parts.extend([
        "SELECT 'datasource', id, xmin::text FROM data_sources WHERE project_id=:pid",
        "SELECT 'schema', s.id, s.xmin::text FROM table_schemas s JOIN data_sources d "
        "ON d.id=s.data_source_id WHERE d.project_id=:pid",
    ])
    query = ("SELECT md5(string_agg(part || ':' || id || ':' || version, ',' ORDER BY part,id)) "
             "FROM (" + " UNION ALL ".join(parts) + ") facts")
    return await db.scalar(text(query), {"oid": ontology, "pid": project})


async def capture(db, scope, kind, selection, stamp, refresh, produce, *, visibility_stamp=None):
    """Serialize concurrent requests, atomically replace the receipt, preserve previously returned files."""
    project, thread, root = scope
    key = hashlib.sha256(_encoded([project, thread, kind, selection])).hexdigest()
    lock = int.from_bytes(bytes.fromhex(key[:16]), "big", signed=True)
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
    relative_receipt = f"{DIRECTORY}/receipts/{key}.json"
    record = scoped_path(root, relative_receipt)
    # Keep the authoritative copy outside the editable workspace.
    private = root.parent / ".modeling-receipts" / f"{key}.json"
    if private.is_file():
        receipt = json.loads(private.read_bytes())
        path = scoped_path(root, receipt["file_path"])
        if visibility_stamp is not None and receipt.get("visibility_stamp") != visibility_stamp and path.is_file():
            # A retained platform sample path must not continue serving the earlier projection.
            await asyncio.to_thread(_atomic, path, _encoded({"status": "evidence_scope_changed"}))
        reusable = receipt.get("stop_reason") in {None, "source_exhausted", "limit", "max_rows", "max_pages", "max_bytes", "max_scanned_rows"}
        if (not refresh and reusable and receipt["source_stamp"] == stamp and path.is_file()
                and await asyncio.to_thread(_file_hash, path) == receipt["sha256"]):
            await asyncio.to_thread(_atomic, record, _encoded(receipt))
            return {**receipt, "reused": True, "summary": f"复用已有文件 {receipt['file_path']}，取得于 {receipt['captured_at']}。"}
    stem = f"{DIRECTORY}/{kind}/{key}" if visibility_stamp is not None else f"{DIRECTORY}/{kind}/{key[:12]}-{uuid4().hex[:12]}"
    data, suffix, details = await produce(stem)
    relative = f"{stem}.{suffix}"
    path = scoped_path(root, relative)
    if data is not None:
        await asyncio.to_thread(_write_working_json, path, data)
    receipt = {**details, "kind": kind, "selection": selection, "project_id": project,
               "file_path": relative, "read_path": f"/{relative}", "workspace_directory": DIRECTORY,
               "receipt_path": relative_receipt,
               "source_stamp": stamp, "captured_at": datetime.now(timezone.utc).isoformat(),
               "sha256": await asyncio.to_thread(_file_hash, path), "byte_size": path.stat().st_size}
    if visibility_stamp is not None:
        receipt["visibility_stamp"] = visibility_stamp
    serialized = _encoded(receipt)
    await asyncio.to_thread(_atomic, private, serialized)
    await asyncio.to_thread(_atomic, record, serialized)
    return {**receipt, "reused": False, "summary": f"文件已写入 {relative}。后续分析可直接读取此路径。"}


def inventory(scope):
    _, _, root = scope
    folder = root.parent / ".modeling-receipts"
    items = []
    for record in sorted(folder.glob("*.json")):
        entry = json.loads(record.read_bytes())
        if scoped_path(root, entry["file_path"]).is_file():
            items.append({k: entry.get(k) for k in ("kind", "selection", "file_path", "read_path", "captured_at", "receipt_path")})
    return {"workspace_directory": DIRECTORY, "items": items, "count": len(items)}


async def change_from_file(db, payload, conversation, session_id, *, preview):
    """The file supplies only domain fields. Actor, authorization and action stay on the tool call."""
    from jsonschema import Draft202012Validator
    from services.tools.assets import ToolAssetResolver
    from app.models import OntologyModel

    project, _, root = workspace_scope(conversation, session_id, payload)
    path = scoped_path(root, payload["change_file"])
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("变更文件须为当前会话中不超过 16 MiB 的 JSON 文件")
    raw = await asyncio.to_thread(path.read_bytes)
    digest = hashlib.sha256(raw).hexdigest()
    file = json.loads(raw)
    if not isinstance(file, dict) or set(file) != {"ontology_id", "action", "payload", "source_stamp"}:
        raise ValueError("变更文件需要 ontology_id、action、payload、source_stamp 四个字段")
    action, inner, oid = file["action"], file["payload"], file["ontology_id"]
    allowed = {"batch_write": {"objects", "relationships", "domains", "object_decisions", "summary"},
               "entities": {"entities"}, "attributes": {"attributes"}, "relationships": {"relationships"},
               "domains": {"domains", "assignments"}, "field_mappings": {"field_mappings"},
               "apply_operations": {"remapping"}}
    if not isinstance(action, str) or action not in allowed or not isinstance(inner, dict) or not inner or set(inner) - allowed[action]:
        raise ValueError("文件包含不支持的动作或业务参数；请只放本批对象、属性、关系、映射或 remapping")
    if type(oid) is not int or oid <= 0 or not isinstance(file["source_stamp"], str):
        raise ValueError("ontology_id 应为项目内的正整数，source_stamp 应取自本体工作文件")
    explicit = set(payload.get("_explicit_tool_arg_keys", payload))
    if explicit.intersection({"proposed_changes", "change_payload", "payload"}):
        raise ValueError("使用 change_file 时将本批业务变更放在文件内")
    if not preview and (payload.get("action") != action or payload.get("expected_file_sha256") != digest):
        raise ValueError("动作或文件内容与预览不一致。先预览同一文件，再传回 expected_file_sha256")
    if payload.get("ontology_id") is not None and payload["ontology_id"] != oid:
        raise ValueError("变更文件与当前请求的本体 ID 不一致")
    spec = ToolAssetResolver().resolve("write_ontology").input_schema
    error = next(Draft202012Validator(spec).iter_errors({"action": action, "payload": inner}), None)
    if error:
        raise ValueError(f"{error.json_path}: {error.message[:300]}")
    if not preview:
        from services.modeling_operation_feedback import lock_modeling_write
        await lock_modeling_write(db, project, oid)
    model_query = select(OntologyModel.id).where(OntologyModel.id == oid, OntologyModel.project_id == project)
    if not await db.scalar(model_query):
        raise ValueError("当前项目没有这份本体")
    if await model_stamp(db, project, oid) != file["source_stamp"]:
        raise ValueError("工作稿或映射已变化，请刷新本体工作文件并重新预览本批变更")
    if not preview and action == "apply_operations" and not payload.get("expected_effect"):
        raise ValueError("重映射提交需要相同预览返回的 expected_effect")
    return oid, action, inner, digest, file["source_stamp"]


async def sample_batch(db, payload, conversation, session_id):
    from jsonschema import Draft202012Validator
    from services.tools.assets import ToolAssetResolver
    from services.tools.tool_result import sanitize_tool_error_message

    items = payload["requests"]
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError("requests 每批可选 1–20 份样本")
    properties = ToolAssetResolver().resolve("preview_data").input_schema["properties"]
    allowed = set(properties) - {"destination", "requests", "refresh"}
    unknown = set(payload.get("_explicit_tool_arg_keys", ())) - properties.keys()
    if unknown:
        raise ValueError(f"未知批量采样参数 {sorted(unknown)}，每份样本的条件请放在 requests 项内")
    if payload.get("destination", "workspace") != "workspace":
        raise ValueError("requests 将样本写到工作区，destination 使用 workspace")
    if set(payload.get("_explicit_tool_arg_keys") or payload) & allowed:
        raise ValueError("使用 requests 时将数据源、表和采样条件放入对应的请求项")
    controls = {k: v for k, v in payload.items() if k not in properties}
    validator = Draft202012Validator({"type": "object", "required": ["datasource_id"], "additionalProperties": False,
                                      "properties": {k: properties[k] for k in allowed}})
    # Stable lock order across batched callers, retaining the caller's order in receipts.
    results = [None] * len(items)
    for i, item in sorted(enumerate(items), key=lambda pair: _encoded(pair[1])):
        try:
            error = next(validator.iter_errors(item), None)
            if error:
                raise ValueError(f"requests[{i}]{error.json_path[1:]}: {error.message[:300]}")
            async with db.begin_nested():
                result, _, ok = await sample_file(db, {**controls, **item, "_explicit_tool_arg_keys": list(item),
                                                       "refresh": payload.get("refresh")},
                                                  conversation, session_id)
            results[i] = {**result, "success": ok}
        except Exception as exc:
            # Each item owns a savepoint. A connector failure leaves other captures usable.
            error = sanitize_tool_error_message(str(exc), tool_key="preview_data")
            results[i] = {"success": False, "error": error["message"]}
    count = sum(r["success"] for r in results)
    return {"workspace_directory": DIRECTORY, "items": results, "completed_count": count,
            "summary": f"{DIRECTORY}/ 中可读取 {count} 份样本，本批 {len(items) - count} 项失败。",
            "failed_count": len(items) - count}, "completed" if count == len(items) else "partial", bool(count)


async def sample_file(db, payload, conversation, session_id):
    from services.datasource_types import API_SOURCE_TYPES, DATABASE_SOURCE_TYPES, LOCAL_STRUCTURED_SOURCE_TYPES
    from services.tools.adapters.data_access import adapter_preview_data
    from services.tools.adapters.knowledge import adapter_sample_records
    from services.tools.assets import ToolAssetResolver

    scope = workspace_scope(conversation, session_id, payload)
    properties = ToolAssetResolver().resolve("preview_data").input_schema["properties"]
    request = {k: v for k, v in payload.items() if k in properties and k not in {"destination", "refresh"}}
    source = int(request.get("datasource_id") or 0)
    kind, stamp = await source_stamp(db, scope[0], source)
    if kind not in (DATABASE_SOURCE_TYPES | API_SOURCE_TYPES | LOCAL_STRUCTURED_SOURCE_TYPES | {"document_source", "redis"}):
        raise ValueError(f"{kind} 尚未提供可核验的工作区样本读取通路")
    unknown = set(payload.get("_explicit_tool_arg_keys", ())) - properties.keys()
    if unknown or "fields" in payload:
        raise ValueError("未知采样参数。单表投影使用 columns，多表使用 field_names")
    if kind == "mongodb" and (not request.get("table_name") or
            set(request) - {"table_name", "datasource_id", "columns", "limit", "offset", "schema_name", "table_ref"}):
        raise ValueError("MongoDB 工作文件支持指定集合的分页与列投影。")
    if kind == "redis" and (not request.get("table_name") or set(request) - {"datasource_id", "table_name"}):
        raise ValueError("Redis 通过已登记键名预览类型和值样例，只接受 datasource_id 和 table_name")
    if request.get("table_names") and request.get("columns"):
        raise ValueError("多表抽样的字段投影使用 field_names")
    if request.get("table_name") and request.get("field_names"):
        raise ValueError("单表抽样的字段投影使用 columns")
    if kind == "document_source" and set(request) - {"datasource_id", "offset", "sample_size"}:
        raise ValueError("文档样本按分块选取，使用 offset 和 sample_size")
    if request.get("table_name") and ("table_names" in request or "sample_size" in request):
        raise ValueError("单表使用 table_name 和 limit，多表使用 table_names 和 sample_size")
    use_multi = not request.get("table_name")
    if use_multi and set(request) & {"columns", "filters", "order_by", "key_lookup", "limit", "page_token", "schema_name", "table_ref"}:
        raise ValueError("多表使用 table_names、field_names 和 sample_size。逐表过滤、排序或分页请分别指定 table_name")
    reader = adapter_sample_records if use_multi else adapter_preview_data

    async def produce(stem):
        if kind == "document_source":
            from services.document_source_evidence import sample_document_chunks
            from services.ontology_modeling_source_evidence import apply_modeling_scope_projection_if_needed

            ds = await db.get(DataSource, source)
            evidence = await sample_document_chunks(db, ds, offset=int(request.get("offset", 0)),
                                                    limit=int(request.get("sample_size", 30)))
            data = await apply_modeling_scope_projection_if_needed(
                db, payload={**payload, "project_id": scope[0]},
                result={"document_evidence": evidence, "datasource_id": source}, datasource_id=source)
            visible = data.get("document_evidence") or {}
            return data, "json", {"datasource_type": kind, "coverage": "document_chunks",
                                  "sample_count": len(visible.get("chunks", [])), "has_more": visible.get("has_more"),
                                  "freshness": "captured_source_observation"}
        if kind == "redis":
            from services.connector_manager import connector_manager
            from services.datasource_secret_service import hydrate_datasource_config
            from services.source_row_scope import resolve_row_scope_from_config

            ds = await db.scalar(select(DataSource).where(DataSource.project_id == scope[0], DataSource.id == source))
            registered = await db.scalar(select(TableSchema.id).where(TableSchema.data_source_id == source,
                                         TableSchema.table_name == request["table_name"]).limit(1))
            if not registered or resolve_row_scope_from_config(ds.config) or kind in connector_manager.get_disabled_connector_types():
                raise ValueError("Redis 样本需要已启用的连接器、已登记键和可执行的读取范围")
            config = await hydrate_datasource_config(db, project_id=scope[0], connector_key=kind,
                                                     config=ds.config, datasource_id=source)
            connector = connector_manager.get_connector(kind, config)
            try:
                async with asyncio.timeout(15):
                    rows = await connector.preview_data(request["table_name"], limit=1)
            finally:
                await connector.close()
            return {"key_samples": rows}, "json", {"datasource_type": kind, "coverage": "single_key_sample",
                                                  "freshness": "captured_source_observation"}
        args = {**payload, "destination": "inline"}
        data, status, ok = await reader(db, payload=args, conversation=conversation, session_id=session_id)
        if not ok:
            raise ValueError(data.get("error") or status)
        sampling = [data.get("sampling") or {}, *(data.get("sampling_by_table") or {}).values()]
        if any(item.get("query_timed_out") for item in sampling):
            raise ValueError("来源查询超时，样本未生成。可以缩小取样范围后再试")
        details = {k: data[k] for k in ("sampling", "coverage", "status", "has_more", "row_count",
                   "total_count", "columns", "method", "sample_count", "pagination") if k in data}
        return data, "json", {**details, "datasource_type": kind, "freshness": "captured_source_observation"}

    # The same selection in different evidence scopes must not share a projected result.
    scope_revision = None
    if payload.get("module") == "ontology_modeling" or payload.get("scope_filter") == "included":
        scope_revision = await db.scalar(text("SELECT revision FROM ontology_modeling_scope_states WHERE project_id=:p"),
                                         {"p": scope[0]})
    stamp = hashlib.sha256(_encoded([stamp, scope_revision, payload.get("scope_filter"), payload.get("knowledge_scope"),
                                    payload.get("knowledge_scope_authorized"), payload.get("modeling_scope"),
                                    payload.get("module"), payload.get("stage"), payload.get("current_user_id")])).hexdigest()
    visibility_stamp = None
    if kind == "staging":
        from app.exceptions import ForbiddenException
        from services.joint_result_visibility import joint_metadata, review_policy

        selected = request.get("table_names") or ([request["table_name"]] if request.get("table_name") else [])
        query = select(TableSchema).where(TableSchema.data_source_id == source,
                                         TableSchema.table_name.startswith("ds_extract_", autoescape=True))
        if selected:
            query = query.where(TableSchema.table_name.in_(selected) | TableSchema.table_ref.in_(selected))
        policies = {}
        for schema in (await db.scalars(query)).all():
            if metadata := joint_metadata(schema):
                try:
                    policies[schema.table_name] = (await review_policy(db, scope[0], metadata)).stamp
                except ForbiddenException:
                    # Let the normal reader enforce access, after invalidating an older workspace file.
                    policies[schema.table_name] = "unavailable"
        if policies:
            visibility_stamp = hashlib.sha256(_encoded(policies)).hexdigest()
            stamp = hashlib.sha256(_encoded([stamp, visibility_stamp])).hexdigest()
    return await capture(db, scope, "samples", request, stamp, payload.get("refresh"), produce,
                         visibility_stamp=visibility_stamp), "completed", True


async def model_file(db, repo, ontology_id, payload, conversation, session_id):
    scope = workspace_scope(conversation, session_id, payload)
    project = scope[0]
    if not await repo.get_model(project_id=project, ontology_id=ontology_id):
        raise ValueError("本体不属于当前项目或已删除")
    stamp = await model_stamp(db, project, ontology_id)
    entities = sorted(set(payload.get("entity_keys") or []))
    domains = sorted(set(payload.get("domain_keys") or []))
    selection = {"ontology_id": ontology_id, "entity_keys": entities, "domain_keys": domains}

    async def produce(stem):
        from app.models import OntologyGraphLayout
        facts = dict(project_id=project, ontology_id=ontology_id, prepare_legacy=False)
        model = await repo.export_snapshot(**facts, validate_relationships=False, include_modeling_report=False)
        mappings = await repo.list_field_mappings(**facts, include_effective_ir=True)
        layouts = await db.scalars(select(OntologyGraphLayout.node_positions).where(
            OntologyGraphLayout.project_id == project, OntologyGraphLayout.ontology_id == ontology_id))
        plans = [layout["union"] for layout in layouts if isinstance(layout, dict) and isinstance(layout.get("union"), dict)]
        boundary = []
        if entities or domains:
            classes = model.get("classes") or []
            missing_entities = set(entities) - {row.get("class_name") for row in classes}
            missing_domains = set(domains) - {row.get("domain_key") for row in model.get("domains", [])}
            if missing_entities or missing_domains:
                raise ValueError(f"未找到对象键 {sorted(missing_entities)} 或业务域键 {sorted(missing_domains)}")
            selected = [row for row in classes if row.get("class_name") in entities or row.get("domain_key") in domains]
            selected_keys = {row["class_name"] for row in selected}
            selected_domains = set(domains) | {row.get("domain_key") for row in selected}
            edges = [r for r in model.get("relationships", []) if selected_keys.intersection((r.get("from_class"), r.get("to_class")))]
            neighbors = {r[k] for r in edges for k in ("from_class", "to_class") if r.get(k)} - selected_keys
            boundary = sorted(neighbors)
            model = {"namespace": model.get("namespace"), "classes": selected, "relationships": edges,
                     "domains": [d for d in model.get("domains", []) if d.get("domain_key", d.get("id")) in selected_domains],
                     **{k: [a for a in model.get(k, []) if a.get("class_name") in selected_keys] for k in ("actions", "functions")}}
            definitions = [d for d in mappings["mapping_definitions"] if (d.get("target") or {}).get("entity_key") in selected_keys]
            mappings = {"mapping_definitions": definitions, "total": len(definitions)}
            plans = [plan for plan in plans if plan.get("target") in selected_keys]
        if await model_stamp(db, project, ontology_id) != stamp:
            raise ValueError("导出期间工作稿或来源登记已变化，请重新取本体工作文件")
        data = {"ontology_id": ontology_id, "project_id": project, "source_stamp": stamp, "selection": selection,
                "ontology": model, "mappings": mappings, "composition_plans": plans, "boundary_entity_keys": boundary}
        return data, "json", {"ontology_id": ontology_id, "entity_count": len(model.get("classes") or []),
                              "mapping_count": mappings["total"], "freshness": "captured_working_copy"}
    return await capture(db, scope, "ontology", selection, stamp, payload.get("refresh"), produce)
