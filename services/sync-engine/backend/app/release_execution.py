"""Release execution ownership and failure facts shared by workers and sinks."""
from __future__ import annotations

import errno
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import httpx


class ReleaseJobLeaseLost(RuntimeError):
    """The durable release job no longer belongs to this execution attempt."""


_CURRENT_RELEASE: ContextVar[tuple[int | None, int, str] | None] = ContextVar(
    "data_sync_release_execution", default=None
)


@contextmanager
def release_execution_scope(*, job_id: int | None, batch_id: int, worker_id: str | None):
    token = _CURRENT_RELEASE.set((job_id, int(batch_id), str(worker_id or "")))
    try:
        yield
    finally:
        _CURRENT_RELEASE.reset(token)


def assert_current_release_lease(connection_factory) -> None:
    lease = _CURRENT_RELEASE.get()
    if lease is None:
        return
    job_id, batch_id, worker_id = lease
    with connection_factory() as conn:
        if job_id is None:
            row = conn.execute(
                """select b.id from release_batches b where b.id=? and b.status not in ('paused','cancelled')
                   and not exists (select 1 from release_jobs j where j.batch_id=b.id)""",
                (batch_id,),
            ).fetchone()
        else:
            row = conn.execute(
                """select id from release_jobs where id=? and batch_id=?
                   and status='running' and lease_owner=? and lease_until > now()""",
                (int(job_id), batch_id, worker_id),
            ).fetchone()
    if not row:
        raise ReleaseJobLeaseLost(f"发布任务执行所有权已失效：batch_id={batch_id}, job_id={job_id}")


def failure_is_retryable(error: BaseException) -> bool:
    """Use typed transport/SQL failures; data and contract errors are terminal."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        explicit = getattr(current, "retryable", None)
        detail = getattr(current, "detail", None)
        if explicit is None and isinstance(detail, dict):
            explicit = detail.get("retryable")
        if isinstance(explicit, bool):
            return explicit
        if isinstance(current, ReleaseJobLeaseLost):
            return False
        status = getattr(current, "status_code", None)
        if status is None and isinstance(current, httpx.HTTPStatusError):
            status = current.response.status_code
        if status in {408, 429, 502, 503, 504}:
            return True
        if isinstance(status, int) and 400 <= status < 500:
            return False
        if isinstance(current, (httpx.UnsupportedProtocol, httpx.LocalProtocolError)):
            return False
        if isinstance(current, (httpx.TransportError, ConnectionError, TimeoutError)):
            return True
        if isinstance(current, OSError) and current.errno in {
            errno.ECONNREFUSED, errno.ECONNRESET, errno.ECONNABORTED,
            errno.ETIMEDOUT, errno.EPIPE, errno.ENETUNREACH, errno.EHOSTUNREACH,
            10053, 10054, 10060, 10061,
        }:
            return True
        sqlstate = str(getattr(current, "sqlstate", "") or "")
        if sqlstate.startswith("08") or sqlstate in {"40001", "40P01", "53300", "57P01", "57P02", "57P03"}:
            return True
        current = current.__cause__ or current.__context__
    return False


def release_failure_facts(error: BaseException, *, stage: str = "", progress: dict[str, Any] | None = None) -> dict[str, Any]:
    progress = progress or {}
    confirmed = sum(max(0, int(progress.get(key) or 0)) for key in ("objects_written", "relations_written"))
    outcome = str(progress.get("write_outcome") or "")
    target_progress = getattr(error, "target_write_progress", None)
    if isinstance(target_progress, dict) and target_progress.get("commit_unknown"):
        outcome = "commit_unknown"
    if not outcome:
        outcome = "partially_committed" if confirmed else "not_started"
    return {
        "domain": "source" if stage in {"source_prepare", "relation_prepare", "source_write"} else "target" if stage in {"target_connect", "write_objects", "write_relations", "verify_complete"} else "execution",
        "exception_type": type(error).__name__,
        "retryable": failure_is_retryable(error),
        "partial_commit": bool(progress.get("partial_commit") or confirmed),
        "write_outcome": outcome,
    }


def batch_failure_can_retry(results: list[dict[str, Any]], *, partial_failure: str) -> bool:
    failed = [item for item in results if str(item.get("status") or "") == "failed"]
    if not failed:
        return False
    facts = [(item.get("result") or {}).get("failure") or {} for item in failed]
    if not all(item.get("retryable") is True for item in facts):
        return False
    partial = any(
        str(item.get("status") or "") == "completed"
        or (item.get("result") or {}).get("partial_commit")
        or ((item.get("result") or {}).get("failure") or {}).get("partial_commit")
        or ((item.get("result") or {}).get("failure") or {}).get("write_outcome") == "commit_unknown"
        for item in results
    )
    return not partial or partial_failure == "retry"
