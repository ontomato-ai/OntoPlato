"""SQL Server 连接器 - HARD 节点（pymssql / FreeTDS）

驱动选型（2026-09-24 用户拍板：改 pymssql，不再用 pyodbc）：

1. **离线交付**：pymssql 官方 wheel 自带静态 FreeTDS 与 SSL 支持，装一个 pip 包即可，
   不需要 Microsoft apt 源（msodbcsql18）与 unixODBC——麒麟等 RPM 离线环境尤其重要；
2. **与既有 SQL 契约一致**：`services/cdc_service._build_increment_query` 对所有数据库
   方言都用 ``%s``（pyformat）占位符，pymssql 正好是 pyformat；pyodbc 的 qmark（``?``）
   与它对不上，这也是「CDC 增量对 SQL Server 从未真正可用」的一个原因；
3. **连接参数按安装版本自省**：``encryption`` / ``tds_version`` 在旧版 pymssql 上不存在，
   只传当前 ``pymssql.connect`` 签名支持的键，避免版本差异直接抛 TypeError。

本连接器只做只读能力（连接测试 / 结构 / 预览 / 查询）；样例数据写回由
``ontology_generation_writeback`` 明确拒绝（oracle/sqlserver 只读），不要在此实现写回。
"""
from typing import Any, Dict, List, Optional
import asyncio
import inspect

import pymssql

from services.connectors.base import BaseConnector

_DEFAULT_PORT = 1433
_DEFAULT_SCHEMA = "dbo"
_DEFAULT_TDS_VERSION = "7.4"
# pymssql.connect 支持的参数（老版本可能没有 encryption / tds_version）
_CONNECT_PARAMS = frozenset(inspect.signature(pymssql.connect).parameters)


def get_sqlserver_driver_status(driver: Optional[str] = None) -> Dict[str, Any]:
    """报告 SQL Server 来源驱动的可用性。

    口径（2026-09-24 用户拍板）：SQL Server 源走 ``pymssql``（官方 wheel 自带静态
    FreeTDS 与 SSL），**不依赖** pyodbc / unixODBC / Microsoft ODBC Driver 18。

    这个函数保留 ``driver_status`` / ``driver_detail`` 的下发契约——``connector_manager``
    用它决定连接器目录里的 SQL Server 是否标「适配中」，前端读同一份数据——只是把探测
    对象从「系统 ODBC 驱动」换成「pymssql 包」。``driver`` 参数仅为兼容旧调用方保留：
    pymssql 下没有 ODBC 驱动名这一概念。
    """
    version = str(getattr(pymssql, "__version__", "") or "")
    # 能走到这里说明模块顶部的 ``import pymssql`` 已经成功，即驱动可用。
    return {
        "installed": True,
        "package": "pymssql",
        "package_version": version,
        "native_driver": "FreeTDS (bundled)",
        # 兼容字段：pymssql 自带 FreeTDS，没有可枚举的系统驱动列表。
        "available_drivers": [],
    }


class SQLServerConnector(BaseConnector):
    """SQL Server 连接器。

    使用 pymssql（FreeTDS）做最小稳定接入，通过 asyncio.to_thread 包装阻塞调用，
    承接连接测试、Schema 拉取、预览和查询四类硬能力。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._default_schema = self.config.get("schema") or _DEFAULT_SCHEMA

    # ---------------------------------------------------------------- 连接

    def _connect_kwargs(self) -> Dict[str, Any]:
        """把平台连接配置翻译成 pymssql.connect 参数（只发当前版本支持的键）。"""
        config = self.config
        trust_cert = config.get("trust_server_certificate")
        trust_cert = True if trust_cert is None else bool(trust_cert)
        encryption = str(config.get("encryption") or "").strip().lower()
        if not encryption:
            # 与旧 pyodbc 实现同口径：默认不强制加密（内网实例常见自签证书），
            # 显式配了 encrypt=yes/true 时才要求加密。
            encrypt_flag = str(config.get("encrypt") or "").strip().lower()
            encryption = "require" if encrypt_flag in {"yes", "true", "require", "1"} else ""
        desired: Dict[str, Any] = {
            "server": str(config.get("host") or config.get("server") or "localhost"),
            "port": int(config.get("port") or _DEFAULT_PORT),
            "user": str(config.get("user") or config.get("username") or "sa"),
            "password": str(config.get("password") or ""),
            "database": str(config.get("database") or "master"),
            "login_timeout": int(config.get("connect_timeout") or 10),
            "timeout": int(config.get("query_timeout") or 0),
            "charset": "UTF-8",
            "appname": "datagov",
            "tds_version": str(config.get("tds_version") or _DEFAULT_TDS_VERSION),
            # FreeTDS 需要显式开启 datetime2 支持，否则 DATETIME2 列取值不可靠
            "use_datetime2": True,
        }
        if encryption:
            desired["encryption"] = encryption
        if trust_cert:
            desired["trust_server_certificate"] = True
        return {key: value for key, value in desired.items() if key in _CONNECT_PARAMS}

    def _connect(self) -> Any:
        return pymssql.connect(**self._connect_kwargs())

    async def connect(self) -> bool:
        def _connect() -> bool:
            conn = self._connect()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT 1")
                return cursor.fetchone() is not None
            finally:
                conn.close()

        return await asyncio.to_thread(_connect)

    async def close(self):
        return None

    # ---------------------------------------------------------------- 结构

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        def _fetch() -> List[Dict[str, Any]]:
            conn = self._connect()
            try:
                cursor = conn.cursor()
                # 表注释 = 扩展属性 MS_Description（SQL Server 没有 Oracle 那样的
                # COMMENT ON；注释放在 sys.extended_properties，minor_id=0 表示表级）。
                # 此前连接器硬编码 comment=""，DDL/设计文档里写好的中文注释一律读不到
                # （2026-09-24 修）。
                cursor.execute(
                    """
                    SELECT t.TABLE_SCHEMA, t.TABLE_NAME,
                           CAST(ep.value AS NVARCHAR(MAX)) AS TABLE_COMMENT,
                           -- object_id 供 physical_id / semantic_metadata 使用
                           --（合并自 feature/v3-2-0 的物理身份口径，2026-09-28）
                           st.object_id AS TABLE_OBJECT_ID,
                           t.TABLE_TYPE AS TABLE_TYPE
                    FROM INFORMATION_SCHEMA.TABLES t
                    LEFT JOIN sys.tables st
                      ON st.name = t.TABLE_NAME
                     AND st.schema_id = SCHEMA_ID(t.TABLE_SCHEMA)
                    LEFT JOIN sys.extended_properties ep
                      ON ep.major_id = st.object_id AND ep.minor_id = 0
                     AND ep.name = 'MS_Description'
                    -- 2026-10-10：视图也是可选来源（原来只列 BASE TABLE）
                    WHERE t.TABLE_TYPE IN ('BASE TABLE', 'VIEW')
                    ORDER BY t.TABLE_SCHEMA, t.TABLE_NAME
                    """
                )
                tables = cursor.fetchall()
                schemas: List[Dict[str, Any]] = []
                for row in tables:
                    schema_name = row[0]
                    table_name = row[1]
                    is_view = str(row[4] if len(row) > 4 else "").upper() == "VIEW"
                    columns = self._fetch_columns(cursor, schema_name, table_name)
                    foreign_keys = self._fetch_foreign_keys(cursor, schema_name, table_name)
                    indexes = self._fetch_indexes(cursor, schema_name, table_name)
                    # 视图没有统计信息 → 不 COUNT(*)（等于把视图整个跑一遍），如实给 None
                    row_count = None if is_view else self._fetch_row_count(cursor, schema_name, table_name)
                    primary_keys = [column["name"] for column in columns if column.get("primary_key")]
                    schemas.append({
                        "table_name": table_name,
                        "schema_name": schema_name,
                        "table_ref": f"{schema_name}.{table_name}",
                        "comment": str(row[2]) if len(row) > 2 and row[2] else "",
                        "columns": columns,
                        "primary_key": primary_keys[0] if len(primary_keys) == 1 else None,
                        "foreign_keys": foreign_keys,
                        "indexes": indexes,
                        "row_count": row_count,
                        "source_object_kind": "view" if is_view else "table",
                        "physical_id": str(row[3]) if len(row) > 3 and row[3] is not None else None,
                        "semantic_metadata": {
                            **(
                                {"physical_id": str(row[3])}
                                if len(row) > 3 and row[3] is not None
                                else {}
                            ),
                            "source_object_kind": "view" if is_view else "table",
                        },
                    })
                return schemas
            finally:
                conn.close()

        return await asyncio.to_thread(_fetch)

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        lookup_schema, lookup_table = self._split_table_ref(table_name)
        schemas = await self.fetch_schemas()
        for schema in schemas:
            if schema["table_name"] != lookup_table:
                continue
            if lookup_schema and schema.get("schema_name") != lookup_schema:
                continue
            return schema
        return None

    def _fetch_columns(self, cursor, schema_name: str, table_name: str) -> List[Dict[str, Any]]:
        cursor.execute(
            """
            SELECT
                c.COLUMN_NAME,
                c.DATA_TYPE,
                c.IS_NULLABLE,
                c.COLUMN_DEFAULT,
                c.CHARACTER_MAXIMUM_LENGTH,
                c.NUMERIC_PRECISION,
                c.NUMERIC_SCALE,
                CASE WHEN pk.COLUMN_NAME IS NOT NULL THEN 1 ELSE 0 END AS IS_PRIMARY_KEY,
                -- column_id 供列的 physical_id 使用（合并自 feature/v3-2-0）
                sc.column_id,
                CAST(ep.value AS NVARCHAR(MAX)) AS COLUMN_COMMENT
            FROM INFORMATION_SCHEMA.COLUMNS c
            LEFT JOIN (
                SELECT ku.TABLE_SCHEMA, ku.TABLE_NAME, ku.COLUMN_NAME
                FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
                JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE ku
                  ON tc.CONSTRAINT_NAME = ku.CONSTRAINT_NAME
                 AND tc.TABLE_SCHEMA = ku.TABLE_SCHEMA
                WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
            ) pk
              ON pk.TABLE_SCHEMA = c.TABLE_SCHEMA
             AND pk.TABLE_NAME = c.TABLE_NAME
             AND pk.COLUMN_NAME = c.COLUMN_NAME
            LEFT JOIN sys.columns sc
              ON sc.object_id = OBJECT_ID(QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME))
             AND sc.name = c.COLUMN_NAME
            LEFT JOIN sys.extended_properties ep
              ON ep.major_id = sc.object_id AND ep.minor_id = sc.column_id
             AND ep.name = 'MS_Description'
            WHERE c.TABLE_SCHEMA = %s AND c.TABLE_NAME = %s
            ORDER BY c.ORDINAL_POSITION
            """,
            (schema_name, table_name),
        )
        rows = cursor.fetchall()
        return [
            {
                "name": row[0],
                "type": row[1],
                # 列注释 = 扩展属性 MS_Description（minor_id=column_id）。
                # 注意下标：8 是 sc.column_id（物理身份），9 才是注释。
                "comment": str(row[9]) if len(row) > 9 and row[9] else "",
                "nullable": str(row[2]).upper() == "YES",
                "default": row[3],
                "max_length": row[4],
                "precision": row[5],
                "scale": row[6],
                "primary_key": bool(row[7]),
                "physical_id": str(row[8]) if row[8] is not None else None,
            }
            for row in rows
        ]

    def _fetch_indexes(self, cursor, schema_name: str, table_name: str) -> List[Dict[str, Any]]:
        cursor.execute(
            """
            SELECT i.name, i.is_unique, i.is_primary_key, c.name, ic.key_ordinal
            FROM sys.tables t
            JOIN sys.schemas s ON s.schema_id = t.schema_id
            JOIN sys.indexes i ON i.object_id = t.object_id
            JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
            JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
            -- 占位符必须是 pymssql 的 pyformat %s（不能沿用 pyodbc 的 qmark ?）
            WHERE s.name = %s AND t.name = %s AND i.is_hypothetical = 0 AND i.name IS NOT NULL
            ORDER BY i.name, ic.key_ordinal
            """,
            # 2026-10-10 修：pymssql 的 `Cursor.execute(operation, params=None)` 只接受
            # **一个参数元组**；此前把 schema/table 当两个位置参数传（第三个实参），
            # 运行期直接 TypeError，会让整张来源表的 fetch_schemas 失败
            # （契约测试 `test_table_and_column_comments_come_from_extended_properties`
            # 用假游标同样只在 2~3 个位置参数内，正好把它暴露出来）。
            (schema_name, table_name),
        )
        grouped: Dict[str, Dict[str, Any]] = {}
        for name, is_unique, is_primary, column_name, _ordinal in cursor.fetchall():
            item = grouped.setdefault(
                str(name),
                {
                    "name": str(name),
                    "unique": bool(is_unique),
                    "primary": bool(is_primary),
                    "columns": [],
                },
            )
            item["columns"].append(str(column_name))
        return list(grouped.values())

    def _fetch_foreign_keys(self, cursor, schema_name: str, table_name: str) -> List[Dict[str, Any]]:
        # 外键必须用 ``sys.foreign_keys`` + ``sys.foreign_key_columns`` 解析**父表父列**。
        # 之前用 ``INFORMATION_SCHEMA.CONSTRAINT_COLUMN_USAGE``：在 SQL Server 里它只描述
        # **约束定义所在的表**（外键就是子表自己），于是被引用表/列全被填成子表子列——
        # 表现为「orders.customer_id → orders.customer_id」这种自引用假外键，污染关系推断
        # （2026-09-24 真机复现，与 Oracle 同一缺陷类）。
        cursor.execute(
            """
            SELECT
                child_col.name AS COLUMN_NAME,
                parent_schema.name AS REFERENCED_TABLE_SCHEMA,
                parent_table.name AS REFERENCED_TABLE_NAME,
                parent_col.name AS REFERENCED_COLUMN_NAME,
                fk.name AS CONSTRAINT_NAME
            FROM sys.foreign_keys fk
            JOIN sys.foreign_key_columns fkc
              ON fkc.constraint_object_id = fk.object_id
            JOIN sys.tables child_table
              ON child_table.object_id = fkc.parent_object_id
            JOIN sys.schemas child_schema
              ON child_schema.schema_id = child_table.schema_id
            JOIN sys.columns child_col
              ON child_col.object_id = fkc.parent_object_id
             AND child_col.column_id = fkc.parent_column_id
            JOIN sys.tables parent_table
              ON parent_table.object_id = fkc.referenced_object_id
            JOIN sys.schemas parent_schema
              ON parent_schema.schema_id = parent_table.schema_id
            JOIN sys.columns parent_col
              ON parent_col.object_id = fkc.referenced_object_id
             AND parent_col.column_id = fkc.referenced_column_id
            WHERE child_schema.name = %s AND child_table.name = %s
            ORDER BY fk.name, fkc.constraint_column_id
            """,
            (schema_name, table_name),
        )
        rows = cursor.fetchall()
        return [
            {
                "column": row[0],
                # 被引用表的 schema：跨 schema 外键必须带上（消费方优先读 referenced_table_ref）
                "referenced_schema": row[1],
                "referenced_table": row[2],
                "referenced_table_ref": f"{row[1]}.{row[2]}" if row[1] else row[2],
                "referenced_column": row[3],
                "constraint_name": row[4],
            }
            for row in rows
        ]

    def _fetch_row_count(self, cursor, schema_name: str, table_name: str) -> int:
        safe = self._qualify_table_name(schema_name, table_name)
        # 行数优先取 sys.partitions 的统计估计（O(1)），避免大表 COUNT(*) 全表扫描；
        # 估计为 0 时回退精确统计。
        try:
            cursor.execute(
                "SELECT SUM(rows) FROM sys.partitions "
                "WHERE object_id = OBJECT_ID(%s) AND index_id IN (0, 1)",
                (safe,),
            )
            row = cursor.fetchone()
            estimated = int((row or (None,))[0] or 0)
            if estimated > 0:
                return estimated
        except Exception:
            pass
        cursor.execute(f"SELECT COUNT(*) FROM {safe}")
        row = cursor.fetchone()
        return int(row[0] or 0) if row else 0

    # ---------------------------------------------------------------- 数据

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
        order_by: Optional[str] = None,
        columns: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        def _preview() -> List[Dict[str, Any]]:
            conn = self._connect()
            try:
                cursor = conn.cursor()
                schema_name, pure_table_name = self._split_table_ref(table_name)
                safe = self._qualify_table_name(schema_name, pure_table_name)
                projection = columns or "*"
                query = f"SELECT {projection} FROM {safe}"
                # filters / order_by / columns 与 MySQL 连接器同口径：调用方给的 SQL 片段只透传、
                # 不解析，由调用方（SourceDataReader）按 schema 白名单保证可信。
                if filters:
                    query += f" WHERE {filters}"
                # SQL Server 的 OFFSET/FETCH 必须有 ORDER BY：调用方给了就用它的排序键，
                # 否则退回按第 1 列排序（原行为）。
                query += f" ORDER BY {order_by or '1'} OFFSET %d ROWS FETCH NEXT %d ROWS ONLY"
                cursor.execute(query, (int(offset), int(limit)))
                columns_out = [col[0] for col in cursor.description]
                return [self._format_row(dict(zip(columns_out, row))) for row in cursor.fetchall()]
            finally:
                conn.close()

        return await asyncio.to_thread(_preview)

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        def _query() -> List[Dict[str, Any]]:
            conn = self._connect()
            try:
                cursor = conn.cursor()
                # 限量用 SET ROWCOUNT，而不是把查询包成派生表：
                # SQL Server 明确拒绝「派生表里带 ORDER BY 却不带 TOP/OFFSET/FOR XML」
                # （错误 1033），而 CDC 增量查询、质量查询都带 ORDER BY；
                # ROWCOUNT 对任意 SELECT 都生效、不改写调用方 SQL，且每次调用都开新连接，不残留。
                cursor.execute(f"SET ROWCOUNT {int(limit)}")
                cursor.execute(query, params or ())
                columns = [col[0] for col in cursor.description]
                return [self._format_row(dict(zip(columns, row))) for row in cursor.fetchall()]
            finally:
                try:
                    cursor.execute("SET ROWCOUNT 0")
                except Exception:
                    pass
                conn.close()

        return await asyncio.to_thread(_query)

    def _format_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for key, value in row.items():
            if hasattr(value, "isoformat"):
                result[key] = value.isoformat()
            elif isinstance(value, (bytes, bytearray)):
                result[key] = value.decode("utf-8", errors="replace")
            else:
                result[key] = value
        return result

    # ---------------------------------------------------------------- 工具

    def _split_table_ref(self, table_name: str) -> tuple[str, str]:
        raw = str(table_name or "")
        if "." in raw:
            schema_name, pure_table_name = raw.split(".", 1)
            return schema_name.strip("[]"), pure_table_name.strip("[]")
        return self._default_schema, raw.strip("[]")

    def _quote_identifier(self, value: str) -> str:
        return f"[{str(value or '').replace(']', ']]')}]"

    def _qualify_table_name(self, schema_name: str, table_name: str) -> str:
        return f"{self._quote_identifier(schema_name)}.{self._quote_identifier(table_name)}"
