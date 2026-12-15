"""Versioned registry for API source providers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from .contracts import SourceCapability


@dataclass(frozen=True)
class RegisteredProvider:
    provider: Any = None
    factory: Optional[Callable[[Mapping[str, Any]], Any]] = None
    metadata: Mapping[str, Any] = None

    @property
    def key(self) -> str:
        if self.provider is not None:
            return str(self.provider.key)
        return str((self.metadata or {}).get("provider_key") or "")

    @property
    def version(self) -> str:
        if self.provider is not None:
            return str(self.provider.version)
        return str((self.metadata or {}).get("provider_version") or "")

    def supports(self, capability: SourceCapability | str) -> bool:
        expected = capability.value if isinstance(capability, SourceCapability) else str(capability)
        declared = (self.metadata or {}).get("capabilities")
        if declared is not None:
            return any(
                (item.value if isinstance(item, SourceCapability) else str(item)) == expected
                for item in declared
            )
        return any(
            (item.value if isinstance(item, SourceCapability) else str(item)) == expected
            for item in self.provider.capabilities
        )

    def __getattr__(self, name: str) -> Any:
        if self.provider is None and self.metadata and name in self.metadata:
            return self.metadata[name]
        return getattr(self.provider, name)

    def create(self, config: Mapping[str, Any] | None = None) -> Any:
        if self.factory is not None:
            return self.factory(dict(config or {}))
        if self.provider is None:
            raise LookupError(f"provider {self.key}@{self.version} has no runtime factory")
        return self.provider


class ApiSourceProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[tuple[str, str], RegisteredProvider] = {}

    def register(self, provider: Any) -> RegisteredProvider:
        key = (str(provider.key).strip().lower(), str(provider.version).strip())
        if not all(key):
            raise ValueError("provider key and version are required")
        if key in self._providers:
            raise ValueError(f"provider {key[0]}@{key[1]} is already registered")
        registered = RegisteredProvider(provider)
        self._providers[key] = registered
        return registered

    def register_factory(
        self,
        *,
        key: str,
        version: str,
        factory: Callable[[Mapping[str, Any]], Any],
        metadata: Mapping[str, Any] | None = None,
    ) -> RegisteredProvider:
        lookup = (str(key).strip().lower(), str(version).strip())
        if not all(lookup):
            raise ValueError("provider key and version are required")
        if lookup in self._providers:
            raise ValueError(f"provider {lookup[0]}@{lookup[1]} is already registered")
        values = {
            "provider_key": lookup[0],
            "provider_version": lookup[1],
            **dict(metadata or {}),
        }
        registered = RegisteredProvider(factory=factory, metadata=values)
        self._providers[lookup] = registered
        return registered

    def require(self, key: str, version: str) -> RegisteredProvider:
        lookup = (str(key).strip().lower(), str(version).strip())
        try:
            return self._providers[lookup]
        except KeyError as exc:
            raise LookupError(f"provider {lookup[0]}@{lookup[1]} is not registered") from exc

    def create(
        self,
        key: str,
        config: Mapping[str, Any] | None = None,
        *,
        version: str | None = None,
    ) -> Any:
        normalized_key = str(key or "").strip().lower()
        if not normalized_key:
            raise LookupError("API source provider key is required")
        if version is not None:
            registered = self.require(normalized_key, str(version))
        else:
            registered = self._latest_registered(normalized_key)
        return registered.create(config)

    def latest_version(self, key: str) -> str:
        """Return the version used when ``create`` omits an explicit version."""

        return self._latest_registered(str(key or "").strip().lower()).version

    def _latest_registered(self, normalized_key: str) -> RegisteredProvider:
        candidates = [
            item
            for (candidate_key, _candidate_version), item in self._providers.items()
            if candidate_key == normalized_key
        ]
        if not candidates:
            raise LookupError(f"provider {normalized_key} is not registered")
        return sorted(candidates, key=lambda item: item.version)[-1]

    def list_metadata(self) -> list[dict[str, Any]]:
        items = []
        for registered in sorted(
            self._providers.values(),
            key=lambda item: (item.key, item.version),
        ):
            metadata = dict(registered.metadata or {})
            metadata.setdefault("provider_key", registered.key)
            metadata.setdefault("provider_version", registered.version)
            if "capabilities" not in metadata and registered.provider is not None:
                metadata["capabilities"] = [
                    item.value if isinstance(item, SourceCapability) else str(item)
                    for item in (registered.provider.capabilities or [])
                ]
            items.append(metadata)
        return items


__all__ = ["ApiSourceProviderRegistry", "RegisteredProvider"]
