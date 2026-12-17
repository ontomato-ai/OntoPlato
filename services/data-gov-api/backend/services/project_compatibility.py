"""Durable compatibility coordination independent of project business requests."""
from datetime import datetime, timedelta, timezone
import logging
from uuid import uuid4

from sqlalchemy import and_, desc, exists, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert

from app.models import Project, project_compatibility_runs as runs

logger = logging.getLogger(__name__)
# Change only when one of the registered project compatibility checks changes.
CONTRACT = "mapping-ir/v1;http-api-config/v1;identity-snapshot/v1"
LEASE = timedelta(minutes=3)
MAX_ATTEMPTS = 3

def _now():
    return datetime.now(timezone.utc)


def _key(project_id):
    return and_(runs.c.project_id == project_id, runs.c.contract == CONTRACT)


async def read_status(db, project_id, *, admin=False):
    row = (await db.execute(select(runs.c.status, runs.c.result, runs.c.updated_at).where(_key(project_id)))).mappings().one_or_none()
    if row is None:
        return {"status": "not_checked"}
    result = row["result"] or {}
    issues = result.get("issues", [])
    data = {"status": row["status"], "issue_count": result.get("issue_count", len(issues)),
            "repaired_count": result.get("repaired_count", 0)}
    if admin or row["status"] == "needs_review":
        data["issues"] = issues
    if admin:
        data["updated_at"] = row["updated_at"].isoformat()
        data["error_code"] = result.get("error_code")
    return data


async def ensure_queued(db, project_id, *, admin=False):
    status = await read_status(db, project_id, admin=admin)
    if status["status"] == "not_checked":
        await db.execute(insert(runs).values(project_id=project_id, contract=CONTRACT, status="queued", priority=10)
                         .on_conflict_do_nothing())
        status = await read_status(db, project_id, admin=admin)
    elif status["status"] == "queued":
        await db.execute(update(runs).where(_key(project_id), runs.c.status == "queued", runs.c.priority < 10)
                         .values(priority=10))
    return status


async def retry(db, project_id):
    status = await ensure_queued(db, project_id, admin=True)
    if status["status"] in {"failed", "needs_review"}:
        await db.execute(update(runs).where(_key(project_id), runs.c.status.in_(("failed", "needs_review")))
                         .values(status="queued", attempts=0, priority=10, updated_at=_now(), result=None))
        return await read_status(db, project_id, admin=True)
    return status


async def seed_projects(db, limit=24):
    # Pick only unregistered projects, then insert idempotently under concurrent ticks.
    projects = select(Project.id).where(
        Project.status.in_(("active", "draft")),
        ~exists(select(1).where(runs.c.project_id == Project.id, runs.c.contract == CONTRACT)),
    ).order_by(Project.id).limit(limit)
    candidates = projects.add_columns(literal(CONTRACT), literal("queued"))
    await db.execute(insert(runs).from_select(["project_id", "contract", "status"], candidates)
                     .on_conflict_do_nothing())


async def claim_next(db, project_id=None):
    now = _now()
    scope = [runs.c.contract == CONTRACT]
    if project_id is not None:
        scope.append(runs.c.project_id == project_id)
    expired = and_(runs.c.status == "running", runs.c.lease_until <= now)
    await db.execute(update(runs).where(*scope, expired, runs.c.attempts >= MAX_ATTEMPTS)
                     .values(status="failed", lease_token=None, lease_until=None,
                             result={"error_code": "worker_lease_exhausted"}, updated_at=now))
    row = (await db.execute(select(runs.c.project_id, runs.c.attempts).where(
        *scope, or_(runs.c.status == "queued", expired), runs.c.attempts < MAX_ATTEMPTS,
    ).order_by(desc(runs.c.priority), runs.c.updated_at, runs.c.project_id).limit(1).with_for_update(skip_locked=True))).one_or_none()
    if not row:
        return None
    token = str(uuid4())
    await db.execute(update(runs).where(_key(row.project_id)).values(
        status="running", lease_token=token, lease_until=now + LEASE, attempts=row.attempts + 1, updated_at=now,
    ))
    return row.project_id, token


async def finish(db, project_id, token, *, status, result):
    values = dict(status=status, result=result, lease_token=None, lease_until=None, updated_at=_now())
    if status == "queued":
        values["attempts"] = runs.c.attempts - 1
    # A timed-out worker cannot publish results or commit repairs after a newer owner claims the run.
    update_result = await db.execute(update(runs).where(
        _key(project_id), runs.c.lease_token == token, runs.c.status == "running", runs.c.lease_until > _now(),
    ).values(**values))
    return update_result.rowcount == 1


async def run_one(session_factory, assess, *, project_id=None, timeout=90):
    import asyncio

    async with session_factory() as db, db.begin():
        await db.execute(text("SET LOCAL lock_timeout = '250ms'"))
        await db.execute(text("SET LOCAL statement_timeout = '2s'"))
        if project_id is None:
            await seed_projects(db)
        else:
            await ensure_queued(db, project_id)
        claimed = await claim_next(db, project_id)
    if claimed is None:
        return None
    project_id, token = claimed
    try:
        async with session_factory() as db:
            # A worker can inspect while users edit; it must not hold write locks behind their requests.
            await db.execute(text("SET LOCAL lock_timeout = '250ms'"))
            await db.execute(text("SET LOCAL statement_timeout = '15s'"))
            result = await asyncio.wait_for(assess(db, project_id), timeout=timeout)
            status = "needs_review" if result.get("issues") else "current"
            if await finish(db, project_id, token, status=status, result=result):
                await db.commit()
            else:
                await db.rollback()
    except TimeoutError:
        if timeout < 90:
            # 发布检查预算用完后交还后台，保留正常任务的执行机会。
            async with session_factory() as db, db.begin():
                await finish(db, project_id, token, status="queued", result=None)
            return project_id
        logger.warning("Project compatibility assessment timed out project=%s", project_id)
        async with session_factory() as db, db.begin():
            await finish(db, project_id, token, status="failed", result={"error_code": "assessment_timeout"})
    except Exception:
        logger.exception("Project compatibility assessment failed project=%s", project_id)
        async with session_factory() as db, db.begin():
            await finish(db, project_id, token, status="failed", result={"error_code": "assessment_failed"})
    return project_id


async def prepare_for_publish_check(project_id):
    """Apply pending safe upgrades before taking the publication check fingerprint."""
    try:
        from app.database import AsyncSessionLocal
        from services.project_compatibility_assessment import assess_project_compatibility

        await run_one(AsyncSessionLocal, assess_project_compatibility, project_id=project_id, timeout=3)
    except Exception:
        logger.warning("Compatibility precheck unavailable project=%s", project_id, exc_info=True)
