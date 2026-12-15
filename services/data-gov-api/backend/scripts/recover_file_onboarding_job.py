"""恢复项目内失联的接入任务（进程重启遗留 running/queued 孤儿）。"""
import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from app.database import AsyncSessionLocal
    from services.file_onboarding import (
        run_onboarding_job,
        start_onboarding_job,
    )

    project_id = int(sys.argv[1]) if len(sys.argv) > 1 else 13
    datasource_id = int(sys.argv[2]) if len(sys.argv) > 2 else 24
    async with AsyncSessionLocal() as db:
        result = await start_onboarding_job(
            db, project_id=project_id, datasource_id=datasource_id
        )
        print(f"[recover] reused={result.get('reused')} recovered={result.get('recovered')}")
        job_id = str(result["job"]["job_id"])
        print(f"[recover] job={job_id} status={result['job']['status']}")
    if result.get("recovered") or not result.get("reused"):
        await run_onboarding_job(job_id)
        print("[recover] runner relaunched")
    else:
        print("[recover] job active, no relaunch needed")


asyncio.run(main())
