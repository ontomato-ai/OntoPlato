"""Opt-in write boundary for one approved native release. No caller-provided routes or credentials."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from typing import Literal

import httpx
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError
from redis.asyncio import Redis
from sqlalchemy import select

from app.config import settings
from app.database import get_db
from app.deps import get_current_identity
from app.models import (
    ExternalIdentity, OntologyReleaseCandidate, OntologyReleaseValidationSnapshot,
    Project, ProjectMember,
)
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
from app.services.authz.authorization_service import AuthorizationService
from app.services.authz.project_access import verify_project_access


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Binding(StrictModel):
    project_id: PositiveInt
    target_id: PositiveInt
    domain_id: str = Field(min_length=1)
    revision: PositiveInt
    rule_digest: str = Field(pattern="^[a-f0-9]{64}$")
    adapter_digest: str = Field(pattern="^[a-f0-9]{64}$")


class PrimaryKey(StrictModel):
    name: str = Field(min_length=1)
    type: Literal["varchar", "text", "int", "long"]

    def canonical(self, value):
        if self.type in {"varchar", "text"}:
            require(isinstance(value, str) and value and value == value.strip() and chr(0) not in value)
        else:
            bound = 2 ** (31 if self.type == "int" else 63)
            require(type(value) in (str, int) and re.fullmatch(r"0|-?[1-9][0-9]{0,18}", str(value)) and
                    -bound <= int(value) < bound)
        return str(value)


class MigrationOperation(StrictModel):
    kind: Literal["rename_table", "rename_column", "change_column_type"]
    className: str = Field(min_length=1)
    attributeName: str | None = None
    newName: str | None = None
    newType: str | None = None


class EdgeKey(StrictModel):
    source: PrimaryKey
    target: PrimaryKey


class Approval(Binding):
    # Operator-owned allowlist, never populated from target config or a panel.
    subject: str = Field(min_length=1)
    expires: PositiveInt
    candidate_id: PositiveInt
    plan_checksum: str = Field(pattern="^[a-f0-9]{64}$")
    fields: dict[str, list[str]]
    edges: dict[str, list[str]] = Field(default_factory=dict)
    primary_keys: dict[str, PrimaryKey] = Field(default_factory=dict)
    edge_keys: dict[str, EdgeKey] = Field(default_factory=dict)
    migrations: list[MigrationOperation] = Field(default_factory=list)

    def key(self, name):
        return self.primary_keys.get(name, PrimaryKey(name="id", type="varchar"))

    def edge_key(self, name, side, endpoint):
        explicit = self.edge_keys.get(name)
        return getattr(explicit, side) if explicit is not None else self.key(endpoint)


class Batch(Binding):
    kind: Literal[
        "check", "materialize", "migrate", "objects", "relations",
        "objects_delete", "relations_delete",
    ]
    release_id: PositiveInt | None
    candidate_id: PositiveInt
    candidate_hash: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    validation_hash: str = Field(min_length=1)
    mapping_bundle_id: PositiveInt
    rule_versions: list[PositiveInt]
    plan_checksum: str = Field(pattern="^[a-f0-9]{64}$")
    name: str = Field(min_length=1)
    fields: dict[str, list[str]] = Field(default_factory=dict)
    edges: dict[str, list[str]] = Field(default_factory=dict)
    primary_keys: dict[str, PrimaryKey] = Field(default_factory=dict)
    edge_keys: dict[str, EdgeKey] = Field(default_factory=dict)
    migrations: list[MigrationOperation] = Field(default_factory=list)
    class_names: list[str] = Field(default_factory=list)
    relationship_names: list[str] = Field(default_factory=list)
    rows: list[dict[str, str | int | float | bool | None]] = Field(default_factory=list, max_length=1000)


def require(condition, message="原生同步授权与当前发布范围不一致", status=409):
    if not condition:
        raise HTTPException(status, message)


def migration_dict(operation: MigrationOperation) -> dict[str, str]:
    name = str(operation.className or "").strip()
    attribute = str(operation.attributeName or "").strip()
    new_name = str(operation.newName or "").strip()
    new_type = str(operation.newType or "").strip()
    require(name and not name.startswith(("platform:", "episteme_")), "原生迁移对象标识无效", 422)
    if operation.kind == "rename_table":
        require(new_name and not attribute and not new_type, "rename_table 迁移字段不完整", 422)
        return {"kind": operation.kind, "className": name, "newName": new_name}
    require(attribute and not attribute.startswith(("platform:", "episteme_")), "原生迁移属性标识无效", 422)
    if operation.kind == "rename_column":
        require(new_name and not new_type, "rename_column 迁移字段不完整", 422)
        return {"kind": operation.kind, "className": name,
                "attributeName": attribute, "newName": new_name}
    require(new_type and not new_name, "change_column_type 迁移字段不完整", 422)
    return {"kind": operation.kind, "className": name,
            "attributeName": attribute, "newType": new_type}


def approved_scope(batch: Batch) -> Approval:
    try:
        approval = Approval.model_validate_json(settings.GEWU_NATIVE_APPROVAL)
    except ValidationError:
        raise HTTPException(403, "未启用当前批次的原生写入授权") from None
    require(approval.expires > time.time() and all(getattr(batch, key) == getattr(approval, key)
            for key in (*Binding.model_fields, "candidate_id", "plan_checksum")), status=403)
    require(all(k and not k.startswith(("platform:", "episteme_")) and approval.key(k).name in fields
                and len(set(fields)) == len(fields)
                for k, fields in approval.fields.items()), status=403)
    require(set(approval.primary_keys) <= approval.fields.keys(), status=403)
    require(set(approval.edge_keys) <= approval.edges.keys(), status=403)
    require(all(len(approval.edges.get(name) or []) == 2 for name in approval.edge_keys)
            and all(keys.source.name in approval.fields.get(approval.edges[name][0], [])
                    and keys.target.name in approval.fields.get(approval.edges[name][1], [])
                    for name, keys in approval.edge_keys.items()), status=403)
    migrations = [json.dumps(migration_dict(item), sort_keys=True, separators=(",", ":"))
                  for item in approval.migrations]
    require(len(migrations) == len(set(migrations)), "原生迁移审批范围存在重复项", status=403)
    return approval


async def authorize(db, authorization: str, batch: Batch, approval: Approval):
    scheme, _, token = authorization.partition(" ")
    require(scheme.lower() == "bearer" and token.strip(), status=401)
    user = await get_current_identity(token=token.strip(), db=db)
    project_id = batch.project_id
    await verify_project_access(project_id, user, db)
    project = await db.get(Project, project_id)
    require(project and project.status == "active" and user.is_active and user.status == "active" and
            str((project.config or {}).get("platform_domain_id")) == batch.domain_id, status=403)
    ids = (await db.scalars(select(ExternalIdentity.external_user_id).where(
        ExternalIdentity.provider == "ontoplato", ExternalIdentity.local_user_id == user.id))).all()
    require(ids == [f"{batch.domain_id}:{approval.subject}"], status=403)
    require(await db.scalar(select(ProjectMember.id).where(ProjectMember.project_id == project_id,
                                                        ProjectMember.user_id == user.id)), status=403)
    require(await AuthorizationService(db).has_permission(user, "data_sync.manage", "project", project_id), status=403)
    candidate = await db.get(OntologyReleaseCandidate, batch.candidate_id)
    require(candidate and candidate.project_id == project_id and candidate.status == "published" and
            candidate.ontology_version_id and candidate.published_at and candidate.release_quality_status == "passed" and
            candidate.candidate_hash == batch.candidate_hash and candidate.release_content_hash == batch.content_hash and
            candidate.mapping_bundle_id == batch.mapping_bundle_id and candidate.mapping_rule_version_ids == batch.rule_versions)
    snapshot = await db.get(OntologyReleaseValidationSnapshot, candidate.active_validation_snapshot_id)
    require(snapshot and snapshot.status == "completed" and snapshot.project_id == project_id and
            snapshot.ontology_id == candidate.ontology_id and snapshot.candidate_id == candidate.id and
            snapshot.snapshot_hash == batch.validation_hash and snapshot.release_content_hash == batch.content_hash)
    versions = (await db.scalars(select(OntologyMappingRuleVersion.id).where(
        OntologyMappingRuleVersion.project_id == project_id,
        OntologyMappingRuleVersion.ontology_id == candidate.ontology_id,
        OntologyMappingRuleVersion.id.in_(batch.rule_versions),
        OntologyMappingRuleVersion.status.in_(["published", "ready"])))).all()
    require(versions and sorted(versions) == sorted(batch.rule_versions), "映射规则已失效，请重新核对")


def _scope_fields(scope: Approval, name: str) -> tuple[set[str], PrimaryKey]:
    fields = set(scope.fields.get(name, []))
    key = scope.key(name)
    require(key.name in fields, "原生目标主键不在已审核字段范围内", 422)
    return fields, key


def _edge_endpoints(scope: Approval, name: str) -> list[str]:
    edge = scope.edges.get(name, [])
    require(len(edge) == 2 and all(c in scope.fields for c in edge),
            "原生关系不在已审核范围内", 422)
    return list(edge)


def _relation_rows(name: str, rows: list[dict], scope: Approval, edge: list[str],
                   *, require_unique_sources: bool) -> list[dict]:
    require(rows, "原生关系批次不能为空", 422)
    require(all(set(row) == {"sourceId", "targetId"} and
                all(isinstance(v, str) and v.strip() for v in row.values()) for row in rows),
            "原生关系行格式无效", 422)
    source_key = scope.edge_key(name, "source", edge[0])
    target_key = scope.edge_key(name, "target", edge[1])
    for row in rows:
        source_key.canonical(row["sourceId"])
        target_key.canonical(row["targetId"])
    pairs = [(row["sourceId"], row["targetId"]) for row in rows]
    require(len(pairs) == len(set(pairs)), "原生关系批次存在重复边", 422)
    if require_unique_sources:
        require(len({row["sourceId"] for row in rows}) == len(rows), "同一源对象在单批关系中只能出现一次", 422)
    return [{"relationName": name, "sourceClassName": edge[0],
             "targetClassName": edge[1], **row} for row in rows]


def dispatch_for(batch: Batch, scope: Approval) -> tuple[str, str, dict]:
    name, rows = batch.name, batch.rows
    if batch.kind == "materialize":
        classes = list(batch.class_names)
        relationships = list(batch.relationship_names)
        require(not rows and not batch.fields and not batch.edges and not batch.primary_keys and not batch.migrations,
                "materialize 批次字段无效", 422)
        require(classes or relationships, "materialize 至少需要一个对象或关系", 422)
        require(len(set(classes)) == len(classes) and len(set(relationships)) == len(relationships),
                "materialize 目标存在重复项", 422)
        require(all(c and not c.startswith(("platform:", "episteme_")) and c in scope.fields for c in classes),
                "materialize 对象不在已审核范围内", 403)
        require(all(r and r in scope.edges for r in relationships),
                "materialize 关系不在已审核范围内", 403)
        return "materialize", "materialize", {
            "domainId": batch.domain_id,
            "classNames": classes,
            "relationshipNames": relationships,
        }
    if batch.kind == "migrate":
        operations = [migration_dict(item) for item in batch.migrations]
        approved = [migration_dict(item) for item in scope.migrations]
        require(not rows and not batch.fields and not batch.edges and not batch.primary_keys
                and not batch.class_names and not batch.relationship_names,
                "migrate 批次字段无效", 422)
        require(len(operations) == 1, "migrate 每次只能提交一个显式迁移操作", 422)
        require(operations[0] in approved, "原生迁移范围与审批不一致", 403)
        operation = operations[0]
        if operation["kind"] == "rename_table":
            require(operation["newName"] in scope.fields, "迁移目标对象不在已审核范围内", 403)
        elif operation["kind"] == "rename_column":
            fields = set(scope.fields.get(operation["className"], []))
            require(operation["newName"] in fields, "迁移目标属性不在已审核范围内", 403)
        else:
            fields = set(scope.fields.get(operation["className"], []))
            require(operation["attributeName"] in fields, "迁移目标属性不在已审核范围内", 403)
        return "migrate", "migrate", {"domainId": batch.domain_id, "operations": operations}
    require(not batch.class_names and not batch.relationship_names and not batch.migrations,
            "数据批次不接收结构参数", 422)
    require(name and not name.startswith(("episteme_", "platform:")), "原生数据批次名称无效", 422)
    if batch.kind == "objects":
        require(rows, "原生对象批次不能为空", 422)
        fields, key = _scope_fields(scope, name)
        require(all(set(row) == fields for row in rows), "原生对象字段与已审核范围不一致", 422)
        require(len({key.canonical(row[key.name]) for row in rows}) == len(rows), "原生对象批次主键重复", 422)
        return "upsert", "objects/upsert", {
            "domainId": batch.domain_id, "className": name, "objects": rows,
        }
    if batch.kind == "objects_delete":
        require(rows, "原生对象删除批次不能为空", 422)
        fields, key = _scope_fields(scope, name)
        require(all(set(row) == {key.name} for row in rows), "原生对象删除批次必须只包含主键", 422)
        require(len({key.canonical(row[key.name]) for row in rows}) == len(rows), "原生对象删除批次主键重复", 422)
        return "delete", "objects/delete", {
            "domainId": batch.domain_id, "className": name, "keys": rows,
        }
    edge = _edge_endpoints(scope, name)
    if batch.kind == "relations":
        return "upsert-relations", "relations/upsert", {
            "domainId": batch.domain_id,
            "relations": _relation_rows(name, rows, scope, edge, require_unique_sources=True),
        }
    if batch.kind == "relations_delete":
        return "delete-relations", "relations/delete", {
            "domainId": batch.domain_id,
            "relations": _relation_rows(name, rows, scope, edge, require_unique_sources=False),
        }
    raise HTTPException(422, "未知原生批次类型")


def check_contract(batch: Batch, scope: Approval) -> None:
    require(not batch.rows and not batch.class_names and not batch.relationship_names,
            "check 批次不接收数据或结构参数", 422)
    require(batch.fields and batch.fields == scope.fields and batch.edges == scope.edges
            and batch.primary_keys == scope.primary_keys,
            "审批范围与已发布对象、属性或关系不一致", 403)
    if scope.edge_keys:
        require(batch.edge_keys == scope.edge_keys, "审批范围与关系连接键不一致", 403)
    require([migration_dict(item) for item in batch.migrations] ==
            [migration_dict(item) for item in scope.migrations],
            "审批范围与已发布结构迁移不一致", 403)


async def claim(batch: Batch, scope: Approval):
    # Retain the claim through expiry even on timeout; never automatically replay an ambiguous batch.
    if batch.kind in {"objects", "objects_delete"}:
        key = scope.key(batch.name)
        identities = sorted(key.canonical(row[key.name]) for row in batch.rows)
    elif batch.kind in {"relations", "relations_delete"}:
        edge = scope.edges.get(batch.name, [])
        if len(edge) == 2:
            source_key = scope.edge_key(batch.name, "source", edge[0])
            target_key = scope.edge_key(batch.name, "target", edge[1])
            identities = sorted((source_key.canonical(row["sourceId"]),
                                 target_key.canonical(row["targetId"])) for row in batch.rows)
        else:
            identities = sorted((row["sourceId"], row["targetId"]) for row in batch.rows)
    else:
        identities = []
    payload = json.dumps({
        "domain_id": batch.domain_id,
        "target_id": batch.target_id,
        "plan_checksum": batch.plan_checksum,
        "kind": batch.kind,
        "name": batch.name,
        "class_names": batch.class_names,
        "relationship_names": batch.relationship_names,
        "migrations": [migration_dict(item) for item in batch.migrations],
        "identities": identities,
    }, sort_keys=True, separators=(",", ":")).encode()
    key = hashlib.sha256(payload).hexdigest()
    async with Redis.from_url(settings.REDIS_URL) as redis:
        # Bind the first actual dispatch, not a read-only check, to a single release.
        owner = f"gewu:native:release:{batch.project_id}:{batch.target_id}:{batch.plan_checksum}"
        if not await redis.set(owner, str(batch.release_id), nx=True, exat=scope.expires + 86400):
            require(await redis.get(owner) == str(batch.release_id).encode(), "本次原生计划已绑定其他批次")
        require(await redis.set("gewu:native:" + key, str(batch.release_id), nx=True, exat=scope.expires + 86400),
                "该批次已派发或结果待核对，不会自动重试")


def _validate_catalog_receipt(result, kind: str) -> dict:
    require(isinstance(result, dict) and isinstance(result.get("adapterType"), str) and
            bool(result["adapterType"].strip()), "原生结构操作回执不完整", 502)
    if kind == "materialize":
        lists = ("createdTables", "existingTables", "addedColumns",
                 "createdRelationshipTables", "existingRelationshipTables")
        require(all(isinstance(result.get(name), list) for name in lists), "物化回执不完整", 502)
    else:
        require(isinstance(result.get("applied"), list), "迁移回执不完整", 502)
    return result


async def native_batch(batch: Batch, authorization: str = Header(default=""),
                       x_data_sync_token: str = Header(default=""), db=Depends(get_db)):
    internal = settings.DATA_SYNC_INTERNAL_TOKEN
    require(batch.project_id == settings.GEWU_NATIVE_PROJECT_ID and internal and
            hmac.compare_digest(internal.encode(), x_data_sync_token.encode()), status=403)
    scope = approved_scope(batch)
    await authorize(db, authorization, batch, scope)
    token = settings.ONTOMATO_QUERY_SERVICE_TOKEN
    require(token and settings.DATA_ENGINE_INTERNAL_URL, "原生服务不可用", 503)
    if batch.kind == "check":
        check_contract(batch, scope)
        return {"approved": True, "plan_checksum": batch.plan_checksum}
    require(batch.release_id, "原生写入批次必须绑定正式发布批次", 422)
    operation, suffix, payload = dispatch_for(batch, scope)
    endpoint = settings.DATA_ENGINE_INTERNAL_URL.rstrip("/") + "/internal/ontology/data/" + suffix
    # Validate serializability before establishing the dispatch fence.
    body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
    require(len(body) <= 4_000_000 and scope.expires > time.time(), "原生写入载荷超限或授权已过期", 422)
    if batch.kind != "materialize":
        await claim(batch, scope)
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False) as client:
            response = await client.post(endpoint, content=body, headers={
                "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": token})
        receipt = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "原生写入结果未知，请先核对回执") from None
    if batch.kind in {"materialize", "migrate"}:
        require(response.status_code == 200, "原生结构操作失败", 502)
        return _validate_catalog_receipt(receipt, batch.kind)
    require(response.status_code == 200 and isinstance(receipt, dict) and
            set(receipt) == {"adapterType", "operation", "requested", "affected"} and
            receipt.get("operation") == operation and isinstance(receipt.get("adapterType"), str) and
            receipt["adapterType"].strip() and
            all(type(receipt.get(k)) is int and receipt[k] == len(batch.rows) for k in ("requested", "affected")),
            "原生回执不完整，请先核对落库结果", 502)
    return {"operation": operation, "requested": len(batch.rows), "affected": len(batch.rows)}
