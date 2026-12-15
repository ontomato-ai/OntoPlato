"""Shared plugin integration contract helpers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional
from urllib.parse import quote


REMOTE_UI_PREFIX = "/api/v1/plugins/remote-ui"


@dataclass(frozen=True)
class PluginApiProxyClaim:
    plugin_name: str
    host_prefix: str
    remote_prefix: str
    methods: tuple[str, ...]
    context_sync: str


def plugin_ui_proxy_entry(plugin_name: str) -> str:
    return f"{REMOTE_UI_PREFIX}/{quote(plugin_name, safe='')}/ui/"


def plugin_integration(plugin: dict[str, Any]) -> dict[str, Any]:
    return dict(plugin.get("integration") or {})


def plugin_ai_module(plugin: dict[str, Any], default: str = "general_ai") -> str:
    integration = plugin_integration(plugin)
    ai = integration.get("ai") if isinstance(integration.get("ai"), dict) else {}
    return str(ai.get("module") or default)


def plugin_context_contract(plugin: dict[str, Any]) -> dict[str, Any]:
    integration = plugin_integration(plugin)
    context = integration.get("context") if isinstance(integration.get("context"), dict) else {}
    return {
        "contract": str(context.get("contract") or "PluginRuntimeContextV2"),
        "mode": str(context.get("mode") or "pull"),
        "resources": list(context.get("resources") or context.get("required") or []),
    }


def iter_ui_proxy_plugins(plugins: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for plugin in plugins:
        if not plugin.get("enabled"):
            continue
        integration = plugin_integration(plugin)
        ui_proxy = integration.get("ui_proxy") if isinstance(integration.get("ui_proxy"), dict) else {}
        if ui_proxy.get("enabled") is False:
            continue
        if plugin.get("ui") or plugin.get("frontend_entries") or ui_proxy:
            yield plugin


def find_ui_proxy_plugin(plugins: Iterable[dict[str, Any]], plugin_name: str) -> Optional[dict[str, Any]]:
    for plugin in iter_ui_proxy_plugins(plugins):
        if plugin.get("name") == plugin_name:
            return plugin
    return None


def remote_ui_base(plugin: dict[str, Any]) -> str:
    remote = plugin.get("remote") if isinstance(plugin.get("remote"), dict) else {}
    integration = plugin_integration(plugin)
    ui_proxy = integration.get("ui_proxy") if isinstance(integration.get("ui_proxy"), dict) else {}
    return str(ui_proxy.get("remote_base_url") or remote.get("ui_base_url") or remote.get("base_url") or "").rstrip("/")


def iter_api_proxy_claims(plugins: Iterable[dict[str, Any]]) -> Iterable[PluginApiProxyClaim]:
    for plugin in plugins:
        if not plugin.get("enabled"):
            continue
        integration = plugin_integration(plugin)
        api_proxy = integration.get("api_proxy") if isinstance(integration.get("api_proxy"), dict) else {}
        claims = api_proxy.get("claims") or []
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            host_prefix = str(claim.get("host_prefix") or "").rstrip("/")
            remote_prefix = str(claim.get("remote_prefix") or "").rstrip("/")
            if not host_prefix.startswith("/") or not remote_prefix.startswith("/"):
                continue
            methods = tuple(str(method).upper() for method in (claim.get("methods") or ["*"]))
            yield PluginApiProxyClaim(
                plugin_name=str(plugin.get("name") or ""),
                host_prefix=host_prefix,
                remote_prefix=remote_prefix,
                methods=methods,
                context_sync=str(claim.get("context_sync") or api_proxy.get("context_sync") or "none"),
            )


def match_api_proxy_claim(
    plugins: Iterable[dict[str, Any]],
    path: str,
    method: str,
) -> Optional[tuple[dict[str, Any], PluginApiProxyClaim, str]]:
    normalized_path = path.rstrip("/") or "/"
    method = method.upper()
    plugin_by_name = {str(plugin.get("name") or ""): plugin for plugin in plugins if plugin.get("enabled")}
    for claim in iter_api_proxy_claims(plugin_by_name.values()):
        if method not in claim.methods and "*" not in claim.methods:
            continue
        template_match = _match_path_template(claim.host_prefix, normalized_path)
        if template_match is not None:
            plugin = plugin_by_name.get(claim.plugin_name)
            if not plugin:
                continue
            matched_prefix, params = template_match
            suffix = normalized_path[len(matched_prefix):]
            remote_prefix = _apply_path_template(claim.remote_prefix, params)
            remote_path = f"{remote_prefix}{suffix}"
            return plugin, claim, remote_path
    return None


def _match_path_template(template: str, path: str) -> Optional[tuple[str, dict[str, str]]]:
    template_parts = [part for part in template.strip("/").split("/") if part]
    path_parts = [part for part in path.strip("/").split("/") if part]
    if len(path_parts) < len(template_parts):
        return None
    params: dict[str, str] = {}
    matched_parts: list[str] = []
    for template_part, path_part in zip(template_parts, path_parts):
        if template_part.startswith("{") and template_part.endswith("}"):
            params[template_part[1:-1]] = path_part
        elif template_part != path_part:
            return None
        matched_parts.append(path_part)
    matched_prefix = "/" + "/".join(matched_parts)
    return matched_prefix.rstrip("/") or "/", params


def _apply_path_template(template: str, params: dict[str, str]) -> str:
    result = template
    for key, value in params.items():
        result = result.replace(f"{{{key}}}", value)
    return result.rstrip("/") or "/"
