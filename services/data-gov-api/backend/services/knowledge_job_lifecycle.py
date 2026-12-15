"""收敛「会话已终止但任务记录未收尾」的知识提取任务。

背景：知识提取任务记录由页面/上传入口登记、由统一 Harness 会话执行。会话可能被
运行时看护判定停滞而终止（`tool_idle_timeout`），也可能在完成门禁处结束却没有调用
`finalize_knowledge_extraction`。此前没有任何一处代码把这类任务的 `status` 收尾，
于是线上长期残留 `running` / `pending` 的幽灵任务，用户在顶栏「后台任务」里既看不到
进展也无法判断真假（线上 id=50/51 即此例）。

本模块只做确定性收敛，不调用模型、不重跑提取：

- 只处理链接了知识提取会话、且该会话**至少执行过一次**的任务；用户尚未发起过的
  `pending` 任务保持原状，等用户自己决定。
- 从来没有执行会话的任务（只可能来自已下线的登记路径，如退休的确定性流水线）给足
  7 天仍无会话才判定为孤儿并收尾。
- 会话仍有非终态运行时不处理（可能正在执行）。
- 全部运行进入终态、且最后结束时间超过宽限期后，把任务收尾为 `failed` 并写明原因；
  `failed` 可被 `POST /extraction-jobs/{id}/retry` 重试，也可在同一会话里继续完成。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_agent_run import AIAgentRun
from app.models.ai_runtime import ConversationSession
from app.models.knowledge_v2 import KnowledgeExtractionJob
from app.time_utils import local_now, utc_now
from services.ai_runtime.run_lifecycle import TERMINAL_STATUSES as AGENT_RUN_TERMINAL_STATUSES

logger = logging.getLogger(__name__)


# 与 `POST /extraction-jobs/{job_id}/cancel`、`/retry` 的未完成态口径保持一致
KNOWLEDGE_JOB_ACTIVE_STATUSES = ("pending", "running", "parsing", "extracting", "merging")
# 运行已结束但任务仍未收尾时的宽限时间：留给收尾写入与用户在会话内继续补抽
STALLED_GRACE_SECONDS = 900
# 完全没有执行会话的任务（已下线的登记路径遗留）判定为孤儿的等待时间
ORPHAN_STALE_SECONDS = 7 * 24 * 3600


async def reconcile_stalled_knowledge_extraction_jobs(
    session: AsyncSession,
    *,
    now: Optional[datetime] = None,
    grace_seconds: int = STALLED_GRACE_SECONDS,
    orphan_stale_seconds: int = ORPHAN_STALE_SECONDS,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """把所有运行都已结束的未完成知识提取任务收尾，返回被收尾的事实列表。

    `now` 使用 UTC（`ai_agent_runs.finished_at` 是 UTC 无时区）。任务表沿用
    `local_now()` 语义，因此写回的 `completed_at` 用本地时间，不混用两套口径。
    """

    current = now or utc_now()
    grace = max(int(grace_seconds or 0), 0)
    orphan_stale = max(int(orphan_stale_seconds or 0), 0)
    jobs = (
        await session.execute(
            select(KnowledgeExtractionJob)
            .where(KnowledgeExtractionJob.status.in_(KNOWLEDGE_JOB_ACTIVE_STATUSES))
            .order_by(KnowledgeExtractionJob.updated_at.asc())
            .limit(max(int(limit or 1), 1))
        )
    ).scalars().all()
    if not jobs:
        return []

    conversations = (
        await session.execute(
            select(ConversationSession).where(
                ConversationSession.related_entity_type == "knowledge_extraction_job",
                ConversationSession.related_entity_id.in_([str(job.id) for job in jobs]),
            )
        )
    ).scalars().all()
    conversation_ids_by_job: dict[int, list[str]] = {}
    for conversation in conversations:
        job_id = _safe_int(conversation.related_entity_id)
        if job_id is None:
            continue
        conversation_ids_by_job.setdefault(job_id, []).append(str(conversation.conversation_id))

    closed: list[dict[str, Any]] = []
    for job in jobs:
        conversation_ids = conversation_ids_by_job.get(int(job.id)) or []
        if not conversation_ids:
            # 当前入口（页面/上传登记）一定会同时建知识提取会话；没有会话链接的任务
            # 只会来自已下线的登记路径（如退休的确定性流水线）。给足长时间仍无会话才收尾。
            if not _orphan_is_stale(job, orphan_stale_seconds=orphan_stale):
                continue
            summary = "知识提取任务登记后长时间没有执行会话，任务未完成；可重试或重新发起知识提取。"
            _close_job(
                job,
                summary=summary,
                reason="no_execution_conversation",
                extra={},
            )
            closed.append(_closed_fact(job, conversation_ids=[], summary=summary))
            continue
        runs = (
            await session.execute(
                select(AIAgentRun).where(AIAgentRun.conversation_id.in_(conversation_ids))
            )
        ).scalars().all()
        if not runs:
            # 用户还没在这个会话里发起执行：保持 pending，由用户决定是否执行
            continue
        if any(str(run.status or "") not in AGENT_RUN_TERMINAL_STATUSES for run in runs):
            continue
        finished_at = [run.finished_at for run in runs if run.finished_at is not None]
        if not finished_at:
            continue
        last_finished = max(finished_at)
        if last_finished + timedelta(seconds=grace) > current:
            continue

        summary = _stalled_summary(job, runs)
        _close_job(
            job,
            summary=summary,
            reason="harness_run_ended_without_finalize",
            extra={
                "last_run_finished_at": last_finished.isoformat(),
                "run_statuses": sorted({str(run.status or "") for run in runs}),
            },
        )
        closed.append(_closed_fact(job, conversation_ids=conversation_ids, summary=summary))
    if closed:
        await session.flush()
        logger.warning(
            "knowledge extraction reconciler closed %s stalled job(s): %s",
            len(closed),
            [item["job_id"] for item in closed],
        )
    return closed


def _stalled_summary(job: KnowledgeExtractionJob, runs: list[AIAgentRun]) -> str:
    """按运行终态给出可读原因，便于用户判断是重试还是继续对话。"""

    timed_out = [run for run in runs if str(run.status or "") == "timed_out"]
    if timed_out:
        detail = str(timed_out[-1].error_summary or "").strip()
        return (
            "知识提取执行已中断（"
            + (detail or "运行超时")
            + "），任务未完成；可重试或在原会话内继续。"
        )
    return "知识提取执行已结束但未完成保存与回读校验，任务未完成；可重试或在原会话内继续。"


def _orphan_is_stale(job: KnowledgeExtractionJob, *, orphan_stale_seconds: int) -> bool:
    """没有执行会话的任务：只有登记很久之后仍未建立会话才算孤儿。"""

    created_at = job.created_at
    if created_at is None:
        return False
    return created_at + timedelta(seconds=max(int(orphan_stale_seconds or 0), 0)) <= local_now()


def _close_job(
    job: KnowledgeExtractionJob,
    *,
    summary: str,
    reason: str,
    extra: dict[str, Any],
) -> None:
    """把任务收敛到终态；`completed_at` 沿用知识表的本地区间语义。"""

    now = local_now()
    job.status = "failed"
    job.error_message = summary
    job.completed_at = now
    job.logs = [
        *(job.logs or []),
        {
            "at": now.isoformat(),
            "event": "knowledge_extraction_job_reconciled",
            "reason": reason,
            **extra,
        },
    ]


def _closed_fact(
    job: KnowledgeExtractionJob,
    *,
    conversation_ids: list[str],
    summary: str,
) -> dict[str, Any]:
    return {
        "job_id": int(job.id),
        "project_id": int(job.project_id),
        "job_type": str(job.job_type or ""),
        "status": "failed",
        "conversation_ids": list(conversation_ids),
        "error_summary": summary,
    }


def _safe_int(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


__all__ = [
    "AGENT_RUN_TERMINAL_STATUSES",
    "KNOWLEDGE_JOB_ACTIVE_STATUSES",
    "ORPHAN_STALE_SECONDS",
    "STALLED_GRACE_SECONDS",
    "reconcile_stalled_knowledge_extraction_jobs",
]