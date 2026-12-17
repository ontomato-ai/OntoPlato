from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from app.targets.sql.index_ddl import IndexDDL, IndexDDLUnsupported, IndexInfo


class Connection:
    def __init__(self, rows=(), fail_on=None):
        self.rows = rows
        self.fail_on = fail_on
        self.statements = []
        self.autocommit = False
        self.thread = None
        self.closed = False

    async def connect(self):
        self.thread = threading.get_ident()
        return self

    def cursor(self):
        assert threading.get_ident() == self.thread
        return Cursor(self)

    def close(self):
        assert threading.get_ident() == self.thread
        self.closed = True


class Cursor:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        self.connection.statements.append((sql, params))
        if self.connection.fail_on and self.connection.fail_on in sql:
            raise RuntimeError("unsupported online operation")
        if "CONCURRENTLY" in sql:
            assert self.connection.autocommit is True

    def fetchall(self):
        if isinstance(self.connection.rows, dict):
            sql, _ = self.connection.statements[-1]
            return next(rows for key, rows in self.connection.rows.items() if key in sql)
        return self.connection.rows

    def close(self):
        pass


def test_postgresql_concurrent_operations_use_dedicated_autocommit_connection():
    connection = Connection([
        ("ix", 42, True, False, False, False, True, 1, "fk", True, "datagov-index:owner"),
    ])
    sink = SimpleNamespace(_connect=connection.connect, connection=None)

    async def run():
        async with IndexDDL("postgresql", sink) as index:
            await index.create("S", "t", "ix", ("fk",), owner_token="owner")
            info, = await index.inventory("S", "t")
            assert info.matches(("fk",))
            assert info.owner_token == "owner"
            assert not info.matches(("fk", "extra"))
            assert await index.drop("S", "t", "ix", expected=info)

    asyncio.run(run())
    assert sink.connection is None
    assert connection.closed
    ddl = [sql for sql, _ in connection.statements if "CONCURRENTLY" in sql]
    assert ddl == [
        'CREATE INDEX CONCURRENTLY "ix" ON "S"."t" ("fk")',
        'DROP INDEX CONCURRENTLY "S"."ix"',
    ]
    assert any('COMMENT ON INDEX "S"."ix"' in sql for sql, _ in connection.statements)


def test_mysql_online_error_is_never_retried_with_blocking_ddl():
    connection = Connection(fail_on="ALTER TABLE")

    async def run():
        async with IndexDDL("mysql", SimpleNamespace(_connect=connection.connect)) as index:
            await index.create("db", "t", "ix", ("fk",), owner_token="owner")

    with pytest.raises(RuntimeError, match="unsupported online operation"):
        asyncio.run(run())
    assert [sql for sql, _ in connection.statements if "ALTER TABLE" in sql] == [
        "ALTER TABLE `db`.`t` ADD INDEX `ix` (`fk`) COMMENT 'datagov-index:owner', ALGORITHM=INPLACE, LOCK=NONE",
    ]


def test_mysql_inventory_protects_fk_prefixes_and_revalidates_owner():
    def key(name, pos, column, *, unique=False, prefix=None, visible="YES", marker="datagov-index:owner"):
        return (name, int(not unique), "BTREE", pos, column, prefix, "A", visible, marker)

    connection = Connection({
        "COLUMN_NAME = 'IS_VISIBLE'": [(1,)],
        "STATISTICS": [
            key("ix_child", 1, "fk"), key("ix_child", 2, "tenant"), key("ix_child", 3, "other"),
            key("ix_parent", 1, "id"), key("ix_normal", 1, "other"),
            key("ix_invisible", 1, "other", visible="NO"), key("ix_prefix", 1, "other", prefix=5),
            key("PRIMARY", 1, "id", unique=True, marker=""),
        ],
        "KEY_COLUMN_USAGE": [
            ("db", "table", "fk_child", 1, "fk", "id", True, False),
            ("db", "table", "fk_child", 2, "tenant", "tenant_id", True, False),
            ("db", "another_table", "fk_parent", 1, "parent_id", "id", False, True),
        ],
    })

    async def run():
        async with IndexDDL("mysql", SimpleNamespace(_connect=connection.connect)) as index:
            by_name = {i.name: i for i in await index.inventory("db", "table")}
            assert by_name["ix_child"].matches(("fk", "tenant", "other"))
            assert not by_name["ix_child"].matches(("tenant", "fk", "other"))
            assert not by_name["ix_invisible"].matches(("other",))
            assert not by_name["ix_prefix"].matches(("other",))
            assert by_name["PRIMARY"].primary and by_name["PRIMARY"].unique
            for name in ("ix_child", "ix_parent", "PRIMARY"):
                assert not await index.drop("db", "table", name, expected=by_name[name])
            assert not await index.drop("db", "table", "ix_normal", expected=IndexInfo(
                "ix_normal", ("other",), owner_token="stale",
            ))
            assert await index.drop("db", "table", "ix_normal", expected=by_name["ix_normal"])

    asyncio.run(run())
    assert [sql for sql, _ in connection.statements if "ALTER TABLE" in sql] == [
        "ALTER TABLE `db`.`table` DROP INDEX `ix_normal`, ALGORITHM=INPLACE, LOCK=NONE",
    ]


def test_mysql_inventory_falls_back_when_is_visible_column_absent():
    """MySQL 5.7 没有 IS_VISIBLE；降级查询不能把目录读取整段弄失败。"""
    connection = Connection({
        "COLUMN_NAME = 'IS_VISIBLE'": [(0,)],
        "STATISTICS": [
            ("ix", 1, "BTREE", 1, "fk", None, "A", "YES", "datagov-index:owner"),
        ],
        "KEY_COLUMN_USAGE": [],
    })

    async def run():
        async with IndexDDL("mysql", SimpleNamespace(_connect=connection.connect)) as index:
            info, = await index.inventory("db", "t")
            assert info.matches(("fk",)) and info.owner_token == "owner"

    asyncio.run(run())
    statistics = next(sql for sql, _ in connection.statements if "INFORMATION_SCHEMA.STATISTICS" in sql)
    assert "'YES' AS IS_VISIBLE" in statistics


def test_dm_online_create_and_fail_closed_drop():
    connection = Connection([
        ("ix", "NONUNIQUE", "NORMAL", "VALID", "VISIBLE", 1, "fk", "ASC", "fk"),
        ("ix_invalid", "NONUNIQUE", "NORMAL", "UNUSABLE", "VISIBLE", 1, "fk", "ASC", "fk"),
        ("ix_expr", "NONUNIQUE", "NORMAL", "VALID", "VISIBLE", 1, "EXPR", "ASC", None),
    ])

    async def run():
        async with IndexDDL("dm", SimpleNamespace(_connect=connection.connect)) as index:
            entries = {i.name: i for i in await index.inventory("S", "t")}
            assert entries["ix"].matches(("fk",))
            assert not entries["ix_invalid"].matches(("fk",))
            assert not entries["ix_expr"].matches(("EXPR",))
            await index.create("S", "t", "ix", ("fk",))
            with pytest.raises(IndexDDLUnsupported, match="达梦"):
                await index.drop("S", "t", "ix", expected=IndexInfo("ix", ("fk",)))

    asyncio.run(run())
    assert 'FROM ALL_INDEXES' in connection.statements[0][0]
    assert connection.statements[0][1] == ("S", "t")
    assert connection.statements[1:] == [
        ('ALTER SESSION SET CURRENT_SCHEMA = "S"', ()),
        ('CREATE INDEX "ix" ON "S"."t" ("fk") ONLINE', ()),
    ]


def test_dm_drop_needs_explicit_offline_opt_in():
    rows = [("ix", "NONUNIQUE", "NORMAL", "VALID", "VISIBLE", 1, "fk", "ASC", "fk")]
    blocked = Connection(list(rows))

    async def run_blocked():
        async with IndexDDL("dm", SimpleNamespace(_connect=blocked.connect, target={"config": {}})) as index:
            info, = await index.inventory("S", "t")
            with pytest.raises(IndexDDLUnsupported, match="allow_offline_drop"):
                await index.drop("S", "t", "ix", expected=info)

    asyncio.run(run_blocked())
    assert not [sql for sql, _ in blocked.statements if sql.startswith("DROP INDEX")]

    allowed = Connection(list(rows))
    sink = SimpleNamespace(_connect=allowed.connect,
                           target={"config": {"index_maintenance": {"allow_offline_drop": True}}})

    async def run_allowed():
        async with IndexDDL("dm", sink) as index:
            info, = await index.inventory("S", "t")
            assert await index.drop("S", "t", "ix", expected=info)

    asyncio.run(run_allowed())
    assert 'DROP INDEX "S"."ix"' in [sql for sql, _ in allowed.statements]
