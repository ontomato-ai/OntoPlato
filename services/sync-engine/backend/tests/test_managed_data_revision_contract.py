from contextlib import contextmanager


class FakeCursor:
    def __init__(self):
        self.executed = None
        self.itersize = None
        self._batches = [[{
            "row_key": "order:O-2",
            "row_index": 11,
            "row_data": {"order_id": "O-2"},
            "row_hash": "hash-2",
            "row_version": 3,
            "data_revision_id": 9,
            "row_state": "active",
        }]]

    def execute(self, statement, params):
        self.executed = (str(statement), params)

    def fetchmany(self, _size):
        return self._batches.pop(0) if self._batches else []

    def close(self):
        return None


class FakeConnection:
    def __init__(self):
        self.cursor_instance = FakeCursor()
        self.commands = []

    def execute(self, statement):
        self.commands.append(str(statement))

    def cursor(self, **_kwargs):
        return self.cursor_instance


def test_postgres_source_reader_v2_returns_row_identity_and_revision():
    from app.sources.postgres import PostgresSourceReader

    connection = FakeConnection()

    @contextmanager
    def connection_factory():
        yield connection

    reader = PostgresSourceReader(connection_factory)
    rows = list(reader.iter_rows(
        project_id=42,
        datasource_id=7,
        table_name="orders",
        storage="postgresql_view_v2",
        after_row_key="order:O-1",
        batch_size=1,
    ))

    assert rows[0]["row_key"] == "order:O-2"
    assert rows[0]["data_revision_id"] == 9
    assert reader.candidate_cursor["kind"] == "row_key"
    statement, params = connection.cursor_instance.executed
    assert "data_sync_source_rows_v2" in statement
    assert "row_key > %s" in statement
    assert params == (42, 7, "orders", "order:O-1")


def test_pipeline_checkpoint_contract_can_store_last_row_key():
    from pathlib import Path

    migration = Path(__file__).resolve().parents[1] / "app" / "migrations.py"
    text = migration.read_text(encoding="utf-8")
    assert "last_row_key" in text
