"""文件接入流水线端到端冒烟：生成真实 Excel → 新建数据源 → 跑完整流水线。"""
import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from pathlib import Path

    import openpyxl
    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models import DataSource
    from app.models.file_onboarding import FileOnboardingJob
    from app.time_utils import utc_now
    from services.file_onboarding import (
        run_onboarding_job,
        serialize_onboarding_job,
        start_onboarding_job,
    )
    from services.file_storage import file_storage

    project_id = 6
    workbook = openpyxl.Workbook()
    ws_customer = workbook.active
    ws_customer.title = "客户"
    ws_customer.append(["id", "name", "city"])
    for index in range(1, 21):
        ws_customer.append([index, f"客户{index}", "北京" if index % 2 else "上海"])
    ws_order = workbook.create_sheet("订单")
    ws_order.append(["id", "customer_id", "amount"])
    for index in range(1, 31):
        ws_order.append([index, (index % 20) + 1, round(100 + index * 1.5, 2)])
    ws_dict = workbook.create_sheet("字段说明")
    ws_dict.append(["表", "字段", "说明"])
    ws_dict.append(["customer", "id", "客户唯一标识"])
    ws_dict.append(["customer", "name", "客户名称"])
    ws_dict.append(["orders", "amount", "订单金额"])

    target_dir = file_storage.base_path / str(project_id) / "data_access"
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"onboarding_smoke_{utc_now().strftime('%Y%m%d%H%M%S')}.xlsx"
    workbook.save(str(path))
    relative = str(path.relative_to(file_storage.base_path))
    print(f"[smoke] file={path}")
    print(f"[smoke] rel={relative}")

    async with AsyncSessionLocal() as db:
        datasource = DataSource(
            project_id=project_id,
            name=f"接入冒烟-{path.stem}",
            type="excel",
            config={"file_path": relative, "file_name": path.name},
            status="pending",
        )
        db.add(datasource)
        await db.commit()
        print(f"[smoke] datasource_id={datasource.id}")
        created = await start_onboarding_job(
            db, project_id=project_id, datasource_id=int(datasource.id)
        )
        job_id = str(created["job"]["job_id"])
        print(f"[smoke] job_id={job_id}")

    await run_onboarding_job(job_id)

    async with AsyncSessionLocal() as db:
        job = (
            await db.execute(
                select(FileOnboardingJob).where(FileOnboardingJob.job_id == job_id)
            )
        ).scalar_one()
        payload = serialize_onboarding_job(job)
        print(f"[smoke] status={payload['status']} step_index={payload['step_index']} error={payload['error']}")
        for step in payload["steps"]:
            print(f"[smoke]   - {step['key']}: {step['status']} | {(step.get('summary') or step.get('error') or '')}")
        decision = payload.get("decision") or {}
        if decision.get("questions"):
            print(f"[smoke] decision kind={decision.get('kind')} questions={len(decision.get('questions'))}")
            for question in decision["questions"]:
                print(f"[smoke]   ? {question['id']}: {question['question'][:60]}")


asyncio.run(main())
