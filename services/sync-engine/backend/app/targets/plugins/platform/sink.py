"""Manual, non-destructive platform target. Neither endpoint nor authority comes from the plan."""
from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import urlsplit

import httpx
import psycopg

from app.config import settings
from app.publication.contracts import publication_target_key, validate_publication_plan
from app.publication.quality import require_target_ready


class NativeWriteError(RuntimeError):
    retryable = False
    code = "platform_batch_refused"

    def __init__(self, message, *, unknown=False):
        super().__init__(message)
        self.commit_unknown = unknown


def ensure(ok, message="原生目标与已审核范围不一致，已停止同步"):
    if not ok:
        raise NativeWriteError(message)


def check_isolation(matches):
    # Only the operator may pin the credential-free route. No multi-adapter routing.
    expected = settings.GEWU_NATIVE_ISOLATED_JDBC_URL
    ensure(re.fullmatch(r"jdbc:postgresql://[A-Za-z0-9_.-]+:[0-9]{1,5}/[A-Za-z0-9_-]+", expected)
           and matches is True, "项目绑定域未指向指定的隔离库，禁止原生写入")


def read_binding(project_id):
    # Reuse the two existing discovery connections, never fetch adapter credentials.
    def one(url, sql, *values):
        ensure(url)
        with psycopg.connect(url, connect_timeout=5, options="-c default_transaction_read_only=on -c statement_timeout=5000") as conn:
            row = conn.execute(sql, values).fetchone()
            ensure(row)
            return row
    domain, = one(settings.DATA_SYNC_SOURCE_DATABASE_URL,
                  "SELECT config->>'platform_domain_id' FROM projects WHERE id=%s AND status='active'", project_id)
    ensure(domain)
    revision, rule_hash, adapter_hash, raw, matches = one(settings.PLATFORM_DATABASE_URL, """
        SELECT r.revision, encode(sha256(convert_to(r.content::text,'UTF8')),'hex'),
               encode(sha256(convert_to(b.content::text,'UTF8')),'hex'), r.content::text,
               b.content::jsonb->>'dataAdapter' = 'postgresql'
               AND b.content::jsonb#>>'{dataAdapterConnections,postgresql,url}' = %s
               AND NOT (b.content::jsonb#>'{dataAdapterConnections,postgresql}' ? 'jdbcUrl')
          FROM json_rule r JOIN business_config b ON b.id=r.id WHERE r.id=%s""",
          settings.GEWU_NATIVE_ISOLATED_JDBC_URL, domain)
    check_isolation(matches)
    return {"domain_id": domain, "revision": revision, "rule_digest": rule_hash,
            "adapter_digest": adapter_hash}, json.loads(raw)


def target_identity(target):
    ensure(settings.GEWU_NATIVE_PROJECT_ID > 0 and target.get("project_id") == settings.GEWU_NATIVE_PROJECT_ID)
    config = target.get("config") or {}
    ensure(target.get("target_type") == "platform" and not target.get("endpoint") and
           not target.get("auth_config") and not target.get("is_primary") and target.get("is_active") and
           set(config) <= {"category"} and config.get("category") == "platform")
    return (target["project_id"], target["id"], target["target_key"])


async def probe(target):
    project_id, _, _ = target_identity(target)
    binding, _ = await asyncio.to_thread(read_binding, project_id)
    ensure(settings.DATA_SYNC_INTERNAL_TOKEN and settings.MAIN_BACKEND_API_BASE and binding["revision"])
    return {"status": "success", "verification_scope": "read_only_formal_binding", "write_verified": False}


def instance_contract(plan):
    """Project the frozen writers only. Never fill an unbound column with NULL."""
    ontology = plan["ontology"]
    writers = {}
    for rule in plan.get("mapping", {}).get("rules", []):
        ref = (rule.get("mapping_ir") or rule).get("target_ref") or {}
        owner = ref.get("entity_key") or ref.get("class_name")
        field = ref.get("field_name") or ref.get("attribute_key")
        ensure(owner and field, "冻结规则缺少明确的目标对象或属性")
        writers.setdefault(owner, set()).add(field)
    classes = []
    for cls in ontology["classes"]:
        name = cls["class_name"]
        if (name not in writers and cls.get("source_refs") == [] and not cls.get("identity_rule") and
                not cls.get("source_tables") and not cls.get("source_table") and not cls.get("primary_key") and
                all(a.get("mapping_status") == "unmapped" and not a.get("is_primary_key") for a in cls["attributes"])):
            continue
        classes.append(cls)
    ensure(classes and writers.keys() <= {c["class_name"] for c in classes}, "当前范围没有完整的实例写入定义")
    return dict(ontology, classes=classes), writers


_TYPE_ALIASES = {
    "string": "varchar", "integer": "int", "int4": "int", "int8": "long",
    "smallint": "int", "int2": "int", "bigint": "long", "bool": "boolean",
    "datetime2": "timestamp", "decimal": "double", "numeric": "double",
}


def _ontology_type(value):
    text = str(value or "").strip().lower()
    return _TYPE_ALIASES.get(text, text)


_TZ_SUFFIX = re.compile(r"(?:[zZ]|[+-]\d{2}(?::?\d{2})?)$")


def normalize_native_value(value, data_type):
    """Send timezone-less ontology timestamps as wall-clock values.

    The Java data engine accepts local timestamps but not an attached ISO offset
    for ontology type ``timestamp``. Source timestamptz values are explicitly
    mapped to wall-clock values in the sync contract, so discard only the
    timezone suffix and preserve the value for date-only fields.
    """
    if not isinstance(value, str) or _ontology_type(data_type) not in {"timestamp", "datetime"}:
        return value
    text = value.strip()
    if not re.search(r"[T\s]\d{2}:\d{2}", text) or not _TZ_SUFFIX.search(text):
        return value
    return _TZ_SUFFIX.sub("", text).strip()


def primary_keys(ontology, rule):
    definitions = {c["className"]: c for c in rule["classDef"]}
    result = {}
    for cls in ontology["classes"]:
        name = cls["class_name"]
        keys = [a for a in definitions.get(name, {}).get("attrs", []) if a.get("primaryKey") is True]
        kind = _ontology_type(keys[0].get("type")) if len(keys) == 1 else ""
        ensure(len(keys) == 1 and keys[0].get("enable") is not False and keys[0].get("name") and
               kind in {"varchar", "text", "int", "long"},
               f"{name} 需要一个已启用的字符串或整数主键；复合业务键请先生成稳定对象标识")
        result[name] = {"name": keys[0]["name"], "type": kind}
    return result


def physical_id(value, kind):
    if kind in {"varchar", "text"}:
        ensure(isinstance(value, str) and value and value == value.strip() and chr(0) not in value,
               "字符串主键不能为空或带首尾空白")
    else:
        limit = 2 ** (31 if kind == "int" else 63)
        ensure(type(value) in (str, int) and re.fullmatch(r"0|-?[1-9][0-9]{0,18}", str(value)) and
               -limit <= int(value) < limit, "整数主键溢出或存在歧义")
    return str(value)


def contracts(ontology, rule, writers=None):
    keys = primary_keys(ontology, rule)
    formal = {c["className"]: c for c in rule["classDef"]}
    ensure(len(formal) == len(rule["classDef"]))
    classes = {}
    for cls in ontology["classes"]:
        name = cls["class_name"]
        ensure(name in formal and name not in classes and not name.startswith(("episteme_", "platform:")))
        attrs = formal[name]["attrs"]
        allowed = {a["name"]: a for a in attrs if a.get("enable") is not False}
        ensure(len(allowed) == len(attrs))
        fields = {}
        for attr in cls["attributes"]:
            key = attr["attr_key"]
            field = attr.get("field_name") or key
            kind = _ontology_type(attr["data_type"])
            ensure(attr.get("enabled") is not False and field not in fields and key not in fields.values() and
                   key in allowed and kind == _ontology_type(allowed[key]["type"]) and
                   bool(attr.get("is_primary_key")) == (key == keys[name]["name"]))
            fields[field] = key
        ensure(set(fields.values()) == set(allowed))
        if writers:
            bound = writers.get(name, set())
            ensure(bound and bound <= fields.keys(), f"{name} 的实例写入字段与已发布映射不一致")
            for attr in cls["attributes"]:
                field = attr.get("field_name") or attr["attr_key"]
                if field not in bound:
                    ensure(attr.get("mapping_status") == "unmapped" and attr.get("required") is False
                           and not attr.get("is_primary_key"), f"{name}.{field} 缺少可执行映射，不能写入空值")
                    del fields[field]
        classes[name] = fields
    edges = {}
    for edge in ontology.get("relationships") or []:
        if edge.get("materialization_mode") in {"semantic_only", "deferred"}:
            continue
        key = edge["relationship_key"]
        physical = rule.get("relationship_rule", {}).get(key, {})
        endpoints = (edge["from_class"], edge["to_class"])
        source_field, target_field = physical.get("fromField"), physical.get("toField")
        ensure(key not in edges and all(c in classes for c in endpoints) and
               endpoints == (physical.get("fromclass"), physical.get("toclass")) and
               source_field in classes[endpoints[0]].values() and
               target_field in classes[endpoints[1]].values(), "关系端点或连接字段未绑定到对象属性")
        if physical.get("linkTable"):
            ensure(physical.get("linkTableFromField") and physical.get("linkTableToField") and
                   physical.get("linkTableFromField") != physical.get("linkTableToField"),
                   "n:n 关系缺少关联表列定义，不能写入")
        else:
            ensure(source_field != keys[endpoints[0]]["name"] and
                   target_field == keys[endpoints[1]]["name"], "关系未绑定到明确的外键，不能写入")
        edges[key] = endpoints
    return classes, edges




def _rename_pairs(value):
    if isinstance(value, dict):
        return sorted((str(old).strip(), str(new).strip()) for old, new in value.items()
                      if str(old).strip() and str(new).strip())
    pairs = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            old = item.get("from") or item.get("old") or item.get("before")
            new = item.get("to") or item.get("new") or item.get("after")
            if isinstance(old, dict):
                old = old.get("attr_key") or old.get("entity_key") or old.get("class_name")
            if isinstance(new, dict):
                new = new.get("attr_key") or new.get("entity_key") or new.get("class_name")
            if old and new and str(old).strip() and str(new).strip():
                pairs.append((str(old).strip(), str(new).strip()))
    return sorted(set(pairs))


def _attribute_rename_pairs(value):
    if isinstance(value, dict):
        for entity, mapping in sorted(value.items()):
            if isinstance(mapping, dict):
                for old, new in _rename_pairs(mapping):
                    yield str(entity).strip(), old, new
            elif isinstance(mapping, list):
                for item in mapping:
                    if isinstance(item, dict):
                        old = item.get("from") or item.get("old") or item.get("before")
                        new = item.get("to") or item.get("new") or item.get("after")
                        if old and new:
                            yield str(entity).strip(), str(old).strip(), str(new).strip()
    elif isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            entity = item.get("entity_key") or item.get("class_name")
            old = item.get("from") or item.get("old") or item.get("before")
            new = item.get("to") or item.get("new") or item.get("after")
            if entity and old and new:
                yield str(entity).strip(), str(old).strip(), str(new).strip()


def _type_changes(value):
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        after = item.get("after") if isinstance(item.get("after"), dict) else {}
        before = item.get("before") if isinstance(item.get("before"), dict) else {}
        cls = (item.get("entity_key") or item.get("class_name")
               or after.get("entity_key") or after.get("class_name")
               or before.get("entity_key") or before.get("class_name"))
        attr = (item.get("attr_key") or item.get("attribute_key") or item.get("attributeName")
                or after.get("attribute_key") or after.get("attr_key") or after.get("name")
                or before.get("attribute_key") or before.get("attr_key") or before.get("name"))
        data_type = (item.get("data_type") or item.get("new_type")
                     or after.get("data_type") or after.get("type"))
        if cls and attr and data_type:
            yield str(cls).strip(), str(attr).strip(), _ontology_type(data_type)


def migration_operations(plan):
    """Translate the frozen, target-independent structure intents into explicit platform migrations."""
    ontology = (plan or {}).get("ontology") if isinstance((plan or {}).get("ontology"), dict) else {}
    changes = ontology.get("structure_changes") if isinstance(ontology.get("structure_changes"), dict) else {}
    object_pairs = _rename_pairs(changes.get("object_renamed") or ontology.get("object_renames"))
    object_map = dict(object_pairs)
    operations = []
    seen = set()

    def add(operation):
        key = tuple(operation.get(name) for name in ("kind", "className", "attributeName", "newName", "newType"))
        if key not in seen:
            seen.add(key)
            operations.append({name: value for name, value in operation.items() if value is not None})

    for old, new in object_pairs:
        add({"kind": "rename_table", "className": old, "newName": new})
    for entity, old, new in sorted(_attribute_rename_pairs(
            changes.get("attribute_renamed") or ontology.get("attribute_renames"))):
        current_class = object_map.get(entity, entity)
        add({"kind": "rename_column", "className": current_class,
             "attributeName": old, "newName": new})
    for entity, attr, new_type in sorted(_type_changes(changes.get("attribute_type_changed"))):
        add({"kind": "change_column_type", "className": object_map.get(entity, entity),
             "attributeName": attr, "newType": new_type})
    return operations


def _join_key_type(data_type):
    kind = _ontology_type(data_type)
    if kind in {"varchar", "text", "int", "long"}:
        return kind
    if kind in {"integer", "int4", "smallint", "int2"}:
        return "int"
    if kind in {"bigint", "int8"}:
        return "long"
    raise NativeWriteError("原生关系连接字段只支持字符串或整数类型")


def relation_keys(ontology, rule, edges):
    attributes = {}
    for cls in ontology.get("classes") or []:
        attributes[cls["class_name"]] = {
            attr["attr_key"]: attr.get("data_type") for attr in cls.get("attributes") or []
        }
    result = {}
    for key, endpoints in edges.items():
        physical = rule.get("relationship_rule", {}).get(key) or {}
        if not physical.get("linkTable"):
            continue
        from_field, to_field = physical.get("fromField"), physical.get("toField")
        ensure(from_field in attributes.get(endpoints[0], {}) and to_field in attributes.get(endpoints[1], {}),
               "关系连接字段未绑定到对象属性")
        result[key] = {
            "source": {"name": from_field, "type": _join_key_type(attributes[endpoints[0]][from_field])},
            "target": {"name": to_field, "type": _join_key_type(attributes[endpoints[1]][to_field])},
        }
    return result


class NativeSink:
    durable_across_process_restarts = False
    # Every write is already an ordinary target method; deletes are propagated through the platform
    # endpoint as exact primary-key / relation-edge removals.
    delete_mode = "soft_delete"
    capabilities = {"upsert": True, "delete": True, "tombstone": False, "transactions": False,
                    "max_parallelism": 1, "max_batch_size": 1000}

    def __init__(self, target, *, native_session=None):
        self.target = target
        self.target_key = publication_target_key(target)
        self.identity = target_identity(target)
        self.session = native_session
        self.object_count = self.relation_count = 0
        self.before_commit = None
        self.opened = False
        self.ids = {}
        self.physical_ids = set()
        self.links = {}
        self.target_links = {}
        self.relation_specs = {}
        self.edge_keys = {}
        self.migrations = []
        self.live_binding = None
        self.model = None
        self.writers = None
        self.value_types = {}
        self.lock = asyncio.Lock()

    def set_before_target_commit(self, callback):
        self.before_commit = callback

    async def open(self, context):
        ensure(context.release_batch_id)
        await self._check_scope(context)
        for operation in self.migrations:
            await self._send("migrate", "schema", [], migrations=[operation])
        await self._send("materialize", "schema", [],
                         class_names=sorted(self.classes), relationship_names=sorted(self.edges))
        self.opened = True

    async def preflight(self, context):
        ensure(context.release_batch_id is None and not self.opened)
        await self._check_scope(context)

    async def _check_scope(self, context):
        ensure(self.session and self.session[0] and context.project_id == self.identity[0])
        plan = validate_publication_plan(context.plan, require_published_candidate=True, deep_copy=False)
        ensure(not plan.get("lineage_binding") and plan["project_id"] == context.project_id and
               plan["plan_checksum"] == context.plan_checksum and
               plan["release_candidate_status"] == "published" and plan["release_quality_status"] == "passed" and
               plan["target_eligibility"] == {self.target_key: "ready"})
        require_target_ready(plan, self.target_key)
        self.binding, rule = await asyncio.to_thread(read_binding, context.project_id)
        self.live_binding = dict(self.binding)
        model, writers = instance_contract(plan)
        self.model = model
        self.writers = writers
        self.value_types = {
            cls["class_name"]: {attr["attr_key"]: attr.get("data_type") for attr in cls.get("attributes") or []}
            for cls in model.get("classes") or []
        }
        self.classes, self.edges = contracts(model, rule, writers)
        self.keys = primary_keys(model, rule)
        self.relation_specs = {k: dict(rule.get("relationship_rule", {}).get(k) or {}) for k in self.edges}
        self.edge_keys = relation_keys(model, rule, self.edges)
        self.foreign_keys = {k: self.relation_specs[k]["fromField"] for k in self.edges}
        self.migrations = migration_operations(plan)
        self.scope = dict(self.binding, project_id=context.project_id, target_id=self.identity[1],
                          release_id=context.release_batch_id, candidate_id=plan["release_candidate_id"],
                          candidate_hash=plan["release_candidate_hash"], content_hash=plan["release_content_hash"],
                          validation_hash=plan["validation_snapshot_hash"], mapping_bundle_id=plan["mapping_bundle_id"],
                          rule_versions=model["mapping_rule_version_ids"], plan_checksum=context.plan_checksum)
        await self._send("check", "binding", [])

    async def _send(self, kind, name, rows, *, class_names=None, relationship_names=None, migrations=None):
        auth, reload_target = self.session
        live = reload_target()
        ensure(live and self.identity == target_identity(live) and live.get("last_test_status") == "success")
        live_binding, _ = await asyncio.to_thread(read_binding, self.identity[0])
        ensure(live_binding == self.live_binding,
               "正式定义或平台目标已变化，必须重新核对")
        base = settings.MAIN_BACKEND_API_BASE.rstrip("/")
        parsed = urlsplit(base)
        ensure(parsed.scheme in {"https", "http"} and parsed.hostname and not (parsed.username or parsed.password or
               parsed.query or parsed.fragment) and settings.DATA_SYNC_INTERNAL_TOKEN and auth.startswith("Bearer "))
        contract = {}
        if kind == "check":
            contract = {"fields": {k: sorted(v.values()) for k, v in self.classes.items()},
                        "edges": {k: list(v) for k, v in self.edges.items()},
                        "primary_keys": {n: k for n, k in self.keys.items()
                                         if k != {"name": "id", "type": "varchar"}},
                        "edge_keys": self.edge_keys,
                        "migrations": self.migrations}
        elif kind == "materialize":
            contract = {"class_names": list(class_names or []),
                        "relationship_names": list(relationship_names or [])}
        elif kind == "migrate":
            contract = {"migrations": list(migrations or [])}
        if self.before_commit:
            self.before_commit()
        try:
            async with httpx.AsyncClient(timeout=90, follow_redirects=False, trust_env=False) as client:
                response = await client.post(base + "/plugins/runtime-context/native-batch",
                    headers={"Authorization": auth, "X-Data-Sync-Token": settings.DATA_SYNC_INTERNAL_TOKEN},
                    json=dict(self.scope, kind=kind, name=name, rows=rows, **contract))
            if response.status_code in {401, 403, 409, 422}:
                raise NativeWriteError("原生写入未获授权、范围已变化或批次已派发，请核对")
            result = response.json()
        except (httpx.HTTPError, ValueError):
            raise NativeWriteError("原生请求无可信回执，禁止重试", unknown=kind != "check") from None
        if kind == "check":
            ensure(response.status_code == 200 and result == {"approved": True,
                                                              "plan_checksum": self.scope["plan_checksum"]})
            return
        if kind == "materialize":
            ensure(response.status_code == 200 and isinstance(result, dict) and
                   isinstance(result.get("adapterType"), str) and result["adapterType"].strip() and
                   all(isinstance(result.get(name), list) for name in (
                       "createdTables", "existingTables", "addedColumns",
                       "createdRelationshipTables", "existingRelationshipTables")),
                   "物化回执不完整，请先核对")
            return result
        if kind == "migrate":
            ensure(response.status_code == 200 and isinstance(result, dict) and
                   isinstance(result.get("adapterType"), str) and result["adapterType"].strip() and
                   isinstance(result.get("applied"), list), "迁移回执不完整，请先核对")
            # Explicit migration updates the platform JSONRule as well as the target DDL.
            # Keep the approved binding for the remaining batches in this session, but
            # advance the live binding so legitimate migration revisions are not treated
            # as mid-session drift. The migrated rule must still satisfy the approved plan.
            live_binding, live_rule = await asyncio.to_thread(read_binding, self.identity[0])
            contracts(self.model, live_rule, self.writers)
            self.live_binding = live_binding
            return result
        operation = {"objects": "upsert", "relations": "upsert-relations",
                     "objects_delete": "delete", "relations_delete": "delete-relations"}.get(kind)
        ensure(operation is not None, "未知原生批次类型")
        if (response.status_code != 200 or not isinstance(result, dict) or result.get("operation") != operation or
                any(type(result.get(k)) is not int or result[k] != len(rows) for k in ("requested", "affected"))):
            raise NativeWriteError("原生写入回执不匹配，请先核对", unknown=True)

    def _physical_endpoint(self, class_name, logical_id, *, allow_direct=False):
        key = self.keys[class_name]
        if not isinstance(logical_id, str) or not logical_id.strip():
            raise NativeWriteError("关系端点缺少对象标识")
        mapped = self.ids.get((class_name, logical_id))
        if mapped is not None:
            return mapped
        # Deletion may target an old edge whose endpoint has already left the current run.
        if allow_direct and key == {"name": "id", "type": "varchar"}:
            return physical_id(logical_id, key["type"])
        raise NativeWriteError("关系端点尚未映射到平台主键，已停止同步")

    async def write_objects(self, records):
        async with self.lock:
            ensure(self.opened)
            groups = {}
            seen, logical = set(), set()
            for record in records:
                name, values = record["class_name"], record["values"]
                ensure(record.get("row_state", "active") == "active" and name in self.classes and
                       set(values) == set(self.classes[name]))
                row = {self.classes[name][k]: v for k, v in values.items()}
                row = {k: normalize_native_value(v, self.value_types.get(name, {}).get(k)) for k, v in row.items()}
                key = self.keys[name]
                pk = physical_id(row[key["name"]], key["type"])
                rid = record.get("object_id")
                if rid is None or (isinstance(rid, str) and not rid.strip()):
                    rid = pk
                ensure(isinstance(rid, str) and rid.strip(), "对象缺少逻辑标识")
                ensure((name, rid) not in logical and (name, rid) not in self.ids and
                       (name, pk) not in seen and (name, pk) not in self.physical_ids,
                       "对象标识与平台主键不是一一对应，已停止同步")
                logical.add((name, rid))
                seen.add((name, pk))
                groups.setdefault(name, []).append((rid, pk, row))
            for name, group in groups.items():
                for offset in range(0, len(group), 1000):
                    batch = group[offset:offset + 1000]
                    await self._send("objects", name, [row for _, _, row in batch])
                    for rid, pk, row in batch:
                        self.ids[name, rid] = pk
                        self.ids[name, pk] = pk
                        self.physical_ids.add((name, pk))
                        for edge, (source, target) in self.edges.items():
                            spec = self.relation_specs.get(edge) or {}
                            if name == source:
                                self.links[edge, rid] = row[spec["fromField"]]
                            if name == target:
                                self.target_links[edge, rid] = row[spec["toField"]]
                    self.object_count += len(batch)

    @staticmethod
    def _relation_scalar(value):
        ensure(value is not None and not isinstance(value, (bool, list, dict)) and
               (not isinstance(value, str) or value.strip()), "关系连接值为空或格式无效")
        return str(value)

    def _relation_edge(self, key, record, *, allow_direct=False):
        spec = self.relation_specs.get(key) or {}
        if spec.get("linkTable"):
            source = self.links.get((key, record["from_id"]))
            target = self.target_links.get((key, record["to_id"]))
            ensure(source is not None and target is not None,
                   "n:n 关系端点缺少连接字段值，已停止同步")
            return self._relation_scalar(source), self._relation_scalar(target)
        source = self._physical_endpoint(record["from_class"], record["from_id"], allow_direct=allow_direct)
        target = self._physical_endpoint(record["to_class"], record["to_id"], allow_direct=allow_direct)
        # For an FK relationship the source row may still carry a business value
        # (for example ``CUS-1001``) while the target object has a generated
        # physical primary key. The pipeline has already resolved this edge to
        # concrete object endpoints; the data engine rewrites the FK column to
        # the referenced physical key using these two endpoints.
        return source, target

    async def write_relations(self, records):
        async with self.lock:
            ensure(self.opened)
            groups = {}
            for row in records:
                key = row["relationship_key"]
                ensure(row.get("row_state", "active") == "active" and
                       self.edges.get(key) == (row["from_class"], row["to_class"]))
                source, target = self._relation_edge(key, row)
                groups.setdefault(key, []).append({"sourceId": source, "targetId": target})
            for key, group in groups.items():
                for offset in range(0, len(group), 1000):
                    batch = group[offset:offset + 1000]
                    await self._send("relations", key, batch)
                    self.relation_count += len(batch)

    async def delete_objects(self, records):
        async with self.lock:
            ensure(self.opened)
            groups = {}
            for record in records:
                name = record.get("class_name")
                ensure(name in self.classes, "删除对象不在当前目标范围内")
                key = self.keys[name]
                values = record.get("values")
                row = None
                if isinstance(values, dict) and values:
                    ensure(set(values) == set(self.classes[name]), "删除对象字段与目标契约不一致")
                    row = {self.classes[name][k]: v for k, v in values.items()}
                    pk = physical_id(row[key["name"]], key["type"])
                else:
                    rid = record.get("object_id")
                    ensure(key == {"name": "id", "type": "varchar"} and isinstance(rid, str) and rid.strip(),
                           "删除对象缺少主键值，不能安全删除")
                    pk = physical_id(rid, key["type"])
                rid = record.get("object_id")
                if isinstance(rid, str) and rid.strip():
                    self.ids[name, rid] = pk
                    self.ids[name, pk] = pk
                    if row is not None:
                        for edge, (source, target) in self.edges.items():
                            spec = self.relation_specs.get(edge) or {}
                            if name == source:
                                self.links[edge, rid] = row[spec["fromField"]]
                            if name == target:
                                self.target_links[edge, rid] = row[spec["toField"]]
                groups.setdefault(name, []).append({key["name"]: pk})
            for name, keys in groups.items():
                unique = list({tuple(sorted(item.items())): item for item in keys}.values())
                for offset in range(0, len(unique), 1000):
                    await self._send("objects_delete", name, unique[offset:offset + 1000])

    async def delete_relations(self, records):
        async with self.lock:
            ensure(self.opened)
            groups = {}
            for record in records:
                key = record.get("relationship_key")
                ensure(self.edges.get(key) == (record.get("from_class"), record.get("to_class")),
                       "删除关系不在当前目标范围内")
                source, target = self._relation_edge(key, record, allow_direct=True)
                groups.setdefault(key, []).append({"sourceId": source, "targetId": target})
            for key, rows in groups.items():
                unique = list({(row["sourceId"], row["targetId"]): row for row in rows}.values())
                for offset in range(0, len(unique), 1000):
                    await self._send("relations_delete", key, unique[offset:offset + 1000])

    async def tombstone_objects(self, records):
        raise NativeWriteError("原生目标不支持墓碑语义，请使用精确删除")

    async def abort(self, error):
        self.opened = False
        self.session = None
        self.ids.clear()
        self.physical_ids.clear()
        self.links.clear()
        self.target_links.clear()

    async def finish(self):
        ensure(self.opened)
        await self.abort(None)
        return {"target_key": self.target_key, "objects_written": self.object_count,
                "relations_written": self.relation_count, "status": "success"}
