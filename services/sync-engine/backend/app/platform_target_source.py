"""Auto target from the current OntoPlato domain's configured data source.

Data sync targets normally need host/port/db/user/password. In the fused deployment the
platform already stores these in ``business_config.dataAdapterConnections`` (or
``multiDataSource.dataSources``) for the domain; read them from the shared PostgreSQL so
adding a database target is zero-touch. Secrets stay server-side and are never returned
by the candidate listing.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Optional
from urllib.parse import unquote

from psycopg.rows import dict_row

logger = logging.getLogger(__name__)


def _jdbc_connection(adapter_type: str, connection: Any) -> Optional[dict]:
    if not isinstance(connection, dict):
        return None
    url = str(connection.get("url") or connection.get("jdbcUrl") or "").strip()
    user = str(connection.get("user") or connection.get("username") or "").strip()
    password = str(connection.get("password") or "")
    if not url:
        return None
    raw = url[5:] if url.lower().startswith("jdbc:") else url
    if "://" not in raw:
        return None
    scheme, rest = raw.split("://", 1)
    host_port, _, tail = rest.partition("/")
    database = unquote(tail.split("?", 1)[0].strip()) if tail else ""
    host, _, port = host_port.rpartition(":")
    if not host:
        host, port = host_port, ""
    kind = str(adapter_type or scheme).lower()
    if kind in {"postgres", "postgresql", "pg"}:
        kind = "postgresql"
        port = port or "5432"
    elif kind in {"mysql", "mariadb"}:
        kind = "mysql"
        port = port or "3306"
    if not port.isdigit() or not 0 < int(port) <= 65535 or "@" in host:
        return None
    if kind not in {"postgresql", "mysql"} or not host or not database:
        return None
    return {"target_type": kind, "host": host, "port": int(port or ("5432" if kind == "postgresql" else "3306")),
            "database": database, "schema": "public" if kind == "postgresql" else "", "username": user, "password": password}


def platform_datasource_candidates(project_id: int, target_type: str = "") -> list[dict]:
    from . import main

    if main.is_native_target_project(project_id):
        return []
    platform_url = str(getattr(main.settings, "PLATFORM_DATABASE_URL", "") or "").strip()
    source_url = str(main.settings.DATA_SYNC_SOURCE_DATABASE_URL or "").strip()
    if not platform_url or not source_url:
        raise RuntimeError("Platform target discovery is not configured")
    import psycopg

    with psycopg.connect(source_url, row_factory=dict_row) as source:
        row = source.execute("select config from projects where id=%s", (int(project_id),)).fetchone()
    if not row:
        return []
    config = row["config"] if isinstance(row.get("config"), dict) else json.loads(row.get("config") or "{}")
    domain_id = str((config or {}).get("platform_domain_id") or "").strip()
    if not domain_id:
        return []
    with psycopg.connect(platform_url, row_factory=dict_row) as platform:
        row = platform.execute("select content::text as content from business_config where id=%s", (domain_id,)).fetchone()
    if not row:
        return []
    content = json.loads(row["content"] or "{}")
    return _configured_candidates(content, target_type)


def _configured_candidates(content: dict, target_type: str = "") -> list[dict]:
    candidates: list[dict] = []
    mode = str(content.get("dataAdapter") or "").strip().lower()
    multi = content.get("multiDataSource") if isinstance(content.get("multiDataSource"), dict) else {}
    if mode == "multi":
        if not isinstance(multi.get("dataSources"), list):
            return []
        for item in multi["dataSources"]:
            if not isinstance(item, dict) or item.get("readOnly") or item.get("builtin") or not item.get("id"):
                continue
            adapter = str(item.get("adapterType") or "").strip().lower()
            parsed = _jdbc_connection(adapter, item.get("connection"))
            if not parsed:
                continue
            parsed.update({"source_id": f"multi:{item['id']}", "label": str(item.get("label") or item.get("id") or parsed["database"]), "adapter": adapter})
            candidates.append(parsed)
    else:
        connections = content.get("dataAdapterConnections") if isinstance(content.get("dataAdapterConnections"), dict) else {}
        parsed = _jdbc_connection(mode, connections.get(mode)) if mode else None
        if parsed:
            parsed.update({"source_id": f"adapter:{parsed['target_type']}",
                           "label": f"{mode} · {parsed['database']}", "adapter": mode})
            candidates.append(parsed)
    wanted = str(target_type or "").strip().lower()
    if wanted:
        alias = {"postgres": "postgresql", "pg": "postgresql"}.get(wanted, wanted)
        candidates = [c for c in candidates if c["target_type"] == alias]
    if len({c["source_id"] for c in candidates}) != len(candidates):
        raise ValueError("Duplicate platform source identifier")
    # Order candidates for display only. Selection never depends on the first row.
    local_aliases = {"localhost", "127.0.0.1", "0.0.0.0", "postgres", "mysql", "host.docker.internal"}
    candidates.sort(key=lambda c: (0 if c["host"].lower() not in local_aliases else 1, c.get("label") or ""))
    return candidates


def _protected(candidate: dict) -> bool:
    value = candidate.get("password") or ""
    return value.startswith("enc:v1:") or value == "******"


def platform_candidate_key(project_id: int, candidate: dict) -> str:
    """Bind the selection to one project and destination, not to credentials or list order."""
    identity = [int(project_id)] + [candidate[k] for k in (
        "source_id", "target_type", "host", "port", "database", "schema", "label",
    )]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def public_platform_datasources(project_id: int, target_type: str = "") -> dict:
    candidates = platform_datasource_candidates(project_id, target_type)
    public = [{k: c[k] for k in ("source_id", "label", "target_type", "host", "port", "database", "schema", "username")}
              for c in candidates if not _protected(c)]
    for item in public:
        item["candidate_key"] = platform_candidate_key(project_id, item)
    return {"available": bool(public), "candidates": public, "items": public, "total": len(public),
            "protected_count": len(candidates) - len(public)}


def apply_platform_datasource(project_id: int, target_type: str, endpoint: str, config: Any, auth_config: Any) -> tuple[str, dict, dict]:
    config = dict(config or {})
    auth_config = dict(auth_config or {})
    if not config.get("use_platform_datasource"):
        return endpoint, config, auth_config
    candidates = platform_datasource_candidates(project_id, target_type)
    wanted = str(config.get("platform_source_id") or "").strip()
    chosen = next((c for c in candidates if c["source_id"] == wanted), None) if wanted else (candidates[0] if len(candidates) == 1 else None)
    if chosen is None or _protected(chosen):
        raise ValueError("当前平台域没有可用的数据源配置，请先在平台设置中配置数据适配器")
    expected = config.pop("expected_candidate_key", None)
    if expected is not None and expected != platform_candidate_key(project_id, chosen):
        raise ValueError("平台目标已变化，请刷新后重新选择")
    endpoint = f"{chosen['host']}:{chosen['port']}"
    config.update({"host": chosen["host"], "port": chosen["port"], "database": chosen["database"], "schema": chosen["schema"],
                   "use_platform_datasource": True, "platform_source_id": chosen["source_id"],
                   "platform_candidate_key": platform_candidate_key(project_id, chosen)})
    auth_config.update({"username": chosen["username"], "user": chosen["username"], "password": chosen["password"]})
    return endpoint, config, auth_config
