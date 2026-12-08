from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _decode(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    value = dict(row)
    payload = value.get("payload")
    if isinstance(payload, str):
        try:
            value["payload"] = json.loads(payload)
        except json.JSONDecodeError:
            value["payload"] = {}
    return value


class ReleaseJobQueue:
    def __init__(self, connection_factory: Callable):
        self.connection_factory = connection_factory

    def enqueue(
        self,
        *,
        project_id: int,
        batch_id: int,
        payload: dict[str, Any],
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        now = _now().isoformat()
        attempts = max(1, min(10, int(max_attempts)))
        with self.connection_factory() as conn:
            conn.execute(
                """
                insert into release_jobs
                (project_id,batch_id,status,payload,attempt_count,max_attempts,available_at,created_at,updated_at)
                values (?,?, 'queued', ?,0,?,?,?,?)
                on conflict(batch_id) do update set
                  status=case when release_jobs.status in ('completed','running') then release_jobs.status else 'queued' end,
                  payload=excluded.payload,
                  max_attempts=case when release_jobs.status in ('completed','running') then release_jobs.max_attempts else excluded.max_attempts end,
                  attempt_count=case when release_jobs.status in ('completed','running') then release_jobs.attempt_count else 0 end,
                  available_at=case when release_jobs.status in ('completed','running') then release_jobs.available_at else excluded.available_at end,
                  lease_owner=case when release_jobs.status in ('completed','running') then release_jobs.lease_owner else null end,
                  lease_until=case when release_jobs.status in ('completed','running') then release_jobs.lease_until else null end,
                  started_at=case when release_jobs.status in ('completed','running') then release_jobs.started_at else null end,
                  completed_at=case when release_jobs.status in ('completed','running') then release_jobs.completed_at else null end,
                  error_message=case when release_jobs.status in ('completed','running') then release_jobs.error_message else null end,
                  updated_at=excluded.updated_at
                """,
                (project_id, batch_id, json.dumps(payload or {}, ensure_ascii=False), attempts, now, now, now),
            )
            row = conn.execute("select * from release_jobs where batch_id=?", (batch_id,)).fetchone()
        return _decode(row) or {}

    def claim(self, worker_id: str, *, lease_seconds: int = 60) -> dict[str, Any] | None:
        now = _now()
        lease_until = (now + timedelta(seconds=max(1, int(lease_seconds)))).isoformat()
        with self.connection_factory() as conn:
            row = conn.execute(
                """
                select * from release_jobs
                where attempt_count < max_attempts
                  and available_at <= ?
                  and (status='queued' or (status='running' and lease_until <= ?))
                order by id asc
                for update skip locked
                limit 1
                """,
                (now.isoformat(), now.isoformat()),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                """
                update release_jobs
                set status='running', lease_owner=?, lease_until=?, attempt_count=attempt_count+1,
                    started_at=coalesce(started_at, ?), updated_at=?
                where id=?
                """,
                (worker_id, lease_until, now.isoformat(), now.isoformat(), row["id"]),
            )
            claimed = conn.execute("select * from release_jobs where id=?", (row["id"],)).fetchone()
        return _decode(claimed)

    def complete(self, job_id: int, worker_id: str) -> bool:
        now = _now().isoformat()
        with self.connection_factory() as conn:
            updated = conn.execute(
                """
                update release_jobs
                set status='completed', lease_owner=null, lease_until=null,
                    completed_at=?, updated_at=?
                where id=? and status='running' and lease_owner=? and lease_until > ?
                """,
                (now, now, job_id, str(worker_id), now),
            )
        return updated.rowcount > 0

    def renew(self, job_id: int, worker_id: str, *, lease_seconds: int = 60) -> bool:
        now = _now()
        lease_until = (now + timedelta(seconds=max(1, int(lease_seconds)))).isoformat()
        with self.connection_factory() as conn:
            updated = conn.execute(
                """
                update release_jobs
                set lease_until=?, updated_at=?
                where id=? and status='running' and lease_owner=? and lease_until > ?
                """,
                (lease_until, now.isoformat(), job_id, worker_id, now.isoformat()),
            )
        return updated.rowcount > 0

    def reconcile_exhausted_leases(self) -> int:
        """Finish crashed final attempts; they cannot be claimed again."""
        now = _now().isoformat()
        message = "发布执行租约已过期且重试次数耗尽，请查看目标部分提交情况后重试。"
        count = 0
        with self.connection_factory() as conn:
            rows = conn.execute(
                """select id,batch_id from release_jobs where status='running'
                   and (lease_until is null or lease_until<=?) and attempt_count>=max_attempts""",
                (now,),
            ).fetchall()
            for row in rows:
                # Use the same batch -> job lock order as pause/cancel. The
                # conditional update also fences concurrent reapers/renewals.
                conn.execute("select id from release_batches where id=? for update", (row["batch_id"],)).fetchone()
                changed = conn.execute(
                    """update release_jobs set status='failed',error_message=?,lease_owner=null,
                       lease_until=null,completed_at=?,updated_at=? where id=? and status='running'
                       and (lease_until is null or lease_until<=?) and attempt_count>=max_attempts""",
                    (message, now, now, row["id"], now),
                )
                if changed.rowcount <= 0:
                    continue
                conn.execute(
                    """update release_tasks set status='failed',progress_percent=100,error_message=coalesce(error_message,?),
                       completed_at=coalesce(completed_at,?),updated_at=?
                       where batch_id=? and status in ('pending','queued','running')""",
                    (message, now, now, row["batch_id"]),
                )
                conn.execute(
                    """update release_batches set status='failed',progress_percent=100,error_message=coalesce(error_message,?),
                       completed_at=coalesce(completed_at,?),updated_at=?
                       where id=? and status in ('pending','queued','running')""",
                    (message, now, now, row["batch_id"]),
                )
                conn.execute(
                    """update class_progress set status='failed',error_message=coalesce(error_message,?),updated_at=?
                       where release_batch_id=? and status in ('pending','queued','running')""",
                    (message, now, row["batch_id"]),
                )
                count += 1
        return count

    def append_event(
        self,
        *,
        project_id: int,
        batch_id: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        with self.connection_factory() as conn:
            # Serialize sequence allocation against the batch row.  A max()+1
            # read alone is racy when multiple worker slots append events for
            # the same release concurrently.
            if batch_id is not None:
                conn.execute(
                    "select id from release_batches where id=? for update",
                    (batch_id,),
                ).fetchone()
            row = conn.execute(
                "select coalesce(max(sequence_no),0)+1 as next_sequence from sync_event_outbox where release_batch_id=?",
                (batch_id,),
            ).fetchone()
            sequence_no = int(row["next_sequence"] if row else 1)
            cursor = conn.execute(
                """
                insert into sync_event_outbox
                (project_id,release_batch_id,event_type,sequence_no,payload,created_at)
                values (?,?,?,?,?::jsonb,?)
                """,
                (
                    project_id,
                    batch_id,
                    event_type,
                    sequence_no,
                    json.dumps(payload or {}, ensure_ascii=False),
                    _now().isoformat(),
                ),
            )
            event = conn.execute("select * from sync_event_outbox where id=?", (cursor.lastrowid,)).fetchone()
        return _decode(event) or {}

    def fail(
        self,
        job_id: int,
        error: str,
        worker_id: str,
        *,
        retry_delay_seconds: int = 5,
        retryable: bool = True,
    ) -> bool:
        now = _now()
        with self.connection_factory() as conn:
            row = conn.execute(
                """
                select attempt_count,max_attempts
                from release_jobs
                where id=? and status='running' and lease_owner=? and lease_until > ?
                for update
                """,
                (job_id, str(worker_id), now.isoformat()),
            ).fetchone()
            if not row:
                return False
            terminal = not retryable or int(row["attempt_count"] or 0) >= int(row["max_attempts"] or 0)
            updated = conn.execute(
                """
                update release_jobs set status=?, error_message=?, lease_owner=null, lease_until=null,
                    available_at=?, completed_at=?, updated_at=?
                where id=? and status='running' and lease_owner=? and lease_until > ?
                """,
                (
                    "failed" if terminal else "queued",
                    str(error)[:2000],
                    (now + timedelta(seconds=max(0, retry_delay_seconds))).isoformat(),
                    now.isoformat() if terminal else None,
                    now.isoformat(),
                    job_id,
                    str(worker_id),
                    now.isoformat(),
                ),
            )
        return updated.rowcount > 0
