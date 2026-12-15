"""本体发布候选治理 API。"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.config import settings
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, ConflictException, ForbiddenException, NotFoundException
from app.log_config import get_logger
from app.models import (
    OntologyChangeSet,
    OntologyModel,
    OntologyReleaseCandidate,
    OntologyReleaseValidationFinding,
    OntologyReleaseValidationSnapshot,
    OntologyReleaseWaiverDecision,
    OntologyReleaseWaiverItem,
    OntologyRevision,
    OntologyVersion,
    AuditLog,
    DataSource,
    SchemaSnapshot,
    TableSchema,
    User,
)
from app.schemas_base import BaseResponse
from app.schemas.field_mapping import mapping_definition_is_inactive
from app.time_utils import utc_datetime_iso, utc_now
from services.ontology_release_candidate_service import (
    ReleaseValidationConflict,
    build_candidate_alignment,
    build_candidate_payload,
    build_working_copy_diff_summary,
    can_cancel_release_candidate,
    candidate_hash,
    ensure_candidate_quality_resolved,
    ensure_candidate_validation_binding,
    ensure_waiver_covers_blocking_findings,
    find_invalid_waiver_findings,
    release_finding_blocks_version_publish,
    release_finding_is_waivable,
    ensure_publishable_candidate,
    mark_published_candidates_superseded,
)
from services.ontology_repository import OntologyRepository
from services.ontology_revision_service import build_semantic_snapshot, content_hash
from services.ontology_revision_service import ensure_revision_for_snapshot
from services.ontology_snapshot_service import OntologySnapshotService
from services.ontology_version_service import build_structure_change_intents, build_version_diff
from services.ontology_version_service import OntologyVersionService, build_release_manifest
from services.release_validation_job import submit_release_validation
from services.quality_governance_chain import record_release_candidate_collection_findings
from services.release_validation_service import (
    ReleaseValidationService,
    build_schema_context_fingerprint,
    build_table_schema_fingerprint,
    serialize_validation_finding,
    serialize_validation_snapshot,
)
from app.services.ontology_mapping.publishing import collect_release_bundle

from ._common import _get_ontology_or_404, verify_project_access

router = APIRouter()

logger = get_logger(__name__)


class ValidationBindingRequest(BaseModel):
    validation_snapshot_id: int | None = Field(default=None, gt=0)
    validation_snapshot_hash: str | None = None
    waiver_decision_id: int | None = Field(default=None, gt=0)
    comment: str | None = None


class PublishWorkingCopyRequest(BaseModel):
    version: str = Field(min_length=1, max_length=50)
    description: str = Field(min_length=1, max_length=500)
    request_id: UUID


class WaiverCreateRequest(BaseModel):
    validation_snapshot_id: int = Field(gt=0)
    validation_snapshot_hash: str
    finding_ids: list[int] = Field(min_length=1)
    reason: str = Field(default="", max_length=1000)


class WaiverRevokeRequest(BaseModel):
    reason: str = Field(default="", max_length=1000, description="撤销豁免的说明")


def _project_scope(request: Request) -> tuple[str, int]:
    try:
        return "project", int(request.query_params.get("project_id") or 0)
    except (TypeError, ValueError):
        return "project", 0


def _serialize(candidate: OntologyReleaseCandidate, *, alignment: dict[str, Any] | None = None) -> dict[str, Any]:
    display_status = {
        "pending_review": "approved",
        "rejected": "pending_confirmation",
    }.get(candidate.status, candidate.status)
    payload = {
        "id": candidate.id,
        "project_id": candidate.project_id,
        "ontology_id": candidate.ontology_id,
        "candidate_no": candidate.candidate_no,
        "identity_generation": (getattr(candidate, "publication_plan", None) or {}).get("identity_rebuild_namespace"),
        "version": candidate.version,
        "description": candidate.description or "",
        "status": display_status,
        "risk_level": candidate.risk_level,
        "semantic_revision_id": candidate.semantic_revision_id,
        "mapping_bundle_id": candidate.mapping_bundle_id,
        "mapping_rule_version_ids": candidate.mapping_rule_version_ids or [],
        "source_schema_refs": candidate.source_schema_refs or [],
        "quality_summary": candidate.quality_summary or {},
        "risk_summary": candidate.risk_summary or {},
        "release_content_hash": candidate.release_content_hash,
        "active_validation_snapshot_id": candidate.active_validation_snapshot_id,
        "validation_status": candidate.validation_status,
        "release_quality_status": candidate.release_quality_status,
        "waiver_decision_id": candidate.waiver_decision_id,
        "candidate_hash": candidate.candidate_hash,
        "confirmation": {"by": candidate.confirmed_by, "at": candidate.confirmed_at, "comment": candidate.confirmation_comment},
        "published": {"by": candidate.published_by, "at": candidate.published_at, "ontology_version_id": candidate.ontology_version_id},
        "created_at": candidate.created_at,
        "updated_at": candidate.updated_at,
    }
    if alignment is not None:
        payload["working_copy_alignment"] = alignment
    return payload


def serialize_release_waiver(
    decision: OntologyReleaseWaiverDecision,
    items: list[OntologyReleaseWaiverItem] | None = None,
    findings: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Expose the immutable application and the exact Finding evidence it covers."""

    finding_map = findings if isinstance(findings, dict) else {}
    item_payload = []
    for item in items or []:
        finding_id = int(item.finding_id)
        item_payload.append({
            "id": getattr(item, "id", None),
            "finding_id": finding_id,
            "finding_hash": item.finding_hash,
            "accepted_risk": item.accepted_risk,
            "finding": finding_map.get(finding_id),
        })
    return {
        "id": decision.id,
        "project_id": decision.project_id,
        "ontology_id": decision.ontology_id,
        "candidate_id": decision.candidate_id,
        "validation_snapshot_id": decision.validation_snapshot_id,
        "status": decision.status,
        "reason": decision.reason,
        "business_impact": decision.business_impact,
        "accepted_risk": decision.accepted_risk,
        "follow_up_owner": decision.follow_up_owner,
        "due_at": decision.due_at,
        "requested_by": decision.requested_by,
        "requested_at": decision.requested_at,
        "decision_hash": decision.decision_hash,
        "finding_ids": [item["finding_id"] for item in item_payload],
        "items": item_payload,
    }


async def _current_working_copy_facts(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> tuple[dict[str, Any], str, list[int]]:
    repository = OntologyRepository(db)
    snapshot = await OntologySnapshotService(repository).export_snapshot(
        project_id=project_id,
        ontology_id=ontology_id,
        prepare_legacy=False,
    )
    mappings = await repository.list_field_mappings(
        project_id=project_id,
        ontology_id=ontology_id,
        prepare_legacy=False,
    )
    rule_ids = sorted({
        int(item.get("rule_version_id"))
        for item in mappings.get("mapping_definitions") or []
        if item.get("rule_version_id") is not None and not mapping_definition_is_inactive(item)
    })
    return snapshot, content_hash(snapshot), rule_ids


async def _current_source_schema_context_fingerprint(
    db: AsyncSession,
    *,
    project_id: int,
) -> str:
    """当前项目所有来源表的 schema 指纹。

    覆盖「当前全部表」，与发布版本 source_schema_refs 的指纹比较时能检测到
    上游新增表/新增字段（版本历史 `_current_source_schema_fingerprint` 只遍历
    发布版本已记录的表，检测不到「新增表」；草稿状态需要更完整的口径）。
    """
    rows = await db.execute(
        select(TableSchema)
        .join(DataSource, DataSource.id == TableSchema.data_source_id)
        .where(DataSource.project_id == int(project_id))
    )
    schemas = list(rows.scalars().all())
    # 指纹口径必须与发布侧一致（publishing.collect_release_bundle）：发布用的是
    # per-datasource 的 accepted SchemaSnapshot.fingerprint；这里若用
    # build_table_schema_fingerprint(TableSchema.columns)，同一份 schema 也会算出不同的值，
    # 于是发布完成后 lifecycle 永远报「来源结构有变化」（真机 630 的假阳性）。
    snapshot_by_datasource: dict[int, str] = {}
    datasource_ids = sorted({int(item.data_source_id) for item in schemas if item.data_source_id})
    if datasource_ids:
        snapshot_rows = await db.execute(
            select(SchemaSnapshot)
            .where(
                SchemaSnapshot.data_source_id.in_(datasource_ids),
                SchemaSnapshot.status == "accepted",
            )
            .order_by(SchemaSnapshot.id.desc())
        )
        for item in snapshot_rows.scalars().all():
            fingerprint = str(getattr(item, "fingerprint", "") or "").strip()
            if fingerprint:
                snapshot_by_datasource.setdefault(int(item.data_source_id), fingerprint)
    refs = []
    for schema in schemas:
        refs.append({
            "datasource_id": schema.data_source_id,
            "table_name": schema.table_name,
            "schema_fingerprint": (
                snapshot_by_datasource.get(int(schema.data_source_id))
                or build_table_schema_fingerprint(schema.columns)
            ),
        })
    return build_schema_context_fingerprint(refs)


async def _get_candidate(db: AsyncSession, project_id: int, candidate_id: int, *, lock=False, wait_for_lock=False) -> OntologyReleaseCandidate:
    statement = select(OntologyReleaseCandidate).where(
        OntologyReleaseCandidate.id == candidate_id,
        OntologyReleaseCandidate.project_id == project_id,
    )
    if lock:
        statement = statement.with_for_update(nowait=not wait_for_lock).execution_options(populate_existing=True)
    try:
        candidate = await db.scalar(statement)
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) != '55P03':
            raise
        raise ConflictException({"code": "release_candidate_busy", "message": "该版本正在检查或处理中，请完成后再操作。"}) from exc
    if candidate is None:
        raise NotFoundException("OntologyReleaseCandidate", candidate_id)
    return candidate


def _require_completed_validation(candidate: OntologyReleaseCandidate) -> None:
    if candidate.validation_status != "completed" or not candidate.active_validation_snapshot_id:
        raise ConflictException({
            "code": "release_validation_required",
            "message": "该待提交版本还没有完成的检查结果，请先完成发布检查。",
            "required_action": "refresh_validation",
        })


async def _get_active_validation_snapshot(
    db: AsyncSession,
    *,
    candidate: OntologyReleaseCandidate,
) -> OntologyReleaseValidationSnapshot:
    snapshot_id = int(candidate.active_validation_snapshot_id or 0)
    if snapshot_id <= 0:
        raise ConflictException({
            "code": "release_validation_required",
            "message": "候选尚未生成可用的发布校验快照。",
            "required_action": "refresh_validation",
        })
    snapshot = await db.scalar(
        select(OntologyReleaseValidationSnapshot).where(
            OntologyReleaseValidationSnapshot.id == snapshot_id,
            OntologyReleaseValidationSnapshot.project_id == candidate.project_id,
            OntologyReleaseValidationSnapshot.ontology_id == candidate.ontology_id,
            OntologyReleaseValidationSnapshot.candidate_id == candidate.id,
        )
    )
    if snapshot is None:
        raise ConflictException({
            "code": "release_validation_required",
            "message": "候选活动校验快照不存在。",
            "required_action": "refresh_validation",
        })
    from services.release_validation_service import validation_uses_current_evidence
    if candidate.status != 'published' and not validation_uses_current_evidence(snapshot):
        raise ConflictException({'code': 'release_validation_required', 'required_action': 'refresh_validation',
                                 'message': '候选使用旧版证据口径，请重新执行发布检查。'})
    return snapshot


async def _snapshot_findings(
    db: AsyncSession,
    *,
    snapshot_id: int,
) -> list[OntologyReleaseValidationFinding]:
    result = await db.execute(
        select(OntologyReleaseValidationFinding)
        .where(OntologyReleaseValidationFinding.snapshot_id == int(snapshot_id))
        .order_by(OntologyReleaseValidationFinding.id.asc())
    )
    return list(result.scalars().all())


def _binding_from_request(
    binding: ValidationBindingRequest | None,
    *,
    comment: str | None = None,
) -> tuple[int | None, str | None, str | None]:
    if binding is None:
        return None, None, comment
    return (
        binding.validation_snapshot_id,
        binding.validation_snapshot_hash,
        binding.comment or comment,
    )


async def _ensure_current_validation_binding(
    db: AsyncSession,
    *,
    project_id: int,
    candidate: Any,
    snapshot: Any,
    validation_snapshot_id: int | None,
    validation_snapshot_hash: str | None,
) -> None:
    from services.ontology_modeling_scope import OntologyModelingScopeService

    scope_service = OntologyModelingScopeService(db)
    await scope_service.get_state(int(project_id), for_update=True)
    current_scope = await scope_service.resolve_project(int(project_id))
    ensure_candidate_validation_binding(
        candidate,
        snapshot,
        validation_snapshot_id=validation_snapshot_id,
        validation_snapshot_hash=validation_snapshot_hash,
        current_scope_hash=current_scope.scope_hash,
        current_scope_revision=current_scope.revision,
    )


def _record_release_audit(
    db: AsyncSession,
    *,
    action: str,
    user_id: int | None,
    resource_type: str,
    resource_id: int | None,
    project_id: int,
    ontology_id: int,
    candidate_id: int | None = None,
    snapshot_id: int | None = None,
    version_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(AuditLog(
        user_id=user_id,
        action=action,
        module="ontology_release",
        resource_type=resource_type,
        resource_id=resource_id,
        new_value={
            "project_id": project_id,
            "ontology_id": ontology_id,
            "candidate_id": candidate_id,
            "snapshot_id": snapshot_id,
            "version_id": version_id,
            **(details or {}),
        },
    ))


@router.get("/{ontology_id}/release-candidates")
async def list_release_candidates(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    result = await db.execute(
        select(OntologyReleaseCandidate)
        .where(OntologyReleaseCandidate.project_id == project_id, OntologyReleaseCandidate.ontology_id == ontology_id)
        .order_by(OntologyReleaseCandidate.created_at.desc(), OntologyReleaseCandidate.id.desc())
    )
    candidates = list(result.scalars().all())
    projected_quality = await ReleaseValidationService(db).project_pending_publish_quality(
        item.active_validation_snapshot_id
        for item in candidates
        if item.status == "pending_confirmation" and item.validation_status == "completed"
        and item.active_validation_snapshot_id and item.release_quality_status in {"blocked", "waiver_required"}
    )
    _, semantic_hash, rule_ids = await _current_working_copy_facts(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
    )
    return BaseResponse.ok("本体发布候选已查询", [
        {
            **_serialize(item, alignment=build_candidate_alignment(
                item,
                current_semantic_hash=semantic_hash,
                current_mapping_rule_version_ids=rule_ids,
            )),
            **({"release_quality_status": projected_quality[item.active_validation_snapshot_id]}
               if item.active_validation_snapshot_id in projected_quality else {}),
        }
        for item in candidates
    ])


@router.get("/{ontology_id}/next-release-version")
async def get_next_release_version(project_id: int, ontology_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    version = await OntologyVersionService(db).suggest_next_version(project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok("已计算下一版本号", {"version": version})


@router.get("/{ontology_id}/lifecycle-summary")
async def get_lifecycle_summary(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    snapshot, semantic_hash, rule_ids = await _current_working_copy_facts(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
    )
    candidate_result = await db.execute(
        select(OntologyReleaseCandidate)
        .where(
            OntologyReleaseCandidate.project_id == project_id,
            OntologyReleaseCandidate.ontology_id == ontology_id,
        )
        .order_by(OntologyReleaseCandidate.created_at.desc(), OntologyReleaseCandidate.id.desc())
    )
    candidates = list(candidate_result.scalars().all())
    latest_candidate = candidates[0] if candidates else None
    # 2026-11-06（用户拍板）：待提交版本只认「当前草稿仍能发布」的候选。
    # 候选创建后草稿又变了 ⇒ 该候选已过期，不能再把它当作 primary_state=pending 的
    # 待提交版本（否则页面一边说“待确认 v1.2”，一边发布检查已变、无法发布）。
    actionable_statuses = {"pending_confirmation", "pending_review", "rejected", "approved"}
    actionable_candidate = None
    actionable_alignment = None
    for candidate in candidates:
        if candidate.status not in actionable_statuses:
            continue
        alignment = build_candidate_alignment(
            candidate,
            current_semantic_hash=semantic_hash,
            current_mapping_rule_version_ids=rule_ids,
        )
        if alignment.get("matches_working_copy"):
            actionable_candidate = candidate
            actionable_alignment = alignment
            break
    latest_published_candidate = next((item for item in candidates if item.status == "published"), None)
    version_service = OntologyVersionService(db)
    latest_version = await version_service.get_latest_published_release(
        ontology_id=ontology_id,
    )
    latest_checkpoint = await version_service.get_latest_checkpoint(ontology_id=ontology_id)
    recent_change_sets = list((await db.execute(
        select(OntologyChangeSet)
        .where(
            OntologyChangeSet.project_id == project_id,
            OntologyChangeSet.ontology_id == ontology_id,
        )
        .order_by(OntologyChangeSet.created_at.desc(), OntologyChangeSet.id.desc())
        .limit(20)
    )).scalars().all())
    latest_alignment = build_candidate_alignment(
        latest_candidate,
        current_semantic_hash=semantic_hash,
        current_mapping_rule_version_ids=rule_ids,
    ) if latest_candidate else None
    published_diff = build_version_diff(
        build_semantic_snapshot(snapshot),
        latest_version.model_snapshot or {},
    ) if latest_version else None
    published_manifest = latest_version.release_manifest if latest_version and isinstance(latest_version.release_manifest, dict) else {}
    published_rule_ids: set[int] = set()
    for item in (
        published_manifest.get("mapping_rule_versions")
        or published_manifest.get("mapping_rule_version_ids")
        or []
    ):
        raw_id = (
            item.get("id") or item.get("version_id") or item.get("rule_version_id")
            if isinstance(item, dict)
            else item
        )
        try:
            parsed_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if parsed_id > 0:
            published_rule_ids.add(parsed_id)
    published_rule_ids = sorted(published_rule_ids)
    # 属性增删/类型变更也要计入「未发布结构变更」：与治理待办共用 build_structure_change_intents
    published_intents = (
        build_structure_change_intents(snapshot, latest_version.model_snapshot or {})
        if latest_version else {}
    )
    published_diff_summary = build_working_copy_diff_summary(published_diff, intents=published_intents)
    mapping_changed_since_published = bool(latest_version and published_rule_ids != rule_ids)
    # 上游来源 Schema（表/字段）变化：当前全部表指纹 vs 发布版本 source_schema_refs 指纹。
    # 语义快照（classes/relationships）不含 source，单靠 build_version_diff 检测不到
    # 「上游新增表/字段」；这里与版本历史的 source_schema 新鲜度口径对齐。
    source_schema_changed = False
    if latest_version:
        bound_schema_fp = build_schema_context_fingerprint(
            published_manifest.get("source_schema_refs") or []
        )
        if bound_schema_fp:
            current_schema_fp = await _current_source_schema_context_fingerprint(
                db,
                project_id=project_id,
            )
            source_schema_changed = bool(current_schema_fp and current_schema_fp != bound_schema_fp)
    # 回退标识：回退只改工作稿、不改已固化版本，所以「最新已固化版本」不会变——若不单独暴露，
    # 用户会以为回退没生效（左侧栏版本号仍停在旧版本、版本列表也没有任何痕迹）。
    # 仅当最近一次回退比最近一次已固化发布更新（尚未被后续发布覆盖）时才回报，避免陈旧标识。
    latest_rollback = None
    if latest_checkpoint is not None and (
        latest_version is None
        or latest_checkpoint.published_at is None
        or latest_version.published_at is None
        or latest_checkpoint.published_at >= latest_version.published_at
    ):
        rollback_details = (
            latest_checkpoint.change_details
            if isinstance(latest_checkpoint.change_details, dict)
            else {}
        )
        rollback_manifest = (
            latest_checkpoint.release_manifest
            if isinstance(latest_checkpoint.release_manifest, dict)
            else {}
        )
        rollback_source_manifest = rollback_manifest.get("rollback_source_manifest") or {}
        rollback_diff_summary = build_working_copy_diff_summary(
            build_version_diff(build_semantic_snapshot(snapshot), latest_checkpoint.model_snapshot or {})
        )
        latest_rollback = {
            "checkpoint_id": latest_checkpoint.id,
            "checkpoint_version": latest_checkpoint.version,
            "source_version": (
                rollback_details.get("rollback_source_version")
                or rollback_manifest.get("rollback_source_version")
                or rollback_source_manifest.get("version")
            ),
            "source_version_id": (
                rollback_details.get("rollback_source_version_id")
                or rollback_manifest.get("rollback_source_version_id")
            ),
            "rolled_back_at": utc_datetime_iso(latest_checkpoint.published_at),
            "matches_working_copy": rollback_diff_summary["total_change_count"] == 0,
        }
    status_counts: dict[str, int] = {}
    for candidate in candidates:
        status_counts[candidate.status] = status_counts.get(candidate.status, 0) + 1
    if actionable_candidate is not None:
        primary_state = {
            "pending_review": "approved",
            "rejected": "pending_confirmation",
        }.get(actionable_candidate.status, actionable_candidate.status)
        primary_version = actionable_candidate.version
    else:
        primary_state = "working_copy"
        primary_version = None
    working_copy_changed = not latest_version or bool(
        published_diff_summary["total_change_count"] or mapping_changed_since_published
    )
    return BaseResponse.ok("本体生命周期摘要已查询", {
        "ontology_id": ontology.id,
        "working_copy": {
            "semantic_hash": semantic_hash,
            "mapping_rule_version_ids": rule_ids,
            "class_count": len(snapshot.get("classes") or []),
            "relationship_count": len(snapshot.get("relationships") or []),
            "changed_since_published": working_copy_changed,
            "mapping_changed_since_published": mapping_changed_since_published,
            "source_schema_changed": source_schema_changed,
            "diff_from_published": published_diff_summary,
        },
        "primary_state": primary_state,
        "primary_version": primary_version,
        # 版本号规则在后端（唯一事实源）：前端直接用这个值做「创建待提交版本」的默认值，
        # 不要再在页面里自己算一套。调用创建接口时也可以省略 version，由服务端再算一次。
        "suggested_next_version": await OntologyVersionService(db).suggest_next_version(
            project_id=project_id,
            ontology_id=ontology.id,
        ),
        "latest_candidate": _serialize(latest_candidate, alignment=latest_alignment) if latest_candidate else None,
        "latest_published_version": {
            "id": latest_version.id,
            "version": latest_version.version,
            "published_at": utc_datetime_iso(latest_version.published_at),
        } if latest_version else None,
        # 回退标识（未发生回退 / 已被后续发布覆盖时为 None）：前端据此告诉用户
        # 「当前草稿是由哪个已固化版本在何时回退生成的」。
        "latest_rollback": latest_rollback,
        "candidate_status_counts": status_counts,
        "recent_change_sets": [
            {
                "id": item.id,
                "change_type": item.change_type,
                "summary": item.summary or "",
                "change_payload": item.change_payload or {},
                "evidence_refs": item.evidence_refs or [],
                "conversation_id": item.conversation_id,
                "agent_run_id": item.agent_run_id,
                "created_by": item.created_by,
                "created_at": item.created_at,
            }
            for item in recent_change_sets
        ],
    })


@router.get("/{ontology_id}/rollback-records")
async def list_rollback_records(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """回退记录（release_kind=checkpoint）——只返回展示所需元数据。

    为什么不复用 `/{ontology_id}/versions?include_checkpoints=true`：那条接口会把每个版本的
    `model_snapshot` 全量带出（本项目实测单次 40MB+，含 checkpoint 翻倍到 80MB、接近前端 30s 超时），
    而回退记录只需要「恢复了哪个版本、什么时候」。这里刻意不带快照。
    """
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    records = await OntologyVersionService(db).list_checkpoints(ontology_id=ontology_id)
    items = []
    for record in records:
        details = record.change_details if isinstance(record.change_details, dict) else {}
        manifest = record.release_manifest if isinstance(record.release_manifest, dict) else {}
        source_manifest = manifest.get("rollback_source_manifest") or {}
        items.append({
            "id": record.id,
            "version": record.version,
            "release_kind": "checkpoint",
            "status": "rollback",
            "summary": record.change_summary or "",
            "source_version": (
                details.get("rollback_source_version")
                or manifest.get("rollback_source_version")
                or source_manifest.get("version")
            ),
            "source_version_id": (
                details.get("rollback_source_version_id")
                or manifest.get("rollback_source_version_id")
            ),
            "rolled_back_at": utc_datetime_iso(record.published_at),
        })
    return BaseResponse.ok("本体回退记录已查询", items)


@router.post(
    "/{ontology_id}/release-candidates",
    status_code=202,
    dependencies=[Depends(require_permission("ontology.model.edit", scope_getter=_project_scope))],
)
async def create_release_candidate(
    project_id: int,
    ontology_id: int,
    version: str | None = None,
    description: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    candidate, created = await _freeze_working_copy(db, project_id, ontology_id, version, description, current_user)
    if not created:
        return BaseResponse.ok("相同内容的发布候选已存在", _serialize(candidate))
    await db.commit()
    job = submit_release_validation(candidate_id=candidate.id, project_id=project_id,
                                    actor_id=current_user.id, release_content_hash=candidate.release_content_hash)
    return BaseResponse.accepted("发布候选已冻结，校验任务已提交",
                                 {**_serialize(candidate), "validation_job_id": job["validation_job_id"], "validation_job": job})


async def _freeze_working_copy(db, project_id, ontology_id, version, description, current_user):
    # Serialize version allocation and content deduplication across API and agent entry points.
    await db.execute(select(func.pg_advisory_xact_lock(70127, int(ontology_id))))
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    version = str(version or "").strip()
    if not version:
        # 版本号规则的唯一事实源在后端：调用方（页面 / Harness 工具）可以省略，由服务端按
        # 「已固化版本 + 待提交候选 + 当前模型版本」算出下一个，避免两处各算一套而漂移。
        version = await OntologyVersionService(db).suggest_next_version(
            project_id=project_id,
            ontology_id=ontology.id,
        )
    # Migrate a JSON-only legacy model before freezing its structured facts.
    if ontology.model_json:
        await OntologyRepository(db).ensure_structured_ready(project_id=project_id, ontology_id=ontology.id)
    # 确定性收尾（2026-11-06 真机项目 56）：对象身份表达式的类名前缀是 entity_key 的
    # 派生副本；历史/导入数据可能残留旧别名（`{namespace}_News` vs `company_news`），
    # M3 同步会按当前类名推 nickname 并拒绝 RID。创建候选前先按当前 entity_key 对齐，
    # 让候选快照拿到修复后的身份（存量项目无需手工改 31 条）。
    try:
        from services.ontology_identity_alignment import (
            align_entity_identity_class_tokens,
        )

        identity_alignment = await align_entity_identity_class_tokens(
            db,
            project_id=project_id,
            ontology_id=ontology.id,
        )
        if identity_alignment.get("aligned_count"):
            logger.info(
                "创建发布候选前已对齐对象身份表达式类名：project=%s ontology=%s 条数=%s",
                project_id,
                ontology.id,
                identity_alignment["aligned_count"],
            )
    except Exception as exc:  # noqa: BLE001 - 收尾失败不阻断“创建候选”，如实记日志
        logger.warning(
            "创建发布候选前的身份表达式类名对齐失败（继续创建候选）：project=%s ontology=%s error=%s",
            project_id,
            ontology.id,
            exc,
        )
    # 确定性收尾（2026-10-15 用户拍板「按你的建议全部整改」）：把关系端点的 ID 表达式对齐到
    # 两端对象的**当前**身份规则。上游任何路径（AI 建模改身份 / 造数导入后来源重算 / 手工编辑）
    # 漏了回填，都在这里兜住 —— 否则发布检查会以 `relationship_endpoint_identity_mismatch`
    # 阻断发布，而用户对着"编辑关系"根本不知道该怎么改（这是机械可修的，不需要业务判断）。
    try:
        from services.relationship_identity_alignment import (
            align_relationship_identity_expressions,
        )

        await align_relationship_identity_expressions(
            db,
            project_id=project_id,
            ontology_id=ontology.id,
        )
    except Exception as exc:  # noqa: BLE001 - 收尾失败不阻断"创建候选"，如实记日志
        logger.warning(
            "创建发布候选前的身份表达式对齐失败（继续创建候选）：project=%s ontology=%s error=%s",
            project_id,
            ontology.id,
            exc,
        )
    working_snapshot = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
        project_id=project_id, ontology_id=ontology.id, prepare_legacy=False)
    revision = await ensure_revision_for_snapshot(
        db,
        project_id=project_id,
        ontology_id=ontology.id,
        snapshot=working_snapshot,
        created_by=current_user.id,
    )
    bundle = await collect_release_bundle(
        db,
        project_id=project_id,
        ontology_id=ontology.id,
        semantic_revision_id=int(revision.id),
        source_scans=[],
        ontology_snapshot=revision.snapshot or working_snapshot,
        compile_missing_simple_rules=False,
    )
    from services.identity_rekey import identity_release_binding, transition_baseline
    previous_release = await transition_baseline(db, ontology.id)
    if previous_release is not None:
        jobs, identity_issues, rebuild_namespace = await identity_release_binding(db, project_id, ontology.id, previous_release, revision.id, revision.snapshot)
        if rebuild_namespace:
            bundle["identity_rebuild_namespace"] = rebuild_namespace
        if jobs:
            bundle["identity_alias_jobs"] = jobs
        if identity_issues:
            bundle["identity_transition"] = {
                "baseline_version_id": previous_release.id, "baseline_version": previous_release.version,
                "entities": sorted(issue["target"] for issue in identity_issues),
            }
            bundle.setdefault("issues", []).extend({
                **issue, "severity": "warning", "blocks_version_publish": False, "blocks_data_sync": False,
                "recommendation": "同步此版本前，请确认历史 ID 的处理方式。",
            } for issue in identity_issues)
    if bundle.get("mapping_bundle_id") in (None, ""):
        raise ConflictException({
            "code": "release_bundle_incomplete",
            "message": "组合版本无法创建：不可变映射包未生成。",
            "issues": bundle.get("issues") or [],
            "required_action": "refresh_release_bundle",
        })
    plan = bundle
    payload = build_candidate_payload(publication_plan=plan, version=version, description=description, hash_payload=False)
    payload["release_content_hash"] = bundle.get("release_content_hash")
    collection_issues = [item for item in (bundle.get("issues") or []) if isinstance(item, dict)]
    payload["risk_level"] = "high" if collection_issues else payload.get("risk_level", "low")
    # 候选组合校验问题同步进 quality_policy：数据同步预检将基于同一份冻结问题清单，
    # 与本体待办/数据质量里提前暴露的问题口径一致，避免只在最后一步才发现。
    # 只投影发布计划校验认可的安全字段，避免把原始问题里的自由文本值带入
    # 发布计划（如 "skip"/"ignore" 等失败策略字面量会被计划校验拒绝）。
    _QUALITY_ISSUE_FIELDS = (
        "code",
        "severity",
        "message",
        "reason",
        "recommendation",
        "next_action",
        "target_type",
        "target_object",
        "target_field",
        # 作用域事实必须投影过去：忽略处置按它推 token（`blocker_tokens`），
        # 丢掉 target/targets/scope_* 会让"待办已忽略"在候选校验快照里失效（2026-09-21）。
        "target",
        "targets",
        "mapping_targets",
        "scope_source_fields",
        "scope_entity_keys",
        "scope_relationship_keys",
        "scope_mapping_ids",
        # ④⑦ 之后新增的作用域载体也必须投影：漏掉它们会让"忽略后同步仍拦"在
        # **发布之后**复发（真机：候选冻结时 `source_field_coverage_incomplete` 的
        # `scope_source_tables` 与字段级作用域被剥掉，data-sync 收到的 blocker 只剩
        # target/reason → `blocker_tokens` 推不出 token → 豁免失效，2026-09-21 ⑭）。
        "scope_source_tables",
        "scope_datasource_ids",
        "attribute_targets",
        "relationships",
        "table_name",
        "field_name",
        "source_field",
        "relationship_key",
        "relation_name",
        "edge_name",
        "mapping_definition_id",
        "datasource_id",
        "allowed_publish_policies",
        "blocks_version_publish",
        "blocks_data_sync",
        "waivable",
    )

    def _project_quality_issue(item: dict) -> dict:
        projected = {
            key: item[key]
            for key in _QUALITY_ISSUE_FIELDS
            if item.get(key) not in (None, "", [], {})
        }
        target_ref = item.get("target_ref")
        if isinstance(target_ref, dict) and target_ref:
            projected["target_ref"] = {
                key: target_ref[key]
                for key in _QUALITY_ISSUE_FIELDS
                if target_ref.get(key) not in (None, "", [], {})
            }
        return projected

    blocking_issues = [
        _project_quality_issue(item) for item in collection_issues
        if str(item.get("severity") or "").strip().lower() in {"error", "fatal", "high"}
    ]
    warning_issues = [
        _project_quality_issue(item) for item in collection_issues
        if str(item.get("severity") or "").strip().lower() not in {"error", "fatal", "high"}
    ]
    payload["quality_policy"] = {
        **(payload.get("quality_policy") or {}),
        "blocking_issues": blocking_issues,
        "warnings": warning_issues,
        "release_readiness": "blocked" if blocking_issues else "ready",
    }
    payload["quality_summary"] = {
        **(payload.get("quality_summary") or {}),
        "collection_issue_count": len(collection_issues),
    }
    payload["risk_summary"] = {
        **(payload.get("risk_summary") or {}),
        "collection_issues": collection_issues,
    }
    payload["candidate_hash"] = candidate_hash({
        key: value for key, value in payload.items() if key != "candidate_hash"
    })
    while True:
        existing = await db.scalar(select(OntologyReleaseCandidate).where(
            OntologyReleaseCandidate.ontology_id == ontology.id,
            OntologyReleaseCandidate.candidate_hash == payload["candidate_hash"],
        ))
        if existing is None:
            break
        if existing.published_at or existing.status not in {"cancelled", "superseded"}:
            return existing, False
        # A withdrawn attempt stays immutable. Identical retries reuse the next live attempt.
        payload["candidate_hash"] = candidate_hash({"content": payload["candidate_hash"], "withdrawn": existing.id})
    if await db.scalar(select(OntologyVersion.id).where(
        OntologyVersion.ontology_id == ontology.id, OntologyVersion.version == version,
    ).limit(1)):
        raise ConflictException({"code": "release_version_exists", "message": f"版本号 {version} 已存在。"})
    pending = await db.scalar(select(OntologyReleaseCandidate.id).where(
        OntologyReleaseCandidate.ontology_id == ontology.id, OntologyReleaseCandidate.version == version,
        OntologyReleaseCandidate.status.in_(("validating", "pending_confirmation", "pending_review", "approved")),
    ).limit(1))
    if pending:
        raise ConflictException({"code": "release_version_reserved", "existing_candidate_id": pending,
                                 "message": f"待提交版本 {version} 已存在。可发布该候选或换用下一个版本号。"})
    latest_no = await db.scalar(
        select(func.max(OntologyReleaseCandidate.candidate_no)).where(OntologyReleaseCandidate.ontology_id == ontology.id)
    )
    candidate = OntologyReleaseCandidate(
        project_id=project_id,
        ontology_id=ontology.id,
        candidate_no=int(latest_no or 0) + 1,
        version=version,
        description=description or "",
        status="validating",
        risk_level=payload["risk_level"],
        semantic_revision_id=payload["semantic_revision_id"],
        mapping_bundle_id=payload["mapping_bundle_id"],
        mapping_rule_version_ids=payload["mapping_rule_version_ids"],
        source_schema_refs=bundle.get("source_schema_refs") or bundle.get("source_scans") or [],
        model_snapshot=revision.snapshot or {},
        mapping_snapshot=payload["mapping_snapshot"],
        publication_plan=plan,
        quality_policy=payload["quality_policy"],
        quality_summary=payload["quality_summary"],
        risk_summary=payload["risk_summary"],
        release_content_hash=payload["release_content_hash"],
        validation_status="running",
        release_quality_status="blocked",
        candidate_hash=payload["candidate_hash"],
        created_by=current_user.id,
    )
    db.add(candidate)
    await db.flush()
    # 候选组合校验已算出的问题前置落库（本体待办/数据质量可见），
    # 用户无需等到同步预检才发现这些问题。
    await record_release_candidate_collection_findings(
        db,
        project_id=project_id,
        ontology_id=ontology.id,
        issues=collection_issues,
    )
    _record_release_audit(
        db,
        action="release_candidate_created",
        user_id=current_user.id,
        resource_type="ontology_release_candidate",
        resource_id=candidate.id,
        project_id=project_id,
        ontology_id=ontology.id,
        candidate_id=candidate.id,
    )
    return candidate, True


@router.post("/release-candidates/{candidate_id}/confirm", dependencies=[Depends(require_permission("ontology.version.confirm", scope_getter=_project_scope))])
async def confirm_release_candidate(
    project_id: int,
    candidate_id: int,
    comment: str | None = None,
    binding: ValidationBindingRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get_candidate(db, project_id, candidate_id, lock=True)
    _require_completed_validation(candidate)
    snapshot = await _get_active_validation_snapshot(db, candidate=candidate)
    await _confirm_frozen_release(db, candidate, snapshot, binding, current_user, comment=comment)
    await db.commit()
    return BaseResponse.ok("版本候选已确认，可直接发布", _serialize(candidate))


async def frozen_release_blockers(db, candidate, snapshot, findings, waiver_id):
    """Use the same finding classification and exact waiver coverage for UI, confirmation and Harness."""
    relevant = [item for item in findings if release_finding_blocks_version_publish(item)]
    waivable = [item for item in relevant if release_finding_is_waivable(item)]
    def report(code, message, action, items):
        return {"code": code, "message": message, "required_action": action,
                "finding_ids": [item.id for item in items],
                "findings": [{"id": item.id, "check_key": item.check_key, "status": item.status,
                              "severity": item.severity, "waivable": bool(item.waivable), "title": item.principle_title,
                              "actual_result": item.actual_result, "recommendation": item.recommendation} for item in items]}

    blockers = []
    fatal = [item for item in relevant if item.severity == "fatal"]
    if fatal:
        blockers.append(report("release_fatal_blocked", "当前版本有必须修复的严重缺陷。", "fix_findings", fatal))
    must_fix = [item for item in relevant if item.severity != "fatal" and not release_finding_is_waivable(item)]
    if must_fix:
        blockers.append(report("release_non_waivable_blocked", "当前版本有不可豁免的问题，请修复后重新检查。",
                               "fix_findings", must_fix))
    if waivable:
        decision = await db.scalar(select(OntologyReleaseWaiverDecision).where(
            OntologyReleaseWaiverDecision.id == waiver_id, OntologyReleaseWaiverDecision.candidate_id == candidate.id,
            OntologyReleaseWaiverDecision.validation_snapshot_id == snapshot.id,
            OntologyReleaseWaiverDecision.status.in_(("recorded", "approved")),
        )) if waiver_id else None
        if decision is None:
            blockers.append(report("release_waiver_required", "请先记录对当前检查结果的风险豁免。",
                                   "record_waiver", waivable))
        else:
            items = list((await db.scalars(select(OntologyReleaseWaiverItem).where(
                OntologyReleaseWaiverItem.decision_id == decision.id))).all())
            try:
                ensure_waiver_covers_blocking_findings(waivable, items)
            except ReleaseValidationConflict as exc:
                blockers.append(exc.detail)
    return blockers


async def _confirm_frozen_release(db, candidate, snapshot, binding, current_user, *, comment=None):
    """Confirm the locked candidate against its active, frozen evidence."""
    project_id = candidate.project_id
    if candidate.status not in {"pending_confirmation", "pending_review", "rejected"}:
        raise ConflictException("当前候选不在待确认状态")
    snapshot_id, snapshot_hash, _requested_comment = _binding_from_request(binding, comment=comment)
    try:
        await _ensure_current_validation_binding(
            db,
            project_id=project_id,
            candidate=candidate,
            snapshot=snapshot,
            validation_snapshot_id=snapshot_id,
            validation_snapshot_hash=snapshot_hash,
        )
    except Exception as exc:
        if hasattr(exc, "detail"):
            raise ConflictException(exc.detail) from exc
        raise
    confirmation_comment = _requested_comment or "用户确认发布"
    findings = await _snapshot_findings(db, snapshot_id=int(snapshot.id))
    blockers = await frozen_release_blockers(db, candidate, snapshot, findings, binding.waiver_decision_id if binding else None)
    if blockers:
        raise ConflictException(blockers[0])
    if any(release_finding_blocks_version_publish(item) for item in findings):
        candidate.release_quality_status = "released_with_waiver"
        candidate.waiver_decision_id = binding.waiver_decision_id
    else:
        candidate.release_quality_status = "passed"
    candidate.status = "approved"
    candidate.confirmed_by = current_user.id
    candidate.confirmed_at = utc_now()
    candidate.confirmation_comment = confirmation_comment
    _record_release_audit(
        db,
        action="release_candidate_confirmed",
        user_id=current_user.id,
        resource_type="ontology_release_candidate",
        resource_id=candidate.id,
        project_id=project_id,
        ontology_id=candidate.ontology_id,
        candidate_id=candidate.id,
        snapshot_id=snapshot.id,
    )
    await db.flush()


PUBLISH_DRAFT_PERMISSIONS = ("ontology.model.edit", "ontology.version.confirm", "ontology.publish")
publish_draft_dependencies = [Depends(require_permission(code, scope_getter=_project_scope)) for code in PUBLISH_DRAFT_PERMISSIONS]


@router.post("/{ontology_id}/publish-current", dependencies=publish_draft_dependencies)
async def publish_working_copy(
    ontology_id: int, project_id: int, request: PublishWorkingCopyRequest,
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Freeze, validate and publish the selected draft in one transaction."""
    await verify_project_access(project_id, current_user, db)
    version, description = request.version.strip(), request.description.strip()
    if not version or not description:
        raise BadRequestException("请填写版本号和版本说明。")
    await db.execute(select(func.pg_advisory_xact_lock(70127, int(ontology_id))))
    receipt = await db.scalar(select(OntologyReleaseCandidate).join(
        AuditLog, AuditLog.resource_id == OntologyReleaseCandidate.id,
    ).where(
        AuditLog.action == "working_copy_publish_requested", AuditLog.user_id == current_user.id,
        AuditLog.new_value["request_id"].as_string() == str(request.request_id),
        OntologyReleaseCandidate.project_id == project_id, OntologyReleaseCandidate.ontology_id == ontology_id,
    ).limit(1))
    if receipt is not None:
        if receipt.version != version or receipt.description != description:
            raise ConflictException("同一个发布请求使用了不同的版本号或版本说明。")
        candidate = receipt
        created = False
    else:
        candidate, created = await _freeze_working_copy(db, project_id, ontology_id, version, description, current_user)
        _record_release_audit(db, action="working_copy_publish_requested", user_id=current_user.id,
                              resource_type="ontology_release_candidate", resource_id=candidate.id,
                              project_id=project_id, ontology_id=ontology_id, candidate_id=candidate.id,
                              details={"request_id": str(request.request_id)})
    if not created:
        candidate = await _get_candidate(db, project_id, candidate.id, lock=True, wait_for_lock=True)
    return await _publish_frozen_release(db, project_id, candidate, current_user)


@router.post("/release-candidates/{candidate_id}/confirm-and-publish", dependencies=[
    Depends(require_permission("ontology.version.confirm", scope_getter=_project_scope)),
    Depends(require_permission("ontology.publish", scope_getter=_project_scope)),
])
async def confirm_and_publish_release_candidate(
    project_id: int, candidate_id: int, binding: ValidationBindingRequest | None = None,
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    candidate = await _get_candidate(db, project_id, candidate_id, lock=True, wait_for_lock=True)
    return await _publish_frozen_release(db, project_id, candidate, current_user, binding)


async def _publish_frozen_release(db, project_id, candidate, current_user, binding=None, *, comment=None):
    if candidate.published_at and candidate.ontology_version_id:
        await db.commit()
        return BaseResponse.ok("本体版本已发布", _serialize(candidate))
    if candidate.status in {"cancelled", "superseded"}:
        raise ConflictException("该待提交版本已取消或过期。")
    if candidate.status == "validating":
        await ReleaseValidationService(db).validate_locked_candidate(candidate, actor_id=current_user.id)
    snapshot = await _get_active_validation_snapshot(db, candidate=candidate)
    binding = binding or ValidationBindingRequest(validation_snapshot_id=snapshot.id, validation_snapshot_hash=snapshot.snapshot_hash,
                                                  waiver_decision_id=candidate.waiver_decision_id, comment=comment)
    confirmed_now = candidate.status != "approved"
    if confirmed_now:
        try:
            await _confirm_frozen_release(db, candidate, snapshot, binding, current_user)
        except ConflictException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
            findings = await _snapshot_findings(db, snapshot_id=snapshot.id)
            await db.commit()
            raise ConflictException({**detail, "candidate_id": candidate.id, "version": candidate.version,
                                     "findings": [serialize_validation_finding(item) for item in findings
                                                  if release_finding_blocks_version_publish(item)]}) from exc
    return await _publish_approved_release(db, candidate, snapshot, binding, current_user, binding_verified=confirmed_now)


def _last_published_candidate_query(*, project_id: int, ontology_id: int, candidate_id: int):
    """「上一个已发布版本」的查询（本体变更自动同步的破坏性判定基线）。

    **不能按 `status == "published"` 过滤**：发布当前候选之前
    `mark_published_candidates_superseded` 已把上一版置成 `superseded`，全库只剩当前
    这一条是 `published` → 带该条件时恒返回 None → `destructive` 永远判 False →
    `ontology_change.auto_scope`（`additive_only` / `all_reviewed`）静默失效。
    真机取证：196 v0.32 删属性（破坏性）仍自动同步（见 `docs/lessons/bugs.md`）。
    """

    from app.models import OntologyReleaseCandidate as _Candidate
    from sqlalchemy import select as _select

    return (
        _select(_Candidate)
        .where(
            _Candidate.project_id == int(project_id),
            _Candidate.ontology_id == int(ontology_id),
            _Candidate.published_at.is_not(None),
            _Candidate.id != int(candidate_id),
        )
        .order_by(_Candidate.published_at.desc(), _Candidate.id.desc())
        .limit(1)
    )


async def _maybe_trigger_ontology_change_sync(
    db: AsyncSession,
    *,
    project_id: int,
    candidate: OntologyReleaseCandidate,
    ontology: OntologyModel,
) -> dict[str, Any] | None:
    """发布后按项目同步策略触发「本体变更 → 目标二次同步」（失败不阻断发布）。

    仅当项目 ``sync_execution_policy`` 显式开启 ``trigger=on_ontology_change`` 时，
    自动创建并启动一个绑定当前发布候选的全量 ReleaseBatch；其余情况保持手动
    （发布 ≠ 同步）。任何网络/策略异常都只记日志，不回滚已经成功的发布。
    """
    try:
        from app.services.project_policy_service import get_project_policy
        from services.data_sync_plugin_client import data_sync_plugin_client
        from services.sync_execution_policy import normalize_sync_execution_policy

        project_policy = await get_project_policy(db, project_id)
        sync_policy, sync_revision = normalize_sync_execution_policy(
            project_policy.get("syncExecution") or project_policy.get("sync_execution") or {}
        )
        if not sync_policy.get("enabled") or sync_policy.get("trigger") != "on_ontology_change":
            return None

        # 本体变更自动同步按项目级 ontology_change 策略门禁：
        # - auto_sync=False：即使 trigger=on_ontology_change 也不自动同步（人工在数据同步页触发）；
        # - auto_scope=additive_only：破坏性变更（对象/属性删除/重命名/类型变更）走 review，仅 *_added/relationship_* 自动；
        # - auto_scope=all_reviewed：所有变更都走 review，不自动同步。
        ontology_change = dict(sync_policy.get("ontology_change") or {})
        if not ontology_change.get("auto_sync"):
            logger.info(
                "本体发布未自动同步（ontology_change.auto_sync=false）：project=%s candidate=%s",
                project_id,
                candidate.id,
            )
            return None
        auto_scope = str(ontology_change.get("auto_scope") or "additive_only").strip().lower()

        from app.models import OntologyReleaseCandidate as _Candidate
        from services.ontology_version_service import build_structure_change_intents
        from sqlalchemy import select as _select

        last_published = await db.scalar(
            _last_published_candidate_query(
                project_id=int(project_id),
                ontology_id=int(candidate.ontology_id),
                candidate_id=int(candidate.id),
            )
        )
        if last_published is not None and isinstance(last_published.model_snapshot, dict):
            intents = build_structure_change_intents(
                candidate.model_snapshot or {}, last_published.model_snapshot
            )
            destructive = any(
                [
                    intents.get("object_removed"),
                    intents.get("object_renamed"),
                    intents.get("attribute_removed"),
                    intents.get("attribute_renamed"),
                    intents.get("attribute_type_changed"),
                ]
            )
            if auto_scope == "all_reviewed" or (auto_scope == "additive_only" and destructive):
                logger.info(
                    "本体发布含需 review 的结构变更，跳过自动同步：project=%s candidate=%s auto_scope=%s destructive=%s",
                    project_id,
                    candidate.id,
                    auto_scope,
                    destructive,
                )
                return None

        targets = await data_sync_plugin_client.list_targets(project_id=project_id)
        target_rows = targets.get("items") or []
        target_keys = set(sync_policy.get("target_keys") or [])
        selected = [
            row for row in target_rows
            if row.get("is_active", True) and (
                bool({str(row.get("target_key")), str(row.get("id"))} & target_keys) if target_keys
                else not re.fullmatch(r"dg_rebuild_[a-f0-9]{18}_\d+", str(row.get("target_key") or "")))
        ]
        target_ids = [int(row["id"]) for row in selected if row.get("id") is not None]
        if not target_ids:
            logger.warning("本体发布后自动同步跳过：项目 %s 同步策略没有可用目标", project_id)
            return None

        payload = {
            "name": f"本体发布同步 {candidate.version}",
            "source_type": "data_sync",
            "scope_type": "full",
            "scope_config": {
                "release_candidate_id": int(candidate.id),
                "user_selected_release_candidate": True,
                "sync_execution_policy": sync_policy,
                "trigger_type": "auto_ontology",
                "ontology_version": candidate.version,
            },
            "target_ids": target_ids,
        }
        from services.data_sync_plugin_client import DataSyncPluginError
        try:
            created = await data_sync_plugin_client.create_release_batch(project_id=project_id, payload=payload)
        except DataSyncPluginError as exc:
            if exc.detail.get("required_action") != "prepare_rebuild_target":
                raise
            # Plan each approved destination independently when one requires initialization.
            deliveries = []
            for target_id in target_ids:
                try:
                    batch = await data_sync_plugin_client.create_release_batch(
                        project_id=project_id, payload={**payload, "target_ids": [target_id]})
                    await data_sync_plugin_client.run_release_batch(project_id=project_id, batch_id=int(batch["id"]))
                    deliveries.append({"target_id": target_id, "batch_id": batch["id"], "state": "queued"})
                except DataSyncPluginError as issue:
                    if issue.detail.get("required_action") != "prepare_rebuild_target":
                        deliveries.append({"target_id": target_id, "state": "failed", "message": str(issue)})
                        continue
                    try:
                        try:
                            active = await data_sync_plugin_client.get_rebuild_target_scope(project_id=project_id,
                                target_id=target_id, candidate_id=int(candidate.id), resolve_initialized=True)
                        except DataSyncPluginError as probe:
                            if probe.detail.get("required_action") != "prepare_rebuild_target":
                                raise
                            active = None
                        if active and active.get("initialization_state") == "initialized":
                            effective = active["target_id"]
                            batch = await data_sync_plugin_client.create_release_batch(project_id=project_id, payload={
                                **payload, "target_ids": [effective], "namespace_id": active.get("namespace_id"),
                                "scope_config": {**payload["scope_config"], "namespace": active["publish_namespace"]}})
                            await data_sync_plugin_client.run_release_batch(project_id=project_id, batch_id=int(batch["id"]))
                            deliveries.append({"target_id": effective, "source_target_id": target_id,
                                               "batch_id": batch["id"], "state": "queued"})
                        else:
                            task = await data_sync_plugin_client.start_target_initialization(project_id=project_id,
                                source_target_id=target_id, candidate_id=int(candidate.id))
                            deliveries.append({**task, "state": "initializing"})
                    except DataSyncPluginError as failure:
                        deliveries.append({"target_id": target_id, "state": "failed", "message": str(failure)})
            return {"deliveries": deliveries, "policy_revision": sync_revision, "target_ids": target_ids}
        await data_sync_plugin_client.run_release_batch(project_id=project_id, batch_id=int(created["id"]))
        return {"release_batch_id": int(created["id"]), "policy_revision": sync_revision, "target_ids": target_ids}
    except Exception as exc:  # noqa: BLE001 - 自动同步失败不阻断发布
        logger.error("本体发布后自动同步触发失败（不阻断发布）：%s", exc)
        return {"state": "failed", "message": str(exc), "release_candidate_id": int(candidate.id)}


@router.get("/release-candidates/{candidate_id}/destination-status",
            dependencies=[Depends(require_permission("data_sync.view", scope_getter=_project_scope))])
async def release_destination_status(candidate_id: int, project_id: int, current_user: User = Depends(get_current_user),
                                     db: AsyncSession = Depends(get_db)):
    import asyncio
    from services.data_sync_plugin_client import data_sync_plugin_client as client, DataSyncPluginError
    await verify_project_access(project_id, current_user, db)
    candidate = await _get_candidate(db, project_id, candidate_id)
    if candidate.status != "published":
        raise BadRequestException("请选择当前发布版本")
    targets = await client.list_targets(project_id=project_id)
    capacity = asyncio.Semaphore(4)

    async def inspect_target(target):
        item = {"target_id": target["id"], "name": target["name"],
                "fingerprint": target.get("destination_fingerprint")}
        async with capacity:
            try:
                scope = await client.get_rebuild_target_scope(project_id=project_id,
                    target_id=target["id"], candidate_id=candidate_id, resolve_initialized=True)
                return {**item, "space": scope["namespace"], "effective_target_id": scope["target_id"],
                        "state": "ready" if scope["initialization_state"] == "initialized" else "first_sync"}
            except DataSyncPluginError as exc:
                return {**item, "state": "isolated_rebuild" if exc.detail.get("required_action") == "prepare_rebuild_target"
                        else "check_required", "message": str(exc)}
    rows = await asyncio.gather(*(inspect_target(target) for target in targets.get("items", [])
        if target.get("is_active") and target.get("target_type") in {"postgresql", "dm", "dameng", "mysql", "m3", "onn"}))
    return BaseResponse.ok(data={"items": rows})


@router.post("/release-candidates/{candidate_id}/destinations/{target_id}/initialize",
             dependencies=[Depends(require_permission("data_sync.manage", scope_getter=_project_scope)),
                           Depends(require_permission("data_sync.execute", scope_getter=_project_scope))])
async def initialize_release_destination(candidate_id: int, target_id: int, project_id: int, fingerprint: str,
        current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from services.data_sync_plugin_client import data_sync_plugin_client as client
    await verify_project_access(project_id, current_user, db)
    candidate = await _get_candidate(db, project_id, candidate_id)
    if candidate.status != "published":
        raise ConflictException("发布版本已改变，请重新检查")
    targets = await client.list_targets(project_id=project_id)
    target = next((t for t in targets.get("items", []) if t["id"] == target_id and t.get("is_active")), None)
    if not target or not fingerprint or target.get("destination_fingerprint") != fingerprint:
        raise ConflictException("目标位置已改变，请重新检查")
    receipt = await client.start_target_initialization(project_id=project_id, candidate_id=candidate_id,
                                                      source_target_id=target_id, resume_stopped=True)
    return BaseResponse.ok(data=receipt)


@router.post("/release-candidates/{candidate_id}/publish", dependencies=[Depends(require_permission("ontology.publish", scope_getter=_project_scope))])
async def publish_release_candidate(
    project_id: int,
    candidate_id: int,
    binding: ValidationBindingRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get_candidate(db, project_id, candidate_id, lock=True)
    if candidate.status == "published":
        return BaseResponse.ok("发布候选已发布", _serialize(candidate))
    _require_completed_validation(candidate)
    snapshot = await _get_active_validation_snapshot(db, candidate=candidate)
    return await _publish_approved_release(db, candidate, snapshot, binding, current_user)


async def _publish_approved_release(db, candidate, snapshot, binding, current_user, *, binding_verified=False):
    project_id = candidate.project_id
    try:
        ensure_publishable_candidate(candidate)
    except ValueError as exc:
        raise ConflictException(str(exc)) from exc
    # Confirmation holds the same candidate and modeling scope locks through this transaction.
    if not binding_verified:
        snapshot_id, snapshot_hash, _ = _binding_from_request(binding)
        try:
            await _ensure_current_validation_binding(
                db, project_id=project_id, candidate=candidate, snapshot=snapshot,
                validation_snapshot_id=snapshot_id, validation_snapshot_hash=snapshot_hash,
            )
        except Exception as exc:
            raise ConflictException(getattr(exc, "detail", str(exc))) from exc
    if candidate.release_quality_status not in {"passed", "released_with_waiver"}:
        raise ConflictException({
            "code": "release_quality_not_resolved",
            "message": "正式版本发布前必须完成检查或记录风险豁免。",
            "quality_status": candidate.release_quality_status,
            "required_action": "confirm_candidate",
        })
    ontology = await _get_ontology_or_404(db, project_id, candidate.ontology_id)
    _, semantic_hash, rule_ids = await _current_working_copy_facts(
        db,
        project_id=project_id,
        ontology_id=ontology.id,
    )
    alignment = build_candidate_alignment(
        candidate,
        current_semantic_hash=semantic_hash,
        current_mapping_rule_version_ids=rule_ids,
    )
    # Re-resolve both strategies under the publication lock. An old candidate cannot
    # inherit a newly accepted rebuild just because its alias list also happens to be empty.
    from services.identity_rekey import identity_release_binding, transition_baseline
    await db.execute(select(OntologyModel.id).where(OntologyModel.id == ontology.id).with_for_update())
    previous = await transition_baseline(db, ontology.id)
    alias_jobs, blockers, rebuild_namespace = await identity_release_binding(
        db, project_id, ontology.id, previous, candidate.semantic_revision_id, candidate.model_snapshot)
    frozen = candidate.publication_plan or {}
    marker = frozen.get("identity_transition")
    if marker and (previous is None or marker["baseline_version_id"] != previous.id):
        raise ConflictException("身份变更基线已更新，请重新创建待提交版本。")
    if not marker and blockers and previous:
        # A legacy staged version keeps its original snapshot. Record its consumer guard on the formal version.
        marker = {"baseline_version_id": previous.id, "baseline_version": previous.version,
                  "entities": sorted(issue["target"] for issue in blockers)}
    if not marker and (list(alias_jobs or []) != list(frozen.get("identity_alias_jobs") or []) or rebuild_namespace != frozen.get("identity_rebuild_namespace")):
        raise ConflictException("身份处理方式或发布基线已变化，请重新创建并校验待提交版本。")
    existing = await db.scalar(select(OntologyVersion).where(OntologyVersion.ontology_id == ontology.id, OntologyVersion.version == candidate.version))
    if existing is not None:
        raise ConflictException(f"版本号 {candidate.version} 已存在")
    release = OntologyVersion(
        ontology_id=ontology.id,
        version=candidate.version,
        model_snapshot=candidate.model_snapshot or {},
        change_summary=candidate.description or "",
        change_details={"release_candidate_id": candidate.id, "snapshot_type": "published_release", "identity_alias_jobs": alias_jobs or [],
                        "identity_rebuild_namespace": rebuild_namespace,
                        **({"identity_transition": marker} if marker else {})},
        published_by=current_user.id,
        semantic_revision_id=candidate.semantic_revision_id,
        mapping_bundle_id=candidate.mapping_bundle_id,
        release_kind="published",
        content_hash=candidate.release_content_hash or candidate.candidate_hash,
        release_manifest=build_release_manifest(candidate, snapshot=snapshot),
        release_validation_snapshot_id=snapshot.id,
        release_quality_status=candidate.release_quality_status,
        waiver_decision_id=candidate.waiver_decision_id,
        known_defect_count=len([
            item for item in await _snapshot_findings(db, snapshot_id=int(snapshot.id))
            if item.status in {"failed", "skipped"} and item.severity in {"error", "fatal"}
        ]),
        compatibility={"release_candidate_id": candidate.id},
    )
    db.add(release)
    if alignment["matches_working_copy"]:
        ontology.version = candidate.version
        ontology.status = "published"
    else:
        ontology.status = "draft"
    await mark_published_candidates_superseded(
        db,
        project_id=project_id,
        ontology_id=ontology.id,
        keep_candidate_id=candidate.id,
    )
    candidate.status = "published"
    candidate.published_by = current_user.id
    candidate.published_at = utc_now()
    await db.flush()
    candidate.ontology_version_id = release.id
    _record_release_audit(
        db,
        action="ontology_version_published",
        user_id=current_user.id,
        resource_type="ontology_version",
        resource_id=release.id,
        project_id=project_id,
        ontology_id=ontology.id,
        candidate_id=candidate.id,
        snapshot_id=snapshot.id,
        version_id=release.id,
    )
    await db.commit()
    auto_sync = await _maybe_trigger_ontology_change_sync(
        db,
        project_id=project_id,
        candidate=candidate,
        ontology=ontology,
    )
    result = _serialize(candidate)
    if auto_sync:
        result["auto_sync"] = auto_sync
    return BaseResponse.ok("本体版本已发布", result)


@router.post("/release-candidates/{candidate_id}/cancel", dependencies=[Depends(require_permission("ontology.model.edit", scope_getter=_project_scope))])
async def cancel_release_candidate(
    project_id: int,
    candidate_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """撤回待提交版本：候选进入已取消终态，本体回到草稿（working_copy）生命周期。

    与创建候选同权限（ontology.model.edit，对称回收）；草稿内容不受影响，
    需要发布时重新创建待提交版本。已固化/已取消/已替代的候选不可撤回。
    校验任务失联（超过阈值仍停在 validating）的候选允许撤回，避免候选既
    发布不了也撤回不了（见 services/release_validation_recovery.py）。
    """
    candidate = await _get_candidate(db, project_id, candidate_id, lock=True)
    allowed, reason = can_cancel_release_candidate(
        candidate, stale_seconds=settings.RELEASE_VALIDATION_STALE_SECONDS
    )
    if not allowed:
        raise ConflictException(reason)
    candidate.status = "cancelled"
    _record_release_audit(
        db,
        action="release_candidate_cancelled",
        user_id=current_user.id,
        resource_type="ontology_release_candidate",
        resource_id=candidate.id,
        project_id=project_id,
        ontology_id=candidate.ontology_id,
        candidate_id=candidate.id,
    )
    await db.commit()
    await db.refresh(candidate)
    return BaseResponse.ok("待提交版本已撤回，本体回到草稿状态", _serialize(candidate))


@router.post(
    "/release-candidates/{candidate_id}/validations",
    status_code=202,
    dependencies=[Depends(require_permission("ontology.version.confirm", scope_getter=_project_scope))],
)
async def start_release_candidate_validation(
    project_id: int,
    candidate_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get_candidate(db, project_id, candidate_id, lock=True)
    if candidate.status == "validating":
        from services.ontology_release_candidate_service import release_validation_is_stale

        if not release_validation_is_stale(candidate, stale_seconds=settings.RELEASE_VALIDATION_STALE_SECONDS):
            raise ConflictException({"code": "release_candidate_busy", "message": "该待提交版本正在检查，请稍后查看结果。"})
    elif candidate.status not in {"pending_confirmation", "pending_review", "rejected", "approved"}:
        raise ConflictException({"code": "release_validation_unavailable", "message": "只有待提交版本可以重新检查。"})
    _record_release_audit(db, action="release_validation_started", user_id=current_user.id,
        resource_type="ontology_release_candidate", resource_id=candidate.id, project_id=project_id,
        ontology_id=candidate.ontology_id, candidate_id=candidate.id)
    candidate.status = "validating"
    candidate.validation_status = "running"
    await db.commit()
    job = submit_release_validation(
        candidate_id=int(candidate.id), project_id=project_id, actor_id=current_user.id,
        release_content_hash=str(candidate.release_content_hash or ""),
    )
    return BaseResponse.accepted("发布校验任务已提交", {
        **_serialize(candidate), "validation_job_id": job["validation_job_id"], "validation_job": job,
    })

@router.get("/release-candidates/{candidate_id}/validation-snapshots")
async def list_release_validation_snapshots(
    project_id: int,
    candidate_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_candidate(db, project_id, candidate_id)
    snapshots = await ReleaseValidationService(db).list_snapshots(
        candidate_id=candidate_id,
        project_id=project_id,
    )
    return BaseResponse.ok("发布校验快照已查询", snapshots)


@router.get("/release-validation-snapshots/{snapshot_id}")
async def get_release_validation_snapshot(
    project_id: int,
    snapshot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    snapshot = await ReleaseValidationService(db).get_snapshot(
        snapshot_id=snapshot_id,
        project_id=project_id,
    )
    if snapshot is None:
        raise NotFoundException("OntologyReleaseValidationSnapshot", snapshot_id)
    publish_quality = None
    if snapshot.quality_status in {"blocked", "waiver_required"}:
        active_pending_id = await db.scalar(select(OntologyReleaseCandidate.active_validation_snapshot_id).where(
            OntologyReleaseCandidate.id == snapshot.candidate_id,
            OntologyReleaseCandidate.project_id == project_id,
            OntologyReleaseCandidate.status == "pending_confirmation",
            OntologyReleaseCandidate.validation_status == "completed",
        ))
        if active_pending_id == snapshot.id:
            publish_quality = (await ReleaseValidationService(db).project_pending_publish_quality([snapshot.id]))[snapshot.id]
    return BaseResponse.ok("发布校验快照已查询", serialize_validation_snapshot(snapshot, publish_quality=publish_quality))


@router.get("/release-validation-snapshots/{snapshot_id}/findings")
async def list_release_validation_findings(
    project_id: int,
    snapshot_id: int,
    category: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    target_type: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 50,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    snapshot = await ReleaseValidationService(db).get_snapshot(
        snapshot_id=snapshot_id,
        project_id=project_id,
    )
    if snapshot is None:
        raise NotFoundException("OntologyReleaseValidationSnapshot", snapshot_id)
    payload = await ReleaseValidationService(db).list_findings(
        snapshot_id=snapshot_id,
        project_id=project_id,
        filters={
            "category": category,
            "status": status,
            "severity": severity,
            "target_type": target_type,
            "keyword": keyword,
            "page": page,
            "page_size": page_size,
        },
    )
    return BaseResponse.ok("发布校验 Finding 已查询", payload)


@router.post(
    "/release-candidates/{candidate_id}/waivers",
    status_code=201,
    dependencies=[Depends(require_permission("ontology.version.confirm", scope_getter=_project_scope))],
)
async def create_release_waiver(
    project_id: int,
    candidate_id: int,
    payload: WaiverCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get_candidate(db, project_id, candidate_id, lock=True)
    _require_completed_validation(candidate)
    snapshot = await _get_active_validation_snapshot(db, candidate=candidate)
    try:
        await _ensure_current_validation_binding(
            db,
            project_id=project_id,
            candidate=candidate,
            snapshot=snapshot,
            validation_snapshot_id=payload.validation_snapshot_id,
            validation_snapshot_hash=payload.validation_snapshot_hash,
        )
    except Exception as exc:
        raise ConflictException(getattr(exc, "detail", str(exc))) from exc
    findings = await _snapshot_findings(db, snapshot_id=int(snapshot.id))
    finding_by_id = {int(item.id): item for item in findings}
    requested_ids = sorted({int(item) for item in payload.finding_ids})
    missing = [item for item in requested_ids if item not in finding_by_id]
    if missing:
        raise BadRequestException(f"豁免 Finding 不属于当前校验快照：{missing}")
    selected = [finding_by_id[item] for item in requested_ids]
    fatal = [
        item.id
        for item in findings
        if item.severity == "fatal" and release_finding_blocks_version_publish(item)
    ]
    not_waivable = [item.id for item in selected if not item.waivable]
    invalid = find_invalid_waiver_findings(selected)
    if fatal:
        raise ConflictException({
            "code": "release_fatal_not_waivable",
            "message": "当前仍有必须处理的问题，不能记录风险豁免。",
            "finding_ids": fatal,
            "required_action": "fix_findings",
        })
    non_waivable_blockers = [
        item.id for item in findings
        if item.severity == "error"
        and release_finding_blocks_version_publish(item)
        and not release_finding_is_waivable(item)
    ]
    if non_waivable_blockers:
        raise ConflictException({
            "code": "release_finding_not_waivable",
            "message": "当前仍有不可豁免的问题，必须修复后重新检查。",
            "finding_ids": non_waivable_blockers,
            "required_action": "fix_findings",
        })
    if not_waivable:
        raise ConflictException({
            "code": "release_finding_not_waivable",
            "message": "所选问题不能记录风险豁免。",
            "finding_ids": not_waivable,
            "required_action": "fix_findings",
        })
    if invalid:
        raise BadRequestException(f"只有未通过且允许豁免的问题可以记录：{invalid}")
    actor_label = str(
        getattr(current_user, "display_name", None)
        or getattr(current_user, "username", None)
        or getattr(current_user, "name", None)
        or current_user.id
    )
    reason = str(payload.reason or "").strip() or "用户确认记录当前待提交版本的风险豁免"
    business_impact = "详见关联的发布检查问题"
    accepted_risk = "用户确认接受关联问题所描述的发布风险"
    decision_payload = {
        "candidate_id": candidate.id,
        "snapshot_id": snapshot.id,
        "finding_hashes": [item.finding_hash for item in selected],
        "reason": reason,
        "business_impact": business_impact,
        "accepted_risk": accepted_risk,
        "follow_up_owner": actor_label,
        "due_at": None,
        "requested_by": current_user.id,
    }
    decision = OntologyReleaseWaiverDecision(
        project_id=project_id,
        ontology_id=candidate.ontology_id,
        candidate_id=candidate.id,
        validation_snapshot_id=snapshot.id,
        status="recorded",
        reason=reason,
        business_impact=business_impact,
        accepted_risk=accepted_risk,
        follow_up_owner=actor_label,
        due_at=None,
        requested_by=current_user.id,
        decision_hash=candidate_hash(decision_payload),
    )
    db.add(decision)
    await db.flush()
    waiver_items = [
        OntologyReleaseWaiverItem(
            decision_id=decision.id,
            finding_id=item.id,
            finding_hash=item.finding_hash,
            accepted_risk=accepted_risk,
        )
        for item in selected
    ]
    try:
        ensure_waiver_covers_blocking_findings(findings, waiver_items)
    except Exception as exc:
        raise ConflictException(getattr(exc, "detail", str(exc))) from exc
    db.add_all(waiver_items)
    candidate.waiver_decision_id = decision.id
    candidate.release_quality_status = "released_with_waiver"
    _record_release_audit(
        db,
        action="release_waiver_recorded",
        user_id=current_user.id,
        resource_type="ontology_release_waiver",
        resource_id=decision.id,
        project_id=project_id,
        ontology_id=candidate.ontology_id,
        candidate_id=candidate.id,
        snapshot_id=snapshot.id,
    )
    await db.commit()
    return BaseResponse.created(
        "风险豁免已记录",
        {
            "id": decision.id,
            "candidate_id": candidate.id,
            "validation_snapshot_id": snapshot.id,
            "status": decision.status,
            "finding_ids": requested_ids,
            "requested_by": decision.requested_by,
        },
    )


@router.get("/release-waivers/{waiver_id}")
async def get_release_waiver(
    project_id: int,
    waiver_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Read an immutable risk waiver record and its covered findings."""

    await verify_project_access(project_id, current_user, db)
    decision = await db.scalar(
        select(OntologyReleaseWaiverDecision).where(
            OntologyReleaseWaiverDecision.id == int(waiver_id),
            OntologyReleaseWaiverDecision.project_id == int(project_id),
        )
    )
    if decision is None:
        raise NotFoundException("OntologyReleaseWaiverDecision", waiver_id)
    items = list((await db.execute(
        select(OntologyReleaseWaiverItem).where(
            OntologyReleaseWaiverItem.decision_id == int(decision.id),
        ).order_by(OntologyReleaseWaiverItem.id.asc())
    )).scalars().all())
    findings = await _snapshot_findings(db, snapshot_id=int(decision.validation_snapshot_id))
    finding_payload = {
        int(item.id): serialize_validation_finding(item)
        for item in findings
        if item.id is not None
    }
    return BaseResponse.ok(
        "风险豁免记录已查询",
        serialize_release_waiver(decision, items, finding_payload),
    )


@router.post(
    "/release-waivers/{waiver_id}/revoke",
    dependencies=[Depends(require_permission("ontology.version.confirm", scope_getter=_project_scope))],
)
async def revoke_release_waiver(
    project_id: int,
    waiver_id: int,
    payload: WaiverRevokeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """撤销风险豁免：豁免记录留痕为 revoked，候选回到待复核状态。"""

    await verify_project_access(project_id, current_user, db)
    decision = await db.scalar(
        select(OntologyReleaseWaiverDecision).where(
            OntologyReleaseWaiverDecision.id == int(waiver_id),
            OntologyReleaseWaiverDecision.project_id == int(project_id),
        )
    )
    if decision is None:
        raise NotFoundException("OntologyReleaseWaiverDecision", waiver_id)
    if decision.status not in {"recorded", "approved"}:
        raise ConflictException({
            "code": "release_waiver_already_revoked",
            "message": "该风险豁免已经撤销或不存在有效记录。",
        })
    decision.status = "revoked"
    decision.reviewed_by = current_user.id
    decision.reviewed_at = utc_now()
    decision.review_comment = str(payload.reason or "").strip() or "用户撤销风险豁免"
    candidate = await db.scalar(
        select(OntologyReleaseCandidate).where(
            OntologyReleaseCandidate.id == int(decision.candidate_id),
            OntologyReleaseCandidate.project_id == int(project_id),
        )
    )
    candidate_reverted = None
    if (
        candidate is not None
        and candidate.waiver_decision_id == decision.id
        and candidate.status not in {"published", "publishing", "released", "archived"}
    ):
        candidate.waiver_decision_id = None
        candidate.release_quality_status = "blocked"
        if candidate.status == "approved":
            candidate.status = "pending_confirmation"
            candidate.confirmed_by = None
            candidate.confirmed_at = None
        candidate_reverted = {
            "candidate_id": candidate.id,
            "status": candidate.status,
            "release_quality_status": candidate.release_quality_status,
        }
    _record_release_audit(
        db,
        action="release_waiver_revoked",
        user_id=current_user.id,
        resource_type="ontology_release_waiver",
        resource_id=decision.id,
        project_id=project_id,
        ontology_id=decision.ontology_id,
        candidate_id=decision.candidate_id,
        snapshot_id=decision.validation_snapshot_id,
    )
    await db.commit()
    return BaseResponse.ok(
        "风险豁免已撤销，候选需要重新复核",
        {
            "id": decision.id,
            "status": decision.status,
            "candidate": candidate_reverted,
        },
    )


__all__ = ["router"]
