"""后台补齐知识语义索引。

背景（2026-10-28）：finalize 里的同步索引只允许索引有限数量原文分片
（`KNOWLEDGE_INDEX_SYNC_MAX_CHUNKS`），剩余分片标记 deferred。本模块负责在
后台把 deferred 分片按 `embedding_id IS NULL` 逐批补齐，直到没有待索引分片。

设计约束：
- 幂等：只取 `embedding_id IS NULL` 的分片，重复执行不会重复索引；
- 可并发安全：用 PostgreSQL advisory lock 按 (project_id, job_id) 串行化；
- 可恢复：每批提交一次；worker 崩溃后下次任务从剩余未索引分片继续；
- 有界：`max_batches` 限制单次任务批数，避免长时间占用 worker。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import text

from app.log_config import get_logger

logger = get_logger(__name__)


def enqueue_pending_knowledge_index(*, project_id: int, job_id: Optional[int]) -> bool:
    """把 deferred 分片投递给后台补齐任务；broker 不可用时返回 False（旁路，不阻断完成）。"""
    from app.config import settings

    if not bool(getattr(settings, "KNOWLEDGE_INDEX_BACKFILL_ENABLED", True)):
        return False
    try:
        from services.tasks.tasks import knowledge_index_pending_task

        apply_kwargs: Dict[str, Any] = {
            "kwargs": {
                "project_id": int(project_id),
                "job_id": int(job_id) if job_id else None,
            },
        }
        queue = str(getattr(settings, "CELERY_TASK_DEFAULT_QUEUE", "") or "").strip()
        if queue:
            apply_kwargs["queue"] = queue
        knowledge_index_pending_task.apply_async(**apply_kwargs)
        return True
    except Exception:  # noqa: BLE001 - 投递失败是旁路，不能影响知识提取完成
        logger.warning("enqueue knowledge index backfill failed", exc_info=True)
        return False


async def _try_advisory_lock(db: Any, lock_key: str) -> bool:
    value = await db.scalar(
        text("SELECT pg_try_advisory_lock(hashtext(:lock_key))"),
        {"lock_key": lock_key},
    )
    return bool(value)


async def _release_advisory_lock(db: Any, lock_key: str) -> None:
    await db.scalar(
        text("SELECT pg_advisory_unlock(hashtext(:lock_key))"),
        {"lock_key": lock_key},
    )


async def run_pending_knowledge_index(
    *,
    project_id: int,
    job_id: Optional[int] = None,
    max_batches: int = 10,
    batch_chunks: int = 200,
    service: Any = None,
    session_factory: Any = None,
) -> Dict[str, Any]:
    """逐批索引待补齐的原文分片，返回本次推进量。

    ``service`` / ``session_factory`` 仅用于测试注入；生产走默认实现。
    """
    from app.database import AsyncSessionLocal
    from services.knowledge_semantic_indexer import KnowledgeSemanticIndexService

    session_factory = session_factory or AsyncSessionLocal
    service = service or KnowledgeSemanticIndexService()
    batches = max(1, int(max_batches or 1))
    batch_chunks = max(1, int(batch_chunks or 200))
    lock_key = f"knowledge_index:{int(project_id)}:{int(job_id) if job_id else 'all'}"

    totals: Dict[str, Any] = {
        "success": True,
        "locked": False,
        "indexed": 0,
        "batches": 0,
        "remaining": 0,
        "errors": [],
    }

    async with session_factory() as db:
        if not await _try_advisory_lock(db, lock_key):
            # 同一项目/任务的另一个 worker 正在补齐，直接让出，避免重复嵌入。
            totals["skipped"] = "locked"
            return totals
        totals["locked"] = True
        try:
            for _ in range(batches):
                result = await service.index_project_knowledge(
                    db,
                    project_id=int(project_id),
                    job_id=job_id,
                    max_document_chunks=batch_chunks,
                )
                await db.commit()
                indexed = int(result.get("indexed") or 0)
                remaining = int(result.get("deferred_document_chunks") or 0)
                totals["indexed"] += indexed
                totals["batches"] += 1
                totals["remaining"] = remaining
                errors = result.get("errors") or []
                if errors:
                    totals["errors"].extend(str(item) for item in errors)
                # 没有剩余（补齐完成）或本批没有推进（避免死循环）就停。
                if remaining <= 0 or indexed <= 0:
                    break
        except Exception as exc:  # noqa: BLE001 - 任务要把失败如实回报给调用方
            logger.exception("knowledge index backfill failed for project %s job %s", project_id, job_id)
            totals["success"] = False
            totals["errors"].append(str(exc))
            try:
                await db.rollback()
            except Exception:
                logger.warning("knowledge index backfill rollback failed", exc_info=True)
        finally:
            try:
                await _release_advisory_lock(db, lock_key)
                await db.commit()
            except Exception:
                logger.warning("knowledge index backfill unlock failed", exc_info=True)

    if totals["errors"]:
        totals["success"] = False
    totals["message"] = (
        f"知识索引补齐：本次 {totals['indexed']} 条，剩余 {totals['remaining']} 个分片"
        if totals["success"]
        else f"知识索引补齐失败：{totals['errors'][0]}"
    )
    return totals
