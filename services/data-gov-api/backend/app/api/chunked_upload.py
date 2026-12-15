"""大文件分片上传 API"""
from typing import Optional, Dict, Any
from fastapi import APIRouter, Depends, UploadFile, File, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from services.chunked_upload_service import chunked_upload_service

router = APIRouter(prefix="/files/chunked", tags=["大文件分片上传"])


@router.post("/init")
async def init_chunked_upload(
    project_id: int = Query(..., description="项目 ID"),
    module: str = Query(..., description="所属模块"),
    file_name: str = Query(..., description="文件名"),
    file_size: int = Query(..., description="文件总大小（字节）"),
    chunk_size: Optional[int] = Query(None, description="分片大小（字节，默认 5MB）"),
    entity_type: Optional[str] = Query(None, description="实体类型"),
    entity_id: Optional[str] = Query(None, description="实体 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    初始化分片上传
    
    创建上传会话，返回 upload_id 用于后续分片上传
    """
    session = await chunked_upload_service.create_upload_session(
        project_id=project_id,
        module=module,
        file_name=file_name,
        file_size=file_size,
        chunk_size=chunk_size,
        entity_type=entity_type,
        entity_id=entity_id,
        uploader_id=current_user.id,
        db=db,
    )
    
    return BaseResponse.ok(
        message="分片上传会话已创建",
        data={
            "upload_id": session.upload_id,
            "file_name": session.file_name,
            "file_size": session.file_size,
            "chunk_size": session.chunk_size,
            "total_chunks": session.total_chunks,
            "expires_at": session.expires_at,
        },
    )


@router.post("/chunk/{upload_id}")
async def upload_chunk(
    upload_id: str,
    chunk_index: int = Query(..., description="分片索引（从 0 开始）"),
    file: UploadFile = File(..., description="分片文件"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    上传分片
    
    上传单个分片，支持断点续传
    """
    chunk_data = await file.read()
    
    chunk = await chunked_upload_service.upload_chunk(
        upload_id=upload_id,
        chunk_index=chunk_index,
        chunk_data=chunk_data,
        db=db,
    )
    
    return BaseResponse.ok(
        message="分片上传成功",
        data={
            "chunk_id": chunk.chunk_id,
            "chunk_index": chunk.chunk_index,
            "chunk_size": chunk.chunk_size,
            "chunk_hash": chunk.chunk_hash,
        },
    )


@router.post("/merge/{upload_id}")
async def merge_chunks(
    upload_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    合并分片
    
    所有分片上传完成后，调用此接口合并分片为完整文件
    """
    file_record = await chunked_upload_service.merge_chunks(
        upload_id=upload_id,
        current_user=current_user,
        db=db,
    )
    
    return BaseResponse.ok(
        message="分片合并成功",
        data={
            "file_id": file_record.file_id,
            "file_name": file_record.file_name,
            "file_path": file_record.file_path,
            "file_type": file_record.file_type,
            "file_size": file_record.file_size,
            "module": file_record.module,
            "entity_type": file_record.entity_type,
            "entity_id": file_record.entity_id,
            "uploaded_at": file_record.uploaded_at,
        },
    )


@router.get("/progress/{upload_id}")
async def get_upload_progress(
    upload_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    获取上传进度
    
    查询当前分片上传进度，支持断点续传
    """
    progress = await chunked_upload_service.get_upload_progress(
        upload_id=upload_id,
        db=db,
    )
    
    return BaseResponse.ok(
        message="上传进度已查询",
        data=progress,
    )


@router.post("/cleanup")
async def cleanup_expired(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    清理过期数据
    
    清理过期的上传会话和分片（管理员操作）
    """
    await chunked_upload_service.cleanup_expired_sessions(db)
    await chunked_upload_service.cleanup_expired_chunks(db)
    
    return BaseResponse.ok(message="过期数据已清理")
