"""在关系写入提交后，后台复用现有来源校验并保存证据。"""
from __future__ import annotations

import logging
from collections import defaultdict

from sqlalchemy import event
from sqlalchemy.orm import Session

from services.tasks.celery_app import celery_app
from services.tasks.worker_loop import run_on_worker_loop

logger = logging.getLogger(__name__)
TASK_NAME = "datagov.ontology.relationship.validate_after_write"
_PENDING = "relationship_validation_after_commit"
_LISTENING = "relationship_validation_commit_events"


def _dispatch_batch(project_id: int, ontology_id: int, relationship_ids: set[int]) -> None:
    if celery_app is None:
        logger.warning("关系后台校验不可用：project=%s ontology=%s", project_id, ontology_id)
        return
    for relationship_id in sorted(relationship_ids):
        try:
            celery_app.send_task(
                TASK_NAME, args=[relationship_id], ignore_result=True,
                retry_policy={"max_retries": 1, "interval_start": 0, "interval_step": 0},
            )
        except Exception:
            # 事务已提交，发布失败不能让调用方误以为关系写入被回滚。
            logger.exception("关系后台校验提交失败：project=%s ontology=%s relationship=%s",
                             project_id, ontology_id, relationship_id)


def _on_commit(session: Session) -> None:
    pending = session.info.get(_PENDING, {})
    transaction = session.get_nested_transaction() or session.get_transaction()
    batches = pending.pop(transaction, {})
    if not batches:
        return
    if transaction.parent is not None:
        parent_batches = pending.setdefault(transaction.parent, defaultdict(set))
        for scope, relationship_ids in batches.items():
            parent_batches[scope].update(relationship_ids)
        return
    for (project_id, ontology_id), relationship_ids in batches.items():
        _dispatch_batch(project_id, ontology_id, relationship_ids)


def _on_transaction_end(session: Session, transaction) -> None:
    pending = session.info.get(_PENDING)
    if pending is not None:
        pending.pop(transaction, None)
        if not pending:
            session.info.pop(_PENDING, None)


def enqueue_relationship_validation_after_commit(db, *, project_id: int, ontology_id: int,
                                                 relationship_ids: set[int]) -> None:
    session = getattr(db, "sync_session", None)
    if not isinstance(session, Session) or not relationship_ids:
        return
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is None:
        return
    pending = session.info.setdefault(_PENDING, {})
    batches = pending.setdefault(transaction, defaultdict(set))
    batches[(project_id, ontology_id)].update(relationship_ids)
    if not session.info.get(_LISTENING):
        event.listen(session, "after_commit", _on_commit)
        event.listen(session, "after_transaction_end", _on_transaction_end)
        session.info[_LISTENING] = True


RECOVERY_TASK_NAME = 'datagov.ontology.relationship.recover_validation_jobs'


if celery_app is not None:
    @celery_app.task(name=TASK_NAME, acks_late=True, reject_on_worker_lost=True,
                     soft_time_limit=7230, time_limit=7260)
    def validate_relationship_after_write(job_id: int, *legacy_args: int) -> dict:
        from services.relationship_validation_jobs import run_relationship_validation_job

        if legacy_args:
            return {'status': 'ignored'}  # 滚动升级之前的无持久化消息
        return run_on_worker_loop(run_relationship_validation_job(job_id))

    @celery_app.task(name=RECOVERY_TASK_NAME, ignore_result=True)
    def recover_validation_jobs() -> None:
        from services.relationship_validation_jobs import recover_relationship_validation_jobs, review_saved_relationships

        for job_id in run_on_worker_loop(recover_relationship_validation_jobs()):
            _dispatch_batch(0, 0, {job_id})
        run_on_worker_loop(review_saved_relationships())
