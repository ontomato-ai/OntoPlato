"""Atomic publication and loading of immutable AI asset index revisions."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from threading import RLock
from typing import Any

from .asset_contracts import AssetManifestError
from .prompt_assets import BuiltinPromptProvider, PromptAssetSnapshot


class PromptAssetIndexStore:
    """Publish immutable revision files and switch one small current pointer."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.current_path = self.root / "current.json"

    def publish(self, snapshot: PromptAssetSnapshot) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        document = snapshot.index_document(include_contents=True)
        revision = _revision_suffix(snapshot.revision)
        release_path = self.root / f"index-{revision}.json"
        if release_path.exists():
            existing = _read_json(release_path)
            if existing != document:
                raise AssetManifestError(
                    "资产 revision 文件已存在但内容不一致："
                    f"revision={snapshot.revision} path={release_path}"
                )
        else:
            _atomic_write_json(release_path, document)

        pointer = {
            "schema_version": "1",
            "catalog_revision": snapshot.revision,
            "index_file": release_path.name,
            "index_digest": _document_digest(document),
        }
        _atomic_write_json(self.current_path, pointer)
        return document

    def load_pointer(self) -> dict[str, str]:
        pointer = _read_json(self.current_path)
        if pointer.get("schema_version") != "1":
            raise AssetManifestError(
                f"资产 current 指针 schema_version 不受支持：{self.current_path}"
            )
        catalog_revision = str(pointer.get("catalog_revision") or "")
        revision = _revision_suffix(catalog_revision)
        file_name = str(pointer.get("index_file") or "")
        if (
            not file_name
            or Path(file_name).name != file_name
            or file_name != f"index-{revision}.json"
        ):
            raise AssetManifestError(
                f"资产 current 指针 index_file 非法：{self.current_path}"
            )
        result = {
            "catalog_revision": catalog_revision,
            "index_file": file_name,
        }
        index_digest = str(pointer.get("index_digest") or "").strip()
        if index_digest:
            _revision_suffix(index_digest)
            result["index_digest"] = index_digest
        return result

    def load_current(self, *, pointer: dict[str, str] | None = None) -> dict[str, Any]:
        pointer = pointer or self.load_pointer()
        release_path = (self.root / pointer["index_file"]).resolve()
        try:
            release_path.relative_to(self.root)
        except ValueError as exc:
            raise AssetManifestError(
                f"资产 current 指针逃逸出索引目录：{file_name}"
            ) from exc
        document = _read_json(release_path)
        expected_index_digest = str(pointer.get("index_digest") or "")
        if expected_index_digest:
            actual_index_digest = _document_digest(document)
            if actual_index_digest != expected_index_digest:
                raise AssetManifestError(
                    "资产 revision 文件 index_digest 不一致："
                    f"expected={expected_index_digest} actual={actual_index_digest} "
                    f"path={release_path}"
                )
        elif "contents" in document:
            raise AssetManifestError(
                "自包含资产 revision 缺少 current.index_digest："
                f"path={self.current_path}"
            )
        if document.get("catalog_revision") != pointer.get("catalog_revision"):
            raise AssetManifestError(
                "资产 current 指针与 revision 文件不一致："
                f"pointer={pointer.get('catalog_revision')} "
                f"document={document.get('catalog_revision')}"
            )
        return document


class PromptAssetSnapshotManager:
    """Switch new runs to the atomically published revision.

    Existing callers retain the immutable snapshot object they already
    received. Each new run reads only the small current pointer and rebuilds
    manifests when that pointer changes.
    """

    def __init__(self, *, asset_root: str | Path, index_root: str | Path) -> None:
        self.asset_root = Path(asset_root).resolve()
        self.index_store = PromptAssetIndexStore(index_root)
        self._lock = RLock()
        self._snapshots: dict[int | None, tuple[str | None, PromptAssetSnapshot]] = {}

    def snapshot_for_run(self, project_id: int | None = None) -> PromptAssetSnapshot:
        for _attempt in range(3):
            pointer = self._published_pointer()
            target_revision = (
                pointer["catalog_revision"] if pointer is not None else None
            )
            with self._lock:
                cached = self._snapshots.get(project_id)
                if cached is not None and cached[0] == target_revision:
                    return cached[1]

            if pointer is not None:
                document = self.index_store.load_current(pointer=pointer)
                if isinstance(document.get("contents"), dict):
                    snapshot = PromptAssetSnapshot.from_index_document(document)
                else:
                    # Expand compatibility for indexes published before
                    # immutable Prompt bytes were embedded in the release.
                    provider = BuiltinPromptProvider.from_root(self.asset_root)
                    snapshot = PromptAssetSnapshot.build(
                        [provider], project_id=project_id
                    )
            else:
                # Development mounts may intentionally run without a compiled
                # release. Production publishing always provides current.json.
                provider = BuiltinPromptProvider.from_root(self.asset_root)
                snapshot = PromptAssetSnapshot.build([provider], project_id=project_id)
            confirmed_pointer = self._published_pointer()
            confirmed_revision = (
                confirmed_pointer["catalog_revision"]
                if confirmed_pointer is not None
                else None
            )
            if confirmed_revision != target_revision:
                continue
            if (
                confirmed_revision is not None
                and snapshot.revision != confirmed_revision
            ):
                raise AssetManifestError(
                    "已发布资产索引与 Prompt manifest revision 不一致："
                    f"published={confirmed_revision} actual={snapshot.revision}"
                )
            with self._lock:
                self._snapshots[project_id] = (confirmed_revision, snapshot)
            return snapshot
        raise AssetManifestError("资产 current 指针在快照构建期间持续变化，请重试")

    def _published_pointer(self) -> dict[str, str] | None:
        if not self.index_store.current_path.is_file():
            return None
        return self.index_store.load_pointer()


@lru_cache(maxsize=1)
def default_prompt_snapshot_manager() -> PromptAssetSnapshotManager:
    backend_root = Path(__file__).resolve().parents[2]
    storage_root = Path(
        os.getenv("FILE_STORAGE_PATH")
        or os.getenv("STORAGE_ROOT")
        or backend_root / "storage"
    )
    index_root = Path(
        os.getenv("AI_ASSET_INDEX_ROOT") or storage_root / ".runtime" / "ai_assets"
    )
    return PromptAssetSnapshotManager(
        asset_root=backend_root / "prompt_assets",
        index_root=index_root,
    )


def _revision_suffix(revision: str) -> str:
    value = str(revision or "")
    if not value.startswith("sha256:") or len(value) != len("sha256:") + 64:
        raise AssetManifestError(f"资产 revision 非法：{revision!r}")
    return value.split(":", 1)[1]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AssetManifestError(f"资产索引文件不存在：{path}") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AssetManifestError(f"资产索引文件读取失败：{path}") from exc
    if not isinstance(document, dict):
        raise AssetManifestError(f"资产索引顶层必须是对象：{path}")
    return document


def _document_digest(document: dict[str, Any]) -> str:
    payload = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def _atomic_write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps(
            document,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
        temporary = None
        _fsync_directory(path.parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _fsync_directory(directory: Path) -> None:
    """Persist an atomic replace's directory entry where the OS supports it."""

    try:
        descriptor = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)
