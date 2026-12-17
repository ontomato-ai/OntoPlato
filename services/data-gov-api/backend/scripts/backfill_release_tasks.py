"""一次性脚本：修复历史发布批次中遗留的 pending/running 子任务。
开发环境直接 SQL 操作，不创建 Alembic 迁移。
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import ReleaseBatch, ReleaseTask


async def backfill_pending_tasks():
    """将失败/已完成批次的 pending 子任务标记为 skipped 或 failed。"""
    async with AsyncSessionLocal() as db:
        # 1. 查询所有失败或已完成的批次
        result = await db.execute(
            select(ReleaseBatch).where(ReleaseBatch.status.in_(["failed", "completed"]))
        )
        batches = result.scalars().all()
        print(f"找到 {len(batches)} 个已完成/失败的批次")

        fixed_count = 0
        for batch in batches:
            # 2. 查询批次的 pending 子任务
            task_result = await db.execute(
                select(ReleaseTask).where(
                    ReleaseTask.batch_id == batch.id,
                    ReleaseTask.status.in_(["pending", "running"]),
                )
            )
            pending_tasks = task_result.scalars().all()
            if not pending_tasks:
                continue

            # 3. 对失败批次标记为 skipped，原因引用批次错误信息
            new_status = "skipped" if batch.status == "failed" else "completed"
            skip_reason = batch.error_message or "批次已完成但子任务未同步"
            for task in pending_tasks:
                task.status = new_status
                task.error_message = skip_reason
                task.progress_percent = 100
                print(f"  修复: batch={batch.id} task={task.id} ({task.task_type}) → {new_status}")
                fixed_count += 1

        if fixed_count > 0:
            await db.commit()
            print(f"\n共修复 {fixed_count} 个子任务")
        else:
            print("\n无需修复的任务")


if __name__ == "__main__":
    asyncio.run(backfill_pending_tasks())
