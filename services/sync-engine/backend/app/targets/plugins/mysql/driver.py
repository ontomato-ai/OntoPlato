"""MySQL driver loading and target connection helpers."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


def mysql_connection_params(target: dict[str, Any], *, include_database: bool = True) -> dict[str, Any]:
    endpoint = str(target.get("endpoint") or "")
    parsed = urlparse(endpoint if "://" in endpoint else f"mysql://{endpoint}")
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    auth = target.get("auth_config") if isinstance(target.get("auth_config"), dict) else {}
    merged = {**config, **auth}
    database = merged.get("database") or parsed.path.strip("/")
    params: dict[str, Any] = {
        "host": parsed.hostname or merged.get("host") or "127.0.0.1",
        "port": int(parsed.port or merged.get("port") or 3306),
        "user": merged.get("username") or merged.get("user") or parsed.username or "",
        "password": merged.get("password") or merged.get("pwd") or parsed.password or "",
        "charset": "utf8mb4",
        "autocommit": False,
    }
    if include_database and database:
        params["database"] = database
    if merged.get("unix_socket"):
        params["unix_socket"] = str(merged["unix_socket"])
        params.pop("host", None)
        params.pop("port", None)
    if merged.get("ssl"):
        params["ssl"] = merged["ssl"] if isinstance(merged["ssl"], dict) else {}
    return params


def connect_mysql(target: dict[str, Any]):
    import pymysql

    return pymysql.connect(**mysql_connection_params(target))


def test_mysql_connection(target: dict[str, Any]) -> dict[str, Any]:
    connection = connect_mysql(target)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return {"status": "success", "target_type": "mysql"}
    finally:
        connection.close()


__all__ = ["connect_mysql", "mysql_connection_params", "test_mysql_connection"]
