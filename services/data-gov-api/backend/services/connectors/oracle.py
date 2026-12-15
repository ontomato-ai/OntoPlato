"""Oracle 连接器 - HARD 节点

同一个连接器同时支持两种驱动模式，由部署环境决定，代码路径对上层一致：

- **Thin 模式**（默认）：内置协议实现，无需 Oracle 客户端库，仅支持数据库 12.1+。
- **Thick 模式**：加载 Oracle Instant Client，支持数据库 11.2.0.4 及以上。
  11.2 数据库必须走这条路径（Thin 会报 DPY-3010）。

模式切换是**进程级**的（``oracledb.init_oracle_client`` 一旦调用全局生效），
因此不做「连接失败自动降级」，避免同一进程内模式互相污染。是否启用由
``ORACLE_CLIENT_LIB_DIR`` 环境变量决定；未设置时保持原始的 Thin 行为。

分页统一用 ``ROWNUM`` 嵌套，8i~23ai 全部可用；不使用 12c 才有的
``OFFSET ... FETCH NEXT``。
"""
from typing import Dict, List, Any, Optional
import asyncio
import os
import threading

import oracledb
from services.connectors.base import BaseConnector, declared_primary_key_from_columns
from app.log_config import get_logger

logger = get_logger(__name__)

_thick_initialized = False


def oracle_client_lib_dir() -> str:
    """Oracle 客户端库目录；为空表示继续使用 Thin 模式。

    目录不存在时按未配置处理（例如镜像未打包客户端），避免启动直接失败；
    调用方应记录配置值以便发现环境不一致。
    """
    configured = str(os.environ.get("ORACLE_CLIENT_LIB_DIR") or "").strip()
    if not configured:
        return ""
    return configured if os.path.isdir(configured) else ""


def ensure_oracle_client_initialized() -> bool:
    """按环境变量切换到 Thick 模式；返回当前是否处于 Thick 模式。

    未配置客户端目录时保持 Thin。已初始化过则直接复用，重复调用安全。
    初始化失败直接抛出：此时继续跑 Thin 只会在连接 11.2 时给出更难懂的报错。
    """
    global _thick_initialized
    if not oracledb.is_thin_mode():
        _thick_initialized = True
        return True
    lib_dir = oracle_client_lib_dir()
    if not lib_dir:
        return False
    if not _thick_initialized:
        oracledb.init_oracle_client(lib_dir=lib_dir)
        _thick_initialized = True
        logger.info("Oracle 连接器已切换到 Thick 模式：%s", lib_dir)
    return not oracledb.is_thin_mode()


class OracleConnector(BaseConnector):
    """Oracle 连接器（HARD 节点）

    从 ALL_TAB_COLUMNS / ALL_CONSTRAINTS 读取元数据；Thin / Thick 共用同一套 SQL。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._pool: Optional["oracledb.AsyncConnectionPool"] = None
        self._sync_pool: Optional["oracledb.ConnectionPool"] = None
        # 池创建是懒加载的，并发首连会各建一个池（连接数翻倍 + 泄漏）。
        self._async_pool_lock = asyncio.Lock()
        self._sync_pool_lock = threading.Lock()
        # 驱动模式是进程级开关，必须早于任何连接建立。放在构造器里才能覆盖
        # backend、Celery worker、脚本等所有进程（只挂 FastAPI 启动钩子时，
        # worker 里永远停留在 Thin，11.2 仍会报 DPY-3010）。
        try:
            ensure_oracle_client_initialized()
        except Exception as exc:  # noqa: BLE001 - 不能因为客户端缺失而拒绝构造
            logger.error("Oracle 客户端初始化失败，将按当前模式继续：%s", exc)
        host = self.config.get("host", "localhost")
        port = self.config.get("port", 1521)
        svc = self.config.get("service_name", self.config.get("database", "XE"))
        self._dsn = f"{host}:{port}/{svc}"

    # ── 模式与连接池 ────────────────────────────────────────

    @property
    def _thick(self) -> bool:
        return not oracledb.is_thin_mode()

    async def _get_pool(self) -> "oracledb.AsyncConnectionPool":
        """Thin 模式的异步池（同步工厂函数，不能 await）。"""
        if self._pool is not None:
            return self._pool
        async with self._async_pool_lock:
            if self._pool is None:
                self._pool = oracledb.create_pool_async(
                    user=self.config.get("username", ""),
                    password=self.config.get("password", ""),
                    dsn=self._dsn,
                    min=1, max=5,
                )
        return self._pool

    def _get_sync_pool(self) -> "oracledb.ConnectionPool":
        if self._sync_pool is not None:
            return self._sync_pool
        with self._sync_pool_lock:
            if self._sync_pool is None:
                self._sync_pool = oracledb.create_pool(
                    user=self.config.get("username", ""),
                    password=self.config.get("password", ""),
                    dsn=self._dsn,
                    min=1, max=5,
                )
        return self._sync_pool

    def _sync_call(self, sql: str, params: Dict[str, Any], *, fetch: str) -> Any:
        """Thick 模式的同步取数；由 asyncio.to_thread 调度，避免阻塞事件循环。"""
        pool = self._get_sync_pool()
        with pool.acquire() as conn:
            with conn.cursor() as cursor:
                cursor.execute(sql, params)
                if fetch == "one":
                    return cursor.fetchone()
                return cursor.fetchall()

    async def _fetchall(self, sql: str, params: Dict[str, Any]) -> List[Any]:
        if self._thick:
            return list(await asyncio.to_thread(self._sync_call, sql, dict(params), fetch="all"))
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            return list(await conn.fetchall(sql, params))

    async def _fetchone(self, sql: str, params: Dict[str, Any]) -> Any:
        if self._thick:
            return await asyncio.to_thread(self._sync_call, sql, dict(params), fetch="one")
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            return await conn.fetchone(sql, params)

    async def connect(self) -> bool:
        if self._thick:
            await self._fetchone("SELECT 1 FROM DUAL", {})
        else:
            pool = await self._get_pool()
            async with pool.acquire() as conn:
                await conn.execute("SELECT 1 FROM DUAL")
        return True

    # ── 结构读取 ────────────────────────────────────────────

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        schemas = []
        # 显式 schema 优先；连接账号字段可能只有 user（别名），两者都认。
        # 取不到 owner 时后面查出来会是空列表却不报错，所以在入口直接拦下。
        owner = str(
            self.config.get("schema")
            or self.config.get("username")
            or self.config.get("user")
            or ""
        ).strip().upper()
        if not owner:
            raise ValueError("Oracle 连接缺少用户名或 schema，无法确定要读取的表空间属主")
        # 表/列注释集合式读取（Oracle 的注释在 ALL_TAB_COMMENTS / ALL_COL_COMMENTS，
        # 两视图的 OWNER 都是对象 schema）。此前连接器硬编码 comment=""，
        # DDL 里写好的中文注释一律读不到（2026-09-24 修）。
        table_comment_rows = await self._fetchall(
            "SELECT TABLE_NAME, COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER = :o",
            {"o": owner},
        )
        table_comments = {str(row[0]): str(row[1]) for row in table_comment_rows if row[1]}
        column_comment_rows = await self._fetchall(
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
        rows = await self._fetchall(
            "SELECT TABLE_NAME FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME NOT LIKE 'BIN$%' ORDER BY TABLE_NAME",
            {"o": owner},
        )
        view_rows = await self._fetchall(
            "SELECT VIEW_NAME FROM ALL_VIEWS WHERE OWNER = :o ORDER BY VIEW_NAME",
            {"o": owner},
        )
        objects = [(str(r[0]), "table") for r in rows] + [
            (str(r[0]), "view") for r in view_rows
        ]
        for table_name, object_kind in objects:
            is_view = object_kind == "view"
            cols, fks, count = await self._fetch_table_details(
                owner, table_name, column_comments, is_view=is_view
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
        owner: str,
        table_name: str,
        column_comments: Optional[Dict[tuple, str]] = None,
        *,
        is_view: bool = False,
    ):
        comment_map = column_comments or {}
        rows = await self._fetchall(
            "SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH, DATA_PRECISION, DATA_SCALE, "
            "NULLABLE, DATA_DEFAULT FROM ALL_TAB_COLUMNS "
            "WHERE OWNER = :o AND TABLE_NAME = :t ORDER BY COLUMN_ID",
            {"o": owner, "t": table_name},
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

        pk_rows = await self._fetchall(
            "SELECT COLUMN_NAME FROM ALL_CONS_COLUMNS WHERE OWNER = :o AND TABLE_NAME = :t "
            "AND CONSTRAINT_NAME IN (SELECT CONSTRAINT_NAME FROM ALL_CONSTRAINTS "
            "WHERE OWNER = :o AND TABLE_NAME = :t AND CONSTRAINT_TYPE = 'P')",
            {"o": owner, "t": table_name},
        )
        pk_cols = {r[0] for r in pk_rows}
        for col in columns:
            if col["name"] in pk_cols:
                col["primary_key"] = True

        # 外键必须经 ``R_CONSTRAINT_NAME`` / ``R_OWNER`` 找到**父约束**再取父表父列：
        # Oracle 的 ``ALL_CONSTRAINTS.TABLE_NAME`` 对 R 约束是**子表（本表）**，
        # 直接拿它当 referenced_table 会产出「自己引用自己、父子列同名」的假外键
        # （2026-09-24 修）。这与达梦连接器的写法一致。
        fk_rows = await self._fetchall(
            "SELECT a.COLUMN_NAME, rc.TABLE_NAME, rc_col.COLUMN_NAME, c.CONSTRAINT_NAME, rc.OWNER "
            "FROM ALL_CONS_COLUMNS a "
            "JOIN ALL_CONSTRAINTS c ON a.OWNER = c.OWNER AND a.CONSTRAINT_NAME = c.CONSTRAINT_NAME "
            "JOIN ALL_CONSTRAINTS rc ON c.R_OWNER = rc.OWNER AND c.R_CONSTRAINT_NAME = rc.CONSTRAINT_NAME "
            "JOIN ALL_CONS_COLUMNS rc_col ON rc.OWNER = rc_col.OWNER "
            "AND rc.CONSTRAINT_NAME = rc_col.CONSTRAINT_NAME AND a.POSITION = rc_col.POSITION "
            "WHERE a.OWNER = :o AND a.TABLE_NAME = :t AND c.CONSTRAINT_TYPE = 'R' "
            "ORDER BY a.POSITION",
            {"o": owner, "t": table_name},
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
            estimate_row = await self._fetchone(
                "SELECT NUM_ROWS FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME = :t",
                {"o": owner, "t": table_name},
            )
            row_count = int((estimate_row[0] if estimate_row and estimate_row[0] else 0) or 0)
            if row_count > 0:
                return columns, foreign_keys, row_count
        except Exception:
            # 权限不足或视图不可用时按精确统计处理。
            pass
        cnt = await self._fetchone(f'SELECT COUNT(*) FROM "{table_name}"', {})
        row_count = cnt[0]
        return columns, foreign_keys, row_count or 0

    # ── 取数 ────────────────────────────────────────────────

    @staticmethod
    def _paginated_sql(base_query: str, offset: int, limit: int) -> tuple[str, Dict[str, Any]]:
        """ROWNUM 分页：8i~23ai 通用，替代 12c 才支持的 OFFSET/FETCH。"""
        if offset <= 0:
            return (
                f"SELECT * FROM ({base_query}) WHERE ROWNUM <= :lim",
                {"lim": max(0, int(limit))},
            )
        start = int(offset)
        end = start + max(0, int(limit))
        return (
            "SELECT * FROM ("
            # 别名必须与业务列不可能撞名：用 RN 的话，表里本来就有 RN 列时
            # 会出现两列同名并被 dict() 合并，随后清理还会把它删掉（静默丢列）。
            f"SELECT a.*, ROWNUM AS __dg_rn FROM ({base_query}) a WHERE ROWNUM <= :end_rn"
            ") WHERE __dg_rn > :start_rn",
            {"start_rn": start, "end_rn": end},
        )

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
        order_by: Optional[str] = None,
        columns: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """受控分页 + 受控下推（filters/order_by/columns）。

        filters / order_by / columns 由 SourceDataReader 按 schema 白名单构造，这里只透传。
        """
        safe = f'"{table_name}"'
        base = f"SELECT {columns or '*'} FROM {safe}"
        if filters:
            base += f" WHERE {filters}"
        # ROWNUM 只保证"取到前 N 行"，不保证跨页稳定；没有显式排序时按 ROWID
        # 定序，避免翻页重复/漏行。视图没有 ROWID，退回无排序（见下方重试）。
        ordered = bool(order_by)
        if order_by:
            base += f" ORDER BY {order_by}"
        else:
            base += " ORDER BY ROWID"
        query, params = self._paginated_sql(base, offset, limit)
        try:
            return await self._query_rows(query, params, limit, drop_row_number=offset > 0)
        except Exception as exc:  # noqa: BLE001 - 仅对"视图无 ROWID"这一种已知情况重试
            if ordered or not _rowid_unavailable(exc):
                raise
            logger.info("Oracle 对象不支持 ROWID 排序（多为视图），退回无排序分页：%s", table_name)
            query, params = self._paginated_sql(
                f"SELECT {columns or '*'} FROM {safe}" + (f" WHERE {filters}" if filters else ""),
                offset,
                limit,
            )
            return await self._query_rows(query, params, limit, drop_row_number=offset > 0)

    async def execute_query(
        self, query: str, params: Optional[Dict[str, Any]] = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        return await self._query_rows(query, params or {}, limit)

    async def _query_rows(self, query, params, limit, *, drop_row_number: bool = False):
        """显式管理游标并在取数后关闭；Thin/Thick 结果形状一致。"""
        if self._thick:
            return await asyncio.to_thread(
                # 不能强制 dict()：CDC 等调用方按位置传 tuple，转换会直接抛异常。
                self._sync_query_rows, query, params, limit, drop_row_number
            )
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            with conn.cursor() as cursor:
                await cursor.execute(query, params)
                if cursor.description:
                    cols = [d[0] for d in cursor.description]
                    rows = await cursor.fetchmany(max(0, limit)) if limit > 0 else []
                    records = [dict(zip(cols, r)) for r in rows]
                    return _drop_row_number(records) if drop_row_number else records
        return []

    def _sync_query_rows(self, query, params, limit, drop_row_number):
        pool = self._get_sync_pool()
        with pool.acquire() as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, params)
                if cursor.description:
                    cols = [d[0] for d in cursor.description]
                    rows = cursor.fetchmany(max(0, limit)) if limit > 0 else []
                    records = [dict(zip(cols, r)) for r in rows]
                    return _drop_row_number(records) if drop_row_number else records
        return []

    async def close(self):
        if self._pool:
            await self._pool.close()
            self._pool = None
        if self._sync_pool:
            pool, self._sync_pool = self._sync_pool, None
            await asyncio.to_thread(pool.close)


def _drop_row_number(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for record in records:
        for key in ("__DG_RN", "__dg_rn"):
            record.pop(key, None)
    return records


def _rowid_unavailable(exc: Exception) -> bool:
    """视图不支持 ROWID 时的专用判定（ORA-01445）。"""
    text = str(exc)
    return "ORA-01445" in text or "cannot select ROWID" in text
