"""Skill assets exported to DeepAgents-native skill sources."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from threading import RLock
import time
from typing import Any, Iterator, Mapping

import yaml

from services.ai_runtime.skill_packages import SkillPackage, SkillPackageResolver


_MATERIALIZED_SELECTION_CACHE: dict[tuple[Any, ...], Path] = {}
_PACKAGE_MATERIALIZATION_LOCK = RLock()
_DEFAULT_CACHE_MAX_ENTRIES = 256
_DEFAULT_CACHE_MAX_BYTES = 512 * 1024 * 1024
_DEFAULT_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
_CACHE_MARKER = ".materialized"
_PLATFORM_EXTENSION_DIR = ".data-gov"


@dataclass(frozen=True)
class _CacheEntry:
    path: Path
    last_used: float
    size_bytes: int


def clear_skill_asset_cache() -> None:
    with _PACKAGE_MATERIALIZATION_LOCK:
        _MATERIALIZED_SELECTION_CACHE.clear()


class SkillAssetResolver:
    """Resolve portable Skill packages into DeepAgents SkillSource paths.

    Platform skill keys may use underscores for historical reasons, while
    DeepAgents follows the Agent Skills convention where the directory name and
    frontmatter ``name`` match. Runtime mirrors expose the complete portable
    package and keep platform-only ``.data-gov`` metadata out of model view.
    """

    def __init__(
        self,
        *,
        resolver: SkillPackageResolver | None = None,
        runtime_root: Path | None = None,
    ) -> None:
        self.resolver = resolver or SkillPackageResolver()
        self.runtime_root = (
            Path(runtime_root) if runtime_root is not None else _default_runtime_root()
        )

    def resolve_sources(self, skill_keys: list[str] | None) -> list[tuple[str, str]]:
        self.materialize(skill_keys)
        if not [key for key in skill_keys or [] if key]:
            return []
        return [("/skills", "Platform")]

    def materialize(self, skill_keys: list[str] | None) -> Path | None:
        packages = self._resolve_unique_packages(skill_keys)
        if not packages:
            return None

        package_digests = {
            package.skill_key: _package_content_digest(package) for package in packages
        }
        cache_key = _materialized_cache_key(
            self.runtime_root,
            packages,
            package_digests,
        )
        with _PACKAGE_MATERIALIZATION_LOCK:
            cached_root = _MATERIALIZED_SELECTION_CACHE.get(cache_key)
            if cached_root is not None and (cached_root / _CACHE_MARKER).is_file():
                _touch(cached_root / _CACHE_MARKER)
                return cached_root

        source_root = (
            self.runtime_root
            / "platform"
            / _selection_id(
                packages,
                package_digests,
            )
        )
        marker = source_root / _CACHE_MARKER
        if marker.is_file():
            _touch(marker)
            with _PACKAGE_MATERIALIZATION_LOCK:
                _MATERIALIZED_SELECTION_CACHE[cache_key] = source_root
            return source_root

        lock_path = self.runtime_root / ".locks" / f"{source_root.name}.lock"
        with _PACKAGE_MATERIALIZATION_LOCK, _file_lock(lock_path):
            if marker.is_file():
                _touch(marker)
                _MATERIALIZED_SELECTION_CACHE[cache_key] = source_root
                return source_root
            temp_root = source_root.with_name(f".{source_root.name}.{os.getpid()}.tmp")
            _remove_tree(temp_root)
            temp_root.mkdir(parents=True, exist_ok=True)
            for package in packages:
                skill_name = _portable_skill_name(package)
                cached_package = self._materialize_package_cached(
                    package,
                    skill_name,
                    package_digests[package.skill_key],
                )
                _copy_tree(
                    cached_package,
                    temp_root / skill_name,
                    excluded_top_level={_CACHE_MARKER},
                )
            _write_cache_marker(temp_root)
            _remove_tree(source_root)
            temp_root.replace(source_root)
            _MATERIALIZED_SELECTION_CACHE[cache_key] = source_root

        self._cleanup_cache(
            protected_packages={
                self._package_cache_root(
                    _portable_skill_name(package),
                    package_digests[package.skill_key],
                )
                for package in packages
            },
            protected_selections={source_root},
        )
        return source_root

    def package_cache_entries(self, skill_key: str | None = None) -> int:
        """Return content-addressed package cache entries for diagnostics/tests."""

        package_root = self.runtime_root / "packages"
        if not package_root.exists():
            return 0
        if not skill_key:
            return sum(
                1
                for item in package_root.iterdir()
                if item.is_dir()
                and not item.name.startswith(".")
                and (item / _CACHE_MARKER).is_file()
            )
        prefix = _cache_package_prefix(skill_key)
        return sum(
            1
            for item in package_root.iterdir()
            if item.is_dir()
            and not item.name.startswith(".")
            and item.name.startswith(prefix)
            and (item / _CACHE_MARKER).is_file()
        )

    def _resolve_unique_packages(
        self, skill_keys: list[str] | None
    ) -> list[SkillPackage]:
        packages: list[SkillPackage] = []
        seen: set[str] = set()
        for key in (str(item) for item in skill_keys or [] if item):
            package = self.resolver.resolve(key)
            if package is None or package.skill_key in seen:
                continue
            seen.add(package.skill_key)
            packages.append(package)
        return packages

    def _materialize_package_cached(
        self,
        package: SkillPackage,
        skill_name: str,
        package_digest: str,
    ) -> Path:
        cache_root = self._package_cache_root(
            skill_name,
            package_digest,
        )
        marker = cache_root / _CACHE_MARKER
        lock_path = self.runtime_root / ".locks" / f"{cache_root.name}.lock"
        with _PACKAGE_MATERIALIZATION_LOCK, _file_lock(lock_path):
            if marker.is_file():
                _touch(marker)
                return cache_root
            temp_root = cache_root.with_name(f".{cache_root.name}.{os.getpid()}.tmp")
            _remove_tree(temp_root)
            temp_root.mkdir(parents=True, exist_ok=True)
            self._write_portable_skill(package, temp_root, skill_name)
            _write_cache_marker(temp_root)
            _remove_tree(cache_root)
            temp_root.replace(cache_root)
        return cache_root

    def _package_cache_root(
        self,
        skill_name: str,
        package_digest: str,
    ) -> Path:
        digest = package_digest.split(":", 1)[-1][:64]
        return self.runtime_root / "packages" / f"{skill_name}-{digest}"

    def _write_portable_skill(
        self, package: SkillPackage, target_dir: Path, skill_name: str
    ) -> None:
        source_path = Path(package.path) if package.path else None
        text = (
            source_path.read_text(encoding="utf-8-sig")
            if source_path is not None and source_path.is_file()
            else package.body_excerpt
        )
        meta, body = _split_frontmatter(text)
        meta["name"] = skill_name
        meta["description"] = str(
            meta.get("description") or package.description or skill_name
        )
        metadata = dict(meta.get("metadata") or {})
        metadata.pop("data-gov/manifest", None)
        metadata.pop("platform_skill_key", None)
        metadata.pop("platform_source_path", None)
        metadata["data-gov/skill-key"] = package.skill_key
        meta["metadata"] = metadata

        target_dir.mkdir(parents=True, exist_ok=True)
        rendered = (
            "---\n"
            f"{yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()}\n"
            "---\n\n"
            f"{body.strip()}\n"
        )
        _write_text_if_changed(target_dir / "SKILL.md", rendered)
        if source_path is not None:
            self._mirror_package_sidecars(source_path.parent, target_dir)

    @staticmethod
    def _mirror_package_sidecars(source_dir: Path, target_dir: Path) -> None:
        if not source_dir.exists():
            return
        for item in sorted(source_dir.iterdir(), key=lambda path: path.name):
            if item.name in {"SKILL.md", _PLATFORM_EXTENSION_DIR}:
                continue
            if item.is_symlink():
                raise ValueError(f"Skill 包不允许符号链接：{item}")
            destination = target_dir / item.name
            if item.is_dir():
                _copy_tree(item, destination)
            elif item.is_file():
                _copy_file(item, destination)

    def _cleanup_cache(
        self,
        *,
        protected_packages: set[Path],
        protected_selections: set[Path],
    ) -> None:
        max_entries = _cache_limit(
            "AI_RUNTIME_SKILL_CACHE_MAX_ENTRIES",
            _DEFAULT_CACHE_MAX_ENTRIES,
        )
        max_bytes = _cache_limit(
            "AI_RUNTIME_SKILL_CACHE_MAX_BYTES",
            _DEFAULT_CACHE_MAX_BYTES,
        )
        ttl_seconds = _cache_limit(
            "AI_RUNTIME_SKILL_CACHE_TTL_SECONDS",
            _DEFAULT_CACHE_TTL_SECONDS,
        )
        lock_path = self.runtime_root / ".locks" / "cache-cleanup.lock"
        with _PACKAGE_MATERIALIZATION_LOCK, _file_lock(lock_path):
            _cleanup_cache_root(
                self.runtime_root / "packages",
                protected=protected_packages,
                max_entries=max_entries,
                max_bytes=max_bytes,
                ttl_seconds=ttl_seconds,
            )
            _cleanup_cache_root(
                self.runtime_root / "platform",
                protected=protected_selections,
                max_entries=max_entries,
                max_bytes=max_bytes,
                ttl_seconds=ttl_seconds,
            )
            stale_keys = [
                key
                for key, path in _MATERIALIZED_SELECTION_CACHE.items()
                if not (path / _CACHE_MARKER).is_file()
            ]
            for key in stale_keys:
                _MATERIALIZED_SELECTION_CACHE.pop(key, None)


def _selection_id(
    packages: list[SkillPackage],
    package_digests: Mapping[str, str],
) -> str:
    digest = hashlib.sha256()
    digest.update(b"data-gov-skill-selection/v2\0")
    for package in sorted(packages, key=lambda item: item.skill_key):
        digest.update(package.skill_key.encode("utf-8"))
        digest.update(b"\0")
        digest.update(package_digests[package.skill_key].encode("ascii"))
        digest.update(b"\0")
    return f"sel_{digest.hexdigest()[:24]}"


def _materialized_cache_key(
    runtime_root: Path,
    packages: list[SkillPackage],
    package_digests: Mapping[str, str],
) -> tuple[Any, ...]:
    package_keys = tuple(
        (package.skill_key, package_digests[package.skill_key])
        for package in sorted(packages, key=lambda item: item.skill_key)
    )
    return (str(runtime_root.resolve()), package_keys)


def _package_content_digest(package: SkillPackage) -> str:
    digest = hashlib.sha256()
    digest.update(b"data-gov-runtime-skill-package/v2\0")
    for value in (
        package.skill_key,
        package.standard_name,
        package.name,
        package.description,
        package.revision,
    ):
        digest.update(str(value or "").encode("utf-8"))
        digest.update(b"\0")

    source_path = Path(package.path) if package.path else None
    if source_path is not None and source_path.is_file():
        source_dir = source_path.parent
        for file_path in _iter_skill_source_files(source_dir):
            relative_path = file_path.relative_to(source_dir).as_posix()
            digest.update(relative_path.encode("utf-8"))
            digest.update(b"\0")
            digest.update(file_path.read_bytes())
            digest.update(b"\0")
    else:
        digest.update(b"SKILL.md\0")
        digest.update(package.body_excerpt.encode("utf-8"))
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def _iter_skill_source_files(source_dir: Path) -> list[Path]:
    if not source_dir.exists():
        return []
    files: list[Path] = []
    pending = [source_dir]
    while pending:
        directory = pending.pop()
        for item in sorted(
            directory.iterdir(), key=lambda path: path.name, reverse=True
        ):
            if directory == source_dir and item.name == _PLATFORM_EXTENSION_DIR:
                continue
            if item.is_symlink():
                raise ValueError(f"Skill 包不允许符号链接：{item}")
            if item.is_dir():
                pending.append(item)
            elif item.is_file():
                files.append(item)
    return sorted(files, key=lambda path: path.relative_to(source_dir).as_posix())


def _default_runtime_root() -> Path:
    configured_root = os.getenv("AI_RUNTIME_ROOT")
    if configured_root:
        return Path(configured_root) / "deepagents_skills"
    return Path(tempfile.gettempdir()) / "data-gov-ai-runtime" / "deepagents_skills"


def _portable_skill_name(package: SkillPackage) -> str:
    raw = (
        str(package.standard_name or package.name or package.skill_key)
        .strip()
        .lower()
        .replace("_", "-")
    )
    raw = re.sub(r"[^a-z0-9\u4e00-\u9fff-]+", "-", raw)
    raw = re.sub(r"-{2,}", "-", raw).strip("-")
    return raw or package.skill_key.replace("_", "-")


def _cache_package_prefix(skill_key: str) -> str:
    normalized = str(skill_key or "").strip().lower().replace("_", "-")
    normalized = re.sub(r"[^a-z0-9-]+", "-", normalized).strip("-")
    return f"{normalized}-"


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return {}, normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return {}, normalized
    try:
        meta = yaml.safe_load(parts[1].strip()) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), parts[2]


def _copy_tree(
    source: Path,
    target: Path,
    *,
    excluded_top_level: set[str] | None = None,
) -> None:
    if source.is_symlink():
        raise ValueError(f"Skill 包不允许符号链接：{source}")
    target.mkdir(parents=True, exist_ok=True)
    excluded = excluded_top_level or set()
    for item in sorted(source.iterdir(), key=lambda path: path.name):
        if item.name in excluded:
            continue
        if item.is_symlink():
            raise ValueError(f"Skill 包不允许符号链接：{item}")
        destination = target / item.name
        if item.is_dir():
            _copy_tree(item, destination)
        elif item.is_file():
            _copy_file(item, destination)


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target, follow_symlinks=False)


def _write_text_if_changed(path: Path, content: str) -> None:
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    if existing == content:
        return
    path.write_text(content, encoding="utf-8", newline="\n")


def _write_cache_marker(root: Path) -> None:
    marker = root / _CACHE_MARKER
    content = json.dumps(
        {
            "schema_version": 1,
            "size_bytes": _tree_size(root),
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    _write_text_if_changed(marker, content + "\n")


def _touch(path: Path) -> None:
    path.touch(exist_ok=True)


def _cache_limit(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= 0 else default


def _cleanup_cache_root(
    root: Path,
    *,
    protected: set[Path],
    max_entries: int,
    max_bytes: int,
    ttl_seconds: int,
) -> None:
    if not root.exists():
        return
    _remove_crash_temp_dirs(root)
    protected_paths = {path.resolve() for path in protected}
    entries = _cache_entries(root)
    now = time.time()

    for entry in entries:
        if entry.path.resolve() in protected_paths:
            continue
        if now - entry.last_used <= ttl_seconds:
            continue
        _try_remove_tree(entry.path)

    entries = [entry for entry in _cache_entries(root) if entry.path.exists()]
    total_bytes = sum(entry.size_bytes for entry in entries)
    for entry in sorted(entries, key=lambda item: (item.last_used, item.path.name)):
        if len(entries) <= max_entries and total_bytes <= max_bytes:
            break
        if entry.path.resolve() in protected_paths:
            continue
        if not _try_remove_tree(entry.path):
            continue
        entries.remove(entry)
        total_bytes -= entry.size_bytes


def _cache_entries(root: Path) -> list[_CacheEntry]:
    entries: list[_CacheEntry] = []
    for path in root.iterdir():
        marker = path / _CACHE_MARKER
        if path.name.startswith(".") or not path.is_dir() or not marker.is_file():
            continue
        try:
            last_used = marker.stat().st_mtime
        except OSError:
            continue
        entries.append(
            _CacheEntry(
                path=path,
                last_used=last_used,
                size_bytes=_cache_entry_size(path, marker),
            )
        )
    return entries


def _cache_entry_size(path: Path, marker: Path) -> int:
    try:
        metadata = json.loads(marker.read_text(encoding="utf-8"))
        size_bytes = int(metadata.get("size_bytes"))
        if size_bytes >= 0:
            return size_bytes
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        # Pre-v2 caches used a plain ``ok`` marker. Re-scanning every legacy
        # selection recursively during each request makes graph construction
        # scale with historical cache volume. Treat the unknown size as zero;
        # TTL and entry-count eviction remain authoritative until the entry is
        # naturally replaced by the metadata-bearing marker format.
        return 0
    return 0


def _tree_size(root: Path) -> int:
    size = 0
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            size += path.stat().st_size
        except OSError:
            continue
    return size


def _remove_crash_temp_dirs(root: Path) -> None:
    for path in root.iterdir():
        if not path.name.startswith(".") or not path.name.endswith(".tmp"):
            continue
        owner_match = re.search(r"\.(\d+)\.tmp$", path.name)
        if owner_match and _process_is_running(int(owner_match.group(1))):
            continue
        _try_remove_tree(path)


def _process_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.windll.kernel32
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        get_exit_code.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        handle = open_process(
            process_query_limited_information,
            False,
            pid,
        )
        if not handle:
            return kernel32.GetLastError() == 5
        try:
            exit_code = wintypes.DWORD()
            if not get_exit_code(handle, ctypes.byref(exit_code)):
                return True
            return exit_code.value == still_active
        finally:
            close_handle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _try_remove_tree(path: Path) -> bool:
    try:
        _remove_tree(path)
    except OSError:
        return False
    return True


def _remove_tree(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
        return
    if path.exists():
        shutil.rmtree(path)


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            return

        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
