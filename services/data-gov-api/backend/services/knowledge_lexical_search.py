"""原文分片字面检索（pg_trgm）+ 向量/字面 RRF 融合。

背景（2026-10-28）：知识召回此前只有向量通道；`document_chunks.content` 上没有
可用的字面索引，编号/条款号/金额/日期这类"语义近似抓不住"的查询质量差。这里补一条
原文分片字面通道，并与已有语义结果做 RRF 融合：

- 字面通道直接查 `document_chunks`（不依赖分片是否已进入 memory 索引）；
- `pg_trgm` GIN 索引（迁移 `20261028_document_chunks_content_trgm`）加速 `ILIKE '%词%'`；
- RRF 只看排名，不要求两个通道分数同尺度；同一分片两通道都命中会被加权提升；
- 输出字段沿用 `KnowledgeSemanticSearchService._memory_to_item` 的形状，供上层直接消费。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models import DocumentChunk

logger = get_logger(__name__)

RRF_K = 60


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _scope_conditions(evidence_scope: Optional[Mapping[str, Any]]) -> list[Any]:
    """把证据域转成 SQL 过滤；只实现能直接映射到 `document_chunks` 的维度。"""
    if not isinstance(evidence_scope, Mapping) or not evidence_scope:
        return []

    def _values(key: str) -> list[Any]:
        raw = evidence_scope.get(key)
        if raw is None:
            return []
        raw = raw if isinstance(raw, (list, tuple, set)) else [raw]
        return [item for item in raw if item is not None and str(item).strip()]

    conditions: list[Any] = []
    source_ids = []
    for item in _values("source_ids"):
        try:
            source_ids.append(int(item))
        except (TypeError, ValueError):
            continue
    if source_ids:
        conditions.append(
            or_(
                DocumentChunk.document_id.in_([f"knowledge-source-{item}" for item in source_ids]),
                DocumentChunk.source_ref["knowledge_source_id"].as_integer().in_(source_ids),
            )
        )
    file_ids = [str(item) for item in _values("file_ids")]
    if file_ids:
        conditions.append(DocumentChunk.file_id.in_(file_ids))
    document_ids = [str(item) for item in _values("document_ids")]
    if document_ids:
        conditions.append(DocumentChunk.document_id.in_(document_ids))
    chunk_indexes = []
    for item in _values("chunk_indexes"):
        try:
            chunk_indexes.append(int(item))
        except (TypeError, ValueError):
            continue
    if chunk_indexes:
        conditions.append(DocumentChunk.chunk_index.in_(chunk_indexes))
    chapter_titles = [str(item) for item in _values("chapter_titles")]
    if chapter_titles:
        conditions.append(DocumentChunk.chapter_title.in_(chapter_titles))
    return conditions


async def search_document_chunks_lexical(
    db: AsyncSession,
    *,
    project_id: int,
    keywords: Iterable[str],
    limit: int = 50,
    evidence_scope: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """按关键词在原文分片里做字面召回（pg_trgm 可加速）。

    返回 `items` 形状与语义检索的 `document_chunk` 条目一致；`score` 为关键词命中
    比例（0–1），仅用于字面榜内排序，最终与向量榜排名做 RRF。
    """
    cleaned = [str(item).strip() for item in (keywords or []) if str(item or "").strip()]
    cleaned = list(dict.fromkeys([item for item in cleaned if len(item) >= 2]))[:8]
    if not cleaned:
        return {"items": [], "total": 0, "keywords": [], "reason": "no_keywords"}

    conditions = [
        DocumentChunk.content.ilike(f"%{_escape_like(keyword)}%", escape="\\")
        for keyword in cleaned
    ]
    stmt = select(
        DocumentChunk.id,
        DocumentChunk.content,
        DocumentChunk.summary,
        DocumentChunk.chunk_index,
        DocumentChunk.chunk_key,
        DocumentChunk.chapter_title,
        DocumentChunk.document_id,
        DocumentChunk.source_ref,
        DocumentChunk.file_id,
        DocumentChunk.datasource_id,
    ).where(
        DocumentChunk.project_id == int(project_id),
        or_(*conditions),
    )
    for condition in _scope_conditions(evidence_scope):
        stmt = stmt.where(condition)
    stmt = stmt.limit(max(1, min(int(limit or 50), 200)) * 2)

    rows = (await db.execute(stmt)).all()
    items: List[Dict[str, Any]] = []
    for row in rows:
        content = str(getattr(row, "content", "") or "")
        folded = content.casefold()
        matched = [keyword for keyword in cleaned if keyword.casefold() in folded]
        if not matched:
            continue
        score = len(matched) / len(cleaned)
        source_ref = getattr(row, "source_ref", None)
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        chunk_id = int(getattr(row, "id", 0) or 0)
        items.append({
            "_type": "document_chunk",
            "type": "document_chunk",
            "name": str(getattr(row, "chapter_title", "") or ""),
            "content": content,
            "summary": str(getattr(row, "summary", "") or "") or content[:260],
            "score": round(score, 6),
            "confidence": round(score, 6),
            "source_type": "knowledge_semantic_index",
            "source_id": f"document_chunk:{chunk_id}",
            "document_id": str(getattr(row, "document_id", "") or ""),
            "chunk_index": int(getattr(row, "chunk_index", 0) or 0),
            "chunk_key": str(getattr(row, "chunk_key", "") or ""),
            "chapter_title": str(getattr(row, "chapter_title", "") or ""),
            "file_id": getattr(row, "file_id", None),
            "datasource_id": getattr(row, "datasource_id", None),
            "evidence": {
                "source_type": "knowledge_semantic_index",
                "source_id": f"document_chunk:{chunk_id}",
                "knowledge_type": "document_chunk",
            },
            "hit_type": "document_chunk",
            "match_reason": f"原文逐字命中：{', '.join(matched[:4])}",
            "matched_keywords": matched,
            "chunk_meta": {
                "document_id": str(getattr(row, "document_id", "") or ""),
                "chunk_index": int(getattr(row, "chunk_index", 0) or 0),
                "chunk_key": str(getattr(row, "chunk_key", "") or ""),
                "chapter_title": str(getattr(row, "chapter_title", "") or ""),
                "file_id": getattr(row, "file_id", None),
                "datasource_id": getattr(row, "datasource_id", None),
                "source_ref": source_ref,
            },
        })
    items.sort(key=lambda item: (-item["score"], item.get("document_id", ""), item.get("chunk_index", 0)))
    limited = items[: max(1, min(int(limit or 50), 200))]
    return {
        "items": limited,
        "total": len(items),
        "keywords": cleaned,
        "reason": None if limited else "no_lexical_hits",
    }


def _item_key(item: Mapping[str, Any]) -> str:
    item_type = str(item.get("_type") or item.get("type") or "knowledge")
    source_id = str(item.get("source_id") or item.get("id") or "").strip()
    if not source_id:
        source_id = str(item.get("chunk_key") or item.get("content") or "")[:64]
    return f"{item_type}:{source_id}"


def fuse_rrf(
    vector_items: Iterable[Mapping[str, Any]],
    lexical_items: Iterable[Mapping[str, Any]],
    *,
    k: int = RRF_K,
    vector_weight: float = 1.0,
    lexical_weight: float = 1.0,
) -> List[Dict[str, Any]]:
    """按排名做 RRF 融合；返回 score 归一到 1.0 的条目（最高分那条 = 1.0）。

    只依赖排名，不要求两通道分数同尺度；同一 key 在两榜都出现会累加权重。
    """
    merged: Dict[str, Dict[str, Any]] = {}
    for weight, items, channel in (
        (max(0.0, float(vector_weight or 0)), list(vector_items or []), "vector"),
        (max(0.0, float(lexical_weight or 0)), list(lexical_items or []), "lexical"),
    ):
        for rank, item in enumerate(items, start=1):
            if not isinstance(item, Mapping):
                continue
            key = _item_key(item)
            entry = merged.get(key)
            if entry is None:
                entry = {**dict(item), "_rrf": 0.0, "_channels": []}
                merged[key] = entry
            entry["_rrf"] = float(entry.get("_rrf") or 0.0) + weight / (float(k) + rank)
            if channel not in entry["_channels"]:
                entry["_channels"].append(channel)
            # 保留更完整的字段（字面条目有 chunk_meta，向量条目有 context 展开字段）
            for field, value in dict(item).items():
                if entry.get(field) in (None, "", [], {}) and value not in (None, "", [], {}):
                    entry[field] = value
    if not merged:
        return []
    top = max(float(entry.get("_rrf") or 0.0) for entry in merged.values()) or 1.0
    fused: List[Dict[str, Any]] = []
    for entry in merged.values():
        channels = entry.pop("_channels", [])
        entry["score"] = round(float(entry.get("_rrf") or 0.0) / top, 6)
        entry["confidence"] = entry.get("confidence") or entry["score"]
        entry["match_channels"] = channels
        if len(channels) > 1:
            entry["match_reason"] = "语义相近且原文逐字命中"
        entry.pop("_rrf", None)
        fused.append(entry)
    fused.sort(key=lambda item: (-float(item.get("score") or 0.0), _item_key(item)))
    return fused
