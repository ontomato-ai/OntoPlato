"""Durable lifecycle operations for primary Harness Agent runs.

The database row is deliberately the authority for execution ownership.  Timeline
events remain user-facing history, but workers can only update a run while they
hold the matching ``worker_id`` and ``attempt`` fencing token.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_agent_run import AIAgentRun
from app.time_utils import utc_now


TERMINAL_STATUSES = {"succeeded", "failed", "timed_out", "cancelled"}
WAITING_USER_INPUT_STATUS = "waiting_user_input"
RUNNING_STAGES = {
    "preparing_context",
    "waiting_first_token",
    "model_streaming",
    "tool_running",
    "quality_review",
    "finalizing",
}


async def lock_project_ai_admission(session: AsyncSession, project_id: int) -> None:
    """序列化项目 AI 入队与发布检查的开始、快照提交判定。"""
    await session.execute(select(func.pg_advisory_xact_lock(70126, int(project_id))))


async def create_agent_run(
    session: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
    root_trace_id: Optional[str] = None,
    parent_agent_run_id: Optional[str] = None,
    project_id: Optional[int] = None,
    queue_name: Optional[str] = None,
    agent_key: str = "primary_harness",
    agent_role: str = "primary",
    display_name: Optional[str] = None,
    execution_mode: str = "background",
    turn_id: Optional[str] = None,
    iteration: int = 0,
    sequence: int = 0,
    can_receive_user_input: Optional[bool] = None,
    now: Optional[datetime] = None,
    queue_timeout_seconds: int = 1800,
) -> AIAgentRun:
    """Create one queued Agent Run, idempotently within its root Trace."""
    current_time = now or utc_now()
    resolved_trace_id = root_trace_id or f"trace_{uuid4().hex}"
    existing = await _find_agent_run(
        session,
        root_trace_id=resolved_trace_id if root_trace_id else None,
        conversation_id=conversation_id,
        source_message_id=source_message_id,
        agent_key=agent_key,
        iteration=iteration,
        sequence=sequence,
    )
    if existing is not None:
        return existing

    if project_id is not None and parent_agent_run_id is None:
        await lock_project_ai_admission(session, project_id)
    run = AIAgentRun(
        agent_run_id=f"run_{uuid4().hex}",
        root_trace_id=resolved_trace_id,
        parent_agent_run_id=parent_agent_run_id,
        project_id=project_id,
        conversation_id=conversation_id,
        source_message_id=source_message_id,
        agent_key=agent_key,
        agent_role=agent_role,
        display_name=display_name or _default_agent_display_name(agent_role),
        execution_mode=execution_mode,
        turn_id=turn_id,
        iteration=max(int(iteration or 0), 0),
        sequence=max(int(sequence or 0), 0),
        can_receive_user_input=(agent_role == "primary") if can_receive_user_input is None else bool(can_receive_user_input),
        status="queued",
        stage="queued",
        queue_name=queue_name,
        queued_at=current_time,
        queue_deadline_at=current_time + timedelta(seconds=max(queue_timeout_seconds, 1)),
        last_activity_at=current_time,
    )
    try:
        async with session.begin_nested():
            session.add(run)
            await session.flush()
    except IntegrityError:
        existing = await _find_agent_run(
            session,
            root_trace_id=resolved_trace_id if root_trace_id else None,
            conversation_id=conversation_id,
            source_message_id=source_message_id,
            agent_key=agent_key,
            iteration=iteration,
            sequence=sequence,
        )
        if existing is not None:
            return existing
        raise
    return run


async def get_agent_run(session: AsyncSession, *, agent_run_id: str) -> Optional[AIAgentRun]:
    result = await session.execute(
        select(AIAgentRun).where(AIAgentRun.agent_run_id == agent_run_id)
    )
    return result.scalar_one_or_none()


async def claim_agent_run(
    session: AsyncSession,
    *,
    agent_run_id: str,
    worker_id: str,
    now: Optional[datetime] = None,
    lease_seconds: int = 45,
    run_timeout_seconds: int = 3600,
    attempt: Optional[int] = None,
) -> Optional[AIAgentRun]:
    """Atomically assign a queued run to a worker before it begins execution."""
    current_time = now or utc_now()
    run = await get_agent_run(session, agent_run_id=agent_run_id)
    if run is None or run.status != "queued":
        return None

    claimed_attempt = max(int(attempt or run.attempt or 1), 1)
    result = await session.execute(
        update(AIAgentRun)
        .where(
            AIAgentRun.agent_run_id == agent_run_id,
            AIAgentRun.status == "queued",
            (AIAgentRun.queue_deadline_at.is_(None)) | (AIAgentRun.queue_deadline_at >= current_time),
        )
        .values(
            status="running",
            stage="preparing_context",
            attempt=claimed_attempt,
            worker_id=worker_id,
            claimed_at=current_time,
            last_activity_at=current_time,
            last_heartbeat_at=current_time,
            lease_expires_at=current_time + timedelta(seconds=max(lease_seconds, 1)),
            deadline_at=current_time + timedelta(seconds=max(run_timeout_seconds, 1)),
        )
    )
    if not result.rowcount:
        return None
    await session.flush()
    return await get_agent_run(session, agent_run_id=agent_run_id)


async def assign_agent_run_celery_task(
    session: AsyncSession,
    *,
    agent_run_id: str,
    celery_task_id: str,
    queue_name: Optional[str] = None,
) -> bool:
    """Attach the broker task identity while the dispatched run is still active."""
    values: Dict[str, Any] = {"celery_task_id": celery_task_id}
    if queue_name:
        values["queue_name"] = queue_name
    result = await session.execute(
        update(AIAgentRun)
        .where(
            AIAgentRun.agent_run_id == agent_run_id,
            AIAgentRun.status.not_in(TERMINAL_STATUSES),
        )
        .values(**values)
    )
    await session.flush()
    return bool(result.rowcount)


async def transition_agent_run_stage(
    session: AsyncSession,
    *,
    agent_run_id: str,
    worker_id: str,
    attempt: int,
    stage: str,
    now: Optional[datetime] = None,
    lease_seconds: Optional[int] = None,
) -> bool:
    """Record a visible execution stage only for the worker holding the run."""
    if stage not in RUNNING_STAGES:
        raise ValueError(f"Unsupported running stage: {stage}")
    current_time = now or utc_now()
    values: Dict[str, Any] = {"stage": stage, "last_activity_at": current_time}
    if lease_seconds is not None:
        values["last_heartbeat_at"] = current_time
        values["lease_expires_at"] = current_time + timedelta(seconds=max(int(lease_seconds), 1))
    if stage == "model_streaming":
        values["first_model_token_at"] = current_time
    result = await session.execute(
        update(AIAgentRun)
        .where(
            AIAgentRun.agent_run_id == agent_run_id,
            AIAgentRun.status == "running",
            AIAgentRun.worker_id == worker_id,
            AIAgentRun.attempt == attempt,
        )
        .values(**values)
    )
    await session.flush()
    return bool(result.rowcount)


async def heartbeat_agent_run(
    session: AsyncSession,
    *,
    agent_run_id: str,
    worker_id: str,
    attempt: int,
    now: Optional[datetime] = None,
    lease_seconds: int = 45,
) -> bool:
    """Renew a run lease without allowing a stale worker to revive it."""
    current_time = now or utc_now()
    result = await session.execute(
        update(AIAgentRun)
        .where(
            AIAgentRun.agent_run_id == agent_run_id,
            AIAgentRun.status == "running",
            AIAgentRun.worker_id == worker_id,
            AIAgentRun.attempt == attempt,
            (AIAgentRun.deadline_at.is_(None)) | (AIAgentRun.deadline_at >= current_time),
        )
        .values(
            last_heartbeat_at=current_time,
            lease_expires_at=current_time + timedelta(seconds=max(lease_seconds, 1)),
        )
    )
    await session.flush()
    return bool(result.rowcount)


async def heartbeat_agent_run_tree(
    session: AsyncSession,
    *,
    agent_run_id: str,
    worker_id: str,
    attempt: int,
    now: Optional[datetime] = None,
    lease_seconds: int = 45,
) -> bool:
    """Renew a root run and every inline child owned by the same execution."""
    current_time = now or utc_now()
    renewed = await heartbeat_agent_run(
        session,
        agent_run_id=agent_run_id,
        worker_id=worker_id,
        attempt=attempt,
        now=current_time,
        lease_seconds=lease_seconds,
    )
    if not renewed:
        return False

    run = await get_agent_run(session, agent_run_id=agent_run_id)
    if run is None or not run.root_trace_id:
        return True
    await session.execute(
        update(AIAgentRun)
        .where(
            AIAgentRun.root_trace_id == run.root_trace_id,
            AIAgentRun.parent_agent_run_id.is_not(None),
            AIAgentRun.execution_mode == "inline",
            AIAgentRun.status == "running",
        )
        .values(
            last_heartbeat_at=current_time,
            lease_expires_at=current_time + timedelta(seconds=max(lease_seconds, 1)),
        )
    )
    await session.flush()
    return True


async def suspend_agent_run_for_user_input(
    session: AsyncSession,
    *,
    agent_run_id: str,
    worker_id: str,
    attempt: int,
    now: Optional[datetime] = None,
) -> bool:
    """Release Worker ownership while preserving a resumable logical run."""

    current_time = now or utc_now()
    result = await session.execute(
        update(AIAgentRun)
        .where(
            AIAgentRun.agent_run_id == agent_run_id,
            AIAgentRun.status == "running",
            AIAgentRun.worker_id == worker_id,
            AIAgentRun.attempt == attempt,
        )
        .values(
            status=WAITING_USER_INPUT_STATUS,
            stage=WAITING_USER_INPUT_STATUS,
            last_activity_at=current_time,
            last_heartbeat_at=current_time,
            lease_expires_at=None,
            deadline_at=None,
            queue_deadline_at=None,
        )
    )
    await session.flush()
    return bool(result.rowcount)


async def requeue_agent_run_after_user_input(
    session: AsyncSession,
    *,
    agent_run_id: str,
    now: Optional[datetime] = None,
    queue_timeout_seconds: int = 1800,
) -> Optional[AIAgentRun]:
    """Atomically fence the old Worker and queue the suspended run for resume."""

    project_id = await session.scalar(select(AIAgentRun.project_id).where(AIAgentRun.agent_run_id == agent_run_id))
    if project_id is not None:
        await lock_project_ai_admission(session, project_id)
    current_time = now or utc_now()
    result = await session.execute(
        update(AIAgentRun)
        .where(
            AIAgentRun.agent_run_id == agent_run_id,
            AIAgentRun.status == WAITING_USER_INPUT_STATUS,
        )
        .values(
            status="queued",
            stage="queued",
            attempt=AIAgentRun.attempt + 1,
            worker_id=None,
            celery_task_id=None,
            claimed_at=None,
            queued_at=current_time,
            queue_deadline_at=current_time
            + timedelta(seconds=max(queue_timeout_seconds, 1)),
            last_activity_at=current_time,
            last_heartbeat_at=None,
            lease_expires_at=None,
            deadline_at=None,
            finished_at=None,
            error_code=None,
            error_summary=None,
        )
    )
    if not result.rowcount:
        return None
    await session.flush()
    return await get_agent_run(session, agent_run_id=agent_run_id)


async def finish_agent_run(
    session: AsyncSession,
    *,
    agent_run_id: str,
    status: str,
    worker_id: Optional[str] = None,
    attempt: Optional[int] = None,
    now: Optional[datetime] = None,
    error_code: Optional[str] = None,
    error_summary: Optional[str] = None,
) -> bool:
    """Close a run once. Terminal rows are immutable by design."""
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"Unsupported terminal status: {status}")
    current_time = now or utc_now()
    conditions = [
        AIAgentRun.agent_run_id == agent_run_id,
        AIAgentRun.status.not_in(TERMINAL_STATUSES),
    ]
    if worker_id is not None:
        conditions.append(AIAgentRun.worker_id == worker_id)
    if attempt is not None:
        conditions.append(AIAgentRun.attempt == attempt)
    result = await session.execute(
        update(AIAgentRun)
        .where(*conditions)
        .values(
            status=status,
            stage="finalizing",
            finished_at=current_time,
            last_activity_at=current_time,
            lease_expires_at=current_time,
            error_code=error_code,
            error_summary=error_summary,
        )
    )
    if result.rowcount:
        child_error_code = (
            None
            if status == "succeeded"
            else f"parent_run_{error_code or status}"[:100]
        )
        child_error_summary = (
            None
            if status == "succeeded"
            else (
                "父 Agent 已终止，子 Agent 同步结束："
                f"{error_summary or '父 Agent 已结束。'}"
            )
        )
        await session.execute(
            update(AIAgentRun)
            .where(
                AIAgentRun.parent_agent_run_id == agent_run_id,
                AIAgentRun.status.not_in(TERMINAL_STATUSES),
            )
            .values(
                status=status,
                stage="finalizing",
                finished_at=current_time,
                last_activity_at=current_time,
                lease_expires_at=current_time,
                error_code=child_error_code,
                error_summary=child_error_summary,
            )
        )
    await session.flush()
    return bool(result.rowcount)


async def _find_by_source_message(
    session: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> Optional[AIAgentRun]:
    result = await session.execute(
        select(AIAgentRun).where(
            AIAgentRun.conversation_id == conversation_id,
            AIAgentRun.source_message_id == source_message_id,
        )
    )
    return result.scalar_one_or_none()


async def _find_agent_run(
    session: AsyncSession,
    *,
    root_trace_id: Optional[str],
    conversation_id: str,
    source_message_id: str,
    agent_key: str,
    iteration: int,
    sequence: int,
) -> Optional[AIAgentRun]:
    if root_trace_id:
        result = await session.execute(
            select(AIAgentRun).where(
                AIAgentRun.root_trace_id == root_trace_id,
                AIAgentRun.agent_key == agent_key,
                AIAgentRun.iteration == max(int(iteration or 0), 0),
                AIAgentRun.sequence == max(int(sequence or 0), 0),
            )
        )
        return result.scalar_one_or_none()
    return await _find_by_source_message(
        session,
        conversation_id=conversation_id,
        source_message_id=source_message_id,
    )


def _default_agent_display_name(agent_role: str) -> str:
    return {
        "primary": "主 Agent",
        "quality": "质检 Agent",
        "specialist": "专家 Agent",
        "background": "后台 Agent",
    }.get(str(agent_role or "").strip().lower(), "Agent")


def build_terminal_runtime_events(
    *,
    conversation_id: str,
    source_message_id: str,
    status: str,
    error_code: str,
    error_summary: str,
) -> List[Dict[str, Any]]:
    """Produce a stable user-safe terminal pair for timeout and worker failures."""
    suffix = f"{conversation_id}_{source_message_id}"[:72]
    message = error_summary.strip() or "AI 执行未能完成，请稍后重试。"
    return [
        {
            "event_id": f"evt_agent_run_error_{suffix}",
            "event_type": "error",
            "conversation_id": conversation_id,
            "source_message_id": source_message_id,
            "visibility": "user_safe",
            "status": status,
            "summary": message,
            "error": {"code": error_code, "message": message, "retryable": status != "cancelled"},
            "display": {"title": "执行未完成", "summary": message, "block_kind": "state", "presentation_kind": "state"},
        },
        {
            "event_id": f"evt_agent_run_done_{suffix}",
            "event_type": "done",
            "conversation_id": conversation_id,
            "source_message_id": source_message_id,
            "visibility": "user_safe",
            "status": "ended",
            "execution_status": "ended",
            "summary": message,
            "final_summary": message,
            "error": {"code": error_code, "message": message, "retryable": status != "cancelled"},
        },
    ]
