"""文件存储服务"""
import os
import uuid
import hashlib
import aiofiles
from pathlib import Path
from typing import Optional, BinaryIO
from fastapi import UploadFile
from app.config import settings
from app.log_config import get_logger

logger = get_logger(__name__)


class FileStorage:
    """文件存储服务"""

    def __init__(self):
        self.base_path = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)
    
    def build_file_path(
        self,
        project_id: int,
        module: str,
        entity_type: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> Path:
        """
        构建标准化文件路径
        
        Args:
            project_id: 项目 ID
            module: 模块名
            entity_type: 实体类型
            filename: 文件名（为空则生成 UUID）
        
        Returns:
            完整文件路径
        """
        # 构建目录路径
        if entity_type:
            dir_path = self.base_path / str(project_id) / module / entity_type
        else:
            dir_path = self.base_path / str(project_id) / module
        
        dir_path.mkdir(parents=True, exist_ok=True)
        
        # 生成文件名
        if filename:
            # 保留原始扩展名
            ext = Path(filename).suffix
            unique_name = f"{uuid.uuid4().hex}{ext}"
        else:
            unique_name = uuid.uuid4().hex
        
        return dir_path / unique_name
    
    async def save(
        self,
        content: bytes,
        project_id: int,
        module: str,
        entity_type: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> str:
        """
        保存文件内容（标准化方法）
        
        Args:
            content: 文件内容
            project_id: 项目 ID
            module: 模块名
            entity_type: 实体类型
            filename: 原始文件名
        
        Returns:
            保存的文件路径（相对路径）
        """
        file_path = self.build_file_path(project_id, module, entity_type, filename)
        
        async with aiofiles.open(file_path, 'wb') as f:
            await f.write(content)
        
        # 返回相对路径（用于存储到数据库）
        return str(file_path.relative_to(self.base_path))

    async def save_upload_stream(
        self,
        file: UploadFile,
        project_id: int,
        module: str,
        entity_type: Optional[str] = None,
        filename: Optional[str] = None,
        max_size: Optional[int] = None,
        chunk_size: int = 1024 * 1024,
    ) -> tuple[str, int, str]:
        """Persist an upload incrementally and return path, size and SHA-256."""
        file_path = self.build_file_path(project_id, module, entity_type, filename)
        checksum = hashlib.sha256()
        total_size = 0

        try:
            async with aiofiles.open(file_path, "wb") as target:
                while True:
                    chunk = await file.read(chunk_size)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if max_size is not None and total_size > max_size:
                        raise ValueError("upload exceeds configured size limit")
                    checksum.update(chunk)
                    await target.write(chunk)
        except Exception:
            file_path.unlink(missing_ok=True)
            raise

        if total_size == 0:
            file_path.unlink(missing_ok=True)
            raise ValueError("upload is empty")

        return (
            str(file_path.relative_to(self.base_path)),
            total_size,
            checksum.hexdigest(),
        )

    def resolve_file_path(self, file_path: str) -> Path:
        """Resolve a stored path while preventing escapes from the storage root."""
        path = Path(file_path)
        full_path = (path if path.is_absolute() else self.base_path / path).resolve()
        if not full_path.is_relative_to(self.base_path.resolve()):
            raise ValueError("Invalid file path")
        return full_path

    async def save_upload(
        self,
        file: UploadFile,
        project_id: int,
        category: str = "general"
    ) -> str:
        """保存上传文件（保留旧方法，向后兼容）"""
        content = await file.read()
        return await self.save(content, project_id, category, "attachment", file.filename)

    async def save_content(
        self,
        content: bytes,
        project_id: int,
        category: str,
        filename: str
    ) -> str:
        """保存文件内容

        Args:
            content: 文件内容
            project_id: 项目 ID
            category: 文件分类
            filename: 文件名

        Returns:
            保存的文件路径
        """
        category_path = self.base_path / str(project_id) / category
        category_path.mkdir(parents=True, exist_ok=True)

        file_path = category_path / filename

        async with aiofiles.open(file_path, 'wb') as f:
            await f.write(content)

        logger.info(f"Content saved: {file_path}")

        return str(file_path)

    async def read_file(self, file_path: str) -> Optional[bytes]:
        """读取文件内容

        Args:
            file_path: 文件路径（相对路径或绝对路径）

        Returns:
            文件内容
        """
        full_path = self.resolve_file_path(file_path)

        if not full_path.exists():
            return None

        async with aiofiles.open(full_path, 'rb') as f:
            return await f.read()

    async def delete_file(self, file_path: str) -> bool:
        """删除文件

        Args:
            file_path: 文件路径（相对路径或绝对路径）

        Returns:
            是否成功删除
        """
        full_path = self.resolve_file_path(file_path)

        try:
            if full_path.exists():
                full_path.unlink()
                logger.info(f"File deleted: {full_path}")
                return True
            return False
        except Exception as e:
            logger.error(f"Failed to delete file: {e}")
            return False

    def get_file_url(self, file_path: str) -> str:
        """获取文件访问 URL

        Args:
            file_path: 文件路径

        Returns:
            访问 URL
        """
        return f"/api/v1/files/{file_path}"

    def list_files(
        self,
        project_id: int,
        category: Optional[str] = None
    ) -> list:
        """列出项目文件

        Args:
            project_id: 项目 ID
            category: 文件分类

        Returns:
            文件列表
        """
        project_path = self.base_path / str(project_id)

        if not project_path.exists():
            return []

        if category:
            category_path = project_path / category
            if not category_path.exists():
                return []
            paths = category_path.glob("*")
        else:
            paths = project_path.rglob("*")

        files = []
        for p in paths:
            if p.is_file():
                files.append({
                    "name": p.name,
                    "path": str(p),
                    "size": p.stat().st_size,
                    "modified": p.stat().st_mtime
                })

        return files


# 全局实例
file_storage = FileStorage()
