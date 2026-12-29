"""Manual, non-destructive platform target. Neither endpoint nor authority comes from the plan."""
from __future__ import annotations

import asyncio
import json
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


def read_binding(project_id):
    # Reuse the two existing discovery connections, never fetch adapter credentials.
    def one(url, sql, value):
        ensure(url)
        with psycopg.connect(url, connect_timeout=5, options="-c default_transaction_read_only=on -c statement_timeout=5000") as conn:
            row = conn.execute(sql, (value,)).fetchone()
            ensure(row)
            return row
    domain, = one(settings.DATA_SYNC_SOURCE_DATABASE_URL,
                  "SELECT config->>'platform_domain_id' FROM projects WHERE id=%s AND status='active'", project_id)
    ensure(domain)
    revision, rule_hash, adapter_hash, raw = one(settings.PLATFORM_DATABASE_URL, """
        SELECT r.revision, encode(sha256(convert_to(r.content::text,'UTF8')),'hex'),
               encode(sha256(convert_to(b.content::text,'UTF8')),'hex'), r.content::text
          FROM json_rule r JOIN business_config b ON b.id=r.id WHERE r.id=%s""", domain)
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


def contracts(ontology, rule):
    aliases = {"string": "varchar", "datetime2": "timestamp", "decimal": "double", "numeric": "double"}
    formal = {c["className"]: c for c in rule["classDef"]}
    ensure(len(formal) == len(rule["classDef"]))
    classes = {}
    for cls in ontology["classes"]:
        name = cls["class_name"]
        ensure(name in formal and name not in classes and not name.startswith(("episteme_", "platform:")))
        attrs = formal[name]["attrs"]
        allowed = {a["name"]: a for a in attrs if a.get("enable") is not False}
        ensure(len(allowed) == len(attrs) and [a["name"] for a in attrs if a.get("primaryKey")] == ["id"]
               and allowed["id"]["type"] == "varchar", "仅支持具有明确字符串 id 主键的原生对象")
        fields = {}
        for attr in cls["attributes"]:
            key = attr["attr_key"]
            field = attr.get("field_name") or key
            kind = attr["data_type"].lower()
            ensure(attr.get("enabled") is not False and field not in fields and key not in fields.values() and
                   key in allowed and aliases.get(kind, kind) == allowed[key]["type"] and
                   bool(attr.get("is_primary_key")) == (key == "id"))
            fields[field] = key
        ensure(set(fields.values()) == set(allowed))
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
               physical.get("fromField") in classes[endpoints[0]].values() and physical.get("fromField") != "id" and
               physical.get("toField") == "id" and not physical.get("linkTable"), "关系未绑定到明确的外键，不能写入")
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
        self.ids = set()
        self.links = {}
        self.lock = asyncio.Lock()

    def set_before_target_commit(self, callback):
        self.before_commit = callback

    async def open(self, context):
        ensure(self.session and self.session[0] and context.release_batch_id and context.project_id == self.identity[0])
        plan = validate_publication_plan(context.plan, require_published_candidate=True, deep_copy=False)
        ensure(not plan.get("lineage_binding") and plan["project_id"] == context.project_id and
               plan["plan_checksum"] == context.plan_checksum and
               plan["release_candidate_status"] == "published" and plan["release_quality_status"] == "passed" and
               plan["target_eligibility"] == {self.target_key: "ready"})
        require_target_ready(plan, self.target_key)
        self.binding, rule = await asyncio.to_thread(read_binding, context.project_id)
        model = plan["ontology"]
        self.classes, self.edges = contracts(model, rule)
        self.foreign_keys = {k: rule["relationship_rule"][k]["fromField"] for k in self.edges}
        self.scope = dict(self.binding, project_id=context.project_id, target_id=self.identity[1],
                          release_id=context.release_batch_id, candidate_id=plan["release_candidate_id"],
                          candidate_hash=plan["release_candidate_hash"], content_hash=plan["release_content_hash"],
                          validation_hash=plan["validation_snapshot_hash"], mapping_bundle_id=plan["mapping_bundle_id"],
                          rule_versions=model["mapping_rule_version_ids"], plan_checksum=context.plan_checksum)
        await self._send("check", "binding", [])
        self.opened = True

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
                        "edges": {k: list(v) for k, v in self.edges.items()}}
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
            seen = set()
            for record in records:
                name, values = record["class_name"], record["values"]
                ensure(record.get("row_state", "active") == "active" and name in self.classes and
                       set(values) == set(self.classes[name]))
                row = {self.classes[name][k]: v for k, v in values.items()}
                identity = (name, row["id"])
                ensure(isinstance(row["id"], str) and row["id"].strip() and row["id"] == record.get("object_id")
                       and identity not in seen and identity not in self.ids)
                seen.add(identity)
                groups.setdefault(name, []).append(row)
            for name, group in groups.items():
                for offset in range(0, len(group), 1000):
                    batch = group[offset:offset + 1000]
                    await self._send("objects", name, batch)
                    self.ids.update((name, row["id"]) for row in batch)
                    for edge, (source, _) in self.edges.items():
                        if name == source:
                            for row in batch:
                                self.links[edge, row["id"]] = row[self.foreign_keys[edge]]
                    self.object_count += len(batch)

    async def write_relations(self, records):
        async with self.lock:
            ensure(self.opened)
            groups = {}
            for row in records:
                key = row["relationship_key"]
                ensure(row.get("row_state", "active") == "active" and
                       self.edges.get(key) == (row["from_class"], row["to_class"]) and
                       self.links.get((key, row["from_id"])) == row["to_id"] and
                       (row["from_class"], row["from_id"]) in self.ids and (row["to_class"], row["to_id"]) in self.ids)
                groups.setdefault(key, []).append({"sourceId": row["from_id"], "targetId": row["to_id"]})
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
        self.links.clear()

    async def finish(self):
        ensure(self.opened)
        await self.abort(None)
        return {"target_key": self.target_key, "objects_written": self.object_count,
                "relations_written": self.relation_count, "status": "success"}
