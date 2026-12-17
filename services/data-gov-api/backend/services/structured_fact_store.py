"""结构化事实持久化与查询（structured_document_facts）。"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import delete, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models import StructuredDocumentFact

logger = get_logger(__name__)

BATCH_SIZE = 1000


async def persist_parsed_facts(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: int,
    parsed: Any,
) -> dict[str, Any]:
    """整份替换某来源的结构化事实（解析结果视为权威快照）。"""
    await db.execute(delete(StructuredDocumentFact).where(
        StructuredDocumentFact.project_id == int(project_id),
        StructuredDocumentFact.source_id == int(source_id),
    ))
    rows = [
        {
            "project_id": int(project_id),
            "source_id": int(source_id),
            "fact_type": item.fact_type,
            "fact_key": item.fact_key,
            "parent_key": item.parent_key or None,
            "name": item.name or None,
            "path": item.path or None,
            "payload": item.payload,
        }
        for item in parsed.items
    ]
    for start in range(0, len(rows), BATCH_SIZE):
        await db.execute(insert(StructuredDocumentFact), rows[start:start + BATCH_SIZE])
    await db.flush()
    return {
        "parser": parsed.parser,
        "fact_total": len(rows),
        "summary": parsed.summary,
    }


async def count_facts(db: AsyncSession, *, project_id: int, source_id: int) -> int:
    return int(await db.scalar(
        select(func.count(StructuredDocumentFact.id)).where(
            StructuredDocumentFact.project_id == int(project_id),
            StructuredDocumentFact.source_id == int(source_id),
        )
    ) or 0)


async def query_facts(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: int,
    fact_type: str = "all",
    query: str = "",
    limit: int = 20,
) -> list[dict[str, Any]]:
    stmt = select(StructuredDocumentFact).where(
        StructuredDocumentFact.project_id == int(project_id),
        StructuredDocumentFact.source_id == int(source_id),
    )
    if fact_type and fact_type != "all":
        stmt = stmt.where(StructuredDocumentFact.fact_type == fact_type)
    if query.strip():
        pattern = f"%{query.strip()}%"
        stmt = stmt.where(or_(
            StructuredDocumentFact.name.ilike(pattern),
            StructuredDocumentFact.path.ilike(pattern),
            StructuredDocumentFact.parent_key.ilike(pattern),
        ))
    rows = (await db.execute(stmt.limit(max(1, min(200, int(limit)))))).scalars().all()
    return [
        {
            "fact_type": row.fact_type,
            "fact_key": row.fact_key,
            "name": row.name,
            "path": row.path,
            "parent_key": row.parent_key,
            "payload": row.payload or {},
        }
        for row in rows
    ]


async def facts_summary(db: AsyncSession, *, project_id: int, source_id: int) -> dict[str, int]:
    rows = (await db.execute(
        select(StructuredDocumentFact.fact_type, func.count(StructuredDocumentFact.id))
        .where(
            StructuredDocumentFact.project_id == int(project_id),
            StructuredDocumentFact.source_id == int(source_id),
        )
        .group_by(StructuredDocumentFact.fact_type)
    )).all()
    return {str(fact_type): int(total) for fact_type, total in rows}
