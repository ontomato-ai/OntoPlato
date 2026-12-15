"""统一文件管理服务"""
from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional, BinaryIO, List, Dict, Any
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.log_config import get_logger
from app.models import File, FileAccessLog, User, ProjectMember
from app.exceptions import NotFoundException, ForbiddenException, BadRequestException
from services.file_storage import file_storage

logger = get_logger(__name__)


class FileService:
    """统一文件管理服务
    
    所有文件上传、下载、删除操作都应通过此服务，确保：
    - 统一的存储路径规范
    - 完整的元数据记录
    - 权限验证
    - 审计日志
    """
    
    # 模块分类白名单
    ALLOWED_MODULES = {
        "data_access", "ontology", "knowledge",
        "application", "ai_runtime", "support", "skill_packages", "general", "workspace",
        "knowledge_extraction",
    }
    
    # 实体类型白名单
    ALLOWED_ENTITY_TYPES = {
        "datasource", "attachment", "document", "artifact", "temp",
        "knowledge_extraction_task", "knowledge_extraction_job",
        None,
    }
    
    # 文件类型白名单（按模块）
    ALLOWED_EXTENSIONS = {
        "data_access": {".xlsx", ".xls", ".csv", ".tsv", ".json", ".jsonl", ".parquet", ".sql", ".txt", ".md", ".markdown", ".pdf", ".doc", ".docx", ".ppt", ".pptx"},
        "ontology": {".json", ".yaml", ".yml"},
        "knowledge": {".pdf", ".doc", ".docx", ".txt", ".md", ".markdown", ".ppt", ".pptx"},
        "knowledge_extraction": {".pdf", ".doc", ".docx", ".txt", ".md", ".markdown", ".json", ".jsonl", ".xlsx", ".xls", ".csv", ".tsv", ".zip", ".ppt", ".pptx", ".xml", ".slcl", ".png", ".jpg", ".jpeg"},
        "application": {".json", ".zip"},
        "ai_runtime": None,  # 无限制
        "support": {".pdf", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg"},
        "skill_packages": {".zip"},
        "general": None,  # 无限制
    }
    
    async def upload(
        self,
        file: UploadFile,
        project_id: int,
        module: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        current_user: User = None,
        db: AsyncSession = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> File:
        """
        上传文件
        
        Args:
            file: 上传的文件
            project_id: 项目 ID
            module: 所属模块（data_access, ontology, ai_runtime, etc.）
            entity_type: 关联实体类型（datasource, attachment, document, etc.）
            entity_id: 关联实体 ID
            current_user: 当前用户
            db: 数据库会话
            metadata: 扩展元数据
        
        Returns:
            File 记录
        
        Raises:
            BadRequestException: 文件类型不支持、文件为空、文件过大
        """
        from app.config import settings
        
        # 1. 验证模块和实体类型
        if module not in self.ALLOWED_MODULES:
            raise BadRequestException(f"不支持的模块：{module}")
        if entity_type not in self.ALLOWED_ENTITY_TYPES:
            raise BadRequestException(f"不支持的实体类型：{entity_type}")

        if current_user and db and not bool(getattr(current_user, "is_superuser", False)):
            await self.verify_project_membership(project_id, current_user.id, db)
        
        # 2. 验证文件类型
        ext = Path(file.filename).suffix.lower() if file.filename else ""
        allowed = self.ALLOWED_EXTENSIONS.get(module)
        if allowed is not None and ext not in allowed:
            raise BadRequestException(f"不支持的文件类型：{ext}（允许：{', '.join(allowed)}）")
        
        # 3. 生成文件 ID 和存储路径
        file_id = f"file_{uuid.uuid4().hex[:24]}"
        stored_filename = f"{uuid.uuid4().hex}{ext}"
        # 4. 分块保存并增量计算摘要，避免大文件在进程内形成完整副本
        max_size = settings.MAX_UPLOAD_SIZE
        try:
            file_path, file_size, checksum = await file_storage.save_upload_stream(
                file=file,
                project_id=project_id,
                module=module,
                entity_type=entity_type,
                filename=stored_filename,
                max_size=max_size,
            )
        except ValueError as exc:
            if "empty" in str(exc):
                # 2026-10-14：必须带文件名——多文件上传时只说「上传文件不能为空」，用户无法
                # 知道是哪个文件（0 字节空文件 / 源文件读取为空），前端也不再整批中断。
                raise BadRequestException(
                    f"上传文件不能为空：{file.filename or '未命名文件'}（读到的字节数为 0，"
                    "请确认该文件不是 0 字节空文件、且上传期间未被移动或删除）"
                ) from exc
            raise BadRequestException(
                f"文件大小超过限制：{max_size / 1024 / 1024:.0f}MB"
            ) from exc
        # 5. 创建文件元数据记录
        file_record = File(
            file_id=file_id,
            project_id=project_id,
            module=module,
            entity_type=entity_type,
            entity_id=entity_id,
            file_name=file.filename or stored_filename,
            file_path=file_path,
            file_type=file.content_type or ext.lstrip(".") or "unknown",
            file_size=file_size,
            checksum=checksum,
            uploader_id=current_user.id if current_user else None,
            is_active=True,
            version=1,
            extra_data=metadata or {},
        )
        
        if db:
            db.add(file_record)
            await db.flush()
            
            # 9. 记录审计日志
            access_log = FileAccessLog(
                file_id=file_id,
                user_id=current_user.id if current_user else None,
                action="upload",
            )
            db.add(access_log)
            await db.commit()
            await db.refresh(file_record)
        
        logger.info(f"File uploaded: {file_id} ({file.filename}) to {file_path}")
        return file_record
    
    async def download(
        self,
        file_id: str,
        current_user: User,
        db: AsyncSession,
    ) -> BinaryIO:
        """
        下载文件
        
        Args:
            file_id: 文件 ID
            current_user: 当前用户
            db: 数据库会话
        
        Returns:
            文件流
        
        Raises:
            NotFoundException: 文件不存在
            ForbiddenException: 无访问权限
        """
        import aiofiles
        
        # 1. 验证文件访问权限
        file_record = await self.verify_file_access(file_id, current_user, db)
        
        # 2. 读取文件内容
        full_path = file_storage.base_path / file_record.file_path
        if not full_path.exists():
            raise NotFoundException("File", file_id)
        
        content = await file_storage.read_file(str(full_path))
        if content is None:
            raise NotFoundException("File", file_id)
        
        # 3. 记录审计日志
        access_log = FileAccessLog(
            file_id=file_id,
            user_id=current_user.id,
            action="download",
        )
        db.add(access_log)
        await db.commit()
        
        # 4. 返回文件流
        import io
        return io.BytesIO(content)
    
    async def delete(
        self,
        file_id: str,
        current_user: User,
        db: AsyncSession,
    ) -> bool:
        """
        删除文件
        
        Args:
            file_id: 文件 ID
            current_user: 当前用户
            db: 数据库会话
        
        Returns:
            是否成功删除
        
        Raises:
            NotFoundException: 文件不存在
            ForbiddenException: 无访问权限
        """
        # 1. 验证文件访问权限
        file_record = await self.verify_file_access(file_id, current_user, db)
        
        # 2. 删除文件
        full_path = file_storage.base_path / file_record.file_path
        deleted = await file_storage.delete_file(str(full_path))
        
        if deleted:
            # 3. 更新文件记录
            file_record.is_active = False
            db.add(file_record)
            
            # 4. 记录审计日志
            access_log = FileAccessLog(
                file_id=file_id,
                user_id=current_user.id,
                action="delete",
            )
            db.add(access_log)
            await db.commit()
            
            logger.info(f"File deleted: {file_id}")
        
        return deleted
    
    async def list_files(
        self,
        project_id: int,
        module: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        current_user: User = None,
        db: AsyncSession = None,
    ) -> List[File]:
        """
        列出文件
        
        Args:
            project_id: 项目 ID
            module: 模块过滤
            entity_type: 实体类型过滤
            entity_id: 实体 ID 过滤
            current_user: 当前用户
            db: 数据库会话
        
        Returns:
            文件列表
        """
        if current_user and db and not bool(getattr(current_user, "is_superuser", False)):
            await self.verify_project_membership(project_id, current_user.id, db)

        stmt = select(File).where(
            File.project_id == project_id,
            File.is_active == True,
        )
        
        if module:
            stmt = stmt.where(File.module == module)
        if entity_type:
            stmt = stmt.where(File.entity_type == entity_type)
        if entity_id:
            stmt = stmt.where(File.entity_id == entity_id)
        
        stmt = stmt.order_by(File.created_at.desc())
        
        result = await db.execute(stmt)
        return list(result.scalars().all())
    
    async def get_file(
        self,
        file_id: str,
        current_user: User,
        db: AsyncSession,
    ) -> File:
        """
        获取文件详情
        
        Args:
            file_id: 文件 ID
            current_user: 当前用户
            db: 数据库会话
        
        Returns:
            File 记录
        """
        return await self.verify_file_access(file_id, current_user, db)
    
    async def verify_file_access(
        self,
        file_id: str,
        user: User | int,
        db: AsyncSession,
    ) -> File:
        """
        验证文件访问权限
        
        Args:
            file_id: 文件 ID
            user: 当前用户
            db: 数据库会话
        
        Returns:
            File 记录
        
        Raises:
            NotFoundException: 文件不存在
            ForbiddenException: 无访问权限
        """
        # 1. 查询文件
        result = await db.execute(
            select(File).where(
                File.file_id == file_id,
                File.is_active == True,
            )
        )
        file_record = result.scalar_one_or_none()
        if not file_record:
            raise NotFoundException("File", file_id)
        
        # 2. 验证项目权限
        user_id = int(user if isinstance(user, int) else user.id)
        if not bool(getattr(user, "is_superuser", False)):
            member_result = await db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == file_record.project_id,
                    ProjectMember.user_id == user_id,
                )
            )
            if not member_result.scalar_one_or_none():
                raise ForbiddenException("无项目访问权限")
        
        return file_record

    async def verify_project_membership(
        self,
        project_id: int,
        user_id: int,
        db: AsyncSession,
    ) -> ProjectMember:
        """验证用户是项目成员。"""
        member_result = await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        member = member_result.scalar_one_or_none()
        if not member:
            raise ForbiddenException("无项目访问权限")
        return member
    
    async def log_access(
        self,
        file_id: str,
        user_id: int,
        action: str,
        db: AsyncSession,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ):
        """
        记录文件访问日志
        
        Args:
            file_id: 文件 ID
            user_id: 用户 ID
            action: 操作类型
            db: 数据库会话
            ip_address: IP 地址
            user_agent: 用户代理
        """
        access_log = FileAccessLog(
            file_id=file_id,
            user_id=user_id,
            action=action,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.add(access_log)
        await db.commit()


# 全局实例
file_service = FileService()
