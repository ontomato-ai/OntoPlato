"""文档型数据源路由"""
from .common import *

router = APIRouter()


def _storage_path_basename(file_path: Any) -> str:
    return str(file_path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _download_filename_from_source(datasource: DataSource, config: dict, metadata: dict | None = None) -> str:
    metadata = metadata or {}
    # 归一化导入的数据源（config.template_layout_source == "harness_normalized"）：绑定的是
    # 归一化后的工作簿，下载名必须交代「来自哪个原始文件 + 这是归一化版本」（用户 2026-09-30 拍板），
    # 否则用户下到本地只看到一个内部命名，认不出这是归一化产物。
    if str(config.get("template_layout_source") or "") == "harness_normalized":
        source_name = str(config.get("template_source_file_name") or "").strip()
        bound_name = str(config.get("file_name") or config.get("original_filename") or "").strip()
        extension = ""
        if "." in bound_name:
            extension = "." + bound_name.rsplit(".", 1)[-1]
        elif "." in source_name:
            extension = "." + source_name.rsplit(".", 1)[-1]
        stem = (source_name.rsplit(".", 1)[0] if source_name else "") or _storage_path_basename(
            config.get("file_path") or config.get("file")
        ).rsplit(".", 1)[0]
        if stem:
            return f"{stem}_归一化{extension or '.xlsx'}"
    explicit_name = metadata.get("file_name") or config.get("original_filename") or config.get("file_name")
    if explicit_name:
        return str(explicit_name)
    fallback_name = _storage_path_basename(config.get("file_path") or config.get("file"))
    datasource_name = str(datasource.name or "").strip()
    if datasource_name:
        fallback_ext = ""
        if "." in fallback_name:
            fallback_ext = "." + fallback_name.rsplit(".", 1)[-1]
        if fallback_ext and "." not in datasource_name.rsplit("/", 1)[-1]:
            return f"{datasource_name}{fallback_ext}"
        return datasource_name
    return fallback_name or "source-file"

@router.post("/sources/{datasource_id}/documents/parse")
async def parse_document_source(
    datasource_id: int,
    request: DocumentSourceParseRequest,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """解析或重新解析文档型建模源。"""
    from pathlib import Path as _Path
    from services.ai_runtime.attachment_tools import parse_document_text

    await verify_project_access(project_id, current_user, db)
    datasource = await _get_document_source_or_404(db, project_id=project_id, datasource_id=datasource_id)

    config = dict(datasource.config or {})
    file_path = config.get("file_path") or config.get("file")
    if not file_path:
        raise BadRequestException("文档型建模源缺少 file_path")
    abs_file_path = str(_Path(file_path) if _Path(file_path).is_absolute() else file_storage.base_path / file_path)
    file_name = config.get("file_name") or config.get("original_filename") or datasource.name

    parse_result = await parse_document_text(
        abs_file_path,
        file_name,
        chunk_chars=request.chunk_chars,
        enrich=bool(request.enrich),
        project_id=project_id,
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
        "parser_type": "rule_based",
        "parser_description": "基础解析由确定性文件解析器完成，AI 工作台负责任务编排、执行叙事和后续语义建模。",
        "parse_status": "parsed",
        "knowledge_status": (config.get("document_metadata") or {}).get("knowledge_status") or "pending",
        "modeling_status": "modeling_ready",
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
    await _replace_document_chunks(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
        document_id=f"document-source-{datasource_id}",
        file_id=config.get("file_id"),
        chunks=parse_result.get("chunks") or [],
    )

    source = await _ensure_document_knowledge_source(
        db,
        project_id=project_id,
        datasource=datasource,
        current_user=current_user,
    )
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

    await db.commit()
    await db.refresh(datasource)
    return BaseResponse.ok(
        message="文档解析完成",
        data={
            "datasource_id": datasource.id,
            "document_metadata": metadata,
            "chapter_count": metadata["chapter_count"],
            "chunk_count": metadata["chunk_count"],
            "parse_result": config["document_parse_result"],
        },
    )


@router.get("/sources/{datasource_id}/documents/summary")
async def get_document_source_summary(
    datasource_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取文档型建模源解析概览。"""
    await verify_project_access(project_id, current_user, db)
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
    config = dict(datasource.config or {})
    parse_result = dict(config.get("document_parse_result") or {})
    metadata = dict(config.get("document_metadata") or {})
    chunk_result = await db.execute(
        select(DocumentChunk)
        .where(
            DocumentChunk.project_id == int(project_id),
            DocumentChunk.datasource_id == int(datasource_id),
        )
        .order_by(DocumentChunk.chunk_index.asc())
    )
    stored_chunks = []
    for chunk in chunk_result.scalars().all():
        stored_chunks.append({
            "chunk_id": chunk.chunk_key or str(chunk.chunk_index),
            "chunk_index": chunk.chunk_index,
            "chapter_no": chunk.chapter_no,
            "chapter_title": chunk.chapter_title,
            "content": chunk.content,
            "summary": chunk.summary,
            "keywords": chunk.keywords or [],
            "token_count": chunk.token_count,
            "char_count": chunk.char_count,
            "source_ref": chunk.source_ref or {},
        })
    chunks = stored_chunks or (parse_result.get("chunks") or [])
    if stored_chunks:
        metadata = {
            **metadata,
            "chunk_count": len(stored_chunks),
            "chunk_storage": "document_chunks",
        }
    return BaseResponse.ok(data={
        "datasource_id": datasource.id,
        "name": datasource.name,
        "type": datasource.type,
        "status": datasource.status,
        "capabilities": config.get("capabilities") or {},
        "document_metadata": metadata,
        "sections": parse_result.get("sections") or [],
        "chapters": parse_result.get("chapters") or [],
        "chunks": chunks,
        "text_preview": parse_result.get("text_preview") or "",
        "tables": parse_result.get("tables") or [],
    })


@router.get("/sources/{datasource_id}/documents/download")
async def download_document_source_file(
    datasource_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载文档型建模源原始文件。"""
    await verify_project_access(project_id, current_user, db)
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

    config = dict(datasource.config or {})
    file_path = config.get("file_path") or config.get("file")
    if not file_path:
        raise BadRequestException("文档型建模源缺少 file_path")
    content = await file_storage.read_file(file_path)
    if content is None:
        raise NotFoundException("DocumentSourceFile", datasource_id)

    metadata = dict(config.get("document_metadata") or {})
    file_name = metadata.get("file_name") or config.get("original_filename") or config.get("file_name") or datasource.name
    mime_type = metadata.get("mime_type") or "application/octet-stream"
    quoted_name = quote(str(file_name))
    return Response(
        content=content,
        media_type=mime_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quoted_name}",
        },
    )


@router.get("/sources/{datasource_id}/file/download")
async def download_datasource_file(
    datasource_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载文件型或文档型数据源原始文件。"""
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id,
        )
    )
    datasource = result.scalar_one_or_none()
    if not datasource:
        raise NotFoundException("DataSource", datasource_id)
    if datasource.type not in FILE_SOURCE_TYPES | DOCUMENT_SOURCE_TYPES:
        raise BadRequestException("该数据源不是文件型或文档型数据源")

    config = dict(datasource.config or {})
    metadata = dict(config.get("document_metadata") or {})
    file_path = config.get("file_path") or config.get("file")
    if not file_path:
        raise BadRequestException("数据源缺少 file_path")
    content = await file_storage.read_file(file_path)
    if content is None:
        raise NotFoundException("DataSourceFile", datasource_id)

    file_name = _download_filename_from_source(datasource, config, metadata)
    mime_type = metadata.get("mime_type") or mimetypes.guess_type(str(file_name))[0] or "application/octet-stream"
    quoted_name = quote(str(file_name))
    return Response(
        content=content,
        media_type=mime_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quoted_name}",
        },
    )


