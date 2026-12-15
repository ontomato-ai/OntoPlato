"""对象存储服务（Phase C / PC-01）"""
from __future__ import annotations

import json
import os
import uuid
import hashlib
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, Optional
from uuid import UUID

import aiofiles

from app.config import settings
from app.log_config import get_logger

logger = get_logger(__name__)


class ObjectStorageService:
    """统一产物存储服务。

    平台保存治理产物、报告、快照、发布文件，以及按项目隔离持久化的上传文件型数据源全量解析结果。
    当前统一写入本地 `object://` 存储，避免引入额外对象存储运行时依赖。
    """

    def __init__(self) -> None:
        self.driver = "local"
        self.local_base_path = Path(settings.FILE_STORAGE_PATH or "./storage") / "objects"
        self.local_base_path.mkdir(parents=True, exist_ok=True)
        self._make_path_readable(self.local_base_path, is_dir=True)

    def build_object_key(
        self,
        project_id: int,
        category: str,
        filename: str,
    ) -> str:
        """构造统一对象 key，避免业务侧散落命名规则。"""
        safe_category = (category or "general").strip().replace(" ", "_")
        safe_name = os.path.basename(filename or "unnamed.bin").replace(" ", "_")
        date_prefix = datetime.now(timezone.utc).strftime("%Y/%m/%d")
        return f"{project_id}/{safe_category}/{date_prefix}/{uuid.uuid4().hex}-{safe_name}"

    async def health_check(self) -> Dict[str, Any]:
        """返回对象存储健康状态。"""
        return {
            "driver": self.driver,
            "healthy": self.local_base_path.exists(),
            "bucket": None,
            "detail": f"local path: {self.local_base_path}",
        }

    async def upload_bytes(
        self,
        content: bytes,
        project_id: int,
        category: str,
        filename: str,
        content_type: str = "application/octet-stream",
    ) -> Dict[str, Any]:
        """上传二进制内容，返回统一对象元信息。"""
        object_key = self.build_object_key(project_id, category, filename)
        target = self.local_base_path / object_key
        target.parent.mkdir(parents=True, exist_ok=True)
        self._make_path_readable(target.parent, is_dir=True)
        async with aiofiles.open(target, "wb") as f:
            await f.write(content)
        self._make_path_readable(target, is_dir=False)
        return {
            "driver": self.driver,
            "bucket": None,
            "object_key": object_key,
            "size": len(content),
            "url": f"object://{object_key}",
        }

    async def upload_json(
        self,
        payload: Any,
        project_id: int,
        category: str,
        filename: str,
    ) -> Dict[str, Any]:
        """上传 JSON 内容。"""
        content = json.dumps(self._json_safe(payload), ensure_ascii=False, indent=2).encode("utf-8")
        return await self.upload_bytes(
            content=content,
            project_id=project_id,
            category=category,
            filename=filename,
            content_type="application/json",
        )

    async def upload_json_records(
        self,
        payload: Dict[str, Any],
        records: Iterable[Any],
        project_id: int,
        category: str,
        filename: str,
    ) -> Dict[str, Any]:
        """Write a JSON object whose records array is streamed in chunks.

        Mapping materialization can produce millions of records. Calling
        ``json.dumps`` on the complete payload creates a second copy of the
        whole artifact in memory, which is unsafe for large fact tables.
        """
        object_key = self.build_object_key(project_id, category, filename)
        target = self.local_base_path / object_key
        target.parent.mkdir(parents=True, exist_ok=True)
        self._make_path_readable(target.parent, is_dir=True)

        metadata = dict(payload or {})
        metadata.pop("records", None)
        prefix = json.dumps(self._json_safe(metadata), ensure_ascii=False, indent=2)
        if not prefix.endswith("}"):
            raise ValueError("streamed JSON payload must be an object")
        chunks: list[str] = [prefix[:-1], ',\n  "records": [\n']
        first = True
        buffered_size = len(chunks[0]) + len(chunks[1])

        async with aiofiles.open(target, "w", encoding="utf-8") as file:
            await file.write("".join(chunks))
            chunks = []
            for record in records:
                encoded = json.dumps(
                    self._json_safe(record),
                    ensure_ascii=False,
                    indent=2,
                )
                if not first:
                    encoded = ",\n" + encoded
                first = False
                chunks.append(encoded)
                buffered_size += len(encoded)
                if buffered_size >= 1024 * 1024:
                    await file.write("".join(chunks))
                    chunks = []
                    buffered_size = 0
            if chunks:
                await file.write("".join(chunks))
            await file.write("\n  ]\n}\n")
        self._make_path_readable(target, is_dir=False)
        return {
            "driver": self.driver,
            "bucket": None,
            "object_key": object_key,
            "size": target.stat().st_size,
            "url": f"object://{object_key}",
        }

    async def upload_content_addressed_json(
        self,
        payload: Any,
        project_id: int,
        category: str,
    ) -> Dict[str, Any]:
        """Persist immutable JSON under a checksum-derived key."""
        content = json.dumps(
            self._json_safe(payload),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        checksum = hashlib.sha256(content).hexdigest()
        safe_category = (category or "general").strip().replace(" ", "_")
        object_key = f"{int(project_id)}/{safe_category}/{checksum}.json"
        target = self.local_base_path / object_key
        target.parent.mkdir(parents=True, exist_ok=True)
        self._make_path_readable(target.parent, is_dir=True)
        if not target.exists():
            async with aiofiles.open(target, "wb") as file:
                await file.write(content)
            self._make_path_readable(target, is_dir=False)
        return {
            "driver": self.driver,
            "bucket": None,
            "object_key": object_key,
            "size": len(content),
            "checksum": checksum,
            "url": f"object://{object_key}",
        }

    def _json_safe(self, value: Any) -> Any:
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, UUID):
            return str(value)
        if isinstance(value, dict):
            return {str(key): self._json_safe(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [self._json_safe(item) for item in value]
        return str(value)

    async def read_bytes(self, uri: str) -> bytes:
        """按 URI 读取对象内容。"""
        if not uri:
            raise ValueError("storage uri is required")

        if uri.startswith("s3://"):
            raise ValueError("旧版外部对象存储产物已退役，请重新生成当前产物后下载")

        path = self._resolve_local_uri(uri)
        async with aiofiles.open(path, "rb") as f:
            return await f.read()

    async def read_json(self, uri: str) -> Any:
        """按 URI 读取 JSON。"""
        content = await self.read_bytes(uri)
        return json.loads(content.decode("utf-8"))

    async def verify_checksum(self, uri: str, expected_checksum: str) -> bool:
        """Verify an object incrementally without loading the payload into memory."""
        path = self._resolve_local_uri(uri)
        hasher = hashlib.sha256()
        async with aiofiles.open(path, "rb") as file:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest() == str(expected_checksum or "").strip().lower()

    def resolve_local_path(self, uri: str) -> Path:
        """Resolve an object URI for a streaming response without reading it into memory."""
        return self._resolve_local_uri(uri)

    def _resolve_local_uri(self, uri: str) -> Path:
        """解析 local 模式下的对象 URI。"""
        if uri.startswith("object://"):
            relative = uri[len("object://"):].lstrip("/")
            candidate = self.local_base_path / relative
        else:
            candidate = Path(uri)
            if not candidate.is_absolute():
                candidate = self.local_base_path / uri

        candidate = candidate.resolve()
        base = self.local_base_path.resolve()
        if not str(candidate).startswith(str(base)):
            raise ValueError("invalid storage uri")
        if not candidate.exists():
            raise FileNotFoundError(f"storage object not found: {uri}")
        return candidate

    def _make_path_readable(self, path: Path, *, is_dir: bool) -> None:
        """Allow read-only plugin containers with different UIDs to read local artifacts."""
        try:
            os.chmod(path, 0o755 if is_dir else 0o644)
        except OSError:
            logger.debug("skip chmod for object storage path: %s", path, exc_info=True)

# 全局单例，供 API 和服务层复用
object_storage_service = ObjectStorageService()
