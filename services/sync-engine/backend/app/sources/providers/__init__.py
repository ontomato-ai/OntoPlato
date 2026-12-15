"""Declarative API source runtime adapters.

Vendor names are user-authored metadata and never select code in data-sync.
Every visual REST/JSON definition executes through the same runtime kind.
"""

from app.sources.api_provider import api_source_provider_adapters

from .generic_rest import GenericRestSourceAdapter


def register_builtin_api_source_runtimes() -> None:
    try:
        api_source_provider_adapters.register(
            "declarative_rest_json",
            GenericRestSourceAdapter,
        )
    except ValueError as exc:
        if "already registered" not in str(exc):
            raise


register_builtin_api_source_runtimes()


__all__ = [
    "GenericRestSourceAdapter",
    "register_builtin_api_source_runtimes",
]
