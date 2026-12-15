"""知识提取任务路由"""
from fastapi import BackgroundTasks

from .common import *

router = APIRouter()


class KnowledgeExtractionJobCreateRequest(BaseModel):
    """创建知识提取任务记录，并返回统一 AI 工作台启动上下文。"""

    project_id: int
    datasource_id: Optional[int] = None
    snapshot_id: Optional[int] = None
    bundle_id: Optional[str] = None
    source_kind: Optional[str] = None
    source_name: Optional[str] = None
    options: dict = Field(default_factory=dict)
    extract_objects: Optional[bool] = None
    extract_terms: Optional[bool] = None
    extract_rules: Optional[bool] = None
    extract_relations: Optional[bool] = None
    extract_flows: Optional[bool] = None


def _normalize_requested_file_ids(options: dict) -> list[str]:
    """Normalize legacy single-file and new multi-file extraction options."""
    raw_file_ids = options.get("file_ids")
    candidates: list[object] = []
    if isinstance(raw_file_ids, list):
        candidates.extend(raw_file_ids)
    elif raw_file_ids:
        candidates.append(raw_file_ids)
    if options.get("file_id"):
        candidates.insert(0, options.get("file_id"))
    for item in options.get("files") or []:
        if isinstance(item, dict):
            candidates.append(item.get("file_id"))

    seen: set[str] = set()
    normalized: list[str] = []
    for candidate in candidates:
        value = str(candidate or "").strip()
        if value and value not in seen:
            seen.add(value)
            normalized.append(value)
    return normalized


def _serialize_file_context(file_record) -> dict:
    return {
        "file_id": file_record.file_id,
        "file_name": file_record.file_name,
        "file_path": file_record.file_path,
        "file_type": file_record.file_type,
        "file_size": file_record.file_size,
    }


def _build_file_options(file_records: list) -> dict:
    files = [_serialize_file_context(item) for item in file_records]
    primary = files[0] if files else {}
    return {
        "file_id": primary.get("file_id"),
        "file_name": primary.get("file_name"),
        "file_path": primary.get("file_path"),
        "file_type": primary.get("file_type"),
        "file_size": primary.get("file_size"),
        "file_ids": [item["file_id"] for item in files],
        "file_names": [item["file_name"] for item in files if item.get("file_name")],
        "files": files,
    }


def _build_multi_file_source_name(file_records: list) -> str | None:
    if not file_records:
        return None
    if len(file_records) == 1:
        return file_records[0].file_name
    return f"{len(file_records)} 个文档"


def _serialize_job_files(job) -> list[dict]:
    """Return uploaded files linked to a knowledge extraction job."""
    options = job.options_json or {}
    files = options.get("files")
    if not isinstance(files, list) or not files:
        file_id = options.get("file_id")
        file_name = options.get("file_name")
        if not file_id and not file_name:
            return []
        files = [{
            "file_id": file_id,
            "file_name": file_name,
            "file_type": options.get("file_type"),
            "file_size": options.get("file_size"),
        }]

    serialized: list[dict] = []
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            continue
        file_id = str(item.get("file_id") or "").strip()
        file_name = item.get("file_name")
        dedupe_key = file_id or str(file_name or "").strip()
        if not dedupe_key or dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        serialized.append({
            "file_id": file_id or None,
            "file_name": file_name,
            "file_type": item.get("file_type"),
            "file_size": item.get("file_size"),
            "download_url": f"/api/v1/files/{file_id}/download" if file_id else None,
        })
    return serialized


def _resolve_registered_file_path(file_record, *, project_id: int):
    from pathlib import Path

    from app.config import settings

    raw_path = Path(str(file_record.file_path or ""))
    if raw_path.is_absolute():
        return raw_path
    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()
    candidates = (
        storage_root / raw_path,
        # 项目共享工作区是**故意**的候选：知识提取登记的是项目级文件，不是会话私有生成物。
        storage_root / str(project_id) / "workspace" / raw_path,
        storage_root / str(project_id) / raw_path,
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


async def _prepare_document_sources(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int,
    file_records: list,
) -> list:
    """Parse selected documents before Harness execution so evidence is durable."""
    from app.models.knowledge_v2 import KnowledgeSource
    from services.ai_runtime.attachment_tools import inspect_uploaded_file, register_as_knowledge_asset

    sources = []
    for file_record in file_records:
        physical_path = _resolve_registered_file_path(file_record, project_id=project_id)
        if not physical_path.exists():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"知识文档不存在或不可读取：{file_record.file_name}",
            )
        try:
            parse_result = await inspect_uploaded_file(str(physical_path), file_name=file_record.file_name)
            registered = await register_as_knowledge_asset(
                db,
                project_id=project_id,
                user_id=user_id,
                file_name=file_record.file_name,
                object_key=file_record.file_path,
                attachment_id=None,
                file_id=file_record.file_id,
                parse_result=parse_result,
                create_extraction_job=False,
            )
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("Failed to prepare knowledge document %s", file_record.file_name)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"知识文档解析失败：{file_record.file_name}：{exc}",
            ) from exc
        source = await db.get(KnowledgeSource, int(registered["source_id"]))
        if source is not None:
            sources.append(source)
    return sources


def _dispatch_document_source_parse(
    *,
    project_id: int,
    source_ids: list[int],
    user_id: int,
) -> str:
    """把文档解析投递给后台 worker；broker 不可用时退化为进程内异步任务。

    实现收敛在 `services.knowledge_parse_dispatch`：文件摄取 `execute_intake_plan` 复用同一入口，
    避免"一处投递、一处只声明 delegated"的分叉（2026-11-02 真机：资料库摄取后分片恒为 0）。
    """
    from services.knowledge_parse_dispatch import dispatch_document_source_parse

    result = dispatch_document_source_parse(
        project_id=int(project_id),
        source_ids=source_ids,
        user_id=int(user_id),
    )
    return str(result.get("route") or "skipped")


@router.post("/extraction-jobs", status_code=status.HTTP_201_CREATED)
async def create_extraction_job(
    request: KnowledgeExtractionJobCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建知识提取任务记录。

    该接口负责任务记录、文档依据的确定性解析登记和 AI 工作台上下文桥接。
    业务知识抽取与持久化仍由统一 Harness Agent 根据已登记依据完成。
    """
    await verify_project_access(request.project_id, current_user, db)

    from uuid import uuid4
    from app.models import DataSource, File, ModelingInputSnapshot
    from app.models.ai_runtime import ConversationSession

    datasource = None
    if request.datasource_id:
        datasource = await db.scalar(
            select(DataSource).where(
                DataSource.id == request.datasource_id,
                DataSource.project_id == request.project_id,
            )
        )
        if not datasource:
            raise NotFoundException("DataSource", request.datasource_id)

    snapshot = None
    if request.snapshot_id:
        snapshot = await db.scalar(
            select(ModelingInputSnapshot).where(
                ModelingInputSnapshot.id == request.snapshot_id,
                ModelingInputSnapshot.project_id == request.project_id,
            )
        )
        if not snapshot:
            raise NotFoundException("ModelingInputSnapshot", request.snapshot_id)

    options = dict(request.options or {})
    for key in ("extract_objects", "extract_terms", "extract_rules", "extract_relations", "extract_flows"):
        value = getattr(request, key)
        if value is not None:
            options[key] = value

    requested_file_ids = _normalize_requested_file_ids(options)
    source_kind = request.source_kind or ("document" if requested_file_ids else "datasource" if datasource else "artifact_pack")
    file_records = []
    if requested_file_ids:
        result = await db.execute(
            select(File).where(
                File.file_id.in_(requested_file_ids),
                File.project_id == request.project_id,
                File.is_active.is_(True),
                File.deleted_at.is_(None),
            )
        )
        file_record_map = {item.file_id: item for item in result.scalars().all()}
        missing_file_ids = [file_id for file_id in requested_file_ids if file_id not in file_record_map]
        if missing_file_ids:
            raise NotFoundException("File", ", ".join(missing_file_ids))
        file_records = [file_record_map[file_id] for file_id in requested_file_ids]
        source_kind = source_kind or "document"
        options.update(_build_file_options(file_records))

    file_record = file_records[0] if file_records else None
    file_contexts = [_serialize_file_context(item) for item in file_records]
    file_names = [item["file_name"] for item in file_contexts if item.get("file_name")]
    selected_datasources = (
        [{"datasource_id": datasource.id, "datasource_name": datasource.name}]
        if datasource
        else []
    )

    source_name = (
        request.source_name
        or (_build_multi_file_source_name(file_records) if file_records else None)
        or (datasource.name if datasource else None)
        or (getattr(snapshot, "bundle_id", None) if snapshot else None)
        or "知识提取上下文"
    )
    prepared_sources = []
    async_parse_required = False
    if source_kind == "document" and file_records:
        from app.config import settings

        total_file_bytes = sum(int(getattr(item, "file_size", 0) or 0) for item in file_records)
        sync_limit = int(getattr(settings, "KNOWLEDGE_PARSE_SYNC_MAX_BYTES", 8 * 1024 * 1024) or 0)
        async_parse_required = total_file_bytes > max(sync_limit, 0)
        if async_parse_required:
            # 2026-10-28：大文件只登记占位来源，解析交给后台任务；Harness 首次读取资料时
            # 等待解析完成（带进度）。这样大文件不再让 POST /extraction-jobs 等到 600s 超时。
            from services.document_source_parse_service import create_placeholder_document_sources

            prepared_sources = await create_placeholder_document_sources(
                db,
                project_id=request.project_id,
                user_id=current_user.id,
                file_records=file_records,
            )
        else:
            # 小文件保持同步解析：接口返回时资料已可读，既有调用方行为不变。
            prepared_sources = await _prepare_document_sources(
                db,
                project_id=request.project_id,
                user_id=current_user.id,
                file_records=file_records,
            )
        options["knowledge_source_ids"] = [int(item.id) for item in prepared_sources]

    if prepared_sources:
        source = prepared_sources[0]
    else:
        source = KnowledgeSource(
            project_id=request.project_id,
            source_kind=source_kind,
            source_name=source_name,
            datasource_id=request.datasource_id,
            bundle_id=request.bundle_id or (getattr(snapshot, "bundle_id", None) if snapshot else None),
            source_uri=(file_record.file_path if file_record else None),
            content_type=(file_record.file_type if file_record else None),
            metadata_json={
                "snapshot_id": request.snapshot_id,
                "created_from": "ai_workbench_entry",
                "file_id": file_record.file_id if file_record else None,
                "file_name": file_record.file_name if file_record else None,
                "file_path": file_record.file_path if file_record else None,
                "file_type": file_record.file_type if file_record else None,
                "file_size": file_record.file_size if file_record else None,
                "file_ids": [item.file_id for item in file_records],
                "file_names": file_names,
                "files": file_contexts,
            },
            created_by=current_user.id,
        )
        db.add(source)
        await db.flush()

    # 入口不再预建 KnowledgeExtractionJob：知识提取由 Harness 会话执行，
    # Harness 工具在真正开始保存结果时才按需建 job（见 tools/adapters/knowledge.py）。
    # 入口就建一条 pending job 只会在顶栏「后台任务」里留下一个永远不推进的幽灵任务。
    conversation_id = f"conv_{uuid4().hex[:12]}"
    options["conversation_id"] = conversation_id
    # 入口要把「提取请求」作为会话的第一条消息发给 Harness：既让 Agent 真正开工，
    # 也让会话有消息、能出现在会话列表里（列表会过滤掉没有任何消息的空会话）。
    instruction = (
        "请从这些文档提取知识素材：候选业务对象、关系、术语、规则与流程，并提取依据中明确表达的业务问题。"
        if source_kind == "document"
        else "请从该数据源提取知识素材：候选业务对象、关系、术语、规则与流程，并提取依据中明确表达的业务问题。"
    )
    execution_context = {
        "source": "page_action",
        "module": "knowledge_extraction",
        "stage": "extraction",
        "instruction": instruction,
        "project_id": request.project_id,
        "datasource_id": request.datasource_id,
        "snapshot_id": request.snapshot_id,
        "bundle_id": source.bundle_id,
        "source_type": source_kind,
        "source_name": source_name,
        "file_id": file_record.file_id if file_record else None,
        "file_name": file_record.file_name if file_record else None,
        "file_path": file_record.file_path if file_record else None,
        "file_type": file_record.file_type if file_record else None,
        "file_ids": [item.file_id for item in file_records],
        "file_names": file_names,
        "files": file_contexts,
        "knowledge_source_ids": [int(item.id) for item in prepared_sources],
        "selected_datasources": selected_datasources,
        "params": {
            "datasource_id": request.datasource_id,
            "snapshot_id": request.snapshot_id,
            "bundle_id": source.bundle_id,
            "source_type": source_kind,
            "file_id": file_record.file_id if file_record else None,
            "file_name": file_record.file_name if file_record else None,
            "file_path": file_record.file_path if file_record else None,
            "file_type": file_record.file_type if file_record else None,
            "file_ids": [item.file_id for item in file_records],
            "file_names": file_names,
            "files": file_contexts,
            "knowledge_source_ids": [int(item.id) for item in prepared_sources],
            "selected_datasources": selected_datasources,
            # 入口登记的提取选项（extract_* 等）随会话带给 Harness Agent；
            # 不再有 job 承载它们。
            **{key: value for key, value in options.items() if key != "conversation_id"},
        },
    }
    conversation = ConversationSession(
        conversation_id=conversation_id,
        project_id=request.project_id,
        module="knowledge_extraction",
        stage="extraction",
        title=f"知识提取 - {source_name}",
        status="active",
        owner_user_id=current_user.id,
        # 2026-10-28：把本轮提取的资料范围挂到会话上。Harness 工具建 job 时据此把
        # source_id / knowledge_source_ids 带进 job，finalize 才能按来源索引原文分片。
        related_entity_type="knowledge_source",
        related_entity_id=",".join(
            str(item.id) for item in (prepared_sources or [source])
        ),
    )
    db.add(conversation)
    await db.commit()

    if async_parse_required and prepared_sources:
        # 提交后再投递：worker 必须能读到占位来源与文件登记。
        _dispatch_document_source_parse(
            project_id=request.project_id,
            source_ids=[int(item.id) for item in prepared_sources],
            user_id=current_user.id,
        )

    return BaseResponse.ok(
        message="知识提取会话已创建",
        data={
            "id": None,
            "job_id": None,
            "project_id": request.project_id,
            "datasource_id": request.datasource_id,
            "snapshot_id": request.snapshot_id,
            "source_id": source.id,
            "source_name": source_name,
            "source_type": source_kind,
            "status": "session_ready",
            "conversation_id": conversation_id,
            "execution_context": execution_context,
            "workbench_target": {
                "module": "knowledge_extraction",
                "project_id": request.project_id,
                "conversation_id": conversation_id,
                "execution_context": execution_context,
            },
        },
    )

@router.get("/extraction-jobs")
async def list_extraction_jobs(
    project_id: int = Query(...),
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识提取任务列表"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeExtractionJob).where(
        KnowledgeExtractionJob.project_id == project_id,
    )
    if status_filter:
        query = query.where(KnowledgeExtractionJob.status == status_filter)

    # 总数
    count_query = select(func.count()).select_from(
        query.subquery()
    )
    count_result = await db.execute(count_query)
    total = count_result.scalar() or 0

    # 列表（关联查询数据源名称）
    query = query.options(
        selectinload(KnowledgeExtractionJob.source),
    ).order_by(KnowledgeExtractionJob.created_at.desc()).limit(limit).offset(offset)
    result = await db.execute(query)
    jobs = result.scalars().all()

    # 批量查询数据源名称
    from app.models import DataSource, KnowledgeSource
    datasource_ids = [job.source.datasource_id for job in jobs if job.source and job.source.datasource_id]
    datasource_names = {}
    if datasource_ids:
        ds_result = await db.execute(
            select(DataSource.id, DataSource.name).where(DataSource.id.in_(datasource_ids))
        )
        datasource_names = {ds_id: ds_name for ds_id, ds_name in ds_result.all()}

    items = [
        {
            "id": job.id,
            "project_id": job.project_id,
            "job_type": job.job_type,
            "status": job.status,
            "progress": job.progress,
            "current_step": job.current_step,
            "result_counts": job.result_counts_json or {},
            "error_message": job.error_message,
            "started_at": job.started_at.isoformat() if job.started_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "source_name": (
                job.source.source_name if job.source
                else None
            ),
            "source_type": job.source.source_kind if job.source else None,
            "files": _serialize_job_files(job),
        }
        for job in jobs
    ]

    return BaseResponse.ok(data={"items": items, "total": total})

@router.get("/extraction-jobs/{job_id}")
async def get_extraction_job(
    job_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识提取任务详情"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeExtractionJob).where(
        KnowledgeExtractionJob.id == job_id,
        KnowledgeExtractionJob.project_id == project_id,
    )
    result = await db.execute(query)
    job = result.scalar_one_or_none()

    if not job:
        raise NotFoundException(f"任务 {job_id} 不存在")

    # 关联查询来源名称
    data_source_name = None
    if job.source_id:
        source_result = await db.execute(
            select(KnowledgeSource).where(KnowledgeSource.id == job.source_id)
        )
        source = source_result.scalar_one_or_none()
        if source:
            data_source_name = source.source_name

    # 处理 result_counts：统一字段名并补充缺失数据
    result_counts = job.result_counts_json or {}
    
    # 统一字段名：旧格式 (objects, terms, rules) → 新格式 (objects_count, terms_count, rules_count)
    if result_counts:
        normalized = {}
        normalized["objects_count"] = result_counts.get("objects_count") or result_counts.get("objects", 0)
        normalized["terms_count"] = result_counts.get("terms_count") or result_counts.get("terms", 0)
        normalized["rules_count"] = result_counts.get("rules_count") or result_counts.get("rules", 0)
        normalized["relations_count"] = result_counts.get("relations_count") or result_counts.get("relations", 0)
        normalized["flows_count"] = result_counts.get("flows_count") or result_counts.get("flows", 0)
        result_counts = normalized
    
    # 如果 result_counts 为空且任务已完成，实时查询知识库统计
    if not result_counts and job.status == "completed":
        from sqlalchemy import func
        from app.models.knowledge_v2 import (
            KnowledgeObject, KnowledgeTerm, KnowledgeRule, 
            KnowledgeRelation, KnowledgeFlow
        )
        
        # 查询各类知识数量
        objects_count = await db.scalar(
            select(func.count(KnowledgeObject.id)).where(
                KnowledgeObject.project_id == project_id,
            )
        ) or 0
        
        terms_count = await db.scalar(
            select(func.count(KnowledgeTerm.id)).where(
                KnowledgeTerm.project_id == project_id,
            )
        ) or 0
        
        rules_count = await db.scalar(
            select(func.count(KnowledgeRule.id)).where(
                KnowledgeRule.project_id == project_id,
            )
        ) or 0
        
        relations_count = await db.scalar(
            select(func.count(KnowledgeRelation.id)).where(
                KnowledgeRelation.project_id == project_id,
            )
        ) or 0
        
        flows_count = await db.scalar(
            select(func.count(KnowledgeFlow.id)).where(
                KnowledgeFlow.project_id == project_id
            )
        ) or 0
        
        result_counts = {
            "objects_count": objects_count,
            "terms_count": terms_count,
            "rules_count": rules_count,
            "relations_count": relations_count,
            "flows_count": flows_count,
        }

    # 构造详情数据
    data = {
        "id": job.id,
        "project_id": job.project_id,
        "data_source_id": job.source_id,
        "data_source_name": data_source_name,
        "job_type": job.job_type,
        "status": job.status,
        "progress": job.progress,
        "current_step": job.current_step,
        "result": result_counts,
        "error_message": job.error_message,
        "logs": job.logs or [],
        "files": _serialize_job_files(job),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
    }

    return BaseResponse.ok(data=data)


@router.post("/extraction-jobs/{job_id}/cancel")
async def cancel_extraction_job(
    job_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """取消知识提取任务"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeExtractionJob).where(
        KnowledgeExtractionJob.id == job_id,
        KnowledgeExtractionJob.project_id == project_id,
    )
    result = await db.execute(query)
    job = result.scalar_one_or_none()

    if not job:
        raise NotFoundException(f"任务 {job_id} 不存在")

    if job.status not in ["pending", "running", "parsing", "extracting", "merging", "paused"]:
        raise HTTPException(status_code=400, detail=f"只能取消未完成的任务，当前状态: {job.status}")

    # 更新状态为已取消
    job.status = "cancelled"
    job.completed_at = datetime.now()
    await db.commit()

    return BaseResponse.ok(message="任务已取消")


@router.post("/extraction-jobs/{job_id}/pause", response_model=BaseResponse)
async def pause_extraction_job(
    job_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """暂停知识提取任务：runner 在当前批次边界协作式停止，保留进度。"""
    await verify_project_access(project_id, current_user, db)
    job = (
        await db.execute(
            select(KnowledgeExtractionJob).where(
                KnowledgeExtractionJob.id == job_id,
                KnowledgeExtractionJob.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if not job:
        raise NotFoundException(f"任务 {job_id} 不存在")
    if job.status not in ["pending", "running", "parsing", "extracting", "merging"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"当前状态（{job.status}）不支持暂停",
        )
    job.status = "paused"
    await db.commit()
    return BaseResponse.ok(message="知识提取任务已暂停", data={"id": job.id, "status": job.status})


@router.post("/extraction-jobs/{job_id}/retry")
async def retry_extraction_job(
    job_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重试知识提取任务"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeExtractionJob).where(
        KnowledgeExtractionJob.id == job_id,
        KnowledgeExtractionJob.project_id == project_id,
    )
    result = await db.execute(query)
    job = result.scalar_one_or_none()

    if not job:
        raise NotFoundException(f"任务 {job_id} 不存在")

    if job.status not in ["failed", "cancelled"]:
        raise HTTPException(status_code=400, detail=f"只能重试失败或已取消的任务，当前状态: {job.status}")

    # 重置任务状态
    job.status = "pending"
    job.progress = 0
    job.current_step = None
    job.error_message = None
    job.started_at = None
    job.completed_at = None
    await db.commit()

    # TODO: 触发任务执行

    return BaseResponse.ok(message="任务已重新提交")


@router.delete("/extraction-jobs/{job_id}")
async def delete_extraction_job(
    job_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除知识提取任务"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeExtractionJob).where(
        KnowledgeExtractionJob.id == job_id,
        KnowledgeExtractionJob.project_id == project_id,
    )
    result = await db.execute(query)
    job = result.scalar_one_or_none()

    if not job:
        raise NotFoundException(f"任务 {job_id} 不存在")

    if job.status == "running":
        raise HTTPException(status_code=400, detail="不能删除运行中的任务，请先取消")

    await db.delete(job)
    await db.commit()

    return BaseResponse.ok(message="任务已删除")


@router.get("/extraction-jobs/{job_id}/knowledge")
async def get_job_knowledge(
    job_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识提取任务产出的知识详情（按类型分组）"""
    await verify_project_access(project_id, current_user, db)
    from app.models.knowledge_v2 import (
        KnowledgeObject, KnowledgeTerm, KnowledgeRule,
        KnowledgeRelation, KnowledgeFlow
    )
    from sqlalchemy import select as sa_select

    # 验证任务存在
    job = await db.scalar(
        sa_select(KnowledgeExtractionJob).where(
            KnowledgeExtractionJob.id == job_id,
            KnowledgeExtractionJob.project_id == project_id,
        )
    )
    if not job:
        raise NotFoundException(f"任务 {job_id} 不存在")

    async def fetch_items(model_cls):
        result = await db.execute(
            sa_select(model_cls).where(
                model_cls.created_from_job_id == job_id,
            ).order_by(model_cls.id)
        )
        items = result.scalars().all()
        out = []
        for it in items:
            name = getattr(it, "display_name", None) or getattr(it, "name", None) or getattr(it, "term", None) or getattr(it, "source_object", "未知")
            description = getattr(it, "description", None) or getattr(it, "rule_expression", None) or ""
            definition = getattr(it, "definition", None)
            # 当模型没有 description 字段时，用 definition 作为描述
            if not description and definition:
                description = definition if isinstance(definition, str) else ""
            out.append({
                "id": it.id,
                "name": name,
                "description": description if description != name else "",
                "definition": definition,
                "has_risk": bool(getattr(it, "has_risk", False)),
                "risk_reasons": getattr(it, "risk_reasons", None) or [],
                "created_at": str(it.created_at) if hasattr(it, "created_at") else None,
            })
        return out

    objects = await fetch_items(KnowledgeObject)
    terms = await fetch_items(KnowledgeTerm)
    rules = await fetch_items(KnowledgeRule)
    flows = await fetch_items(KnowledgeFlow)
    
    # 关系需要单独处理：拼接主体-谓词-客体作为展示名称
    rel_result = await db.execute(
        sa_select(KnowledgeRelation).where(
            KnowledgeRelation.created_from_job_id == job_id,
        ).order_by(KnowledgeRelation.id)
    )
    rel_items = rel_result.scalars().all()
    relations = []
    for rel in rel_items:
        # 查询关联对象名称
        subj_obj = await db.scalar(sa_select(KnowledgeObject).where(KnowledgeObject.id == rel.subject_object_id))
        obj_obj = await db.scalar(sa_select(KnowledgeObject).where(KnowledgeObject.id == rel.object_object_id))
        subj_name = subj_obj.display_name if subj_obj else str(rel.subject_object_id)
        obj_name = obj_obj.display_name if obj_obj else str(rel.object_object_id)
        relations.append({
            "id": rel.id,
            "name": f"{subj_name} → {rel.predicate} → {obj_name}",
            "description": rel.description or "",
            "definition": f"类型: {rel.relation_type or 'N/A'}",
            "has_risk": bool(rel.has_risk),
            "risk_reasons": rel.risk_reasons or [],
            "created_at": str(rel.created_at) if hasattr(rel, "created_at") else None,
            "subject": subj_name,
            "predicate": rel.predicate,
            "object": obj_name,
            "relation_type": rel.relation_type,
        })

    return BaseResponse.ok(
        message="知识提取结果已查询",
        data={
            "objects": objects,
            "terms": terms,
            "rules": rules,
            "relations": relations,
            "flows": flows,
            "counts": {
                "objects": len(objects),
                "terms": len(terms),
                "rules": len(rules),
                "relations": len(relations),
                "flows": len(flows),
            },
        },
    )


