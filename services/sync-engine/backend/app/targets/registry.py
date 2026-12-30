"""Registry for data-sync target sink plugins."""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable


TARGET_PLUGIN_ROOT = Path(__file__).resolve().parent / "plugins"


@dataclass(frozen=True)
class TargetPlugin:
    manifest: dict[str, Any]
    package_path: Path
    state_enabled: bool = True

    @property
    def target_type(self) -> str:
        return str(self.manifest.get("target_type") or "").strip().lower()

    @property
    def enabled(self) -> bool:
        return bool(self.manifest.get("enabled", True)) and self.state_enabled

    @property
    def is_database(self) -> bool:
        return str(
            self.manifest.get("target_category")
            or self.manifest.get("category")
            or ""
        ).strip().lower() == "database"

    @property
    def factory_path(self) -> str:
        return str(self.manifest.get("factory") or "").strip()

    @property
    def connection_test_path(self) -> str:
        return str(self.manifest.get("connection_test") or "").strip()

    def load_factory(self) -> Callable[..., Any]:
        return _load_symbol(self.factory_path)

    def load_connection_test(self) -> Callable[..., Any]:
        return _load_symbol(self.connection_test_path)

    def public_payload(self) -> dict[str, Any]:
        payload = dict(self.manifest)
        payload["state_enabled"] = self.state_enabled
        payload["enabled"] = self.enabled
        driver = dict(payload.get("driver") or {})
        package = str(driver.get("package") or "").strip()
        module = str(driver.get("module") or "").strip()
        installed = bool(module and importlib.util.find_spec(module))
        driver["installed"] = installed
        if not installed and package:
            driver["error"] = f"未安装驱动：{package}"
        payload["driver"] = driver
        capabilities = dict(payload.get("capabilities") or {})
        capabilities.setdefault("incremental", False)
        capabilities.setdefault("upsert", False)
        capabilities.setdefault("delete", False)
        capabilities.setdefault("tombstone", False)
        capabilities.setdefault("idempotency", False)
        capabilities.setdefault("checkpoint", False)
        capabilities.setdefault("transactions", False)
        payload["capabilities"] = capabilities
        languages = list((self.manifest.get("script_templates") or {}).keys())
        if self.target_type in {"postgresql", "mysql"}:
            languages = sorted(set(languages) | {"python", "java", "javascript"})
        payload["script_template_languages"] = languages
        adapters = self.manifest.get('language_adapters') or {}
        payload['script_language_support'] = {language:{'template':True,
            'connection_adapter': self.target_type in {'postgresql','mysql'} or language in adapters,
            'verification': (self.manifest.get('script_verifications') or {}).get(language,'not_recorded')}
            for language in languages}
        payload.pop("factory", None)
        payload.pop("connection_test", None)
        return payload


class TargetPluginRegistry:
    def __init__(self, plugins: list[TargetPlugin], *, roots: Iterable[Path] = ()) -> None:
        self._plugins = {plugin.target_type: plugin for plugin in plugins if plugin.target_type}
        self._roots = tuple(Path(root) for root in roots)
        self._state = {
            plugin.target_type: {"enabled": plugin.state_enabled}
            for plugin in self._plugins.values()
        }

    def get(self, target_type: str) -> TargetPlugin | None:
        return self._plugins.get(str(target_type or "").strip().lower())

    def capabilities(self, target_type: str) -> dict[str, Any]:
        plugin = self.get(target_type)
        return dict(plugin.public_payload().get("capabilities") or {}) if plugin else {}

    def is_database_target(self, target_type: str) -> bool:
        plugin = self.get(target_type)
        return bool(plugin and plugin.is_database)

    def list_public(self) -> list[dict[str, Any]]:
        return [self._public_with_reason(plugin) for plugin in self._plugins.values()]

    def publishable(self, target_type: str) -> bool:
        plugin = self.get(target_type)
        if plugin is None or not plugin.enabled:
            return False
        driver = plugin.public_payload().get("driver") or {}
        return bool(driver.get("installed", True))

    def unavailable_reason(self, target_type: str) -> str:
        plugin = self.get(target_type)
        if plugin is None:
            return f"未注册目标插件：{target_type}"
        if not plugin.enabled:
            return f"目标插件已停用：{plugin.manifest.get('display_name') or target_type}"
        driver = plugin.public_payload().get("driver") or {}
        if driver.get("installed") is False:
            return str(driver.get("error") or "目标数据库驱动未安装")
        return ""

    def connection_test(self, target: dict[str, Any]) -> Any:
        target_type = str(target.get("target_type") or "").strip().lower()
        plugin = self.get(target_type)
        if plugin is None:
            raise ValueError(f"未注册目标插件：{target_type or 'unknown'}")
        if not self.publishable(target_type):
            raise ValueError(self.unavailable_reason(target_type))
        return plugin.load_connection_test()(target)

    def build_sink(self, target: dict[str, Any], **kwargs: Any) -> Any:
        target_type = str(target.get("target_type") or "").strip().lower()
        plugin = self.get(target_type)
        if plugin is None:
            raise ValueError(f"未注册目标插件：{target_type or 'unknown'}")
        if not self.publishable(target_type):
            raise ValueError(self.unavailable_reason(target_type))
        sink = plugin.load_factory()(target, **kwargs)
        required_methods = (
            "open",
            "write_objects",
            "write_relations",
            "delete_objects",
            "tombstone_objects",
            "finish",
            "abort",
        )
        missing = [name for name in required_methods if not callable(getattr(sink, name, None))]
        if missing:
            raise RuntimeError(
                f"目标插件 {plugin.target_type} 未完整实现 TargetSink：{', '.join(missing)}"
            )
        return sink

    def set_enabled(self, target_type: str, enabled: bool) -> None:
        normalized = str(target_type or "").strip().lower()
        plugin = self.get(normalized)
        if plugin is None:
            raise ValueError(f"未注册目标插件：{normalized or 'unknown'}")
        self._plugins[normalized] = replace(plugin, state_enabled=bool(enabled))
        self._state[normalized] = {"enabled": bool(enabled)}

    def state_payload(self) -> dict[str, Any]:
        return {key: dict(value) for key, value in self._state.items()}

    def reload(self, *, roots: Iterable[Path] | None = None) -> None:
        """Rescan manifests while preserving enable/disable state in-place.

        The release pipeline and FastAPI module share this registry object, so
        an in-place refresh makes an installed plugin visible to both paths.
        """
        selected_roots = tuple(Path(root) for root in (roots or self._roots))
        state = self.state_payload()
        refreshed = _discover_target_plugins(selected_roots, state)
        self._plugins = {
            plugin.target_type: plugin for plugin in refreshed if plugin.target_type
        }
        self._roots = selected_roots
        self._state = {
            plugin.target_type: {"enabled": plugin.state_enabled}
            for plugin in self._plugins.values()
        }

    def _public_with_reason(self, plugin: TargetPlugin) -> dict[str, Any]:
        payload = plugin.public_payload()
        reason = self.unavailable_reason(plugin.target_type)
        if reason:
            payload["unavailable_reason"] = reason
        return payload


def build_target_plugin_registry(
    *,
    root: Path | None = None,
    roots: Iterable[Path] | None = None,
    state: dict[str, Any] | None = None,
) -> TargetPluginRegistry:
    if root is not None and roots is not None:
        raise ValueError("root and roots are mutually exclusive")
    plugin_roots = tuple(Path(item) for item in (roots or ([root] if root is not None else [TARGET_PLUGIN_ROOT])))
    state = state or {}
    plugins = _discover_target_plugins(plugin_roots, state)
    return TargetPluginRegistry(plugins, roots=plugin_roots)


def _discover_target_plugins(
    plugin_roots: Iterable[Path],
    state: dict[str, Any],
) -> list[TargetPlugin]:
    plugins: list[TargetPlugin] = []
    seen: set[str] = set()
    for plugin_root in plugin_roots:
        plugin_root = Path(plugin_root)
        if not plugin_root.exists():
            continue
        root_text = str(plugin_root.resolve())
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
        for manifest_path in sorted(plugin_root.glob("*/plugin.json")):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if "target_sink" not in (manifest.get("extension_points") or []):
                continue
            target_type = str(manifest.get("target_type") or "").strip().lower()
            if not target_type or target_type in seen:
                continue
            if target_type == "platform":
                from app.config import settings
                if settings.GEWU_NATIVE_PROJECT_ID <= 0 or plugin_root.resolve() != TARGET_PLUGIN_ROOT.resolve():
                    continue
            seen.add(target_type)
            state_entry = state.get(target_type) if isinstance(state.get(target_type), dict) else {}
            state_enabled = bool(state_entry.get("enabled", True))
            plugins.append(TargetPlugin(manifest=manifest, package_path=manifest_path.parent, state_enabled=state_enabled))
    return plugins


def load_target_plugin_state(path: str | Path) -> dict[str, Any]:
    state_path = Path(path)
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_target_plugin_state(path: str | Path, state: dict[str, Any]) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_symbol(path: str) -> Callable[..., Any]:
    if ":" not in path:
        raise ValueError(f"插件符号路径无效：{path}")
    module_name, symbol_name = path.split(":", 1)
    module = importlib.import_module(module_name)
    symbol = getattr(module, symbol_name, None)
    if not callable(symbol):
        raise RuntimeError(f"插件符号不可调用：{path}")
    return symbol


__all__ = [
    "TargetPlugin",
    "TargetPluginRegistry",
    "build_target_plugin_registry",
    "load_target_plugin_state",
    "save_target_plugin_state",
]
