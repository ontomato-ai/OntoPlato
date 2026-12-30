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


class Approval(Binding):
    # Operator-owned allowlist, never populated from target config or a panel.
    subject: str = Field(min_length=1)
    expires: PositiveInt
    candidate_id: PositiveInt
    plan_checksum: str = Field(pattern="^[a-f0-9]{64}$")
    fields: dict[str, list[str]]
    edges: dict[str, list[str]] = Field(default_factory=dict)
    primary_keys: dict[str, PrimaryKey] = Field(default_factory=dict)

    def key(self, name):
        return self.primary_keys.get(name, PrimaryKey(name="id", type="varchar"))


class Batch(Binding):
    kind: Literal["check", "objects", "relations"]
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
    rows: list[dict[str, str | int | float | bool | None]] = Field(default_factory=list, max_length=1000)


def require(condition, message="原生同步授权与当前发布范围不一致", status=409):
    if not condition:
        raise HTTPException(status, message)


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


def payload_for(batch: Batch, scope: Approval):
    name, rows = batch.name, batch.rows
    require(rows and not name.startswith(("episteme_", "platform:")))
    if batch.kind == "objects":
        fields = set(scope.fields.get(name, []))
        key = scope.key(name)
        require(key.name in fields and all(set(row) == fields for row in rows))
        require(len({key.canonical(row[key.name]) for row in rows}) == len(rows))
        return "upsert", {"domainId": batch.domain_id, "className": name, "objects": rows}
    edge = scope.edges.get(name, [])
    require(batch.kind == "relations" and len(edge) == 2 and all(c in scope.fields for c in edge))
    require(all(set(row) == {"sourceId", "targetId"} and all(isinstance(v, str) and v.strip() for v in row.values())
                for row in rows))
    for row in rows:
        scope.key(edge[0]).canonical(row["sourceId"])
        scope.key(edge[1]).canonical(row["targetId"])
    require(len({row["sourceId"] for row in rows}) == len(rows))
    return "upsert-relations", {"domainId": batch.domain_id, "relations": [
        {"relationName": name, "sourceClassName": edge[0], "targetClassName": edge[1], **row} for row in rows]}


async def claim(batch: Batch, scope: Approval):
    # Retain the claim through expiry even on timeout; never automatically replay an ambiguous batch.
    key = hashlib.sha256(json.dumps([batch.domain_id, batch.target_id, batch.plan_checksum, batch.kind,
        batch.name, sorted(scope.key(batch.name).canonical(row[scope.key(batch.name).name])
                           if batch.kind == "objects" else (row["sourceId"], row["targetId"])
                           for row in batch.rows)], separators=(",", ":")).encode()).hexdigest()
    async with Redis.from_url(settings.REDIS_URL) as redis:
        # Bind the first actual dispatch, not a read-only check, to a single release.
        owner = f"gewu:native:release:{batch.project_id}:{batch.target_id}:{batch.plan_checksum}"
        if not await redis.set(owner, str(batch.release_id), nx=True, exat=scope.expires + 86400):
            require(await redis.get(owner) == str(batch.release_id).encode(), "本次原生计划已绑定其他批次")
        require(await redis.set("gewu:native:" + key, str(batch.release_id), nx=True, exat=scope.expires + 86400),
                "该批次已派发或结果待核对，不会自动重试")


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
        require(not batch.rows and batch.fields and batch.fields == scope.fields and batch.edges == scope.edges
                and batch.primary_keys == scope.primary_keys,
                "审批范围与已发布对象、属性或关系不一致")
        return {"approved": True, "plan_checksum": batch.plan_checksum}
    require(batch.release_id and not batch.fields and not batch.edges and not batch.primary_keys)
    operation, payload = payload_for(batch, scope)
    endpoint = settings.DATA_ENGINE_INTERNAL_URL.rstrip("/") + "/internal/ontology/data/" + batch.kind + "/upsert"
    # Validate serializability before establishing the dispatch fence.
    body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
    require(len(body) <= 4_000_000 and scope.expires > time.time())
    await claim(batch, scope)
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False) as client:
            response = await client.post(endpoint, content=body, headers={
                "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": token})
        receipt = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "原生写入结果未知，请先核对回执") from None
    require(response.status_code == 200 and isinstance(receipt, dict) and
            set(receipt) == {"adapterType", "operation", "requested", "affected"} and receipt.get("operation") == operation and
            isinstance(receipt.get("adapterType"), str) and receipt["adapterType"].strip() and
            all(type(receipt.get(k)) is int and receipt[k] == len(batch.rows) for k in ("requested", "affected")),
            "原生回执不完整，请先核对落库结果", 502)
    return {"operation": operation, "requested": len(batch.rows), "affected": len(batch.rows)}
