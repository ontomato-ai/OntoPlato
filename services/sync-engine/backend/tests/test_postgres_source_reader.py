from contextlib import contextmanager

import pytest


def test_multiple_revision_filter_requires_v2_storage():
    from app.sources.postgres import PostgresSourceReader
    reader = PostgresSourceReader(lambda: None)
    with pytest.raises(ValueError, match="postgresql_view_v2"):
        list(reader.iter_rows(project_id=1, datasource_id=1, table_name="items",
                              storage="postgresql_view", incremental_data_revision_ids=[1, 2]))


class FakeCursor:
    def __init__(self, batches):
        self._batches = list(batches)
        self.executed = None
        self.executions = []
        self.itersize = None

    def execute(self, statement, params):
        self.executed = (str(statement), params)
        self.executions.append(self.executed)

    def fetchmany(self, _size):
        return self._batches.pop(0) if self._batches else []

    def close(self):
        return None


class FakeConnection:
    def __init__(self, batches):
        self.cursor_instance = FakeCursor(batches)
        self.commands = []

    def execute(self, statement):
        self.commands.append(str(statement))

    def cursor(self, **_kwargs):
        return self.cursor_instance


def test_postgres_source_reader_uses_read_only_row_index_cursor(monkeypatch):
    from app.sources.postgres import PostgresSourceReader
    from app.config import settings

    # 固定本用例的会话预算，避免现场部署环境变量改变 SQL 断言。
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_STATEMENT_TIMEOUT_SECONDS", 900)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS", 120)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_LOCK_TIMEOUT_SECONDS", 5)

    connection = FakeConnection([
        [{"row_index": 11, "row_data": {"order_id": "O-11"}}],
        [{"row_index": 12, "row_data": {"order_id": "O-12"}}],
    ])

    connection_entries = 0
    connection_active = False

    @contextmanager
    def connection_factory():
        nonlocal connection_entries, connection_active
        connection_entries += 1
        connection_active = True
        try:
            yield connection
        finally:
            connection_active = False

    reader = PostgresSourceReader(connection_factory)
    row_iterator = reader.iter_rows(
        project_id=42,
        datasource_id=7,
        table_name="orders",
        after_row_index=10,
        batch_size=1,
    )
    first = next(row_iterator)
    assert connection_active is False
    second = next(row_iterator)
    assert connection_active is False
    with pytest.raises(StopIteration):
        next(row_iterator)

    assert [first, second] == [
        {"row_index": 11, "data": {"order_id": "O-11"}},
        {"row_index": 12, "data": {"order_id": "O-12"}},
    ]
    assert connection_entries == 3
    expected_session_commands = [
        "set transaction read only",
        "set local statement_timeout = '900s'",
        "set local idle_in_transaction_session_timeout = '120s'",
        "set local lock_timeout = '5s'",
    ]
    assert connection.commands == expected_session_commands * 3
    statement, params = connection.cursor_instance.executions[0]
    assert "data_sync_source_rows_v1" in statement
    assert "row_index > %s" in statement
    assert "order by row_index" in statement
    assert "limit 1" in statement.lower()
    assert params == (42, 7, "orders", 10)
    assert connection.cursor_instance.executions[1][1][-1] == 11
    assert connection.cursor_instance.executions[2][1][-1] == 12


def test_postgres_source_reader_rejects_external_source_without_connector():
    from app.sources.postgres import PostgresSourceReader

    @contextmanager
    def connection_factory():
        yield FakeConnection([])

    reader = PostgresSourceReader(connection_factory)
    try:
        list(reader.iter_rows(
            project_id=42,
            datasource_id=7,
            table_name="orders",
            storage="external_source",
        ))
    except ValueError as exc:
        assert "未配置对应数据源插件" in str(exc)
    else:
        raise AssertionError("external_source 必须被明确拒绝")


def test_postgres_source_reader_binds_incremental_data_revision_on_v2_view():
    from app.sources.postgres import PostgresSourceReader

    connection = FakeConnection([[
        {
            "row_key": "id:1",
            "row_index": 1,
            "row_data": {"id": 1},
            "row_hash": "hash-1",
            "row_version": 2,
            "data_revision_id": 77,
            "row_state": "active",
        }
    ]])

    @contextmanager
    def connection_factory():
        yield connection

    rows = list(PostgresSourceReader(connection_factory).iter_rows(
        project_id=42,
        datasource_id=7,
        table_name="orders",
        storage="postgresql_view_v2",
        incremental_data_revision_id=77,
    ))

    assert rows[0]["data_revision_id"] == 77
    statement, params = connection.cursor_instance.executed
    assert "data_sync_source_rows_v2" in statement
    assert "data_revision_id=%s" in statement
    assert params[-1] == 77


def test_postgres_source_reader_decodes_explicit_type_sidecar():
    from decimal import Decimal
    from app.sources.postgres import PostgresSourceReader
    connection = FakeConnection([[{'row_key': 'key:1', 'row_index': 1,
        'row_data': {'amount': '9007199254740993.2300', 'id': '9223372036854775807', 'code': '001'},
        'source_row_ref': {'typed_values': {'contract': 'typed-values/v1',
            'types': {'/amount': 'decimal', '/id': 'integer'}}}}]])
    @contextmanager
    def connection_factory():
        yield connection
    rows = list(PostgresSourceReader(connection_factory).iter_rows(project_id=1, datasource_id=1,
        table_name='items', storage='postgresql_view_v2'))
    assert rows[0]['data']['amount'].as_tuple() == Decimal('9007199254740993.2300').as_tuple()
    assert rows[0]['data']['id'] == 2**63-1
    assert rows[0]['data']['code'] == '001'
    assert 'source_row_ref' in connection.cursor_instance.executed[0]


def test_postgres_source_reader_reads_all_changed_versions_since_sync_baseline():
    from app.sources.postgres import PostgresSourceReader
    connection = FakeConnection([[{"row_key": "key:1", "row_index": 1, "row_data": {"id": 1},
        "data_revision_id": 77, "row_state": "active"}]])
    @contextmanager
    def connection_factory():
        yield connection
    rows = list(PostgresSourceReader(connection_factory).iter_rows(project_id=42, datasource_id=7,
        table_name="orders", storage="postgresql_view_v2", incremental_data_revision_id=78,
        incremental_data_revision_ids=[77, 78]))
    assert rows[0]["data_revision_id"] == 77
    statement, params = connection.cursor_instance.executed
    assert "data_revision_id=any(%s)" in statement and params[-1] == [77, 78]


def test_postgres_source_reader_v2_can_include_deleted_tombstones():
    from app.sources.postgres import PostgresSourceReader

    connection = FakeConnection([[{
        "row_key": "order:O-9",
        "row_index": 9,
        "row_data": {"order_id": "O-9", "name": "removed"},
        "row_hash": "hash-9",
        "row_version": 4,
        "data_revision_id": 78,
        "row_state": "deleted",
    }]])

    @contextmanager
    def connection_factory():
        yield connection

    rows = list(PostgresSourceReader(connection_factory).iter_rows(
        project_id=42,
        datasource_id=7,
        table_name="orders",
        storage="postgresql_view_v2",
        incremental_data_revision_id=78,
        include_deleted=True,
    ))

    # P0-2（2026-10-10）：平台行键作为保留列进入 row_data，让"无主键表"也能声明确定性身份。
    assert rows == [{
        "row_key": "order:O-9",
        "row_index": 9,
        "data": {
            "order_id": "O-9",
            "name": "removed",
            "__datagov_row_key": "order:O-9",
        },
        "row_hash": "hash-9",
        "row_version": 4,
        "data_revision_id": 78,
        "row_state": "deleted",
    }]
    statement, params = connection.cursor_instance.executed
    assert "row_state <> 'deleted'" not in statement
    assert params == (42, 7, "orders", "", 78)


def test_relation_context_resolution_keeps_driver_rows_for_unmatched_left_joins():
    from app.sources.postgres import PostgresSourceReader

    class RelationCursor(FakeCursor):
        def __init__(self):
            super().__init__([[
                {
                    "driver_row_index": 1,
                    "driver_row_data": {"counterparty_ref": "REF-MISSING"},
                    "t0_row_data": None,
                }
            ]])

    class RelationConnection(FakeConnection):
        def __init__(self):
            super().__init__([])
            self.cursor_instance = RelationCursor()

    connection = RelationConnection()

    @contextmanager
    def connection_factory():
        yield connection

    reader = PostgresSourceReader(connection_factory)
    resolved = reader.resolve_relation_contexts(
        project_id=42,
        row_indices=[1],
        relation_specs=[{
            "relationship_key": "order_involves_counterparty",
            "driver_table": "orders",
            "driver_datasource_id": 7,
            "table_datasources": {
                "orders": 7,
                "bridge": 7,
            },
            "joins": [{
                "left_table": "orders",
                "left_field": "counterparty_ref",
                "right_table": "bridge",
                "right_field": "counterparty_ref",
                "operator": "field_eq",
            }],
        }],
        batch_size=10,
        max_context_rows=20_000,
    )

    assert resolved[1]["order_involves_counterparty"][0]["bridge"] == {}
    statement, _params = connection.cursor_instance.executed
    normalized = " ".join(statement.lower().split())
    assert "left join target_rows_0 t0" in normalized
    assert "target_rows_0 as materialized" in normalized
    assert "target_rows_0 as not materialized" not in normalized
    assert "in (select" in normalized and "candidate_filter.row_data" in normalized
    assert "limit 20001" in normalized


def test_relation_context_resolution_fails_before_retaining_unbounded_fanout():
    from app.sources.postgres import PostgresSourceReader, RelationContextLimitExceeded

    class RelationCursor(FakeCursor):
        def __init__(self):
            rows = [
                {
                    "driver_row_index": 1,
                    "driver_row_data": {"counterparty_ref": "REF-1"},
                    "t0_row_data": {"counterparty_ref": "REF-1", "target_id": index},
                }
                for index in range(3)
            ]
            super().__init__([rows])

    class RelationConnection(FakeConnection):
        def __init__(self):
            super().__init__([])
            self.cursor_instance = RelationCursor()

    connection = RelationConnection()

    @contextmanager
    def connection_factory():
        yield connection

    with pytest.raises(RelationContextLimitExceeded) as exc_info:
        PostgresSourceReader(connection_factory).resolve_relation_contexts(
            project_id=42,
            row_indices=[1],
            relation_specs=[{
                "relationship_key": "order_involves_counterparty",
                "driver_table": "orders",
                "driver_datasource_id": 7,
                "table_datasources": {"orders": 7, "bridge": 7},
                "joins": [{
                    "left_table": "orders",
                    "left_field": "counterparty_ref",
                    "right_table": "bridge",
                    "right_field": "counterparty_ref",
                    "operator": "field_eq",
                }],
            }],
            batch_size=10,
            max_fanout_per_row=2,
            max_context_rows=10,
            max_context_bytes=10_000,
        )

    assert exc_info.value.code == "relation_fanout_budget_exceeded"
    assert exc_info.value.observed == 3


def test_one_to_many_relation_uses_total_batch_budget_instead_of_scalar_fanout():
    from app.sources.postgres import PostgresSourceReader

    class RelationCursor(FakeCursor):
        def __init__(self):
            super().__init__([[
                {
                    "driver_row_index": 137,
                    "driver_row_data": {"product_line": "XXV"},
                    "t0_row_data": {"quotation_id": f"Q-{index}"},
                }
                for index in range(3)
            ]])

    class RelationConnection(FakeConnection):
        def __init__(self):
            super().__init__([])
            self.cursor_instance = RelationCursor()

    connection = RelationConnection()

    @contextmanager
    def connection_factory():
        yield connection

    resolved = PostgresSourceReader(connection_factory).resolve_relation_contexts(
        project_id=317,
        row_indices=[137],
        relation_specs=[{
            "relationship_key": "product_line_contains_quotation",
            "cardinality": "one_to_many",
            "driver_side": "from",
            "driver_table": "product_line",
            "driver_datasource_id": 1286,
            "table_datasources": {
                "product_line": 1286,
                "product_quotation": 1286,
            },
            "joins": [{
                "left_table": "product_line",
                "left_field": "product_line",
                "right_table": "product_quotation",
                "right_field": "product_line",
                "operator": "field_eq",
            }],
        }],
        max_fanout_per_row=2,
        max_context_rows=10,
        max_context_bytes=10_000,
    )

    assert len(resolved[137]["product_line_contains_quotation"]) == 3


def test_one_to_many_relation_still_enforces_total_batch_row_budget():
    from app.sources.postgres import PostgresSourceReader, RelationContextLimitExceeded

    class RelationCursor(FakeCursor):
        def __init__(self):
            super().__init__([[
                {
                    "driver_row_index": 137,
                    "driver_row_data": {"product_line": "XXV"},
                    "t0_row_data": {"quotation_id": f"Q-{index}"},
                }
                for index in range(3)
            ]])

    class RelationConnection(FakeConnection):
        def __init__(self):
            super().__init__([])
            self.cursor_instance = RelationCursor()

    @contextmanager
    def connection_factory():
        yield RelationConnection()

    with pytest.raises(RelationContextLimitExceeded) as exc_info:
        PostgresSourceReader(connection_factory).resolve_relation_contexts(
            project_id=317,
            row_indices=[137],
            relation_specs=[{
                "relationship_key": "product_line_contains_quotation",
                "cardinality": "one_to_many",
                "driver_side": "from",
                "driver_table": "product_line",
                "driver_datasource_id": 1286,
                "table_datasources": {
                    "product_line": 1286,
                    "product_quotation": 1286,
                },
                "joins": [{
                    "left_table": "product_line",
                    "left_field": "product_line",
                    "right_table": "product_quotation",
                    "right_field": "product_line",
                    "operator": "field_eq",
                }],
            }],
            max_fanout_per_row=2,
            max_context_rows=2,
            max_context_bytes=10_000,
        )

    assert exc_info.value.code == "relation_context_row_budget_exceeded"
    assert exc_info.value.limit == 2


@pytest.mark.parametrize(
    ("cardinality", "driver_side", "allows_expansion"),
    [
        ("many_to_one", "to", True),
        ("one_to_many", "to", False),
    ],
)
def test_relation_fanout_budget_respects_materialization_driver_side(
    cardinality,
    driver_side,
    allows_expansion,
):
    from app.sources.postgres import PostgresSourceReader, RelationContextLimitExceeded

    class RelationCursor(FakeCursor):
        def __init__(self):
            super().__init__([[
                {
                    "driver_row_index": 7,
                    "driver_row_data": {"join_key": "K-1"},
                    "t0_row_data": {"target_id": f"T-{index}"},
                }
                for index in range(3)
            ]])

    class RelationConnection(FakeConnection):
        def __init__(self):
            super().__init__([])
            self.cursor_instance = RelationCursor()

    @contextmanager
    def connection_factory():
        yield RelationConnection()

    kwargs = {
        "project_id": 317,
        "row_indices": [7],
        "relation_specs": [{
            "relationship_key": "directional_relation",
            "cardinality": cardinality,
            "driver_side": driver_side,
            "driver_table": "driver_table",
            "driver_datasource_id": 1286,
            "table_datasources": {
                "driver_table": 1286,
                "target_table": 1286,
            },
            "joins": [{
                "left_table": "driver_table",
                "left_field": "join_key",
                "right_table": "target_table",
                "right_field": "join_key",
                "operator": "field_eq",
            }],
        }],
        "max_fanout_per_row": 2,
        "max_context_rows": 10,
        "max_context_bytes": 10_000,
    }
    reader = PostgresSourceReader(connection_factory)

    if allows_expansion:
        resolved = reader.resolve_relation_contexts(**kwargs)
        assert len(resolved[7]["directional_relation"]) == 3
    else:
        with pytest.raises(RelationContextLimitExceeded) as exc_info:
            reader.resolve_relation_contexts(**kwargs)
        assert exc_info.value.code == "relation_fanout_budget_exceeded"
        assert exc_info.value.limit == 2


def test_relation_context_resolution_enforces_batch_byte_budget():
    from app.sources.postgres import PostgresSourceReader, RelationContextLimitExceeded

    class RelationCursor(FakeCursor):
        def __init__(self):
            super().__init__([[{
                "driver_row_index": 1,
                "driver_row_data": {"counterparty_ref": "REF-1"},
                "t0_row_data": {"payload": "x" * 200},
            }]])

    class RelationConnection(FakeConnection):
        def __init__(self):
            super().__init__([])
            self.cursor_instance = RelationCursor()

    @contextmanager
    def connection_factory():
        yield RelationConnection()

    with pytest.raises(RelationContextLimitExceeded) as exc_info:
        PostgresSourceReader(connection_factory).resolve_relation_contexts(
            project_id=42,
            row_indices=[1],
            relation_specs=[{
                "relationship_key": "order_involves_counterparty",
                "driver_table": "orders",
                "driver_datasource_id": 7,
                "table_datasources": {"orders": 7, "bridge": 7},
                "joins": [{
                    "left_table": "orders",
                    "left_field": "counterparty_ref",
                    "right_table": "bridge",
                    "right_field": "counterparty_ref",
                    "operator": "field_eq",
                }],
            }],
            max_fanout_per_row=10,
            max_context_rows=10,
            max_context_bytes=64,
        )

    assert exc_info.value.code == "relation_context_byte_budget_exceeded"



def test_stream_wide_rows_flush_by_bytes_and_shrink_next_fetch():
    from app.sources.postgres import PostgresSourceReader
    sizes = []
    class RecordingCursor(FakeCursor):
        def fetchmany(self, size):
            sizes.append(size)
            return super().fetchmany(size)
    row = {"driver_row_index": 1, "driver_row_data": {"id": "1"}, "t0_row_data": {"id": "1", "v": "x" * 1000}}
    connection = FakeConnection([])
    connection.cursor_instance = RecordingCursor([[row] * 3, [row]])

    @contextmanager
    def factory():
        yield connection

    pages = []
    PostgresSourceReader(factory).resolve_relation_contexts(project_id=42, row_indices=[1],
        relation_specs=[{"relationship_key": "rel", "driver_table": "d", "driver_datasource_id": 7,
            "table_datasources": {"d": 7, "t": 7}, "joins": [{"left_table": "d", "left_field": "id",
            "right_table": "t", "right_field": "id", "operator": "field_eq"}]}],
        max_context_bytes=1200, _page_callback=pages.append, _page_rows=200)
    assert [len(page[1]["rel"]) for page in pages] == [1] * 4
    assert sizes[1:] == [1, 1]


def test_stream_relation_contexts_calls_pages_without_retaining_full_batch():
    from app.sources.postgres import PostgresSourceReader

    class StreamCursor(FakeCursor):
        def __init__(self):
            rows = [
                {"driver_row_index": 1, "driver_row_data": {"id": "1"}, "t0_row_data": {"id": "b1"}},
                {"driver_row_index": 1, "driver_row_data": {"id": "1"}, "t0_row_data": {"id": "b2"}},
                {"driver_row_index": 2, "driver_row_data": {"id": "2"}, "t0_row_data": {"id": "b3"}},
            ]
            super().__init__([rows])

    class StreamConnection(FakeConnection):
        def __init__(self):
            super().__init__([])
            self.cursor_instance = StreamCursor()

    connection = StreamConnection()

    @contextmanager
    def connection_factory():
        yield connection

    pages = []
    PostgresSourceReader(connection_factory).stream_relation_contexts(
        project_id=42,
        row_indices=[1, 2],
        relation_specs=[{
            "relationship_key": "rel",
            "driver_table": "driver",
            "driver_datasource_id": 7,
            "table_datasources": {"driver": 7, "bridge": 7},
            "joins": [{
                "left_table": "driver",
                "left_field": "id",
                "right_table": "bridge",
                "right_field": "id",
                "operator": "field_eq",
            }],
        }],
        page_callback=pages.append,
        page_rows=2,
    )

    assert sum(len(values) for page in pages for rels in page.values() for values in rels.values()) == 3
    assert len(pages) == 2


def test_relation_source_scope_cannot_be_silently_ignored_when_not_compiled():
    from app.sources.postgres import PostgresSourceReader

    connection = FakeConnection([])

    @contextmanager
    def factory():
        yield connection

    with pytest.raises(ValueError, match="冻结行范围尚未编译"):
        PostgresSourceReader(factory).resolve_relation_contexts(project_id=42, row_indices=[1],
            driver_rows={1: {"id": "1"}}, relation_specs=[{
                "relationship_key": "rel", "driver_table": "driver", "driver_datasource_id": 7,
                "table_sources": {"driver": {"datasource_id": 7, "table_name": "driver"},
                    "target": {"datasource_id": 7, "table_name": "target", "row_scope": {"exclusions": [{"field": "a"}]}}},
                "joins": [{"left_table": "driver", "left_field": "id", "right_table": "target", "right_field": "id"}],
            }])
