"""迁移作业：请求幂等、同事务 outbox 与有界恢复；不读取项目单槽状态。"""
from __future__ import annotations
import hashlib
import json
import uuid
from datetime import timedelta
from sqlalchemy import select, update, text
from sqlalchemy.dialects.postgresql import insert
from app.models.ontology_import_run import OntologyImportRun, OntologyImportOutbox
from app.time_utils import utc_now


async def authorize_import(db, *, user_id, target_project_id=None):
    """从数据库身份复核导入写权限，HTTP 与服务直调共用同一门禁。"""
    from app.models import User
    from app.services.authz import AuthorizationService
    from app.services.authz.constants import ACTIVE_USER_STATUSES
    from app.exceptions import ForbiddenException
    user = await db.get(User, int(user_id))
    if user is None or not user.is_active or user.status not in ACTIVE_USER_STATUSES:
        raise ForbiddenException("导入用户不存在或未启用")
    authz = AuthorizationService(db)
    permissions = ("ontology.edit", "datasource.manage") if target_project_id else ("project.create",)
    for code in permissions:
        if not await authz.has_permission(user=user, permission_code=code,
            scope_type="project" if target_project_id else "system", scope_id=target_project_id):
            raise ForbiddenException(f"缺少权限: {code}")
    return user


class ImportRunConflict(ValueError):
    """同一幂等键被用于不同请求。"""


def request_identity(*, user_id, mode, target_project_id, blob, sections, project_name=None):
    from services.ontology_package.contract import KNOWN_SECTION_KEYS, REQUIRED_SECTION_KEYS
    selected = set(sections or KNOWN_SECTION_KEYS) | set(REQUIRED_SECTION_KEYS)
    selection_hash = hashlib.sha256(json.dumps(sorted(selected), ensure_ascii=False).encode()).hexdigest()
    package_hash = hashlib.sha256(blob).hexdigest()
    identity = dict(user_id=int(user_id), mode=mode, target_project_id=target_project_id,
                    package_hash=package_hash, selection_hash=selection_hash, project_name=str(project_name or "").strip())
    return {**identity, "request_hash": hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()}


async def reserve_import_run(db, *, user_id, idempotency_key, identity):
    """先持久化最小请求身份；相同 key 的业务事务随后由行锁串行。"""
    if not idempotency_key or len(idempotency_key) > 128:
        raise ValueError("Idempotency-Key 必须为 1–128 个字符")
    values = {key: value for key, value in identity.items() if key != "project_name"}
    values.update(id=str(uuid.uuid4()), user_id=int(user_id), idempotency_key=idempotency_key,
                  status="staged", compile_status="pending", result={}, compile_result={})
    await db.execute(insert(OntologyImportRun).values(**values).on_conflict_do_nothing(
        constraint="uq_ontology_import_user_key"))
    await db.commit()
    run = (await db.execute(select(OntologyImportRun).where(
        OntologyImportRun.user_id == int(user_id), OntologyImportRun.idempotency_key == idempotency_key
    ).with_for_update())).scalar_one()
    if run.request_hash != identity["request_hash"]:
        raise ImportRunConflict("此幂等键已绑定另一导入请求，请使用新的 Idempotency-Key")
    return run


async def mark_import_committed(db, run_id, result):
    """由 importer 在业务 commit 前调用，绝不在此提交。"""
    payload = result.to_dict()
    if getattr(result, "_file_stage", None):
        stage = result._file_stage
        payload["file_stage"] = {"run_id": stage.run_id, "project_id": stage.project_id,
                                 "files": list(stage.files), "checksums": dict(stage.checksums)}
    changed = await db.execute(update(OntologyImportRun).where(
        OntologyImportRun.id == str(run_id), OntologyImportRun.status == "staged"
    ).values(project_id=result.project_id, ontology_id=result.ontology_id, status="committed",
             compile_status="pending", result=payload, error=None, updated_at=utc_now()))
    if changed.rowcount != 1:
        raise ImportRunConflict("导入作业不在可提交状态")
    await db.execute(insert(OntologyImportOutbox).values(run_id=str(run_id), status="pending",
        attempts=0, available_at=utc_now()).on_conflict_do_nothing())


def run_payload(run):
    return {**{key: value for key, value in dict(run.result or {}).items() if key != "file_stage"}, "import_run_id": run.id, "status": run.status,
            "mode": run.mode, "project_id": run.project_id, "ontology_id": run.ontology_id,
            "package_hash": run.package_hash, "selection_hash": run.selection_hash,
            "error": run.error, "post_import_compile": {"mode": "durable", "status": run.compile_status,
            "task_id": run.task_id, "summary": dict(run.compile_result or {})}}


async def retry_import_run(db, run):
    if run.status != "needs_action":
        raise ValueError("仅需要处理的作业可重试；排队/执行中的任务由持久队列恢复，导入未提交时请重发原请求")
    # 在行锁内换代，旧 worker 不能覆盖新一代任务回执。
    run.task_id = None
    run.status = "committed"
    run.compile_status = "pending"
    run.error = None
    run.updated_at = utc_now()
    await db.execute(insert(OntologyImportOutbox).values(run_id=run.id, status="pending", attempts=0,
        available_at=utc_now()).on_conflict_do_update(index_elements=["run_id"],
        set_={"status": "pending", "task_id": None, "available_at": utc_now(), "error": None}))
    await db.commit()


async def reconcile_import_runs(db, celery_app, *, limit=50):
    """仅扫描部分索引中的到期 outbox，SKIP LOCKED 支持多调度器。"""
    rows = (await db.execute(select(OntologyImportOutbox).where(
        OntologyImportOutbox.status == "pending", OntologyImportOutbox.available_at <= utc_now()
    ).order_by(OntologyImportOutbox.available_at).limit(min(max(limit, 1), 100)).with_for_update(skip_locked=True))).scalars().all()
    jobs = []
    for row in rows:
        task_id = str(uuid.uuid4())
        row.task_id = task_id
        row.attempts += 1
        row.available_at = utc_now() + timedelta(minutes=30)
        await db.execute(update(OntologyImportRun).where(OntologyImportRun.id == row.run_id).values(
            task_id=task_id, compile_status="queued", updated_at=utc_now()))
        jobs.append((row.run_id, task_id))
    # 必须先持久化任务身份再 send；发送后不写 queued，快 worker 完成不会被覆盖。
    await db.commit()
    from app.config import settings
    for run_id, task_id in jobs:
        try:
            celery_app.send_task("datagov.ontology.package.rebuild_run", args=[run_id], task_id=task_id,
                                 queue=settings.CELERY_TASK_DEFAULT_QUEUE)
        except Exception as exc:
            await db.execute(update(OntologyImportOutbox).where(
                OntologyImportOutbox.run_id == run_id, OntologyImportOutbox.task_id == task_id,
                OntologyImportOutbox.status == "pending").values(error=str(exc)[:1000],
                    available_at=utc_now() + timedelta(seconds=30)))
            await db.commit()
    return len(jobs)


async def execute_import_run(db, *, run_id, task_id):
    """task_id/run_id 双重 CAS；独立 PG 会话锁跨编译服务内部 commit 防止并行重建。"""
    from app.database import engine
    from services.ontology_package import compile_imported_mapping_rules
    async with engine.connect() as lock_connection:
        lock_key = int.from_bytes(hashlib.sha256(str(run_id).encode()).digest()[:8], "big", signed=True)
        locked = (await lock_connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key})).scalar()
        if not locked:
            return {"status": "busy"}
        try:
            changed = await db.execute(update(OntologyImportRun).where(
                OntologyImportRun.id == run_id, OntologyImportRun.task_id == task_id,
                OntologyImportRun.compile_status == "queued").values(compile_status="running", updated_at=utc_now()))
            await db.commit()
            if changed.rowcount != 1:
                return {"status": "stale"}
            run = await db.get(OntologyImportRun, run_id)
            try:
                from services.ontology_package.file_integrity import finalize_import_files
                await finalize_import_files(db, run_id)
                summary = await compile_imported_mapping_rules(db, project_id=run.project_id, ontology_id=run.ontology_id)
            except Exception as exc:
                await db.rollback()
                summary = {"error": str(exc)[:1000]}
            if not summary.get('error'):
                from services.ontology_package.readiness_runtime import refresh_run_readiness
                await refresh_run_readiness(db, run)
            needs_action = bool(summary.get("error") or summary.get("rejected_count") or (run.result or {}).get("needs_refill")
                or any(str(source.get('readiness') or '') not in {'pending_rebuild', 'ready'}
                       for source in (run.result or {}).get('datasource_readiness') or []))
            changed = await db.execute(update(OntologyImportRun).where(
                OntologyImportRun.id == run_id, OntologyImportRun.task_id == task_id,
                OntologyImportRun.compile_status == "running").values(
                status="needs_action" if needs_action else "rebuilt",
                compile_status="failed" if summary.get("error") else "succeeded", compile_result=summary,
                error=str(summary.get("error") or "") or None, updated_at=utc_now()))
            if changed.rowcount:
                await db.execute(update(OntologyImportOutbox).where(
                    OntologyImportOutbox.run_id == run_id, OntologyImportOutbox.task_id == task_id
                ).values(status="done"))
            await db.commit()
            return summary
        finally:
            await lock_connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
