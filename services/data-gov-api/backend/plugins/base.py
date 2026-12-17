"""Base contracts for backend plugins."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Dict, List, Optional, Type

from fastapi import APIRouter

from services.connectors.base import BaseConnector


@dataclass(frozen=True)
class ConnectorExtension:
    """A datasource connector contributed by a plugin."""

    type: str
    label: str
    category: str
    connector_class: Type[BaseConnector]
    capabilities: List[str] = field(default_factory=lambda: ["test"])
    sync_supported: bool = False
    database_like: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)
    form_schema: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PluginManifest:
    """Minimal plugin manifest inspired by NocoBase package metadata."""

    name: str
    version: Optional[str] = None
    display_name: str = ""
    runtime: str = "local_plugin"
    plugin_type: str = "host_plugin"
    ui: bool = False
    description: str = ""
    enabled: bool = True
    dependencies: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)
    extension_points: List[str] = field(default_factory=list)
    frontend_entries: List[Dict[str, Any]] = field(default_factory=list)
    capabilities: Dict[str, Any] = field(default_factory=dict)
    remote: Dict[str, Any] = field(default_factory=dict)
    integration: Dict[str, Any] = field(default_factory=dict)
    form_schemas: Dict[str, Any] = field(default_factory=dict)
    target_plugins: List[Dict[str, Any]] = field(default_factory=list)
    license_gate: bool = False

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PluginManifest":
        runtime = str(data.get("runtime") or data.get("type") or "local_plugin")
        extension_points = list(data.get("extension_points") or data.get("extensionPoints") or [])
        plugin_type = str(
            data.get("plugin_type")
            or data.get("pluginType")
            or data.get("category")
            or _infer_plugin_type(runtime, extension_points, data)
        )
        version = data.get("version")
        if runtime in {"local_plugin", "in_process"} and not version:
            raise ValueError("主服务插件必须声明 version")
        return cls(
            name=str(data["name"]),
            version=str(version) if version is not None else None,
            display_name=str(data.get("display_name") or data.get("displayName") or data["name"]),
            runtime="local_plugin" if runtime == "in_process" else runtime,
            plugin_type=plugin_type,
            ui=bool(data.get("ui") or data.get("has_ui") or data.get("hasUi") or data.get("frontend_entries") or data.get("frontendEntries") or False),
            description=str(data.get("description") or ""),
            enabled=bool(data.get("enabled", True)),
            dependencies=list(data.get("dependencies") or []),
            permissions=list(data.get("permissions") or []),
            extension_points=extension_points,
            frontend_entries=list(data.get("frontend_entries") or data.get("frontendEntries") or []),
            capabilities=dict(data.get("capabilities") or {}),
            remote=dict(data.get("remote") or {}),
            integration=dict(data.get("integration") or {}),
            form_schemas=dict(data.get("form_schemas") or data.get("formSchemas") or {}),
            target_plugins=[item for item in (data.get("target_plugins") or []) if isinstance(item, dict)],
            license_gate=bool(data.get("license_gate") or data.get("licenseGate") or False),
        )


def _infer_plugin_type(runtime: str, extension_points: List[str], data: Dict[str, Any]) -> str:
    if runtime == "remote_service":
        return "remote_service"
    if "data_access.connector" in extension_points:
        return "connector"
    if data.get("source") == "external":
        return "external_package"
    return "host_plugin"


def load_plugin_manifest(package: str) -> PluginManifest:
    """Load the plugin manifest colocated with a plugin package."""
    manifest_file = resources.files(package).joinpath("plugin.json")
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Plugin package {package} is missing plugin.json") from exc
    return PluginManifest.from_dict(data)


class BackendPlugin:
    """Base class for all in-process backend plugins."""

    manifest: PluginManifest

    def __init__(self) -> None:
        if not getattr(self, "manifest", None):
            raise ValueError(f"{type(self).__name__} must define a manifest")

    def register(self, context: "PluginContext") -> None:
        """Register routes, connectors, lifecycle hooks, or other extensions."""
        raise NotImplementedError


class PluginContext:
    """Registration surface exposed to plugins."""

    def __init__(self) -> None:
        self.routers: List[APIRouter] = []
        self.connectors: List[ConnectorExtension] = []

    def register_router(self, router: APIRouter) -> None:
        self.routers.append(router)

    def register_connector(self, extension: ConnectorExtension) -> None:
        self.connectors.append(extension)
