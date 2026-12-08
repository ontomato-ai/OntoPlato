"""检索质量：记录召回事实、按确定性信号标记"被采纳"、给出可读的统计。

**为什么"采纳"必须是确定性信号**：模型说"我用了这条依据"不能作为统计口径。这里只用两种
可观测事实：

1. **依据写入**：后续保存的知识依据引用了这次返回的某个分片（`mark_adopted_by_evidence`）；
2. **按引用回读**：后续按 `source_chunk_refs` 回读了这次返回的某个分片（`mark_adopted_by_chunk_refs`）。

统计要能区分两类完全不同的问题：

- `zero_hit`：**召回没找到**（问题/关键词/门限）；
- `hit_count > 0 且 adopted_count == 0`：**找到但没被采用**（排序、门限或模型没用）。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_v2 import KnowledgeRetrievalLog
from services.knowledge_chunk_link import resolve_chunk_link

logger = logging.getLogger(__name__)

MAX_LOGGED_HITS = 20
DEFAULT_ADOPTION_LOOKBACK_HOURS = 24
MAX_LOGS_SCANNED = 200


def _text(value: Any) -> str:
    return str(value or "").strip()


def _hit_key(hit: Mapping[str, Any]) -> tuple:
    return (
        _text(hit.get("hit_type")),
        _text(hit.get("knowledge_type")),
        hit.get("knowledge_id"),
        _text(hit.get("chunk_key")),
        hit.get("chunk_index"),
    )


def _hit_snapshot(item: Mapping[str, Any], *, rank: int) -> dict:
    return {
        "rank": rank,
        "hit_type": _text(item.get("hit_type")) or "knowledge",
        "knowledge_type": _text(item.get("_type") or item.get("type")),
        "knowledge_id": item.get("knowledge_id") or item.get("id"),
        "chunk_key": _text(item.get("chunk_key") or item.get("chunk_id")),
        "chunk_index": item.get("chunk_index"),
        "document_id": _text(item.get("document_id")),
        "score": float(item.get("score") or 0.0),
        "name": _text(item.get("name"))[:120],
    }


async def record_retrieval(
    session: AsyncSession,
    *,
    project_id: int,
    query: str,
    semantic_result: Mapping[str, Any],
    session_id: Optional[str] = None,
) -> Optional[int]:
    """记录一次召回（best-effort：日志写失败绝不影响检索本身）。"""
    try:
        items = semantic_result.get("items")
        items = items if isinstance(items, list) else []
        hits = [_hit_snapshot(item, rank=index) for index, item in enumerate(items[:MAX_LOGGED_HITS])]
        scope = semantic_result.get("evidence_scope")
        row = KnowledgeRetrievalLog(
            project_id=int(project_id),
            session_id=_text(session_id) or None,
            query=_text(query)[:2000],
            retrieval_mode=_text(semantic_result.get("retrieval_mode")) or "vector",
            degraded_reason=_text(semantic_result.get("degraded_reason")) or None,
            keywords=list(semantic_result.get("keywords") or []),
            evidence_scope=dict(scope) if isinstance(scope, Mapping) else {},
            score_gate=dict(semantic_result.get("score_gate") or {}) if isinstance(semantic_result.get("score_gate"), Mapping) else {},
            hit_count=len(items),
            zero_hit=not items,
            evidence_sufficient=bool(semantic_result.get("evidence_sufficient")),
            hits=hits,
            adopted_hits=[],
            adopted_count=0,
            created_at=datetime.now(),
        )
        session.add(row)
        await session.flush()
        return int(row.id)
    except Exception as exc:  # pragma: no cover - 观测不应影响主链路
        logger.warning("record_retrieval failed for project %s: %s", project_id, exc)
        return None


async def _recent_logs(
    session: AsyncSession,
    *,
    project_id: int,
    lookback_hours: int = DEFAULT_ADOPTION_LOOKBACK_HOURS,
) -> List[KnowledgeRetrievalLog]:
    since = datetime.now() - timedelta(hours=max(1, int(lookback_hours or DEFAULT_ADOPTION_LOOKBACK_HOURS)))
    rows = (
        await session.execute(
            select(KnowledgeRetrievalLog)
            .where(
                KnowledgeRetrievalLog.project_id == int(project_id),
                KnowledgeRetrievalLog.created_at >= since,
            )
            .order_by(KnowledgeRetrievalLog.created_at.desc())
            .limit(MAX_LOGS_SCANNED)
        )
    ).scalars().all()
    return list(rows)


async def _mark_hits(
    session: AsyncSession,
    *,
    project_id: int,
    predicate,
    adopted_by: str,
    lookback_hours: int = DEFAULT_ADOPTION_LOOKBACK_HOURS,
) -> int:
    marked = 0
    now_iso = datetime.now().isoformat(timespec="seconds")
    for row in await _recent_logs(session, project_id=project_id, lookback_hours=lookback_hours):
        hits = row.hits if isinstance(row.hits, list) else []
        # 关键：先**拷贝**再追加。直接改 `row.adopted_hits` 这个已加载列表会同时改掉
        # SQLAlchemy 记录的"旧值"，flush 比较时新旧相等 → UPDATE 被跳过（实测踩过：
        # adopted_count 落库了，adopted_hits 一直是空列表）。
        adopted = [dict(item) for item in row.adopted_hits] if isinstance(row.adopted_hits, list) else []
        adopted_keys = {_hit_key(item) for item in adopted if isinstance(item, Mapping)}
        added = 0
        for hit in hits:
            if not isinstance(hit, Mapping) or not predicate(hit):
                continue
            key = _hit_key(hit)
            if key in adopted_keys:
                continue
            adopted.append({**dict(hit), "adopted_by": adopted_by, "adopted_at": now_iso})
            adopted_keys.add(key)
            added += 1
        if added:
            row.adopted_hits = adopted
            row.adopted_count = len(adopted)
            marked += added
    if marked:
        await session.flush()
    return marked


async def mark_adopted_by_evidence(
    session: AsyncSession,
    *,
    project_id: int,
    source_id: Optional[int],
    chunk_index: Optional[int],
    chunk_key: Optional[str] = None,
    lookback_hours: int = DEFAULT_ADOPTION_LOOKBACK_HOURS,
) -> int:
    """知识依据写入了某个分片 → 之前返回过它的那几次召回算"被采纳"。"""
    normalized_key = _text(chunk_key)

    def _predicate(hit: Mapping[str, Any]) -> bool:
        if chunk_index is not None and hit.get("chunk_index") == chunk_index:
            return True
        if normalized_key and _text(hit.get("chunk_key")) == normalized_key:
            return True
        return False

    return await _mark_hits(
        session,
        project_id=project_id,
        predicate=_predicate,
        adopted_by="evidence_write",
        lookback_hours=lookback_hours,
    )


async def mark_adopted_by_chunk_refs(
    session: AsyncSession,
    *,
    project_id: int,
    chunk_refs: Iterable[Any],
    lookback_hours: int = DEFAULT_ADOPTION_LOOKBACK_HOURS,
) -> int:
    """按引用回读了某分片 → 之前返回过它的那几次召回算"被采纳"。"""
    resolved: List[dict] = []
    for ref in chunk_refs or []:
        if isinstance(ref, Mapping):
            link = resolve_chunk_link(locator=ref, payload=ref)
        else:
            link = resolve_chunk_link(locator={"source_chunk_ref": ref}, payload={"source_chunk_ref": ref})
        if link["chunk_index"] is not None or link["chunk_key"]:
            resolved.append(link)
    if not resolved:
        return 0

    def _predicate(hit: Mapping[str, Any]) -> bool:
        for link in resolved:
            if link["chunk_index"] is not None and hit.get("chunk_index") == link["chunk_index"]:
                return True
            if link["chunk_key"] and _text(hit.get("chunk_key")) == link["chunk_key"]:
                return True
        return False

    return await _mark_hits(
        session,
        project_id=project_id,
        predicate=_predicate,
        adopted_by="chunk_readback",
        lookback_hours=lookback_hours,
    )


async def retrieval_quality_summary(
    session: AsyncSession,
    *,
    project_id: int,
    days: int = 7,
    examples: int = 5,
) -> dict:
    """项目检索质量统计：既能看总量，也能看"哪类问题在漏"。"""
    since = datetime.now() - timedelta(days=max(1, int(days or 7)))
    rows = (
        await session.execute(
            select(KnowledgeRetrievalLog)
            .where(
                KnowledgeRetrievalLog.project_id == int(project_id),
                KnowledgeRetrievalLog.created_at >= since,
            )
            .order_by(KnowledgeRetrievalLog.created_at.desc())
            .limit(2000)
        )
    ).scalars().all()

    total = len(rows)
    zero_hit = [row for row in rows if row.zero_hit]
    found_not_adopted = [
        row for row in rows if not row.zero_hit and int(row.adopted_count or 0) == 0
    ]
    adopted = [row for row in rows if int(row.adopted_count or 0) > 0]
    served_hits = sum(int(row.hit_count or 0) for row in rows)
    adopted_hits = sum(int(row.adopted_count or 0) for row in rows)
    by_mode: Dict[str, int] = {}
    for row in rows:
        mode = _text(row.retrieval_mode) or "vector"
        by_mode[mode] = by_mode.get(mode, 0) + 1
    degraded = sum(1 for row in rows if _text(row.degraded_reason))

    return {
        "project_id": int(project_id),
        "days": max(1, int(days or 7)),
        "searches": total,
        "zero_hit_searches": len(zero_hit),
        "found_but_not_adopted_searches": len(found_not_adopted),
        "adopted_searches": len(adopted),
        "served_hits": served_hits,
        "adopted_hits": adopted_hits,
        "hit_adoption_rate": round(adopted_hits / served_hits, 4) if served_hits else 0.0,
        "search_adoption_rate": round(len(adopted) / total, 4) if total else 0.0,
        "degraded_searches": degraded,
        "by_retrieval_mode": by_mode,
        # 两类漏法的样例：召回没找到 vs 找到没被采用——处置完全不同
        "zero_hit_examples": [_text(row.query)[:120] for row in zero_hit[: max(1, int(examples))]],
        "found_but_not_adopted_examples": [
            {
                "query": _text(row.query)[:120],
                "hits": int(row.hit_count or 0),
                "mode": _text(row.retrieval_mode),
            }
            for row in found_not_adopted[: max(1, int(examples))]
        ],
        "top_adopted_queries": [
            {"query": _text(row.query)[:120], "adopted": int(row.adopted_count or 0)}
            for row in sorted(adopted, key=lambda item: int(item.adopted_count or 0), reverse=True)[: max(1, int(examples))]
        ],
    }
