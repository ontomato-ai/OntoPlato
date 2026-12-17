"""Periodic reconciliation for Agent Runs that lost their execution owner."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from services.ai_runtime.api_module_loader import load_ai_runtime_api_module
from services.ai_runtime.contracts import EntryEvent
from services.ai_runtime.trace_lifecycle import (
    reconcile_expired_agent_runs,
    reconcile_heartbeat_lost_agent_runs,
    reconcile_restarted_worker_agent_runs,
)
from services.ai_runtime.runtime_policy import get_runtime_policy
from services.knowledge_job_lifecycle import reconcile_stalled_knowledge_extraction_jobs


logger = logging.getLogger(__name__)
PersistFailure = Callable[[dict[str, Any]], Awaitable[None]]


async def run_watchdog_once(
    session: AsyncSession,
    *,
    now: Optional[datetime] = None,
    persist_failure: Optional[PersistFailure] = None,
) -> list[dict[str, Any]]:
    policy = await get_runtime_policy(session)
    closed = await reconcile_expired_agent_runs(
        session,
        now=now,
        first_token_timeout_seconds=policy["model_first_token_timeout_seconds"],
        model_idle_timeout_seconds=policy["model_idle_timeout_seconds"],
        tool_idle_timeout_seconds=policy["tool_idle_timeout_seconds"],
    )
    # 用户 2026-10-21（真机 conv_dc8ee7e4b88a）：工具执行中途后端/Worker 被重启时，
    # 旧逻辑只能等阶段空闲超时（默认 300s）才收口 ⇒ 用户看到"发了消息永远没有回复"。
    # 心跳（每 ~15s 续一次）一停就说明执行进程没了，用它先把这类孤儿立刻收口；
    # 收口后 `_persist_terminal_events` 会把失败写进时间线并**重排被注入的消息**。
    heartbeat_grace_seconds = max(int(settings.AI_RUNTIME_WORKER_HEARTBEAT_TTL_SECONDS) * 6, 180)
    # 2026-10-27 真机：收尾（finalizing）会一次性写上百条记忆（每条一次向量嵌入），期间没有心跳；
    # 90s 宽限期一到就被判「Worker 心跳已停止」并终止任务（重试同样卡在 finalizing）。放宽到 180s。
    closed.extend(
        await reconcile_heartbeat_lost_agent_runs(
            session,
            now=now,
            stale_seconds=heartbeat_grace_seconds,
        )
    )
    # 会话已终止但任务记录仍挂在未完成态的知识提取任务一并收尾：否则顶栏「后台任务」
    # 会长期显示幽灵 running/pending 任务（线上 id=50/51 即此例）。
    try:
        stalled_jobs = await reconcile_stalled_knowledge_extraction_jobs(session, now=now)
    except Exception:
        stalled_jobs = []
        logger.exception("Knowledge extraction job reconciliation failed")
    if stalled_jobs:
        logger.warning(
            "AI runtime watchdog closed %s stalled knowledge extraction job(s)",
            len(stalled_jobs),
        )
    projector = persist_failure or _persist_terminal_events
    runtime_api = None
    for fact in closed:
        # Reconcile the database row and stop the physical execution before
        # committing the terminal state. This prevents a stale Celery task
        # from continuing to import a large file after the run is fenced.
        if fact.get("parent_agent_run_id") or not fact.get("celery_task_id"):
            continue
        try:
            runtime_api = runtime_api or load_ai_runtime_api_module()
            await runtime_api._terminate_harness_execution(
                conversation_id=str(fact.get("conversation_id") or ""),
                source_message_id=str(fact.get("source_message_id") or ""),
                celery_task_id=str(fact.get("celery_task_id") or ""),
            )
        except Exception:
            logger.exception(
                "Failed to terminate expired Harness task run=%s task=%s",
                fact.get("agent_run_id"),
                fact.get("celery_task_id"),
            )
    await session.commit()
    for fact in closed:
        try:
            await projector(fact)
        except Exception:
            logger.exception(
                "Failed to persist watchdog terminal events run=%s trace=%s",
                fact.get("agent_run_id"),
                fact.get("root_trace_id"),
            )
    return closed


async def reconcile_restarted_worker(
    worker_id: str,
    *,
    persist_failure: Optional[PersistFailure] = None,
) -> list[dict[str, Any]]:
    """Reconcile tasks that cannot survive a Celery Worker process restart."""
    async with AsyncSessionLocal() as session:
        closed = await reconcile_restarted_worker_agent_runs(
            session,
            worker_id=worker_id,
        )
        await session.commit()
    projector = persist_failure or _persist_terminal_events
    for fact in closed:
        try:
            await projector(fact)
        except Exception:
            logger.exception(
                "Failed to persist restarted-worker terminal events run=%s trace=%s",
                fact.get("agent_run_id"),
                fact.get("root_trace_id"),
            )
    return closed


async def run_watchdog_loop(stop_event: asyncio.Event) -> None:
    interval = max(int(settings.AI_RUNTIME_WATCHDOG_INTERVAL_SECONDS), 1)
    while not stop_event.is_set():
        try:
            async with AsyncSessionLocal() as session:
                closed = await run_watchdog_once(session)
                if closed:
                    logger.warning("AI runtime watchdog closed %s expired run(s)", len(closed))
        except Exception:
            logger.exception("AI runtime watchdog scan failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


async def _persist_terminal_events(fact: dict[str, Any]) -> None:
    ai_runtime_api = load_ai_runtime_api_module()

    source_message_id = str(fact.get("source_message_id") or "")
    root_trace_id = str(fact.get("root_trace_id") or "")
    agent_run_id = str(fact.get("agent_run_id") or "")
    summary = str(fact.get("error_summary") or "AI 执行未能完成。")
    parent_agent_run_id = str(fact.get("parent_agent_run_id") or "").strip()
    if parent_agent_run_id:
        await ai_runtime_api._persist_subagent_task_failure(
            conversation_id=str(fact.get("conversation_id") or ""),
            source_message_id=source_message_id,
            entry=EntryEvent(
                entry_id=f"evt_watchdog_{agent_run_id[-12:] or 'expired'}",
                conversation_id=str(fact.get("conversation_id") or ""),
                source_message_id=source_message_id,
                project_id=fact.get("project_id"),
                user_id=0,
                source="system_trigger",
                module="general_ai",
                action="watchdog_reconcile",
                runtime_options={
                    "source_message_id": source_message_id,
                    "root_trace_id": root_trace_id,
                    "agent_run_id": agent_run_id,
                },
            ),
            agent_run_id=agent_run_id,
            parent_agent_run_id=parent_agent_run_id,
            agent_key=str(fact.get("agent_key") or "subagent"),
            agent_role=str(fact.get("agent_role") or "subagent"),
            display_name=str(fact.get("display_name") or "子 Agent"),
            status=str(fact.get("status") or "failed"),
            error_code=str(fact.get("error_code") or "runtime_expired"),
            error_summary=summary,
        )
        return
    await ai_runtime_api._persist_background_task_failure(
        conversation_id=str(fact.get("conversation_id") or ""),
        source_message_id=source_message_id,
        entry=EntryEvent(
            entry_id=f"evt_watchdog_{agent_run_id[-12:] or 'expired'}",
            conversation_id=str(fact.get("conversation_id") or ""),
            source_message_id=source_message_id,
            project_id=fact.get("project_id"),
            user_id=0,
            source="system_trigger",
            module="general_ai",
            action="watchdog_reconcile",
            runtime_options={
                "source_message_id": source_message_id,
                "root_trace_id": root_trace_id,
                "agent_run_id": agent_run_id,
            },
        ),
        error=RuntimeError(summary),
        error_code=str(fact.get("error_code") or "runtime_expired"),
        agent_run_id=agent_run_id or None,
    )
    # 被中断的轮次里，用户在此期间发的「继续」是增量注入信号；若那个 turn 的 Worker
    # 已经死亡就永远没人消费，消息会被静默吞掉（现场 conv_855eff367f33）。这里按注入
    # 的设计路径把它重新调度成新一轮，让用户发过的消息真的被执行。
    await ai_runtime_api._recover_unconsumed_injected_messages(
        conversation_id=str(fact.get("conversation_id") or ""),
        source_message_id=source_message_id,
    )

