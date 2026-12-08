"""Guarded lifecycle operations for scheduled task plans and runs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scheduled_task import ScheduledTaskPlan, ScheduledTaskRun
from app.time_utils import utc_now


PLAN_LIVE_STATUS_ORDER = ("enabled", "paused", "blocked")
PLAN_LIVE_STATUSES = frozenset(PLAN_LIVE_STATUS_ORDER)
ACTIVE_RUN_STATUSES = frozenset(
    {"scheduled", "dispatching", "queued", "running", "retrying"}
)
TERMINAL_RUN_STATUSES = frozenset(
    {
        "succeeded",
        "failed",
        "cancelled",
        "missed",
        "blocked",
        "coalesced",
        "timed_out",
    }
)
RETRY_SOURCE_STATUSES = frozenset({"failed", "missed", "blocked", "timed_out"})
RETRYABLE_ERROR_CODES = frozenset(
    {
        "rate_limited",
        "service_overloaded",
        "connection_failed",
        "model_first_token_timeout",
        "first_response_timeout",
        "worker_lease_expired",
        "worker_restarted",
        "worker_shutdown",
        "ai_worker_unavailable",
        "queue_claim_timeout",
    }
)


@dataclass(frozen=True)
class CancelRunResult:
    outcome: str


@dataclass(frozen=True)
class RuntimeOutcome:
    status: str
    error_code: str | None
    error_summary: str | None
    retryable: bool


async def pause_plan(
    db: AsyncSession,
    *,
    plan_id: str,
    now: datetime | None = None,
) -> bool:
    current = now or utc_now()
    result = await db.execute(
        update(ScheduledTaskPlan)
        .where(
            ScheduledTaskPlan.plan_id == plan_id,
            ScheduledTaskPlan.status.in_(("enabled", "blocked")),
            ScheduledTaskPlan.deleted_at.is_(None),
        )
        .values(
            status="paused",
            paused_at=current,
            next_run_at=None,
            updated_at=current,
            version=ScheduledTaskPlan.version + 1,
        )
    )
    await db.flush()
    return bool(result.rowcount)


async def resume_plan(
    db: AsyncSession,
    *,
    plan_id: str,
    next_run_at: datetime | None,
    now: datetime | None = None,
) -> bool:
    current = now or utc_now()
    result = await db.execute(
        update(ScheduledTaskPlan)
        .where(
            ScheduledTaskPlan.plan_id == plan_id,
            ScheduledTaskPlan.status.in_(("paused", "blocked")),
            ScheduledTaskPlan.deleted_at.is_(None),
        )
        .values(
            status="enabled",
            blocked_code=None,
            blocked_reason=None,
            paused_at=None,
            next_run_at=next_run_at,
            updated_at=current,
            version=ScheduledTaskPlan.version + 1,
        )
    )
    await db.flush()
    return bool(result.rowcount)


async def block_plan(
    db: AsyncSession,
    *,
    plan_id: str,
    blocked_code: str,
    blocked_reason: str,
    now: datetime | None = None,
) -> bool:
    code = str(blocked_code or "").strip()
    if not code:
        raise ValueError("blocked_code is required")
    current = now or utc_now()
    result = await db.execute(
        update(ScheduledTaskPlan)
        .where(
            ScheduledTaskPlan.plan_id == plan_id,
            ScheduledTaskPlan.status.in_(PLAN_LIVE_STATUS_ORDER),
            ScheduledTaskPlan.deleted_at.is_(None),
        )
        .values(
            status="blocked",
            blocked_code=code[:100],
            blocked_reason=str(blocked_reason or "").strip() or None,
            next_run_at=None,
            updated_at=current,
            version=ScheduledTaskPlan.version + 1,
        )
    )
    await db.flush()
    return bool(result.rowcount)


async def soft_delete_plan(
    db: AsyncSession,
    *,
    plan_id: str,
    now: datetime | None = None,
) -> bool:
    current = now or utc_now()
    result = await db.execute(
        update(ScheduledTaskPlan)
        .where(
            ScheduledTaskPlan.plan_id == plan_id,
            ScheduledTaskPlan.status.in_(PLAN_LIVE_STATUS_ORDER),
            ScheduledTaskPlan.deleted_at.is_(None),
        )
        .values(
            status="deleted",
            deleted_at=current,
            next_run_at=None,
            updated_at=current,
            version=ScheduledTaskPlan.version + 1,
        )
    )
    await db.flush()
    return bool(result.rowcount)


async def cancel_run(
    db: AsyncSession,
    *,
    run_id: str,
    requested_by: int | None,
    now: datetime | None = None,
) -> CancelRunResult:
    current = now or utc_now()
    cancelled = await db.execute(
        update(ScheduledTaskRun)
        .where(
            ScheduledTaskRun.run_id == run_id,
            ScheduledTaskRun.status == "scheduled",
        )
        .values(
            status="cancelled",
            cancel_requested_at=current,
            cancel_requested_by=requested_by,
            finished_at=current,
            retryable=False,
            error_code="cancelled_by_user",
            error_summary="运行已在开始前取消。",
            updated_at=current,
        )
    )
    if cancelled.rowcount:
        await db.flush()
        return CancelRunResult(outcome="cancelled")

    requested = await db.execute(
        update(ScheduledTaskRun)
        .where(
            ScheduledTaskRun.run_id == run_id,
            ScheduledTaskRun.status.in_(
                ("dispatching", "queued", "running", "retrying")
            ),
            ScheduledTaskRun.cancel_requested_at.is_(None),
        )
        .values(
            cancel_requested_at=current,
            cancel_requested_by=requested_by,
            updated_at=current,
        )
    )
    await db.flush()
    return CancelRunResult(
        outcome="cancellation_requested" if requested.rowcount else "unchanged"
    )


async def finish_run(
    db: AsyncSession,
    *,
    run_id: str,
    status: str,
    now: datetime | None = None,
    error_code: str | None = None,
    error_summary: str | None = None,
    result_summary: str | None = None,
    artifact_refs: list[dict[str, Any]] | None = None,
) -> bool:
    outcome = normalize_runtime_outcome(
        status=status,
        error_code=error_code,
        error_summary=error_summary,
    )
    if outcome.status not in TERMINAL_RUN_STATUSES:
        raise ValueError(f"Unsupported terminal status: {outcome.status}")
    current = now or utc_now()
    values: dict[str, Any] = {
        "status": outcome.status,
        "error_code": outcome.error_code,
        "error_summary": outcome.error_summary,
        "retryable": outcome.retryable,
        "result_summary": result_summary,
        "finished_at": current,
        "lease_expires_at": current,
        "updated_at": current,
    }
    if artifact_refs is not None:
        values["artifact_refs"] = list(artifact_refs)
    result = await db.execute(
        update(ScheduledTaskRun)
        .where(
            ScheduledTaskRun.run_id == run_id,
            ScheduledTaskRun.status.not_in(tuple(sorted(TERMINAL_RUN_STATUSES))),
        )
        .values(**values)
    )
    await db.flush()
    return bool(result.rowcount)


async def coalesce_run(
    db: AsyncSession,
    *,
    run_id: str,
    active_run_id: str,
    now: datetime | None = None,
) -> bool:
    current = now or utc_now()
    result = await db.execute(
        update(ScheduledTaskRun)
        .where(
            ScheduledTaskRun.run_id == run_id,
            ScheduledTaskRun.status.in_(("scheduled", "dispatching")),
        )
        .values(
            status="coalesced",
            error_code="overlap_coalesced",
            error_summary=f"上一次运行 {active_run_id} 尚未结束，本次触发已合并。",
            retryable=False,
            finished_at=current,
            updated_at=current,
        )
    )
    await db.flush()
    return bool(result.rowcount)


def next_run_at_after_trigger(
    trigger_kind: str,
    current_next_run_at: datetime | None,
    computed_next_run_at: datetime | None,
) -> datetime | None:
    """Only a scheduled occurrence advances the plan's schedule cursor."""

    if str(trigger_kind or "").strip().lower() != "scheduled":
        return current_next_run_at
    return computed_next_run_at


async def create_retry_run(
    db: AsyncSession,
    *,
    source_run: ScheduledTaskRun,
    now: datetime | None = None,
    next_retry_at: datetime | None = None,
) -> ScheduledTaskRun:
    source_status = str(getattr(source_run, "status", "") or "")
    if source_status not in RETRY_SOURCE_STATUSES:
        raise ValueError(f"Run in status {source_status!r} cannot be retried")
    if source_status in {"failed", "timed_out"} and not bool(
        getattr(source_run, "retryable", False)
    ):
        raise ValueError("Run failure is not retryable")
    current = now or utc_now()
    deadline = getattr(source_run, "start_deadline_at", None)
    ready_at = next_retry_at or current
    if deadline is not None and ready_at > deadline:
        raise ValueError("Run cannot be retried after its execution window")
    attempt_count = max(int(getattr(source_run, "attempt_count", 0) or 0), 0)
    max_attempts = max(int(getattr(source_run, "max_attempts", 1) or 1), 1)
    if attempt_count >= max_attempts:
        raise ValueError("Run retry limit has been reached")
    source_run_id = str(getattr(source_run, "run_id", "") or "")
    child = ScheduledTaskRun(
        run_id=f"srun_{uuid4().hex}",
        plan_id=source_run.plan_id,
        parent_run_id=source_run.id,
        project_id=source_run.project_id,
        owner_user_id=source_run.owner_user_id,
        authorization_revision_id=source_run.authorization_revision_id,
        trigger_kind="retry",
        scheduled_for=current,
        window_opens_at=ready_at,
        start_deadline_at=source_run.start_deadline_at,
        status="retrying" if next_retry_at is not None else "scheduled",
        attempt_count=attempt_count,
        max_attempts=max_attempts,
        next_retry_at=next_retry_at,
        dispatch_token=f"retry:{source_run_id}:{uuid4().hex}",
        plan_snapshot=dict(getattr(source_run, "plan_snapshot", None) or {}),
        artifact_refs=[],
        retryable=False,
        created_at=current,
        updated_at=current,
    )
    db.add(child)
    await db.flush()
    return child


def classify_retryable_error(error_code: str | None) -> bool:
    return str(error_code or "").strip().lower() in RETRYABLE_ERROR_CODES


def normalize_runtime_outcome(
    *,
    status: str,
    error_code: str | None,
    error_summary: str | None,
) -> RuntimeOutcome:
    normalized_status = str(status or "").strip().lower()
    if normalized_status == "waiting_user_input":
        return RuntimeOutcome(
            status="blocked",
            error_code="unattended_input_required",
            error_summary="无人值守任务需要用户补充信息，本次运行已阻断。",
            retryable=False,
        )
    normalized_code = str(error_code or "").strip() or None
    return RuntimeOutcome(
        status=normalized_status,
        error_code=normalized_code,
        error_summary=str(error_summary or "").strip() or None,
        retryable=(
            normalized_status in {"failed", "timed_out"}
            and classify_retryable_error(normalized_code)
        ),
    )


__all__ = [
    "ACTIVE_RUN_STATUSES",
    "CancelRunResult",
    "PLAN_LIVE_STATUS_ORDER",
    "PLAN_LIVE_STATUSES",
    "RETRYABLE_ERROR_CODES",
    "RETRY_SOURCE_STATUSES",
    "RuntimeOutcome",
    "TERMINAL_RUN_STATUSES",
    "block_plan",
    "cancel_run",
    "classify_retryable_error",
    "coalesce_run",
    "create_retry_run",
    "finish_run",
    "next_run_at_after_trigger",
    "normalize_runtime_outcome",
    "pause_plan",
    "resume_plan",
    "soft_delete_plan",
]
