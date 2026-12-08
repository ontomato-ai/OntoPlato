"""PolarDB 连接器 - 支持 PolarDB/MySQL 协议"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Dict, List, Any, Optional
from contextlib import asynccontextmanager

try:
    import aiomysql
    _AIOMYSQL: Any = aiomysql
    AIOMYSQL_AVAILABLE = True
except ImportError:
    aiomysql = None  # type: ignore[assignment, misc]
    _AIOMYSQL = type("AioMysqlPlaceholder", (), {"Pool": type(None)})()
    AIOMYSQL_AVAILABLE = False

from services.connectors.base import BaseConnector, coerce_optional_int, declared_primary_key_from_columns
from app.log_config import get_logger

logger = get_logger(__name__)


class PolarDBConnector(BaseConnector):
    """PolarDB 连接器（兼容 MySQL 协议）

    依赖 aiomysql 包。如未安装，实例化时抛出 ImportError。
    """

    supports_writeback = True

    def __init__(self, config: Dict[str, Any]):
        if not AIOMYSQL_AVAILABLE:
            raise ImportError(
                "aiomysql is required for PolarDBConnector. "
                "Install it with: pip install aiomysql"
            )
        super().__init__(config)
        self._pool: Optional["aiomysql.Pool"] = None
        # ``db`` 是 aiomysql 的连接参数名；库名另外单独保存为 ``self._database`` 供
        # ``TABLE_SCHEMA = %s`` 使用。**不要把 `database` 塞进 _connection_params**：
        # 它是整包传给 ``aiomysql.create_pool(**params)`` 的，会报
        # ``connect() got an unexpected keyword argument 'database'``。
        # 真机历史缺陷（2026-09-21，项目 217 / PolarDB 数据源 275）：此前查询侧读
        # ``self._database``，而该键从来不存在 → KeyError，
        # 表现是"连接测试成功但结构读取失败"。
        self._database: str = str(config.get("database") or "")
        self._connection_params: Dict[str, Any] = {
            "host": config.get("host", "localhost"),
            "port": coerce_optional_int(config.get("port"), 3306) or 3306,
            "user": config.get("user", config.get("username", "root")),
            "password": config.get("password", ""),
            "db": self._database,
            "charset": config.get("charset", "utf8mb4"),
            "connect_timeout": coerce_optional_int(config.get("connect_timeout"), 10) or 10,
            "autocommit": True,
        }

    async def _get_pool(self) -> "aiomysql.Pool":
        """获取连接池"""
        if self._pool is None:
            self._pool = await aiomysql.create_pool(**self._connection_params)
        return self._pool

    async def connect(self) -> bool:
        """测试连接"""
        try:
            pool = await self._get_pool()
            async with pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("SELECT 1")
                    result = await cursor.fetchone()
                    return result is not None
        except Exception as e:
            logger.error(f"PolarDB connection failed: {e}", exc_info=True)
            raise

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        """拉取所有表结构"""
        pool = await self._get_pool()
        schemas = []

        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("""
                    SELECT TABLE_NAME, TABLE_COMMENT, TABLE_TYPE
                    FROM INFORMATION_SCHEMA.TABLES
                    WHERE TABLE_SCHEMA = %s AND TABLE_TYPE IN ('BASE TABLE', 'VIEW')
                    ORDER BY TABLE_NAME
                """, (self._database,))
                tables = await cursor.fetchall()

                for table in tables:
                    schemas.append(await self._fetch_single_table_schema(
                        conn, table["TABLE_NAME"], table["TABLE_COMMENT"], table.get("TABLE_TYPE")
                    ))

        return schemas

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        """拉取单表结构"""
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("""
                    SELECT TABLE_COMMENT, TABLE_TYPE
                    FROM INFORMATION_SCHEMA.TABLES
                    WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                      AND TABLE_TYPE IN ('BASE TABLE', 'VIEW')
                """, (self._database, table_name))
                table_info = await cursor.fetchone()
                if not table_info:
                    return None
                return await self._fetch_single_table_schema(
                    conn, table_name, table_info["TABLE_COMMENT"], table_info.get("TABLE_TYPE")
                )

    async def _fetch_single_table_schema(
        self,
        conn,
        table_name: str,
        table_comment: str,
        table_type: str = "BASE TABLE",
    ) -> Dict[str, Any]:
        # 2026-10-10：视图也是可选来源（TABLE_TYPE IN ('BASE TABLE','VIEW')）。
        # 视图没有统计信息 → 不 COUNT(*)（等于把视图整个跑一遍），行数如实为 None。
        is_view = str(table_type or "").upper() == "VIEW"
        async with conn.cursor(aiomysql.DictCursor) as cursor:
            await cursor.execute("""
                SELECT
                    COLUMN_NAME, DATA_TYPE, COLUMN_TYPE,
                    IS_NULLABLE, COLUMN_KEY, COLUMN_COMMENT,
                    COLUMN_DEFAULT, CHARACTER_MAXIMUM_LENGTH,
                    NUMERIC_PRECISION, NUMERIC_SCALE
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                ORDER BY ORDINAL_POSITION
            """, (self._database, table_name))
            columns = await cursor.fetchall()

            await cursor.execute("""
                SELECT COLUMN_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME,
                       REFERENCED_COLUMN_NAME, CONSTRAINT_NAME
                FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
                WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                  AND REFERENCED_TABLE_NAME IS NOT NULL
            """, (self._database, table_name))
            foreign_keys = await cursor.fetchall()

            # 行数优先取 INFORMATION_SCHEMA 的统计估计（O(1)），
            # 避免大表 COUNT(*) 全表扫描；估计为 0 时回退精确统计。
            await cursor.execute(
                "SELECT TABLE_ROWS FROM INFORMATION_SCHEMA.TABLES "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND TABLE_TYPE = 'BASE TABLE'",
                (self._database, table_name),
            )
            table_stats = await cursor.fetchone()
            estimated = int((table_stats["TABLE_ROWS"] if table_stats else None) or 0)
            if estimated > 0:
                row_count = estimated
            elif is_view:
                row_count = None
            else:
                await cursor.execute(f"SELECT COUNT(*) as cnt FROM `{table_name}`")
                row_count_result = await cursor.fetchone()
                row_count = row_count_result["cnt"] if row_count_result else 0

            formatted_columns = []
            for col in columns:
                formatted_columns.append({
                    "name": col["COLUMN_NAME"],
                    "type": col["COLUMN_TYPE"],
                    "comment": col["COLUMN_COMMENT"] or "",
                    "nullable": col["IS_NULLABLE"] == "YES",
                    "primary_key": col["COLUMN_KEY"] == "PRI",
                    "default": col["COLUMN_DEFAULT"],
                    "max_length": col["CHARACTER_MAXIMUM_LENGTH"],
                    "precision": col["NUMERIC_PRECISION"],
                    "scale": col["NUMERIC_SCALE"],
                })

            formatted_fks = []
            for fk in foreign_keys:
                referenced_schema = fk.get("REFERENCED_TABLE_SCHEMA")
                formatted_fks.append({
                    "column": fk["COLUMN_NAME"],
                    # 被引用表的 schema：跨库外键必须带上（消费方优先读 referenced_table_ref）
                    "referenced_schema": referenced_schema,
                    "referenced_table": fk["REFERENCED_TABLE_NAME"],
                    "referenced_table_ref": (
                        f"{referenced_schema}.{fk['REFERENCED_TABLE_NAME']}"
                        if referenced_schema
                        else fk["REFERENCED_TABLE_NAME"]
                    ),
                    "referenced_column": fk["REFERENCED_COLUMN_NAME"],
                    "constraint_name": fk["CONSTRAINT_NAME"],
                })

            return {
                "table_name": table_name,
                "comment": table_comment or "",
                "columns": formatted_columns,
                # 表级主键：PolarDB/MySQL 的 PK 只反映到列级 COLUMN_KEY='PRI'，必须回填
                # （否则 TableSchema.primary_key 为空，身份就绪给不出 declared）。
                "primary_key": declared_primary_key_from_columns(formatted_columns),
                "foreign_keys": formatted_fks,
                "row_count": row_count,
                "source_object_kind": "view" if is_view else "table",
                "semantic_metadata": {"source_object_kind": "view" if is_view else "table"},
            }

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
        order_by: Optional[str] = None,
        columns: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """预览数据（filters / order_by / columns 由调用方按 schema 白名单构造后透传）"""
        pool = await self._get_pool()
        safe_table = f"`{table_name.replace('`', '``')}`"

        query = f"SELECT {columns or '*'} FROM {safe_table}"
        if filters:
            query += f" WHERE {filters}"
        if order_by:
            query += f" ORDER BY {order_by}"
        query += " LIMIT %s OFFSET %s"

        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute(
                    query,
                    (limit, offset)
                )
                rows = await cursor.fetchall()

                result = []
                for row in rows:
                    formatted = {}
                    for key, value in row.items():
                        if isinstance(value, (bytes, bytearray)):
                            formatted[key] = value.decode("utf-8", errors="replace")
                        elif hasattr(value, "isoformat"):
                            formatted[key] = value.isoformat()
                        else:
                            formatted[key] = value
                    result.append(formatted)
                return result

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        """执行查询"""
        pool = await self._get_pool()
        if "LIMIT" not in query.upper():
            query = f"{query} LIMIT {limit}"

        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute(query, params)
                rows = await cursor.fetchall()
                result = []
                for row in rows:
                    formatted = {}
                    for key, value in row.items():
                        if isinstance(value, (bytes, bytearray)):
                            formatted[key] = value.decode("utf-8", errors="replace")
                        elif hasattr(value, "isoformat"):
                            formatted[key] = value.isoformat()
                        else:
                            formatted[key] = value
                    result.append(formatted)
                return result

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

    async def get_table_stats(self, table_name: str) -> Dict[str, Any]:
        """获取表统计信息"""
        pool = await self._get_pool()
        safe_table = f"`{table_name.replace('`', '``')}`"

        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute(f"SELECT COUNT(*) as cnt FROM {safe_table}")
                total_rows = (await cursor.fetchone())["cnt"] or 0
                await cursor.execute(f"SHOW INDEX FROM {safe_table}")
                indexes = await cursor.fetchall()
                await cursor.execute(f"SELECT * FROM {safe_table} LIMIT 1")
                columns = [d[0] for d in cursor.description]

                column_stats = {}
                for col in columns:
                    await cursor.execute(f"""
                        SELECT
                            COUNT(*) as total,
                            SUM(CASE WHEN `{col}` IS NULL THEN 1 ELSE 0 END) as nulls,
                            COUNT(DISTINCT `{col}`) as uniques
                        FROM {safe_table}
                    """)
                    stats = await cursor.fetchone()
                    column_stats[col] = {
                        "total": stats["total"],
                        "null_count": stats["nulls"],
                        "null_rate": stats["nulls"] / stats["total"] if stats["total"] > 0 else 0,
                        "unique_count": stats["uniques"],
                        "unique_rate": stats["uniques"] / stats["total"] if stats["total"] > 0 else 0,
                    }

                return {"total_rows": total_rows, "indexes": indexes, "column_stats": column_stats}

    async def test_query(self, query: str) -> Dict[str, Any]:
        """测试查询"""
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            async with conn.cursor() as cursor:
                try:
                    await cursor.execute(f"EXPLAIN {query}")
                    return {"valid": True, "explain": await cursor.fetchall()}
                except Exception as e:
                    return {"valid": False, "error": str(e)}

    async def close(self):
        """关闭连接池"""
        if self._pool:
            self._pool.close()
            await self._pool.wait_closed()
            self._pool = None

    async def __aenter__(self):
        await self._get_pool()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
