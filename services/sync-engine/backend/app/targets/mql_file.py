"""Atomic, constant-memory MQL file export sink."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, ContextManager, Sequence, TextIO

from .base import PipelineRunContext
from .m3.mql import M3MQLContract
from .m3.schema import m3_class_name


@dataclass
class _DataArtifact:
    artifact_key: str
    artifact_type: str
    label: str
    entity_kind: str
    entity_key: str
    temp_path: Path
    final_path: Path
    record_count: int = 0


class MQLExportResourceError(RuntimeError):
    """The filesystem cannot safely accept more MQL export bytes."""

    def __init__(self, code: str, message: str) -> None:
        self.code = str(code)
        super().__init__(message)


def _try_lock(output: BinaryIO) -> None:
    output.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(output.fileno(), msvcrt.LK_NBLCK, 1)
        return
    import fcntl

    fcntl.flock(output.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(output: BinaryIO) -> None:
    output.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(output.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(output.fileno(), fcntl.LOCK_UN)


@contextmanager
def filesystem_lock(
    path: str | Path,
    *,
    timeout_seconds: float = 30.0,
) -> Iterator[None]:
    """Hold one small cross-process filesystem lock without extra packages."""

    lock_path = Path(path).resolve()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    with lock_path.open("a+b") as output:
        if output.seek(0, os.SEEK_END) == 0:
            output.write(b"\0")
            output.flush()
        while True:
            try:
                _try_lock(output)
                break
            except (BlockingIOError, OSError):
                if time.monotonic() >= deadline:
                    raise MQLExportResourceError(
                        "mql_export_lock_timeout",
                        f"等待 MQL 导出文件锁超时：{lock_path.name}",
                    )
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(output)


def export_root_usage_bytes(export_root: str | Path) -> int:
    root = Path(export_root).resolve()
    if not root.exists():
        return 0
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file() and ".locks" not in path.relative_to(root).parts:
                total += max(0, int(path.stat().st_size))
        except FileNotFoundError:
            continue
    return total


def ensure_export_capacity(
    export_root: str | Path,
    *,
    incoming_bytes: int,
    root_quota_bytes: int = 0,
    min_free_bytes: int = 0,
    current_usage_bytes: int | None = None,
    current_free_bytes: int | None = None,
) -> None:
    root = Path(export_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    incoming = max(0, int(incoming_bytes))
    quota = max(0, int(root_quota_bytes))
    minimum_free = max(0, int(min_free_bytes))
    usage = (
        export_root_usage_bytes(root)
        if current_usage_bytes is None
        else max(0, int(current_usage_bytes))
    )
    free = (
        int(shutil.disk_usage(root).free)
        if current_free_bytes is None
        else max(0, int(current_free_bytes))
    )
    if quota and usage + incoming > quota:
        raise MQLExportResourceError(
            "mql_export_root_quota_exceeded",
            "MQL 导出根目录已达到容量上限，需清理历史导出后重试",
        )
    if minimum_free and free - incoming < minimum_free:
        raise MQLExportResourceError(
            "mql_export_free_space_guard",
            "MQL 导出会突破磁盘剩余空间安全线，需释放磁盘空间后重试",
        )


@contextmanager
def export_root_lock(
    export_root: str | Path,
    *,
    timeout_seconds: float = 30.0,
) -> Iterator[None]:
    root = Path(export_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with filesystem_lock(
        root / ".locks" / "mql-export-root.lock",
        timeout_seconds=timeout_seconds,
    ):
        yield


def _run_lock_filename(export_root: Path, safe_run_id: str) -> str:
    """Build a bounded, collision-resistant lock filename for one run."""

    digest = hashlib.sha256(
        f"{export_root}\0{safe_run_id}".encode("utf-8")
    ).hexdigest()[:32]
    return f"mql-run-{digest}.lock"


@contextmanager
def export_run_lock(
    export_root: str | Path,
    run_id: Any,
    *,
    quota_root: str | Path | None = None,
    timeout_seconds: float = 30.0,
) -> Iterator[None]:
    """Serialize one deterministic run's create, retry, and cleanup lifecycle."""

    root = Path(export_root).resolve()
    quota = Path(quota_root or export_root).resolve()
    safe_run_id = _safe_run_id(run_id)
    with filesystem_lock(
        quota / ".locks" / _run_lock_filename(root, safe_run_id),
        timeout_seconds=timeout_seconds,
    ):
        yield


def _safe_run_id(run_id: Any) -> str:
    value = re.sub(r"[^A-Za-z0-9_-]+", "_", str(run_id or "")).strip("_")
    if not value:
        raise ValueError("pipeline run_id 不能生成安全文件名")
    return value


def cleanup_run_artifacts(export_root: str | Path, run_id: Any) -> None:
    """Delete final and temporary MQL files owned by one deterministic run."""

    root = Path(export_root).resolve()
    safe_run_id = _safe_run_id(run_id)
    for pattern in (
        f"{safe_run_id}-*.mql",
        f".{safe_run_id}-*.mql.tmp",
    ):
        for path in root.glob(pattern):
            if path.is_file():
                path.unlink(missing_ok=True)


class MQLFileSink:
    target_key = "mql_file"
    durable_across_process_restarts = False

    def __init__(
        self,
        export_root: str | Path,
        *,
        quota_root: str | Path | None = None,
        max_mql_bytes: int = 0,
        root_quota_bytes: int = 0,
        min_free_bytes: int = 0,
        lock_timeout_seconds: float = 30.0,
        cancellation_check: Callable[[], None] | None = None,
    ) -> None:
        self.export_root = Path(export_root).resolve()
        self.quota_root = Path(quota_root or export_root).resolve()
        self.max_mql_bytes = max(0, int(max_mql_bytes))
        self.root_quota_bytes = max(0, int(root_quota_bytes))
        self.min_free_bytes = max(0, int(min_free_bytes))
        self.lock_timeout_seconds = max(0.0, float(lock_timeout_seconds))
        self.cancellation_check = cancellation_check
        self._context: PipelineRunContext | None = None
        self._contract: M3MQLContract | None = None
        self._schema_file: TextIO | None = None
        self._schema_temp: Path | None = None
        self._schema_path: Path | None = None
        self._safe_run_id = ""
        self._data_artifacts: dict[tuple[str, str], _DataArtifact] = {}
        self._active_data_key: tuple[str, str] | None = None
        self._active_data_file: TextIO | None = None
        self._object_count = 0
        self._relation_count = 0
        self._mql_bytes_written = 0
        self._resource_window_usage: int | None = None
        self._resource_window_free: int | None = None
        self._resource_window_added = 0
        self._cancel_check_counter = 0
        self._run_lock_context: ContextManager[None] | None = None

    async def open(self, context: PipelineRunContext) -> None:
        if self._context is not None:
            raise RuntimeError("MQL file sink 已经打开")
        self.export_root.mkdir(parents=True, exist_ok=True)
        self.quota_root.mkdir(parents=True, exist_ok=True)
        self._safe_run_id = _safe_run_id(context.run_id)
        self._data_artifacts = {}
        self._active_data_key = None
        self._active_data_file = None
        self._object_count = 0
        self._relation_count = 0
        self._mql_bytes_written = 0
        self._cancel_check_counter = 0
        self._context = context
        self._contract = M3MQLContract(context.plan)
        self._schema_path = self.export_root / f"{self._safe_run_id}-schema.mql"
        self._schema_temp = self.export_root / f".{self._safe_run_id}-schema.mql.tmp"
        try:
            self._acquire_run_lock()
            self._check_cancelled(force=True)
            with self._resource_window():
                self._cleanup_previous_run_artifacts()
                self._schema_file = self._schema_temp.open(
                    "w",
                    encoding="utf-8",
                    newline="\n",
                )
                for statement in self._contract.schema_statements():
                    self._check_cancelled()
                    self._write_statement(self._schema_file, statement)
        except BaseException as exc:
            await self.abort(exc)
            raise

    def _cleanup_previous_run_artifacts(self) -> None:
        """Remove only stale final/temp files owned by this run id.

        A retry reuses the deterministic run id and export directory. The
        database metadata is replaced on completion, so leaving an artifact
        from a previous attempt would expose a file that is no longer part of
        the current export.
        """

        cleanup_run_artifacts(self.export_root, self._safe_run_id)

    async def write_objects(self, records: Sequence[dict[str, Any]]) -> None:
        contract = self._require_open_contract()
        self._check_cancelled(force=True)
        with self._resource_window():
            for record in records:
                self._check_cancelled()
                statement = contract.object_statement(record)
                class_name = m3_class_name(record.get("class_name"))
                self._write_data_statement("object", class_name, statement)
                self._object_count += 1

    async def write_relations(self, records: Sequence[dict[str, Any]]) -> None:
        contract = self._require_open_contract()
        self._check_cancelled(force=True)
        with self._resource_window():
            for record in records:
                self._check_cancelled()
                statement = contract.relation_statement(record)
                relationship_key = str(record.get("relationship_key") or "").strip()
                self._write_data_statement("relation", relationship_key, statement)
                self._relation_count += 1

    async def finish(self) -> dict[str, Any]:
        if not all((self._schema_file, self._schema_temp, self._schema_path)):
            raise RuntimeError("MQL file sink 尚未打开")
        self._check_cancelled(force=True)
        with self._resource_window():
            schema_file = self._schema_file
            schema_file.flush()
            os.fsync(schema_file.fileno())
            schema_file.close()
            self._schema_file = None
            self._close_active_data_file()
            ordered_data_artifacts = sorted(
                self._data_artifacts.values(),
                key=lambda item: (item.entity_kind, item.entity_key),
            )
            for artifact in ordered_data_artifacts:
                with artifact.temp_path.open("r+b") as output:
                    os.fsync(output.fileno())
            os.replace(self._schema_temp, self._schema_path)
            artifacts = [
                self._artifact(
                    self._schema_path,
                    artifact_key="m3_schema_mql",
                    artifact_type="m3_schema_mql",
                    label="M3 结构定义",
                    metadata={"artifact_kind": "schema"},
                ),
            ]
            for artifact in ordered_data_artifacts:
                os.replace(artifact.temp_path, artifact.final_path)
                metadata_key = (
                    "class_name" if artifact.entity_kind == "object" else "relationship_key"
                )
                artifacts.append(self._artifact(
                    artifact.final_path,
                    artifact_key=artifact.artifact_key,
                    artifact_type=artifact.artifact_type,
                    label=artifact.label,
                    metadata={
                        "artifact_kind": artifact.entity_kind,
                        metadata_key: artifact.entity_key,
                        "record_count": artifact.record_count,
                    },
                ))
        object_count = self._object_count
        relation_count = self._relation_count
        self._context = None
        self._contract = None
        self._data_artifacts = {}
        result = {
            "object_count": object_count,
            "relation_count": relation_count,
            "artifacts": artifacts,
            "mql_bytes": self._mql_bytes_written,
        }
        self._release_run_lock()
        return result

    async def abort(self, _error: BaseException) -> None:
        owns_run_lock = self._run_lock_context is not None
        for output in (self._schema_file, self._active_data_file):
            if output is not None and not output.closed:
                output.close()
        self._schema_file = None
        self._active_data_file = None
        paths = [self._schema_temp, self._schema_path]
        for artifact in self._data_artifacts.values():
            paths.extend((artifact.temp_path, artifact.final_path))
        # An instance that timed out waiting for the run lock must never delete
        # files owned by the worker currently holding that lock.
        if owns_run_lock:
            for path in paths:
                if path is not None:
                    path.unlink(missing_ok=True)
        self._context = None
        self._contract = None
        self._active_data_key = None
        self._data_artifacts = {}
        self._resource_window_usage = None
        self._resource_window_free = None
        self._resource_window_added = 0
        if owns_run_lock:
            self._release_run_lock()

    def _acquire_run_lock(self) -> None:
        if self._run_lock_context is not None:
            raise RuntimeError("MQL file sink 运行锁已持有")
        context = export_run_lock(
            self.export_root,
            self._safe_run_id,
            quota_root=self.quota_root,
            timeout_seconds=self.lock_timeout_seconds,
        )
        try:
            context.__enter__()
        except BaseException:
            # The context manager did not acquire the lock. Do not retain it in
            # the instance because abort() must not attempt cleanup as owner.
            raise
        self._run_lock_context = context

    def _release_run_lock(self) -> None:
        context = self._run_lock_context
        self._run_lock_context = None
        if context is not None:
            context.__exit__(None, None, None)

    @contextmanager
    def _resource_window(self) -> Iterator[None]:
        """Serialize a write window while reserving its filesystem budget."""

        self._flush_open_files()
        with export_root_lock(
            self.quota_root,
            timeout_seconds=self.lock_timeout_seconds,
        ):
            self._resource_window_usage = export_root_usage_bytes(self.quota_root)
            self._resource_window_free = int(shutil.disk_usage(self.quota_root).free)
            self._resource_window_added = 0
            try:
                yield
            finally:
                self._resource_window_usage = None
                self._resource_window_free = None
                self._resource_window_added = 0

    def _flush_open_files(self) -> None:
        for output in (self._schema_file, self._active_data_file):
            if output is not None and not output.closed:
                output.flush()

    def _check_cancelled(self, *, force: bool = False) -> None:
        if self.cancellation_check is None:
            return
        if not force:
            self._cancel_check_counter += 1
            if self._cancel_check_counter < 64:
                return
        self._cancel_check_counter = 0
        self.cancellation_check()

    def _reserve_statement_bytes(self, byte_count: int) -> None:
        amount = max(0, int(byte_count))
        next_total = self._mql_bytes_written + amount
        if self.max_mql_bytes and next_total > self.max_mql_bytes:
            raise MQLExportResourceError(
                "mql_export_mql_budget_exceeded",
                "本次 MQL 导出超过单次字节预算",
            )
        if self._resource_window_usage is not None:
            ensure_export_capacity(
                self.quota_root,
                incoming_bytes=self._resource_window_added + amount,
                root_quota_bytes=self.root_quota_bytes,
                min_free_bytes=self.min_free_bytes,
                current_usage_bytes=self._resource_window_usage,
                current_free_bytes=self._resource_window_free,
            )
            self._resource_window_added += amount
        elif self.root_quota_bytes or self.min_free_bytes:
            with export_root_lock(
                self.quota_root,
                timeout_seconds=self.lock_timeout_seconds,
            ):
                ensure_export_capacity(
                    self.quota_root,
                    incoming_bytes=amount,
                    root_quota_bytes=self.root_quota_bytes,
                    min_free_bytes=self.min_free_bytes,
                )
        self._mql_bytes_written = next_total

    def _require_open_contract(self) -> M3MQLContract:
        if self._contract is None or self._context is None:
            raise RuntimeError("MQL file sink 尚未打开")
        return self._contract

    def _write_data_statement(
        self,
        entity_kind: str,
        entity_key: str,
        statement: str,
    ) -> None:
        artifact = self._get_or_create_data_artifact(entity_kind, entity_key)
        output = self._open_data_file(artifact)
        self._write_statement(output, statement)
        artifact.record_count += 1

    def _get_or_create_data_artifact(
        self,
        entity_kind: str,
        entity_key: str,
    ) -> _DataArtifact:
        lookup_key = (entity_kind, entity_key)
        existing = self._data_artifacts.get(lookup_key)
        if existing is not None:
            return existing
        if entity_kind == "object":
            artifact_type = "m3_object_data_mql"
            label_prefix = "对象数据"
        elif entity_kind == "relation":
            artifact_type = "m3_relation_data_mql"
            label_prefix = "关系数据"
        else:
            raise ValueError(f"不支持的 MQL 数据产物类型：{entity_kind}")
        token = self._artifact_token(entity_kind, entity_key)
        filename = f"{self._safe_run_id}-{entity_kind}-{token}.mql"
        temp_path = self.export_root / f".{filename}.tmp"
        temp_path.unlink(missing_ok=True)
        artifact = _DataArtifact(
            artifact_key=f"{artifact_type}__{token}",
            artifact_type=artifact_type,
            label=f"{label_prefix}：{self._display_name(entity_kind, entity_key)}",
            entity_kind=entity_kind,
            entity_key=entity_key,
            temp_path=temp_path,
            final_path=self.export_root / filename,
        )
        self._data_artifacts[lookup_key] = artifact
        return artifact

    def _open_data_file(self, artifact: _DataArtifact) -> TextIO:
        lookup_key = (artifact.entity_kind, artifact.entity_key)
        if self._active_data_key == lookup_key and self._active_data_file is not None:
            return self._active_data_file
        self._close_active_data_file()
        self._active_data_key = lookup_key
        self._active_data_file = artifact.temp_path.open(
            "a",
            encoding="utf-8",
            newline="\n",
        )
        return self._active_data_file

    def _close_active_data_file(self) -> None:
        if self._active_data_file is not None and not self._active_data_file.closed:
            self._active_data_file.close()
        self._active_data_file = None
        self._active_data_key = None

    def _display_name(self, entity_kind: str, entity_key: str) -> str:
        contract = self._require_open_contract()
        if entity_kind == "object":
            definition = contract.classes.get(entity_key) or {}
            alias = (
                definition.get("class_alias")
                or definition.get("name_zh")
                or definition.get("label")
            )
        else:
            ontology = self._context.plan.get("ontology") or {}
            definition = next(
                (
                    item
                    for item in ontology.get("relationships") or []
                    if isinstance(item, dict)
                    and str(
                        item.get("relationship_key")
                        or item.get("relation_key")
                        or ""
                    ).strip() == entity_key
                ),
                {},
            )
            alias = (
                definition.get("edge_alias")
                or definition.get("relation_alias")
                or definition.get("name_zh")
                or definition.get("label")
            )
        alias_text = str(alias or "").strip()
        return f"{alias_text}（{entity_key}）" if alias_text and alias_text != entity_key else entity_key

    @staticmethod
    def _artifact_token(entity_kind: str, entity_key: str) -> str:
        readable = re.sub(r"[^A-Za-z0-9_-]+", "_", entity_key).strip("_").lower()
        readable = readable[:48].rstrip("_") or entity_kind
        digest = hashlib.sha256(
            f"{entity_kind}:{entity_key}".encode("utf-8")
        ).hexdigest()[:8]
        return f"{readable}-{digest}"

    def _write_statement(self, output: TextIO, statement: str) -> None:
        line = str(statement).strip().rstrip(";") + ";\n"
        self._reserve_statement_bytes(len(line.encode("utf-8")))
        output.write(line)

    @staticmethod
    def _artifact(
        path: Path,
        *,
        artifact_key: str,
        artifact_type: str,
        label: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "artifact_key": artifact_key,
            "artifact_type": artifact_type,
            "label": label,
            "path": str(path),
            "filename": path.name,
            "byte_size": path.stat().st_size,
            "content_type": "text/plain; charset=utf-8",
            "metadata": metadata,
        }


__all__ = [
    "MQLExportResourceError",
    "MQLFileSink",
    "cleanup_run_artifacts",
    "ensure_export_capacity",
    "export_root_lock",
    "export_root_usage_bytes",
    "export_run_lock",
    "filesystem_lock",
]
