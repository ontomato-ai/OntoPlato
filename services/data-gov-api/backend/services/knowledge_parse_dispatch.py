"""文档解析投递（API 与文件摄取共用同一入口）。

为什么单独抽出来（用户 2026-11-02 真机复现）：
- 知识提取任务（`/knowledge/extraction-jobs`）会投递 `datagov.knowledge.parse_document_sources`，
  解析完成后 `register_as_knowledge_asset` 会把原文分片写进 `document_chunks`，`read_knowledge` 才能读到；
- 但**资料库上传 → 摄取确认**走的是 `services.file_intake_executor.execute_intake_plan`，
  它对 `category == "document"` 只把 `parse_document_chunks/index_vector` 标成 delegated，
  **从未真正投递解析任务** ⇒ 资料库里显示"已上传/已摄取"，知识来源也建了，但分片恒为 0、
  AI 侧「读取已提取知识」永远是空，用户看到的就是「资料库有 49 个文件，对话里却说没有任何资料」。
- 这里把「Celery 优先、broker 不可用退回进程内 asyncio」的投递逻辑收敛成一个函数，供两处共用，
  避免以后再出现"一处投递、一处只声明"的分叉。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger(__name__)


def dispatch_document_source_parse(
    *,
    project_id: int,
    source_ids: Iterable[int],
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """投递文档来源解析，返回 `{"route": "celery"|"in-process"|"skipped", ...}`。

    - `route="celery"`：已投递到后台 worker（生产/本地 Docker 栈的常态）；
    - `route="in-process"`：broker 不可用，退回当前进程的 asyncio 任务（本地单进程/测试）；
    - `route="skipped"`：没有有效 source_id，未做任何事。
    """
    normalized = sorted({int(item) for item in (source_ids or []) if item is not None})
    if not normalized:
        return {"route": "skipped", "source_ids": []}

    from app.config import settings

    try:
        from services.tasks.celery_app import is_celery_runtime_available
        from services.tasks.tasks import document_sources_parse_task

        queue = str(getattr(settings, "CELERY_TASK_DEFAULT_QUEUE", "") or "").strip()
        if queue and is_celery_runtime_available(queue):
            document_sources_parse_task.apply_async(
                kwargs={
                    "project_id": int(project_id),
                    "source_ids": normalized,
                    "user_id": int(user_id or 0),
                },
                queue=queue,
            )
            return {"route": "celery", "source_ids": normalized, "queue": queue}
    except Exception:  # noqa: BLE001 - 投递失败退回进程内，任务本身可能仍可用
        logger.warning("document source parse celery dispatch failed", exc_info=True)

    from services.document_source_parse_service import run_document_sources_parse

    async def _run() -> None:
        try:
            await run_document_sources_parse(
                project_id=int(project_id),
                source_ids=normalized,
                user_id=int(user_id) if user_id else None,
            )
        except Exception:  # noqa: BLE001 - 后台任务失败只记日志
            logger.exception(
                "in-process document parse failed project_id=%s source_ids=%s",
                project_id,
                normalized,
            )

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_run())
        return {"route": "in-process", "source_ids": normalized, "queued": True}
    except RuntimeError:
        # 没有运行中的事件循环（同步上下文）：直接跑完
        asyncio.run(_run())
        return {"route": "in-process", "source_ids": normalized, "queued": False}
