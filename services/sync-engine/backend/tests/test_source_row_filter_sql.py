"""发布计划 `row_filter_sql` 在 data-sync 读源 SQL 里的拼接契约。

背景：数据源「行范围」的保留谓词由主服务（`source_row_scope.build_keep_jsonb_expression`）
编译成 JSONB SQL 片段写进发布计划；data-sync 只做拼接，不重复实现取反/NULL 语义。
本测试锁定：
1. 有 `row_filter_sql` 时，v2 读源 SQL 追加 `and (<片段>)`；
2. 没有时不追加任何过滤（保持历史行为）；
3. 参数顺序不被改动（仍是 project / datasource / table / row_key）。
"""

from __future__ import annotations

from app.sources.postgres import PostgresSourceReader


class _FakeCursor:
    def __init__(self, statements):
        self.itersize = 0
        self._statements = statements

    def execute(self, sql, params=None):
        self._statements.append((str(sql), params))

    def fetchmany(self, size):
        return []

    def close(self):
        pass


class _FakeConnection:
    def __init__(self, session_calls, statements):
        self._session_calls = session_calls
        self._statements = statements

    def execute(self, sql, params=None):
        self._session_calls.append(str(sql))
        return self

    def cursor(self, *, name=None, row_factory=None):
        return _FakeCursor(self._statements)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _read_rows(**kwargs):
    session_calls: list[str] = []
    statements: list[tuple[str, object]] = []

    def factory():
        return _FakeConnection(session_calls, statements)

    reader = PostgresSourceReader(factory)
    list(
        reader.iter_rows(
            project_id=1,
            datasource_id=2,
            table_name="t",
            storage="postgresql_view_v2",
            **kwargs,
        )
    )
    return session_calls, statements


def test_row_filter_sql_is_appended_to_v2_statement():
    _, statements = _read_rows(row_filter_sql="((row_data ->> 'is_deleted') <> '1')")
    assert statements, "没有发出读源 SQL"
    sql, params = statements[0]
    assert "and (((row_data ->> 'is_deleted') <> '1'))" in sql
    assert params == (1, 2, "t", "")


def test_without_row_filter_sql_keeps_history_behavior():
    _, statements = _read_rows()
    sql, _ = statements[0]
    assert "row_data ->>" not in sql
    assert "data_sync_source_rows_v2" in sql


def test_blank_row_filter_sql_is_ignored():
    _, statements = _read_rows(row_filter_sql="   ")
    sql, _ = statements[0]
    _, unfiltered = _read_rows()
    assert sql == unfiltered[0][0]


def test_read_session_is_bounded_read_only():
    session_calls, _ = _read_rows(row_filter_sql="(row_data ->> 'a') <> '1'")
    assert any("read only" in call for call in session_calls)


# ---------- 回执：count_rows 带/不带行范围谓词 ----------


class _CountCursor:
    def __init__(self, statements, count_value):
        self._statements = statements
        self._count_value = count_value

    def execute(self, sql, params=None):
        self._statements.append((str(sql), params))

    def fetchone(self):
        return (self._count_value,)

    def close(self):
        pass


class _CountConnection(_FakeConnection):
    def __init__(self, session_calls, statements, count_value):
        super().__init__(session_calls, statements)
        self._count_value = count_value

    def cursor(self, *, name=None, row_factory=None):
        return _CountCursor(self._statements, self._count_value)


def _count(**kwargs):
    session_calls: list[str] = []
    statements: list[tuple[str, object]] = []

    def factory():
        return _CountConnection(session_calls, statements, 42)

    reader = PostgresSourceReader(factory)
    value = reader.count_rows(project_id=1, datasource_id=2, table_name="t", **kwargs)
    return value, statements


def test_count_rows_without_filter():
    value, statements = _count()
    assert value == 42
    sql, params = statements[0]
    assert "count(*)" in sql
    assert "row_data ->>" not in sql
    assert params == (1, 2, "t")


def test_count_rows_with_filter_and_include_deleted():
    value, statements = _count(
        row_filter_sql="((row_data ->> 'is_deleted') <> '1')",
        include_deleted=True,
    )
    assert value == 42
    sql, _ = statements[0]
    assert "and (((row_data ->> 'is_deleted') <> '1'))" in sql
    assert "row_state <> 'deleted'" not in sql

