"""冒烟续跑：回答关系决策（全部暂缓）→ 流水线恢复并走到完成校验。"""
import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models.file_onboarding import FileOnboardingJob
    from services.file_onboarding import (
        answer_onboarding_decision,
        run_onboarding_job,
        serialize_onboarding_job,
    )

    job_id = sys.argv[1] if len(sys.argv) > 1 else ""
    async with AsyncSessionLocal() as db:
        job = (
            await db.execute(
                select(FileOnboardingJob).where(FileOnboardingJob.job_id == job_id)
            )
        ).scalar_one_or_none()
        if job is None:
            print(f"[resume] job not found: {job_id}")
            return
        decision = job.decision or {}
        questions = list(decision.get("questions") or [])
        answers = [
            {"id": question["id"], "selected": ["defer"]}
            for question in questions
        ]
        result = await answer_onboarding_decision(
            db,
            job_id=job_id,
            decision_id=str(decision.get("decision_id")),
            answer={"answers": answers},
            user_id=None,
        )
        print(f"[resume] answered status={result['job']['status']}")

    await run_onboarding_job(job_id)

    async with AsyncSessionLocal() as db:
        job = (
            await db.execute(
                select(FileOnboardingJob).where(FileOnboardingJob.job_id == job_id)
            )
        ).scalar_one()
        payload = serialize_onboarding_job(job)
        print(f"[resume] status={payload['status']} step_index={payload['step_index']} error={payload['error']}")
        for step in payload["steps"]:
            print(f"[resume]   - {step['key']}: {step['status']} | {(step.get('summary') or step.get('error') or '')}")
        print(f"[resume] final={payload['result'].get('final')}")


asyncio.run(main())
