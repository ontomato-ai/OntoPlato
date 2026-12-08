"""Select source readers by immutable connector identity."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any


class SourceReaderRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._storage: dict[str, Callable[[dict[str, Any]], Any]] = {}

    def register(self, connector_key: str, factory: Callable[[dict[str, Any]], Any]) -> None:
        key = str(connector_key or "").strip().lower()
        if not key:
            raise ValueError("connector key is required")
        if key in self._connectors:
            raise ValueError(f"source reader is already registered: {key}")
        self._connectors[key] = factory

    def register_storage(self, storage: str, factory: Callable[[dict[str, Any]], Any]) -> None:
        key = str(storage or "").strip().lower()
        if not key:
            raise ValueError("storage key is required")
        if key in self._storage:
            raise ValueError(f"source storage reader is already registered: {key}")
        self._storage[key] = factory

    def register_legacy_storage(self, storage: str, factory: Callable[[dict[str, Any]], Any]) -> None:
        self.register_storage(storage, factory)

    def create(self, scan: dict[str, Any]):
        source_ref = scan.get("source_ref") if isinstance(scan.get("source_ref"), dict) else {}
        connector_key = str(source_ref.get("connector_key") or scan.get("connector_key") or "").strip().lower()
        if connector_key and connector_key in self._connectors:
            return self._connectors[connector_key](scan)
        storage = str(scan.get("storage") or "").strip().lower()
        if storage in self._storage:
            return self._storage[storage](scan)
        raise ValueError(
            "未注册来源读取器："
            f"connector={connector_key or '<empty>'}, storage={storage or '<empty>'}"
        )


__all__ = ["SourceReaderRegistry"]
