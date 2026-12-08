"""迁移包原件完整性、路径归属与按 run 隔离的文件所有权。"""
from __future__ import annotations

import hashlib
import json
import re
import stat
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping, Sequence

MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_TOTAL_FILE_BYTES = 4 * 1024 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024


class FileIntegrityError(ValueError):
    """原件完整性或归属校验失败，禁止继续导入。"""


def safe_relative(value: Any) -> str:
    text = str(value or "")
    parts = text.split("/")
    if (not text or "\\" in text or "\x00" in text or ":" in text
            or PurePosixPath(text).is_absolute() or PureWindowsPath(text).drive
            or any(part in {"", ".", ".."} for part in parts)):
        raise FileIntegrityError(f"迁移包路径非法：{text!r}")
    return text


def owned_path(root: Path, relative: str) -> Path:
    """逐层拒绝软链接，且证明最终路径仍属于指定根。"""
    relative = safe_relative(relative)
    root = Path(root).absolute()
    if root.is_symlink():
        raise FileIntegrityError("存储根不能是符号链接")
    candidate = root / relative
    for component in [root, *root.parents]:
        if component.is_symlink():
            raise FileIntegrityError(f"存储目录包含符号链接：{component}")
    current = root
    for part in PurePosixPath(relative).parts:
        current /= part
        if current.is_symlink():
            raise FileIntegrityError(f"原件路径包含符号链接：{relative}")
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise FileIntegrityError("原件路径超出存储归属")
    return candidate


def validate_archive(archive: zipfile.ZipFile) -> None:
    seen: set[str] = set()
    members = archive.infolist()
    if len(members) > 100000 or sum(info.file_size for info in members) > MAX_TOTAL_FILE_BYTES + 512 * 1024 * 1024:
        raise FileIntegrityError('迁移包解压规模超过安全上限')
    for info in members:
        if not info.is_dir() and info.file_size > MAX_FILE_BYTES:
            raise FileIntegrityError('迁移包单成员超过安全上限')
        name = safe_relative(info.filename[:-1] if info.is_dir() else info.filename)
        # 大小写冲突在 Windows 上同样可能覆盖，按最严格语义拒绝。
        key = name.casefold()
        if key in seen:
            raise FileIntegrityError(f"ZIP 包含重复成员：{name}")
        seen.add(key)
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
            raise FileIntegrityError(f"ZIP 成员不是普通文件：{name}")


def validate_entries(archive: zipfile.ZipFile, entries: Sequence[Mapping[str, Any]],
                     *, max_file_bytes: int = MAX_FILE_BYTES,
                     max_total_bytes: int = MAX_TOTAL_FILE_BYTES) -> None:
    validate_archive(archive)
    expected: set[str] = set()
    refs: set[str] = set()
    total = 0
    for entry in entries:
        arc = safe_relative(entry.get("arcname"))
        ref = safe_relative(entry.get("datasource_ref"))
        if "/" in ref or len(PurePosixPath(arc).parts) != 3 or not arc.startswith(f"files/{ref}/"):
            raise FileIntegrityError(f"原件 ZIP 路径与数据源归属不一致：{arc}")
        if arc.casefold() in expected or ref in refs:
            raise FileIntegrityError(f"原件清单重复：{arc}")
        expected.add(arc.casefold())
        refs.add(ref)
        digest = str(entry.get("sha256") or "")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise FileIntegrityError(f"原件缺少有效 SHA256：{arc}")
        size = entry.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise FileIntegrityError(f"原件大小非法：{arc}")
        try:
            info = archive.getinfo(arc)
        except KeyError as exc:
            raise FileIntegrityError(f"迁移包缺少原件：{arc}") from exc
        if info.is_dir() or info.file_size != size:
            raise FileIntegrityError(f"原件大小与清单不符：{arc}")
        total += size
        if size > max_file_bytes or total > max_total_bytes:
            raise FileIntegrityError(f"原件超过大小预算：{arc}")
    actual = {info.filename.casefold() for info in archive.infolist()
              if info.filename.startswith("files/") and not info.is_dir()}
    if actual != expected:
        raise FileIntegrityError("原件清单与 ZIP 成员不对称")


def copy_verified(source: Any, sink: Any, *, size: int, sha256: str,
                  max_bytes: int = MAX_FILE_BYTES) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    while True:
        chunk = source.read(CHUNK_BYTES)
        if not chunk:
            break
        count += len(chunk)
        if count > size or count > max_bytes:
            raise FileIntegrityError("原件读取超过声明大小或预算")
        digest.update(chunk)
        sink.write(chunk)
    checksum = digest.hexdigest()
    if count != size or checksum != sha256.lower():
        raise FileIntegrityError("原件 SHA256 或字节数校验失败")
    return count, checksum


@dataclass
class FileStage:
    root: Path
    project_id: int
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    files: list[str] = field(default_factory=list)
    owns_manifest: bool = False
    checksums: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def namespace(self) -> str:
        run_id = safe_relative(self.run_id)
        if "/" in run_id:
            raise FileIntegrityError("run namespace 必须是单一目录名")
        return f"{int(self.project_id)}/imports/{run_id}"

    def target(self, relative: str) -> tuple[str, Path]:
        relative = safe_relative(relative)
        destination = f"{self.namespace}/{relative}"
        path = owned_path(self.root, destination)
        if path.exists() or destination in self.files:
            raise FileIntegrityError("原件目标已存在，禁止覆盖")
        if not self.files and owned_path(self.root, f"{self.namespace}/.file-ownership.json").exists():
            raise FileIntegrityError("run 已拥有文件，禁止复用已有命名空间")
        path.parent.mkdir(parents=True, exist_ok=True)
        # 写前登记所有权；异常/进程中断也可依清单恢复。
        if destination not in self.files:
            self.files.append(destination)
        self._persist()
        return destination, path

    def _persist(self) -> None:
        # 先保证 run 索引存在，再写文件所有权；实际原件写入发生在本函数返回之后。
        index = owned_path(self.root, f".ontology-import-staging/{safe_relative(self.run_id)}.json")
        index.parent.mkdir(parents=True, exist_ok=True)
        proof = {"run_id": self.run_id, "project_id": self.project_id}
        if index.exists():
            if json.loads(index.read_text(encoding="utf-8")) != proof:
                raise FileIntegrityError("run 索引已属于其他项目")
        else:
            with index.open("x", encoding="utf-8") as sink:
                json.dump(proof, sink)
        path = owned_path(self.root, f"{self.namespace}/.file-ownership.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = owned_path(self.root, f"{self.namespace}/.file-ownership.pending.json")
        pending.write_text(json.dumps({"run_id": self.run_id, "project_id": self.project_id,
                                       "files": self.files, "checksums": self.checksums}), encoding="utf-8")
        pending.replace(path)
        self.owns_manifest = True

    def cleanup(self) -> None:
        # 只删除明确登记在本 run 的文件，绝不递归删除项目目录。
        for relative in self.files:
            if not relative.startswith(self.namespace + "/"):
                raise FileIntegrityError("清理清单包含非本 run 文件")
            owned_path(self.root, relative).unlink(missing_ok=True)
        if self.owns_manifest:
            manifest = owned_path(self.root, f"{self.namespace}/.file-ownership.json")
            manifest.unlink(missing_ok=True)
            index = owned_path(self.root, f".ontology-import-staging/{safe_relative(self.run_id)}.json")
            if index.exists():
                indexed = json.loads(index.read_text(encoding="utf-8"))
                if indexed == {"run_id": self.run_id, "project_id": self.project_id}:
                    index.unlink()
            self.owns_manifest = False
        self.files.clear()


def cleanup_import_files(result: Any) -> None:
    """主事务/外层 commit=False 调用方回滚后调用；可重复执行。"""
    stage = getattr(result, "_file_stage", None)
    if stage is not None:
        stage.cleanup()


def retain_import_files(result: Any) -> None:
    """显式确认文件由已提交业务记录接管；不删除所有权清单。"""
    stage = getattr(result, "_file_stage", None)
    if stage is not None:
        stage._retained = True


def register_file_stage(db: Any, result: Any) -> None:
    """绑定外层事务：commit=False 的 rollback/close 也必须回收本 run 文件。"""
    from sqlalchemy import event

    session = getattr(db, "sync_session", db)
    stage = getattr(result, "_file_stage", None)
    if stage is None:
        return
    session.info.setdefault("ontology_package_file_stages", []).append(stage)
    if session.info.get("ontology_package_file_events"):
        return
    session.info["ontology_package_file_events"] = True

    def committed(current: Any) -> None:
        if not current.in_nested_transaction():
            for item in current.info.get("ontology_package_file_stages", []):
                item._retained = True

    def ended(current: Any, transaction: Any) -> None:
        if transaction.parent is not None:
            return
        for item in current.info.pop("ontology_package_file_stages", []):
            if not getattr(item, "_retained", False):
                item.cleanup()

    event.listen(session, "after_commit", committed)
    event.listen(session, "after_transaction_end", ended)


async def recover_staged_files(db: Any, import_run_id: str, project_id: int) -> None:
    """在同一事务内锁定 staged run 后，仅回收该项目本 run 的中断写入。"""
    from sqlalchemy import select
    from app.config import settings
    from app.models.ontology_import_run import OntologyImportRun

    run = (await db.execute(select(OntologyImportRun).where(
        OntologyImportRun.id == import_run_id).with_for_update())).scalar_one_or_none()
    if run is None or run.status != "staged":
        raise FileIntegrityError("只允许恢复已锁定的 staged 导入 run")
    if run.target_project_id is not None and int(run.target_project_id) != int(project_id):
        raise FileIntegrityError("恢复目标项目与 run 不一致")
    root = Path(settings.FILE_STORAGE_PATH or "./storage").absolute()
    index = owned_path(root, f".ontology-import-staging/{safe_relative(import_run_id)}.json")
    prior_project_id = int(project_id)
    if index.exists():
        indexed = json.loads(index.read_text(encoding="utf-8"))
        if indexed.get("run_id") != str(import_run_id):
            raise FileIntegrityError("中断索引 run 归属不一致")
        prior_project_id = int(indexed["project_id"])
        if run.target_project_id is not None and prior_project_id != int(run.target_project_id):
            raise FileIntegrityError("中断索引目标项目与 run 不一致")
    stage = FileStage(root, prior_project_id, str(import_run_id))
    manifest_path = owned_path(stage.root, f"{stage.namespace}/.file-ownership.json")
    if not manifest_path.exists():
        # 索引先于原件落盘；此窗口中没有原件可回收。
        index.unlink(missing_ok=True)
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("run_id") != str(import_run_id) or manifest.get("project_id") != prior_project_id:
        raise FileIntegrityError("中断原件清单归属不一致")
    files = manifest.get("files")
    if not isinstance(files, list):
        raise FileIntegrityError("中断原件清单非法")
    # 先证明整个清单合法，再执行任何删除，避免恶意后续条目造成部分清理。
    for relative in files:
        if not isinstance(relative, str) or not relative.startswith(stage.namespace + "/"):
            raise FileIntegrityError("中断清单包含非本 run 原件")
        owned_path(stage.root, relative)
    stage.files = files
    stage.owns_manifest = True
    stage.cleanup()


async def finalize_import_files(db: Any, import_run_id: str) -> None:
    """提交后按 durable run 与磁盘所有权清单再次流式校验，幂等重试。"""
    from app.config import settings
    from app.models.ontology_import_run import OntologyImportRun

    run = await db.get(OntologyImportRun, import_run_id)
    if run is None:
        raise FileIntegrityError("导入 run 不存在")
    stage_data = dict((run.result or {}).get("file_stage") or {})
    if not stage_data:
        return
    if str(stage_data.get("run_id")) != str(import_run_id):
        raise FileIntegrityError("原件清单 run 归属不一致")
    root = Path(settings.FILE_STORAGE_PATH or "./storage").absolute()
    stage = FileStage(root, int(stage_data["project_id"]), str(import_run_id))
    manifest = json.loads(owned_path(root, f"{stage.namespace}/.file-ownership.json").read_text(encoding="utf-8"))
    files = list(stage_data.get("files") or [])
    if (manifest.get("run_id") != str(import_run_id)
            or manifest.get("project_id") != stage.project_id or manifest.get("files") != files):
        raise FileIntegrityError("磁盘原件所有权清单与 run 不一致")
    if manifest.get("checksums") != stage_data.get("checksums"):
        raise FileIntegrityError("磁盘原件摘要与事务提交证明不一致")
    class NullSink:
        def write(self, chunk: bytes) -> None:
            pass
    for relative in files:
        if not str(relative).startswith(stage.namespace + "/"):
            raise FileIntegrityError("原件不属于当前 run")
        proof = manifest.get("checksums", {}).get(relative)
        if not proof:
            raise FileIntegrityError("原件缺少验证摘要")
        with owned_path(root, relative).open("rb") as source:
            copy_verified(source, NullSink(), size=proof["bytes"], sha256=proof["sha256"])


def write_verified_zip_file(archive: zipfile.ZipFile, entry: Mapping[str, Any]) -> None:
    """写入 ZIP 的同一字节流重算摘要，源文件并发变化必须使整个导出失败。"""
    source_path = Path(entry["_resolved_path"])
    if source_path.is_symlink():
        raise FileIntegrityError("导出原件不能是符号链接")
    with source_path.open("rb") as source, archive.open(str(entry["arcname"]), "w", force_zip64=True) as sink:
        copy_verified(source, sink, size=int(entry["bytes"]), sha256=str(entry["sha256"]))
