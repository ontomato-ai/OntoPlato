"""原文分片向量检索（chunk_embeddings + pgvector HNSW）。

2026-10-28：98k 片级向量检索不能再用 `memories.embedding::text::vector` 全表扫。
本模块直接查 `chunk_embeddings`（HNSW cosine），join `document_chunks` 取分片元数据，
返回与字面/记忆检索一致的 `document_chunk` 条目，供 RRF 融合。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger

logger = get_logger(__name__)


def _scope_sql(evidence_scope: Optional[Mapping[str, Any]]) -> tuple[list[str], Dict[str, Any]]:
    """证据域 → SQL 条件（只实现能直接映射到 document_chunks 的维度）。"""
    if not isinstance(evidence_scope, Mapping) or not evidence_scope:
        return [], {}

    def _values(key: str) -> list[Any]:
        raw = evidence_scope.get(key)
        if raw is None:
            return []
        raw = raw if isinstance(raw, (list, tuple, set)) else [raw]
        return [item for item in raw if item is not None and str(item).strip()]

    conditions: List[str] = []
    params: Dict[str, Any] = {}
    source_ids = []
    for item in _values("source_ids"):
        try:
            source_ids.append(int(item))
        except (TypeError, ValueError):
            continue
    if source_ids:
        conditions.append(
            "(dc.document_id IN :source_doc_ids "
            "OR dc.source_ref->>'knowledge_source_id' IN :source_id_texts)"
        )
        params["source_doc_ids"] = [f"knowledge-source-{item}" for item in source_ids]
        params["source_id_texts"] = [str(item) for item in source_ids]
    file_ids = [str(item) for item in _values("file_ids")]
    if file_ids:
        conditions.append("dc.file_id IN :file_ids")
        params["file_ids"] = file_ids
    document_ids = [str(item) for item in _values("document_ids")]
    if document_ids:
        conditions.append("dc.document_id IN :document_ids")
        params["document_ids"] = document_ids
    chunk_indexes = []
    for item in _values("chunk_indexes"):
        try:
            chunk_indexes.append(int(item))
        except (TypeError, ValueError):
            continue
    if chunk_indexes:
        conditions.append("dc.chunk_index IN :chunk_indexes")
        params["chunk_indexes"] = chunk_indexes
    chapter_titles = [str(item) for item in _values("chapter_titles")]
    if chapter_titles:
        conditions.append("dc.chapter_title IN :chapter_titles")
        params["chapter_titles"] = chapter_titles
    return conditions, params


async def search_chunk_embeddings(
    db: AsyncSession,
    *,
    project_id: int,
    query_embedding: Iterable[float],
    limit: int = 20,
    evidence_scope: Optional[Mapping[str, Any]] = None,
) -> List[Dict[str, Any]]:
    vector = list(query_embedding or [])
    if not vector:
        return []
    vector_text = "[" + ",".join(f"{float(value):.8f}" for value in vector) + "]"
    scope_conditions, scope_params = _scope_sql(evidence_scope)
    where_scope = (" AND " + " AND ".join(scope_conditions)) if scope_conditions else ""
    sql = (
        "SELECT dc.id, dc.content, dc.summary, dc.chunk_index, dc.chunk_key, "
        "dc.chapter_title, dc.document_id, dc.source_ref, dc.file_id, dc.datasource_id, "
        "1.0 - (ce.embedding <=> CAST(:query_vec AS vector)) AS score "
        "FROM chunk_embeddings ce "
        "JOIN document_chunks dc ON dc.id = ce.chunk_id "
        "WHERE ce.project_id = :project_id"
        f"{where_scope} "
        "ORDER BY ce.embedding <=> CAST(:query_vec AS vector) "
        "LIMIT :limit"
    )
    statement = text(sql)
    expanding = [
        key for key in ("source_doc_ids", "source_id_texts", "file_ids", "document_ids", "chunk_indexes", "chapter_titles")
        if key in scope_params
    ]
    if expanding:
        statement = statement.bindparams(*(bindparam(key, expanding=True) for key in expanding))
    params: Dict[str, Any] = {
        "query_vec": vector_text,
        "project_id": int(project_id),
        "limit": max(1, min(int(limit or 20), 200)),
        **scope_params,
    }
    try:
        rows = (await db.execute(statement, params)).all()
    except Exception as exc:  # 表未迁移/扩展缺失 → 明确降级为空，由调用方继续字面/记忆通道
        logger.warning("chunk_embeddings vector search unavailable: %s", exc)
        return []

    items: List[Dict[str, Any]] = []
    for row in rows:
        content = str(getattr(row, "content", "") or "")
        if not content:
            continue
        source_ref = getattr(row, "source_ref", None)
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        chunk_id = int(getattr(row, "id", 0) or 0)
        chunk_index = int(getattr(row, "chunk_index", 0) or 0)
        score = float(getattr(row, "score", 0.0) or 0.0)
        items.append({
            "_type": "document_chunk",
            "type": "document_chunk",
            "name": str(getattr(row, "chapter_title", "") or ""),
            "content": content,
            "summary": str(getattr(row, "summary", "") or "") or content[:260],
            "score": round(score, 6),
            "confidence": round(score, 6),
            "source_type": "chunk_embedding",
            "source_id": f"document_chunk:{chunk_id}",
            "document_id": str(getattr(row, "document_id", "") or ""),
            "chunk_index": chunk_index,
            "chunk_key": str(getattr(row, "chunk_key", "") or ""),
            "chapter_title": str(getattr(row, "chapter_title", "") or ""),
            "file_id": getattr(row, "file_id", None),
            "datasource_id": getattr(row, "datasource_id", None),
            "evidence": {
                "source_type": "chunk_embedding",
                "source_id": f"document_chunk:{chunk_id}",
                "knowledge_type": "document_chunk",
            },
            "hit_type": "document_chunk",
            "match_reason": "向量相似",
            "chunk_meta": {
                "document_id": str(getattr(row, "document_id", "") or ""),
                "chunk_index": chunk_index,
                "chunk_key": str(getattr(row, "chunk_key", "") or ""),
                "chapter_title": str(getattr(row, "chapter_title", "") or ""),
                "file_id": getattr(row, "file_id", None),
                "datasource_id": getattr(row, "datasource_id", None),
                "source_ref": source_ref,
            },
        })
    return items
