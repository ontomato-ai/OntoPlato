"""修复空决策点卡死的接入任务：清空空决策、关闭挂起复核、重新排队并拉起 runner。

用法：python scripts/repair_empty_decision_job.py <job_id>
"""
import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models import HumanReviewTask
    from app.models.file_onboarding import FileOnboardingJob
    from services.file_onboarding import run_onboarding_job

    job_id = str(sys.argv[1]).strip()
    async with AsyncSessionLocal() as db:
        job = (
            await db.execute(
                select(FileOnboardingJob).where(FileOnboardingJob.job_id == job_id)
            )
        ).scalar_one_or_none()
        if job is None:
            print(f"[repair] job not found: {job_id}")
            return
        decision = job.decision or {}
        questions = decision.get("questions") or []
        print(
            f"[repair] job={job.job_id} status={job.status} step={job.current_step} "
            f"questions={len(questions)}"
        )
        if job.status != "awaiting_decision" or questions:
            print("[repair] job 不处于空决策卡死状态，跳过")
            return
        review_id = str(decision.get("decision_id") or "").strip()
        if review_id:
            review = (
                await db.execute(
                    select(HumanReviewTask).where(
                        HumanReviewTask.review_task_id == review_id
                    )
                )
            ).scalar_one_or_none()
            if review is not None and review.status == "pending":
                review.status = "cancelled"
                review.result_payload = {
                    "decision": {"note": "空决策点自动修复：关闭挂起复核"},
                }
                print(f"[repair] review {review_id} -> cancelled")
        job.decision = None
        job.status = "queued"
        await db.commit()
        print("[repair] job requeued")
    await run_onboarding_job(job_id)
    print("[repair] runner relaunched")


asyncio.run(main())
