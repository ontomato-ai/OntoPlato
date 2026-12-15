"""从目标库目录读取表结构，供存量库补索引与索引体检使用。

不依赖发布计划：存量库往往早就同步完了，重新发布一次才能建索引不合理。
只认平台自己创建的表（对象表带 `object_id`，关系表是 `lnk_` / `_link` 命名），
不碰同一 schema 下别的系统留下的表。
"""
from __future__ import annotations

from typing import Any


_PG_COLUMNS = """
SELECT table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema = %s
ORDER BY table_name, ordinal_position
"""

_PG_PRIMARY = """
SELECT cls.relname, att.attname, keys.ord
FROM pg_catalog.pg_index AS idx
JOIN pg_catalog.pg_class AS cls ON cls.oid = idx.indrelid
JOIN pg_catalog.pg_namespace AS ns ON ns.oid = cls.relnamespace
CROSS JOIN LATERAL unnest(idx.indkey) WITH ORDINALITY AS keys(attnum, ord)
JOIN pg_catalog.pg_attribute AS att ON att.attrelid = cls.oid AND att.attnum = keys.attnum
WHERE ns.nspname = %s AND idx.indisprimary
ORDER BY cls.relname, keys.ord
"""

_PG_FOREIGN = """
SELECT cls.relname, att.attname
FROM pg_catalog.pg_constraint AS con
JOIN pg_catalog.pg_class AS cls ON cls.oid = con.conrelid
JOIN pg_catalog.pg_namespace AS ns ON ns.oid = cls.relnamespace
CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS keys(attnum, ord)
JOIN pg_catalog.pg_attribute AS att ON att.attrelid = cls.oid AND att.attnum = keys.attnum
WHERE ns.nspname = %s AND con.contype = 'f'
ORDER BY cls.relname, keys.ord
"""

_PG_TABLE_STATS = """
SELECT relname, n_live_tup, seq_scan, idx_scan
FROM pg_catalog.pg_stat_user_tables
WHERE schemaname = %s
"""

_PG_INDEX_STATS = """
SELECT indexrelname AS index_name, idx_scan
FROM pg_catalog.pg_stat_user_indexes
WHERE schemaname = %s
"""

_MYSQL_COLUMNS = """
SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = %s
ORDER BY TABLE_NAME, ORDINAL_POSITION
"""

_MYSQL_PRIMARY = """
SELECT TABLE_NAME, COLUMN_NAME
FROM INFORMATION_SCHEMA.STATISTICS
WHERE TABLE_SCHEMA = %s AND INDEX_NAME = 'PRIMARY'
ORDER BY TABLE_NAME, SEQ_IN_INDEX
"""

_MYSQL_FOREIGN = """
SELECT TABLE_NAME, COLUMN_NAME
FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL
ORDER BY TABLE_NAME, ORDINAL_POSITION
"""

_MYSQL_TABLE_STATS = """
SELECT TABLE_NAME, TABLE_ROWS
FROM INFORMATION_SCHEMA.TABLES
WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'
"""

_DM_COLUMNS = """
SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE
FROM ALL_TAB_COLUMNS
WHERE OWNER = ?
ORDER BY TABLE_NAME, COLUMN_ID
"""

_DM_PRIMARY = """
SELECT con.TABLE_NAME, col.COLUMN_NAME, col.POSITION
FROM ALL_CONSTRAINTS con
JOIN ALL_CONS_COLUMNS col
  ON col.OWNER = con.OWNER AND col.CONSTRAINT_NAME = con.CONSTRAINT_NAME
WHERE con.OWNER = ? AND con.CONSTRAINT_TYPE = 'P'
ORDER BY con.TABLE_NAME, col.POSITION
"""

_DM_FOREIGN = """
SELECT con.TABLE_NAME, col.COLUMN_NAME
FROM ALL_CONSTRAINTS con
JOIN ALL_CONS_COLUMNS col
  ON col.OWNER = con.OWNER AND col.CONSTRAINT_NAME = con.CONSTRAINT_NAME
WHERE con.OWNER = ? AND con.CONSTRAINT_TYPE = 'R'
ORDER BY con.TABLE_NAME, col.POSITION
"""

METADATA_PREFIX = "_datagov_"
# 关系表命名：`lnk_<hash>`（同对多关系）或 `{from}_{to}_link`（普通多对多）。
LINK_PREFIX = "lnk_"
LINK_SUFFIX = "_link"
IDENTITY_COLUMN = "object_id"
PLATFORM_CLASS_TABLE = "_datagov_ontology_classes"

# 目标库自己的类登记表：老库如果对象表没有 object_id，靠它才能认出来。
_PG_PLATFORM_TABLES = 'SELECT metadata_key FROM {ref}'
_MYSQL_PLATFORM_TABLES = 'SELECT metadata_key FROM {ref}'
_DM_PLATFORM_TABLES = 'SELECT "metadata_key" FROM {ref}'



def is_platform_table(name: str, columns, registered: set[str] | None = None) -> bool:
    """只认平台建的表。

    优先信任目标库里的 `_datagov_ontology_classes` 登记（`registered`）：老库的对象表
    未必带 `object_id`。没有登记表时退回结构特征：对象表带 object_id，关系表按命名。
    """
    if not name or name.startswith(METADATA_PREFIX):
        return False
    if registered and name in registered:
        return True
    if IDENTITY_COLUMN in columns:
        return True
    return name.startswith(LINK_PREFIX) or name.endswith(LINK_SUFFIX)


def _quote(ddl, value: str) -> str:
    quote = "`" if ddl.target_type == "mysql" else '"'
    return quote + str(value).replace(quote, quote * 2) + quote


async def load_platform_tables(ddl, schema: str) -> set[str]:
    """读目标库里的类登记表；表不存在或没权限时返回空集，退回结构启发式。"""
    ref = f"{_quote(ddl, schema)}.{_quote(ddl, PLATFORM_CLASS_TABLE)}"
    if ddl.target_type == "postgresql":
        statement = _PG_PLATFORM_TABLES
    elif ddl.target_type == "mysql":
        statement = _MYSQL_PLATFORM_TABLES
    else:
        statement = _DM_PLATFORM_TABLES
    try:
        rows = await ddl.query(statement.format(ref=ref))
    except Exception:  # noqa: BLE001 - 老库没有登记表是正常情况
        return set()
    return {str(row[0]) for row in rows if row and row[0]}


def _empty_table() -> dict[str, Any]:
    return {"columns": {}, "primary_key": [], "foreign_columns": []}


async def load_catalog(ddl, schema: str) -> dict[str, dict[str, Any]]:
    """读取 schema 下的平台表结构；返回 {表名: {columns, primary_key, foreign_columns}}。"""
    tables: dict[str, dict[str, Any]] = {}
    if ddl.target_type == "postgresql":
        column_rows = await ddl.query(_PG_COLUMNS, (schema,))
        primary_rows = await ddl.query(_PG_PRIMARY, (schema,))
        foreign_rows = await ddl.query(_PG_FOREIGN, (schema,))
    elif ddl.target_type == "mysql":
        column_rows = await ddl.query(_MYSQL_COLUMNS, (schema,))
        primary_rows = await ddl.query(_MYSQL_PRIMARY, (schema,))
        foreign_rows = await ddl.query(_MYSQL_FOREIGN, (schema,))
    else:
        column_rows = await ddl.query(_DM_COLUMNS, (schema,))
        primary_rows = await ddl.query(_DM_PRIMARY, (schema,))
        foreign_rows = await ddl.query(_DM_FOREIGN, (schema,))

    for row in column_rows:
        table, column, data_type = str(row[0]), str(row[1]), str(row[2] or "")
        tables.setdefault(table, _empty_table())["columns"][column] = data_type
    for table, column, _position in primary_rows:
        tables.setdefault(str(table), _empty_table())["primary_key"].append(str(column))
    for table, column in foreign_rows:
        entry = tables.setdefault(str(table), _empty_table())
        # 同一列可能同时属于多个外键，去重但保留声明顺序。
        if str(column) not in entry["foreign_columns"]:
            entry["foreign_columns"].append(str(column))

    registered = await load_platform_tables(ddl, schema)
    return {
        name: entry
        for name, entry in tables.items()
        if is_platform_table(name, entry["columns"], registered) and entry["columns"]
    }


async def load_usage_stats(ddl, schema: str) -> dict[str, Any]:
    """读取表规模与索引使用情况。

    PostgreSQL 有扫描次数与索引命中；MySQL 只有估算行数（没有索引命中统计）；
    达梦两者都没有。取不到就返回空，不伪装成 0。
    """
    if ddl.target_type == "postgresql":
        table_rows = await ddl.query(_PG_TABLE_STATS, (schema,))
        index_rows = await ddl.query(_PG_INDEX_STATS, (schema,))
    elif ddl.target_type == "mysql":
        table_rows = await ddl.query(_MYSQL_TABLE_STATS, (schema,))
        index_rows = []
    else:
        return {"supported": False, "tables": {}, "indexes": {}}

    tables = {
        str(row[0]): {
            "live_rows": int(row[1] or 0),
            "seq_scan": int(row[2] or 0) if len(row) > 2 else None,
            "idx_scan": int(row[3] or 0) if len(row) > 3 else None,
        }
        for row in table_rows
    }
    indexes = {str(row[0]): int(row[1] or 0) for row in index_rows}
    return {
        "supported": ddl.target_type == "postgresql",
        "tables": tables,
        "indexes": indexes,
    }
