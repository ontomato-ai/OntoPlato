"""MQL 导入持久化执行与断点续传 worker。

复用 manual_export 的 lease 模式做并发安全，但更简单（MQL 语句幂等，断点续传天然安全）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.config import settings
from app.mql_import.parser import MQLStatement
from app.persistence.records import row_to_dict
from app.persistence.runtime import postgres_db_conn

logger = logging.getLogger(__name__)
_MQL_IMPORT_LEASE_SECONDS = 1800


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── 记录 CRUD ──

def create_record(
    *,
    project_id: int,
    target_id: int | None,
    mql_text: str,
    statements: list[MQLStatement],
) -> int:
    ts = _now_iso()
    statements_json = json.dumps([asdict(item) for item in statements], ensure_ascii=False)
    with postgres_db_conn() as conn:
        row = conn.execute(
            """
            insert into mql_import_records
            (project_id,target_id,status,progress_percent,mql_text,statements_json,last_success_index,result_json,created_at,updated_at)
            values (?,?,'queued',0,?,?,0,'{}',?,?)
            """,
            (project_id, target_id, mql_text, statements_json, ts, ts),
        ).fetchone()
    return int(row["id"])


def get_record(record_id: int, project_id: int) -> dict[str, Any] | None:
    with postgres_db_conn() as conn:
        row = conn.execute(
            "select * from mql_import_records where id=? and project_id=?",
            (record_id, project_id),
        ).fetchone()
    return row_to_dict(row) if row else None


def list_records(project_id: int, limit: int = 50) -> list[dict[str, Any]]:
    with postgres_db_conn() as conn:
        rows = conn.execute(
            "select * from mql_import_records where project_id=? order by id desc limit ?",
            (project_id, limit),
        ).fetchall()
    return [row_to_dict(r) for r in rows]


def _renew_lease(record_id: int, worker_id: str) -> bool:
    lease_until = (
        datetime.now(timezone.utc)
        + timedelta(seconds=max(1, int(_MQL_IMPORT_LEASE_SECONDS)))
    ).isoformat()
    with postgres_db_conn() as conn:
        updated = conn.execute(
            """
            update mql_import_records
            set lease_until=?, updated_at=?
            where id=? and status='running' and lease_owner=?
            """,
            (lease_until, _now_iso(), int(record_id), str(worker_id)),
        )
    return updated.rowcount > 0


def update_progress(record_id: int, worker_id: str, last_success_index: int, progress_percent: int) -> None:
    progress = max(0, min(99, int(progress_percent)))
    with postgres_db_conn() as conn:
        conn.execute(
            """
            update mql_import_records
            set last_success_index=?, progress_percent=greatest(progress_percent, ?), updated_at=?
            where id=? and status='running' and lease_owner=?
            """,
            (int(last_success_index), progress, _now_iso(), int(record_id), str(worker_id)),
        )


def complete_record(
    record_id: int,
    worker_id: str,
    *,
    succeeded: int,
    failed: int,
    timeout_recovered: int,
    timeout_unconfirmed: int,
    errors: list[dict[str, str]],
    total: int,
) -> None:
    ts = _now_iso()
    status = "completed" if failed == 0 else "failed"
    first_error = (errors[0].get("error") if errors else None) if status == "failed" else None
    result_json = json.dumps(
        {
            "succeeded": succeeded,
            "failed": failed,
            "timeout_recovered": timeout_recovered,
            "timeout_unconfirmed": timeout_unconfirmed,
            "errors": errors,
            "total": total,
        },
        ensure_ascii=False,
    )
    with postgres_db_conn() as conn:
        conn.execute(
            """
            update mql_import_records
            set status=?, progress_percent=100, result_json=?, error_message=?,
                completed_at=?, lease_owner=null, lease_until=null, updated_at=?
            where id=? and status='running' and lease_owner=?
            """,
            (status, result_json, first_error, ts, ts, int(record_id), str(worker_id)),
        )


# ── 恢复 ──

def recover_interrupted_mql_imports() -> None:
    """启动时把 lease 过期的 running 记录重置为 queued，供 worker 重新领取。"""
    with postgres_db_conn() as conn:
        conn.execute(
            """
            update mql_import_records
            set status='queued', lease_owner=null, lease_until=null, updated_at=?
            where status='running' and (lease_until is null or lease_until <= now())
            """,
            (_now_iso(),),
        )


# ── Worker ──

def _claim_mql_import(worker_id: str) -> dict[str, Any] | None:
    timestamp = _now_iso()
    lease_until = (
        datetime.now(timezone.utc)
        + timedelta(seconds=max(1, int(_MQL_IMPORT_LEASE_SECONDS)))
    ).isoformat()
    with postgres_db_conn() as conn:
        row = conn.execute(
            """
            select * from mql_import_records
            where status='queued'
               or (status='running' and (lease_until is null or lease_until <= now()))
            order by id
            for update skip locked
            limit 1
            """
        ).fetchone()
        if not row:
            return None
        conn.execute(
            """
            update mql_import_records
            set status='running', progress_percent=0, started_at=coalesce(started_at, ?),
                completed_at=null, error_message=null,
                lease_owner=?, lease_until=?, updated_at=?
            where id=?
            """,
            (timestamp, str(worker_id), lease_until, timestamp, row["id"]),
        )
        claimed = conn.execute(
            "select * from mql_import_records where id=?",
            (row["id"],),
        ).fetchone()
    return row_to_dict(claimed) if claimed else None


async def _execute_claimed(record: dict[str, Any], *, worker_id: str) -> None:
    from app.main import get_project_m3_target, get_target_detail
    from app.mql_import.executor import MQLImportExecutor

    record_id = int(record["id"])
    project_id = int(record["project_id"])
    target_id = record.get("target_id")
    target = get_target_detail(project_id, int(target_id)) if target_id else None
    if not target:
        target = get_project_m3_target(project_id)
    if not target:
        raise RuntimeError("当前项目没有可用的 ONN/M3 目标")

    statements_raw = record.get("statements_json") or "[]"
    items = json.loads(statements_raw) if isinstance(statements_raw, str) else statements_raw
    statements = [MQLStatement(**item) for item in items] if isinstance(items, list) else []
    last_success_index = int(record.get("last_success_index") or 0)
    remaining = statements[last_success_index:]
    total = len(statements)

    executor = MQLImportExecutor(target, fail_fast=False)

    def progress(done: int, _total: int) -> None:
        idx = last_success_index + done
        pct = min(99, int(idx * 100 / total)) if total else 0
        # 每完成 50 条或最后一批时更新断点并续 lease。
        if done % 50 == 0 or done == len(remaining):
            try:
                update_progress(record_id, worker_id, idx, pct)
                _renew_lease(record_id, worker_id)
            except Exception:
                logger.exception("mql import progress persist failed: record_id=%s", record_id)

    result = await executor.run(remaining, progress_callback=progress)
    complete_record(
        record_id,
        worker_id,
        succeeded=result["succeeded"],
        failed=result["failed"],
        timeout_recovered=result.get("timeout_recovered", 0),
        timeout_unconfirmed=result.get("timeout_unconfirmed", 0),
        errors=result.get("errors", []),
        total=total,
    )


def _requeue_mql_import(record_id: int, worker_id: str) -> None:
    with postgres_db_conn() as conn:
        conn.execute(
            """
            update mql_import_records
            set status='queued', lease_owner=null, lease_until=null, updated_at=?
            where id=? and status='running' and lease_owner=?
            """,
            (_now_iso(), int(record_id), str(worker_id)),
        )


async def _process_claimed(record: dict[str, Any], *, worker_id: str) -> None:
    record_id = int(record["id"])
    try:
        await _execute_claimed(record, worker_id=worker_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("mql import task %s failed", record_id)
        ts = _now_iso()
        with postgres_db_conn() as conn:
            conn.execute(
                """
                update mql_import_records
                set status='failed', progress_percent=100, error_message=?,
                    completed_at=?, lease_owner=null, lease_until=null, updated_at=?
                where id=? and status='running' and lease_owner=?
                """,
                (str(exc)[:2000], ts, ts, record_id, str(worker_id)),
            )


async def _mql_import_slot_worker(slot_id: int) -> None:
    worker_id = f"mql-import-worker-{slot_id}-{uuid4().hex[:12]}"
    while True:
        try:
            record = await asyncio.to_thread(_claim_mql_import, worker_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("mql import slot %s failed while claiming a task", slot_id)
            await asyncio.sleep(max(0.2, float(settings.RELEASE_WORKER_POLL_SECONDS or 0.5)))
            continue

        if not record:
            await asyncio.sleep(max(0.2, float(settings.RELEASE_WORKER_POLL_SECONDS or 0.5)))
            continue

        try:
            await _process_claimed(record, worker_id=worker_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("mql import task %s escaped its failure handler", record["id"])
            try:
                await asyncio.to_thread(
                    _requeue_mql_import,
                    int(record["id"]),
                    worker_id,
                )
            except Exception:
                logger.exception("mql import task %s could not be requeued", record["id"])


async def mql_import_worker() -> None:
    max_slots = max(1, int(getattr(settings, "MQL_IMPORT_MAX_WORKER_CONCURRENCY", 2) or 2))
    slots = [
        asyncio.create_task(_mql_import_slot_worker(slot_id))
        for slot_id in range(max_slots)
    ]
    try:
        await asyncio.gather(*slots)
    finally:
        for task in slots:
            task.cancel()
        if slots:
            await asyncio.gather(*slots, return_exceptions=True)


__all__ = [
    "create_record",
    "get_record",
    "list_records",
    "mql_import_worker",
    "recover_interrupted_mql_imports",
]
