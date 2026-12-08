"""Document datasource evidence helpers.

This module contains datasource classification and document-chunk evidence
assembly used by Harness tools and ontology evidence assembly. It intentionally
does not execute knowledge extraction, call LLMs, or start legacy execution flows.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.log_config import get_logger

logger = get_logger(__name__)


DOCUMENT_SOURCE_TYPE = "document_source"


def is_document_source(datasource: Any) -> bool:
    return str(getattr(datasource, "type", "") or "").lower() == DOCUMENT_SOURCE_TYPE


def datasource_can_sync_data(datasource: Any) -> bool:
    if is_document_source(datasource):
        return False
    config = getattr(datasource, "config", None) or {}
    if not isinstance(config, dict):
        return True
    capabilities = config.get("capabilities") if isinstance(config.get("capabilities"), dict) else {}
    if config.get("can_sync_data") is False or capabilities.get("can_sync_data") is False:
        return False
    return True


async def load_document_chunks_for_datasource(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    offset: int = 0,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Load persisted document chunks in a normalized shape."""
    try:
        from sqlalchemy import select
        from app.models import DocumentChunk

        query = (
            select(DocumentChunk)
            .where(
                DocumentChunk.project_id == int(project_id),
                DocumentChunk.datasource_id == int(datasource_id),
            )
            .order_by(DocumentChunk.chunk_index.asc())
        )
        if limit is not None:
            query = query.where(DocumentChunk.content != "").offset(offset).limit(limit)
        rows = (await db.execute(query)).scalars().all()
    except Exception as exc:
        if limit is not None:
            raise
        logger.warning("Failed to load document_chunks for datasource %s: %s", datasource_id, exc)
        return []

    chunks: List[Dict[str, Any]] = []
    for index, row in enumerate(rows):
        content = str(getattr(row, "content", "") or "").strip()
        if not content:
            continue
        chunks.append({
            "chunk_id": getattr(row, "chunk_key", None) or str(getattr(row, "chunk_index", index)),
            "chunk_index": getattr(row, "chunk_index", index),
            "chapter_no": getattr(row, "chapter_no", None),
            "chapter_title": getattr(row, "chapter_title", None),
            "title": getattr(row, "chapter_title", None),
            "text": content,
            "content": content,
            "summary": getattr(row, "summary", None),
            "keywords": getattr(row, "keywords", None) or [],
            "token_count": getattr(row, "token_count", None),
            "char_count": getattr(row, "char_count", None) or len(content),
            "source_ref": getattr(row, "source_ref", None) or {},
        })
    return chunks


def build_document_evidence_from_datasource(datasource: Any, *, content: Optional[str] = None) -> Dict[str, Any]:
    config = getattr(datasource, "config", None) or {}
    if not isinstance(config, dict):
        config = {}
    metadata = config.get("document_metadata") if isinstance(config.get("document_metadata"), dict) else {}
    parse_result = config.get("document_parse_result") if isinstance(config.get("document_parse_result"), dict) else {}

    raw_chunks = []
    for source in (metadata.get("chunks"), parse_result.get("chunks")):
        if isinstance(source, list) and source:
            raw_chunks = source
            break
    chunks: List[Dict[str, Any]] = []
    for index, chunk in enumerate(raw_chunks or []):
        if isinstance(chunk, dict):
            text = str(chunk.get("text") or chunk.get("content") or chunk.get("summary") or "").strip()
            chunk_id = chunk.get("chunk_id") or chunk.get("id") or chunk.get("chunk_index") or index
            title = chunk.get("chapter_title") or chunk.get("section_title")
        else:
            text = str(chunk or "").strip()
            chunk_id = index
            title = None
        if text:
            chunks.append({
                "chunk_id": str(chunk_id),
                "chunk_index": index,
                "title": title,
                "text": text,
            })

    text_candidates = [
        content,
        metadata.get("text"),
        metadata.get("content"),
        parse_result.get("text"),
        parse_result.get("text_preview"),
    ]
    text = next((str(item).strip() for item in text_candidates if str(item or "").strip()), "")
    if not text and chunks:
        text = "\n\n".join(chunk["text"] for chunk in chunks)

    name = (
        metadata.get("file_name")
        or metadata.get("name")
        or metadata.get("title")
        or config.get("file_name")
        or getattr(datasource, "name", None)
        or f"文档源 {getattr(datasource, 'id', '')}".strip()
    )
    content_type = (
        metadata.get("content_type")
        or metadata.get("mime_type")
        or config.get("content_type")
        or "text/plain"
    )
    return {
        "source_type": DOCUMENT_SOURCE_TYPE,
        "datasource_id": getattr(datasource, "id", None),
        "datasource_name": getattr(datasource, "name", None),
        "document_name": name,
        "content_type": content_type,
        "text": text,
        "chunks": chunks,
        "chunk_count": len(chunks) or int(metadata.get("chunk_count") or 0),
        "char_count": len(text) or int(metadata.get("char_count") or 0),
        "metadata": metadata,
    }


async def sample_document_chunks(db, datasource, *, offset: int, limit: int) -> dict:
    """Read a bounded evidence page, including datasets predating persisted chunks."""
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("文档 offset 需为非负整数，sample_size 可取 1–100")
    source = {"project_id": datasource.project_id, "datasource_id": datasource.id}
    chunks = await load_document_chunks_for_datasource(db, **source, offset=offset, limit=limit + 1)
    if not chunks and (offset == 0 or not await load_document_chunks_for_datasource(db, **source, limit=1)):
        legacy = build_document_evidence_from_datasource(datasource)
        chunks = legacy["chunks"][offset:offset + limit + 1]
        if not legacy["chunks"] and legacy["text"]:
            # Legacy documents may contain only text. Expose addressable 4k-character spans.
            content = legacy["text"]
            for index in range(offset, min(offset + limit + 1, (len(content) + 4095) // 4096)):
                start = index * 4096
                chunks.append({"chunk_index": index, "text": content[start:start + 4096],
                               "source_ref": {"char_offset": start, "datasource_id": datasource.id}})
    return {"datasource_id": datasource.id, "datasource_name": datasource.name, "offset": offset,
            "chunks": chunks[:limit], "has_more": len(chunks) > limit}


async def build_document_evidence_from_datasource_with_chunks(
    db: Any,
    datasource: Any,
    *,
    project_id: Optional[int] = None,
    content: Optional[str] = None,
) -> Dict[str, Any]:
    """Build document evidence, preferring normalized DocumentChunk rows."""
    evidence = build_document_evidence_from_datasource(datasource, content=content)
    resolved_project_id = project_id or getattr(datasource, "project_id", None)
    datasource_id = getattr(datasource, "id", None)
    if resolved_project_id and datasource_id:
        persisted_chunks = await load_document_chunks_for_datasource(
            db,
            project_id=int(resolved_project_id),
            datasource_id=int(datasource_id),
        )
        if persisted_chunks:
            text = "\n\n".join(str(chunk.get("text") or "") for chunk in persisted_chunks if chunk.get("text"))
            evidence["chunks"] = persisted_chunks
            evidence["text"] = text or evidence.get("text") or ""
            evidence["chunk_count"] = len(persisted_chunks)
            evidence["char_count"] = len(text) or evidence.get("char_count") or 0
            metadata = dict(evidence.get("metadata") or {})
            metadata["chunk_storage"] = "document_chunks"
            evidence["metadata"] = metadata
    return evidence


