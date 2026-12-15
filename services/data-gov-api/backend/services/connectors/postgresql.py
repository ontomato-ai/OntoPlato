"""PostgreSQL 连接器 - HARD 节点"""
from typing import Dict, List, Any, Optional
import asyncpg
from services.connectors.base import BaseConnector, declared_primary_key_from_columns
from app.log_config import get_logger

logger = get_logger(__name__)

# pg_class.relkind → 平台来源对象种类（2026-10-10：视图/物化视图也是可选来源）。
_SOURCE_OBJECT_KINDS: Dict[str, str] = {
    "r": "table",
    "p": "partitioned_table",
    "v": "view",
    "m": "materialized_view",
}


class PostgreSQLConnector(BaseConnector):
    """PostgreSQL 连接器（HARD 节点）

    使用 asyncpg 异步驱动，从 pg_catalog + information_schema 读取元数据。
    """

    supports_writeback = True

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._pool: Optional["asyncpg.Pool"] = None
        self._default_schema = self.config.get("schema") or "public"

    async def connect(self) -> bool:
        try:
            pool = await self._get_pool()
            await pool.fetchrow("SELECT 1")
            return True
        except Exception:
            raise

    async def _get_pool(self) -> "asyncpg.Pool":
        if self._pool is None:
            self._pool = await asyncpg.create_pool(
                host=self.config.get("host", "localhost"),
                port=self.config.get("port", 5432),
                user=self.config.get("user", self.config.get("username", "postgres")),
                password=self.config.get("password", ""),
                database=self.config.get("database", "postgres"),
                min_size=1, max_size=5,
            )
        return self._pool

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        schemas = []
        schema_name = self._default_schema
        # 2026-10-10（目标 ⑤ 的一半）：**视图/物化视图也是可选来源**。
        # 过去只列 `pg_catalog.pg_tables`（只有表），于是"对象的数据行来自 join 结果"
        # 这类形态在平台里无解——用户只能回源库建实体表。现在按 relkind 收集：
        #   r=普通表 p=分区表 v=视图 m=物化视图（不取 f 外部表：读取语义由 FDW 决定，风险不同）
        # 视图没有 PK 约束，身份由**列级唯一性**（样本校验）确定，与普通无主键表同一条路。
        table_rows = await pool.fetch(
            "SELECT c.relname AS table_name, c.relkind::text AS relkind "
            "FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = $1 AND c.relkind IN ('r', 'p', 'v', 'm') "
            "ORDER BY c.relname",
            schema_name,
        )
        table_names = [row["table_name"] for row in table_rows]
        table_kinds = {
            str(row["table_name"]): str(row["relkind"]) for row in table_rows
        }
        if not table_names:
            return []

        # 集合式元数据读取：整个 schema 固定 4 个往返，替代逐表 4N 个往返。
        # 大库（数百张表）下可把 Schema 获取从分钟级降到秒级。
        # ``attnum`` 是列的**稳定物理身份**：`ALTER TABLE ... RENAME COLUMN` 不改
        # attnum（只有 DROP/重建才会变），Schema Drift 检测靠它把"改名"与
        # "删一列 + 加一列"区分开（此前没带 physical_id，PG 源的列改名一律被报成
        # 新增 + 删除，删除还被判成 high risk）。
        columns_rows = await pool.fetch(
            "SELECT c.table_name, c.column_name, c.data_type, c.is_nullable, c.column_default, "
            "c.character_maximum_length, c.numeric_precision, c.numeric_scale, "
            "a.attnum::text AS physical_id, "
            # 列注释（COMMENT ON COLUMN）：PG 注释存在 pg_description，必须用 col_description 取；
            # 此前连接器硬编码 comment=""，DDL 里写好的中文注释一律读不到（2026-09-24 修）。
            "col_description(cl.oid, a.attnum) AS comment "
            "FROM information_schema.columns c "
            "JOIN pg_catalog.pg_class cl ON cl.relname = c.table_name "
            "JOIN pg_catalog.pg_namespace n ON n.oid = cl.relnamespace AND n.nspname = c.table_schema "
            "JOIN pg_catalog.pg_attribute a ON a.attrelid = cl.oid AND a.attname = c.column_name "
            "WHERE c.table_schema = $1 AND c.table_name = ANY($2::text[]) "
            "  AND a.attnum > 0 AND NOT a.attisdropped "
            "ORDER BY c.table_name, c.ordinal_position",
            schema_name,
            table_names,
        )
        pk_rows = await pool.fetch(
            "SELECT c.relname AS table_name, a.attname "
            "FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE n.nspname = $1 AND i.indisprimary",
            schema_name,
        )
        fk_rows = await pool.fetch(
            "SELECT src.relname AS table_name, fk.conname AS constraint_name, sa.attname AS column_name, "
            "dst.relname AS referenced_table, dn.nspname AS referenced_schema, "
            "da.attname AS referenced_column, cols.position AS constraint_position, "
            "cardinality(fk.conkey) AS constraint_size "
            "FROM pg_constraint fk "
            "JOIN pg_class src ON src.oid = fk.conrelid "
            "JOIN pg_namespace sn ON sn.oid = src.relnamespace "
            "JOIN pg_class dst ON dst.oid = fk.confrelid "
            "JOIN pg_namespace dn ON dn.oid = dst.relnamespace "
            "CROSS JOIN LATERAL unnest(fk.conkey, fk.confkey) WITH ORDINALITY "
            "  AS cols(source_attnum, target_attnum, position) "
            "JOIN pg_attribute sa ON sa.attrelid = src.oid AND sa.attnum = cols.source_attnum "
            "JOIN pg_attribute da ON da.attrelid = dst.oid AND da.attnum = cols.target_attnum "
            "WHERE sn.nspname = $1 AND fk.contype = 'f' AND fk.convalidated "
            "  AND src.relname = ANY($2::text[])",
            schema_name,
            table_names,
        )
        # 行数优先取 pg_class 的统计估计（O(1)），避免大表 COUNT(*) 全表扫描；
        # 未 ANALYZE（-1/0）的表回退精确 COUNT 保证空表/新表计数正确。
        # 同时取 ``oid`` 作为表的稳定物理身份（`ALTER TABLE ... RENAME TO` 不改 oid），
        # 供结构变更检测识别"表改名"而非"删表 + 建表"。
        count_rows = await pool.fetch(
            "SELECT c.relname AS table_name, GREATEST(c.reltuples, 0)::bigint AS row_count, "
            "c.oid::text AS physical_id, "
            # 表注释（COMMENT ON TABLE）：PG 存在 pg_description，用 obj_description 取。
            "obj_description(c.oid, 'pg_class') AS comment "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = $1 AND c.relname = ANY($2::text[]) "
            "  AND c.relkind IN ('r', 'p', 'v', 'm')",
            schema_name,
            table_names,
        )
        estimated_counts = {
            row["table_name"]: int(row["row_count"] or 0)
            for row in count_rows
        }
        table_comments = {
            row["table_name"]: str(row.get("comment") or "")
            for row in count_rows
        }
        table_physical_ids = {
            row["table_name"]: str(row["physical_id"])
            for row in count_rows
            if row.get("physical_id")
        }

        columns_by_table: Dict[str, list] = {name: [] for name in table_names}
        for row in columns_rows:
            columns_by_table[row["table_name"]].append({
                "name": row["column_name"],
                "type": row["data_type"],
                "comment": str(row.get("comment") or ""),
                "nullable": row["is_nullable"] == "YES",
                "default": row["column_default"],
                "max_length": row["character_maximum_length"],
                "precision": row["numeric_precision"],
                "scale": row["numeric_scale"],
                "primary_key": False,
                # 列稳定物理身份（pg_attribute.attnum）：改名不变，用于识别 rename。
                "physical_id": str(row["physical_id"]) if row.get("physical_id") else None,
            })
        pk_by_table: Dict[str, set] = {name: set() for name in table_names}
        for row in pk_rows:
            pk_by_table.setdefault(row["table_name"], set()).add(row["attname"])
        for table_name, cols in columns_by_table.items():
            for col in cols:
                if col["name"] in pk_by_table.get(table_name, set()):
                    col["primary_key"] = True
        fks_by_table: Dict[str, list] = {name: [] for name in table_names}
        for row in fk_rows:
            fks_by_table.setdefault(row["table_name"], []).append({
                "column": row["column_name"],
                "referenced_schema": row["referenced_schema"],
                "referenced_table": row["referenced_table"],
                "referenced_table_ref": (
                    f"{row['referenced_schema']}.{row['referenced_table']}"
                    if row["referenced_schema"] else row["referenced_table"]
                ),
                "referenced_column": row["referenced_column"],
                "constraint_name": row["constraint_name"],
                "constraint_position": row["constraint_position"],
                "constraint_size": row["constraint_size"],
            })

        for table_name in table_names:
            estimated = estimated_counts.get(table_name, -1)
            relkind = table_kinds.get(table_name, "r")
            if estimated > 0:
                row_count = estimated
            elif relkind == "v":
                # 普通视图没有统计信息，COUNT(*) 等于把视图整个跑一遍（跨表 join 的视图可能
                # 非常贵）。行数未知就如实给 None，不猜、也不偷偷扫全表。
                row_count = None
            else:
                safe = self._qualify_table_name(schema_name, table_name)
                row_count = int(await pool.fetchval(f"SELECT COUNT(*) FROM {safe}") or 0)
            source_object_kind = _SOURCE_OBJECT_KINDS.get(relkind, "table")
            schemas.append({
                "table_name": table_name,
                "schema_name": schema_name,
                "table_ref": f"{schema_name}.{table_name}",
                "comment": table_comments.get(table_name, ""),
                "columns": columns_by_table[table_name],
                # 表级主键：PG 的 PK 是单独查出来的（`pk_rows`），这里必须回填成表级
                # （否则 TableSchema.primary_key 为空、身份就绪给不出 declared）。
                "primary_key": declared_primary_key_from_columns(columns_by_table[table_name]),
                "foreign_keys": fks_by_table.get(table_name, []),
                "row_count": row_count,
                # 来源对象种类：表 / 分区表 / 视图 / 物化视图。UI 与治理面据此区分
                # "这是一张表"还是"这是一个视图"（视图没有 PK 约束，身份只能靠列唯一性）。
                "source_object_kind": source_object_kind,
                # 表稳定物理身份（pg_class.oid）：改名不变。两处都给——
                # ① 顶层 `physical_id` 供 canonical schema document（源结构观测快照）；
                # ② `semantic_metadata.physical_id` 供落库的 table_schemas 缓存与旧比对路径。
                "physical_id": table_physical_ids.get(table_name),
                "semantic_metadata": {
                    **(
                        {"physical_id": table_physical_ids[table_name]}
                        if table_name in table_physical_ids
                        else {}
                    ),
                    "source_object_kind": source_object_kind,
                },
            })
        return schemas

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        lookup_schema, lookup_table = self._split_table_ref(table_name)
        schemas = await self.fetch_schemas()
        for s in schemas:
            if s["table_name"] != lookup_table:
                continue
            if lookup_schema and s.get("schema_name") != lookup_schema:
                continue
            return s
        return None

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
        schema_name, pure_table_name = self._split_table_ref(table_name)
        safe = self._qualify_table_name(schema_name, pure_table_name)
        # filters / order_by / columns 由调用方按 schema 白名单构造（受控下推），此处只透传。
        query = f"SELECT {columns or '*'} FROM {safe}"
        if filters:
            query += f" WHERE {filters}"
        if order_by:
            query += f" ORDER BY {order_by}"
        query += " LIMIT $1 OFFSET $2"
        
        async with pool.acquire() as conn:
            records = await conn.fetch(query, limit, offset)
            return [dict(r) for r in records]

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        pool = await self._get_pool()
        if "LIMIT" not in query.upper():
            query = f"{query} LIMIT {limit}"
        rows = await pool.fetch(query, *(params or []))
        return [dict(r) for r in rows]

    async def write_rows(
        self,
        table_name: str,
        rows: List[Dict[str, Any]],
        *,
        mode: str = "append",
    ) -> Dict[str, Any]:
        """Insert generated rows using one database transaction.

        The table must already exist.  Identifiers are quoted and values are
        always bound parameters; no model-supplied SQL is executed.
        """
        normalized_mode = str(mode or "append").strip().lower()
        if normalized_mode not in {"append", "replace"}:
            raise ValueError("写回方式只能是追加或替换")
        pool = await self._get_pool()
        schema_name, pure_table_name = self._split_table_ref(table_name)
        safe_table = self._qualify_table_name(schema_name, pure_table_name)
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
            async with conn.transaction():
                if normalized_mode == "replace":
                    await conn.execute(f"DELETE FROM {safe_table}")
                if normalized_rows and columns:
                    safe_columns = ", ".join(self._quote_identifier(column) for column in columns)
                    placeholders = ", ".join(f"${index}" for index in range(1, len(columns) + 1))
                    statement = f"INSERT INTO {safe_table} ({safe_columns}) VALUES ({placeholders})"
                    await conn.executemany(
                        statement,
                        [tuple(row.get(column) for column in columns) for row in normalized_rows],
                    )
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
            async with conn.transaction():
                for item in tables:
                    table_name = str(item.get("table_name") or "")
                    schema_name, pure_table_name = self._split_table_ref(table_name)
                    safe_table = self._qualify_table_name(schema_name, pure_table_name)
                    normalized_rows = [dict(row) for row in item.get("rows") or []]
                    if normalized_mode == "replace":
                        await conn.execute(f"DELETE FROM {safe_table}")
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
                    safe_columns = ", ".join(self._quote_identifier(column) for column in columns)
                    placeholders = ", ".join(f"${index}" for index in range(1, len(columns) + 1))
                    statement = f"INSERT INTO {safe_table} ({safe_columns}) VALUES ({placeholders})"
                    await conn.executemany(
                        statement,
                        [tuple(row.get(column) for column in columns) for row in normalized_rows],
                    )
                    total += len(normalized_rows)
        return {"inserted_count": total, "replaced": normalized_mode == "replace", "table_count": len(tables)}

    async def close(self):
        if self._pool:
            await self._pool.close()
            self._pool = None

    def _split_table_ref(self, table_name: str) -> tuple[str, str]:
        raw = str(table_name or "")
        if "." in raw:
            schema_name, pure_table_name = raw.split(".", 1)
            return schema_name.strip('"'), pure_table_name.strip('"')
        return self._default_schema, raw.strip('"')

    def _quote_identifier(self, value: str) -> str:
        return f'"{str(value or "").replace(chr(34), chr(34) * 2)}"'

    def _qualify_table_name(self, schema_name: str, table_name: str) -> str:
        return f"{self._quote_identifier(schema_name)}.{self._quote_identifier(table_name)}"
