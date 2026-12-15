"""Install trusted target-sink plugin packages into persistent storage."""
from __future__ import annotations

import importlib
import io
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any


MAX_TARGET_PLUGIN_BYTES = 50 * 1024 * 1024
MAX_TARGET_PLUGIN_EXTRACTED_BYTES = 200 * 1024 * 1024
MAX_TARGET_PLUGIN_FILES = 1_000

# 随公共模板一起下发的《插件开发培训手册》。正本在 docs/training/，
# 由 scripts/sync-plugin-template-manual.py 同步到各模板目录（两个服务各自
# 打镜像，构建上下文互不相交，手册必须随模板目录进镜像）。
MANUAL_FILE_NAME = "插件开发培训手册.md"

# 旧布局迁移每进程只做一次：`_migration_checked` 原来是**实例属性**，而每个接口都会
# `TargetPluginPackageService(external_root)` 新建实例 ⇒ 每次列插件都要重跑迁移
# （遍历 packages/*.zip 逐个开包）。这里按"已解析的 external_root"记进程级标记，
# 迁移本身仍是幂等的（2026-10-16）。
_MIGRATION_DONE_ROOTS: set[str] = set()


class TargetPluginPackageService:
    def __init__(self, external_root: str | Path) -> None:
        self.external_root = Path(external_root)
        self.package_root = self.external_root.parent / "packages"
        self.version_root = self.external_root.parent / "versions"
        self._migration_checked = False

    def ensure_dirs(self) -> None:
        self.external_root.mkdir(parents=True, exist_ok=True)
        self.package_root.mkdir(parents=True, exist_ok=True)
        self.version_root.mkdir(parents=True, exist_ok=True)
        if not self._migration_checked:
            migration_key = str(self.external_root.resolve())
            if migration_key not in _MIGRATION_DONE_ROOTS:
                self._migrate_legacy_packages()
                _MIGRATION_DONE_ROOTS.add(migration_key)
            self._migration_checked = True

    def install_package(
        self,
        filename: str,
        content: bytes,
        *,
        expected_target_type: str | None = None,
    ) -> dict[str, Any]:
        self.ensure_dirs()
        safe_filename = Path(filename or "target-plugin.zip").name
        if not safe_filename.lower().endswith(".zip"):
            raise ValueError("目标插件包必须是 .zip 文件")
        if not content or len(content) > MAX_TARGET_PLUGIN_BYTES:
            raise ValueError("目标插件包为空或超过 50 MiB")

        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                root, manifest = self._read_manifest(archive)
                target_type = self._validate_manifest(manifest)
                if expected_target_type and target_type != str(expected_target_type).strip().lower():
                    raise ValueError(
                        f"升级包目标类型不匹配：期望 {expected_target_type}，实际 {target_type}"
                    )
                version = self._validate_version(manifest.get("version"))
                package_name = self._package_name(target_type)
                self._validate_symbol_ownership(manifest, package_name)
                plugin_version_root = self.version_root / package_name
                version_dir = plugin_version_root / version
                if version_dir.exists():
                    raise ValueError(f"目标插件版本已存在：{target_type}@{version}")
                plugin_version_root.mkdir(parents=True, exist_ok=True)
                temp_dir = plugin_version_root / f".{version}.tmp"
                archive_dir = self.package_root / package_name
                archive_dir.mkdir(parents=True, exist_ok=True)
                archive_path = archive_dir / f"{version}.zip"
                archive_temp = archive_dir / f".{version}.zip.tmp"
                if temp_dir.exists():
                    shutil.rmtree(temp_dir)
                temp_dir.mkdir(parents=True)
                self._safe_extract(archive, root, temp_dir)
                if not (temp_dir / "__init__.py").exists():
                    raise ValueError("目标插件包缺少 __init__.py")
                metadata = {
                    "target_type": target_type,
                    "version": version,
                    "package_file": safe_filename,
                    "package_path": str(
                        archive_path.relative_to(self.external_root.parent)
                    ).replace("\\", "/"),
                }
                (temp_dir / ".install.json").write_text(
                    json.dumps(metadata, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                archive_temp.write_bytes(content)
                temp_dir.rename(version_dir)
                archive_temp.replace(archive_path)
        except Exception:
            pending_dir = locals().get("temp_dir")
            if isinstance(pending_dir, Path) and pending_dir.exists():
                shutil.rmtree(pending_dir)
            completed_dir = locals().get("version_dir")
            if isinstance(completed_dir, Path) and completed_dir.exists():
                shutil.rmtree(completed_dir)
            pending_archive = locals().get("archive_temp")
            if isinstance(pending_archive, Path):
                pending_archive.unlink(missing_ok=True)
            raise

        self._activate_version_files(target_type, version)
        self._purge_module(package_name)
        return {
            **manifest,
            "package_file": safe_filename,
            "install_path": str(self.external_root / package_name),
            "active_version": version,
        }

    def list_package_groups(self) -> list[dict[str, Any]]:
        self.ensure_dirs()
        groups: list[dict[str, Any]] = []
        for plugin_root in sorted(path for path in self.version_root.iterdir() if path.is_dir()):
            active_metadata = self._read_metadata(self.external_root / plugin_root.name)
            active_version = str(active_metadata.get("version") or "")
            versions = []
            display_name = plugin_root.name
            target_type = plugin_root.name
            for version_dir in sorted(
                (path for path in plugin_root.iterdir() if path.is_dir() and not path.name.startswith(".")),
                key=lambda path: self._version_sort_key(path.name),
                reverse=True,
            ):
                try:
                    manifest = json.loads((version_dir / "plugin.json").read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                metadata = self._read_metadata(version_dir)
                version = str(manifest.get("version") or metadata.get("version") or version_dir.name)
                target_type = str(manifest.get("target_type") or target_type).strip().lower()
                display_name = str(manifest.get("display_name") or manifest.get("target_label") or target_type)
                package_path = self._package_path(metadata)
                stat_path = package_path if package_path is not None and package_path.exists() else version_dir
                versions.append(
                    {
                        "version": version,
                        "file_name": str(metadata.get("package_file") or f"{target_type}-{version}.zip"),
                        "size": package_path.stat().st_size if package_path is not None and package_path.is_file() else 0,
                        "updated_at": stat_path.stat().st_mtime,
                        "is_active": version == active_version,
                        "downloadable": bool(package_path is not None and package_path.is_file()),
                        "version_path": str(version_dir),
                        "package_path": str(package_path) if package_path is not None else None,
                    }
                )
            if versions:
                groups.append(
                    {
                        "target_type": target_type,
                        "display_name": display_name,
                        "active_version": active_version or None,
                        "versions": versions,
                        "source": "external",
                    }
                )
        return groups

    def activate_version(self, target_type: str, version: str) -> None:
        self.ensure_dirs()
        self._find_version(target_type, version)
        self._activate_version_files(target_type, version)
        self._purge_module(self._package_name(target_type))

    def download_version(self, target_type: str, version: str) -> dict[str, Any]:
        record = self._find_version(target_type, version)
        package_path = Path(record["package_path"]) if record.get("package_path") else None
        if package_path is None or not package_path.is_file():
            raise ValueError(f"目标插件版本缺少原始上传包：{target_type}@{version}")
        return {
            "filename": record["file_name"],
            "content_type": "application/zip",
            "content": package_path.read_bytes(),
        }

    def delete_version(self, target_type: str, version: str) -> None:
        record = self._find_version(target_type, version)
        if record.get("is_active"):
            raise ValueError("当前运行版本不能单独删除，请先切换版本或整体删除")
        version_path = Path(record["version_path"])
        package_path = Path(record["package_path"]) if record.get("package_path") else None
        if version_path.exists():
            shutil.rmtree(version_path)
        if package_path is not None:
            package_path.unlink(missing_ok=True)

    def delete_plugin(self, target_type: str) -> None:
        group = next(
            (item for item in self.list_package_groups() if item["target_type"] == str(target_type).lower()),
            None,
        )
        if group is None:
            raise ValueError(f"未知外部目标插件：{target_type}")
        for version in group["versions"]:
            if version.get("package_path"):
                Path(version["package_path"]).unlink(missing_ok=True)
        package_name = self._package_name(target_type)
        for path in (
            self.version_root / package_name,
            self.external_root / package_name,
            self.package_root / package_name,
        ):
            if path.exists():
                shutil.rmtree(path)
        self._purge_module(package_name)

    def _find_version(self, target_type: str, version: str) -> dict[str, Any]:
        normalized_type = str(target_type or "").strip().lower()
        normalized_version = self._validate_version(version)
        for group in self.list_package_groups():
            if group["target_type"] != normalized_type:
                continue
            for record in group["versions"]:
                if record["version"] == normalized_version:
                    return record
        raise ValueError(f"未知目标插件版本：{target_type}@{version}")

    def _activate_version_files(self, target_type: str, version: str) -> None:
        package_name = self._package_name(target_type)
        source_dir = self.version_root / package_name / self._validate_version(version)
        if not source_dir.is_dir():
            raise ValueError(f"未知目标插件版本：{target_type}@{version}")
        target_dir = self.external_root / package_name
        temp_dir = self.external_root / f".{package_name}.activate"
        backup_dir = self.external_root / f".{package_name}.previous"
        for path in (temp_dir, backup_dir):
            if path.exists():
                shutil.rmtree(path)
        shutil.copytree(source_dir, temp_dir)
        if target_dir.exists():
            target_dir.rename(backup_dir)
        try:
            temp_dir.rename(target_dir)
        except Exception:
            if backup_dir.exists() and not target_dir.exists():
                backup_dir.rename(target_dir)
            raise
        if backup_dir.exists():
            shutil.rmtree(backup_dir)

    def _migrate_legacy_packages(self) -> None:
        for plugin_dir in sorted(
            path for path in self.external_root.iterdir()
            if path.is_dir() and not path.name.startswith(".")
        ):
            try:
                manifest = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
                target_type = self._validate_manifest(manifest)
                version = self._validate_version(manifest.get("version"))
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            version_dir = self.version_root / self._package_name(target_type) / version
            metadata = self._read_metadata(plugin_dir)
            metadata.update(
                {
                    "target_type": target_type,
                    "version": version,
                }
            )
            package_file = str(metadata.get("package_file") or "").strip()
            if not package_file:
                legacy_archive = self._find_legacy_archive(target_type, version)
                if legacy_archive is not None:
                    package_file = legacy_archive.name
                    metadata["package_file"] = package_file
                    metadata["package_path"] = str(
                        legacy_archive.relative_to(self.external_root.parent)
                    ).replace("\\", "/")
            if package_file and not metadata.get("package_path"):
                legacy_archive = self.package_root / Path(package_file).name
                if legacy_archive.is_file():
                    metadata["package_path"] = str(
                        legacy_archive.relative_to(self.external_root.parent)
                    ).replace("\\", "/")
            (plugin_dir / ".install.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if not version_dir.exists():
                version_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(plugin_dir, version_dir)

    def _find_legacy_archive(self, target_type: str, version: str) -> Path | None:
        for archive_path in self.package_root.glob("*.zip"):
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    _root, manifest = self._read_manifest(archive)
                if (
                    str(manifest.get("target_type") or "").strip().lower() == target_type
                    and str(manifest.get("version") or "").strip() == version
                ):
                    return archive_path
            except (OSError, ValueError, zipfile.BadZipFile):
                continue
        return None

    def _read_metadata(self, path: Path) -> dict[str, Any]:
        try:
            value = json.loads((path / ".install.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def _package_path(self, metadata: dict[str, Any]) -> Path | None:
        value = str(metadata.get("package_path") or "").strip()
        if value:
            candidate = (self.external_root.parent / value).resolve()
            if str(candidate).startswith(str(self.external_root.parent.resolve())):
                return candidate
        package_file = str(metadata.get("package_file") or "").strip()
        if package_file:
            candidate = self.package_root / Path(package_file).name
            if candidate.is_file():
                return candidate
        return None

    @staticmethod
    def _validate_version(value: Any) -> str:
        version = str(value or "").strip()
        if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._+\-]{0,127}", version):
            raise ValueError("目标插件 version 无效")
        return version

    @staticmethod
    def _version_sort_key(version: str) -> tuple:
        return tuple(
            (0, int(part)) if part.isdigit() else (1, part.lower())
            for part in re.split(r"([0-9]+)", str(version or ""))
            if part
        )

    @staticmethod
    def _purge_module(package_name: str) -> None:
        importlib.invalidate_caches()
        for module_name in list(sys.modules):
            if module_name == package_name or module_name.startswith(f"{package_name}."):
                sys.modules.pop(module_name, None)

    def build_public_template_archive(self) -> bytes:
        template_root = Path(__file__).resolve().parents[2] / "plugin_templates" / "target_sink_basic"
        required = ("plugin.json", "__init__.py", "driver.py", "sink.py", "README.md")
        missing = [name for name in required if not (template_root / name).is_file()]
        if missing:
            raise RuntimeError(f"目标插件公共模板不完整：{', '.join(missing)}")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in required:
                archive.write(template_root / name, f"custom_target/{name}")
            # 配套手册放在 ZIP 根目录：学员下载模板就能直接看到怎么写目标插件，
            # 又不会被误打进自己交付的插件包里（安装器只认 plugin.json 所在目录）。
            manual = template_root / MANUAL_FILE_NAME
            if manual.is_file():
                archive.write(manual, MANUAL_FILE_NAME)
        return output.getvalue()

    def _read_manifest(self, archive: zipfile.ZipFile) -> tuple[str, dict[str, Any]]:
        if len(archive.infolist()) > MAX_TARGET_PLUGIN_FILES:
            raise ValueError("目标插件包文件数量超过限制")
        if sum(max(0, info.file_size) for info in archive.infolist()) > MAX_TARGET_PLUGIN_EXTRACTED_BYTES:
            raise ValueError("目标插件解压后超过 200 MiB")
        candidates = [
            info.filename.rstrip("/")
            for info in archive.infolist()
            if info.filename.rstrip("/").endswith("plugin.json")
        ]
        if not candidates:
            raise ValueError("目标插件包缺少 plugin.json")
        manifest_path = sorted(candidates, key=lambda item: item.count("/"))[0]
        root = str(PurePosixPath(manifest_path).parent)
        root = "" if root == "." else root
        try:
            manifest = json.loads(archive.read(manifest_path).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("目标插件 plugin.json 无效") from exc
        if not isinstance(manifest, dict):
            raise ValueError("目标插件 plugin.json 必须是对象")
        return root, manifest

    def _validate_manifest(self, manifest: dict[str, Any]) -> str:
        if "target_sink" not in (manifest.get("extension_points") or []):
            raise ValueError("目标插件必须声明 target_sink 扩展点")
        target_type = str(manifest.get("target_type") or "").strip().lower()
        if not target_type:
            raise ValueError("目标插件必须声明 target_type")
        if not str(manifest.get("version") or "").strip():
            raise ValueError("目标插件必须声明 version")
        for key in ("factory", "connection_test"):
            if ":" not in str(manifest.get(key) or ""):
                raise ValueError(f"目标插件必须声明有效的 {key}")
        driver = manifest.get("driver") if isinstance(manifest.get("driver"), dict) else {}
        if not str(driver.get("module") or "").strip():
            raise ValueError("目标插件必须声明 driver.module")
        return target_type

    def _validate_symbol_ownership(self, manifest: dict[str, Any], package_name: str) -> None:
        for key in ("factory", "connection_test"):
            module_name = str(manifest[key]).split(":", 1)[0]
            if module_name != package_name and not module_name.startswith(f"{package_name}."):
                raise ValueError(f"{key} 必须位于插件包 {package_name} 内")

    def _safe_extract(self, archive: zipfile.ZipFile, root: str, destination: Path) -> None:
        prefix = f"{root}/" if root else ""
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if prefix and not name.startswith(prefix):
                continue
            relative = name[len(prefix):] if prefix else name
            if not relative:
                continue
            path = PurePosixPath(relative)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("目标插件包包含不安全路径")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError("目标插件包不允许符号链接")
            output = destination.joinpath(*path.parts)
            if info.is_dir():
                output.mkdir(parents=True, exist_ok=True)
                continue
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, output.open("wb") as target:
                shutil.copyfileobj(source, target)

    @staticmethod
    def _package_name(target_type: str) -> str:
        normalized = "".join(
            char if char.isalnum() or char == "_" else "_"
            for char in target_type.lower()
        ).strip("_")
        if not normalized or normalized[0].isdigit():
            raise ValueError("target_type 不能转换为有效的 Python 包名")
        return normalized


__all__ = ["TargetPluginPackageService"]
