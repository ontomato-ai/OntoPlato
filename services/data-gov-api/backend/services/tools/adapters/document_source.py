"""Auto-split from adapters.py"""
from __future__ import annotations
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import DataSource


def _absolute_parent_key(document_id: str, parent_key: Any) -> str:
    """把切分阶段的相对父块键（`chapter:<no>` / `document`）补成绝对键。

    切分时还不知道文档 ID，写库时必须补全，否则不同文档的"第 1 章"会撞成同一个父块。
    """
    text = str(parent_key or "").strip() or "document"
    prefix = str(document_id or "").strip() or "document"
    return f"{prefix}:{text}"

logger = logging.getLogger(__name__)
async def adapter_parse_document_source(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Parse a document_source datasource and persist document evidence for AI workbench."""
    datasource_id = payload.get("datasource_id")
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    # 分片默认 900 字（L1 小块）：小块才是检索与逐块抽取单元，1800 字一块会把两三段
    # 不同主题挤进同一块，模型只能二选一；父块（章节）由分片自带，用于账本记账
    chunk_chars = int(payload.get("chunk_chars") or 900)
    if not datasource_id or not project_id:
        return {
            "success": False,
            "completed": False,
            "datasource_id": datasource_id,
            "project_id": project_id,
            "error": "Missing datasource_id or project_id",
            "retry_suggestion": "请补充项目和数据源上下文后重新解析文档。",
        }, "missing_params", False

    try:
        from pathlib import Path
        from app.models.knowledge_v2 import KnowledgeSource
        from services.file_storage import file_storage
        from services.ai_runtime.attachment_tools import parse_document_text

        result = await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
        datasource = result.scalar_one_or_none()
        if datasource is None:
            return {
                "success": False,
                "completed": False,
                "datasource_id": datasource_id,
                "project_id": project_id,
                "error": f"未找到数据源：{datasource_id}",
                "retry_suggestion": "请确认数据源存在且属于当前项目，然后重新执行文档解析。",
            }, "datasource_not_found", False
        if datasource.type != "document_source":
            return {
                "success": False,
                "completed": False,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "datasource_type": datasource.type,
                "error": "该数据源不是文档型建模源",
                "retry_suggestion": "请选择文档型建模源后重新解析。",
            }, "failed", False

        config = dict(datasource.config or {})
        file_path = config.get("file_path") or config.get("file")
        if not file_path:
            return {
                "success": False,
                "completed": False,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "error": "文档型建模源缺少 file_path",
                "retry_suggestion": "请重新上传文档或补充文档路径。",
            }, "missing_params", False

        abs_file_path = str(Path(file_path) if Path(file_path).is_absolute() else file_storage.base_path / file_path)
        file_name = config.get("file_name") or config.get("original_filename") or datasource.name

        enrich = payload.get("enrich")
        if enrich is None:
            enrich = True
        parse_result = await parse_document_text(
            abs_file_path,
            file_name,
            chunk_chars=chunk_chars,
            enrich=bool(enrich),
            project_id=int(project_id),
        )
        enrichment = parse_result.get("enrichment") or {}
        metadata = {
            "file_name": file_name,
            "mime_type": parse_result.get("content_type"),
            "encoding": parse_result.get("encoding"),
            "char_count": parse_result.get("char_count"),
            "chapter_count": parse_result.get("chapter_count"),
            "chunk_count": parse_result.get("chunk_count"),
            "enrichment_enabled": bool(enrichment.get("enabled")),
            "enrichment_status": enrichment.get("status") or "skipped",
            "parse_status": "completed",
            "knowledge_status": (config.get("document_metadata") or {}).get("knowledge_status") or "pending",
        }
        config.update({
            "storage_mode": "document",
            "capabilities": {
                "can_extract_knowledge": True,
                "can_model_ontology": True,
                "can_sync_data": False,
                "has_structured_tables": False,
                "has_document_chunks": True,
            },
            "document_metadata": metadata,
            "document_parse_result": {
                "kind": parse_result.get("kind"),
                "sections": parse_result.get("sections") or [],
                "chapters": parse_result.get("chapters") or [],
                "chunks": parse_result.get("chunks") or [],
                "tables": parse_result.get("tables") or [],
                "enrichment": enrichment,
                "text_preview": (parse_result.get("text") or "")[:4000],
            },
        })
        datasource.config = config
        datasource.status = "ready"

        source_result = await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.datasource_id == int(datasource_id),
                KnowledgeSource.source_kind == "document_source",
            ).order_by(KnowledgeSource.created_at.desc()).limit(1)
        )
        source = source_result.scalar_one_or_none()
        if source is None:
            source = KnowledgeSource(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                source_kind="document_source",
                source_name=file_name,
                source_uri=file_path,
                created_by=getattr(conversation, "created_by", None),
            )
            db.add(source)
        source.content = parse_result.get("text") or ""
        source.content_type = parse_result.get("content_type")
        source.metadata_json = {
            "source": "data_access_document_source",
            "parse_kind": parse_result.get("kind"),
            "sections": parse_result.get("sections") or [],
            "chapters": parse_result.get("chapters") or [],
            "chunks": parse_result.get("chunks") or [],
            "enrichment": enrichment,
            "chapter_count": parse_result.get("chapter_count"),
            "chunk_count": parse_result.get("chunk_count"),
        }

        from app.models import DocumentChunk

        await db.execute(delete(DocumentChunk).where(DocumentChunk.datasource_id == int(datasource_id)))
        document_id = f"document-source-{int(datasource_id)}"
        for index, chunk in enumerate(parse_result.get("chunks") or []):
            if not isinstance(chunk, dict):
                continue
            content = str(chunk.get("content") or chunk.get("text") or "").strip()
            if not content:
                continue
            chunk_index = int(chunk.get("chunk_index") if chunk.get("chunk_index") is not None else index)
            db.add(DocumentChunk(
                document_id=document_id,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                file_id=config.get("file_id"),
                chapter_no=chunk.get("chapter_no"),
                chapter_title=chunk.get("chapter_title"),
                chunk_index=chunk_index,
                chunk_key=str(chunk.get("chunk_id") or chunk.get("chunk_key") or f"{document_id}:chunk:{chunk_index}"),
                content=content,
                summary=str(chunk.get("summary") or content[:160]),
                keywords=chunk.get("keywords") if isinstance(chunk.get("keywords"), list) else [],
                token_count=int(chunk.get("token_count") or max(1, len(content) // 2)),
                char_count=int(chunk.get("char_count") or len(content)),
                embedding_id=chunk.get("embedding_id"),
                source_ref={
                    "chapter_no": chunk.get("chapter_no"),
                    "chapter_title": chunk.get("chapter_title"),
                    "chunk_index": chunk_index,
                    # 父子块（L1/L2）：父块=章节，绝对键带上文档 ID
                    "parent_key": _absolute_parent_key(document_id, chunk.get("parent_key")),
                    "parent_title": chunk.get("parent_title") or chunk.get("chapter_title"),
                    "parent_start_line": chunk.get("parent_start_line"),
                    "parent_end_line": chunk.get("parent_end_line"),
                    "parent_chunk_index": chunk.get("parent_chunk_index"),
                    # 行号与页码锚点（有页信息时才有 page_*，否则为 None，不猜）
                    "start_line": chunk.get("start_line"),
                    "end_line": chunk.get("end_line"),
                    "page_start": chunk.get("page_start"),
                    "page_end": chunk.get("page_end"),
                    "enrichment_source": chunk.get("enrichment_source"),
                    "candidate_entities": chunk.get("candidate_entities") or [],
                    "candidate_relations": chunk.get("candidate_relations") or [],
                    "candidate_events": chunk.get("candidate_events") or [],
                    "modeling_hints": chunk.get("modeling_hints") or [],
                },
            ))

        await db.commit()
        chapter_count = int(metadata.get("chapter_count") or 0)
        chunk_count = int(metadata.get("chunk_count") or 0)
        return {
            "success": True,
            "completed": True,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
            "datasource_name": datasource.name,
            "datasource_type": datasource.type,
            "document_metadata": metadata,
            "chapter_count": chapter_count,
            "chunk_count": chunk_count,
            "summary": f"文档解析完成：识别出 {chapter_count} 个章节、{chunk_count} 个文本分块，可继续用于知识提取和本体建模。",
            "action_links": [],
            "parsed_at": datetime.now().isoformat(),
        }, "completed", True
    except Exception as exc:
        logger.exception(f"parse_document_source failed for datasource {datasource_id}: {exc}")
        return {
            "success": False,
            "completed": False,
            "datasource_id": datasource_id,
            "project_id": project_id,
            "error": str(exc),
            "failure_stage": "parse_document_source",
            "retry_suggestion": "请检查文档文件是否存在、编码是否可读，然后重新解析。",
        }, "failed", False


