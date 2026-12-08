"""收尾「会话已终止但任务记录未完成」的知识提取任务（一次性运维脚本）。

背景：知识提取任务由页面/上传入口登记、由统一 Harness 会话执行；会话被运行时看护
判定停滞或完成门禁拒绝时会结束，但历史上没有任何代码把任务记录收尾，于是长期残留
running / pending 的幽灵任务（用户在顶栏「后台任务」里看到假进度）。

运行时看护（`services.ai_runtime.trace_watchdog`）已按同一规则自动收敛新产生的这类
任务；本脚本用于把既有存量一次性收尾。

用法（容器内）：
    python scripts/reconcile_knowledge_extraction_jobs.py            # 只看会改哪些
    python scripts/reconcile_knowledge_extraction_jobs.py --apply    # 真正写库
"""
import asyncio
import sys

sys.path.insert(0, "/app")

APPLY = "--apply" in sys.argv


async def main() -> None:
    from app.database import AsyncSessionLocal
    from services.knowledge_job_lifecycle import reconcile_stalled_knowledge_extraction_jobs

    async with AsyncSessionLocal() as db:
        closed = await reconcile_stalled_knowledge_extraction_jobs(db)
        if not closed:
            print("[knowledge-lifecycle] 没有需要收尾的任务")
            return
        for item in closed:
            print(
                f"[knowledge-lifecycle] job={item['job_id']} project={item['project_id']} "
                f"type={item['job_type']} -> {item['status']} | {item['error_summary']}"
            )
        if APPLY:
            await db.commit()
            print(f"[knowledge-lifecycle] 已收尾 {len(closed)} 个任务")
        else:
            await db.rollback()
            print(f"[knowledge-lifecycle] 预演：{len(closed)} 个任务待收尾（加 --apply 生效）")


asyncio.run(main())
