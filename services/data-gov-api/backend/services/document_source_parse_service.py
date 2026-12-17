"""文档资料异步解析：创建任务时只登记占位来源，解析交给后台 worker。

背景（2026-10-28）：`POST /knowledge/extraction-jobs` 原来在 HTTP 请求里同步解析整份
文档（几十 MB 可达数分钟），前端只能靠 600s 超时等，nginx 还会记 499。现在：

1. 创建请求只登记 `KnowledgeSource` 占位（`document_metadata.parse_status=parsing`）并投递解析任务；
2. 解析任务在 worker 里解析、写 `DocumentChunk`、更新 `parse_status`；
3. Harness 第一次读取资料（`load_knowledge_extraction_input` / `read_knowledge`）时等待
   该来源解析完成（带进度回调），所以不需要前端改流程；
4. 解析失败会把 `parse_status=failed` + `parse_error` 写回来源，工具侧如实报错。
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger

logger = get_logger(__name__)

# 兼容旧数据：没有 parse_status 的来源按"已完成"处理，不能因为历史资料没有该字段就卡住。
PARSE_STATUS_COMPLETED = "completed"
PARSE_STATUS_PARSING = "parsing"
PARSE_STATUS_FAILED = "failed"


def source_parse_status(source: Any) -> str:
    metadata = getattr(source, "metadata_json", None)
    metadata = metadata if isinstance(metadata, dict) else {}
    document_metadata = metadata.get("document_metadata")
    document_metadata = document_metadata if isinstance(document_metadata, dict) else {}
    status = str(document_metadata.get("parse_status") or "").strip().lower()
    if not status:
        # 没有占位状态 = 历史已解析来源
        return PARSE_STATUS_COMPLETED
    return status


def source_parse_error(source: Any) -> str:
    metadata = getattr(source, "metadata_json", None)
    metadata = metadata if isinstance(metadata, dict) else {}
    document_metadata = metadata.get("document_metadata")
    document_metadata = document_metadata if isinstance(document_metadata, dict) else {}
    return str(document_metadata.get("parse_error") or "").strip()


def _set_source_parse_state(
    source: Any,
    *,
    status: str,
    chunk_count: Optional[int] = None,
    char_count: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    metadata = dict(getattr(source, "metadata_json", None) or {})
    document_metadata = dict(metadata.get("document_metadata") or {})
    document_metadata["parse_status"] = status
    document_metadata["parse_error"] = error
    document_metadata["parse_updated_at"] = datetime.now().isoformat()
    if chunk_count is not None:
        document_metadata["chunk_count"] = int(chunk_count)
    if char_count is not None:
        document_metadata["char_count"] = int(char_count)
    metadata["document_metadata"] = document_metadata
    source.metadata_json = metadata


def _resolve_storage_path(file_path: str, *, project_id: int) -> Path:
    """与 extraction_jobs._resolve_registered_file_path 同口径（worker 侧不能 import API 模块）。"""
    from app.config import settings

    raw_path = Path(str(file_path or ""))
    if raw_path.is_absolute():
        return raw_path
    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()
    candidates = (
        storage_root / raw_path,
        storage_root / str(project_id) / "workspace" / raw_path,
        storage_root / str(project_id) / raw_path,
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


async def create_placeholder_document_sources(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: Optional[int],
    file_records: Iterable[Any],
) -> List[Any]:
    """快速登记文档来源（不解析），返回来源列表；已存在则复用并重置为 parsing。"""
    from app.models.knowledge_v2 import KnowledgeSource

    sources: List[Any] = []
    for file_record in file_records:
        file_path = str(getattr(file_record, "file_path", "") or "")
        file_name = str(getattr(file_record, "file_name", "") or "")
        source = None
        if file_path:
            source = await db.scalar(
                select(KnowledgeSource).where(
                    KnowledgeSource.project_id == int(project_id),
                    KnowledgeSource.source_kind == "document",
                    KnowledgeSource.source_uri == file_path,
                ).order_by(KnowledgeSource.id.asc()).limit(1)
            )
        if source is None:
            source = KnowledgeSource(
                project_id=int(project_id),
                source_kind="document",
                source_name=file_name,
                source_uri=file_path,
                content_type=str(getattr(file_record, "file_type", "") or "") or None,
                metadata_json={},
                created_by=user_id,
            )
            db.add(source)
            await db.flush()
        metadata = dict(source.metadata_json or {})
        metadata.update({
            "source": "knowledge_extraction_entry",
            "file_id": getattr(file_record, "file_id", None),
            "file_name": file_name,
            "file_path": file_path,
            "file_type": getattr(file_record, "file_type", None),
            "file_size": getattr(file_record, "file_size", None),
        })
        source.metadata_json = metadata
        _set_source_parse_state(source, status=PARSE_STATUS_PARSING, chunk_count=0)
        sources.append(source)
    await db.flush()
    return sources


async def run_document_sources_parse(
    *,
    project_id: int,
    source_ids: Iterable[int],
    user_id: Optional[int] = None,
    session_factory: Any = None,
) -> Dict[str, Any]:
    """后台解析指定来源；逐来源推进，单个失败不阻断其它来源。"""
    from app.database import AsyncSessionLocal
    from app.models import File
    from app.models.knowledge_v2 import KnowledgeSource
    from services.ai_runtime.attachment_tools import inspect_uploaded_file, register_as_knowledge_asset

    session_factory = session_factory or AsyncSessionLocal
    ids = sorted({int(value) for value in source_ids if value is not None})
    summary: Dict[str, Any] = {"success": True, "parsed": 0, "failed": [], "total": len(ids)}

    async with session_factory() as db:
        for source_id in ids:
            source = await db.get(KnowledgeSource, source_id)
            if source is None or int(getattr(source, "project_id", 0) or 0) != int(project_id):
                continue
            try:
                metadata = dict(source.metadata_json or {})
                file_id = str(metadata.get("file_id") or "").strip() or None
                # File 的物理主键是自增 id，业务键是 String 的 file_id；不能用 db.get()。
                file_record = (
                    await db.scalar(select(File).where(File.file_id == file_id))
                    if file_id
                    else None
                )
                file_path = str(metadata.get("file_path") or source.source_uri or "")
                if not file_path:
                    raise RuntimeError("文档来源缺少 file_path，无法解析")
                physical_path = _resolve_storage_path(file_path, project_id=int(project_id))
                if not physical_path.exists():
                    raise RuntimeError(f"文档不存在或不可读取：{physical_path}")
                parse_result = await inspect_uploaded_file(
                    str(physical_path),
                    file_name=str(metadata.get("file_name") or source.source_name or physical_path.name),
                )
                await register_as_knowledge_asset(
                    db,
                    project_id=int(project_id),
                    user_id=int(user_id or 0),
                    file_name=str(metadata.get("file_name") or source.source_name or physical_path.name),
                    object_key=str(source.source_uri or file_path),
                    attachment_id=None,
                    file_id=file_id,
                    parse_result=parse_result,
                    create_extraction_job=False,
                )
                source = await db.get(KnowledgeSource, source_id)
                if source is None:
                    raise RuntimeError("解析后知识来源丢失")
                chunks = parse_result.get("chunks") or []
                _set_source_parse_state(
                    source,
                    status=PARSE_STATUS_COMPLETED,
                    chunk_count=len(chunks),
                    char_count=int(parse_result.get("char_count") or 0),
                    error=None,
                )
                await db.commit()
                summary["parsed"] += 1
                # 2026-10-28：解析完成即把原文分片交给后台索引，不再等知识提取 finalize。
                # 这样"资料已可检索"与"知识已抽取"解耦：提取之前也能用 read_knowledge/search
                # 找到原文；finalize 只负责结构化知识索引。
                try:
                    from services.knowledge_index_backfill import enqueue_pending_knowledge_index

                    enqueue_pending_knowledge_index(project_id=int(project_id), job_id=None)
                except Exception:  # 索引投递是旁路，不能影响解析结果
                    logger.warning(
                        "enqueue chunk index after parse failed project_id=%s source_id=%s",
                        project_id,
                        source_id,
                        exc_info=True,
                    )
            except Exception as exc:  # noqa: BLE001 - 单份失败要如实写回来源
                logger.exception(
                    "document source parse failed project_id=%s source_id=%s", project_id, source_id
                )
                await db.rollback()
                source = await db.get(KnowledgeSource, source_id)
                if source is not None:
                    _set_source_parse_state(
                        source,
                        status=PARSE_STATUS_FAILED,
                        error=str(exc)[:1000],
                    )
                    await db.commit()
                summary["failed"].append({"source_id": source_id, "error": str(exc)})
                summary["success"] = False
    summary["message"] = (
        f"文档解析完成：{summary['parsed']}/{summary['total']} 份"
        if summary["success"]
        else f"文档解析完成 {summary['parsed']}/{summary['total']} 份，{len(summary['failed'])} 份失败"
    )
    return summary


async def wait_for_document_sources_parsed(
    db: AsyncSession,
    *,
    project_id: int,
    source_ids: Iterable[int],
    timeout_seconds: float = 900.0,
    poll_interval_seconds: float = 2.0,
    progress_callback: Any = None,
    sleep: Any = None,
    clock: Any = None,
) -> Dict[str, Any]:
    """等待来源解析完成；返回 ``ready`` 与逐来源状态。

    只等待 `parse_status=parsing` 的来源；历史来源（无该字段）直接视为完成。
    """
    from app.models.knowledge_v2 import KnowledgeSource

    ids = sorted({int(value) for value in source_ids if value is not None})
    if not ids:
        return {"ready": True, "statuses": {}, "failed": [], "pending": []}
    sleep = sleep or asyncio.sleep
    clock = clock or time.monotonic
    deadline = clock() + max(1.0, float(timeout_seconds or 0))
    while True:
        result = await db.execute(
            select(KnowledgeSource)
            .where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.id.in_(ids),
            )
            .execution_options(populate_existing=True)
        )
        rows = list(result.scalars().all())
        statuses = {int(row.id): source_parse_status(row) for row in rows}
        failed = [source_id for source_id in ids if statuses.get(source_id) == PARSE_STATUS_FAILED]
        pending = [
            source_id
            for source_id in ids
            if statuses.get(source_id) not in (PARSE_STATUS_COMPLETED, PARSE_STATUS_FAILED)
        ]
        if not pending:
            return {"ready": not failed, "statuses": statuses, "failed": failed, "pending": []}
        if clock() >= deadline:
            return {
                "ready": False,
                "timeout": True,
                "statuses": statuses,
                "failed": failed,
                "pending": pending,
            }
        if callable(progress_callback):
            try:
                await progress_callback({
                    "message": f"文档解析中，剩余 {len(pending)} 份等待完成",
                    "progress": {"pending": len(pending), "total": len(ids)},
                })
            except Exception:  # 进度是旁路，不能影响等待
                logger.debug("document parse progress callback failed", exc_info=True)
        remaining = max(0.0, deadline - clock())
        await sleep(min(max(0.2, float(poll_interval_seconds or 2.0)), remaining))
