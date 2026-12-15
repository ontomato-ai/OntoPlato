"""Compatibility facade for the lightweight observability protocol.

New host-controller commands execute ``app.observability_runtime_protocol``
directly so they do not import the ``services`` package (which eagerly imports
notifications/application schemas and costs seconds per poll).
"""

from app.observability_runtime_protocol import (  # noqa: F401
    AGENT,
    DESIRED,
    client,
    collection_enabled,
    main,
    managed,
    report,
    set_enabled,
    state,
)

__all__ = [
    "AGENT",
    "DESIRED",
    "client",
    "collection_enabled",
    "main",
    "managed",
    "report",
    "set_enabled",
    "state",
]
