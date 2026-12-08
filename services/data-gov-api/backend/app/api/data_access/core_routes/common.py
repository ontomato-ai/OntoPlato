"""数据接入 - 核心路由（数据源 CRUD + 连接器 + 文件上传 + 连接测试）。"""
from typing import List, Optional, Any, Dict
from datetime import datetime
import uuid
import mimetypes
from fastapi import APIRouter, Depends, UploadFile, File, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload
from urllib.parse import quote

from app.database import get_db
from app.log_config import get_logger
from app.models import User, Project, ProjectMember, DataSource, TableSchema, SyncTask, SchemaChange, ArtifactBundle, ConfirmedLogicalTable, DocumentChunk, OntologyModel
from app.models.knowledge_v2 import KnowledgeExtractionJob, KnowledgeSource, ModelingInputSnapshot, OntologyModelingSession
from app.schemas import (
    DataSourceCreate, DataSourceUpdate, DataSourceResponse,
    ConnectionTestMetadataResponse, ConnectionTestResponse
)
from app.schemas_base import (
    BaseResponse, SchemaChangeResponse,
    TableSchemasResponse, TableSchemaResponse
)
from app.deps import get_current_user
from app.exceptions import NotFoundException, ForbiddenException, BadRequestException
from app.services.project_policy_service import get_project_policy
from services.connector_manager import connector_manager
from services.connectors.base import normalize_table_schemas
from services.file_storage import file_storage
from services.file_parser import FileParser
from services.cdc_service import cdc_service
from app.config import settings

from ..helpers import (
    SourceAnalysisRequest, verify_project_access,
    _detect_file_source_type, _normalize_text_encoding,
    _build_file_analysis_override, _build_connection_test_payload,
    _build_tables_response, _serialize_table_schema_rows,
    _apply_datasource_metadata, _build_sync_task_summary,
    _build_cdc_task_summary, _build_observability_summary,
    _build_sync_readiness,
    PENDING_SCHEMA_CHANGE_STATUSES,
    API_SOURCE_TYPES, FILE_SOURCE_TYPES, DOCUMENT_SOURCE_TYPES, DATABASE_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES
)

logger = get_logger(__name__)


class UploadedFileParseRequest(BaseModel):
    project_id: Optional[int] = Field(None, description="项目 ID（可选，也可通过 query 参数传递）")
    file_path: str = Field(..., min_length=1)
    sheet_index: int = Field(default=0, ge=0)
    encoding: str = Field(default="utf-8")
    delimiter: str = Field(default=",")
    limit: int = Field(default=20, ge=1, le=200)
    layout_sample_rows: int = Field(default=30, ge=5, le=100)
    header_row: Optional[int] = Field(None, description="表头行索引（0-based），None 表示自动推断")


class DocumentSourceParseRequest(BaseModel):
    # 默认 900 字 = L1 小块（检索与逐块抽取单元）；父块（章节）由分片自带，用于账本记账
    chunk_chars: int = Field(default=900, ge=200, le=8000)
    enrich: bool = Field(default=False, description="是否调用 AI 对文档分块补充语义线索")


async def _replace_document_chunks(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    document_id: str,
    file_id: Optional[str],
    chunks: List[Dict[str, Any]],
) -> None:
    await db.execute(delete(DocumentChunk).where(DocumentChunk.datasource_id == int(datasource_id)))
    for index, chunk in enumerate(chunks or []):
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
            file_id=file_id,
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
                "enrichment_source": chunk.get("enrichment_source"),
                "candidate_entities": chunk.get("candidate_entities") or [],
                "candidate_relations": chunk.get("candidate_relations") or [],
                "candidate_events": chunk.get("candidate_events") or [],
                "modeling_hints": chunk.get("modeling_hints") or [],
            },
        ))


async def _get_document_source_or_404(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> DataSource:
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id,
        )
    )
    datasource = result.scalar_one_or_none()
    if not datasource:
        raise NotFoundException("DataSource", datasource_id)
    if datasource.type != "document_source":
        raise BadRequestException("该数据源不是文档型建模源")
    return datasource


def _merge_document_metadata(datasource: DataSource, updates: Dict[str, Any]) -> Dict[str, Any]:
    config = dict(datasource.config or {})
    metadata = {
        **dict(config.get("document_metadata") or {}),
        **updates,
    }
    config["document_metadata"] = metadata
    datasource.config = config
    return metadata


async def _ensure_document_knowledge_source(
    db: AsyncSession,
    *,
    project_id: int,
    datasource: DataSource,
    current_user: User,
) -> KnowledgeSource:
    config = dict(datasource.config or {})
    metadata = dict(config.get("document_metadata") or {})
    parse_result = dict(config.get("document_parse_result") or {})
    file_name = metadata.get("file_name") or config.get("file_name") or config.get("original_filename") or datasource.name
    file_path = config.get("file_path") or config.get("file")

    source_result = await db.execute(
        select(KnowledgeSource).where(
            KnowledgeSource.project_id == project_id,
            KnowledgeSource.datasource_id == datasource.id,
            KnowledgeSource.source_kind == "document_source",
        ).order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id.desc()).limit(1)
    )
    source = source_result.scalar_one_or_none()
    if source is None:
        source = KnowledgeSource(
            project_id=project_id,
            datasource_id=datasource.id,
            source_kind="document_source",
            source_name=file_name,
            source_uri=file_path,
            created_by=current_user.id,
        )
        db.add(source)

    source.source_name = file_name
    source.source_uri = file_path
    source.content = source.content or parse_result.get("text") or parse_result.get("text_preview") or ""
    source.content_type = metadata.get("mime_type") or source.content_type
    source.metadata_json = {
        **dict(source.metadata_json or {}),
        "source": "data_access_document_source",
        "chapters": parse_result.get("chapters") or [],
        "chunks": parse_result.get("chunks") or [],
        "chapter_count": metadata.get("chapter_count"),
        "chunk_count": metadata.get("chunk_count"),
        "char_count": metadata.get("char_count"),
    }
    return source



__all__ = [name for name in globals() if not name.startswith("__")]
