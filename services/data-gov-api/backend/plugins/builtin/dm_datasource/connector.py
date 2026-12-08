"""DM database connector.

The DM Python driver is imported lazily so the application can start in
environments where the optional driver is not installed.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from app.log_config import get_logger
from services.connectors.base import BaseConnector
from services.text_encoding import decode_bytes_auto

logger = get_logger(__name__)


def get_dm_driver_status() -> Dict[str, Any]:
    """Return DM Python driver availability without opening a database connection."""
    try:
        import dmPython  # type: ignore
    except ImportError as exc:
        return {
            "installed": False,
            "package": "dmPython",
            "error": str(exc),
        }
    return {
        "installed": True,
        "package": "dmPython",
        "version": getattr(dmPython, "__version__", None),
    }


class DMConnector(BaseConnector):
    """Dameng/DM database connector."""

    supports_writeback = True

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._conn = None
        self._write_conn = None
        self._driver = None
        self._owner = str(
            self.config.get("schema")
            or self.config.get("username")
            or self.config.get("user")
            or ""
        ).upper()
        self._login_user = str(
            self.config.get("username") or self.config.get("user") or ""
        ).upper()

    def _load_driver(self):
        if self._driver is not None:
            return self._driver
        try:
            import dmPython  # type: ignore
        except ImportError as exc:
            raise RuntimeError("DM 数据库驱动未安装，请安装 dmPython 后再使用 DM 数据源") from exc
        self._driver = dmPython
        return self._driver

    def _fetch_comment_maps(self, cursor) -> tuple[Dict[str, str], Dict[tuple[str, str], str]]:
        """读取本 schema 的表注释与列注释（DM 的注释视图有两个坑，真机 dm8 实测）。

        1. **列注释必须按 ``SCHEMA_NAME`` 过滤，不能按 ``OWNER``**：DM8 的
           ``ALL_COL_COMMENTS.OWNER`` 是**建对象的登录用户**（实测 SYSDBA），而对象
           schema 是 ``CMTEST``/``SRCVERIFY``——按 schema 过滤 ``OWNER`` 会一条都取不到
           （2026-09-24 排查：连接器过去干脆硬编码 ``comment=""``，于是注释永远为空）。
        2. 老版本 DM 若没有 ``SCHEMA_NAME`` 列，退回「OWNER ∈ {schema, 登录用户}」并在
           Python 侧优先取 schema 匹配的行。

        注释是增强信息，任何读取异常都只记日志、不影响结构与采样读取。
        """
        table_comments: Dict[str, str] = {}
        column_comments: Dict[tuple[str, str], str] = {}
        try:
            cursor.execute(
                "SELECT TABLE_NAME, COMMENTS FROM ALL_TAB_COMMENTS "
                "WHERE OWNER = ? AND COMMENTS IS NOT NULL",
                [self._owner],
            )
            table_comments = {
                str(row[0]).upper(): str(row[1])
                for row in cursor.fetchall()
                if row and row[1]
            }
        except Exception as exc:  # 注释视图不可用时不影响结构读取
            logger.warning("读取 DM 表注释失败（owner=%s）：%s", self._owner, exc)

        rows: List[Any] = []
        try:
            cursor.execute(
                "SELECT TABLE_NAME, COLUMN_NAME, COMMENTS FROM ALL_COL_COMMENTS "
                "WHERE SCHEMA_NAME = ? AND COMMENTS IS NOT NULL",
                [self._owner],
            )
            rows = [(row[0], row[1], row[2], self._owner) for row in cursor.fetchall()]
        except Exception:
            rows = []
        if not rows:
            # 退回按创建者匹配：优先 schema 命中，其次登录用户命中。
            try:
                cursor.execute(
                    "SELECT OWNER, TABLE_NAME, COLUMN_NAME, COMMENTS FROM ALL_COL_COMMENTS "
                    "WHERE OWNER IN (?, ?) AND COMMENTS IS NOT NULL",
                    [self._owner, self._login_user],
                )
                fetched = cursor.fetchall()
                rows = [(row[1], row[2], row[3], row[0]) for row in fetched]
                rows.sort(key=lambda item: 0 if str(item[3]).upper() == self._owner else 1)
            except Exception as exc:
                logger.warning("读取 DM 列注释失败（owner=%s）：%s", self._owner, exc)
        for table_name, column_name, comment, _row_owner in rows:
            if not comment:
                continue
            key = (str(table_name).upper(), str(column_name).upper())
            column_comments.setdefault(key, str(comment))
        return table_comments, column_comments

    async def connect(self) -> bool:
        conn = await self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT 1")
            return cursor.fetchone() is not None
        finally:
            cursor.close()

    async def _get_connection(self):
        if self._conn is None:
            driver = self._load_driver()
            connect_kwargs = self._connection_kwargs(
                auto_commit=True,
                local_code=getattr(driver, "PG_UTF8", None),
            )
            self._conn = await asyncio.to_thread(
                driver.connect,
                **connect_kwargs,
            )
        return self._conn

    async def _get_write_connection(self):
        """Open a separate non-autocommit connection for governed writes."""
        if self._write_conn is None:
            driver = self._load_driver()
            self._write_conn = await asyncio.to_thread(
                driver.connect,
                **self._connection_kwargs(
                    auto_commit=False,
                    local_code=getattr(driver, "PG_UTF8", None),
                ),
            )
        return self._write_conn

    def _connection_kwargs(
        self,
        *,
        auto_commit: bool,
        local_code: Optional[int] = None,
    ) -> Dict[str, Any]:
        connect_kwargs = {
            "user": self.config.get("username") or self.config.get("user") or "",
            "password": self.config.get("password") or "",
            "server": self.config.get("host") or "localhost",
            "port": int(self.config.get("port") or 5236),
            "autoCommit": bool(auto_commit),
        }
        if self.config.get("schema"):
            connect_kwargs["schema"] = str(self.config["schema"])
        if self.config.get("dmsvc_path"):
            connect_kwargs["dmsvc_path"] = str(self.config["dmsvc_path"])
        # 2026-10-19 内网达梦：不显式指定时 dmPython 会按运行环境 locale 推导
        # local_code；容器/宿主机 locale 不是 UTF-8 时，非 ASCII 的列名/注释/值
        # 会在驱动层被按错误代码页解码。这里固定 UTF-8，让达梦在库字符集与
        # UTF-8 之间做转换（主后端与 data-sync 目标同口径）。
        if local_code is not None:
            connect_kwargs["local_code"] = int(local_code)
        return connect_kwargs

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        conn = await self._get_connection()
        owner = self._owner

        def _fetch():
            cursor = conn.cursor()
            try:
                # 表/列注释一次性读全（DM 的注释视图有 OWNER/SCHEMA_NAME 语义坑，
                # 见 _fetch_comment_maps 注释）
                table_comments, column_comments = self._fetch_comment_maps(cursor)

                # ``OBJECT_ID`` 是表的**稳定物理身份**：`ALTER TABLE ... RENAME TO` 不变
                # （真机 dm8 实测：PROJECT 1019 → PROJECT_INFO 仍是 1019），结构变更检测
                # 靠它把"表改名"与"删表 + 建表"区分开。
                cursor.execute(
                    "SELECT t.TABLE_NAME, o.OBJECT_ID FROM ALL_TABLES t "
                    "LEFT JOIN ALL_OBJECTS o ON o.OWNER = t.OWNER "
                    "  AND o.OBJECT_NAME = t.TABLE_NAME AND o.OBJECT_TYPE = 'TABLE' "
                    "WHERE t.OWNER = ? AND t.TABLE_NAME NOT LIKE 'BIN$%' "
                    "AND t.TABLE_NAME NOT LIKE '##%' ORDER BY t.TABLE_NAME",
                    [owner],
                )
                table_rows = cursor.fetchall()
                # 2026-10-10：**视图也是可选来源**（原来只列 ALL_TABLES）。
                # 视图没有统计信息 → 不 COUNT(*)（等于把视图整个跑一遍），行数如实为 0。
                cursor.execute(
                    "SELECT VIEW_NAME FROM ALL_VIEWS WHERE OWNER = ? "
                    "AND VIEW_NAME NOT LIKE '##%' ORDER BY VIEW_NAME",
                    [owner],
                )
                view_rows = cursor.fetchall()
                schemas = []
                skipped_tables: list[str] = []
                # 达梦在非 Unicode 模式（`UNICODE_FLAG=0`）下，中文表名可能被驱动读成 None：
                # `str(None)` 会变成字面量 "None" 再拿去查表 → 整库刷新报
                # `[-2106] Invalid table or view name [None]`（真机 2026-11-01 实测：
                # STRESS schema 里只要有中文表名，整个数据源都识别失败）。
                # 口径：读不出名字的表**跳过并记警告**，不能让一张表拖垮整个数据源。
                object_rows = [
                    (str(row[0] or "").strip(), row[1], "table") for row in table_rows
                ] + [(str(row[0] or "").strip(), None, "view") for row in view_rows]
                for table_name, object_id, object_kind in object_rows:
                    if not table_name or table_name.lower() == "none":
                        skipped_tables.append(repr(table_name) or "<empty>")
                        continue
                    is_view = object_kind == "view"
                    columns, foreign_keys, row_count = self._fetch_table_details_sync(
                        conn, owner, table_name, column_comments, is_view=is_view
                    )
                    table_physical_id = (
                        str(int(object_id)) if object_id is not None else None
                    )
                    schemas.append(
                        {
                            "schema_name": owner,
                            "table_name": table_name,
                            "table_ref": f"{owner}.{table_name}" if owner else table_name,
                            "comment": table_comments.get(str(table_name).upper(), ""),
                            "columns": columns,
                            "foreign_keys": foreign_keys,
                            "row_count": row_count,
                            "source_object_kind": object_kind,
                            # 顶层 physical_id 供 canonical schema document（观测快照），
                            # semantic_metadata 供落库的 table_schemas 缓存与旧比对路径。
                            "physical_id": table_physical_id,
                            "semantic_metadata": {
                                **(
                                    {"physical_id": table_physical_id}
                                    if table_physical_id
                                    else {}
                                ),
                                "source_object_kind": object_kind,
                            },
                        }
                    )
                if skipped_tables:
                    logger.warning(
                        "[dm] %s 张表的表名读不出来（非 Unicode 模式下的中文标识符等），已跳过：%s",
                        len(skipped_tables),
                        skipped_tables[:10],
                    )
                return schemas
            finally:
                cursor.close()

        return await asyncio.to_thread(_fetch)

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        normalized = table_name.upper()
        for schema in await self.fetch_schemas():
            if str(schema.get("table_name", "")).upper() == normalized:
                return schema
        return None

    def _fetch_table_details_sync(
        self,
        conn,
        owner: str,
        table_name: str,
        column_comments: Optional[Dict[tuple[str, str], str]] = None,
        *,
        is_view: bool = False,
    ):
        comment_map = column_comments or {}
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH, DATA_PRECISION, DATA_SCALE, "
                "NULLABLE, DATA_DEFAULT, COLUMN_ID FROM ALL_TAB_COLUMNS "
                "WHERE OWNER = ? AND TABLE_NAME = ? ORDER BY COLUMN_ID",
                [owner, table_name],
            )
            rows = cursor.fetchall()
            columns = [
                {
                    "name": row[0],
                    "type": self._format_column_type(row),
                    "comment": comment_map.get(
                        (str(table_name).upper(), str(row[0]).upper()), ""
                    ),
                    "nullable": row[5] == "Y",
                    "default": self._json_safe(row[6]),
                    "max_length": self._json_safe(row[2]),
                    "precision": self._json_safe(row[3]),
                    "scale": self._json_safe(row[4]),
                    "primary_key": False,
                    # 列的稳定物理身份（COLUMN_ID）：`RENAME COLUMN` 不变
                    # （真机 dm8 实测：NAME 的 COLUMN_ID=2 改名 DEPT_NAME 后仍是 2），
                    # Schema Drift 靠它识别"改名"而不是"删一列 + 加一列"。
                    "physical_id": (
                        str(int(row[7])) if len(row) > 7 and row[7] is not None else None
                    ),
                }
                for row in rows
            ]

            cursor.execute(
                "SELECT COLUMN_NAME FROM ALL_CONS_COLUMNS WHERE OWNER = ? AND TABLE_NAME = ? "
                "AND CONSTRAINT_NAME IN (SELECT CONSTRAINT_NAME FROM ALL_CONSTRAINTS "
                "WHERE OWNER = ? AND TABLE_NAME = ? AND CONSTRAINT_TYPE = 'P')",
                [owner, table_name, owner, table_name],
            )
            pk_cols = {row[0] for row in cursor.fetchall()}
            for column in columns:
                column["primary_key"] = column["name"] in pk_cols

            cursor.execute(
                "SELECT a.COLUMN_NAME, rc.OWNER, rc.TABLE_NAME, rc_col.COLUMN_NAME, c.CONSTRAINT_NAME "
                "FROM ALL_CONS_COLUMNS a "
                "JOIN ALL_CONSTRAINTS c "
                "ON a.OWNER = c.OWNER AND a.CONSTRAINT_NAME = c.CONSTRAINT_NAME "
                "JOIN ALL_CONSTRAINTS rc "
                "ON c.R_OWNER = rc.OWNER AND c.R_CONSTRAINT_NAME = rc.CONSTRAINT_NAME "
                "JOIN ALL_CONS_COLUMNS rc_col "
                "ON rc.OWNER = rc_col.OWNER AND rc.CONSTRAINT_NAME = rc_col.CONSTRAINT_NAME "
                "AND a.POSITION = rc_col.POSITION "
                "WHERE a.OWNER = ? AND a.TABLE_NAME = ? AND c.CONSTRAINT_TYPE = 'R' "
                "ORDER BY a.POSITION",
                [owner, table_name],
            )
            foreign_keys = [
                {
                    "column": row[0],
                    # 被引用表的 schema：跨 schema 外键（如 CMTEST → SYSDBA）必须带上，
                    # 否则平台只能拿到裸表名（2026-09-24 补）。
                    "referenced_schema": row[1],
                    "referenced_table": row[2],
                    "referenced_table_ref": f"{row[1]}.{row[2]}" if row[1] else row[2],
                    "referenced_column": row[3],
                    "constraint_name": row[4],
                }
                for row in cursor.fetchall()
            ]

            # 行数优先取数据字典统计估计（O(1)），避免大表 COUNT(*) 全表扫描；
            # 估计为 0 时回退精确统计。
            # 视图：没有统计信息，`COUNT(*)` 等于把视图整个跑一遍（跨表 join 可能极贵）
            # → 行数**未知给 None**，不做全表计数（与 PG/MySQL/SQLServer/Oracle 同一口径）。
            # 2026-11-06：此前给 0，会被当作"已知空表"；未知 ≠ 空表，0 只留给精确计数结果。
            if is_view:
                return columns, foreign_keys, None
            cursor.execute(
                "SELECT NUM_ROWS FROM ALL_TABLES WHERE OWNER = ? AND TABLE_NAME = ?",
                [owner, table_name],
            )
            estimate_row = cursor.fetchone()
            estimated = int((estimate_row[0] if estimate_row and estimate_row[0] else 0) or 0)
            if estimated > 0:
                return columns, foreign_keys, estimated
            cursor.execute(f"SELECT COUNT(*) FROM {self._quote_table(owner, table_name)}")
            count_row = cursor.fetchone()
            return columns, foreign_keys, int(count_row[0] or 0) if count_row else 0
        finally:
            cursor.close()

    def _format_column_type(self, row) -> str:
        data_type = str(row[1] or "")
        length = row[2]
        precision = row[3]
        scale = row[4]
        if precision is not None:
            return f"{data_type}({precision},{scale})" if scale is not None else f"{data_type}({precision})"
        if length:
            return f"{data_type}({length})"
        return data_type

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
        order_by: Optional[str] = None,
        columns: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """达梦受控分页 + 受控下推（filters / order_by / columns 由调用方按白名单构造后透传）。"""
        conn = await self._get_connection()
        owner, table = self._split_table_ref(table_name)
        table_ref = self._quote_table(owner, table)
        query = f"SELECT {columns or '*'} FROM {table_ref}"
        if filters:
            query += f" WHERE {filters}"
        if order_by:
            query += f" ORDER BY {order_by}"
        query += " OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"

        def _preview():
            cursor = conn.cursor()
            try:
                cursor.execute(query, [offset, limit])
                columns = [desc[0] for desc in cursor.description or []]
                return [self._format_row(dict(zip(columns, row))) for row in cursor.fetchall()]
            finally:
                cursor.close()

        return await asyncio.to_thread(_preview)

    async def execute_query(
        self,
        query: str,
        params: tuple = None,
        limit: int = 1000,
    ) -> List[Dict[str, Any]]:
        conn = await self._get_connection()

        def _execute():
            cursor = conn.cursor()
            try:
                cursor.execute(query, list(params or []))
                if not cursor.description:
                    return []
                columns = [desc[0] for desc in cursor.description]
                return [self._format_row(dict(zip(columns, row))) for row in cursor.fetchmany(limit)]
            finally:
                cursor.close()

        return await asyncio.to_thread(_execute)

    async def write_rows(
        self,
        table_name: str,
        rows: List[Dict[str, Any]],
        *,
        mode: str = "append",
    ) -> Dict[str, Any]:
        return await self.write_tables(
            [{"table_name": table_name, "rows": rows}],
            mode=mode,
        )

    async def write_tables(
        self,
        tables: List[Dict[str, Any]],
        *,
        mode: str = "append",
    ) -> Dict[str, Any]:
        """Write multiple tables in one DM transaction.

        DM uses the DB-API ``?`` placeholder style.  All identifiers are
        quoted from the already selected table mapping and all row values are
        bound parameters; no model-supplied SQL is accepted.
        """
        normalized_mode = str(mode or "append").strip().lower()
        if normalized_mode not in {"append", "replace"}:
            raise ValueError("写回方式只能是追加或替换")
        normalized_tables = [
            {
                "table_name": str(item.get("table_name") or "").strip(),
                "rows": [dict(row) for row in item.get("rows") or []],
            }
            for item in tables
        ]
        if any(not item["table_name"] for item in normalized_tables):
            raise ValueError("目标表名称不能为空")
        connection = await self._get_write_connection()
        return await asyncio.to_thread(
            self._write_tables_sync,
            connection,
            normalized_tables,
            normalized_mode,
        )

    def _write_tables_sync(
        self,
        connection,
        tables: List[Dict[str, Any]],
        mode: str,
    ) -> Dict[str, Any]:
        cursor = connection.cursor()
        inserted_count = 0
        try:
            for item in tables:
                owner, table_name = self._split_table_ref(item["table_name"])
                table_ref = self._quote_table(owner, table_name)
                rows = item["rows"]
                if mode == "replace":
                    cursor.execute(f"DELETE FROM {table_ref}")
                columns = []
                seen = set()
                for row in rows:
                    for key in row:
                        name = str(key)
                        if name not in seen:
                            columns.append(name)
                            seen.add(name)
                if not rows or not columns:
                    continue
                quoted_columns = ", ".join(self._quote_identifier(column) for column in columns)
                placeholders = ", ".join("?" for _ in columns)
                statement = f"INSERT INTO {table_ref} ({quoted_columns}) VALUES ({placeholders})"
                parameters = [tuple(row.get(column) for column in columns) for row in rows]
                executemany = getattr(cursor, "executemany", None)
                if callable(executemany):
                    executemany(statement, parameters)
                else:
                    for parameter in parameters:
                        cursor.execute(statement, list(parameter))
                inserted_count += len(rows)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
        return {
            "inserted_count": inserted_count,
            "replaced": mode == "replace",
            "table_count": len(tables),
        }

    async def close(self):
        connections = []
        if self._conn:
            connections.append(self._conn)
            self._conn = None
        if self._write_conn:
            connections.append(self._write_conn)
            self._write_conn = None
        for connection in connections:
            await asyncio.to_thread(connection.close)

    def _split_table_ref(self, table_name: str) -> tuple[str, str]:
        raw = str(table_name or "").strip()
        if "." in raw:
            owner, table = raw.split(".", 1)
            return owner.strip('"').upper(), table.strip('"').upper()
        return self._owner, raw.strip('"').upper()

    def _quote_table(self, owner: str, table_name: str) -> str:
        owner = str(owner or "").strip('"').replace('"', '""')
        table_name = str(table_name or "").strip('"').replace('"', '""')
        if owner:
            return f'"{owner}"."{table_name}"'
        return f'"{table_name}"'

    def _quote_identifier(self, value: str) -> str:
        return f'"{str(value or "").replace(chr(34), chr(34) * 2)}"'

    @staticmethod
    def _json_safe(value):
        """将 dmPython 返回的 Decimal / bytes / datetime 转为 JSON 可序列化值。"""
        from decimal import Decimal

        if isinstance(value, Decimal):
            return int(value) if value == value.to_integral_value() else float(value)
        if isinstance(value, (bytes, bytearray)):
            raw = bytes(value)
            try:
                # 先按文本解码（UTF-8 → GB18030 → GBK），兼容中文企业现场的
                # GBK/GB18030 库；绝不静默 `errors="replace"` 把 `�` 写进证据。
                text, _encoding = decode_bytes_auto(raw)
                return text
            except UnicodeDecodeError:
                # 真正的二进制列（BLOB/BINARY）无法当文本：返回显式标记，
                # 让 AI/审计看到"这是二进制"，而不是一段看似可用的乱码。
                logger.warning(
                    "DM 字段值不是可解码文本（%s bytes），已返回二进制标记",
                    len(raw),
                )
                return f"<bytes:{len(raw)}B:0x{raw[:32].hex()}{'...' if len(raw) > 32 else ''}>"
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return value

    def _format_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        from decimal import Decimal

        result = {}
        for key, value in row.items():
            # Business values retain native precision for mapping/identity.
            # Metadata still uses _json_safe above; HTTP owns JSON encoding.
            result[key] = value if isinstance(value, Decimal) else self._json_safe(value)
        return result
