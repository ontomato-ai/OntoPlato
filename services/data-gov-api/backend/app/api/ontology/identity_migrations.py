"""Human review of a frozen release candidate's identity migration."""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import NotFoundException, ConflictException
from app.models import IdentityMigration, IdentityMigrationRow, OntologyRevision, User
from app.schemas_base import BaseResponse
from app.time_utils import utc_now
from services.identity_rekey import reserve, changes, source_refs, transition_baseline, frozen_transition_marker
from services.ontology_version_service import OntologyVersionService
from ._common import verify_project_access
from .release_candidates import _get_candidate, _project_scope

router = APIRouter(
    dependencies=[
        Depends(require_permission("ontology.publish", scope_getter=_project_scope))
    ]
)


def describe(job):
    return dict(
        id=job.id,
        baseline_id=job.baseline_id,
        revision_id=job.revision_id,
        status=job.status,
        fingerprint=job.fingerprint,
        report=job.report or {},
    )


@router.post("/release-candidates/{candidate_id}/identity-migrations")
async def request_identity_migration(
    project_id: int,
    candidate_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    candidate = await _get_candidate(db, project_id, candidate_id)
    job = await reserve(db, candidate, current_user.id)
    await db.commit()
    if job.status in ("queued", "scanning", "failed"):
        from services.tasks.celery_app import celery_app

        if celery_app is None:
            raise ConflictException("后台执行器不可用。任务已保存，可重新提交分析。")
        import asyncio

        await asyncio.to_thread(
            celery_app.send_task,
            "datagov.ontology.identity_rekey",
            args=[job.id],
            queue=celery_app.conf.task_default_queue,
        )
    return BaseResponse.ok("身份迁移分析", describe(job))


async def get_job(db, project_id, job_id, lock=False):
    query = select(IdentityMigration).where(
        IdentityMigration.project_id == project_id, IdentityMigration.id == job_id
    )
    job = await db.scalar(query.with_for_update() if lock else query)
    if not job:
        raise NotFoundException("IdentityMigration", job_id)
    return job


@router.get("/identity-migrations/{job_id}")
async def identity_migration_review(
    project_id: int,
    job_id: int,
    after: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    job = await get_job(db, project_id, job_id)
    rows = []
    if job.status in ("ready", "blocked", "approved"):
        r = IdentityMigrationRow
        rows = (
            (
                await db.execute(
                    select(r.id, r.entity, r.source_row_id, r.old_id, r.new_id)
                    .where(r.migration_id == job_id, r.id > after)
                    .order_by(r.id)
                    .limit(limit + 1)
                )
            )
            .mappings()
            .all()
        )
    return BaseResponse.ok(
        "身份影响清单",
        {
            **describe(job),
            "rows": [dict(x) for x in rows[:limit]],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        },
    )


class ApproveAlias(BaseModel):
    fingerprint: str = Field(min_length=64, max_length=64)
    target_coverage_confirmed: bool = False


@router.post("/identity-migrations/{job_id}/approve-aliases")
async def approve_aliases(
    project_id: int,
    job_id: int,
    payload: ApproveAlias,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    job = await get_job(db, project_id, job_id, lock=True)
    previous = await transition_baseline(db, job.ontology_id)
    revision = await db.get(OntologyRevision, job.revision_id)
    if (
        job.status not in ("ready", "approved")
        or payload.fingerprint != job.fingerprint
        or not previous
        or previous.id != job.baseline_id
        or not revision
    ):
        raise ConflictException("迁移不可确认。请复核状态、基线版本与分析指纹。")
    if (
        await source_refs(
            db, project_id, changes(previous.model_snapshot, revision.snapshot)
        )
        != job.sources
    ):
        raise ConflictException("源修订已变化，请重新分析。")
    if job.status != "approved":
        if not payload.target_coverage_confirmed:
            raise ConflictException(
                "请先核对目标库已有 ID 的覆盖情况，并确认迁移期间来源身份输入保持稳定。"
            )
        job.status = "approved"
        job.report = {
            **job.report,
            "target_coverage_confirmed": True,
            "approved_by": current_user.id,
            "approved_at": utc_now().isoformat(),
            "strategy": "preserve_canonical_ids",
        }
        await db.commit()
    return BaseResponse.ok(
        "已确认旧 ID 别名。请重新生成并校验发布候选。", describe(job)
    )


class RebuildConsent(BaseModel):
    baseline_id: int = Field(gt=0)
    revision_hash: str = Field(min_length=64, max_length=64)
    confirmed: bool
    candidate_id: int | None = Field(default=None, gt=0)


async def _rebuild_scope(db, project_id, ontology_id, candidate_id):
    from ._common import _get_ontology_or_404
    from .release_candidates import _current_working_copy_facts
    from services.ontology_revision_service import content_hash
    await _get_ontology_or_404(db, project_id, ontology_id)
    candidate = await _get_candidate(db, project_id, candidate_id) if candidate_id else None
    if candidate and candidate.ontology_id != ontology_id:
        raise ConflictException("候选不属于当前本体。")
    marker = await frozen_transition_marker(db, ontology_id, candidate.publication_plan or {}, candidate.ontology_version_id) if candidate else None
    previous = await transition_baseline(db, ontology_id, marker)
    if not previous:
        raise ConflictException("尚未固化过版本，无需接受身份重建。")
    if candidate and candidate.published_at:
        snapshot = candidate.model_snapshot
        revision_hash = content_hash(snapshot)
    else:
        snapshot, revision_hash, _ = await _current_working_copy_facts(db, project_id=project_id, ontology_id=ontology_id)
        if candidate and content_hash(candidate.model_snapshot) != revision_hash:
            raise ConflictException("工作稿已变化，请从当前发布检查重新确认。")
    issues = changes(previous.model_snapshot, snapshot)
    if not issues:
        raise ConflictException("当前工作稿没有需要处理的身份变更。")
    return previous, snapshot, revision_hash, sorted({i["target"] for i in issues})


@router.get("/{ontology_id}/identity-rebuild")
async def preview_rebuild(project_id: int, ontology_id: int, candidate_id: int | None = None,
                          current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    base, _, rev_hash, entities = await _rebuild_scope(db, project_id, ontology_id, candidate_id)
    return BaseResponse.ok("全量重建范围", dict(baseline_id=base.id, version=base.version,
                                             revision_hash=rev_hash, entities=entities))


@router.post("/{ontology_id}/identity-rebuild")
async def accept_rebuild(project_id: int, ontology_id: int, payload: RebuildConsent,
                         current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from uuid import uuid4
    from app.models import OntologyModel
    from services.identity_rekey import fingerprint
    from services.ontology_revision_service import ensure_revision_for_snapshot
    await verify_project_access(project_id, current_user, db)
    await db.execute(select(OntologyModel.id).where(OntologyModel.project_id == project_id,
                     OntologyModel.id == ontology_id).with_for_update())
    base, snapshot, rev_hash, entities = await _rebuild_scope(db, project_id, ontology_id, payload.candidate_id)
    if not payload.confirmed or (base.id, rev_hash) != (payload.baseline_id, payload.revision_hash):
        raise ConflictException("基线或工作稿已变化，请刷新重建范围并重新确认。")
    rev = await ensure_revision_for_snapshot(db, project_id=project_id, ontology_id=ontology_id,
                                             snapshot=snapshot, created_by=current_user.id)
    key = fingerprint(project_id, ontology_id, base.id, rev.id, {"strategy": "isolated_full_rebuild"})
    job = await db.scalar(select(IdentityMigration).where(IdentityMigration.fingerprint == key))
    if not job:
        job = IdentityMigration(project_id=project_id, ontology_id=ontology_id, baseline_id=base.id,
            revision_id=rev.id, requested_by=current_user.id, status="rebuild_approved", fingerprint=key,
            sources={}, report={"strategy": "isolated_full_rebuild", "entities": entities,
                "approved_by": current_user.id, "approved_at": utc_now().isoformat(),
                "namespace": "dg_rebuild_" + uuid4().hex[:18]})
        db.add(job)
        await db.commit()
    return BaseResponse.ok("已接受全量重建，尚未写入目标。", describe(job))
