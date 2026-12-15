"""MySQL 连接器 - HARD 节点"""
from typing import Dict, List, Any, Optional
import aiomysql
from services.connectors.base import BaseConnector, coerce_optional_int, declared_primary_key_from_columns
from app.log_config import get_logger

logger = get_logger(__name__)


class MySQLConnector(BaseConnector):
    """MySQL 连接器（HARD 节点）

    确定性逻辑，无 LLM 介入。直接从 INFORMATION_SCHEMA 读取元数据。

    接口签名兼容 connector_manager.BaseConnector：
    - connect() -> bool
    - fetch_schemas() -> List[Dict]
    - preview_data(table_name, limit, offset) -> List[Dict]
    - execute_query(query, params, limit) -> List[Dict]
    - close()
    """

    supports_writeback = True

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._pool: Optional["aiomysql.Pool"] = None
        self._connection_params: Dict[str, Any] = {
            "host": config.get("host", "localhost"),
            "port": coerce_optional_int(config.get("port"), 3306) or 3306,
            "user": config.get("user", config.get("username", "root")),
            "password": config.get("password", ""),
            "db": config.get("database", ""),
            "charset": config.get("charset", "utf8mb4"),
            "connect_timeout": coerce_optional_int(config.get("connect_timeout"), 10) or 10,
            "autocommit": True,
        }

    async def connect(self) -> bool:
        try:
            pool = await self._get_pool()
            async with pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("SELECT 1")
                    return (await cursor.fetchone()) is not None
        except Exception:
            raise

    async def _get_pool(self) -> "aiomysql.Pool":
        if self._pool is None:
            self._pool = await aiomysql.create_pool(**self._connection_params)
        return self._pool

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        schemas = []
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                db = self._connection_params["db"]
                # 2026-10-10：**视图也是可选来源**（原来只取 BASE TABLE）。
                # 视图没有 PK 约束，身份由列级唯一性（样本校验）确定，与无主键表同一条路。
                await cursor.execute(
                    "SELECT TABLE_NAME, TABLE_COMMENT, TABLE_ROWS, TABLE_TYPE FROM INFORMATION_SCHEMA.TABLES "
                    "WHERE TABLE_SCHEMA = %s AND TABLE_TYPE IN ('BASE TABLE', 'VIEW') ORDER BY TABLE_NAME",
                    (db,)
                )
                for table in await cursor.fetchall():
                    table_name = table["TABLE_NAME"]
                    is_view = str(table.get("TABLE_TYPE") or "").upper() == "VIEW"
                    columns, foreign_keys = await self._fetch_table_details(cursor, db, table_name)
                    # 行数优先取 INFORMATION_SCHEMA 的统计估计（O(1)），
                    # 避免大表 COUNT(*) 全表扫描；估计为 0 时回退精确统计。
                    # 视图没有统计信息 → 不 COUNT(*)（等于把视图整个跑一遍），如实给 None。
                    estimated = int(table.get("TABLE_ROWS") or 0)
                    if estimated > 0:
                        row_count = estimated
                    elif is_view:
                        row_count = None
                    else:
                        safe = f"`{table_name.replace('`', '``')}`"
                        await cursor.execute(f"SELECT COUNT(*) as cnt FROM {safe}")
                        row_count = (await cursor.fetchone())["cnt"] or 0
                    schemas.append({
                        "table_name": table_name,
                        "comment": table.get("TABLE_COMMENT") or "",
                        "columns": columns,
                        # 表级主键：MySQL 的 PK 在 INFORMATION_SCHEMA 里只反映到列级 COLUMN_KEY='PRI'，
                        # 这里必须显式回填，否则 TableSchema.primary_key 为空（见 base.declared_primary_key_from_columns）。
                        "primary_key": declared_primary_key_from_columns(columns),
                        "foreign_keys": foreign_keys,
                        "row_count": row_count,
                        "source_object_kind": "view" if is_view else "table",
                    })
        return schemas

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        for s in schemas:
            if s["table_name"] == table_name:
                return s
        return None

    async def _fetch_table_details(self, cursor, db: str, table_name: str):
        await cursor.execute(
            "SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, IS_NULLABLE, COLUMN_KEY, "
            "COLUMN_COMMENT, COLUMN_DEFAULT, CHARACTER_MAXIMUM_LENGTH, "
            "NUMERIC_PRECISION, NUMERIC_SCALE FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
            (db, table_name)
        )
        columns = [{
            "name": c["COLUMN_NAME"],
            "type": c["COLUMN_TYPE"],
            "comment": c["COLUMN_COMMENT"] or "",
            "nullable": c["IS_NULLABLE"] == "YES",
            "primary_key": c["COLUMN_KEY"] == "PRI",
            "default": c["COLUMN_DEFAULT"],
            "max_length": c["CHARACTER_MAXIMUM_LENGTH"],
            "precision": c["NUMERIC_PRECISION"],
            "scale": c["NUMERIC_SCALE"],
        } for c in await cursor.fetchall()]

        await cursor.execute(
            "SELECT COLUMN_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, "
            "REFERENCED_COLUMN_NAME, CONSTRAINT_NAME "
            "FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
            "AND REFERENCED_TABLE_NAME IS NOT NULL",
            (db, table_name)
        )
        foreign_keys = [{
            "column": f["COLUMN_NAME"],
            # 被引用表的 schema：跨库外键必须带上，否则平台只拿到裸表名
            # （消费方优先读 referenced_table_ref，见 services/source_relationship_facts.py）
            "referenced_schema": f["REFERENCED_TABLE_SCHEMA"],
            "referenced_table": f["REFERENCED_TABLE_NAME"],
            "referenced_table_ref": (
                f"{f['REFERENCED_TABLE_SCHEMA']}.{f['REFERENCED_TABLE_NAME']}"
                if f["REFERENCED_TABLE_SCHEMA"]
                else f["REFERENCED_TABLE_NAME"]
            ),
            "referenced_column": f["REFERENCED_COLUMN_NAME"],
            "constraint_name": f["CONSTRAINT_NAME"],
        } for f in await cursor.fetchall()]

        return columns, foreign_keys

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
        order_by: Optional[str] = None,
        columns: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        safe = f"`{table_name.replace('`', '``')}`"
        # filters / order_by / columns 都是调用方（SourceDataReader）按 schema 白名单构造好的片段，
        # 这里只透传：受控下推，不做二次解析（构造与校验见 services/connectors/source_sampling_sql.py）。
        query = f"SELECT {columns or '*'} FROM {safe}"
        if filters:
            query += f" WHERE {filters}"
        if order_by:
            query += f" ORDER BY {order_by}"
        query += " LIMIT %s OFFSET %s"
        
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute(query, (limit, offset))
                return [self._format_row(r) for r in await cursor.fetchall()]

    def _format_row(self, row: Dict) -> Dict[str, Any]:
        result = {}
        for k, v in row.items():
            if isinstance(v, (bytes, bytearray)):
                result[k] = v.decode("utf-8", errors="replace")
            elif hasattr(v, "isoformat"):
                result[k] = v.isoformat()
            else:
                result[k] = v
        return result

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        if "LIMIT" not in query.upper():
            query = f"{query} LIMIT {limit}"
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute(query, params)
                return [self._format_row(r) for r in await cursor.fetchall()]

    async def write_rows(
        self,
        table_name: str,
        rows: List[Dict[str, Any]],
        *,
        mode: str = "append",
    ) -> Dict[str, Any]:
        normalized_mode = str(mode or "append").strip().lower()
        if normalized_mode not in {"append", "replace"}:
            raise ValueError("写回方式只能是追加或替换")
        pool = await self._get_pool()
        safe_parts = [f"`{part.replace('`', '``')}`" for part in str(table_name).split(".") if part]
        if not safe_parts:
            raise ValueError("目标表名称不能为空")
        safe_table = ".".join(safe_parts)
        normalized_rows = [dict(row) for row in rows]
        columns: list[str] = []
        seen: set[str] = set()
        for row in normalized_rows:
            for key in row:
                name = str(key)
                if name not in seen:
                    columns.append(name)
                    seen.add(name)
        async with pool.acquire() as conn:
            try:
                await conn.begin()
                async with conn.cursor() as cursor:
                    if normalized_mode == "replace":
                        await cursor.execute(f"DELETE FROM {safe_table}")
                    if normalized_rows and columns:
                        safe_columns = ", ".join(f"`{column.replace('`', '``')}`" for column in columns)
                        placeholders = ", ".join("%s" for _ in columns)
                        statement = f"INSERT INTO {safe_table} ({safe_columns}) VALUES ({placeholders})"
                        await cursor.executemany(
                            statement,
                            [tuple(row.get(column) for column in columns) for row in normalized_rows],
                        )
                await conn.commit()
            except Exception:
                await conn.rollback()
                raise
        return {"inserted_count": len(normalized_rows), "replaced": normalized_mode == "replace"}

    async def write_tables(
        self,
        tables: List[Dict[str, Any]],
        *,
        mode: str = "append",
    ) -> Dict[str, Any]:
        normalized_mode = str(mode or "append").strip().lower()
        if normalized_mode not in {"append", "replace"}:
            raise ValueError("写回方式只能是追加或替换")
        pool = await self._get_pool()
        total = 0
        async with pool.acquire() as conn:
            try:
                await conn.begin()
                async with conn.cursor() as cursor:
                    for item in tables:
                        table_name = str(item.get("table_name") or "")
                        safe_parts = [f"`{part.replace('`', '``')}`" for part in table_name.split(".") if part]
                        if not safe_parts:
                            raise ValueError("目标表名称不能为空")
                        safe_table = ".".join(safe_parts)
                        normalized_rows = [dict(row) for row in item.get("rows") or []]
                        if normalized_mode == "replace":
                            await cursor.execute(f"DELETE FROM {safe_table}")
                        columns: list[str] = []
                        seen: set[str] = set()
                        for row in normalized_rows:
                            for key in row:
                                name = str(key)
                                if name not in seen:
                                    columns.append(name)
                                    seen.add(name)
                        if not normalized_rows or not columns:
                            continue
                        safe_columns = ", ".join(f"`{column.replace('`', '``')}`" for column in columns)
                        placeholders = ", ".join("%s" for _ in columns)
                        statement = f"INSERT INTO {safe_table} ({safe_columns}) VALUES ({placeholders})"
                        await cursor.executemany(
                            statement,
                            [tuple(row.get(column) for column in columns) for row in normalized_rows],
                        )
                        total += len(normalized_rows)
                await conn.commit()
            except Exception:
                await conn.rollback()
                raise
        return {"inserted_count": total, "replaced": normalized_mode == "replace", "table_count": len(tables)}

    async def close(self):
        if self._pool:
            self._pool.close()
            await self._pool.wait_closed()
            self._pool = None
