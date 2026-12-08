"""Registry for independently deployed service plugins."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

import httpx

from app.config import settings
from app.log_config import get_logger

from .base import PluginManifest
from .contracts import plugin_ui_proxy_entry
from .package_service import plugin_package_service

logger = get_logger(__name__)


class RemotePluginService:
    """Stores remote plugin registrations without loading code into the host app."""

    DATA_SYNC_PLUGIN_NAME = "remote.data_sync_service"
    ONTOLOGY_MANAGER_PLUGIN_NAME = "remote.ontology_manager"
    ANALYTICS_SEMANTIC_PROXY_PATHS = (
        ("/api/v1/analytics-semantics/smartqa/diff", "/analytics-semantics/smartqa/diff"),
        ("/api/v1/analytics-semantics/publish-to-smartqa", "/analytics-semantics/publish-to-smartqa"),
        ("/api/v1/analytics-semantics/sync-from-smartqa", "/analytics-semantics/sync-from-smartqa"),
    )

    def __init__(self) -> None:
        self.storage_dir = Path(settings.PLUGIN_STORAGE_DIR)
        self.registry_path = self.storage_dir / "remote-services.json"
        self._health_cache: Dict[str, tuple[float, bool, str | None]] = {}
        self._health_cache_ttl_seconds = 5.0

    def default_plugins(self) -> Dict[str, Dict[str, Any]]:
        base_url = getattr(settings, "DATA_SYNC_SERVICE_PUBLIC_BASE_URL", "http://localhost:19081").rstrip("/")
        ui_url = getattr(settings, "DATA_SYNC_SERVICE_PUBLIC_UI_URL", "http://localhost:13081").rstrip("/")
        auto_enable = bool(getattr(settings, "DATA_SYNC_SERVICE_AUTO_ENABLE", False))
        plugin_name = self.DATA_SYNC_PLUGIN_NAME
        proxy_ui_path = plugin_ui_proxy_entry(plugin_name).rstrip("/")
        defaults = {
            plugin_name: {
                "name": plugin_name,
                "runtime": "remote_service",
                "plugin_type": "remote_service",
                "plugin_category": "remote_service",
                "display_name": "数据同步",
                "description": "独立运行的数据同步服务插件，提供同步规则、页面和执行入口。",
                "ui": True,
                "enabled": True,
                "state_enabled": auto_enable,
                "source": "remote",
                "extension_points": [
                    "project.menu",
                    "frontend.remote_route",
                    "sync.rule_provider",
                    "sync.executor",
                ],
                "remote": {
                    "base_url": base_url,
                    "manifest_url": f"{base_url}/api/v1/plugin/manifest",
                    "health_url": f"{base_url}/api/v1/health",
                    "api_base_url": f"{base_url}/api/v1",
                    "ui_base_url": ui_url,
                    "ui_entry": proxy_ui_path,
                },
                "integration": {
                    "contract": "PluginIntegrationContractV1",
                    "ui_proxy": {
                        "enabled": True,
                        "entry": "/",
                    },
                    "api_proxy": {
                        "claims": [
                            {
                                "host_prefix": "/api/v1/application",
                                "remote_prefix": "/application",
                                "methods": ["*"],
                                "context_sync": "pull",
                            },
                            {
                                "host_prefix": "/api/v1/namespaces",
                                "remote_prefix": "/namespaces",
                                "methods": ["*"],
                                "context_sync": "pull",
                            },
                            {
                                "host_prefix": "/api/v1/projects/{project_id}/namespaces",
                                "remote_prefix": "/projects/{project_id}/namespaces",
                                "methods": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                                "context_sync": "pull",
                            },
                            {
                                "host_prefix": "/api/v1/projects/{project_id}/m3",
                                "remote_prefix": "/projects/{project_id}/m3",
                                "methods": ["GET", "POST", "DELETE"],
                                "context_sync": "pull",
                            },
                            *[
                                {
                                    "host_prefix": host_prefix,
                                    "remote_prefix": remote_prefix,
                                    "methods": ["POST"],
                                    "context_sync": "pull",
                                }
                                for host_prefix, remote_prefix in self.ANALYTICS_SEMANTIC_PROXY_PATHS
                            ],
                        ],
                    },
                    "context": {
                        "contract": "PluginRuntimeContextV2",
                        "mode": "pull",
                        "resources": ["publication_plan"],
                    },
                    "ai": {
                        "module": "data_sync",
                    },
                },
                "frontend_entries": [
                    {
                        "type": "project_menu",
                        "key": "project-data-sync",
                        "label": "数据同步",
                        "route": "/project/:projectId/plugins/project-data-sync",
                        "render": "iframe",
                        "entry_url": f"{proxy_ui_path}?projectId=:projectId",
                    }
                ],
                "capabilities": {
                    "rule_provider": True,
                    "executor": True,
                    "preview": True,
                    "batch_query": True,
                },
                "permissions": ["data_sync.view", "data_sync.manage", "data_sync.execute"],
            },
        }
        if settings.ONTOLOGY_MANAGER_PLUGIN_AUTO_ENABLE:
            defaults[self.ONTOLOGY_MANAGER_PLUGIN_NAME] = self._ontology_manager_plugin_default()
        return defaults

    def _ontology_manager_plugin_default(self) -> Dict[str, Any]:
        """本体管理器插件（独立部署的本体治理面）默认注册条目。

        前端入口复用主系统既有路由壳 /project/:projectId/ontology-manager
        （OntologyManagerPluginEmbed 按配置嵌入插件前端，未配置时回落内置模块），
        因此 frontend_entries 只负责插件管理可见性与项目菜单入口。
        """
        plugin_name = self.ONTOLOGY_MANAGER_PLUGIN_NAME
        base_url = getattr(settings, "ONTOLOGY_MANAGER_PLUGIN_BASE_URL", "http://om-server:8100").rstrip("/")
        ui_url = getattr(settings, "ONTOLOGY_MANAGER_PLUGIN_UI_URL", "http://om-web:8080").rstrip("/")
        auto_enable = resolve_ontology_manager_auto_enable()
        proxy_ui_path = plugin_ui_proxy_entry(plugin_name).rstrip("/")
        return {
            "name": plugin_name,
            "runtime": "remote_service",
            "plugin_type": "remote_service",
            "plugin_category": "remote_service",
            "display_name": "本体管理器",
            "description": "独立部署的本体治理面插件：对象与结构治理、版本生命周期、服务目录与应用消费，前后端可单独部署、数据库复用主服务 PostgreSQL 独立库。",
            "ui": True,
            "enabled": True,
            "state_enabled": auto_enable,
            "source": "remote",
            "extension_points": [
                "project.menu",
                "frontend.remote_route",
            ],
            "remote": {
                "base_url": base_url,
                "manifest_url": f"{base_url}/api/v1/plugin/manifest",
                "health_url": f"{base_url}/health",
                "api_base_url": f"{base_url}/api",
                "ui_base_url": ui_url,
                "ui_entry": proxy_ui_path,
            },
            "integration": {
                "contract": "PluginIntegrationContractV1",
                "ui_proxy": {
                    "enabled": True,
                    "entry": "/",
                },
                "context": {
                    "contract": "PluginRuntimeContextV2",
                    "mode": "pull",
                    "resources": [],
                },
            },
            "frontend_entries": [
                {
                    "type": "project_menu",
                    "key": "project-ontology-manager",
                    "label": "本体管理器",
                    "route": "/project/:projectId/ontology-manager",
                    "render": "iframe",
                    "entry_url": f"{proxy_ui_path}?projectId=:projectId",
                }
            ],
            "capabilities": {},
            "permissions": ["ontology.view", "ontology.edit", "ontology.publish"],
        }

    def ensure_dirs(self) -> None:
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    def load_registry(self) -> Dict[str, Dict[str, Any]]:
        self.ensure_dirs()
        if not self.registry_path.exists():
            return {}
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            logger.warning("Remote plugin registry is invalid: %s", self.registry_path)
            return {}
        return data if isinstance(data, dict) else {}

    def save_registry(self, registry: Dict[str, Dict[str, Any]]) -> None:
        self.ensure_dirs()
        self.registry_path.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")

    def _merge_plugin_data(self, default_data: Dict[str, Any], stored_data: Dict[str, Any]) -> Dict[str, Any]:
        merged = {**default_data, **stored_data}
        for key in ("remote", "integration", "capabilities", "form_schemas"):
            merged[key] = self._deep_merge_dicts(default_data.get(key), stored_data.get(key))
        # The built-in data-sync plugin is auto-managed by the current runtime
        # configuration. Persisted registry entries can outlive a Compose
        # rollout and otherwise keep obsolete container DNS/ports forever.
        if (
            merged.get("name") == self.DATA_SYNC_PLUGIN_NAME
            and bool(getattr(settings, "DATA_SYNC_SERVICE_AUTO_ENABLE", False))
        ):
            current_remote = dict(default_data.get("remote") or {})
            merged_remote = dict(merged.get("remote") or {})
            for key in ("base_url", "manifest_url", "health_url", "api_base_url", "ui_base_url"):
                if key in current_remote:
                    merged_remote[key] = current_remote[key]
            merged["remote"] = merged_remote
        # The ontology manager is bundled with the main Compose deployment.
        # Its persisted registry entry can outlive a rollout and retain the
        # old localhost/host-port URLs, which makes the host UI proxy fall
        # back to a 404 even while om-server and om-web are healthy.
        if (
            merged.get("name") == self.ONTOLOGY_MANAGER_PLUGIN_NAME
            and bool(getattr(settings, "ONTOLOGY_MANAGER_PLUGIN_AUTO_ENABLE", False))
        ):
            current_remote = dict(default_data.get("remote") or {})
            merged_remote = dict(merged.get("remote") or {})
            for key in ("base_url", "manifest_url", "health_url", "api_base_url", "ui_base_url"):
                if key in current_remote:
                    merged_remote[key] = current_remote[key]
            merged["remote"] = merged_remote
        if stored_data.get("frontend_entries"):
            merged["frontend_entries"] = stored_data["frontend_entries"]
        self._normalize_data_sync_claims(merged)
        return merged

    def _deep_merge_dicts(self, base: Any, override: Any) -> Dict[str, Any]:
        result = dict(base or {})
        for key, value in dict(override or {}).items():
            if isinstance(result.get(key), dict) and isinstance(value, dict):
                result[key] = self._deep_merge_dicts(result[key], value)
            else:
                result[key] = value
        return result

    def _normalize_data_sync_claims(self, data: Dict[str, Any]) -> None:
        if data.get("name") != self.DATA_SYNC_PLUGIN_NAME:
            return
        integration = data.get("integration") if isinstance(data.get("integration"), dict) else {}
        context = integration.get("context") if isinstance(integration.get("context"), dict) else {}
        context["contract"] = "PluginRuntimeContextV2"
        context["mode"] = "pull"
        # The data-sync plugin has one host-owned runtime resource.  The
        # registry is persisted across releases, so an older manifest can
        # otherwise reintroduce removed publish-input resources through the
        # deep merge below.
        context["resources"] = ["publication_plan"]
        integration["context"] = context
        data["integration"] = integration
        api_proxy = integration.get("api_proxy") if isinstance(integration.get("api_proxy"), dict) else {}
        claims = api_proxy.get("claims")
        if not isinstance(claims, list):
            return
        normalized = []
        has_m3_claim = False
        analytics_semantics_claims: set[tuple[str, str]] = set()
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            if claim.get("host_prefix") == "/api/v1/projects" and claim.get("remote_prefix") == "/projects":
                claim = {
                    **claim,
                    "host_prefix": "/api/v1/projects/{project_id}/namespaces",
                    "remote_prefix": "/projects/{project_id}/namespaces",
                }
            if claim.get("host_prefix") == "/api/v1/projects/{project_id}/m3":
                has_m3_claim = True
            if claim.get("host_prefix") == "/api/v1/analytics-semantics":
                continue
            semantic_claim = (str(claim.get("host_prefix") or ""), str(claim.get("remote_prefix") or ""))
            if semantic_claim in self.ANALYTICS_SEMANTIC_PROXY_PATHS:
                analytics_semantics_claims.add(semantic_claim)
            normalized.append(claim)
        if not has_m3_claim:
            normalized.append({
                "host_prefix": "/api/v1/projects/{project_id}/m3",
                "remote_prefix": "/projects/{project_id}/m3",
                "methods": ["GET", "POST", "DELETE"],
                "context_sync": "pull",
            })
        for host_prefix, remote_prefix in self.ANALYTICS_SEMANTIC_PROXY_PATHS:
            if (host_prefix, remote_prefix) in analytics_semantics_claims:
                continue
            normalized.append({
                "host_prefix": host_prefix,
                "remote_prefix": remote_prefix,
                "methods": ["POST"],
                "context_sync": "pull",
            })
        api_proxy["claims"] = normalized
        integration["api_proxy"] = api_proxy
        data["integration"] = integration

    async def discover(self, base_url: str) -> Dict[str, Any]:
        base_url = base_url.rstrip("/")
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            response = await client.get(f"{base_url}/api/v1/plugin/manifest")
            response.raise_for_status()
            payload = response.json()
        if isinstance(payload, dict) and "data" in payload and isinstance(payload["data"], dict):
            payload = payload["data"]
        manifest = PluginManifest.from_dict({**payload, "runtime": "remote_service"})
        data = asdict(manifest)
        data["remote"] = {
            "base_url": base_url,
            **dict(data.get("remote") or {}),
        }
        return data

    def register_manifest(self, manifest_data: Dict[str, Any]) -> Dict[str, Any]:
        manifest = PluginManifest.from_dict({**manifest_data, "runtime": "remote_service"})
        data = asdict(manifest)
        data["remote"] = {
            **dict(manifest_data.get("remote") or {}),
            **dict(data.get("remote") or {}),
        }
        self._apply_host_integration_defaults(data)
        self._normalize_data_sync_claims(data)
        registry = self.load_registry()
        registry[manifest.name] = {
            **data,
            "state_enabled": bool(manifest_data.get("state_enabled", manifest.enabled)),
            "source": "remote",
        }
        self.save_registry(registry)
        return registry[manifest.name]

    def _apply_host_integration_defaults(self, data: Dict[str, Any]) -> None:
        plugin_name = str(data.get("name") or "")
        integration = dict(data.get("integration") or {})
        ui_proxy = integration.get("ui_proxy") if isinstance(integration.get("ui_proxy"), dict) else {}
        if ui_proxy and ui_proxy.get("enabled") is not False:
            proxy_entry = plugin_ui_proxy_entry(plugin_name).rstrip("/")
            remote = dict(data.get("remote") or {})
            remote.setdefault("ui_entry", proxy_entry)
            data["remote"] = remote
            for entry in data.get("frontend_entries") or []:
                if not isinstance(entry, dict) or entry.get("render") != "iframe":
                    continue
                if not entry.get("entry_url") or entry.get("entry_mode") == "host_proxy":
                    entry["entry_url"] = f"{proxy_entry}?projectId=:projectId"

    async def register_from_base_url(self, base_url: str) -> Dict[str, Any]:
        manifest = await self.discover(base_url)
        return self.register_manifest(manifest)

    def set_enabled(self, plugin_name: str, enabled: bool) -> Dict[str, Any]:
        registry = self.load_registry()
        if plugin_name not in registry:
            default_plugin = self.default_plugins().get(plugin_name)
            if default_plugin is None:
                raise ValueError(f"未知独立服务插件：{plugin_name}")
            registry[plugin_name] = default_plugin
        registry[plugin_name]["state_enabled"] = bool(enabled)
        self.save_registry(registry)
        return registry[plugin_name]

    def remove(self, plugin_name: str) -> None:
        """注销一个独立服务插件（只删注册信息，不动远端服务本身）。

        平台内置的两个独立服务（数据同步、本体管理器）**不可注销**：它们由
        部署配置自动提供，注销后下次列清单还会原样回来，只会让运维以为删掉了。
        """
        registry = self.load_registry()
        if plugin_name in self.default_plugins():
            raise ValueError("平台内置的独立服务插件不可删除，如不需要请停用")
        if plugin_name not in registry:
            raise ValueError(f"未注册的独立服务插件：{plugin_name}")
        registry.pop(plugin_name, None)
        self.save_registry(registry)

    def list_plugins(self) -> List[Dict[str, Any]]:
        payloads: List[Dict[str, Any]] = []
        defaults = self.default_plugins()
        stored_registry = self.load_registry()
        registered_names = set(stored_registry)
        registry = {}
        for name, default_data in defaults.items():
            if name in stored_registry:
                registry[name] = self._merge_plugin_data(default_data, stored_registry[name])
            else:
                registry[name] = default_data
        for name, item in stored_registry.items():
            if name not in registry:
                registry[name] = self._merge_plugin_data(defaults.get(name, {}), item)

        for item in registry.values():
            manifest = PluginManifest.from_dict({**item, "runtime": "remote_service"})
            state_enabled = bool(item.get("state_enabled", manifest.enabled))
            enabled = bool(manifest.enabled and state_enabled)
            payload = asdict(manifest)
            payload.update(
                {
                    "module": None,
                    "source": "remote",
                    "plugin_type": manifest.plugin_type,
                    "plugin_category": manifest.plugin_type,
                    "configured": manifest.name in registered_names
                    or (
                        manifest.name == self.DATA_SYNC_PLUGIN_NAME
                        and bool(getattr(settings, "DATA_SYNC_SERVICE_AUTO_ENABLE", False))
                    )
                    or (
                        manifest.name == self.ONTOLOGY_MANAGER_PLUGIN_NAME
                        and bool(getattr(settings, "ONTOLOGY_MANAGER_PLUGIN_AUTO_ENABLE", False))
                    ),
                    "loaded": False,
                    "enabled": enabled,
                    "state_enabled": state_enabled,
                    # 只有用户自己注册的独立服务可以注销；平台内置的两个不可删除。
                    "removable": manifest.name not in defaults,
                    "frontend_entries": manifest.frontend_entries if enabled else [],
                    "license_gate": False,
                }
            )
            payloads.append(payload)
        return payloads

    async def enrich_runtime_status(self, payloads: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Attach live health without conflating desired enablement with runtime state."""
        remote_payloads = [
            payload
            for payload in payloads
            if payload.get("runtime") == "remote_service" or payload.get("source") == "remote"
        ]
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.0), follow_redirects=True) as client:
            await asyncio.gather(
                *(self._enrich_one_runtime_status(payload, client) for payload in remote_payloads)
            )
        return payloads

    async def _enrich_one_runtime_status(
        self,
        payload: Dict[str, Any],
        client: httpx.AsyncClient,
    ) -> None:
        state_enabled = bool(payload.get("state_enabled", payload.get("enabled", False)))
        if not state_enabled:
            payload.update(
                {
                    "service_reachable": None,
                    "runtime_active": False,
                    "runtime_status": "disabled",
                    "health_error": None,
                }
            )
            payload["frontend_entries"] = []
            return

        remote = payload.get("remote") if isinstance(payload.get("remote"), dict) else {}
        health_url = str(remote.get("health_url") or "").strip()
        reachable, error = await self._probe_health(health_url, client)
        runtime_active = bool(payload.get("enabled") and reachable)
        payload.update(
            {
                "service_reachable": reachable,
                "runtime_active": runtime_active,
                "runtime_status": "running" if runtime_active else "unreachable",
                "health_error": error,
            }
        )
        if not runtime_active:
            payload["frontend_entries"] = []

    async def _probe_health(
        self,
        health_url: str,
        client: httpx.AsyncClient,
    ) -> tuple[bool, str | None]:
        if not health_url:
            return False, "未配置健康检查地址"
        now = time.monotonic()
        cached = self._health_cache.get(health_url)
        if cached and now - cached[0] < self._health_cache_ttl_seconds:
            return cached[1], cached[2]
        try:
            response = await client.get(health_url)
            response.raise_for_status()
            result = (True, None)
        except Exception as exc:
            # httpx.ConnectTimeout 等的 str(exc) 会是空串，前端直显就会看到空白；
            # 兜一个异常类名，至少让"为什么不可达"可诊断。
            result = (False, (str(exc) or type(exc).__name__)[:300])
        self._health_cache[health_url] = (now, result[0], result[1])
        return result

    def is_enabled(self, plugin_name: str) -> bool:
        return any(item["name"] == plugin_name and item.get("enabled") for item in self.list_plugins())


remote_plugin_service = RemotePluginService()


def resolve_ontology_manager_auto_enable() -> bool:
    """本体管理器的默认启用状态：**用户显式表态优先**。

    2026-09-25：用户在「系统设置 → 插件管理」里停用后，不得被启动/同步流程用
    `ONTOLOGY_MANAGER_PLUGIN_AUTO_ENABLE` 覆盖——否则"停用"形同虚设，
    平台侧入口门禁（菜单/路由/面板）也失去意义。
    state.json 里没有该插件记录时（从未表态/首次安装）才使用配置默认值。
    """

    default = bool(settings.ONTOLOGY_MANAGER_PLUGIN_AUTO_ENABLE)
    try:
        state = plugin_package_service.load_state() or {}
        # 注（2026-10-16 移植 f4db0a085 时发现的既有缺陷）：`RemoteServicePluginProvider`
        # 自 885324659 起就是未定义名字，被下面的 except 吞掉后本函数一直静默返回配置
        # 默认值，「用户停用优先」实际从未生效。按本文件既有类属性最小修正。
        record = state.get(RemotePluginService.ONTOLOGY_MANAGER_PLUGIN_NAME) or {}
    except Exception:  # 状态文件不可读时不阻断启动，按配置默认
        return default
    if "enabled" in record:
        return bool(record["enabled"])
    return default
