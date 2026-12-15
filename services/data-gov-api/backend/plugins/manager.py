"""Small in-process plugin manager.

This is intentionally conservative: plugins are Python packages loaded from an
allowlist, then they register into explicit extension points.
"""
from __future__ import annotations

import time
from importlib import invalidate_caches
from importlib import import_module
from typing import Iterable, List

from fastapi import FastAPI

from app.config import settings
from app.log_config import get_logger

from .base import BackendPlugin, ConnectorExtension, PluginContext, PluginManifest, load_plugin_manifest

logger = get_logger(__name__)


DEFAULT_PLUGIN_MODULES = [
    "plugins.builtin.product_license",
    "plugins.builtin.dm_datasource",
]

PLUGIN_MODULE_ALIASES = {
    "builtin.product_license": "plugins.builtin.product_license",
    "builtin.dm_datasource": "plugins.builtin.dm_datasource",
}


class PluginManager:
    """加载失败的插件模块进入冷却期后才重试。"""

    FAILED_MODULE_RETRY_SECONDS = 30.0

    def __init__(self) -> None:
        self.context = PluginContext()
        self.plugins: List[BackendPlugin] = []
        self._loaded = False
        self._configured_module_names: List[str] | None = None
        self._plugin_modules: dict[str, str] = {}
        self._plugin_routers: dict[str, list] = {}
        self._plugin_connectors: dict[str, list[ConnectorExtension]] = {}
        self._mounted_routes: dict[str, list] = {}
        # 加载失败的插件模块 → {"error": 原因, "retry_at": 下次重试时刻}。
        # 用于在界面上标出"加载失败"，并让运维知道该删哪个包，而不是让后端整体起不来。
        self._failed_modules: dict[str, dict] = {}

    def load_builtin_plugins(self, modules: Iterable[str] | None = None) -> None:
        if self._loaded:
            return

        module_names = list(modules) if modules is not None else self._configured_modules()
        self._configured_module_names = module_names
        for module_name in module_names:
            self._safe_load_plugin_module(module_name)

        self._loaded = True

    def _safe_load_plugin_module(self, module_name: str) -> BackendPlugin | None:
        """加载单个插件，失败只记这一条，不让异常冒泡。

        插件是第三方代码：一个包没暴露 ``Plugin`` 类、或 import 期就抛错，都不应该
        把整个后端带崩。``connector_manager`` 在模块 import 期就会加载插件，一旦这里
        抛异常，后端直接起不来，连内置连接器和授权门禁都跟着失效。

        失败的模块进入冷却期（默认 30s）后才重试，避免坏包在 worker 的 5s 刷新
        节奏里反复刷错误日志。
        """
        now = time.monotonic()
        failed = self._failed_modules.get(module_name)
        if failed is not None and now < failed["retry_at"]:
            return None
        try:
            return self.load_plugin_module(module_name)
        except Exception as exc:  # noqa: BLE001 - 单个插件失败必须隔离
            self._failed_modules[module_name] = {
                "error": f"{type(exc).__name__}: {exc}",
                "retry_at": now + self.FAILED_MODULE_RETRY_SECONDS,
            }
            logger.error("Failed to load plugin module %s: %s", module_name, exc)
            return None

    def load_plugin_module(self, module_name: str) -> BackendPlugin | None:
        invalidate_caches()
        module = import_module(module_name)
        plugin_class = getattr(module, "Plugin", None)
        if plugin_class is None:
            raise RuntimeError(f"Plugin module {module_name} does not expose Plugin")
        plugin: BackendPlugin = plugin_class()
        manifest = plugin.manifest
        if not self._state_allows_plugin(manifest):
            logger.info("Plugin disabled by state: %s", manifest.name)
            return None
        if manifest.name in self._plugin_modules:
            return next((item for item in self.plugins if item.manifest.name == manifest.name), plugin)

        plugin_context = PluginContext()
        plugin.register(plugin_context)
        self.plugins.append(plugin)
        self._plugin_modules[manifest.name] = module_name
        self._plugin_routers[manifest.name] = list(plugin_context.routers)
        self._plugin_connectors[manifest.name] = list(plugin_context.connectors)
        self.context.routers.extend(plugin_context.routers)
        self.context.connectors.extend(plugin_context.connectors)
        self._failed_modules.pop(module_name, None)
        logger.info("Loaded plugin: %s@%s", manifest.name, manifest.version)
        return plugin

    def refresh_external_plugins(self) -> None:
        """Discover newly installed packages in long-running API/worker processes."""
        from .package_service import plugin_package_service

        self.load_builtin_plugins()
        for item in plugin_package_service._installed_plugin_modules():
            module_name = item["module"]
            if module_name in self._plugin_modules.values():
                continue
            if self._configured_module_names is not None and module_name not in self._configured_module_names:
                self._configured_module_names.append(module_name)
            self._safe_load_plugin_module(module_name)

    def mount_plugin_routes(self, app: FastAPI, plugin_name: str | None = None) -> None:
        names = [plugin_name] if plugin_name else list(self._plugin_routers.keys())
        for name in names:
            if not name or name in self._mounted_routes:
                continue
            routers = self._plugin_routers.get(name, [])
            if not routers:
                continue
            before = set(id(route) for route in app.router.routes)
            for router in routers:
                app.include_router(router, prefix=settings.API_V1_PREFIX)
            self._mounted_routes[name] = [
                route for route in app.router.routes if id(route) not in before
            ]

    def activate_plugin(self, plugin_name: str, app: FastAPI | None = None) -> dict:
        from .package_service import plugin_package_service

        plugin = next((item for item in plugin_package_service.available_plugins() if item["name"] == plugin_name), None)
        if plugin is None:
            raise ValueError(f"未知插件：{plugin_name}")
        plugin_package_service.set_enabled(plugin_name, True)
        if self._configured_module_names is not None and plugin["module"] not in self._configured_module_names:
            self._configured_module_names.append(plugin["module"])
        self.load_plugin_module(plugin["module"])
        if app is not None:
            self.mount_plugin_routes(app, plugin_name)
        return self.public_manifest()

    def deactivate_plugin(self, plugin_name: str, app: FastAPI | None = None) -> dict:
        from .package_service import plugin_package_service

        plugin_package_service.set_enabled(plugin_name, False)
        self._unmount_plugin_routes(plugin_name, app)
        routers = self._plugin_routers.pop(plugin_name, [])
        connectors = self._plugin_connectors.pop(plugin_name, [])
        self.context.routers = [router for router in self.context.routers if router not in routers]
        self.context.connectors = [
            connector for connector in self.context.connectors if connector not in connectors
        ]
        self.plugins = [plugin for plugin in self.plugins if plugin.manifest.name != plugin_name]
        self._plugin_modules.pop(plugin_name, None)
        return self.public_manifest()

    def _unmount_plugin_routes(self, plugin_name: str, app: FastAPI | None) -> None:
        routes = self._mounted_routes.pop(plugin_name, [])
        if app is None or not routes:
            return
        route_ids = {id(route) for route in routes}
        app.router.routes = [route for route in app.router.routes if id(route) not in route_ids]

    def _configured_modules(self) -> List[str]:
        raw = (settings.ENABLED_PLUGINS or "").strip()
        from .package_service import plugin_package_service

        external_modules = [item["module"] for item in plugin_package_service._installed_plugin_modules()]
        state = plugin_package_service.load_state()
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

    def _state_allows_plugin(self, manifest: PluginManifest) -> bool:
        from .package_service import plugin_package_service

        state = plugin_package_service.load_state()
        return bool(state.get(manifest.name, {}).get("enabled", manifest.enabled))

    @property
    def loaded(self) -> bool:
        return self._loaded

    def is_enabled(self, plugin_name: str) -> bool:
        self.load_builtin_plugins()
        return any(
            plugin.manifest.name == plugin_name
            and plugin.manifest.enabled
            and self._state_allows_plugin(plugin.manifest)
            for plugin in self.plugins
        )

    def license_gate_enabled(self) -> bool:
        self.load_builtin_plugins()
        return any(
            plugin.manifest.enabled
            and plugin.manifest.license_gate
            and self._state_allows_plugin(plugin.manifest)
            for plugin in self.plugins
        )

    def active_connector_extensions(self) -> list[ConnectorExtension]:
        self.load_builtin_plugins()
        connectors: list[ConnectorExtension] = []
        for plugin in self.plugins:
            connectors.extend(self._plugin_connectors.get(plugin.manifest.name, []))
        return connectors

    def connector_extensions_by_plugin(self) -> dict[str, list[ConnectorExtension]]:
        self.load_builtin_plugins()
        return {
            plugin.manifest.name: list(self._plugin_connectors.get(plugin.manifest.name, []))
            for plugin in self.plugins
        }

    def public_manifest(self) -> dict:
        self.load_builtin_plugins()
        loaded_by_name = {plugin.manifest.name: plugin for plugin in self.plugins}
        configured_modules = set(
            self._configured_module_names
            if self._configured_module_names is not None
            else self._configured_modules()
        )
        from .package_service import plugin_package_service
        from .remote_service import remote_plugin_service

        available_payloads = plugin_package_service.available_plugins()
        plugins = []
        for payload in available_payloads:
            loaded = payload["name"] in loaded_by_name
            configured = payload["module"] in configured_modules
            manifest = PluginManifest.from_dict(payload)
            plugins.append(
                self._manifest_payload(
                    manifest=manifest,
                    module_name=payload["module"],
                    configured=configured,
                    loaded=loaded,
                    source=payload.get("source", "builtin"),
                    state_enabled=payload.get("state_enabled", True),
                    extra=payload,
                    load_error=(self._failed_modules.get(payload["module"]) or {}).get("error"),
                )
            )

        known_modules = {payload["module"] for payload in available_payloads}
        for plugin in self.plugins:
            module_name = self._plugin_modules.get(plugin.manifest.name) or type(plugin).__module__
            if module_name in known_modules:
                continue
            plugins.append(
                self._manifest_payload(
                    manifest=plugin.manifest,
                    module_name=module_name,
                    configured=module_name in configured_modules,
                    loaded=True,
                    source="external" if module_name.startswith(f"{settings.EXTERNAL_PLUGIN_MODULE_PREFIX}.") else "custom",
                )
            )
        plugins.extend(remote_plugin_service.list_plugins())
        return {"plugins": plugins}

    def available_manifests(self) -> List[tuple[str, PluginManifest]]:
        manifests: List[tuple[str, PluginManifest]] = []
        for module_name in DEFAULT_PLUGIN_MODULES:
            manifests.append((module_name, load_plugin_manifest(module_name)))
        return manifests

    def _manifest_payload(
        self,
        manifest: PluginManifest,
        module_name: str,
        configured: bool,
        loaded: bool,
        source: str = "builtin",
        state_enabled: bool = True,
        extra: dict | None = None,
        load_error: str | None = None,
    ) -> dict:
        enabled = bool(manifest.enabled and state_enabled and configured and loaded)
        payload = {
            "name": manifest.name,
            "module": module_name,
            "source": source,
            "version": manifest.version,
            "display_name": manifest.display_name,
            "runtime": manifest.runtime,
            "plugin_type": manifest.plugin_type,
            "plugin_category": manifest.plugin_type,
            "ui": manifest.ui,
            "description": manifest.description,
            "enabled": enabled,
            "configured": configured,
            "loaded": loaded,
            "state_enabled": bool(state_enabled),
            # 加载失败（包损坏、没暴露 Plugin 类、import 期抛错）时给出原因，
            # 界面据此显示"加载失败"并保留删除入口，而不是让整个后端起不来。
            "load_error": load_error,
            # 只有「上传安装的外部插件」可以被删除：内置插件随平台发布，
            # 独立服务插件由各自的注册入口管理。删除入口据此决定是否给按钮。
            "removable": source == "external",
            "permissions": manifest.permissions,
            "extension_points": manifest.extension_points,
            "frontend_entries": manifest.frontend_entries if enabled else [],
            "capabilities": manifest.capabilities,
            "remote": manifest.remote,
            "form_schemas": manifest.form_schemas,
            "license_gate": bool(manifest.license_gate and enabled),
        }
        if extra:
            for key in ("package_file", "install_path"):
                if key in extra:
                    payload[key] = extra[key]
        return payload


plugin_manager = PluginManager()
