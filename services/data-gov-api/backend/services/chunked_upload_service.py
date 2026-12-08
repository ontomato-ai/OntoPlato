"""大文件分片上传服务"""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, List, Dict, Any
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, func
from app.log_config import get_logger
from app.models import File, FileUploadSession, FileChunk
from app.exceptions import NotFoundException, BadRequestException
from services.file_storage import file_storage

logger = get_logger(__name__)


class ChunkedUploadService:
    """分片上传服务
    
    支持大文件分片上传、断点续传、分片合并
    """
    
    # 分片大小配置
    CHUNK_SIZE = 5 * 1024 * 1024  # 5MB
    MAX_CHUNK_SIZE = 50 * 1024 * 1024  # 50MB
    # Keep this below common gateway defaults. A 1MB binary chunk becomes larger
    # than 1MB after multipart framing and can still be rejected by nginx.
    MIN_CHUNK_SIZE = 512 * 1024  # 512KB
    
    # 过期时间配置
    SESSION_EXPIRY_HOURS = 24 * 7  # 7 天
    CHUNK_EXPIRY_HOURS = 24  # 24 小时

    @staticmethod
    def _format_size(size: int) -> str:
        """人类可读的大小：超过 1GiB 用 GB，否则用 MB。"""
        size = int(size or 0)
        if size >= 1024 ** 3:
            return f"{size / 1024 ** 3:.1f}GB"
        return f"{size / 1024 ** 2:.0f}MB"
    
    async def create_upload_session(
        self,
        project_id: int,
        module: str,
        file_name: str,
        file_size: int,
        chunk_size: Optional[int] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        uploader_id: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
        db: AsyncSession = None,
    ) -> FileUploadSession:
        """
        创建上传会话
        
        Args:
            project_id: 项目 ID
            module: 所属模块
            file_name: 文件名
            file_size: 文件总大小
            chunk_size: 分片大小（可选，默认 5MB）
            entity_type: 实体类型
            entity_id: 实体 ID
            uploader_id: 上传者 ID
            metadata: 扩展元数据
            db: 数据库会话
        
        Returns:
            FileUploadSession 记录
        """
        from app.config import settings

        if file_size <= 0:
            # 带文件名便于定位（多文件上传时前端会把失败项单独标出并继续传其余文件）
            raise BadRequestException(
                f"上传文件不能为空：{file_name or '未命名文件'}（声明的大小为 0 字节）"
            )
        # 分片上传用它自己的上限：请求体只有 4MB，不受代理 client_max_body_size 约束，
        # 真正的边界是磁盘与后续解析成本。以前这里复用 MAX_UPLOAD_SIZE（500MiB 单请求上限），
        # 于是「为超大文件而生」的分片链路反而拒绝超大文件。
        max_chunked_size = int(settings.MAX_CHUNKED_UPLOAD_SIZE or settings.MAX_UPLOAD_SIZE)
        if file_size > max_chunked_size:
            raise BadRequestException(
                "文件大小超过限制："
                f"{self._format_size(file_size)} > {self._format_size(max_chunked_size)}"
                "（分片上传上限，可通过环境变量 MAX_CHUNKED_UPLOAD_SIZE 调整）"
            )
        if file_size > settings.MAX_UPLOAD_SIZE:
            logger.warning(
                "Chunked upload above single-request limit: %s (%s bytes > %s bytes)",
                file_name,
                file_size,
                settings.MAX_UPLOAD_SIZE,
            )

        # 验证分片大小
        if chunk_size is None:
            chunk_size = self.CHUNK_SIZE
        elif not (self.MIN_CHUNK_SIZE <= chunk_size <= self.MAX_CHUNK_SIZE):
            raise BadRequestException(
                f"分片大小必须在 {self.MIN_CHUNK_SIZE / 1024 / 1024}MB - {self.MAX_CHUNK_SIZE / 1024 / 1024}MB 之间"
            )
        
        # 计算分片数
        total_chunks = (file_size + chunk_size - 1) // chunk_size
        
        # 生成上传 ID
        upload_id = f"upload_{uuid.uuid4().hex}"
        
        # 计算过期时间
        now = datetime.now()
        expires_at = now + timedelta(hours=self.SESSION_EXPIRY_HOURS)
        
        # 创建会话记录
        session = FileUploadSession(
            upload_id=upload_id,
            project_id=project_id,
            module=module,
            entity_type=entity_type,
            entity_id=entity_id,
            file_name=file_name,
            file_size=file_size,
            chunk_size=chunk_size,
            total_chunks=total_chunks,
            uploaded_chunks=0,
            status="pending",
            uploader_id=uploader_id,
            extra_data=metadata or {},
            expires_at=expires_at,
        )
        
        if db:
            db.add(session)
            await db.commit()
            await db.refresh(session)
        
        logger.info(f"Upload session created: {upload_id} ({file_name}, {total_chunks} chunks)")
        return session
    
    async def upload_chunk(
        self,
        upload_id: str,
        chunk_index: int,
        chunk_data: bytes,
        db: AsyncSession,
    ) -> FileChunk:
        """
        上传分片
        
        Args:
            upload_id: 上传会话 ID
            chunk_index: 分片索引（从 0 开始）
            chunk_data: 分片数据
            db: 数据库会话
        
        Returns:
            FileChunk 记录
        """
        # 查询上传会话
        session = await self._get_session(upload_id, db)
        
        # 验证分片索引
        if chunk_index < 0 or chunk_index >= session.total_chunks:
            raise BadRequestException(f"分片索引超出范围：0 - {session.total_chunks - 1}")
        
        expected_size = session.chunk_size
        if chunk_index == session.total_chunks - 1:
            expected_size = session.file_size - (chunk_index * session.chunk_size)
        if len(chunk_data) != expected_size:
            raise BadRequestException(
                f"分片大小不匹配：期望 {expected_size} 字节，实际 {len(chunk_data)} 字节"
            )

        # 生成分片 ID
        chunk_id = f"chunk_{upload_id}_{chunk_index}"
        
        # 计算分片校验和
        chunk_hash = hashlib.sha256(chunk_data).hexdigest()

        # A timed-out response may cause the browser to replay a chunk that
        # the server already persisted.  Treat the replay as idempotent instead
        # of writing a duplicate row or incrementing the session twice.
        existing_result = await db.execute(
            select(FileChunk).where(FileChunk.chunk_id == chunk_id)
        )
        existing_chunk = existing_result.scalar_one_or_none()
        if existing_chunk is not None:
            if (
                existing_chunk.chunk_hash != chunk_hash
                or existing_chunk.chunk_size != len(chunk_data)
            ):
                raise BadRequestException(f"分片 {chunk_index} 内容与已上传版本不一致")
            return existing_chunk
        
        # 保存分片到临时目录
        chunk_path = await self._save_chunk(
            chunk_data=chunk_data,
            project_id=session.project_id,
            upload_id=upload_id,
            chunk_index=chunk_index,
        )
        
        # 计算过期时间
        expires_at = datetime.now() + timedelta(hours=self.CHUNK_EXPIRY_HOURS)
        
        # 创建分片记录
        chunk = FileChunk(
            chunk_id=chunk_id,
            upload_id=upload_id,
            project_id=session.project_id,
            chunk_index=chunk_index,
            chunk_size=len(chunk_data),
            chunk_hash=chunk_hash,
            chunk_path=chunk_path,
            status="uploaded",
            expires_at=expires_at,
        )
        
        db.add(chunk)
        
        await db.flush()

        # Re-count persisted chunks so concurrent workers and replayed chunks
        # report progress from durable rows rather than a racy client counter.
        count_result = await db.execute(
            select(func.count(FileChunk.id)).where(
                FileChunk.upload_id == upload_id,
                FileChunk.status == "uploaded",
            )
        )
        session.uploaded_chunks = int(count_result.scalar() or 0)
        session.status = "uploading"
        session.updated_at = datetime.now()
        
        # 检查是否全部分片已上传
        if session.uploaded_chunks >= session.total_chunks:
            session.status = "completed"
            session.completed_at = datetime.now()
        
        await db.commit()
        await db.refresh(chunk)
        
        logger.info(f"Chunk uploaded: {chunk_id} ({chunk_index + 1}/{session.total_chunks})")
        return chunk
    
    async def merge_chunks(
        self,
        upload_id: str,
        current_user=None,
        db: AsyncSession = None,
    ) -> File:
        """
        合并分片
        
        Args:
            upload_id: 上传会话 ID
            current_user: 当前用户
            db: 数据库会话
        
        Returns:
            File 记录
        """
        from services.file_service import file_service
        
        # 查询上传会话
        session = await self._get_session(upload_id, db)
        
        # 查询所有分片
        result = await db.execute(
            select(FileChunk)
            .where(FileChunk.upload_id == upload_id)
            .order_by(FileChunk.chunk_index)
        )
        chunks = result.scalars().all()

        # Completion is derived from durable chunk rows.  This avoids a race
        # where the final concurrent chunk is committed just after the session
        # status was read.
        if len(chunks) != session.total_chunks:
            raise BadRequestException(
                f"分片上传未完成：{len(chunks)}/{session.total_chunks}"
            )
        if session.status != "completed":
            session.status = "completed"
            session.uploaded_chunks = len(chunks)
            session.completed_at = datetime.now()
        
        # 合并分片
        ext = Path(session.file_name).suffix
        temp_filename = f"{uuid.uuid4().hex}{ext}"
        
        # 合并分片
        merged_path = await self._merge_chunk_files(
            chunks=chunks,
            project_id=session.project_id,
            module=session.module,
            entity_type=session.entity_type,
            filename=temp_filename,
        )
        
        full_path = file_storage.base_path / merged_path
        actual_size = full_path.stat().st_size
        if actual_size != session.file_size:
            full_path.unlink(missing_ok=True)
            raise BadRequestException(
                f"合并文件大小不匹配：期望 {session.file_size} 字节，实际 {actual_size} 字节"
            )
        # Calculate the checksum incrementally; a 100MB workbook must not be
        # duplicated in Python memory after it has already been merged on disk.
        checksum = await self._calculate_file_checksum(full_path)
        
        # 直接创建文件记录（不使用 FileService，因为已经合并好了）
        file_id = f"file_{uuid.uuid4().hex[:24]}"
        now = datetime.now()
        
        file_record = File(
            file_id=file_id,
            project_id=session.project_id,
            module=session.module,
            entity_type=session.entity_type,
            entity_id=session.entity_id,
            file_name=session.file_name,
            file_path=merged_path,
            file_type=session.file_name.split('.')[-1] if '.' in session.file_name else 'bin',
            file_size=session.file_size,
            checksum=checksum,
            uploader_id=session.uploader_id,
            is_active=True,
            version=1,
            extra_data={
                **(session.extra_data or {}),
                "upload_id": upload_id,
                "chunked_upload": True,
                "total_chunks": session.total_chunks,
            },
        )
        
        db.add(file_record)
        
        # 更新文件记录
        file_record.file_size = session.file_size
        file_record.file_name = session.file_name
        
        # 更新分片记录（关联到文件）
        for chunk in chunks:
            chunk.file_id = file_record.file_id
        
        # 删除临时分片文件
        await self._cleanup_chunks(chunks)
        
        await db.commit()
        await db.refresh(file_record)
        
        logger.info(f"Chunks merged: {upload_id} -> {file_record.file_id}")
        return file_record

    @staticmethod
    async def _calculate_file_checksum(file_path: Path, *, read_size: int = 1024 * 1024) -> str:
        """Hash a file incrementally without loading the whole file."""
        import aiofiles

        digest = hashlib.sha256()
        async with aiofiles.open(file_path, "rb") as source:
            while True:
                block = await source.read(read_size)
                if not block:
                    break
                digest.update(block)
        return digest.hexdigest()
    
    async def get_upload_progress(
        self,
        upload_id: str,
        db: AsyncSession,
    ) -> Dict[str, Any]:
        """
        获取上传进度
        
        Args:
            upload_id: 上传会话 ID
            db: 数据库会话
        
        Returns:
            进度信息
        """
        session = await self._get_session(upload_id, db)
        
        # 查询已上传的分片
        result = await db.execute(
            select(FileChunk)
            .where(FileChunk.upload_id == upload_id)
            .where(FileChunk.status == "uploaded")
        )
        chunks = result.scalars().all()
        
        uploaded_indices = [c.chunk_index for c in chunks]
        
        return {
            "upload_id": upload_id,
            "file_name": session.file_name,
            "file_size": session.file_size,
            "total_chunks": session.total_chunks,
            "uploaded_chunks": session.uploaded_chunks,
            "progress": round(session.uploaded_chunks / session.total_chunks * 100, 2),
            "status": session.status,
            "uploaded_indices": uploaded_indices,
            "created_at": session.created_at,
            "expires_at": session.expires_at,
        }
    
    async def _get_session(self, upload_id: str, db: AsyncSession) -> FileUploadSession:
        """获取上传会话"""
        result = await db.execute(
            select(FileUploadSession).where(FileUploadSession.upload_id == upload_id)
        )
        session = result.scalar_one_or_none()
        if not session:
            raise NotFoundException("UploadSession", upload_id)
        
        # 检查是否过期
        if session.expires_at and datetime.now() > session.expires_at:
            session.status = "expired"
            await db.commit()
            raise BadRequestException("上传会话已过期")
        
        return session
    
    async def _save_chunk(
        self,
        chunk_data: bytes,
        project_id: int,
        upload_id: str,
        chunk_index: int,
    ) -> str:
        """保存分片到临时目录"""
        # 临时分片存储路径
        temp_path = file_storage.base_path / "temp" / "chunks" / str(project_id) / upload_id
        temp_path.mkdir(parents=True, exist_ok=True)
        
        # 分片文件名
        chunk_filename = f"chunk_{chunk_index:06d}"
        chunk_file_path = temp_path / chunk_filename
        
        # 保存分片
        with open(chunk_file_path, 'wb') as f:
            f.write(chunk_data)
        
        # 返回相对路径
        return str(chunk_file_path.relative_to(file_storage.base_path))
    
    async def _merge_chunk_files(
        self,
        chunks: List[FileChunk],
        project_id: int,
        module: str,
        entity_type: Optional[str],
        filename: str,
    ) -> str:
        """合并分片文件"""
        import aiofiles
        
        # 目标文件路径
        target_path = file_storage.build_file_path(project_id, module, entity_type, filename)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        
        # 合并分片
        async with aiofiles.open(target_path, 'wb') as target_file:
            for chunk in chunks:
                chunk_path = file_storage.base_path / chunk.chunk_path
                async with aiofiles.open(chunk_path, 'rb') as chunk_file:
                    while True:
                        data = await chunk_file.read(8192)
                        if not data:
                            break
                        await target_file.write(data)
        
        # 返回相对路径
        return str(target_path.relative_to(file_storage.base_path))
    
    async def _cleanup_chunks(self, chunks: List[FileChunk]):
        """清理临时分片文件与它们所在的临时目录（目录不删会按上传次数无限堆积）。"""
        temp_root = (file_storage.base_path / "temp" / "chunks").resolve()
        directories: set[Path] = set()
        for chunk in chunks:
            try:
                chunk_path = file_storage.base_path / chunk.chunk_path
                if chunk_path.exists():
                    chunk_path.unlink()
                parent = chunk_path.parent.resolve()
                # 只删 temp/chunks 下面的目录，避免误删真实文件所在目录
                if temp_root in parent.parents:
                    directories.add(parent)
            except Exception as e:
                logger.error(f"Failed to delete chunk {chunk.chunk_id}: {e}")
        for directory in directories:
            try:
                directory.rmdir()
            except OSError:
                # 目录非空（还有其它会话/分片）时留着，交给过期清理
                pass
    
    async def cleanup_expired_sessions(self, db: AsyncSession):
        """清理过期的上传会话和分片"""
        now = datetime.now()
        
        # 清理过期会话
        result = await db.execute(
            select(FileUploadSession).where(FileUploadSession.expires_at < now)
        )
        expired_sessions = result.scalars().all()
        
        for session in expired_sessions:
            # 先清磁盘（分片文件 + 空目录），再删库；否则废弃会话的分片文件会永久留在 temp/chunks
            orphan_chunks = (
                await db.execute(
                    select(FileChunk).where(FileChunk.upload_id == session.upload_id)
                )
            ).scalars().all()
            await self._cleanup_chunks(list(orphan_chunks))
            # 删除关联的分片
            await db.execute(
                delete(FileChunk).where(FileChunk.upload_id == session.upload_id)
            )
            db.delete(session)
        
        await db.commit()
        
        logger.info(f"Cleaned up {len(expired_sessions)} expired upload sessions")
    
    async def cleanup_expired_chunks(self, db: AsyncSession):
        """清理过期的分片"""
        now = datetime.now()
        
        result = await db.execute(
            select(FileChunk).where(FileChunk.expires_at < now)
        )
        expired_chunks = result.scalars().all()
        # 顺带回收分片目录（与 _cleanup_chunks 同一口径：只删 temp/chunks 下的空目录）
        await self._cleanup_chunks(expired_chunks)
        for chunk in expired_chunks:
            db.delete(chunk)
        
        await db.commit()
        
        logger.info(f"Cleaned up {len(expired_chunks)} expired chunks")
    
    @staticmethod
    def get_pending_chunks(uploaded_indices: list, total_chunks: int) -> list:
        """获取待上传的分片索引"""
        pending = []
        for i in range(total_chunks):
            if i not in uploaded_indices:
                pending.append(i)
        return pending


# 全局实例
chunked_upload_service = ChunkedUploadService()
