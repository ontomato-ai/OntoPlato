"""Install and inspect plugin packages."""
from __future__ import annotations

import importlib
import io
import json
import re
import shutil
import sys
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

from app.config import settings
from app.log_config import get_logger

from .base import PluginManifest, load_plugin_manifest
from .manager import DEFAULT_PLUGIN_MODULES, PLUGIN_MODULE_ALIASES

logger = get_logger(__name__)

# 随公共模板一起下发的《插件开发培训手册》。正本在 docs/training/，
# 由 scripts/sync-plugin-template-manual.py 同步到各模板目录（两个服务各自
# 打镜像，构建上下文互不相交，手册必须随模板目录进镜像）。
MANUAL_FILE_NAME = "插件开发培训手册.md"


class PluginPackageService:
    def __init__(self) -> None:
        self.storage_dir = Path(settings.PLUGIN_STORAGE_DIR)
        self.package_dir = self.storage_dir / "packages"
        self.version_dir = self.storage_dir / "versions"
        self.external_dir = self.storage_dir / "external"
        self.state_path = self.storage_dir / "state.json"
        self._migration_checked = False

    def ensure_dirs(self) -> None:
        self.package_dir.mkdir(parents=True, exist_ok=True)
        self.version_dir.mkdir(parents=True, exist_ok=True)
        self.external_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_external_package_path()
        if not self._migration_checked:
            self._migrate_legacy_packages()
            self._migration_checked = True

    def _ensure_external_package_path(self) -> None:
        backend_plugins_dir = Path(__file__).resolve().parent
        external_package_dir = backend_plugins_dir / "external"
        external_package_dir.mkdir(parents=True, exist_ok=True)
        init_file = external_package_dir / "__init__.py"
        if not init_file.exists():
            init_file.write_text('"""Externally installed plugin packages."""\n', encoding="utf-8")
        if str(self.external_dir) not in sys.path:
            sys.path.insert(0, str(self.external_dir))
        try:
            import plugins.external as external_package

            external_path = str(self.external_dir.resolve())
            if external_path not in external_package.__path__:
                external_package.__path__.append(external_path)
        except Exception as exc:
            logger.warning("Failed to extend external plugin package path: %s", exc)

    def list_packages(self) -> List[Dict[str, Any]]:
        packages = []
        for group in self.list_package_groups():
            for version in group["versions"]:
                packages.append(
                    {
                        **version,
                        "plugin_name": group["plugin_name"],
                        "display_name": group["display_name"],
                        "installed_modules": [group["module"]] if version["is_active"] else [],
                    }
                )
        return packages

    def list_package_groups(self) -> List[Dict[str, Any]]:
        self.ensure_dirs()
        state = self._read_state_file()
        groups: Dict[str, Dict[str, Any]] = {}
        for record in self._version_records(state):
            plugin_name = record["plugin_name"]
            group = groups.setdefault(
                plugin_name,
                {
                    "plugin_name": plugin_name,
                    "display_name": record["display_name"],
                    "module": record["module"],
                    "active_version": state.get(plugin_name, {}).get("active_version"),
                    "state_enabled": bool(state.get(plugin_name, {}).get("enabled", True)),
                    "versions": [],
                },
            )
            group["versions"].append(record)
        for group in groups.values():
            group["versions"].sort(key=lambda item: self._version_sort_key(item["version"]), reverse=True)
            if not group["active_version"]:
                active = next((item for item in group["versions"] if item["is_active"]), None)
                group["active_version"] = active["version"] if active else None
        return sorted(groups.values(), key=lambda item: str(item["display_name"] or item["plugin_name"]).lower())

    def build_public_template_archive(self) -> bytes:
        """Build the reviewed, inert plugin template as a downloadable ZIP."""
        template_root = Path(__file__).resolve().parents[1] / "plugin_templates" / "backend_plugin_basic"
        required = ("plugin.json", "__init__.py", "routes.py", "connector.py", "README.md")
        missing = [name for name in required if not (template_root / name).is_file()]
        if missing:
            raise RuntimeError(f"公共插件模板不完整：{', '.join(missing)}")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in required:
                archive.write(template_root / name, f"custom_plugin_template/{name}")
            # 配套手册放在 ZIP 根目录：学员下载模板就能直接看到怎么写插件，
            # 又不会被误打进自己交付的插件包里（安装器只认 plugin.json 所在目录）。
            manual = template_root / MANUAL_FILE_NAME
            if manual.is_file():
                archive.write(manual, MANUAL_FILE_NAME)
        return output.getvalue()

    def build_manual_document(self) -> bytes:
        """返回《插件开发培训手册》原文，供界面单独下发。

        手册正本在 ``docs/training/``，随模板目录进镜像的那份由
        ``scripts/sync-plugin-template-manual.py`` 同步，内容逐字节一致。
        """
        template_root = Path(__file__).resolve().parents[1] / "plugin_templates" / "backend_plugin_basic"
        manual = template_root / MANUAL_FILE_NAME
        if not manual.is_file():
            raise RuntimeError("插件开发培训手册缺失，请重新构建镜像")
        return manual.read_bytes()

    def available_plugins(self) -> List[Dict[str, Any]]:
        self.ensure_dirs()
        state = self.load_state()
        configured_modules = set(self.configured_modules())
        plugins = []

        for module_name in DEFAULT_PLUGIN_MODULES:
            manifest = load_plugin_manifest(module_name)
            plugins.append(
                self._plugin_payload(
                    manifest=manifest,
                    module_name=module_name,
                    source="builtin",
                    configured=module_name in configured_modules,
                    state=state,
                )
            )

        installed_items = self._installed_plugin_modules()
        for item in installed_items:
            manifest = load_plugin_manifest(item["module"])
            payload = self._plugin_payload(
                manifest=manifest,
                module_name=item["module"],
                source="external",
                configured=item["module"] in configured_modules,
                state=state,
            )
            payload["package_file"] = item.get("package_file")
            payload["install_path"] = item.get("path")
            plugins.append(payload)

        # 版本库里还留着、但运行目录已经没有的外部插件：它们**没有真正安装**
        # （模块不可导入、不会加载），但仍占着版本库和启停状态，必须让人看得见、
        # 删得掉，否则就变成了删不掉的僵尸数据。
        installed_names = {plugin["name"] for plugin in plugins}
        for payload in self._version_library_only_plugins(installed_names, state):
            plugins.append(payload)

        return plugins

    def _version_library_only_plugins(
        self,
        installed_names: set[str],
        state: Dict[str, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """列出"版本库里有、运行目录里没有"的外部插件（未安装的残留）。"""

        leftovers: List[Dict[str, Any]] = []
        for group in self.list_package_groups():
            plugin_name = str(group.get("plugin_name") or "")
            if not plugin_name or plugin_name in installed_names:
                continue
            version = str(group.get("active_version") or "")
            if not version:
                versions = group.get("versions") or []
                version = str(versions[0]["version"]) if versions else ""
            if not version:
                continue
            package_key = self._external_package_name(plugin_name)
            manifest_path = self.version_dir / package_key / version / "plugin.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = PluginManifest.from_dict(
                    json.loads(manifest_path.read_text(encoding="utf-8"))
                )
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            payload = self._plugin_payload(
                manifest=manifest,
                module_name=str(group.get("module") or f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.{package_key}"),
                source="external",
                configured=False,
                state=state,
            )
            payload["loaded"] = False
            payload["enabled"] = False
            payload["installed"] = False
            payload["version_path"] = str(self.version_dir / package_key / version)
            leftovers.append(payload)
        return leftovers

    def configured_modules(self) -> List[str]:
        raw = (settings.ENABLED_PLUGINS or "").strip()
        external_modules = [item["module"] for item in self._installed_plugin_modules()]
        state = self.load_state()
        if not raw:
            modules = []
        elif raw.lower() in {"*", "all"}:
            modules = list(DEFAULT_PLUGIN_MODULES)
        else:
            modules = []
            for item in raw.split(","):
                plugin_id = item.strip()
                if not plugin_id:
                    continue
                modules.append(PLUGIN_MODULE_ALIASES.get(plugin_id, plugin_id))

        for plugin_name, module_name in PLUGIN_MODULE_ALIASES.items():
            if state.get(plugin_name, {}).get("enabled") is True and module_name not in modules:
                modules.append(module_name)
        for module_name in external_modules:
            if module_name not in modules:
                modules.append(module_name)
        return modules

    def load_state(self) -> Dict[str, Dict[str, Any]]:
        self.ensure_dirs()
        return self._read_state_file()

    def _read_state_file(self) -> Dict[str, Dict[str, Any]]:
        if not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            logger.warning("Plugin state file is invalid: %s", self.state_path)
            return {}
        return data if isinstance(data, dict) else {}

    def save_state(self, state: Dict[str, Dict[str, Any]]) -> None:
        self.ensure_dirs()
        self._write_state_file(state)

    def _write_state_file(self, state: Dict[str, Dict[str, Any]]) -> None:
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def set_enabled(self, plugin_name: str, enabled: bool) -> Dict[str, Any]:
        state = self.load_state()
        state.setdefault(plugin_name, {})["enabled"] = bool(enabled)
        self.save_state(state)
        plugin = next((item for item in self.available_plugins() if item["name"] == plugin_name), None)
        if plugin is None:
            raise ValueError(f"未知插件：{plugin_name}")
        return plugin

    def install_package(
        self,
        filename: str,
        content: bytes,
        *,
        expected_plugin_name: str | None = None,
    ) -> Dict[str, Any]:
        self.ensure_dirs()
        safe_name = Path(filename).name
        if not safe_name.lower().endswith(".zip"):
            raise ValueError("插件包必须是 .zip 文件")
        if not content:
            raise ValueError("插件包不能为空")

        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            root = self._find_plugin_root(archive)
            manifest_path = f"{root}/plugin.json" if root else "plugin.json"
            try:
                manifest_data = json.loads(archive.read(manifest_path).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("插件包 plugin.json 无效") from exc
            manifest = PluginManifest.from_dict(manifest_data)
            if manifest.plugin_type == "target_sink" or "target_sink" in manifest.extension_points:
                # 目标包属于独立data-sync进程，不能进入主服务模块发现目录。
                # 否则无Plugin入口的包会在下一次启动时使整个主服务导入失败。
                raise ValueError("这是数据同步目标插件，请使用数据同步目标插件上传入口，不能作为主服务插件安装")
            if expected_plugin_name and manifest.name != expected_plugin_name:
                raise ValueError(
                    f"升级包插件名称不匹配：期望 {expected_plugin_name}，实际 {manifest.name}"
                )
            version = self._validate_version(manifest.version)
            target_name = self._external_package_name(manifest.name)
            module_name = f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.{target_name}"
            plugin_version_root = self.version_dir / target_name
            version_path = plugin_version_root / version
            if version_path.exists():
                raise ValueError(f"插件版本已存在：{manifest.name}@{version}，请提升版本号后重新上传")
            plugin_version_root.mkdir(parents=True, exist_ok=True)
            temp_dir = plugin_version_root / f".{version}.tmp"
            archive_dir = self.package_dir / target_name
            archive_dir.mkdir(parents=True, exist_ok=True)
            package_path = archive_dir / f"{version}.zip"
            package_temp = archive_dir / f".{version}.zip.tmp"
            if temp_dir.exists():
                shutil.rmtree(temp_dir)
            temp_dir.mkdir(parents=True)
            try:
                self._safe_extract_plugin_root(archive, root, temp_dir)
                if not (temp_dir / "plugin.json").is_file() or not (temp_dir / "__init__.py").is_file():
                    raise ValueError("插件包缺少 plugin.json 或 __init__.py")
                metadata = {
                    "plugin_name": manifest.name,
                    "version": version,
                    "package_file": safe_name,
                    "package_path": str(package_path.relative_to(self.storage_dir)).replace("\\", "/"),
                    "module": module_name,
                }
                (temp_dir / ".install.json").write_text(
                    json.dumps(metadata, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                package_temp.write_bytes(content)
                temp_dir.rename(version_path)
                package_temp.replace(package_path)
            except Exception:
                if temp_dir.exists():
                    shutil.rmtree(temp_dir)
                if version_path.exists():
                    shutil.rmtree(version_path)
                package_temp.unlink(missing_ok=True)
                raise

        self._activate_version_files(manifest.name, version)
        state = self._read_state_file()
        state.setdefault(manifest.name, {})["active_version"] = version
        self._write_state_file(state)
        module_name = f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.{target_name}"
        self._purge_module(module_name)
        payload = self.describe_module(module_name)
        payload["active_version"] = version
        payload["versions"] = [item["version"] for item in self._version_records(state) if item["plugin_name"] == manifest.name]
        return payload

    def activate_version(self, plugin_name: str, version: str) -> Dict[str, Any]:
        self.ensure_dirs()
        record = self._find_version_record(plugin_name, version)
        self._activate_version_files(plugin_name, version)
        state = self._read_state_file()
        state.setdefault(plugin_name, {})["active_version"] = record["version"]
        self._write_state_file(state)
        self._purge_module(record["module"])
        payload = self.describe_module(record["module"])
        payload["active_version"] = record["version"]
        return payload

    def download_version(self, plugin_name: str, version: str) -> Dict[str, Any]:
        record = self._find_version_record(plugin_name, version)
        package_path = self._package_path_for_record(record)
        if package_path is None or not package_path.is_file():
            raise ValueError(f"插件版本缺少原始上传包：{plugin_name}@{version}")
        return {
            "filename": record["file_name"],
            "content_type": "application/zip",
            "content": package_path.read_bytes(),
        }

    def delete_version(self, plugin_name: str, version: str) -> None:
        self.ensure_dirs()
        record = self._find_version_record(plugin_name, version)
        state = self._read_state_file()
        if str(state.get(plugin_name, {}).get("active_version") or "") == record["version"]:
            raise ValueError("当前运行版本不能单独删除，请先切换版本或删除整个插件")
        version_path = Path(record["version_path"])
        package_path = self._package_path_for_record(record)
        if version_path.exists():
            shutil.rmtree(version_path)
        if package_path is not None:
            package_path.unlink(missing_ok=True)
        plugin_root = version_path.parent
        if plugin_root.exists() and not any(plugin_root.iterdir()):
            plugin_root.rmdir()

    def rollback_install(
        self,
        plugin_name: str,
        version: str,
        previous_state: Dict[str, Any] | None = None,
    ) -> None:
        """回滚一次失败的安装：删掉刚装的版本，并把运行目录和启停状态装回原样。

        安装流程是「先把文件铺到 ``external/``，再让插件管理器加载」。加载失败时
        （比如包里没有暴露 ``Plugin`` 类），文件已经留在磁盘上 —— **下一次后端重启
        才炸**，而炸的是整个后端（连接器管理器在模块 import 期就会加载插件）。
        所以加载失败必须在这里把安装撤掉，让问题停在上传那一刻。
        """
        package_key = self._external_package_name(plugin_name)
        version_path = self.version_dir / package_key / version
        if version_path.exists():
            shutil.rmtree(version_path, ignore_errors=True)
        package_path = self.package_dir / package_key / f"{version}.zip"
        if package_path.exists():
            package_path.unlink(missing_ok=True)
        # 版本目录/包目录空了就连父目录一起收掉，别留下空壳（界面上会看成"还有个包"）。
        self._remove_empty_dir(self.version_dir / package_key)
        self._remove_empty_dir(self.package_dir / package_key)

        # 运行目录已经被新版本覆盖了，要装回之前的版本（没有就清空）。
        previous_version = str((previous_state or {}).get("active_version") or "")
        external_dir = self.external_dir / package_key
        previous_manifest = self.version_dir / package_key / previous_version / "plugin.json"
        if previous_version and previous_manifest.is_file():
            self._activate_version_files(plugin_name, previous_version)
        elif external_dir.exists():
            shutil.rmtree(external_dir, ignore_errors=True)

        state = self._read_state_file()
        if previous_state:
            state[plugin_name] = dict(previous_state)
        else:
            state.pop(plugin_name, None)
        self._write_state_file(state)
        self._purge_module(f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.{package_key}")

    @staticmethod
    def _remove_empty_dir(path: Path) -> None:
        try:
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
        except OSError:
            pass

    def delete_plugin(self, plugin_name: str) -> None:
        self.ensure_dirs()
        groups = {item["plugin_name"]: item for item in self.list_package_groups()}
        group = groups.get(plugin_name)
        if group is None:
            raise ValueError(f"未知外部插件：{plugin_name}")
        for version in list(group["versions"]):
            package_path = self._package_path_for_record(version)
            if package_path is not None:
                package_path.unlink(missing_ok=True)
        package_key = self._external_package_name(plugin_name)
        for path in (self.version_dir / package_key, self.external_dir / package_key):
            if path.exists():
                shutil.rmtree(path)
        package_root = self.package_dir / package_key
        if package_root.exists():
            shutil.rmtree(package_root)
        state = self._read_state_file()
        state.pop(plugin_name, None)
        self._write_state_file(state)
        self._purge_module(group["module"])

    def _activate_version_files(self, plugin_name: str, version: str) -> None:
        package_key = self._external_package_name(plugin_name)
        source_dir = self.version_dir / package_key / self._validate_version(version)
        if not source_dir.is_dir():
            raise ValueError(f"未知插件版本：{plugin_name}@{version}")
        target_dir = self.external_dir / package_key
        temp_dir = self.external_dir / f".{package_key}.activate"
        backup_dir = self.external_dir / f".{package_key}.previous"
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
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

    @staticmethod
    def _purge_module(module_name: str) -> None:
        importlib.invalidate_caches()
        for loaded_name in list(sys.modules):
            if loaded_name == module_name or loaded_name.startswith(f"{module_name}."):
                sys.modules.pop(loaded_name, None)

    @staticmethod
    def _validate_version(version: str | None) -> str:
        normalized = str(version or "").strip()
        if not normalized:
            raise ValueError("插件必须声明 version")
        if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._+\-]{0,127}", normalized):
            raise ValueError("插件 version 只能包含字母、数字、点、下划线、加号和连字符")
        return normalized

    @staticmethod
    def _version_sort_key(version: str) -> tuple:
        return tuple(
            (0, int(part)) if part.isdigit() else (1, part.lower())
            for part in re.split(r"([0-9]+)", str(version or ""))
            if part != ""
        )

    def describe_module(self, module_name: str) -> Dict[str, Any]:
        manifest = load_plugin_manifest(module_name)
        state = self.load_state()
        return self._plugin_payload(
            manifest=manifest,
            module_name=module_name,
            source="external" if module_name.startswith(f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.") else "builtin",
            configured=module_name in self.configured_modules(),
            state=state,
        )

    def _version_records(
        self,
        state: Dict[str, Dict[str, Any]] | None = None,
    ) -> List[Dict[str, Any]]:
        self.version_dir.mkdir(parents=True, exist_ok=True)
        state = state if state is not None else self._read_state_file()
        records: List[Dict[str, Any]] = []
        for plugin_root in sorted(path for path in self.version_dir.iterdir() if path.is_dir()):
            for version_path in sorted(path for path in plugin_root.iterdir() if path.is_dir() and not path.name.startswith(".")):
                manifest_path = version_path / "plugin.json"
                if not manifest_path.is_file():
                    continue
                try:
                    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                    manifest = PluginManifest.from_dict(manifest_data)
                except (OSError, json.JSONDecodeError, ValueError):
                    continue
                metadata = self._read_install_metadata(version_path)
                version = str(manifest.version or metadata.get("version") or version_path.name)
                module_name = str(
                    metadata.get("module")
                    or f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.{plugin_root.name}"
                )
                package_path = self._package_path_from_metadata(metadata)
                active_version = str(state.get(manifest.name, {}).get("active_version") or "")
                is_active = active_version == version
                if not active_version:
                    active_metadata = self._read_install_metadata(self.external_dir / plugin_root.name)
                    is_active = str(active_metadata.get("version") or "") == version
                stat_path = package_path if package_path is not None and package_path.exists() else manifest_path
                records.append(
                    {
                        "plugin_name": manifest.name,
                        "display_name": manifest.display_name or manifest.name,
                        "version": version,
                        "module": module_name,
                        "file_name": str(metadata.get("package_file") or f"{plugin_root.name}-{version}.zip"),
                        "size": package_path.stat().st_size if package_path is not None and package_path.is_file() else 0,
                        "updated_at": stat_path.stat().st_mtime,
                        "is_active": is_active,
                        "downloadable": bool(package_path is not None and package_path.is_file()),
                        "version_path": str(version_path),
                        "package_path": str(package_path) if package_path is not None else None,
                    }
                )
        return records

    def _find_version_record(self, plugin_name: str, version: str) -> Dict[str, Any]:
        normalized_version = self._validate_version(version)
        record = next(
            (
                item
                for item in self._version_records()
                if item["plugin_name"] == plugin_name and item["version"] == normalized_version
            ),
            None,
        )
        if record is None:
            raise ValueError(f"未知插件版本：{plugin_name}@{normalized_version}")
        return record

    def _package_path_from_metadata(self, metadata: Dict[str, Any]) -> Path | None:
        package_path = str(metadata.get("package_path") or "").strip()
        if package_path:
            candidate = (self.storage_dir / package_path).resolve()
            if str(candidate).startswith(str(self.storage_dir.resolve())):
                return candidate
        package_file = str(metadata.get("package_file") or "").strip()
        if package_file:
            candidate = self.package_dir / Path(package_file).name
            if candidate.is_file():
                return candidate
        return None

    def _package_path_for_record(self, record: Dict[str, Any]) -> Path | None:
        value = str(record.get("package_path") or "").strip()
        return Path(value) if value else None

    def _migrate_legacy_packages(self) -> None:
        """旧平铺包首次访问自动登记为版本记录（复制，不移动原目录与原 ZIP）。"""

        state = self._read_state_file()
        changed = False
        for plugin_dir in sorted(
            path for path in self.external_dir.iterdir()
            if path.is_dir() and not path.name.startswith(".")
        ):
            manifest_path = plugin_dir / "plugin.json"
            init_path = plugin_dir / "__init__.py"
            if not manifest_path.is_file() or not init_path.is_file():
                continue
            try:
                manifest = PluginManifest.from_dict(
                    json.loads(manifest_path.read_text(encoding="utf-8"))
                )
                version = self._validate_version(manifest.version)
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            package_key = self._external_package_name(manifest.name)
            version_path = self.version_dir / package_key / version
            metadata = self._read_install_metadata(plugin_dir)
            metadata.update(
                {
                    "plugin_name": manifest.name,
                    "version": version,
                    "module": metadata.get("module")
                    or f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.{package_key}",
                }
            )
            package_file = str(metadata.get("package_file") or "").strip()
            if package_file and not metadata.get("package_path"):
                legacy_archive = self.package_dir / Path(package_file).name
                if legacy_archive.is_file():
                    metadata["package_path"] = str(
                        legacy_archive.relative_to(self.storage_dir)
                    ).replace("\\", "/")
            (plugin_dir / ".install.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if not version_path.exists():
                version_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(plugin_dir, version_path)
            if not state.get(manifest.name, {}).get("active_version"):
                state.setdefault(manifest.name, {})["active_version"] = version
                changed = True
        if changed:
            self._write_state_file(state)

    def _installed_plugin_modules(self) -> List[Dict[str, Any]]:
        self.ensure_dirs()
        modules = []
        for plugin_dir in sorted(path for path in self.external_dir.iterdir() if path.is_dir() and not path.name.startswith(".")):
            if not (plugin_dir / "plugin.json").exists() or not (plugin_dir / "__init__.py").exists():
                continue
            module_name = f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.{plugin_dir.name}"
            metadata = self._read_install_metadata(plugin_dir)
            modules.append(
                {
                    "module": module_name,
                    "path": str(plugin_dir),
                    "package_file": metadata.get("package_file"),
                    "plugin_name": metadata.get("plugin_name"),
                    "version": metadata.get("version"),
                }
            )
        return modules

    def _read_install_metadata(self, plugin_dir: Path) -> Dict[str, Any]:
        metadata_path = plugin_dir / ".install.json"
        if not metadata_path.exists():
            return {}
        try:
            data = json.loads(metadata_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def _plugin_payload(
        self,
        manifest: PluginManifest,
        module_name: str,
        source: str,
        configured: bool,
        state: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        state_enabled = state.get(manifest.name, {}).get("enabled", manifest.enabled)
        enabled = bool(manifest.enabled and state_enabled and configured)
        payload = asdict(manifest)
        payload.update(
            {
                "module": module_name,
                "source": source,
                "runtime": manifest.runtime,
                "plugin_type": manifest.plugin_type,
                "plugin_category": manifest.plugin_type,
                "ui": manifest.ui,
                "configured": configured,
                "loaded": False,
                # 是否真的装上了（运行目录里有）。版本库里残留但没装的外部插件
                # 会显式标成 False，界面上据此显示"未安装"而不是"已停用"。
                "installed": True,
                "enabled": enabled,
                "state_enabled": bool(state_enabled),
                # 只有「上传安装的外部插件」可删除；内置插件随平台发布，只能停用。
                "removable": source == "external",
                "frontend_entries": manifest.frontend_entries if enabled else [],
                "capabilities": manifest.capabilities,
                "remote": manifest.remote,
                "form_schemas": manifest.form_schemas,
                "license_gate": bool(manifest.license_gate and enabled),
                "active_version": state.get(manifest.name, {}).get("active_version") or manifest.version,
            }
        )
        return payload

    def _external_package_name(self, plugin_name: str) -> str:
        normalized = "".join(ch if ch.isalnum() else "_" for ch in plugin_name.lower()).strip("_")
        if not normalized:
            raise ValueError("插件名称无效")
        return normalized

    def _find_plugin_root(self, archive: zipfile.ZipFile) -> str:
        names = [name.rstrip("/") for name in archive.namelist()]
        manifest_candidates = [name for name in names if name.endswith("/plugin.json") or name == "plugin.json"]
        if not manifest_candidates:
            raise ValueError("插件包缺少 plugin.json")
        manifest_path = sorted(manifest_candidates, key=lambda item: item.count("/"))[0]
        root = str(Path(manifest_path).parent).replace("\\", "/")
        root = "" if root == "." else root
        init_path = f"{root}/__init__.py" if root else "__init__.py"
        if init_path not in names:
            raise ValueError("插件包缺少 __init__.py")
        return root

    def _safe_extract_plugin_root(self, archive: zipfile.ZipFile, root: str, target_dir: Path) -> None:
        prefix = f"{root}/" if root else ""
        for member in archive.infolist():
            name = member.filename
            if member.is_dir():
                continue
            if prefix and not name.startswith(prefix):
                continue
            relative_name = name[len(prefix):] if prefix else name
            destination = (target_dir / relative_name).resolve()
            if not str(destination).startswith(str(target_dir.resolve())):
                raise ValueError("插件包包含非法路径")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)


plugin_package_service = PluginPackageService()
