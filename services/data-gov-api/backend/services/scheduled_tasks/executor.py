"""Adapter from one scheduled run to the existing unified Harness runtime."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from importlib import import_module
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from app.models import AIAgentRun, ArtifactBundle, ArtifactItem, Notification, User
from app.models.ai_runtime import (
    ConversationMessage,
    ConversationSession,
    ConversationTimelineEvent,
)
from app.models.scheduled_task import (
    ScheduledTaskCapacityLease,
    ScheduledTaskPlan,
    ScheduledTaskRun,
)
from app.time_utils import local_now, utc_now
from services.ai_runtime.contracts import EntryEvent
from services.ai_runtime.conversation_titles import (
    apply_immediate_conversation_title as _apply_immediate_conversation_title,
    schedule_conversation_title_for_user_message as _schedule_conversation_title_for_user_message,
)
from services.scheduled_tasks.lifecycle import create_retry_run, finish_run


AGENT_TERMINAL_STATUSES = frozenset(
    {"succeeded", "failed", "timed_out", "cancelled", "waiting_user_input"}
)
RUN_SNAPSHOT_FIELDS = (
    "plan_id",
    "project_id",
    "owner_user_id",
    "name",
    "task_kind",
    "template_key",
    "template_revision",
    "instruction",
    "resource_refs",
    "entry_context",
    "authorized_capabilities",
    "authorization_revision_id",
)


def scheduled_agent_run_recovery_state(
    scheduled_run: ScheduledTaskRun,
    agent_run: AIAgentRun | None,
) -> str:
    if not scheduled_run.conversation_id or not scheduled_run.agent_run_id:
        return "new"
    if agent_run is None:
        return "invalid"
    status = str(agent_run.status or "").strip().lower()
    if status in AGENT_TERMINAL_STATUSES:
        return "terminal"
    if status == "queued" and not agent_run.worker_id and not agent_run.claimed_at:
        return "resume_unclaimed"
    return "active"


def plan_view_from_run_snapshot(
    current_plan: ScheduledTaskPlan,
    run: ScheduledTaskRun,
) -> SimpleNamespace:
    """Return the immutable task intent and authorization bound to one run."""

    snapshot = dict(run.plan_snapshot or {})
    missing = [field for field in RUN_SNAPSHOT_FIELDS if field not in snapshot]
    if missing:
        raise ValueError(f"scheduled run snapshot is incomplete: {', '.join(missing)}")
    expected = {
        "plan_id": str(current_plan.plan_id),
        "project_id": int(run.project_id),
        "owner_user_id": (
            int(run.owner_user_id) if run.owner_user_id is not None else None
        ),
        "authorization_revision_id": run.authorization_revision_id,
    }
    actual = {
        "plan_id": str(snapshot.get("plan_id") or ""),
        "project_id": int(snapshot.get("project_id") or 0),
        "owner_user_id": (
            int(snapshot["owner_user_id"])
            if snapshot.get("owner_user_id") is not None
            else None
        ),
        "authorization_revision_id": snapshot.get("authorization_revision_id"),
    }
    if actual != expected:
        raise ValueError(
            "scheduled run snapshot identity does not match the persisted run"
        )
    return SimpleNamespace(
        id=current_plan.id,
        **{field: snapshot[field] for field in RUN_SNAPSHOT_FIELDS},
    )


def build_scheduled_conversation(plan: ScheduledTaskPlan) -> ConversationSession:
    return ConversationSession(
        conversation_id=f"conv_{uuid4().hex[:12]}",
        project_id=int(plan.project_id),
        module="project_workbench",
        stage="scheduled_task",
        title="新对话",
        status="active",
        owner_user_id=int(plan.owner_user_id),
        related_entity_type="scheduled_task_plan",
        related_entity_id=str(plan.plan_id),
        current_summary=str(plan.instruction),
        last_message_at=local_now(),
        last_accessed_at=local_now(),
    )


def build_scheduled_message(
    *,
    plan: ScheduledTaskPlan,
    run: ScheduledTaskRun,
    conversation: ConversationSession,
) -> ConversationMessage:
    return ConversationMessage(
        message_id=f"msg_{uuid4().hex[:12]}",
        conversation_pk_id=int(conversation.id),
        role="user",
        message_type="plain",
        content=str(plan.instruction),
        structured_payload={
            "scheduled_task": {
                "plan_id": str(plan.plan_id),
                "run_id": str(run.run_id),
                "template_key": str(plan.template_key),
                "resource_refs": list(plan.resource_refs or []),
                "unattended": True,
            }
        },
        created_by=int(plan.owner_user_id),
        created_at=local_now(),
    )


def build_scheduled_entry(
    *,
    plan: ScheduledTaskPlan,
    run: ScheduledTaskRun,
    owner: User,
    conversation: ConversationSession,
    message: ConversationMessage,
    authorization_envelope_id: str,
) -> EntryEvent:
    entry_context = dict(plan.entry_context or {})
    module = str(entry_context.get("module") or "project_workbench")
    stage = str(entry_context.get("stage") or "scheduled_task")
    resource_refs = list(plan.resource_refs or [])
    scheduled_context = {
        "plan_id": str(plan.plan_id),
        "run_id": str(run.run_id),
        "dispatch_token": str(run.dispatch_token),
        "authorization_revision_id": plan.authorization_revision_id,
        "authorization_envelope_id": authorization_envelope_id,
        "authorized_capabilities": list(plan.authorized_capabilities or []),
        "unattended": True,
    }
    return EntryEvent(
        entry_id=f"evt_{uuid4().hex[:12]}",
        conversation_id=str(conversation.conversation_id),
        source_message_id=str(message.message_id),
        project_id=int(plan.project_id),
        user_id=int(owner.id),
        source="scheduled_task",
        module=module,
        stage=stage,
        action=str(plan.template_key),
        content=str(plan.instruction),
        user_input=str(plan.instruction),
        structured_input={
            **entry_context,
            "project_id": int(plan.project_id),
            "module": module,
            "stage": stage,
            "template_key": str(plan.template_key),
            "template_revision": str(plan.template_revision),
            "resource_refs": resource_refs,
            "scheduled_task": scheduled_context,
        },
        page_context={
            "module": "project_workbench",
            "projectId": int(plan.project_id),
            "surface": "scheduled_task",
            "selection": {"resource_refs": resource_refs},
        },
        runtime_options={
            "source_message_id": str(message.message_id),
            "scheduled_plan_id": str(plan.plan_id),
            "scheduled_run_id": str(run.run_id),
            "authorization_revision_id": plan.authorization_revision_id,
            "authorization_envelope_id": authorization_envelope_id,
            "dispatch_token": str(run.dispatch_token),
        },
    )


async def execute_scheduled_run(
    db: AsyncSession,
    *,
    run_id: str,
    dispatch_token: str,
) -> dict[str, Any]:
    run = await db.scalar(
        select(ScheduledTaskRun)
        .where(
            ScheduledTaskRun.run_id == str(run_id),
            ScheduledTaskRun.dispatch_token == str(dispatch_token),
        )
        .with_for_update()
    )
    if run is None:
        raise LookupError(f"scheduled run not found: {run_id}")
    if str(run.status or "") in {
        "succeeded",
        "failed",
        "cancelled",
        "missed",
        "blocked",
        "coalesced",
        "timed_out",
    }:
        return _execution_identity(run)
    agent_run = (
        await db.scalar(
            select(AIAgentRun).where(AIAgentRun.agent_run_id == run.agent_run_id)
        )
        if run.agent_run_id
        else None
    )
    recovery_state = scheduled_agent_run_recovery_state(run, agent_run)
    if recovery_state in {"terminal", "active"}:
        return _execution_identity(run)
    if recovery_state == "invalid":
        raise RuntimeError("scheduled run references a missing AgentRun")
    recovering_unclaimed = recovery_state == "resume_unclaimed"

    if not recovering_unclaimed:
        if run.status not in {"queued", "dispatching"}:
            raise RuntimeError(f"scheduled run cannot execute from status {run.status}")

        claimed_at = utc_now()
        claimed_lease_expires_at = claimed_at + timedelta(
            seconds=max(int(settings.SCHEDULED_TASK_LEASE_SECONDS), 30)
        )
        run.status = "dispatching"
        run.lease_expires_at = claimed_lease_expires_at
        await db.execute(
            update(ScheduledTaskCapacityLease)
            .where(
                ScheduledTaskCapacityLease.run_id == run.id,
                ScheduledTaskCapacityLease.status == "active",
            )
            .values(
                last_heartbeat_at=claimed_at,
                lease_expires_at=claimed_lease_expires_at,
            )
        )

    plan = await db.get(ScheduledTaskPlan, run.plan_id)
    if plan is None:
        raise LookupError("scheduled run plan or owner is missing")

    if (
        recovery_state in {"new", "resume_unclaimed"}
        and utc_now() > run.start_deadline_at
    ):
        await expire_unclaimed_scheduled_run(
            db,
            scheduled_run=run,
            plan=plan,
            agent_run=agent_run,
            now=utc_now(),
        )
        await db.commit()
        return _execution_identity(run)

    if run.cancel_requested_at is not None:
        await finish_scheduled_run_before_harness(
            db,
            scheduled_run=run,
            plan=plan,
            status="cancelled",
            error_code="cancelled_by_user",
            error_summary="运行已在 Harness 启动前取消。",
        )
        return _execution_identity(run)

    try:
        execution_plan = plan_view_from_run_snapshot(plan, run)
    except (TypeError, ValueError) as exc:
        await finish_scheduled_run_before_harness(
            db,
            scheduled_run=run,
            plan=plan,
            status="blocked",
            error_code="run_snapshot_invalid",
            error_summary=str(exc),
        )
        return _execution_identity(run)

    from services.scheduled_tasks.authorization import validate_plan_execution

    decision = await validate_plan_execution(db, execution_plan)
    if not decision.allowed:
        await finish_scheduled_run_before_harness(
            db,
            scheduled_run=run,
            plan=plan,
            status="blocked",
            error_code=decision.code or "execution_authorization_failed",
            error_summary=decision.reason or "任务执行前授权校验未通过。",
        )
        return _execution_identity(run)

    await db.refresh(run)
    if run.cancel_requested_at is not None:
        await finish_scheduled_run_before_harness(
            db,
            scheduled_run=run,
            plan=plan,
            status="cancelled",
            error_code="cancelled_by_user",
            error_summary="运行已在 Harness 启动前取消。",
        )
        return _execution_identity(run)

    owner = await db.get(User, run.owner_user_id)
    if owner is None:
        await finish_scheduled_run_before_harness(
            db,
            scheduled_run=run,
            plan=plan,
            status="blocked",
            error_code="owner_missing",
            error_summary="计划责任人不存在或已被删除。",
        )
        return _execution_identity(run)

    if recovering_unclaimed:
        conversation = await db.scalar(
            select(ConversationSession).where(
                ConversationSession.conversation_id == run.conversation_id
            )
        )
        if conversation is None:
            raise RuntimeError("scheduled run conversation is missing")
        message = await db.scalar(
            select(ConversationMessage).where(
                ConversationMessage.conversation_pk_id == conversation.id,
                ConversationMessage.message_id == run.source_message_id,
            )
        )
        if message is None:
            raise RuntimeError("scheduled run source message is missing")
    else:
        conversation = build_scheduled_conversation(execution_plan)
        db.add(conversation)
        await db.flush()
        message = build_scheduled_message(
            plan=execution_plan,
            run=run,
            conversation=conversation,
        )
        db.add(message)
        await db.flush()
        _apply_immediate_conversation_title(
            conversation,
            user_content=message.content,
            structured_payload=message.structured_payload,
        )

    ai_runtime = import_module("app.api.ai_runtime")
    envelope = await ai_runtime._ensure_authorization_envelope(
        db,
        current_user=owner,
        project_id=execution_plan.project_id,
    )
    entry = build_scheduled_entry(
        plan=execution_plan,
        run=run,
        owner=owner,
        conversation=conversation,
        message=message,
        authorization_envelope_id=envelope.envelope_id,
    )
    if recovering_unclaimed:
        agent_run_id = str(run.agent_run_id)
        entry.entry_id = str(agent_run.turn_id or entry.entry_id)
        entry.runtime_options = {
            **dict(entry.runtime_options or {}),
            "agent_run_id": agent_run_id,
            "root_trace_id": str(run.root_trace_id or agent_run.root_trace_id or ""),
        }
    else:
        agent_run_id = await ai_runtime._ensure_agent_run_for_entry(
            db,
            conversation=conversation,
            entry=entry,
            source_message_id=message.message_id,
        )
        run.conversation_id = conversation.conversation_id
        run.source_message_id = message.message_id
        run.agent_run_id = agent_run_id
        run.root_trace_id = (
            str(entry.runtime_options.get("root_trace_id") or "") or None
        )
    run.status = "running"
    run.started_at = run.started_at or utc_now()
    plan.last_run_id = run.run_id
    plan.last_run_status = "running"
    plan.last_started_at = run.started_at
    conversation.last_execution_status = "running"
    await db.commit()
    await _schedule_conversation_title_for_user_message(
        conversation=conversation,
        user_content=message.content,
        source_message_id=message.message_id,
        structured_payload=message.structured_payload,
    )

    # The worker wrapper is the caller of this adapter. Reuse the existing
    # Harness runner directly so no HTTP or second execution path is created.
    lease_stop = asyncio.Event()
    lease_task = asyncio.create_task(
        _heartbeat_capacity_lease(run.id, lease_stop),
        name=f"scheduled-capacity-lease:{run.run_id}",
    )
    try:
        await ai_runtime._run_harness_background_task(
            conversation_id=conversation.conversation_id,
            source_message_id=message.message_id,
            entry=entry,
            worker_id=f"scheduled:{run.run_id}",
        )
    finally:
        lease_stop.set()
        await lease_task
    return _execution_identity(run)


async def finish_scheduled_run_before_harness(
    db: AsyncSession,
    *,
    scheduled_run: ScheduledTaskRun,
    plan: ScheduledTaskPlan,
    status: str,
    error_code: str,
    error_summary: str,
) -> bool:
    current = utc_now()
    changed = await finish_run(
        db,
        run_id=scheduled_run.run_id,
        status=status,
        now=current,
        error_code=error_code,
        error_summary=error_summary,
    )
    if changed:
        await _release_capacity_lease(db, scheduled_run.id, now=current)
        await db.refresh(scheduled_run)
        _block_enabled_plan_for_run(
            plan,
            scheduled_run=scheduled_run,
            error_code=error_code,
            error_summary=error_summary,
        )
        if plan.last_run_id == scheduled_run.run_id:
            plan.last_run_status = scheduled_run.status
            plan.last_finished_at = scheduled_run.finished_at
    await db.commit()
    return changed


async def expire_unclaimed_scheduled_run(
    db: AsyncSession,
    *,
    scheduled_run: ScheduledTaskRun,
    plan: ScheduledTaskPlan,
    agent_run: AIAgentRun | None,
    now: datetime,
) -> bool:
    if agent_run is not None:
        from services.ai_runtime.run_lifecycle import finish_agent_run
        from services.ai_runtime.trace_lifecycle import finish_trace

        await finish_agent_run(
            db,
            agent_run_id=agent_run.agent_run_id,
            status="timed_out",
            now=now,
            error_code="queue_claim_timeout",
            error_summary="执行窗口结束前没有 Worker 领取本次 Harness 运行。",
        )
        if agent_run.root_trace_id:
            await finish_trace(
                db,
                root_trace_id=agent_run.root_trace_id,
                status="timed_out",
                now=now,
            )
    changed, _retry = await finalize_scheduled_run(
        db,
        scheduled_run=scheduled_run,
        plan=plan,
        status="missed",
        now=now,
        error_code="execution_window_missed",
        error_summary="执行窗口已结束，本次计划未启动。",
    )
    return changed


async def _heartbeat_capacity_lease(
    run_pk: int,
    stop_event: asyncio.Event,
) -> None:
    lease_seconds = max(int(settings.SCHEDULED_TASK_LEASE_SECONDS), 30)
    interval = max(10, min(lease_seconds // 3, 60))
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except asyncio.TimeoutError:
            current = utc_now()
            async with AsyncSessionLocal() as heartbeat_db:
                await heartbeat_db.execute(
                    update(ScheduledTaskCapacityLease)
                    .where(
                        ScheduledTaskCapacityLease.run_id == int(run_pk),
                        ScheduledTaskCapacityLease.status == "active",
                    )
                    .values(
                        last_heartbeat_at=current,
                        lease_expires_at=current + timedelta(seconds=lease_seconds),
                    )
                )
                await heartbeat_db.commit()


async def _release_capacity_lease(
    db: AsyncSession,
    run_pk: int,
    *,
    now: datetime,
) -> None:
    await db.execute(
        update(ScheduledTaskCapacityLease)
        .where(
            ScheduledTaskCapacityLease.run_id == int(run_pk),
            ScheduledTaskCapacityLease.status == "active",
        )
        .values(
            status="released",
            released_at=now,
            last_heartbeat_at=now,
        )
    )


def map_agent_terminal_status(
    status: str,
    error_code: str | None,
    error_summary: str | None,
) -> tuple[str, str | None, str | None]:
    normalized = str(status or "").strip().lower()
    if normalized == "waiting_user_input":
        return (
            "blocked",
            "unattended_input_required",
            "无人值守任务需要用户补充信息，本次运行已阻断。",
        )
    return (
        normalized,
        str(error_code or "").strip() or None,
        str(error_summary or "").strip() or None,
    )


async def reconcile_scheduled_runs(
    db: AsyncSession,
    *,
    run_id: str | None = None,
    now: datetime | None = None,
    limit: int = 100,
) -> dict[str, int]:
    """Project terminal Harness facts back into scheduled runs exactly once."""

    current = now or utc_now()
    statement = (
        select(ScheduledTaskRun, ScheduledTaskPlan, AIAgentRun)
        .join(ScheduledTaskPlan, ScheduledTaskPlan.id == ScheduledTaskRun.plan_id)
        .join(AIAgentRun, AIAgentRun.agent_run_id == ScheduledTaskRun.agent_run_id)
        .where(
            ScheduledTaskRun.status.in_(("queued", "running", "dispatching")),
            AIAgentRun.status.in_(tuple(sorted(AGENT_TERMINAL_STATUSES))),
        )
        .order_by(ScheduledTaskRun.updated_at, ScheduledTaskRun.id)
        .limit(max(1, min(int(limit), 500)))
        .with_for_update(of=ScheduledTaskRun, skip_locked=True)
    )
    if run_id:
        statement = statement.where(ScheduledTaskRun.run_id == str(run_id))
    rows = (await db.execute(statement)).all()
    counts = {"reconciled": 0, "retried": 0, "unchanged": 0}
    for scheduled_run, plan, agent_run in rows:
        status, error_code, error_summary = map_agent_terminal_status(
            agent_run.status,
            agent_run.error_code,
            agent_run.error_summary,
        )
        timeline_payloads = await _timeline_payloads(
            db,
            conversation_id=scheduled_run.conversation_id,
            source_message_id=scheduled_run.source_message_id,
        )
        authorization_violation = scheduled_authorization_violation(timeline_payloads)
        if authorization_violation is not None:
            status = "blocked"
            error_code, error_summary = authorization_violation
        summary = await _latest_assistant_summary(
            db,
            conversation_id=scheduled_run.conversation_id,
            source_message_id=scheduled_run.source_message_id,
        )
        artifact_refs = await _conversation_artifact_refs(
            db,
            conversation_id=scheduled_run.conversation_id,
            source_message_id=scheduled_run.source_message_id,
        )
        changed, retry_child = await finalize_scheduled_run(
            db,
            scheduled_run=scheduled_run,
            plan=plan,
            status=status,
            now=current,
            error_code=error_code,
            error_summary=error_summary,
            result_summary=summary,
            artifact_refs=artifact_refs,
        )
        if not changed:
            counts["unchanged"] += 1
            continue
        counts["reconciled"] += 1
        if retry_child is not None:
            counts["retried"] += 1
    await db.flush()
    return counts


async def finalize_scheduled_run(
    db: AsyncSession,
    *,
    scheduled_run: ScheduledTaskRun,
    plan: ScheduledTaskPlan,
    status: str,
    now: datetime,
    error_code: str | None = None,
    error_summary: str | None = None,
    result_summary: str | None = None,
    artifact_refs: list[dict[str, Any]] | None = None,
) -> tuple[bool, ScheduledTaskRun | None]:
    """Finish once, release capacity, notify, and create a bounded retry."""

    changed = await finish_run(
        db,
        run_id=scheduled_run.run_id,
        status=status,
        now=now,
        error_code=error_code,
        error_summary=error_summary,
        result_summary=result_summary,
        artifact_refs=artifact_refs,
    )
    if not changed:
        return False, None
    await _release_capacity_lease(db, scheduled_run.id, now=now)
    await db.refresh(scheduled_run)
    _block_enabled_plan_for_run(
        plan,
        scheduled_run=scheduled_run,
        error_code=error_code,
        error_summary=error_summary,
    )
    if plan.last_run_id == scheduled_run.run_id:
        plan.last_run_status = scheduled_run.status
        plan.last_finished_at = scheduled_run.finished_at

    retry_child = None
    if scheduled_run.retryable and int(scheduled_run.attempt_count or 0) < int(
        scheduled_run.max_attempts or 1
    ):
        delay_seconds = min(
            5 * (2 ** max(int(scheduled_run.attempt_count or 1) - 1, 0)),
            300,
        )
        retry_at = now + timedelta(seconds=delay_seconds)
        if retry_at <= scheduled_run.start_deadline_at:
            retry_child = await create_retry_run(
                db,
                source_run=scheduled_run,
                now=now,
                next_retry_at=retry_at,
            )
            plan.last_run_id = retry_child.run_id
            plan.last_run_status = retry_child.status

    if scheduled_run.owner_user_id is not None:
        db.add(
            Notification(
                user_id=scheduled_run.owner_user_id,
                type=(
                    "task_complete"
                    if scheduled_run.status == "succeeded"
                    else "task_failed"
                ),
                title=(
                    f"定时任务「{plan.name}」已完成"
                    if scheduled_run.status == "succeeded"
                    else f"定时任务「{plan.name}」未完成"
                ),
                message=(
                    result_summary or error_summary or "本次定时任务运行状态已更新。"
                )[:2000],
                related_type="scheduled_task_run",
                related_id=scheduled_run.id,
                context_data={
                    "project_id": scheduled_run.project_id,
                    "plan_id": plan.plan_id,
                    "run_id": scheduled_run.run_id,
                    "status": scheduled_run.status,
                    "retry_run_id": retry_child.run_id if retry_child else None,
                    "conversation_id": scheduled_run.conversation_id,
                },
                priority="P2" if scheduled_run.status != "succeeded" else "P3",
            )
        )
    await db.flush()
    return True, retry_child


def _block_enabled_plan_for_run(
    plan: ScheduledTaskPlan,
    *,
    scheduled_run: ScheduledTaskRun,
    error_code: str | None,
    error_summary: str | None,
) -> None:
    if scheduled_run.status != "blocked" or plan.status != "enabled":
        return
    plan.status = "blocked"
    plan.blocked_code = str(error_code or "scheduled_run_blocked")[:100]
    plan.blocked_reason = str(error_summary or "定时任务运行已阻断。")[:2000]
    plan.next_run_at = None
    plan.version = int(plan.version or 0) + 1
    plan.updated_at = scheduled_run.finished_at or utc_now()


def scheduled_executor_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return "connection_failed", str(exc) or "执行 Worker 连接暂时中断。"
    return "scheduled_executor_failed", str(exc) or exc.__class__.__name__


async def fail_scheduled_run_execution(
    db: AsyncSession,
    *,
    run_id: str,
    error: Exception,
    now: datetime | None = None,
) -> bool:
    current = now or utc_now()
    row = (
        await db.execute(
            select(ScheduledTaskRun, ScheduledTaskPlan)
            .join(ScheduledTaskPlan, ScheduledTaskPlan.id == ScheduledTaskRun.plan_id)
            .where(ScheduledTaskRun.run_id == str(run_id))
            .with_for_update(of=ScheduledTaskRun)
        )
    ).first()
    if row is None:
        return False
    scheduled_run, plan = row
    code, summary = scheduled_executor_error(error)
    if scheduled_run.conversation_id and scheduled_run.agent_run_id:
        agent_run = await db.scalar(
            select(AIAgentRun).where(
                AIAgentRun.agent_run_id == scheduled_run.agent_run_id
            )
        )
        if (
            agent_run is not None
            and str(agent_run.status or "") not in AGENT_TERMINAL_STATUSES
        ):
            # The Harness watchdog owns a run that was already durably created.
            return False
    changed, _retry = await finalize_scheduled_run(
        db,
        scheduled_run=scheduled_run,
        plan=plan,
        status="failed",
        now=current,
        error_code=code,
        error_summary=summary,
    )
    return changed


def scheduled_authorization_violation(
    events: list[dict[str, Any]],
) -> tuple[str, str] | None:
    for event in events:
        if not isinstance(event, dict):
            continue
        for payload in (
            event,
            event.get("result"),
            event.get("result_payload"),
            (
                (event.get("result") or {}).get("error")
                if isinstance(event.get("result"), dict)
                else None
            ),
            event.get("error"),
        ):
            if not isinstance(payload, dict):
                continue
            error = (
                payload.get("error")
                if isinstance(payload.get("error"), dict)
                else payload
            )
            code = str(error.get("code") or "").strip()
            if code != "turn_authorization_violation":
                continue
            message = str(
                error.get("message")
                or event.get("summary")
                or "定时任务缺少明确的无人值守预授权。"
            ).strip()
            return "scheduled_authorization_missing", message
    return None


async def _timeline_payloads(
    db: AsyncSession,
    *,
    conversation_id: str | None,
    source_message_id: str | None,
) -> list[dict[str, Any]]:
    if not conversation_id:
        return []
    conditions = [
        ConversationTimelineEvent.conversation_id == conversation_id,
    ]
    if source_message_id:
        conditions.append(ConversationTimelineEvent.message_id == source_message_id)
    payloads = (
        (
            await db.execute(
                select(ConversationTimelineEvent.event_data)
                .where(*conditions)
                .order_by(ConversationTimelineEvent.sequence)
                .limit(1000)
            )
        )
        .scalars()
        .all()
    )
    return [item for item in payloads if isinstance(item, dict)]


async def _latest_assistant_summary(
    db: AsyncSession,
    *,
    conversation_id: str | None,
    source_message_id: str | None,
) -> str | None:
    if not conversation_id:
        return None
    conversation = await db.scalar(
        select(ConversationSession).where(
            ConversationSession.conversation_id == conversation_id
        )
    )
    if conversation is None:
        return None
    message = await db.scalar(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_pk_id == conversation.id,
            ConversationMessage.role == "assistant",
        )
        .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
        .limit(1)
    )
    if message is None:
        return None
    structured = (
        message.structured_payload
        if isinstance(message.structured_payload, dict)
        else {}
    )
    return (
        str(
            structured.get("final_summary")
            or structured.get("summary")
            or message.content
            or ""
        ).strip()[:4000]
        or None
    )


async def _conversation_artifact_refs(
    db: AsyncSession,
    *,
    conversation_id: str | None,
    source_message_id: str | None,
) -> list[dict[str, Any]]:
    if not conversation_id:
        return []
    rows = (
        await db.execute(
            select(ArtifactItem, ArtifactBundle)
            .join(ArtifactBundle, ArtifactBundle.id == ArtifactItem.bundle_id)
            .where(
                ArtifactBundle.conversation_id == conversation_id,
                *(
                    [ArtifactBundle.source_message_id == source_message_id]
                    if source_message_id
                    else []
                ),
                ArtifactItem.is_latest.is_(True),
            )
            .order_by(ArtifactItem.created_at, ArtifactItem.id)
        )
    ).all()
    return [
        {
            "artifact_item_id": item.id,
            "bundle_id": bundle.bundle_id,
            "artifact_type": item.artifact_type,
            "mime_type": item.mime_type,
            "summary": item.inline_summary,
        }
        for item, bundle in rows
    ]


def _execution_identity(run: ScheduledTaskRun) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "conversation_id": run.conversation_id,
        "source_message_id": run.source_message_id,
        "agent_run_id": run.agent_run_id,
        "root_trace_id": run.root_trace_id,
        "status": run.status,
    }


__all__ = [
    "build_scheduled_conversation",
    "build_scheduled_entry",
    "build_scheduled_message",
    "execute_scheduled_run",
    "expire_unclaimed_scheduled_run",
    "fail_scheduled_run_execution",
    "finalize_scheduled_run",
    "map_agent_terminal_status",
    "plan_view_from_run_snapshot",
    "reconcile_scheduled_runs",
    "scheduled_agent_run_recovery_state",
    "scheduled_executor_error",
    "scheduled_authorization_violation",
]
