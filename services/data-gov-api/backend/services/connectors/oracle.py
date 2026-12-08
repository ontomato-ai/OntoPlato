"""Oracle 连接器 - HARD 节点"""
from typing import Dict, List, Any, Optional
import oracledb
from services.connectors.base import BaseConnector, declared_primary_key_from_columns
from app.log_config import get_logger

logger = get_logger(__name__)


class OracleConnector(BaseConnector):
    """Oracle 连接器（HARD 节点）

    使用 oracledb thin mode（无需 Oracle Client），
    从 ALL_TAB_COLUMNS / ALL_CONSTRAINTS 读取元数据。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._pool: Optional["oracledb.AsyncConnectionPool"] = None
        host = self.config.get("host", "localhost")
        port = self.config.get("port", 1521)
        svc = self.config.get("service_name", self.config.get("database", "XE"))
        self._dsn = f"{host}:{port}/{svc}"

    async def connect(self) -> bool:
        try:
            pool = await self._get_pool()
            async with pool.acquire() as conn:
                await conn.execute("SELECT 1 FROM DUAL")
            return True
        except Exception:
            raise

    async def _get_pool(self) -> "oracledb.AsyncConnectionPool":
        if self._pool is None:
            # 异步池工厂同步返回池对象；create_pool 是同步驱动，不能 await。
            self._pool = oracledb.create_pool_async(
                user=self.config.get("username", ""),
                password=self.config.get("password", ""),
                dsn=self._dsn,
                min=1, max=5,
            )
        return self._pool

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        schemas = []
        owner = self.config.get("username", "").upper()
        async with pool.acquire() as conn:
            # 表/列注释集合式读取（Oracle 的注释在 ALL_TAB_COMMENTS / ALL_COL_COMMENTS，
            # 两视图的 OWNER 都是对象 schema）。此前连接器硬编码 comment=""，
            # DDL 里写好的中文注释一律读不到（2026-09-24 修）。
            table_comment_rows = await conn.fetchall(
                "SELECT TABLE_NAME, COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER = :o",
                {"o": owner},
            )
            table_comments = {
                str(row[0]): str(row[1]) for row in table_comment_rows if row[1]
            }
            column_comment_rows = await conn.fetchall(
                "SELECT TABLE_NAME, COLUMN_NAME, COMMENTS FROM ALL_COL_COMMENTS WHERE OWNER = :o",
                {"o": owner},
            )
            column_comments = {
                (str(row[0]), str(row[1])): str(row[2])
                for row in column_comment_rows
                if row[2]
            }
            # 2026-10-10：**视图也是可选来源**（原来只列 ALL_TABLES，用户想拿视图当对象来源
            # 只能回源库建实体表）。视图在数据字典里是 ALL_VIEWS，列/注释同样走
            # ALL_TAB_COLUMNS / ALL_COL_COMMENTS（对视图有效）。
            rows = await conn.fetchall(
                "SELECT TABLE_NAME FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME NOT LIKE 'BIN$%' ORDER BY TABLE_NAME",
                {"o": owner}
            )
            view_rows = await conn.fetchall(
                "SELECT VIEW_NAME FROM ALL_VIEWS WHERE OWNER = :o ORDER BY VIEW_NAME",
                {"o": owner}
            )
            objects = [(str(r[0]), "table") for r in rows] + [
                (str(r[0]), "view") for r in view_rows
            ]
            for table_name, object_kind in objects:
                is_view = object_kind == "view"
                cols, fks, count = await self._fetch_table_details(
                    conn, owner, table_name, column_comments, is_view=is_view
                )
                schemas.append({
                    "table_name": table_name,
                    "comment": table_comments.get(str(table_name), ""),
                    "columns": cols,
                    # 表级主键：Oracle 的 PK 由 ALL_CONS_COLUMNS 查出来只标在列上，必须回填
                    # （否则 TableSchema.primary_key 为空、身份就绪给不出 declared）。
                    "primary_key": declared_primary_key_from_columns(cols),
                    "foreign_keys": fks,
                    "row_count": count,
                    "source_object_kind": object_kind,
                    "semantic_metadata": {"source_object_kind": object_kind},
                })
        return schemas

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        for s in schemas:
            if s["table_name"] == table_name:
                return s
        return None

    async def _fetch_table_details(
        self,
        conn,
        owner: str,
        table_name: str,
        column_comments: Optional[Dict[tuple, str]] = None,
        *,
        is_view: bool = False,
    ):
        comment_map = column_comments or {}
        rows = await conn.fetchall(
            "SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH, DATA_PRECISION, DATA_SCALE, "
            "NULLABLE, DATA_DEFAULT FROM ALL_TAB_COLUMNS "
            "WHERE OWNER = :o AND TABLE_NAME = :t ORDER BY COLUMN_ID",
            {"o": owner, "t": table_name}
        )
        columns = [{
            "name": r[0],
            "type": r[1] + (f"({r[2]})" if r[2] else ""),
            "comment": comment_map.get((str(table_name), str(r[0])), ""),
            "nullable": r[5] == "Y",
            "default": r[6],
            "max_length": r[2],
            "precision": r[3],
            "scale": r[4],
            "primary_key": False,
        } for r in rows]

        pk_rows = await conn.fetchall(
            "SELECT COLUMN_NAME FROM ALL_CONS_COLUMNS WHERE OWNER = :o AND TABLE_NAME = :t "
            "AND CONSTRAINT_NAME IN (SELECT CONSTRAINT_NAME FROM ALL_CONSTRAINTS "
            "WHERE OWNER = :o AND TABLE_NAME = :t AND CONSTRAINT_TYPE = 'P')",
            {"o": owner, "t": table_name}
        )
        pk_cols = {r[0] for r in pk_rows}
        for col in columns:
            if col["name"] in pk_cols:
                col["primary_key"] = True

        # 外键必须经 ``R_CONSTRAINT_NAME`` / ``R_OWNER`` 找到**父约束**再取父表父列：
        # Oracle 的 ``ALL_CONSTRAINTS.TABLE_NAME`` 对 R 约束是**子表（本表）**，
        # 直接拿它当 referenced_table 会产出「自己引用自己、父子列同名」的假外键
        # （2026-09-24 修）。这与达梦连接器的写法一致。
        fk_rows = await conn.fetchall(
            "SELECT a.COLUMN_NAME, rc.TABLE_NAME, rc_col.COLUMN_NAME, c.CONSTRAINT_NAME, rc.OWNER "
            "FROM ALL_CONS_COLUMNS a "
            "JOIN ALL_CONSTRAINTS c ON a.OWNER = c.OWNER AND a.CONSTRAINT_NAME = c.CONSTRAINT_NAME "
            "JOIN ALL_CONSTRAINTS rc ON c.R_OWNER = rc.OWNER AND c.R_CONSTRAINT_NAME = rc.CONSTRAINT_NAME "
            "JOIN ALL_CONS_COLUMNS rc_col ON rc.OWNER = rc_col.OWNER "
            "AND rc.CONSTRAINT_NAME = rc_col.CONSTRAINT_NAME AND a.POSITION = rc_col.POSITION "
            "WHERE a.OWNER = :o AND a.TABLE_NAME = :t AND c.CONSTRAINT_TYPE = 'R' "
            "ORDER BY a.POSITION",
            {"o": owner, "t": table_name}
        )
        foreign_keys = [{
            "column": r[0],
            "referenced_schema": r[4],
            "referenced_table": r[1],
            "referenced_table_ref": f"{r[4]}.{r[1]}" if r[4] else r[1],
            "referenced_column": r[2],
            "constraint_name": r[3],
        } for r in fk_rows]

        # 行数优先取数据字典统计估计（O(1)），避免大表 COUNT(*) 全表扫描；
        # 估计为 0 时回退精确统计。
        # 视图：没有统计信息，`COUNT(*)` 等于把视图整个跑一遍（跨表 join 可能极贵）
        # → 行数**未知给 None**，不做全表计数（与 PG/MySQL/SQLServer 同一口径）。
        # 2026-11-06：此前给 0，会被当作"已知空表"；未知 ≠ 空表，0 只留给精确计数结果。
        if is_view:
            return columns, foreign_keys, None
        try:
            estimate_row = await conn.fetchone(
                "SELECT NUM_ROWS FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME = :t",
                {"o": owner, "t": table_name}
            )
            row_count = int((estimate_row[0] if estimate_row and estimate_row[0] else 0) or 0)
            if row_count > 0:
                return columns, foreign_keys, row_count
        except Exception:
            # 权限不足或视图不可用时按精确统计处理。
            pass
        cnt = await conn.fetchone(f'SELECT COUNT(*) FROM "{table_name}"')
        row_count = cnt[0]
        return columns, foreign_keys, row_count or 0

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
        order_by: Optional[str] = None,
        columns: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Oracle 19c+ 受控分页 + 受控下推（2026-09-30 补齐 filters/order_by/columns）。

        filters / order_by / columns 由 SourceDataReader 按 schema 白名单构造，这里只透传。
        """
        pool = await self._get_pool()
        safe = f'"{table_name}"'
        query = f"SELECT {columns or '*'} FROM {safe}"
        if filters:
            query += f" WHERE {filters}"
        if order_by:
            query += f" ORDER BY {order_by}"
        query += " OFFSET :offset ROWS FETCH NEXT :limit ROWS ONLY"
        async with pool.acquire() as conn:
            return await self._query_rows(conn, query, {"offset": offset, "limit": limit}, limit)

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            return await self._query_rows(conn, query, params or {}, limit)

    @staticmethod
    async def _query_rows(conn, query, params, limit):
        # Connection.execute 不返回查询游标；显式管理异步游标并在取数后关闭。
        with conn.cursor() as cursor:
            await cursor.execute(query, params)
            if cursor.description:
                cols = [d[0] for d in cursor.description]
                rows = await cursor.fetchmany(max(0, limit)) if limit > 0 else []
                return [dict(zip(cols, r)) for r in rows]
        return []

    async def close(self):
        if self._pool:
            await self._pool.close()
            self._pool = None
