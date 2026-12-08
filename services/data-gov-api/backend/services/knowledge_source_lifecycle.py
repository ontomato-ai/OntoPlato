"""知识来源的生命周期标记：数据源删除后「保留但标记来源已删」。

2026-10-09 用户拍板的口径：
- 数据源被删除时，从它提取出来的知识**不销毁**（知识是独立资产，LLM 提取成本不可恢复，
  且 `knowledge_sources.datasource_id` 早就设计成 `ON DELETE SET NULL`）；
- 但来源上必须留下**确定性标记**，否则「重新上传同一个文件 / 重新建模」会把旧素材
  当成当前证据带进来——这正是用户报告的问题形态；
- 检索、词表、建模证据收集**默认排除**已标记的来源及其派生产物，需要时必须显式要求包含。

标记落在 `knowledge_sources.metadata_json` 的 `source_removed` 键上（JSON 列，无需迁移）：
`{"datasource_id": 123, "datasource_name": "...", "removed_at": "2026-10-09T...Z", "by_user_id": 1}`。

刻意不做的事：**不回溯猜测历史行**。`datasource_id IS NULL` 的历史来源既可能是「数据源已删」，
也可能是「文档类来源天然不挂数据源」，无法区分；只对本次新发生的删除写标记，
历史存量由运维脚本按需处理（见 `docs/lessons/`）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

from sqlalchemy import ColumnElement, or_, select, true

from app.time_utils import utc_now

SOURCE_REMOVED_KEY = "source_removed"
SOURCE_REMOVED_REASON = "datasource_deleted"


def _metadata_of(source: Any) -> dict[str, Any]:
    if source is None:
        return {}
    raw = source if isinstance(source, Mapping) else getattr(source, "metadata_json", None)
    return dict(raw) if isinstance(raw, Mapping) else {}


def source_is_removed(source: Any) -> bool:
    """来源是否已被标记「来源已删」。支持 ORM 行、metadata dict、None。"""
    return bool(_metadata_of(source).get(SOURCE_REMOVED_KEY))


def source_removed_payload(source: Any) -> dict[str, Any] | None:
    """透出给 API/前端的「来源已删」说明；未标记时返回 None。"""
    payload = _metadata_of(source).get(SOURCE_REMOVED_KEY)
    return dict(payload) if isinstance(payload, Mapping) else None


def build_source_removed_marker(
    *,
    datasource_id: int,
    datasource_name: str | None = None,
    datasource_type: str | None = None,
    user_id: int | None = None,
    removed_at: datetime | None = None,
) -> dict[str, Any]:
    """构造写入 `metadata_json` 的标记体（确定性字段，便于回读与审计）。"""
    moment = removed_at or utc_now()
    return {
        "datasource_id": int(datasource_id),
        "datasource_name": str(datasource_name or ""),
        "datasource_type": str(datasource_type or ""),
        "reason": SOURCE_REMOVED_REASON,
        "removed_at": moment.isoformat(),
        "by_user_id": int(user_id) if user_id is not None else None,
    }


async def mark_sources_removed_for_datasource(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    datasource_name: str | None = None,
    datasource_type: str | None = None,
    user_id: int | None = None,
    removed_at: datetime | None = None,
) -> int:
    """给某个数据源名下的知识来源打上「来源已删」标记，返回命中行数。

    必须在数据源行**删除之前**调用（删除后 `datasource_id` 会被置空，再也认不出来源）。
    幂等：已带标记的来源不重复写。
    """
    from app.models.knowledge_v2 import KnowledgeSource

    moment = removed_at or utc_now()
    marker = build_source_removed_marker(
        datasource_id=int(datasource_id),
        datasource_name=datasource_name,
        datasource_type=datasource_type,
        user_id=user_id,
        removed_at=moment,
    )
    rows = (
        await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.datasource_id == int(datasource_id),
            )
        )
    ).scalars().all()
    marked = 0
    for source in rows:
        metadata = _metadata_of(source)
        if metadata.get(SOURCE_REMOVED_KEY) == marker:
            continue
        metadata[SOURCE_REMOVED_KEY] = marker
        source.metadata_json = metadata
        marked += 1
    if marked:
        await db.flush()
    return marked


async def list_removed_source_ids(db: Any, *, project_id: int) -> list[int]:
    """列出项目内已标记「来源已删」的知识来源 id。"""
    from app.models.knowledge_v2 import KnowledgeSource

    rows = (
        await db.execute(
            select(KnowledgeSource.id).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.metadata_json[SOURCE_REMOVED_KEY].as_string().is_not(None),
            )
        )
    ).scalars().all()
    return [int(value) for value in rows if value is not None]


async def removed_extraction_job_ids(db: Any, *, project_id: int) -> set[int]:
    """列出「来源已删」的知识提取任务 id。

    知识对象/术语/规则/关系只通过 `created_from_job_id → job.source_id → source` 这条
    间接链回指来源，因此排除已删来源的派生产物时要先解析出这批 job id。
    """
    from app.models.knowledge_v2 import KnowledgeExtractionJob

    source_ids = await list_removed_source_ids(db, project_id=int(project_id))
    if not source_ids:
        return set()
    rows = (
        await db.execute(
            select(KnowledgeExtractionJob.id).where(
                KnowledgeExtractionJob.project_id == int(project_id),
                KnowledgeExtractionJob.source_id.in_(source_ids),
            )
        )
    ).scalars().all()
    return {int(value) for value in rows if value is not None}


def exclude_removed_origin(
    column: Any,
    removed_job_ids: Iterable[int],
) -> ColumnElement[bool]:
    """构造「排除来源已删派生物」的过滤条件。

    `column` 是知识行的 `created_from_job_id`。必须显式放行 `NULL`：
    SQL 的 `NOT IN` 对 NULL 求值为 NULL，会**连手写/非提取链路的知识一起吞掉**。
    """
    normalized = sorted({int(value) for value in (removed_job_ids or []) if value is not None})
    if not normalized:
        return true()
    return or_(column.is_(None), column.not_in(normalized))


__all__ = [
    "SOURCE_REMOVED_KEY",
    "SOURCE_REMOVED_REASON",
    "build_source_removed_marker",
    "exclude_removed_origin",
    "list_removed_source_ids",
    "mark_sources_removed_for_datasource",
    "removed_extraction_job_ids",
    "source_is_removed",
    "source_removed_payload",
]
