"""Provider adapters for protocol-specific API source reads."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, Mapping, Protocol

import httpx


class ApiSourceProviderAdapter(Protocol):
    candidate_cursor: dict[str, Any]
    scan_digest: str

    def iter_rows(
        self,
        *,
        grant: Any,
        after_row_index: int,
        batch_size: int,
        read_context: Mapping[str, Any],
        transport: httpx.BaseTransport | None,
    ) -> Iterator[dict[str, Any]]: ...


class ApiSourceProviderAdapterRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], ApiSourceProviderAdapter]] = {}

    def register(self, connector_key: str, factory: Callable[[], ApiSourceProviderAdapter]) -> None:
        key = str(connector_key or "").strip().lower()
        if not key:
            raise ValueError("API provider connector key is required")
        if key in self._factories:
            raise ValueError(f"API provider adapter is already registered: {key}")
        self._factories[key] = factory

    def create(self, connector_key: str) -> ApiSourceProviderAdapter:
        key = str(connector_key or "").strip().lower()
        try:
            return self._factories[key]()
        except KeyError as exc:
            raise ValueError(f"HTTP provider is not implemented: {key or '<empty>'}") from exc


api_source_provider_adapters = ApiSourceProviderAdapterRegistry()


__all__ = [
    "ApiSourceProviderAdapter",
    "ApiSourceProviderAdapterRegistry",
    "api_source_provider_adapters",
]
