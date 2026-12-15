"""原生 CDC 能力探测（对在线数据源执行只读检查）。

探测只做**只读**验证，不修改源库：
- MySQL：确认 log_bin=ON、binlog_format=ROW、binlog_row_image=FULL、账号有
  REPLICATION SLAVE/CLIENT 权限，并读出当前 binlog 位置。
- PostgreSQL：确认 wal_level=logical、账号具备 REPLICATION 权限。
- 达梦/其他：如实标注「原生 CDC 未支持」，由游标轮询兜底。

探测结果传给 ``services.source_capabilities.certify_native_cdc`` 做纯函数认证。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from app.log_config import get_logger
from services.source_capabilities import NATIVE_CDC_CONNECTORS, normalize_database_type

logger = get_logger(__name__)


async def probe_native_cdc(
    connector_type: str,
    config: Dict[str, Any],
    tables: Optional[list] = None,
) -> Dict[str, Any]:
    """按连接器类型探测原生 CDC 能力，返回 probe 事实字典。

    ``tables``：认证时选中的监测表名列表，用于探测每张表的 REPLICA IDENTITY
    （PostgreSQL 完整前镜像依赖 ``REPLICA IDENTITY FULL``）。
    """
    normalized = normalize_database_type(connector_type)
    if normalized in {"mysql", "polardb"}:
        return await _probe_mysql(config)
    if normalized == "postgresql":
        return await _probe_postgres(config, tables=tables or [])
    # 走到这里的都只有游标轮询兜底（oracle / sqlserver / dm 等）：文案既是给用户的说明，
    # 也是认证接口的错误正文，保持「暂不支持原生 CDC」这一既有口径。
    return {
        "available": False,
        "blocked_reason": f"{normalized or 'unknown'} 暂不支持原生 CDC，将回退游标轮询",
        "connector_type": normalized,
        "native_cdc_supported_connectors": sorted(NATIVE_CDC_CONNECTORS),
    }


async def _probe_mysql(config: Dict[str, Any]) -> Dict[str, Any]:
    import aiomysql

    host = config.get("host") or "localhost"
    port = int(config.get("port") or 3306)
    user = config.get("user") or config.get("username") or ""
    password = config.get("password") or ""
    database = config.get("database") or ""

    base = {
        "connector_type": "mysql",
        "available": False,
    }
    conn = None
    try:
        conn = await aiomysql.connect(host=host, port=port, user=user, password=password, db=database, autocommit=True)
    except Exception as exc:
        base["blocked_reason"] = f"无法连接数据库执行原生 CDC 探测: {exc}"
        return base

    try:
        async with conn.cursor(aiomysql.DictCursor) as cursor:
            log_bin = await _mysql_variable(cursor, "log_bin")
            binlog_format = await _mysql_variable(cursor, "binlog_format")
            row_image = await _mysql_variable(cursor, "binlog_row_image")
            if log_bin not in {"ON", "1", "on"}:
                base["blocked_reason"] = "MySQL 未开启 binlog（log_bin=OFF）"
                return base
            if (binlog_format or "").upper() != "ROW":
                base["blocked_reason"] = f"MySQL binlog_format={binlog_format}，需为 ROW"
                return base
            base["binlog_format"] = "ROW"
            base["binlog_row_image"] = (row_image or "").upper()
            base["log_bin"] = True

            granted = False
            try:
                await cursor.execute("SHOW GRANTS FOR CURRENT_USER()")
                for row in await cursor.fetchall():
                    grant_text = " ".join(str(v) for v in row.values())
                    if "REPLICATION SLAVE" in grant_text or "REPLICATION CLIENT" in grant_text:
                        granted = True
            except Exception:
                granted = False
            base["replication_granted"] = granted
            if not granted:
                base["blocked_reason"] = "数据库账号缺少 REPLICATION SLAVE / REPLICATION CLIENT 权限"
                return base

            # 读出当前 binlog 位置，作为认证后首个检查点。
            try:
                await cursor.execute("SHOW BINARY LOG STATUS")
                status = await cursor.fetchone()
                if status:
                    base["log_file"] = status.get("File") or status.get("Log_name")
                    base["log_pos"] = int(status.get("Position") or status.get("Pos") or 0)
            except Exception:
                pass

            base["available"] = True
            return base
    finally:
        try:
            conn.close()
        except Exception:
            pass


async def _mysql_variable(cursor: Any, name: str) -> Optional[str]:
    await cursor.execute("SHOW VARIABLES LIKE %s", (name,))
    row = await cursor.fetchone()
    if not row:
        return None
    if isinstance(row, dict):
        return row.get("Value")
    return row[1] if len(row) > 1 else None


async def _probe_postgres(config: Dict[str, Any], tables: Optional[list] = None) -> Dict[str, Any]:
    import asyncpg

    host = config.get("host") or "localhost"
    port = int(config.get("port") or 5432)
    user = config.get("user") or config.get("username") or ""
    password = config.get("password") or ""
    database = config.get("database") or "postgres"
    schema = config.get("schema") or "public"

    base = {
        "connector_type": "postgresql",
        "available": False,
    }
    conn = None
    try:
        conn = await asyncpg.connect(host=host, port=port, user=user, password=password, database=database)
    except Exception as exc:
        base["blocked_reason"] = f"无法连接数据库执行原生 CDC 探测: {exc}"
        return base

    try:
        wal_level = await conn.fetchval("SHOW wal_level")
        base["wal_level"] = str(wal_level or "")
        if base["wal_level"] != "logical":
            base["blocked_reason"] = f"PostgreSQL wal_level={wal_level}，需为 logical"
            return base
        try:
            granted = await conn.fetchval("SELECT rolreplication OR rolsuper FROM pg_roles WHERE rolname = current_user")
        except Exception:
            granted = False
        base["replication_granted"] = bool(granted)
        if not granted:
            base["blocked_reason"] = "PostgreSQL 账号需具备 REPLICATION 权限（或超级用户）"
            return base
        base["slot_plugin"] = "pgoutput"
        base["publication"] = f"datagov_pub_{database}"
        base["schema"] = schema
        # 探测每张监测表的 REPLICA IDENTITY：pgoutput 的 UPDATE 前镜像/DELETE 非主键
        # 列只有在 REPLICA IDENTITY FULL 时才是完整行。这里只做事实采集，不阻断认证；
        # 由 certify_native_cdc 生成 warning 提示用户补齐前镜像。
        base["replica_identity"] = await _probe_pg_replica_identity(conn, schema, tables or [])
        base["available"] = True
        return base
    finally:
        try:
            await conn.close()
        except Exception:
            pass


async def _probe_pg_replica_identity(conn: Any, schema: str, tables: list) -> Dict[str, str]:
    """读取各表 REPLICA IDENTITY：full / index / default / nothing。"""
    result: Dict[str, str] = {}
    if not tables:
        return result
    # relreplident: 'd'=default, 'n'=nothing, 'f'=full, 'i'=index
    identity_map = {"d": "default", "n": "nothing", "f": "full", "i": "index"}
    for table in tables:
        try:
            row = await conn.fetchrow(
                "SELECT c.relreplident FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = $1 AND c.relname = $2",
                schema,
                table,
            )
            raw = row["relreplident"] if row else "d"
            # asyncpg 把 "char" 类型（pg_class.relreplident）返回为 bytes，需先解码。
            if isinstance(raw, (bytes, bytearray)):
                raw = bytes(raw).decode("ascii", errors="replace")
            relreplident = str(raw)[:1]
            result[table] = identity_map.get(relreplident, "default")
        except Exception:
            # 表可能不存在或跨 schema，缺失时按 default 处理（无法确认完整前镜像）。
            result[table] = "default"
    return result
