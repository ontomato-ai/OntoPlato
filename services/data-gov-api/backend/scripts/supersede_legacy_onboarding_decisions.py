"""一次性清理：收起老版本「AI 辅助接入」遗留的决策积压（只改状态，保留审计）。

背景：`ai_assisted` 接入模式（页面弹框里确认 Sheet 归属 / 字段 / 主键 / 关系）前端
已无入口，最后一条任务停在 2026-09-10；但仍有 12 条 job 挂在 `awaiting_decision`、
13 条 `HumanReviewTask` 仍是 `pending`，于是顶栏「后台任务 → 待确认」会长期显示无法
消除的历史决策，用户点「去确认」面对的是一条永远不会再执行的流水线。

处理范围：

- `file_onboarding_jobs`：`mode=ai_assisted` 且 `status=awaiting_decision` → `cancelled`，
  清空 `decision`（去掉「待回答」语义），在 `result.legacy_cleanup` 留痕；
- `file_onboarding_jobs`：`mode=ai_assisted` 且卡在 `queued`/`running`/`paused` 超过
  `--stale-hours`（默认 24 小时）的僵尸任务 → `cancelled`（入口已下线，不会再有人恢复它）；
- `HumanReviewTask`：`status=pending`、`review_type` 属于接入决策类型、且目标任务不是
  仍在执行的 `ai_assisted` job → `superseded`，并把原因写进 `result_payload`。

刻意不动：

- `file_import_admission` 待确认：模板接入的行物化仍在产生，是活的异常行处置入口；
- `template` 模式的接入任务与 `completed` / `failed` 的历史任务本身；
- 仍在时间窗口内的 `queued`/`running` 任务（可能是刚创建的）。

用法（容器内）：

    python scripts/supersede_legacy_onboarding_decisions.py                  # 预演，只打印
    python scripts/supersede_legacy_onboarding_decisions.py --apply          # 写库
    python scripts/supersede_legacy_onboarding_decisions.py --apply --stale-hours 48
"""

import asyncio
import sys
from datetime import timedelta
from typing import Any

# 接入决策暂停产生的 review_type 前缀（见 services/file_onboarding._persist_decision）
ONBOARDING_DECISION_REVIEW_PREFIX = "file_onboarding_"
# 任务可能推进中的状态：仍在时间窗口内的这些任务不清理
ACTIVE_JOB_STATUSES = ("queued", "running", "paused")
LEGACY_MODE = "ai_assisted"
LEGACY_JOB_STATUS = "awaiting_decision"
# 僵尸任务判定窗口：老模式入口已下线，超过这个时间没有推进就不会再恢复
STALE_ACTIVE_GRACE_HOURS = 24
CLEANUP_REASON = "老版本 AI 辅助接入决策点已下线，不再需要人工确认"
STALE_ACTIVE_REASON = "老版本 AI 辅助接入入口已下线，任务中断后不会再恢复"


async def collect_legacy_backlog(
    db,
    *,
    stale_hours: int = STALE_ACTIVE_GRACE_HOURS,
) -> dict[str, list[Any]]:
    """收集符合清理条件的接入任务与待确认记录（只读）。"""

    from sqlalchemy import select

    from app.models import HumanReviewTask
    from app.models.file_onboarding import FileOnboardingJob
    from app.time_utils import utc_now

    jobs = (
        await db.execute(
            select(FileOnboardingJob)
            .where(
                FileOnboardingJob.mode == LEGACY_MODE,
                FileOnboardingJob.status == LEGACY_JOB_STATUS,
            )
            .order_by(FileOnboardingJob.created_at.asc())
        )
    ).scalars().all()

    stale_before = utc_now() - timedelta(hours=max(int(stale_hours or 0), 0))
    stale_jobs = (
        await db.execute(
            select(FileOnboardingJob)
            .where(
                FileOnboardingJob.mode == LEGACY_MODE,
                FileOnboardingJob.status.in_(ACTIVE_JOB_STATUSES),
                FileOnboardingJob.updated_at <= stale_before,
            )
            .order_by(FileOnboardingJob.created_at.asc())
        )
    ).scalars().all()

    reviews = (
        await db.execute(
            select(HumanReviewTask)
            .where(
                HumanReviewTask.status == "pending",
                HumanReviewTask.review_type.like(f"{ONBOARDING_DECISION_REVIEW_PREFIX}%"),
            )
            .order_by(HumanReviewTask.created_at.asc())
        )
    ).scalars().all()

    target_ids = {int(review.target_id) for review in reviews if review.target_id}
    known_ids = {int(job.id) for job in jobs} | {int(job.id) for job in stale_jobs}
    missing_ids = sorted(target_ids - known_ids)
    related_jobs = {}
    if missing_ids:
        related = (
            await db.execute(
                select(FileOnboardingJob).where(FileOnboardingJob.id.in_(missing_ids))
            )
        ).scalars().all()
        related_jobs = {int(job.id): job for job in related}

    all_target_jobs = {
        **{int(job.id): job for job in jobs},
        **{int(job.id): job for job in stale_jobs},
        **related_jobs,
    }
    # 已被本次清理收录的任务 id：这些任务上的待确认要一起收掉
    cleanup_job_ids = {int(job.id) for job in jobs} | {int(job.id) for job in stale_jobs}
    stale_reviews = []
    for review in reviews:
        target = all_target_jobs.get(int(review.target_id or 0))
        if (
            target is not None
            and str(target.mode) == LEGACY_MODE
            and str(target.status) in ACTIVE_JOB_STATUSES
            and int(target.id) not in cleanup_job_ids
        ):
            # 仍在时间窗口内、可能还在推进的任务：保留它的待确认
            continue
        stale_reviews.append(review)
    return {"jobs": list(jobs), "stale_jobs": list(stale_jobs), "reviews": stale_reviews}


async def supersede_legacy_backlog(db) -> dict[str, list[dict[str, Any]]]:
    """执行清理（不 commit，由调用方决定事务边界），返回清理明细。"""

    from app.time_utils import utc_now

    backlog = await collect_legacy_backlog(db)
    now = utc_now()
    cleaned_jobs: list[dict[str, Any]] = []
    cleaned_reviews: list[dict[str, Any]] = []

    for job, reason, previous_status in [
        *((job, CLEANUP_REASON, LEGACY_JOB_STATUS) for job in backlog["jobs"]),
        *((job, STALE_ACTIVE_REASON, str(job.status)) for job in backlog["stale_jobs"]),
    ]:
        decision = job.decision or {}
        job.status = "cancelled"
        job.decision = None
        job.completed_at = now
        job.updated_at = now
        job.result = {
            **(job.result or {}),
            "legacy_cleanup": {
                "at": now.isoformat(),
                "reason": reason,
                "previous_status": previous_status,
                "previous_decision_kind": decision.get("kind"),
                "previous_decision_id": decision.get("decision_id"),
            },
        }
        cleaned_jobs.append(
            {
                "job_id": job.job_id,
                "project_id": int(job.project_id),
                "datasource_id": int(job.datasource_id),
                "previous_status": previous_status,
                "decision_kind": decision.get("kind"),
            }
        )

    for review in backlog["reviews"]:
        review.status = "superseded"
        review.resolved_at = now
        review.updated_at = now
        review.result_payload = {
            **(review.result_payload or {}),
            "superseded": {
                "at": now.isoformat(),
                "reason": CLEANUP_REASON,
            },
        }
        cleaned_reviews.append(
            {
                "review_id": int(review.id),
                "review_task_id": str(review.review_task_id),
                "review_type": str(review.review_type),
                "datasource_id": int(review.data_source_id),
            }
        )

    if cleaned_jobs or cleaned_reviews:
        await db.flush()
    return {"jobs": cleaned_jobs, "reviews": cleaned_reviews}


def _stale_hours_from_argv() -> int:
    if "--stale-hours" not in sys.argv:
        return STALE_ACTIVE_GRACE_HOURS
    index = sys.argv.index("--stale-hours")
    if index + 1 < len(sys.argv):
        try:
            return max(int(sys.argv[index + 1]), 0)
        except ValueError:
            pass
    return STALE_ACTIVE_GRACE_HOURS


async def main() -> None:
    sys.path.insert(0, "/app")

    from app.database import AsyncSessionLocal

    apply_changes = "--apply" in sys.argv
    stale_hours = _stale_hours_from_argv()
    async with AsyncSessionLocal() as db:
        backlog = await collect_legacy_backlog(db, stale_hours=stale_hours)
        if not backlog["jobs"] and not backlog["stale_jobs"] and not backlog["reviews"]:
            print("[legacy-onboarding] 没有需要清理的历史决策")
            return
        for job in backlog["jobs"]:
            print(
                f"[legacy-onboarding] job={job.job_id} project={job.project_id} "
                f"datasource={job.datasource_id} mode={job.mode} status={job.status} "
                f"kind={(job.decision or {}).get('kind')}"
            )
        for job in backlog["stale_jobs"]:
            print(
                f"[legacy-onboarding] stale-job={job.job_id} project={job.project_id} "
                f"datasource={job.datasource_id} status={job.status} "
                f"updated_at={job.updated_at}（超过 {stale_hours}h 未推进）"
            )
        for review in backlog["reviews"]:
            print(
                f"[legacy-onboarding] review={review.id} {review.review_type} "
                f"target={review.target_type}#{review.target_id} "
                f"datasource={review.data_source_id}"
            )
        if not apply_changes:
            print(
                f"[legacy-onboarding] 预演：{len(backlog['jobs'])} 个待确认任务 + "
                f"{len(backlog['stale_jobs'])} 个僵尸任务 + "
                f"{len(backlog['reviews'])} 条待确认待清理（加 --apply 生效）"
            )
            await db.rollback()
            return
        cleaned = await supersede_legacy_backlog(db)
        await db.commit()
        print(
            f"[legacy-onboarding] 已清理 {len(cleaned['jobs'])} 个任务（→ cancelled）+ "
            f"{len(cleaned['reviews'])} 条待确认（→ superseded）"
        )


if __name__ == "__main__":
    asyncio.run(main())
