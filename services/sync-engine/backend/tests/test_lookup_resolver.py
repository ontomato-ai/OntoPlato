"""字段级「查表映射」批量解析器（lookup_map 表级查找）的聚焦测试。"""

import pytest

from app.release_pipeline import _build_lookup_resolver


class _FakeCursor:
    def __init__(self, rows):
        self._rows = list(rows)
        self.last_sql = ""
        self.last_params = None

    def execute(self, sql, params=None):
        self.last_sql = sql
        self.last_params = params

    def fetchall(self):
        return list(self._rows)


class _FakeConnection:
    def __init__(self, rows):
        self._rows = rows
        self.row_factory = None
        self.last_cursor = None

    def execute(self, sql, params=None):
        # _configure_read_session 会下发 set transaction read only 等语句
        return None

    def cursor(self, row_factory=None):
        self.row_factory = row_factory
        self.last_cursor = _FakeCursor(self._rows)
        return self.last_cursor

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakePool:
    def __init__(self, rows):
        self._rows = rows
        self.last_connection = None
        self.connection_calls = 0

    def connection(self):
        self.connection_calls += 1
        self.last_connection = _FakeConnection(self._rows)
        return self.last_connection


def _rows(*pairs):
    return [
        {"row_data": {"code": code, "label": label}}
        for code, label in pairs
    ]


def test_lookup_resolver_reads_dictionary_table_and_builds_lookup_dict():
    pool = _FakePool(_rows(("A", "客户A"), ("B", "客户B"), ("C", "客户C")))
    resolver = _build_lookup_resolver(pool, project_id=122)

    lookup = resolver(184, "mil_category", "code", "label")

    assert lookup == {"A": "客户A", "B": "客户B", "C": "客户C"}


def test_lookup_resolver_skips_rows_without_match_value():
    pool = _FakePool([
        {"row_data": {"code": "A", "label": "客户A"}},
        {"row_data": {"label": "无编码行"}},
        {"row_data": "not-a-dict"},
    ])
    resolver = _build_lookup_resolver(pool, project_id=122)

    lookup = resolver(184, "mil_category", "code", "label")

    assert lookup == {"A": "客户A"}


def test_lookup_resolver_passes_project_datasource_table_to_sql():
    pool = _FakePool([])
    resolver = _build_lookup_resolver(pool, project_id=122)
    resolver(184, "mil_category", "code", "label")

    cursor = pool.last_connection.last_cursor
    assert cursor is not None
    assert "data_sync_source_rows_v2" in cursor.last_sql
    assert cursor.last_params == (122, 184, "mil_category")


def test_lookup_resolver_rejects_conflicting_duplicate_match_values():
    """冲突字典键不能依赖无序来源的 last wins。"""
    pool = _FakePool(_rows(("A", "客户A"), ("A", "客户A2"), ("B", "客户B")))
    resolver = _build_lookup_resolver(pool, project_id=122)

    with pytest.raises(ValueError, match="冲突重复"):
        resolver(184, "mil_category", "code", "label")


def test_lookup_resolver_missing_return_field_yields_none():
    """return_field 缺失的行不回填默认值，而是回填 None（数据质量问题，行为锁定）。"""
    pool = _FakePool([
        {"row_data": {"code": "A", "label": "客户A"}},
        {"row_data": {"code": "B"}},
    ])
    resolver = _build_lookup_resolver(pool, project_id=122)

    lookup = resolver(184, "mil_category", "code", "label")

    assert lookup == {"A": "客户A", "B": None}


def test_lookup_resolver_memoizes_same_key_single_db_query():
    """同一 (datasource_id, table, match_field, return_field) 只查库一次并复用同一对象。"""
    pool = _FakePool(_rows(("A", "客户A")))
    resolver = _build_lookup_resolver(pool, project_id=122)

    first = resolver(184, "mil_category", "code", "label")
    second = resolver(184, "mil_category", "code", "label")

    assert pool.connection_calls == 1
    assert first is second


def test_lookup_resolver_different_return_field_is_separate_query():
    """match_field/return_field 不同时应视为不同字典，各自查库。"""
    pool = _FakePool(_rows(("A", "客户A")))
    resolver = _build_lookup_resolver(pool, project_id=122)

    resolver(184, "mil_category", "code", "label")
    resolver(184, "mil_category", "code", "category_name")

    assert pool.connection_calls == 2


def test_lookup_resolver_rejects_oversize_dictionary_table():
    """超过 max_lookup_rows 行时拒绝，而不是把事实表当字典表整表载入。"""
    rows = [{"row_data": {"code": f"C{i}", "label": f"L{i}"}} for i in range(4)]
    pool = _FakePool(rows)
    resolver = _build_lookup_resolver(pool, project_id=122, max_lookup_rows=3)

    with pytest.raises(ValueError, match="超过 3 行"):
        resolver(184, "mil_category", "code", "label")


def test_lookup_resolver_propagates_connection_errors():
    """解析器不吞库异常，直接抛给调用方（executor 依赖该行为让管道失败）。"""

    class _BrokenPool:
        def connection(self):
            raise RuntimeError("db down")

    resolver = _build_lookup_resolver(_BrokenPool(), project_id=122)

    with pytest.raises(RuntimeError, match="db down"):
        resolver(184, "mil_category", "code", "label")


def test_lookup_resolver_reads_online_dictionary_through_frozen_source_reader():
    calls = []
    class Reader:
        def iter_rows(self, **kwargs):
            calls.append(kwargs)
            yield {"data": {"code": "OUTSIDE-SAMPLE", "label": "完整在线维表"}}
        def close(self): calls.append("closed")
    class Registry:
        def create(self, scan):
            assert scan["storage"] == "external_source"
            return Reader()
    resolver = _build_lookup_resolver(None, 122, reader_registry=Registry(), source_scans=[{
        "scan_id": "dict", "datasource_id": 184, "table_name": "mil_category", "storage": "external_source",
        "schema_name": "public", "row_scope": {"enabled": True}, "row_scope_fingerprint": "frozen"}])
    assert resolver(184, "mil_category", "code", "label") == {"OUTSIDE-SAMPLE": "完整在线维表"}
    assert calls[0]["fields"] == ["code", "label"]
    assert calls[0]["read_context"]["row_scope_fingerprint"] == "frozen"
    assert calls[-1] == "closed"


def test_lookup_resolver_selects_frozen_schema_and_keeps_cache_separate():
    class Reader:
        def __init__(self, label):
            self.label = label

        def iter_rows(self, **kwargs):
            yield {"data": {"code": "08", "label": self.label}}

    class Registry:
        def create(self, scan):
            return Reader(scan["schema_name"])

    scans = [{"datasource_id": 184, "table_name": "dict", "storage": "external_source",
              "schema_name": schema, "table_ref": f"{schema}.dict"}
             for schema in ("north", "south")]
    resolver = _build_lookup_resolver(None, 122, reader_registry=Registry(), source_scans=scans)
    assert resolver(184, "dict", "code", "label", schema_name="north") == {"08": "north"}
    assert resolver(184, "dict", "code", "label", table_ref="south.dict") == {"08": "south"}
    with pytest.raises(ValueError, match="唯一"):
        resolver(184, "dict", "code", "label")


def test_lookup_resolver_identical_duplicates_are_safe_but_wide_dictionary_is_bounded():
    resolver = _build_lookup_resolver(_FakePool(_rows(("A", "客户A"), ("A", "客户A"))), 122)
    assert resolver(184, "mil_category", "code", "label") == {"A": "客户A"}
    resolver = _build_lookup_resolver(_FakePool(_rows(("A", "x" * 100))), 122, max_lookup_bytes=20)
    with pytest.raises(ValueError, match="字节"):
        resolver(184, "mil_category", "code", "label")


@pytest.mark.parametrize("many", [False, True])
def test_frozen_dictionary_exceeds_inline_budget_and_keeps_typed_values(many):
    from decimal import Decimal
    from types import SimpleNamespace

    def rows(**_):
        for i in range(80):
            yield {"data": {"code": str(i), "n": Decimal(f"{i}.01")}}
        yield {"data": {"code": "79", "n": Decimal("79.01")}}
        if many:
            yield {"data": {"code": "79", "n": Decimal("79.02")}}
    resolver = _build_lookup_resolver(None, 1, reader_registry=SimpleNamespace(
        create=lambda _: SimpleNamespace(iter_rows=rows)), source_scans=[
        {"datasource_id": 3, "table_name": "codes", "storage": "api_source"}], max_lookup_rows=2, max_lookup_bytes=5)
    try:
        lookup = resolver(3, "codes", "code", "n", cardinality="many" if many else "one")
        assert len(lookup) == 80
        assert lookup["79"] == ([Decimal("79.01"), Decimal("79.02")] if many else Decimal("79.01"))
        assert lookup.get("missing") is None
    finally:
        resolver.close()


@pytest.mark.parametrize("revision", [None, 4])
def test_frozen_file_dictionary_checks_dependency_revision_after_spill(revision):
    from types import SimpleNamespace
    from app.sources.postgres import SourceRevisionStaleError
    def rows(**_):
        yield {"data": {"k": "A", "v": "first"}, "data_revision_id": 3}
        yield {"data": {"k": "B", "v": "stale"}, "data_revision_id": revision}
    resolver = _build_lookup_resolver(None, 1, reader_registry=SimpleNamespace(create=lambda _: SimpleNamespace(iter_rows=rows)),
        source_scans=[{"datasource_id": 3, "table_name": "codes", "storage": "postgresql_view_v2", "data_revision_id": 3}])
    try:
        with pytest.raises(SourceRevisionStaleError) as exc:
            resolver(3, "codes", "k", "v")
        assert exc.value.source_revision == {"datasource_id": 3, "table_name": "codes", "expected_revision": 3,
                                             "observed_revision": revision}
    finally:
        resolver.close()


def test_lookup_numeric_scale_is_canonical_and_string_keys_stay_exact():
    from decimal import Decimal

    resolver = _build_lookup_resolver(_FakePool(_rows((Decimal("1.00"), "one"), (1, "one"), ("001", "padded"))), 122)
    assert resolver(184, "mil_category", "code", "label") == {"1": "one", "001": "padded"}
    resolver = _build_lookup_resolver(_FakePool(_rows((Decimal("1.00"), "one"), (1, "conflict"))), 122)
    with pytest.raises(ValueError, match="冲突重复值"):
        resolver(184, "mil_category", "code", "label")
