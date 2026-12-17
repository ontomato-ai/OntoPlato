"""Lifecycle operations for platform-owned root Trace facts."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_agent_run import AIAgentRun
from app.models.ai_observability import AITraceIndex
from app.time_utils import utc_now
from services.ai_runtime.run_lifecycle import (
    TERMINAL_STATUSES,
    create_agent_run,
    finish_agent_run,
    get_agent_run,
)


TRACE_TERMINAL_STATUSES = {"succeeded", "failed", "timed_out", "cancelled", "review_failed"}
OBSERVABILITY_STATUSES = {"pending", "available", "degraded", "disabled"}


async def ensure_primary_trace_run(
    session: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
    project_id: Optional[int] = None,
    turn_id: Optional[str] = None,
    execution_id: Optional[str] = None,
    module: Optional[str] = None,
    queue_name: Optional[str] = None,
    execution_mode: str = "background",
    now: Optional[datetime] = None,
    queue_timeout_seconds: int = 1800,
) -> tuple[AITraceIndex, AIAgentRun]:
    """Idempotently create the root Trace and its user-facing primary Agent Run."""
    current_time = now or utc_now()
    trace = await get_trace_by_source(
        session,
        conversation_id=conversation_id,
        source_message_id=source_message_id,
    )
    if trace is None:
        trace = AITraceIndex(
            root_trace_id=f"trace_{uuid4().hex}",
            project_id=project_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            source_message_id=source_message_id,
            execution_id=execution_id or turn_id,
            module=module,
            status="queued",
            observability_status="pending",
            started_at=current_time,
            created_at=current_time,
            updated_at=current_time,
        )
        try:
            async with session.begin_nested():
                session.add(trace)
                await session.flush()
        except IntegrityError:
            trace = await get_trace_by_source(
                session,
                conversation_id=conversation_id,
                source_message_id=source_message_id,
            )
            if trace is None:
                raise

    primary = await create_agent_run(
        session,
        root_trace_id=trace.root_trace_id,
        conversation_id=conversation_id,
        source_message_id=source_message_id,
        project_id=project_id,
        queue_name=queue_name,
        agent_key="primary_harness",
        agent_role="primary",
        display_name="主 Agent",
        execution_mode=execution_mode,
        turn_id=turn_id,
        iteration=0,
        sequence=0,
        can_receive_user_input=True,
        now=current_time,
        queue_timeout_seconds=queue_timeout_seconds,
    )
    return trace, primary


async def get_trace_by_source(
    session: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> Optional[AITraceIndex]:
    result = await session.execute(
        select(AITraceIndex).where(
            AITraceIndex.conversation_id == conversation_id,
            AITraceIndex.source_message_id == source_message_id,
        )
    )
    return result.scalar_one_or_none()


async def finish_trace(
    session: AsyncSession,
    *,
    root_trace_id: str,
    status: str,
    now: Optional[datetime] = None,
) -> bool:
    if status not in TRACE_TERMINAL_STATUSES:
        raise ValueError(f"Unsupported Trace terminal status: {status}")
    current_time = now or utc_now()
    result = await session.execute(
        update(AITraceIndex)
        .where(
            AITraceIndex.root_trace_id == root_trace_id,
            AITraceIndex.status.not_in(TRACE_TERMINAL_STATUSES),
        )
        .values(status=status, completed_at=current_time, updated_at=current_time)
    )
    await session.flush()
    return bool(result.rowcount)


async def mark_trace_running(
    session: AsyncSession,
    *,
    root_trace_id: str,
    now: Optional[datetime] = None,
) -> bool:
    current_time = now or utc_now()
    result = await session.execute(
        update(AITraceIndex)
        .where(
            AITraceIndex.root_trace_id == root_trace_id,
            AITraceIndex.status == "queued",
        )
        .values(status="running", updated_at=current_time)
    )
    await session.flush()
    return bool(result.rowcount)


async def mark_trace_waiting_for_user_input(
    session: AsyncSession,
    *,
    root_trace_id: str,
    now: Optional[datetime] = None,
) -> bool:
    current_time = now or utc_now()
    result = await session.execute(
        update(AITraceIndex)
        .where(
            AITraceIndex.root_trace_id == root_trace_id,
            AITraceIndex.status == "running",
        )
        .values(status="waiting_user_input", updated_at=current_time)
    )
    await session.flush()
    return bool(result.rowcount)


async def requeue_trace_after_user_input(
    session: AsyncSession,
    *,
    root_trace_id: str,
    now: Optional[datetime] = None,
) -> bool:
    current_time = now or utc_now()
    result = await session.execute(
        update(AITraceIndex)
        .where(
            AITraceIndex.root_trace_id == root_trace_id,
            AITraceIndex.status == "waiting_user_input",
        )
        .values(status="queued", completed_at=None, updated_at=current_time)
    )
    await session.flush()
    return bool(result.rowcount)


async def update_trace_observability(
    session: AsyncSession,
    *,
    root_trace_id: str,
    agent_run_id: Optional[str] = None,
    observability_status: str,
    mlflow_trace_id: Optional[str] = None,
    mlflow_span_id: Optional[str] = None,
    span_count_delta: int = 0,
    now: Optional[datetime] = None,
) -> bool:
    """Persist backend trace identity without coupling lifecycle code to MLflow."""
    if observability_status not in OBSERVABILITY_STATUSES:
        raise ValueError(f"Unsupported observability status: {observability_status}")

    current_time = now or utc_now()
    trace_values: dict[str, Any] = {
        "observability_status": observability_status,
        "updated_at": current_time,
    }
    if mlflow_trace_id:
        trace_values["mlflow_trace_id"] = mlflow_trace_id
    if span_count_delta:
        trace_values["span_count"] = AITraceIndex.span_count + int(span_count_delta)

    trace_result = await session.execute(
        update(AITraceIndex)
        .where(AITraceIndex.root_trace_id == root_trace_id)
        .values(**trace_values)
    )
    if trace_result.rowcount and agent_run_id and (mlflow_trace_id or mlflow_span_id):
        run_values: dict[str, Any] = {}
        if mlflow_trace_id:
            run_values["mlflow_trace_id"] = mlflow_trace_id
        if mlflow_span_id:
            run_values["mlflow_span_id"] = mlflow_span_id
        await session.execute(
            update(AIAgentRun)
            .where(AIAgentRun.agent_run_id == agent_run_id)
            .values(**run_values)
        )
    await session.flush()
    return bool(trace_result.rowcount)


async def reconcile_expired_agent_runs(
    session: AsyncSession,
    *,
    now: Optional[datetime] = None,
    first_token_timeout_seconds: int = 300,
    model_idle_timeout_seconds: int = 180,
    tool_idle_timeout_seconds: int = 300,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Close stale runs without relying on a connected browser or live Worker."""
    current_time = now or utc_now()
    result = await session.execute(
        select(AIAgentRun)
        .where(AIAgentRun.status.not_in(TERMINAL_STATUSES))
        .order_by(AIAgentRun.queued_at.asc())
        .limit(max(int(limit or 1), 1))
    )
    closed: list[dict[str, Any]] = []
    for run in result.scalars().all():
        if run.parent_agent_run_id:
            parent = await get_agent_run(
                session,
                agent_run_id=run.parent_agent_run_id,
            )
            if parent is not None and parent.status in TERMINAL_STATUSES:
                parent_error_code = str(parent.error_code or parent.status)
                child_error_code = f"parent_run_{parent_error_code}"
                child_error_summary = (
                    f"主 Agent 已终止，{run.display_name or '子 Agent'} 同步结束："
                    f"{parent.error_summary or '主 Agent 已结束。'}"
                )
                child_changed = await finish_agent_run(
                    session,
                    agent_run_id=run.agent_run_id,
                    status=parent.status,
                    now=current_time,
                    error_code=child_error_code,
                    error_summary=child_error_summary,
                )
                if child_changed:
                    closed.append(
                        _agent_run_terminal_fact(
                            run,
                            status=parent.status,
                            error_code=child_error_code,
                            error_summary=child_error_summary,
                        )
                    )
                continue
            if (
                parent is not None
                and run.execution_mode == "inline"
                and _expired_run_terminal(
                    parent,
                    now=current_time,
                    first_token_timeout_seconds=first_token_timeout_seconds,
                    model_idle_timeout_seconds=model_idle_timeout_seconds,
                    tool_idle_timeout_seconds=tool_idle_timeout_seconds,
                )
                is None
            ):
                continue
        terminal = _expired_run_terminal(
            run,
            now=current_time,
            first_token_timeout_seconds=first_token_timeout_seconds,
            model_idle_timeout_seconds=model_idle_timeout_seconds,
            tool_idle_timeout_seconds=tool_idle_timeout_seconds,
        )
        if terminal is None:
            continue
        status, error_code, error_summary = terminal
        child_result = await session.execute(
            select(AIAgentRun).where(
                AIAgentRun.parent_agent_run_id == run.agent_run_id,
                AIAgentRun.status.not_in(TERMINAL_STATUSES),
            )
        )
        active_children = list(child_result.scalars().all())
        changed = await finish_agent_run(
            session,
            agent_run_id=run.agent_run_id,
            status=status,
            now=current_time,
            error_code=error_code,
            error_summary=error_summary,
        )
        if not changed:
            continue
        if run.parent_agent_run_id is None and run.root_trace_id:
            await finish_trace(
                session,
                root_trace_id=run.root_trace_id,
                status=status,
                now=current_time,
            )
        closed.append(
            _agent_run_terminal_fact(
                run,
                status=status,
                error_code=error_code,
                error_summary=error_summary,
            )
        )
        for child in active_children:
            child_error_code = f"parent_run_{error_code}"
            child_error_summary = (
                f"主 Agent 已终止，{child.display_name or '子 Agent'} 同步结束："
                f"{error_summary}"
            )
            closed.append(
                _agent_run_terminal_fact(
                    child,
                    status=status,
                    error_code=child_error_code,
                    error_summary=child_error_summary,
                )
            )
    return closed


async def reconcile_restarted_worker_agent_runs(
    session: AsyncSession,
    *,
    worker_id: str,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """Close primary runs abandoned by an earlier process of the same Worker."""
    normalized_worker_id = str(worker_id or "").strip()
    if not normalized_worker_id:
        return []
    current_time = now or utc_now()
    result = await session.execute(
        select(AIAgentRun).where(
            AIAgentRun.worker_id == normalized_worker_id,
            AIAgentRun.agent_role == "primary",
            AIAgentRun.parent_agent_run_id.is_(None),
            AIAgentRun.status == "running",
        )
    )
    runs = list(result.scalars().all())
    closed: list[dict[str, Any]] = []
    for run in runs:
        changed = await finish_agent_run(
            session,
            agent_run_id=run.agent_run_id,
            status="failed",
            now=current_time,
            error_code="worker_restarted",
            error_summary="AI Worker 重启，本轮执行中断。",
        )
        if not changed:
            continue
        if run.root_trace_id:
            await finish_trace(
                session,
                root_trace_id=run.root_trace_id,
                status="failed",
                now=current_time,
            )
        closed.append(
            _agent_run_terminal_fact(
                run,
                status="failed",
                error_code="worker_restarted",
                error_summary="AI Worker 重启，本轮执行中断。",
            )
        )
    return closed


def _agent_run_terminal_fact(
    run: AIAgentRun,
    *,
    status: str,
    error_code: str,
    error_summary: str,
) -> dict[str, Any]:
    return {
        "agent_run_id": run.agent_run_id,
        "root_trace_id": run.root_trace_id,
        "parent_agent_run_id": run.parent_agent_run_id,
        "conversation_id": run.conversation_id,
        "source_message_id": run.source_message_id,
        "project_id": run.project_id,
        "agent_key": run.agent_key,
        "agent_role": run.agent_role,
        "display_name": run.display_name,
        "execution_mode": run.execution_mode,
        "celery_task_id": run.celery_task_id,
        "status": status,
        "error_code": error_code,
        "error_summary": error_summary,
    }


async def reconcile_heartbeat_lost_agent_runs(
    session: AsyncSession,
    *,
    now: Optional[datetime] = None,
    stale_seconds: int = 60,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """把**心跳已停**的运行立刻收口（用户 2026-10-21，真机 conv_dc8ee7e4b88a）。

    背景：一次"工具调用中途后端/Worker 被重启"会让 run 卡在 `running` 且再也不会写事件；
    旧逻辑只能等**阶段空闲超时**（`tool_idle_timeout` 默认 300s）或租约过期（默认 360s）才收口，
    这段时间用户在对话里看到的就是"发了消息、永远没有回复"（真机 13:32:14 起工具调用，
    13:32:24 服务重启，直到 13:37:21 才被判死 ⇒ 静默 5 分钟）。

    判据只用心跳：`_keep_agent_run_alive` 每 ~15s 续一次 `last_heartbeat_at`，
    心跳停了就说明执行它的进程已经没了（进程被杀/容器重建），与"工具慢但活着"可区分
    —— 后者心跳照常续，不会被这条误杀。
    """
    current_time = now or utc_now()
    threshold = current_time - timedelta(seconds=max(int(stale_seconds), 30))
    result = await session.execute(
        select(AIAgentRun)
        .where(
            AIAgentRun.status == "running",
            AIAgentRun.last_heartbeat_at.isnot(None),
            AIAgentRun.last_heartbeat_at < threshold,
        )
        .order_by(AIAgentRun.last_heartbeat_at.asc())
        .limit(max(int(limit or 1), 1))
    )
    closed: list[dict[str, Any]] = []
    for run in result.scalars().all():
        error_summary = (
            "AI Worker 心跳已停止（服务重启或进程退出），本轮执行中断，请重试。"
        )
        changed = await finish_agent_run(
            session,
            agent_run_id=run.agent_run_id,
            status="failed",
            now=current_time,
            error_code="worker_heartbeat_lost",
            error_summary=error_summary,
        )
        if changed:
            closed.append(
                _agent_run_terminal_fact(
                    run,
                    status="failed",
                    error_code="worker_heartbeat_lost",
                    error_summary=error_summary,
                )
            )
    return closed


def _expired_run_terminal(
    run: AIAgentRun,
    *,
    now: datetime,
    first_token_timeout_seconds: int,
    model_idle_timeout_seconds: int,
    tool_idle_timeout_seconds: int,
) -> Optional[tuple[str, str, str]]:
    if run.status == "queued" and run.queue_deadline_at and run.queue_deadline_at < now:
        return "timed_out", "queue_claim_timeout", "AI 任务排队超时，未被 Worker 领取。"
    if run.status != "running":
        return None
    if run.deadline_at and run.deadline_at < now:
        return "timed_out", "run_deadline_exceeded", "AI 执行超过整轮时限。"
    if run.lease_expires_at and run.lease_expires_at < now:
        return "failed", "worker_lease_expired", "AI Worker 心跳已过期，本轮执行中断。"

    last_activity = run.last_activity_at or run.claimed_at or run.queued_at
    if str(run.stage or "") == "tool_running" and run.last_heartbeat_at:
        last_activity = max(last_activity, run.last_heartbeat_at) if last_activity else run.last_heartbeat_at
    if not last_activity:
        return None
    # ⚠️ 这张表必须覆盖**所有**能被写进 `aiagentruns.stage` 的运行阶段
    # （写入点：`app/api/ai_runtime.py::_record_run_stage` 的 waiting_first_token/model_streaming/
    # tool_running，以及 observability collector 的 quality_review）。
    # 漏掉一个阶段 = 该阶段的运行永远不会被看门狗按阶段收敛，只能等整轮 deadline（默认 3600s）
    # 或 worker 租约过期——`quality_review` 就是这么漏的（真机：quality_grader_error 8 条）。
    timeout_by_stage = {
        "waiting_first_token": (
            max(int(first_token_timeout_seconds), 1),
            "model_first_token_timeout",
            "模型在限定时间内没有返回首个响应。",
        ),
        "model_streaming": (
            max(int(model_idle_timeout_seconds), 1),
            "model_idle_timeout",
            "模型输出长时间没有进展。",
        ),
        "tool_running": (
            max(int(tool_idle_timeout_seconds), 1),
            "tool_idle_timeout",
            "工具执行长时间没有进展。",
        ),
        # 质检评审是"主 Agent 委派出去、自己等结果"的活：按**无进展**预算收敛，
        # 语义与 tool_running 同类（不是模型连续输出，也不是首段等待）。
        "quality_review": (
            max(int(tool_idle_timeout_seconds), 1),
            "quality_review_idle_timeout",
            "质检评审长时间没有进展。",
        ),
        # 每个 run 认领后就处于 preparing_context（`run_lifecycle.claim_agent_run`），
        # 直到 worker 记下 waiting_first_token。漏掉它 = 认领后卡在上下文准备里的运行
        # 只能等整轮 deadline（默认 3600s）。
        "preparing_context": (
            max(int(tool_idle_timeout_seconds), 1),
            "prepare_context_idle_timeout",
            "上下文准备长时间没有进展。",
        ),
        # finalizing 是**收尾**阶段（终态写入路径），故意不设阶段预算：
        # 由整轮 deadline 兜底，避免收尾写入被看门狗打断。
    }
    stage_timeout = timeout_by_stage.get(str(run.stage or ""))
    if stage_timeout is None:
        return None
    seconds, error_code, error_summary = stage_timeout
    if last_activity + timedelta(seconds=seconds) < now:
        return "timed_out", error_code, error_summary
    return None
