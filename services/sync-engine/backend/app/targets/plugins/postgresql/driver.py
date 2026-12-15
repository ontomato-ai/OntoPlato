"""PostgreSQL driver loading and target connection helpers."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


def postgresql_connection_params(target: dict[str, Any]) -> dict[str, Any]:
    endpoint = str(target.get("endpoint") or "")
    parsed = urlparse(endpoint if "://" in endpoint else f"postgresql://{endpoint}")
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    auth = target.get("auth_config") if isinstance(target.get("auth_config"), dict) else {}
    merged = {**config, **auth}
    params: dict[str, Any] = {
        "host": parsed.hostname or merged.get("host") or "127.0.0.1",
        "port": int(parsed.port or merged.get("port") or 5432),
        "dbname": merged.get("database") or parsed.path.strip("/"),
        "user": merged.get("username") or merged.get("user") or parsed.username or "",
        "password": merged.get("password") or merged.get("pwd") or parsed.password or "",
    }
    sslmode = merged.get("sslmode")
    if sslmode:
        params["sslmode"] = str(sslmode)
    return params


def connect_postgresql(target: dict[str, Any]):
    import psycopg

    return psycopg.connect(**postgresql_connection_params(target))


def test_postgresql_connection(target: dict[str, Any]) -> dict[str, Any]:
    connection = connect_postgresql(target)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return {"status": "success", "target_type": "postgresql"}
    finally:
        connection.close()


__all__ = ["connect_postgresql", "postgresql_connection_params", "test_postgresql_connection"]
