"""目标数据库索引目录和在线 DDL，独立于发布事务。"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
import re
from typing import Any


class IndexDDLUnsupported(RuntimeError):
    """无法证明当前操作可使用在线方式执行。"""


@dataclass(frozen=True)
class IndexInfo:
    name: str
    columns: tuple[str | None, ...]
    valid: bool = True
    unique: bool = False
    primary: bool = False
    protected: bool = False
    plain: bool = True
    owner_token: str | None = None
    catalog_id: str | None = None

    def matches(self, columns: Sequence[str]) -> bool:
        return bool(columns) and self.valid and self.plain and self.columns == tuple(columns)

    @property
    def drop_safe(self) -> bool:
        return self.plain and not (self.unique or self.primary or self.protected)


_POSTGRESQL_INVENTORY = """
SELECT idx.relname, idx.oid, (i.indisvalid AND i.indisready AND i.indislive),
       i.indisunique, i.indisprimary,
       (i.indisreplident OR i.indisclustered OR i.indisexclusion OR idx.relkind <> 'i'
           OR EXISTS (SELECT 1 FROM pg_catalog.pg_constraint AS con WHERE con.conindid = idx.oid)
           OR EXISTS (SELECT 1 FROM pg_catalog.pg_inherits AS inh WHERE inh.inhrelid = idx.oid)),
       (am.amname = 'btree' AND i.indpred IS NULL AND i.indexprs IS NULL),
       k.position, a.attname,
       (i.indoption[(k.position - 1)::integer] = 0 AND op.opcdefault
           AND i.indcollation[(k.position - 1)::integer] = a.attcollation),
       pg_catalog.obj_description(idx.oid, 'pg_class')
FROM pg_catalog.pg_index AS i
JOIN pg_catalog.pg_class AS tbl ON tbl.oid = i.indrelid
JOIN pg_catalog.pg_namespace AS ns ON ns.oid = tbl.relnamespace
JOIN pg_catalog.pg_class AS idx ON idx.oid = i.indexrelid
JOIN pg_catalog.pg_am AS am ON am.oid = idx.relam
CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, position)
LEFT JOIN pg_catalog.pg_attribute AS a ON a.attrelid = tbl.oid AND a.attnum = k.attnum
LEFT JOIN pg_catalog.pg_opclass AS op ON op.oid = i.indclass[(k.position - 1)::integer]
WHERE ns.nspname = %s AND tbl.relname = %s {name_filter} AND k.position <= i.indnkeyatts
ORDER BY idx.relname, k.position
"""

# MySQL 5.7 的 INFORMATION_SCHEMA.STATISTICS 没有 IS_VISIBLE 列（8.0 才引入）。
# 直接查会让 5.7 目标的目录读取整段失败，连"已存在可复用索引"都判断不了。
_MYSQL_INVENTORY_VISIBLE = """
SELECT INDEX_NAME, NON_UNIQUE, INDEX_TYPE, SEQ_IN_INDEX, COLUMN_NAME, SUB_PART,
       COLLATION, IS_VISIBLE, INDEX_COMMENT
FROM INFORMATION_SCHEMA.STATISTICS
WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s {name_filter}
  AND (@@lower_case_table_names <> 0 OR (BINARY TABLE_SCHEMA = BINARY %s AND BINARY TABLE_NAME = BINARY %s))
ORDER BY INDEX_NAME, SEQ_IN_INDEX
"""

_MYSQL_INVENTORY_LEGACY = """
SELECT INDEX_NAME, NON_UNIQUE, INDEX_TYPE, SEQ_IN_INDEX, COLUMN_NAME, SUB_PART,
       COLLATION, 'YES' AS IS_VISIBLE, INDEX_COMMENT
FROM INFORMATION_SCHEMA.STATISTICS
WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s {name_filter}
  AND (@@lower_case_table_names <> 0 OR (BINARY TABLE_SCHEMA = BINARY %s AND BINARY TABLE_NAME = BINARY %s))
ORDER BY INDEX_NAME, SEQ_IN_INDEX
"""

_MYSQL_HAS_IS_VISIBLE = """
SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = 'information_schema' AND TABLE_NAME = 'STATISTICS' AND COLUMN_NAME = 'IS_VISIBLE'
"""

_MYSQL_FK_COLUMNS = """
SELECT CONSTRAINT_SCHEMA, TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION,
       COLUMN_NAME, REFERENCED_COLUMN_NAME,
       (TABLE_SCHEMA = %s AND TABLE_NAME = %s),
       (REFERENCED_TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME = %s)
FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
WHERE REFERENCED_TABLE_NAME IS NOT NULL AND
      ((TABLE_SCHEMA = %s AND TABLE_NAME = %s) OR (REFERENCED_TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME = %s))
ORDER BY CONSTRAINT_SCHEMA, TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION
"""

_DM_INVENTORY = """
SELECT i.INDEX_NAME, i.UNIQUENESS, i.INDEX_TYPE, i.STATUS, i.VISIBILITY,
       c.COLUMN_POSITION, c.COLUMN_NAME, c.DESCEND, t.COLUMN_NAME
FROM ALL_INDEXES i
LEFT JOIN ALL_IND_COLUMNS c ON c.INDEX_OWNER = i.OWNER AND c.INDEX_NAME = i.INDEX_NAME
    AND c.TABLE_OWNER = i.TABLE_OWNER AND c.TABLE_NAME = i.TABLE_NAME
LEFT JOIN ALL_TAB_COLUMNS t ON t.OWNER = i.TABLE_OWNER AND t.TABLE_NAME = i.TABLE_NAME
    AND t.COLUMN_NAME = c.COLUMN_NAME
WHERE i.TABLE_OWNER = ? AND i.TABLE_NAME = ? {name_filter}
ORDER BY i.INDEX_NAME, c.COLUMN_POSITION
"""

_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")
_OWNER_PREFIX = "datagov-index:"
# 平台生成索引的统一前缀。命名规则在 index_policy，前缀与自愈清理的判据共用此处，
# 避免两处各写一份后漂移成"能建不能清"。
INDEX_NAME_PREFIX = "dgidx_"


def _owner_token(comment: str | None) -> str | None:
    if not comment or not comment.startswith(_OWNER_PREFIX):
        return None
    token = comment[len(_OWNER_PREFIX):]
    return token if _TOKEN.fullmatch(token) else None


def _groups(rows: Sequence[Sequence[Any]]) -> dict[str, list[Sequence[Any]]]:
    groups: dict[str, list[Sequence[Any]]] = defaultdict(list)
    for row in rows:
        groups[row[0]].append(row)
    return groups


def _postgresql_indexes(rows: Sequence[Sequence[Any]]) -> list[IndexInfo]:
    return [
        IndexInfo(
            name, tuple(r[8] for r in keys), valid=bool(keys[0][2]), unique=bool(keys[0][3]),
            primary=bool(keys[0][4]), protected=bool(keys[0][5]),
            plain=bool(keys[0][6]) and all(r[8] is not None and r[9] for r in keys),
            owner_token=_owner_token(keys[0][10]), catalog_id=str(keys[0][1]),
        )
        for name, keys in _groups(rows).items()
    ]


def _mysql_indexes(rows: Sequence[Sequence[Any]], fk_rows: Sequence[Sequence[Any]]) -> list[IndexInfo]:
    fk_columns = defaultdict(list)
    for schema, table, name, pos, child_col, parent_col, child, parent in fk_rows:
        if child:
            fk_columns[(schema, table, name, "child")].append((pos, child_col))
        if parent:
            fk_columns[(schema, table, name, "parent")].append((pos, parent_col))
    prefixes = [tuple(col for _, col in sorted(keys)) for keys in fk_columns.values()]
    result = []
    for name, keys in _groups(rows).items():
        columns = tuple(r[4] for r in keys)
        result.append(IndexInfo(
            name, columns, valid=keys[0][7] == "YES", unique=keys[0][1] == 0,
            primary=name == "PRIMARY", protected=any(columns[:len(p)] == p for p in prefixes),
            plain=all(r[2] == "BTREE" and r[4] is not None and r[5] is None and r[6] == "A" for r in keys),
            owner_token=_owner_token(keys[0][8]),
        ))
    return result


def _dm_indexes(rows: Sequence[Sequence[Any]]) -> list[IndexInfo]:
    return [
        IndexInfo(
            name, tuple(r[6] for r in keys), valid=keys[0][3] == "VALID" and keys[0][4] == "VISIBLE",
            unique=keys[0][1] == "UNIQUE", protected=True,
            # 达梦目录里升序列的 DESCEND 取值随版本不同（ASC / 空），只把明确的
            # DESC 判成不可复用，避免把在线建的普通索引误判为不可识别。
            plain=keys[0][2] == "NORMAL" and all(
                r[6] is not None and str(r[7] or "").upper() != "DESC" and r[8] == r[6] for r in keys
            ),
        )
        for name, keys in _groups(rows).items()
    ]


_DEFAULT_LOCK_TIMEOUT_SECONDS = 5
_DEFAULT_STATEMENT_TIMEOUT_SECONDS = 1800


def _timeout_setting(target: dict[str, Any], key: str, default: int) -> int:
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    policy = config.get("index_maintenance")
    if not isinstance(policy, dict):
        return default
    try:
        value = int(policy.get(key, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _policy_flag(target: dict[str, Any], key: str) -> bool:
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    policy = config.get("index_maintenance")
    return isinstance(policy, dict) and policy.get(key) is True


class IndexDDL:
    """复用 sink 的连接工厂，连接、查询与关闭均在同一专用线程完成。"""

    def __init__(self, target_type: str, sink: Any) -> None:
        if target_type not in {"postgresql", "mysql", "dm"}:
            raise IndexDDLUnsupported(f"不支持的索引维护目标类型：{target_type}")
        self.target_type = target_type
        self._sink = sink
        self._executor: ThreadPoolExecutor | None = None
        self._connection = None
        self._lock_timeout = _timeout_setting(
            getattr(sink, "target", {}) or {}, "lock_timeout_seconds", _DEFAULT_LOCK_TIMEOUT_SECONDS
        )
        self._statement_timeout = _timeout_setting(
            getattr(sink, "target", {}) or {}, "statement_timeout_seconds", _DEFAULT_STATEMENT_TIMEOUT_SECONDS
        )
        # MySQL 5.7 没有 IS_VISIBLE；探测一次，整个连接生命周期复用。
        self._mysql_invisible_supported: bool | None = None
        # 达梦只有普通 DROP INDEX（会短暂持有排他锁），默认拒绝，靠目标配置显式放行。
        self._allow_offline_drop = _policy_flag(getattr(sink, "target", {}) or {}, "allow_offline_drop")

    async def __aenter__(self) -> IndexDDL:
        if self._executor is not None:
            raise RuntimeError("索引维护连接已打开")
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="target-index-ddl")
        try:
            await self._run(self._connect)
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *_: Any) -> None:
        executor = self._executor
        try:
            await self._run(self._close)
        finally:
            self._executor = None
            if executor is not None:
                executor.shutdown(wait=False)

    async def _run(self, fn: Any, *args: Any) -> Any:
        if self._executor is None:
            raise RuntimeError("索引维护连接尚未打开")
        pending = asyncio.get_running_loop().run_in_executor(self._executor, partial(fn, *args))
        # 避免调用方取消后提前退出维护上下文，而 DB-API 线程仍在执行 DDL。
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            try:
                await asyncio.shield(pending)
            except Exception:
                pass
            raise

    def _connect(self) -> None:
        if getattr(self._sink, "connection", None) is not None:
            raise RuntimeError("索引维护需要独立的目标连接")
        self._connection = self._connect_default()
        if self.target_type == "postgresql":
            self._connection.autocommit = True
            # 会话级锁等待上限：CREATE INDEX CONCURRENTLY 的收尾阶段需要短暂排他锁，
            # 目标库有长事务时应尽快失败而不是把同步目标拖住。
            self._query(f"SET lock_timeout = '{self._lock_timeout}s'")
            self._query(f"SET statement_timeout = '{self._statement_timeout}s'")
        elif self.target_type == "mysql":
            self._query(f"SET SESSION lock_wait_timeout = {self._lock_timeout}")
        else:
            self._connection.autoCommit = True

    def _connect_default(self) -> Any:
        # 重用各目标插件的配置解析。自定义连接工厂仍由 sink 处理。
        from app.targets.plugins.dm.driver import connect_dm
        from app.targets.plugins.mysql.driver import connect_mysql, mysql_connection_params
        from app.targets.plugins.postgresql.driver import connect_postgresql, postgresql_connection_params

        factory = getattr(self._sink, "connection_factory", None)
        if self.target_type == "dm" and factory is connect_dm:
            # 目录只读连接绝不能触发驱动的自动建模式。dmPython 登录超时默认为 5000 毫秒。
            return connect_dm(self._sink.target, auto_commit=True, switch_schema=False)
        if self.target_type == "postgresql" and factory is connect_postgresql:
            import psycopg

            return psycopg.connect(**postgresql_connection_params(self._sink.target), connect_timeout=5)
        if self.target_type == "mysql" and factory is connect_mysql:
            import pymysql

            params = mysql_connection_params(self._sink.target)
            params.update(connect_timeout=5, autocommit=True)
            return pymysql.connect(**params)
        return asyncio.run(self._sink._connect())

    def _close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _query(self, sql: str, params: tuple[str, ...] = (), fetch: bool = False) -> list:
        if self._connection is None:
            raise RuntimeError("索引维护连接尚未打开")
        cursor = self._connection.cursor()
        try:
            if params:
                cursor.execute(sql, params)
            else:
                cursor.execute(sql)
            return cursor.fetchall() if fetch else []
        finally:
            cursor.close()

    async def query(self, statement: str, params: Sequence[Any] = ()) -> list:
        """目录读取复用的只读入口：同一条专用连接、同一个工作线程。"""
        return await self._run(self._query, statement, tuple(params), True)

    def _identifier(self, value: str) -> str:
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError("索引维护需要明确且有效的物理标识符")
        # PostgreSQL 会静默截断超过标准限制的标识符，禁止 DDL 落到另一个对象。
        if self.target_type == "postgresql" and len(value.encode("utf-8")) > 63:
            raise ValueError("PostgreSQL 物理标识符超过 63 字节")
        quote = "`" if self.target_type == "mysql" else '"'
        return quote + value.replace(quote, quote * 2) + quote

    async def inventory(self, schema: str, table: str, *, name: str | None = None) -> list[IndexInfo]:
        """读取目标表的索引目录；按名字过滤只用于创建后的精确回读。"""
        self._identifier(schema)
        self._identifier(table)
        if name is not None:
            self._identifier(name)
        return await self._run(self._inventory, schema, table, name)

    def _inventory(self, schema: str, table: str, name: str | None = None) -> list[IndexInfo]:
        scope = (schema, table)
        if self.target_type == "postgresql":
            sql = _POSTGRESQL_INVENTORY.format(name_filter="AND idx.relname = %s" if name else "")
            params = (*scope, name) if name else scope
            return _postgresql_indexes(self._query(sql, params, fetch=True))
        if self.target_type == "mysql":
            template = (
                _MYSQL_INVENTORY_VISIBLE if self._mysql_supports_invisible() else _MYSQL_INVENTORY_LEGACY
            )
            sql = template.format(name_filter="AND INDEX_NAME = %s" if name else "")
            # 参数顺序：TABLE_SCHEMA、TABLE_NAME、（可选索引名）、再两个 BINARY 精确比较。
            params = (*scope, name, *scope) if name else (*scope, *scope)
            rows = self._query(sql, params, fetch=True)
            keys = self._query(_MYSQL_FK_COLUMNS, scope * 4, fetch=True)
            return _mysql_indexes(rows, keys)
        sql = _DM_INVENTORY.format(name_filter="AND i.INDEX_NAME = ?" if name else "")
        params = (*scope, name) if name else scope
        return _dm_indexes(self._query(sql, params, fetch=True))

    def _mysql_supports_invisible(self) -> bool:
        if self._mysql_invisible_supported is None:
            rows = self._query(_MYSQL_HAS_IS_VISIBLE, fetch=True)
            self._mysql_invisible_supported = bool(rows and rows[0][0])
        return self._mysql_invisible_supported

    async def create(
        self, schema: str, table: str, name: str, columns: Sequence[str], *, owner_token: str | None = None,
    ) -> None:
        if isinstance(columns, str) or not columns or len(set(columns)) != len(columns):
            raise ValueError("索引需要至少一个物理键列且不能重复")
        if owner_token is not None and not _TOKEN.fullmatch(owner_token):
            raise ValueError("索引所有权标记无效")
        await self._run(self._create, schema, table, name, tuple(columns), owner_token)

    def _create(self, schema: str, table: str, name: str, columns: tuple[str, ...], owner_token: str | None) -> None:
        q = self._identifier
        ref = f"{q(schema)}.{q(table)}"
        keys = ", ".join(q(column) for column in columns)
        marker = f"'{_OWNER_PREFIX}{owner_token}'" if owner_token is not None else None
        if self.target_type == "postgresql":
            # 并发创建失败可能留下 INVALID 索引。失败或评论写入前中断时，索引保持
            # 无所有权状态，审计可见，但工具不会误认或自行清理同名对象。
            self._query(f"CREATE INDEX CONCURRENTLY {q(name)} ON {ref} ({keys})")
            if marker is not None:
                self._query(f"COMMENT ON INDEX {q(schema)}.{q(name)} IS {marker}")
        elif self.target_type == "mysql":
            comment = f" COMMENT {marker}" if marker is not None else ""
            self._query(f"ALTER TABLE {ref} ADD INDEX {q(name)} ({keys}){comment}, ALGORITHM=INPLACE, LOCK=NONE")
        else:
            # DM8 SQL 手册 3.6.1：ONLINE 创建期间允许并发写入。无可用的在线删除语法。
            self._query(f"ALTER SESSION SET CURRENT_SCHEMA = {q(schema)}")
            self._query(f"CREATE INDEX {q(name)} ON {ref} ({keys}) ONLINE")

    async def drop_invalid(self, schema: str, table: str, name: str) -> bool:
        """清理平台命名空间内、目录已判定不可用的残留索引。

        `CREATE INDEX CONCURRENTLY` 失败（锁等待超时、目标库重启）会在 PG 留下
        INVALID 索引，且 COMMENT 尚未写入 → 没有所有权标记可证明归属。若因此
        永久拒绝同名重建，该表该列组合就再也没法补索引。这里只在三个条件同时
        成立时清理：名字是平台确定性生成的、目录里确实不可用、不是约束/复制
        标识/分区继承依赖的对象。INVALID 索引不参与查询计划，删除不影响业务。
        """
        if self.target_type != "postgresql":
            return False
        return await self._run(self._drop_invalid, schema, table, name)

    def _drop_invalid(self, schema: str, table: str, name: str) -> bool:
        if not name.startswith(INDEX_NAME_PREFIX):
            return False
        q = self._identifier
        index = q(name)
        actual = next((row for row in self._inventory(schema, table, name=name) if row.name == name), None)
        if actual is None or actual.valid or not actual.plain:
            return False
        if actual.primary or actual.protected or actual.unique:
            return False
        self._query(f"DROP INDEX CONCURRENTLY {q(schema)}.{index}")
        return True

    async def drop(self, schema: str, table: str, name: str, *, expected: IndexInfo) -> bool:
        """仅删除调用方已确认其 manifest 所有权、且目录身份仍匹配的索引。

        达梦没有在线删除语法，普通 `DROP INDEX` 会短暂持有排他锁，因此默认拒绝，
        只有目标配置显式 `allow_offline_drop: true` 才执行（维护窗口口径）。
        """
        if self.target_type == "dm" and not self._allow_offline_drop:
            raise IndexDDLUnsupported("达梦只有普通 DROP INDEX，需在目标配置显式开启 allow_offline_drop")
        return await self._run(self._drop, schema, table, name, expected)

    def _drop(self, schema: str, table: str, name: str, expected: IndexInfo) -> bool:
        q = self._identifier
        ref = f"{q(schema)}.{q(table)}"
        index = q(name)
        if expected.name != name:
            return False
        if self.target_type == "dm":
            # 达梦目录无法区分"约束依赖"和"普通索引"，靠名字前缀 + manifest 意图
            # 之外再加一道：主键/唯一/不可识别的一律不动。
            if not expected.plain or expected.primary or expected.unique:
                return False
        elif not expected.owner_token or not expected.drop_safe:
            return False
        actual = next((row for row in self._inventory(schema, table, name=name) if row.name == name), None)
        if actual != expected:
            return False
        if self.target_type == "postgresql":
            self._query(f"DROP INDEX CONCURRENTLY {q(schema)}.{index}")
        elif self.target_type == "mysql":
            # 入向依赖可能因账号权限不可见，仍由 InnoDB 最终保护约束依赖。
            self._query(f"ALTER TABLE {ref} DROP INDEX {index}, ALGORITHM=INPLACE, LOCK=NONE")
        else:
            self._query(f"DROP INDEX {q(schema)}.{index}")
        return True
