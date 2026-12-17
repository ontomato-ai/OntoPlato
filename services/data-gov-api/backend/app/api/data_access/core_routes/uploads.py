"""上传文件解析路由"""
from .common import *

router = APIRouter()


def _parse_uploaded_file_preview(
    *,
    file_path: str,
    sheet_index: int,
    encoding: str,
    delimiter: str,
    limit: int,
    layout_sample_rows: int,
    header_row: Optional[int],
) -> Dict[str, Any]:
    """在线程池中执行阻塞型文件预览解析。"""
    import json

    with FileParser(file_path=file_path) as parser:
        sheet_names = parser.list_sheet_names()
        layout_summary = parser.inspect_layout(
            sheet_index=sheet_index,
            encoding=encoding,
            delimiter=delimiter,
            sample_rows=layout_sample_rows,
            header_row=header_row,
        )
        detected_header_row = layout_summary.get("selected_header_row")
        effective_header_row = header_row
        if effective_header_row is None and detected_header_row is not None:
            effective_header_row = max(0, int(detected_header_row) - 1)
        # 三行表头（字段名+类型+中文注释）时把 detect 的数据起始行传给 parse，
        # 否则预览会从「类型行」读值、把 varchar/text 当成第一行数据。
        effective_data_start_row = None
        if header_row is None and layout_summary.get("selected_data_start_row") is not None:
            effective_data_start_row = max(0, int(layout_summary["selected_data_start_row"]) - 1)
        parsed = parser.parse(
            sheet_index=sheet_index,
            encoding=encoding,
            delimiter=delimiter,
            limit=limit,
            header_row=effective_header_row,
            data_start_row=effective_data_start_row,
        )
        schema = parser.get_schema()

    return {
        "parse_result": json.loads(json.dumps(parsed, default=str)),
        "schema": json.loads(json.dumps(schema, default=str)),
        "layout_summary": json.loads(json.dumps(layout_summary, default=str)),
        "sheet_names": sheet_names,
    }

@router.post("/sources/upload-file")
async def upload_datasource_file(
    project_id: int = Query(..., description="项目 ID"),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """上传文件到数据接入主链，供文件型数据源创建复用。"""
    from services.file_service import file_service
    
    await verify_project_access(project_id, current_user, db)
    
    filename = file.filename or ""
    detected_type = _detect_file_source_type(filename)
    if detected_type not in FILE_SOURCE_TYPES | DOCUMENT_SOURCE_TYPES:
        raise BadRequestException("仅支持 Excel、CSV、JSON、Parquet、SQL、TXT、Markdown、PDF、Word 文件")
    
    # 使用 FileService 统一上传
    file_record = await file_service.upload(
        file=file,
        project_id=project_id,
        module="data_access",
        entity_type="datasource",
        current_user=current_user,
        db=db,
        metadata={"detected_type": detected_type},
    )
    
    from services.file_intake_service import build_intake_plan, store_plan

    intake_plan = build_intake_plan(
        file_id=file_record.file_id,
        file_name=file_record.file_name,
        file_type=file_record.file_type or "",
        size_bytes=int(file_record.file_size or 0),
        entry="data_source",
        project_id=project_id,
    )
    store_plan(file_record, intake_plan)
    await db.commit()

    return BaseResponse.ok(
        message="文件上传成功",
        data={
            "file_id": file_record.file_id,
            "filename": file_record.file_name,
            "file_path": file_record.file_path,
            "size": file_record.file_size,
            "detected_type": detected_type,
            "intake_plan": intake_plan,
        },
    )


@router.post("/sources/parse-uploaded-file")
async def parse_uploaded_datasource_file(
    request: UploadedFileParseRequest,
    project_id: Optional[int] = Query(None, description="项目ID（可选，优先使用 body 中的 project_id）"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """解析已通过 data-access 上传的文件，供文件型数据源创建前预览。"""
    import traceback
    from starlette.concurrency import run_in_threadpool
    from services.file_storage import file_storage
    
    try:
        # 优先从 body 读取 project_id，如果没有则从 query 读取
        final_project_id = request.project_id or project_id
        if not final_project_id:
            raise BadRequestException("缺少 project_id 参数")
        
        await verify_project_access(final_project_id, current_user, db)
        
        logger.info(f"Parsing file: {request.file_path}")
        try:
            abs_file_path = file_storage.resolve_file_path(request.file_path)
        except ValueError as exc:
            raise BadRequestException("Invalid file path") from exc
        if not abs_file_path.is_file():
            logger.error(f"File not found: {request.file_path}")
            raise NotFoundException("File")
        logger.info(
            "Parsing uploaded file preview from disk: %s (%s bytes)",
            request.file_path,
            abs_file_path.stat().st_size,
        )
        preview = await run_in_threadpool(
            _parse_uploaded_file_preview,
            file_path=str(abs_file_path),
            sheet_index=request.sheet_index,
            encoding=request.encoding,
            delimiter=request.delimiter,
            limit=request.limit,
            layout_sample_rows=request.layout_sample_rows,
            header_row=request.header_row,
        )
        
        return BaseResponse.ok(
            message="文件解析成功",
            data={
                "file_path": request.file_path,
                **preview,
                "sheet_index": request.sheet_index,
            },
        )
    except Exception as e:
        logger.error(f"Failed to parse file: {e}\n{traceback.format_exc()}")
        raise
