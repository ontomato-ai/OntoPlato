"""Connection parsing and probe entrypoints for a custom target plugin."""
from __future__ import annotations

from typing import Any


def connection_params(target: dict[str, Any]) -> dict[str, Any]:
    """Merge endpoint, public config and decrypted auth_config here."""
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    auth = target.get("auth_config") if isinstance(target.get("auth_config"), dict) else {}
    return {**config, **auth, "endpoint": str(target.get("endpoint") or "")}


def test_connection(target: dict[str, Any]) -> dict[str, Any]:
    """Open and close a real connection without changing target data."""
    del target
    raise NotImplementedError("请实现只读连接探测后再启用本插件")
