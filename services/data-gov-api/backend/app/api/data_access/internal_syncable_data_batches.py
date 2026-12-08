"""一键同步的增量范围解析（只读）。

POST /lineage：按目标成功基线、连续来源版本与冻结血缘判定，不依赖建模发布。
下述历史规则仅适用于 GET 路径，用于显式选择旧发布候选的运行。

一键同步的数据步骤原本恒为全量：它不知道"哪些行变了"，因为那需要源侧数据变更
批次（``source_data_change_batches``）作为凭据。本接口把这个判定交给主服务——
只有主服务知道"哪个已批准的变更批次绑定在当前已发布版本上"。

**只读**：不写 ``impact_payload``、不创建 release_batch、不改任何状态；判定结果
只用于让 data-sync 决定本次按增量还是全量执行。真正的增量发布仍走
``source_change_release`` / ``_create_change_sync`` 那条权威链路，门禁口径与
本文件一一对应（改一处必须同步另一处）。

判定顺序（任一不满足即退回全量，并给出可读原因）：

1. 项目有已发布的本体版本（增量必须绑定到它）；
2. 项目启用了变更后的下游增量同步策略；
3. 该版本通过发布质量/验证门禁（``require_release_validation`` 时）；
4. 存在已批准、尚未生成同步批次的数据变更批次；
5. 该批次的来源 Data Revision 命中已发布版本绑定的来源快照。
"""

from __future__ import annotations

import hmac
from typing import Any
from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import load_only
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import DataSource, OntologyReleaseCandidate, SourceDataChangeBatch, SourceDataRevision
from app.schemas_base import BaseResponse
from app.services.project_policy_service import get_project_policy
from services.governance_change_set import (
    build_governance_change_set,
    build_incremental_release_scope,
    candidate_source_revision_matches,
)
from services.source_change_policy import resolve_source_change_policy
from services.sync_execution_policy import normalize_sync_execution_policy

router = APIRouter(prefix="/internal/syncable-data-batches", tags=["内部增量范围解析"])


class LineageScopeRequest(BaseModel):
    project_id: int = Field(gt=0)
    namespace: str = Field(min_length=1, max_length=200)
    previous_plan: dict = Field(default_factory=dict)
    target_source_window: dict = Field(default_factory=dict)
    release_candidate_id: int | None = None


@router.post("/verify-window", response_model=BaseResponse)
async def verify_source_window(project_id: int, revisions: dict[int, int],
        x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"), db: AsyncSession = Depends(get_db)):
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected or not hmac.compare_digest(x_data_sync_token, expected):
        raise HTTPException(403, "数据同步内部令牌不一致")
    rows = (await db.execute(select(DataSource.id, DataSource.current_data_revision_id).where(
        DataSource.project_id == project_id, DataSource.id.in_(revisions)))).all()
    actual = dict(rows)
    return BaseResponse.ok(data={'changed_datasource_ids': sorted(ds for ds, rev in revisions.items()
                                                                 if actual.get(ds) != rev)})


@router.post("/lineage", response_model=BaseResponse)
async def resolve_lineage_scope(payload: LineageScopeRequest,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db)):
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected or not hmac.compare_digest(x_data_sync_token, expected):
        raise HTTPException(403, "数据同步内部令牌不一致")
    from app.api.plugin_runtime_context import _build_publication_plan
    from services.sync_lineage_scope import lineage_delta_scope
    config = {"namespace": payload.namespace, "require_published_candidate": True}
    if payload.release_candidate_id:
        config["release_candidate_id"] = payload.release_candidate_id
        config["user_selected_release_candidate"] = True
    current = await _build_publication_plan(project_id=payload.project_id, db=db, scope_type="full",
        scope_config=config, runtime_mode="execution" if payload.release_candidate_id else "lineage")
    previous = payload.previous_plan
    refresh = set()
    if payload.target_source_window:
        from services.sync_scope_coverage import scoped_anchor
        window = payload.target_source_window.get('scans') or {}
        prior_sources = []
        positions = {}
        for scan in current.get('sources') or []:
            anchor = scoped_anchor(scan, window.get(scan['scan_id']), current.get('ontology') or {}, payload.target_source_window)
            ds = scan['datasource_id']
            prior = anchor.get('revision')
            if not prior or anchor.get('signature') != (scan.get('scope_coverage') or {}).get('signature'):
                refresh.add(ds)
                prior = None
            positions.setdefault(ds, set()).add(prior)
            prior_sources.append({**scan, 'data_revision_id': prior})
        refresh.update(ds for ds, values in positions.items() if len(values) != 1)
        previous = {**current, 'release_scope': {}, 'sources': prior_sources}
    else:
        prior_sources = ((previous.get("release_scope") or {}).get("lineage_source_baseline")
                         or previous.get("sources") or [])
    baseline_ids = [int(scan["data_revision_id"]) for scan in prior_sources if scan.get("data_revision_id")]
    if not baseline_ids:
        return BaseResponse.ok(data=lineage_delta_scope({}, current, [], {}))
    prior = {s['datasource_id']: s['data_revision_id'] for s in prior_sources if s.get('data_revision_id')}
    now = {s['datasource_id']: s['data_revision_id'] for s in current['sources'] if s.get('data_revision_id')}
    conditions = [(SourceDataChangeBatch.datasource_id == ds) & SourceDataChangeBatch.revision_after_id.between(lo+1, now[ds])
                  for ds, lo in prior.items() if ds not in refresh and now.get(ds, 0) > lo]
    batches = (await db.execute(select(SourceDataChangeBatch).where(
        SourceDataChangeBatch.project_id == payload.project_id,
        or_(*conditions)).options(load_only(SourceDataChangeBatch.datasource_id, SourceDataChangeBatch.revision_before_id,
            SourceDataChangeBatch.revision_after_id, SourceDataChangeBatch.approval_status, SourceDataChangeBatch.status,
            SourceDataChangeBatch.batch_id, SourceDataChangeBatch.origin))
        .order_by(SourceDataChangeBatch.id).limit(10001))).scalars().all() if conditions else []
    if len(batches) > 10000:
        return BaseResponse.ok(data=_full("来源变更批次超过单次增量核对范围，本次全量。", code="lineage_delta_limit"))
    ids = {b.revision_after_id for b in batches if b.revision_after_id}
    rows = (await db.execute(select(SourceDataRevision).where(SourceDataRevision.project_id == payload.project_id,
        SourceDataRevision.id.in_(ids)))).scalars().all() if ids else []
    from services.file_source_sync_approval import uses_saved_file_revision
    saved = set()
    pending = [b for b in batches if b.approval_status in {None, 'pending'} and b.status in {'committed', 'rolled_back'}]
    if pending:
        sources = {s.id: s for s in (await db.scalars(select(DataSource).where(DataSource.project_id == payload.project_id,
            DataSource.id.in_({b.datasource_id for b in pending})))).all()}
        policy = await get_project_policy(db, payload.project_id)
        saved = {b.batch_id for b in pending if uses_saved_file_revision(sources.get(b.datasource_id), b.origin, policy)}
    decision = lineage_delta_scope(previous, current, batches, {r.id: r for r in rows},
                                   refresh_sources=refresh, saved_batches=saved)
    if payload.target_source_window:
        # The target ledger stores scope positions; the full model never travels in the read-window contract.
        decision['scope_config'].pop('lineage_source_baseline', None)
    return BaseResponse.ok(data=decision)


def _source_tables_of(batch: SourceDataChangeBatch) -> list[str]:
    summary = dict(batch.summary or {}) if isinstance(batch.summary, dict) else {}
    tables = [
        str(item.get("table_name") or "").strip()
        for item in (summary.get("tables") or [])
        if isinstance(item, dict)
    ]
    tables = [name for name in tables if name]
    if tables:
        return tables
    table_counts = summary.get("table_row_counts")
    if isinstance(table_counts, dict):
        return [str(name).strip() for name in table_counts if str(name).strip()]
    return []


def _full(reason: str, *, code: str, batch_stats: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "available": False,
        "scope_type": "full",
        "scope_config": {},
        "reason": reason,
        "reason_code": code,
        # 让界面能区分「有变更但没批准」和「压根没有变更」——两者的下一步完全不同，
        # 只说"没有可用的变更批次"会把用户送到空的变更待办中心。
        "batch_stats": dict(batch_stats or {}),
    }


async def _batch_stats(db: AsyncSession, project_id: int) -> dict[str, int]:
    """本项目数据变更批次的分布：待批准 / 已批准未同步 / 已生成同步批次。"""
    rows = (
        await db.execute(
            select(
                SourceDataChangeBatch.approval_status,
                SourceDataChangeBatch.release_batch_id,
            ).where(SourceDataChangeBatch.project_id == int(project_id))
        )
    ).all()
    stats = {"total": len(rows), "pending": 0, "approved_pending_release": 0, "released": 0}
    for approval_status, release_batch_id in rows:
        if release_batch_id is not None:
            stats["released"] += 1
        elif str(approval_status or "").strip().lower() == "approved":
            stats["approved_pending_release"] += 1
        else:
            stats["pending"] += 1
    return stats


@router.get("", response_model=BaseResponse)
async def resolve_syncable_data_batch(
    project_id: int,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected or not hmac.compare_digest(x_data_sync_token, expected):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")

    project_id = int(project_id)
    candidate = await db.scalar(
        select(OntologyReleaseCandidate)
        .where(
            OntologyReleaseCandidate.project_id == project_id,
            OntologyReleaseCandidate.status == "published",
        )
        .order_by(
            OntologyReleaseCandidate.created_at.desc(),
            OntologyReleaseCandidate.id.desc(),
        )
    )
    if candidate is None:
        return BaseResponse.ok(
            message="无可执行的增量范围",
            data=_full("项目还没有已发布的本体版本，增量同步没有可绑定的基线。", code="no_published_candidate"),
        )

    project_policy = await get_project_policy(db, project_id)
    sync_policy, sync_revision = normalize_sync_execution_policy(
        project_policy.get("syncExecution") or project_policy.get("sync_execution") or {}
    )
    if not sync_policy["enabled"]:
        return BaseResponse.ok(
            message="无可执行的增量范围",
            data=_full(
                "项目未启用「变更后的下游增量同步」策略，本次按全量执行。",
                code="sync_execution_disabled",
            ),
        )
    if sync_policy.get("require_release_validation", True):
        quality_status = str(candidate.release_quality_status or "blocked").strip().lower()
        validation_status = str(candidate.validation_status or "unknown").strip().lower()
        if quality_status not in {"passed", "released_with_waiver"} or validation_status not in {
            "completed",
            "passed",
        }:
            return BaseResponse.ok(
                message="无可执行的增量范围",
                data=_full(
                    "已发布本体版本尚未通过发布质量/验证门禁，本次按全量执行。",
                    code="release_validation_required",
                ),
            )

    batches = (
        await db.execute(
            select(SourceDataChangeBatch)
            .where(
                SourceDataChangeBatch.project_id == project_id,
                SourceDataChangeBatch.approval_status == "approved",
                SourceDataChangeBatch.release_batch_id.is_(None),
                SourceDataChangeBatch.status == "committed",
            )
            .order_by(
                SourceDataChangeBatch.created_at.desc(),
                SourceDataChangeBatch.id.desc(),
            )
        )
    ).scalars().all()
    if not batches:
        stats = await _batch_stats(db, project_id)
        if stats["pending"]:
            reason = (
                f"有 {stats['pending']} 个数据变更批次还没批准，增量同步需要先确认它们"
                "（本次按全量执行）。"
            )
        elif stats["released"]:
            reason = "已批准的数据变更批次都已生成过同步批次，没有新的变更，本次按全量执行。"
        else:
            reason = (
                "本项目还没有任何数据变更批次：文件型数据源需要重新上传或编辑数据、"
                "关系型数据源需要开启数据变更监测并产生变更，之后才谈得上增量（本次按全量执行）。"
            )
        return BaseResponse.ok(
            message="无可执行的增量范围",
            data=_full(reason, code="no_approved_data_batch", batch_stats=stats),
        )

    candidate_refs = list(getattr(candidate, "source_schema_refs", None) or [])
    for batch in batches:
        datasource_id = int(batch.datasource_id or 0)
        datasource = await db.scalar(
            select(DataSource).where(
                DataSource.id == datasource_id,
                DataSource.project_id == project_id,
            )
        )
        if datasource is None:
            continue
        # 与 _create_change_sync 同口径：候选绑定的是「变更前基线」，只有 before 为空
        # （首次导入批次）才回退用 after 精确匹配。
        match_revision_id = (
            batch.revision_before_id
            if batch.revision_before_id is not None
            else batch.revision_after_id
        )
        source_revision = (
            await db.scalar(
                select(SourceDataRevision).where(SourceDataRevision.id == match_revision_id)
            )
            if match_revision_id is not None
            else None
        )
        if not candidate_source_revision_matches(
            candidate_refs,
            datasource_id=datasource_id,
            data_revision_id=match_revision_id,
            data_fingerprint=getattr(source_revision, "content_fingerprint", None),
        ):
            continue

        source_tables = _source_tables_of(batch)
        if not source_tables:
            continue
        source_policy, _source_revision_id = resolve_source_change_policy(
            project_policy, datasource.config or {}
        )
        change_set = build_governance_change_set(
            project_id=project_id,
            datasource_id=datasource_id,
            change_refs=[f"data_batch:{batch.batch_id}"],
            source_data_revision_id=match_revision_id,
            source_data_fingerprint=getattr(source_revision, "content_fingerprint", None),
            ontology_id=candidate.ontology_id,
            ontology_version=candidate.version,
            semantic_revision_id=candidate.semantic_revision_id,
            mapping_version=str(candidate.mapping_bundle_id) if candidate.mapping_bundle_id else None,
            mapping_bundle_id=candidate.mapping_bundle_id,
            release_candidate_id=candidate.id,
            release_candidate_status=candidate.status,
            release_quality_status=candidate.release_quality_status,
            source_policy_revision=_source_revision_id,
            sync_policy_revision=sync_revision,
            target_keys=list(sync_policy.get("target_keys") or []),
            source_tables=source_tables,
        )
        release_scope = build_incremental_release_scope(change_set)
        release_scope["scope_config"].update(
            {
                "release_candidate_id": candidate.id,
                "source_data_batch_id": str(batch.batch_id),
                "source_change_batch_id": int(batch.id),
            }
        )
        return BaseResponse.ok(
            message="本次可执行增量同步",
            data={
                "available": True,
                "scope_type": "incremental",
                "scope_config": dict(release_scope["scope_config"]),
                "reason": (
                    f"存在已批准的数据变更批次 {batch.batch_id}，且其来源版本绑定在当前已发布版本上，"
                    "本次数据同步只写该变更集覆盖到的行。"
                ),
                "reason_code": "incremental_available",
                "batch_id": str(batch.batch_id),
                "source_tables": source_tables,
                "change_set_id": str(change_set.get("change_set_id") or ""),
                "policy_revision": sync_revision,
            },
        )

    return BaseResponse.ok(
        message="无可执行的增量范围",
        data=_full(
            "已批准的变更批次与当前已发布版本绑定的来源快照不一致（需要先发布包含该变更的本体版本），"
            "本次按全量执行。",
            code="source_data_revision_mismatch",
            batch_stats=await _batch_stats(db, project_id),
        ),
    )
