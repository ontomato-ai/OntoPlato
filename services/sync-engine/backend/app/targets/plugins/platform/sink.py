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


def primary_keys(ontology, rule):
    definitions = {c["className"]: c for c in rule["classDef"]}
    result = {}
    for cls in ontology["classes"]:
        name = cls["class_name"]
        keys = [a for a in definitions.get(name, {}).get("attrs", []) if a.get("primaryKey") is True]
        ensure(len(keys) == 1 and keys[0].get("enable") is not False and keys[0].get("name") and
               keys[0].get("type") in {"varchar", "text", "int", "long"},
               f"{name} 需要一个已启用的字符串或整数主键；复合业务键请先生成稳定对象标识")
        result[name] = {"name": keys[0]["name"], "type": keys[0]["type"]}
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
    aliases = {"string": "varchar", "integer": "int", "int4": "int", "int8": "long",
               "smallint": "int", "int2": "int", "bigint": "long", "bool": "boolean", "datetime2": "timestamp", "decimal": "double", "numeric": "double"}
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
            kind = attr["data_type"].lower()
            ensure(attr.get("enabled") is not False and field not in fields and key not in fields.values() and
                   key in allowed and aliases.get(kind, kind) == allowed[key]["type"] and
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
        ensure(key not in edges and all(c in classes for c in endpoints) and
               endpoints == (physical.get("fromclass"), physical.get("toclass")) and
               physical.get("fromField") in classes[endpoints[0]].values() and physical.get("fromField") != keys[endpoints[0]]["name"] and
               physical.get("toField") == keys[endpoints[1]]["name"] and not physical.get("linkTable"), "关系未绑定到明确的外键，不能写入")
        edges[key] = endpoints
    return classes, edges


class NativeSink:
    durable_across_process_restarts = False
    capabilities = {"upsert": True, "delete": False, "tombstone": False, "transactions": False,
                    "max_parallelism": 1, "max_batch_size": 1000}

    def __init__(self, target, *, native_session=None):
        self.target_key = publication_target_key(target)
        self.identity = target_identity(target)
        self.session = native_session
        self.object_count = self.relation_count = 0
        self.before_commit = None
        self.opened = False
        self.ids = {}
        self.physical_ids = set()
        self.links = {}
        self.lock = asyncio.Lock()

    def set_before_target_commit(self, callback):
        self.before_commit = callback

    async def open(self, context):
        ensure(context.release_batch_id)
        await self._check_scope(context)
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
        model, writers = instance_contract(plan)
        self.classes, self.edges = contracts(model, rule, writers)
        self.keys = primary_keys(model, rule)
        self.foreign_keys = {k: rule["relationship_rule"][k]["fromField"] for k in self.edges}
        self.scope = dict(self.binding, project_id=context.project_id, target_id=self.identity[1],
                          release_id=context.release_batch_id, candidate_id=plan["release_candidate_id"],
                          candidate_hash=plan["release_candidate_hash"], content_hash=plan["release_content_hash"],
                          validation_hash=plan["validation_snapshot_hash"], mapping_bundle_id=plan["mapping_bundle_id"],
                          rule_versions=model["mapping_rule_version_ids"], plan_checksum=context.plan_checksum)
        await self._send("check", "binding", [])

    async def _send(self, kind, name, rows):
        auth, reload_target = self.session
        live = reload_target()
        ensure(live and self.identity == target_identity(live) and live.get("last_test_status") == "success")
        ensure((await asyncio.to_thread(read_binding, self.identity[0]))[0] == self.binding,
               "正式定义或平台目标已变化，必须重新核对")
        base = settings.MAIN_BACKEND_API_BASE.rstrip("/")
        parsed = urlsplit(base)
        ensure(parsed.scheme in {"https", "http"} and parsed.hostname and not (parsed.username or parsed.password or
               parsed.query or parsed.fragment) and settings.DATA_SYNC_INTERNAL_TOKEN and auth.startswith("Bearer "))
        contract = {}
        if kind == "check":
            contract = {"fields": {k: sorted(v.values()) for k, v in self.classes.items()},
                        "edges": {k: list(v) for k, v in self.edges.items()},
                        "primary_keys": {n: k for n, k in self.keys.items() if k != {"name": "id", "type": "varchar"}}}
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
            ensure(response.status_code == 200 and result == {"approved": True, "plan_checksum": self.scope["plan_checksum"]})
            return
        op = "upsert" if kind == "objects" else "upsert-relations"
        if (response.status_code != 200 or not isinstance(result, dict) or result.get("operation") != op or
                any(type(result.get(k)) is not int or result[k] != len(rows) for k in ("requested", "affected"))):
            raise NativeWriteError("原生写入回执不匹配，请先核对", unknown=True)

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
                key, rid = self.keys[name], record.get("object_id")
                pk = physical_id(row[key["name"]], key["type"])
                ensure(isinstance(rid, str) and rid.strip() and (key != {"name": "id", "type": "varchar"} or rid == pk))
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
                        self.physical_ids.add((name, pk))
                        for edge, (source, _) in self.edges.items():
                            if name == source:
                                self.links[edge, rid] = row[self.foreign_keys[edge]]
                    self.object_count += len(batch)

    async def write_relations(self, records):
        async with self.lock:
            ensure(self.opened)
            groups = {}
            for row in records:
                key = row["relationship_key"]
                ensure(row.get("row_state", "active") == "active" and
                       self.edges.get(key) == (row["from_class"], row["to_class"]) and
                       (row["from_class"], row["from_id"]) in self.ids and (row["to_class"], row["to_id"]) in self.ids)
                source = self.ids[row["from_class"], row["from_id"]]
                target = self.ids[row["to_class"], row["to_id"]]
                ensure(physical_id(self.links[key, row["from_id"]], self.keys[row["to_class"]]["type"]) == target)
                groups.setdefault(key, []).append({"sourceId": source, "targetId": target})
            for key, group in groups.items():
                for offset in range(0, len(group), 1000):
                    batch = group[offset:offset + 1000]
                    await self._send("relations", key, batch)
                    self.relation_count += len(batch)

    async def delete_objects(self, records):
        raise NativeWriteError("不允许原生删除、重建或墓碑写入")

    delete_relations = tombstone_objects = delete_objects

    async def abort(self, error):
        self.opened = False
        self.session = None
        self.ids.clear()
        self.physical_ids.clear()
        self.links.clear()

    async def finish(self):
        ensure(self.opened)
        await self.abort(None)
        return {"target_key": self.target_key, "objects_written": self.object_count,
                "relations_written": self.relation_count, "status": "success"}
