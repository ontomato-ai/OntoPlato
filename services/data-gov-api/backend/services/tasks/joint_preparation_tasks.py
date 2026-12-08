"""Deliver durable joint extraction jobs after commit, with recovery on the control queue."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import event, or_, select, update

from app.config import settings
from app.time_utils import utc_now
from services.tasks.celery_app import celery_app
from services.tasks.worker_loop import run_on_worker_loop

TASK = "datagov.datasource.prepare_joint_extraction"
RECOVER = "datagov.datasource.recover_joint_extractions"
DISPATCH_GRACE = timedelta(minutes=3)
_PENDING = "joint_preparation_dispatch"
_LISTENING = "joint_preparation_dispatch_hooks"
_outstanding = set()
logger = logging.getLogger(__name__)


def _send(run_id):
    try:
        if celery_app is None:
            raise RuntimeError("Celery is unavailable")
        celery_app.send_task(TASK, args=[run_id], ignore_result=True, retry=False)
    except Exception:
        # The job remains in PostgreSQL. Beat redelivers after the cooldown.
        logger.exception("Unable to enqueue joint preparation run_id=%s", run_id)


def _after_commit(session):
    transaction = session.get_nested_transaction() or session.get_transaction()
    pending = session.info.get(_PENDING, {})
    run_ids = pending.pop(transaction, set())
    if not run_ids:
        return
    if transaction.parent is not None:
        pending.setdefault(transaction.parent, set()).update(run_ids)
        return
    for run_id in run_ids:
        task = asyncio.get_running_loop().create_task(asyncio.to_thread(_send, run_id))
        _outstanding.add(task)
        task.add_done_callback(_outstanding.discard)


def _after_end(session, transaction):
    pending = session.info.get(_PENDING)
    if pending is not None:
        pending.pop(transaction, None)
        if not pending:
            session.info.pop(_PENDING, None)


async def schedule_after_commit(db, run_id):
    from app.models.joint_preparation import JointPreparationRun as Run

    now = utc_now()
    due = (await db.execute(update(Run).where(
        Run.id == run_id, Run.status.in_(["queued", "ready"]),
        or_(Run.last_dispatched_at.is_(None), Run.last_dispatched_at < now - DISPATCH_GRACE),
    ).values(last_dispatched_at=now, updated_at=Run.updated_at).returning(Run.id))).scalar_one_or_none()
    if due is None:
        return
    session = db.sync_session
    transaction = session.get_nested_transaction() or session.get_transaction()
    session.info.setdefault(_PENDING, {}).setdefault(transaction, set()).add(run_id)
    if not session.info.get(_LISTENING):
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_transaction_end", _after_end)
        session.info[_LISTENING] = True


async def recover_preparations():
    from app.database import AsyncSessionLocal
    from app.models.joint_preparation import JointPreparationRun as Run

    now = utc_now()
    async with AsyncSessionLocal() as db, db.begin():
        jobs = (await db.scalars(select(Run.id).where(
            Run.status.in_(["queued", "ready"]), Run.updated_at < now - DISPATCH_GRACE,
            or_(Run.last_dispatched_at.is_(None), Run.last_dispatched_at < now - DISPATCH_GRACE),
        ).order_by(Run.last_dispatched_at.asc().nulls_first(), Run.id)
            .with_for_update(skip_locked=True).limit(50))).all()
        if jobs:
            await db.execute(update(Run).where(Run.id.in_(jobs)).values(last_dispatched_at=now, updated_at=Run.updated_at))
    # End database locks before contacting the broker. A process exit here is recoverable.
    for job in jobs:
        await asyncio.to_thread(_send, job)
    return len(jobs)


if celery_app is not None:
    @celery_app.task(bind=True, name=TASK, acks_late=True, reject_on_worker_lost=True, ignore_result=True)
    def prepare_joint_extraction(self, run_id):
        from services.joint_preparation import run_preparation
        from services.tasks.queue_admission import admission_lease, admission_retry_countdown

        with admission_lease(pool="file-row-materialization", holder=str(self.request.id),
                             limit=int(settings.DATA_WORKER_FILE_ROW_MAX_CONCURRENT)) as granted:
            if not granted:
                raise self.retry(countdown=admission_retry_countdown(self.request.retries), max_retries=None)
            return run_on_worker_loop(run_preparation(run_id))

    @celery_app.task(name=RECOVER, ignore_result=True)
    def recover_joint_extractions():
        return run_on_worker_loop(recover_preparations())
