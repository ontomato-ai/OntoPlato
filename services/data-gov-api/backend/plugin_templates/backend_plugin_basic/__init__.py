"""Empty DataGov backend plugin template.

The template intentionally registers no routes, connectors, tasks, or UI.
Read README.md before changing ``enabled`` in plugin.json.
"""
from __future__ import annotations

from plugins.base import BackendPlugin, load_plugin_manifest


class Plugin(BackendPlugin):
    """Plugin entry point discovered by the package installer."""

    manifest = load_plugin_manifest(__package__)

    def register(self, context) -> None:
        # Register only explicit, reviewed extension points here, for example:
        # context.register_router(router)
        # context.register_connector(ConnectorExtension(...))
        del context
