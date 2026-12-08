"""Transactional due-plan materialization and fair capacity dispatch."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Awaitable, Callable, Iterable
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import AIAgentRun
from app.models.scheduled_task import (
    ScheduledTaskCapacityLease,
    ScheduledTaskOutbox,
    ScheduledTaskPlan,
    ScheduledTaskRun,
)
from app.time_utils import utc_now
from services.scheduled_tasks.schedule import ScheduleSpec, next_occurrence


ACTIVE_RUN_STATUSES = frozenset(
    {"scheduled", "dispatching", "queued", "running", "retrying"}
)
TERMINAL_RUN_STATUSES = frozenset(
    {"succeeded", "failed", "cancelled", "missed", "blocked", "coalesced", "timed_out"}
)
AGENT_TERMINAL_STATUSES = frozenset(
    {"succeeded", "failed", "timed_out", "cancelled", "waiting_user_input"}
)
CAPACITY_ADVISORY_LOCK_KEY = 0x444753434150


@dataclass(frozen=True)
class DispatchCandidate:
    key: str
    project_id: int
    owner_user_id: int | None
    scheduled_for: datetime
    start_deadline_at: datetime
    priority: int = 0
    run_pk: int | None = None


@dataclass
class CapacitySnapshot:
    global_active: int = 0
    project_active: dict[int, int] = field(default_factory=dict)
    user_active: dict[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    code: str | None = None
    reason: str | None = None


AuthorizationEvaluator = Callable[
    [AsyncSession, ScheduledTaskPlan],
    Awaitable[AuthorizationDecision],
]


def _candidate_sort_key(
    candidate: DispatchCandidate,
) -> tuple[datetime, int, datetime, str]:
    return (
        candidate.start_deadline_at,
        -int(candidate.priority or 0),
        candidate.scheduled_for,
        candidate.key,
    )


def fair_dispatch_order(
    candidates: Iterable[DispatchCandidate],
) -> list[DispatchCandidate]:
    """Round-robin projects while preserving deadline/priority within each project."""

    grouped: dict[int, deque[DispatchCandidate]] = defaultdict(deque)
    for candidate in sorted(candidates, key=_candidate_sort_key):
        grouped[int(candidate.project_id)].append(candidate)
    project_order = sorted(
        grouped,
        key=lambda project_id: _candidate_sort_key(grouped[project_id][0]),
    )
    ordered: list[DispatchCandidate] = []
    while project_order:
        next_round: list[int] = []
        for project_id in project_order:
            queue = grouped[project_id]
            ordered.append(queue.popleft())
            if queue:
                next_round.append(project_id)
        project_order = next_round
    return ordered


def select_with_capacity(
    ordered: Iterable[DispatchCandidate],
    *,
    capacity: CapacitySnapshot,
    global_limit: int,
    project_limit: int,
    user_limit: int,
) -> list[DispatchCandidate]:
    selected: list[DispatchCandidate] = []
    global_active = max(int(capacity.global_active or 0), 0)
    project_active = defaultdict(int, capacity.project_active or {})
    user_active = defaultdict(int, capacity.user_active or {})
    for candidate in ordered:
        if global_active >= max(int(global_limit), 1):
            break
        if project_active[int(candidate.project_id)] >= max(int(project_limit), 1):
            continue
        if candidate.owner_user_id is not None and user_active[
            int(candidate.owner_user_id)
        ] >= max(int(user_limit), 1):
            continue
        selected.append(candidate)
        global_active += 1
        project_active[int(candidate.project_id)] += 1
        if candidate.owner_user_id is not None:
            user_active[int(candidate.owner_user_id)] += 1
    return selected


class ScheduledTaskDispatcher:
    """Materialize and dispatch due task runs without committing the transaction."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        authorization_evaluator: AuthorizationEvaluator | None = None,
        lease_owner: str = "scheduled-dispatcher",
    ) -> None:
        self.db = db
        self.authorization_evaluator = authorization_evaluator
        self.lease_owner = str(lease_owner or "scheduled-dispatcher")

    async def dispatch_due(
        self,
        *,
        now: datetime | None = None,
        limit: int = 100,
    ) -> dict[str, int]:
        current = now or utc_now()
        bounded_limit = max(1, min(int(limit), 500))
        counts = {
            "materialized": 0,
            "queued": 0,
            "blocked": 0,
            "coalesced": 0,
            "missed": 0,
            "waiting_capacity": 0,
            "recovered": 0,
            "redelivered": 0,
            "retried": 0,
            "lease_deferred": 0,
        }
        await self._acquire_capacity_lock()
        recovery = await self._recover_expired_capacity_leases(current)
        counts.update(recovery)
        materialized = await self._materialize_due_plans(
            current=current,
            limit=bounded_limit,
        )
        for status in materialized:
            counts[status] = counts.get(status, 0) + 1
            counts["materialized"] += 1

        candidates = await self._claim_waiting_runs(
            current=current,
            limit=bounded_limit,
        )
        capacity = await self._capacity_snapshot(current)
        selected = select_with_capacity(
            fair_dispatch_order(candidates),
            capacity=capacity,
            global_limit=settings.SCHEDULED_TASK_GLOBAL_SLOTS,
            project_limit=settings.SCHEDULED_TASK_PROJECT_SLOTS,
            user_limit=settings.SCHEDULED_TASK_USER_SLOTS,
        )
        selected_ids = {candidate.run_pk for candidate in selected}
        counts["waiting_capacity"] = sum(
            1 for candidate in candidates if candidate.run_pk not in selected_ids
        )
        for candidate in selected:
            if candidate.run_pk is None:
                continue
            if await self._queue_run(candidate, current=current):
                counts["queued"] += 1
        await self.db.flush()
        return counts

    async def _materialize_due_plans(
        self,
        *,
        current: datetime,
        limit: int,
    ) -> list[str]:
        plans = (
            (
                await self.db.execute(
                    select(ScheduledTaskPlan)
                    .where(
                        ScheduledTaskPlan.status == "enabled",
                        ScheduledTaskPlan.deleted_at.is_(None),
                        ScheduledTaskPlan.next_run_at.is_not(None),
                        ScheduledTaskPlan.next_run_at <= current,
                    )
                    .order_by(
                        ScheduledTaskPlan.next_run_at,
                        ScheduledTaskPlan.priority.desc(),
                        ScheduledTaskPlan.id,
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        results: list[str] = []
        for plan in plans:
            scheduled_for = plan.next_run_at
            if scheduled_for is None:
                continue
            deadline = _start_deadline(plan, scheduled_for)
            plan.next_run_at = _following_run_at(plan, scheduled_for)
            existing = await self.db.scalar(
                select(ScheduledTaskRun).where(
                    ScheduledTaskRun.plan_id == plan.id,
                    ScheduledTaskRun.scheduled_for == scheduled_for,
                    ScheduledTaskRun.trigger_kind == "scheduled",
                )
            )
            if existing is not None:
                continue
            active = await self.db.scalar(
                select(ScheduledTaskRun.id)
                .where(
                    ScheduledTaskRun.plan_id == plan.id,
                    ScheduledTaskRun.status.in_(ACTIVE_RUN_STATUSES),
                )
                .limit(1)
            )
            if current > deadline:
                status = "missed"
                error_code = "execution_window_missed"
                error_summary = "执行窗口已结束，本次计划未启动。"
            elif active is not None:
                status = "coalesced"
                error_code = "overlap_coalesced"
                error_summary = "上一次运行尚未结束，本次触发已合并。"
            else:
                decision = await self._authorize(plan)
                status = "scheduled" if decision.allowed else "blocked"
                error_code = decision.code
                error_summary = decision.reason
                if not decision.allowed:
                    plan.status = "blocked"
                    plan.blocked_code = decision.code
                    plan.blocked_reason = decision.reason
                    plan.next_run_at = None

            run = ScheduledTaskRun(
                run_id=f"srun_{uuid4().hex}",
                plan_id=plan.id,
                project_id=plan.project_id,
                owner_user_id=plan.owner_user_id,
                authorization_revision_id=plan.authorization_revision_id,
                trigger_kind="scheduled",
                scheduled_for=scheduled_for,
                window_opens_at=scheduled_for,
                start_deadline_at=deadline,
                status=status,
                max_attempts=max(int(plan.max_retries or 0), 0) + 1,
                dispatch_token=f"scheduled:{plan.plan_id}:{scheduled_for.isoformat()}",
                plan_snapshot=build_plan_snapshot(plan),
                error_code=error_code,
                error_summary=error_summary,
                finished_at=current if status in TERMINAL_RUN_STATUSES else None,
            )
            self.db.add(run)
            await self.db.flush()
            plan.last_run_id = run.run_id
            plan.last_run_status = status
            if status in TERMINAL_RUN_STATUSES:
                plan.last_finished_at = current
            results.append(status)
        return results

    async def _authorize(self, plan: ScheduledTaskPlan) -> AuthorizationDecision:
        evaluator = self.authorization_evaluator
        if evaluator is None:
            from services.scheduled_tasks.authorization import validate_plan_execution

            evaluator = validate_plan_execution
        decision = await evaluator(self.db, plan)
        if isinstance(decision, AuthorizationDecision):
            return decision
        return AuthorizationDecision(
            allowed=bool(getattr(decision, "allowed", False)),
            code=getattr(decision, "code", None),
            reason=getattr(decision, "reason", None),
        )

    async def _claim_waiting_runs(
        self,
        *,
        current: datetime,
        limit: int,
    ) -> list[DispatchCandidate]:
        runs = (
            await self.db.execute(
                select(ScheduledTaskRun, ScheduledTaskPlan.priority)
                .join(
                    ScheduledTaskPlan, ScheduledTaskPlan.id == ScheduledTaskRun.plan_id
                )
                .where(
                    ScheduledTaskRun.status.in_(("scheduled", "retrying")),
                    ScheduledTaskRun.window_opens_at <= current,
                    ScheduledTaskRun.start_deadline_at >= current,
                    (
                        ScheduledTaskRun.next_retry_at.is_(None)
                        | (ScheduledTaskRun.next_retry_at <= current)
                    ),
                )
                .order_by(
                    ScheduledTaskRun.start_deadline_at,
                    ScheduledTaskPlan.priority.desc(),
                    ScheduledTaskRun.scheduled_for,
                    ScheduledTaskRun.id,
                )
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        return [
            DispatchCandidate(
                key=run.run_id,
                run_pk=run.id,
                project_id=run.project_id,
                owner_user_id=run.owner_user_id,
                scheduled_for=run.scheduled_for,
                start_deadline_at=run.start_deadline_at,
                priority=int(priority or 0),
            )
            for run, priority in runs
        ]

    async def _acquire_capacity_lock(self) -> None:
        """Serialize quota reads and lease allocation across Dispatcher replicas."""

        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": CAPACITY_ADVISORY_LOCK_KEY},
        )

    async def _capacity_snapshot(self, current: datetime) -> CapacitySnapshot:
        conditions = (
            ScheduledTaskCapacityLease.status == "active",
            ScheduledTaskCapacityLease.lease_expires_at > current,
        )
        global_active = int(
            await self.db.scalar(
                select(func.count(ScheduledTaskCapacityLease.id)).where(*conditions)
            )
            or 0
        )
        project_rows = (
            await self.db.execute(
                select(
                    ScheduledTaskCapacityLease.project_id,
                    func.count(ScheduledTaskCapacityLease.id),
                )
                .where(*conditions)
                .group_by(ScheduledTaskCapacityLease.project_id)
            )
        ).all()
        user_rows = (
            await self.db.execute(
                select(
                    ScheduledTaskCapacityLease.owner_user_id,
                    func.count(ScheduledTaskCapacityLease.id),
                )
                .where(
                    *conditions,
                    ScheduledTaskCapacityLease.owner_user_id.is_not(None),
                )
                .group_by(ScheduledTaskCapacityLease.owner_user_id)
            )
        ).all()
        return CapacitySnapshot(
            global_active=global_active,
            project_active={int(key): int(value) for key, value in project_rows},
            user_active={
                int(key): int(value) for key, value in user_rows if key is not None
            },
        )

    async def _queue_run(
        self,
        candidate: DispatchCandidate,
        *,
        current: datetime,
    ) -> bool:
        run = await self.db.get(ScheduledTaskRun, candidate.run_pk)
        if run is None or run.status not in {"scheduled", "retrying"}:
            return False
        lease_expires_at = current + timedelta(
            seconds=max(int(settings.SCHEDULED_TASK_LEASE_SECONDS), 30)
        )
        run.status = "queued"
        run.queue_name = settings.SCHEDULED_TASK_EXECUTION_QUEUE
        run.lease_owner = self.lease_owner
        run.lease_expires_at = lease_expires_at
        run.attempt_count = int(run.attempt_count or 0) + 1
        lease = ScheduledTaskCapacityLease(
            lease_id=f"slease_{uuid4().hex}",
            run_id=run.id,
            project_id=run.project_id,
            owner_user_id=run.owner_user_id,
            status="active",
            lease_owner=self.lease_owner,
            acquired_at=current,
            last_heartbeat_at=current,
            lease_expires_at=lease_expires_at,
        )
        outbox = ScheduledTaskOutbox(
            event_id=f"sout_{uuid4().hex}",
            dispatch_token=run.dispatch_token,
            run_id=run.id,
            project_id=run.project_id,
            task_name="datagov.scheduled_tasks.execute_run",
            queue_name=settings.SCHEDULED_TASK_EXECUTION_QUEUE,
            payload={"run_id": run.run_id, "dispatch_token": run.dispatch_token},
            status="pending",
            next_attempt_at=current,
            created_at=current,
            updated_at=current,
        )
        self.db.add_all([lease, outbox])
        return True

    async def _recover_expired_capacity_leases(
        self,
        current: datetime,
    ) -> dict[str, int]:
        """Recover only orphaned runs; a live Harness keeps its capacity slot."""

        rows = (
            await self.db.execute(
                select(
                    ScheduledTaskCapacityLease,
                    ScheduledTaskRun,
                    ScheduledTaskPlan,
                    AIAgentRun,
                )
                .join(
                    ScheduledTaskRun,
                    ScheduledTaskRun.id == ScheduledTaskCapacityLease.run_id,
                )
                .join(
                    ScheduledTaskPlan, ScheduledTaskPlan.id == ScheduledTaskRun.plan_id
                )
                .outerjoin(
                    AIAgentRun,
                    AIAgentRun.agent_run_id == ScheduledTaskRun.agent_run_id,
                )
                .where(
                    ScheduledTaskCapacityLease.status == "active",
                    ScheduledTaskCapacityLease.lease_expires_at <= current,
                )
                .order_by(ScheduledTaskCapacityLease.id)
                .with_for_update(
                    of=ScheduledTaskCapacityLease,
                    skip_locked=True,
                )
            )
        ).all()
        counts = {
            "recovered": 0,
            "redelivered": 0,
            "retried": 0,
            "lease_deferred": 0,
        }
        grace = current + timedelta(seconds=30)
        for lease, run, plan, agent_run in rows:
            unclaimed_agent_run = (
                agent_run is not None
                and str(agent_run.status or "") == "queued"
                and not agent_run.worker_id
                and not agent_run.claimed_at
            )
            if (
                agent_run is None or unclaimed_agent_run
            ) and current <= run.start_deadline_at:
                next_expiry = current + timedelta(
                    seconds=max(int(settings.SCHEDULED_TASK_LEASE_SECONDS), 30)
                )
                lease.lease_expires_at = next_expiry
                lease.last_heartbeat_at = current
                run.status = "running" if unclaimed_agent_run else "queued"
                run.lease_expires_at = next_expiry
                await self.db.execute(
                    update(ScheduledTaskOutbox)
                    .where(ScheduledTaskOutbox.run_id == run.id)
                    .values(
                        status="pending",
                        next_attempt_at=current,
                        error_summary=None,
                        updated_at=current,
                    )
                )
                counts["redelivered"] += 1
                continue

            if (
                agent_run is None or unclaimed_agent_run
            ) and current > run.start_deadline_at:
                from services.scheduled_tasks.executor import (
                    expire_unclaimed_scheduled_run,
                )

                changed = await expire_unclaimed_scheduled_run(
                    self.db,
                    scheduled_run=run,
                    plan=plan,
                    agent_run=agent_run,
                    now=current,
                )
                await self.db.execute(
                    update(ScheduledTaskOutbox)
                    .where(ScheduledTaskOutbox.run_id == run.id)
                    .values(status="cancelled", updated_at=current)
                )
                if changed:
                    counts["recovered"] += 1
                continue

            if (
                agent_run is not None
                and str(agent_run.status or "") not in AGENT_TERMINAL_STATUSES
            ):
                # The AI watchdog owns the authoritative worker-liveness decision.
                # Keep the slot fenced until that run becomes terminal.
                agent_deadline = (
                    agent_run.lease_expires_at or agent_run.queue_deadline_at
                )
                lease.lease_expires_at = max(
                    grace,
                    (
                        agent_deadline
                        if agent_deadline and agent_deadline > current
                        else grace
                    ),
                )
                lease.last_heartbeat_at = current
                counts["lease_deferred"] += 1
                continue

            if str(run.status or "") in TERMINAL_RUN_STATUSES:
                lease.status = "released"
                lease.released_at = current
                counts["recovered"] += 1
                continue

            if agent_run is not None:
                # Terminal Agent runs are projected by reconcile_scheduled_runs;
                # retain the lease until that first-terminal-wins path executes.
                lease.lease_expires_at = grace
                counts["lease_deferred"] += 1
                continue

        return counts


async def deliver_pending_outbox(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> dict[str, int]:
    """Deliver committed run messages with deterministic task identities."""

    current = now or utc_now()
    rows = (
        (
            await db.execute(
                select(ScheduledTaskOutbox)
                .where(
                    ScheduledTaskOutbox.status == "pending",
                    ScheduledTaskOutbox.next_attempt_at <= current,
                )
                .order_by(
                    ScheduledTaskOutbox.next_attempt_at,
                    ScheduledTaskOutbox.id,
                )
                .limit(max(1, min(int(limit), 500)))
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    counts = {"claimed": len(rows), "sent": 0, "failed": 0}
    if not rows:
        return counts

    from services.tasks.celery_app import celery_app

    if celery_app is None:
        return {"claimed": len(rows), "sent": 0, "failed": len(rows)}
    for row in rows:
        try:
            result = celery_app.send_task(
                row.task_name,
                kwargs=dict(row.payload or {}),
                task_id=row.dispatch_token,
                queue=row.queue_name,
            )
            row.status = "sent"
            row.celery_task_id = str(getattr(result, "id", "") or row.dispatch_token)
            row.sent_at = current
            row.updated_at = current
            run = await db.get(ScheduledTaskRun, row.run_id)
            if run is not None:
                run.celery_task_id = row.celery_task_id
                run.queue_name = row.queue_name
            counts["sent"] += 1
        except Exception as exc:
            row.attempt_count = int(row.attempt_count or 0) + 1
            delay = min(5 * (2 ** min(row.attempt_count, 6)), 300)
            row.next_attempt_at = current + timedelta(seconds=delay)
            row.error_summary = str(exc)[:2000]
            row.updated_at = current
            counts["failed"] += 1
    await db.flush()
    return counts


def _plan_schedule(plan: ScheduledTaskPlan) -> ScheduleSpec:
    run_at: str | datetime | None = plan.run_at
    if isinstance(run_at, datetime) and run_at.tzinfo is None:
        run_at = (
            run_at.replace(tzinfo=UTC)
            .astimezone(ZoneInfo(plan.timezone))
            .replace(tzinfo=None)
        )
    return ScheduleSpec(
        kind=plan.schedule_kind,
        timezone=plan.timezone,
        local_time=plan.local_time,
        run_at=run_at,
        weekdays=tuple(int(value) for value in (plan.weekdays or [])),
        month_day=plan.month_day,
        cron_expression=plan.cron_expression,
        window_end=plan.window_end_time,
    )


def _following_run_at(
    plan: ScheduledTaskPlan, scheduled_for: datetime
) -> datetime | None:
    occurrence = next_occurrence(
        _plan_schedule(plan),
        after_utc=scheduled_for + timedelta(seconds=1),
    )
    return occurrence.scheduled_for if occurrence else None


def _start_deadline(plan: ScheduledTaskPlan, scheduled_for: datetime) -> datetime:
    local_scheduled = scheduled_for.replace(tzinfo=UTC).astimezone(
        ZoneInfo(plan.timezone)
    )
    hour, minute = (int(value) for value in str(plan.window_end_time).split(":", 1))
    deadline_local = local_scheduled.replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if deadline_local <= local_scheduled:
        deadline_local += timedelta(days=1)
    return deadline_local.astimezone(UTC).replace(tzinfo=None)


def build_plan_snapshot(plan: ScheduledTaskPlan) -> dict[str, object]:
    return {
        "plan_id": plan.plan_id,
        "project_id": plan.project_id,
        "owner_user_id": plan.owner_user_id,
        "name": plan.name,
        "task_kind": plan.task_kind,
        "template_key": plan.template_key,
        "template_revision": plan.template_revision,
        "instruction": plan.instruction,
        "resource_refs": list(plan.resource_refs or []),
        "entry_context": dict(plan.entry_context or {}),
        "authorized_capabilities": list(plan.authorized_capabilities or []),
        "authorization_revision_id": plan.authorization_revision_id,
    }


__all__ = [
    "ACTIVE_RUN_STATUSES",
    "AuthorizationDecision",
    "CAPACITY_ADVISORY_LOCK_KEY",
    "CapacitySnapshot",
    "DispatchCandidate",
    "ScheduledTaskDispatcher",
    "build_plan_snapshot",
    "deliver_pending_outbox",
    "fair_dispatch_order",
    "select_with_capacity",
]
