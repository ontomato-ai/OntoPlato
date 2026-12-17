"""Provider-neutral API source contracts and user-definition helpers.

There are deliberately no code-registered vendor providers in this package.
Provider definitions are project-scoped records authored through the UI and
are compiled into the stable ``http_api`` runtime by ``definitions.py``.
"""

from .contracts import *
from .identity import *
from .registry import ApiSourceProviderRegistry
from .mcp import McpClient

api_source_provider_registry = ApiSourceProviderRegistry()

__all__ = [
    "ApiSourceProviderRegistry",
    "McpClient",
    "api_source_provider_registry",
]
