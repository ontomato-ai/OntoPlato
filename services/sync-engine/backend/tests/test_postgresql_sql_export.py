from app.targets.plugins.postgresql.export_sql import _copy_escape, _q


def test_copy_escape_handles_null_tab_newline_backslash_and_json():
    assert _copy_escape(None) == r"\N"
    assert _copy_escape(True) == "t"
    assert _copy_escape(False) == "f"
    assert _copy_escape("a\tb\nc\\d") == r"a\tb\nc\\d"
    assert _copy_escape({"a": 1}) == r'{"a": 1}'


def test_quote_identifier_escapes_double_quotes():
    assert _q('a"b') == '"a""b"'

def test_copy_escape_handles_postgres_array_not_json():
    from app.targets.plugins.postgresql.export_sql import _copy_escape

    assert _copy_escape(["a b", None, 'x"y'], "text[]") == '{"a b",NULL,"x\\"y"}'


def test_insert_literals_are_portable_and_type_safe():
    from datetime import date
    from decimal import Decimal

    from app.targets.plugins.postgresql.export_sql import _sql_literal

    assert _sql_literal(None) == "NULL"
    assert _sql_literal(True) == "TRUE"
    assert _sql_literal("O'Brien") == "'O''Brien'"
    assert _sql_literal(date(2026, 10, 24)) == "'2026-10-24'"
    assert _sql_literal(Decimal("1.50")) == "1.50"
    assert _sql_literal([1, 2], "integer[]") == "ARRAY[1, 2]::integer[]"


def test_postgresql_export_rejects_unknown_data_format():
    import pytest

    from app.targets.plugins.postgresql.export_sql import iter_postgresql_sql_dump

    with pytest.raises(ValueError, match="copy 或 insert"):
        next(iter_postgresql_sql_dump({}, data_format="bad"))


def test_table_rows_use_an_isolated_read_only_connection(monkeypatch):
    from app.targets.plugins.postgresql import export_sql

    events = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, _params=None):
            events.append(statement)

        def fetchmany(self, _size):
            if not hasattr(self, "served"):
                self.served = True
                return [("A-1", 3)]
            return []

        def close(self):
            return None

    class FakeConnection:
        autocommit = True

        def cursor(self, name=None):
            events.append(f"cursor:{name}")
            return FakeCursor()

        def rollback(self):
            events.append("rollback")

        def close(self):
            events.append("close")

    monkeypatch.setattr(export_sql, "connect_postgresql", lambda _target: FakeConnection())
    rows = list(export_sql._iter_table_rows(
        {},
        schema_name="public",
        table_name="customer",
        column_list='"customer_no", "score"',
        column_types=["text", "integer"],
        fetch_size=100,
        data_format="copy",
    ))

    assert rows == ["A-1\t3\n"]
    assert "cursor:export_customer" in events
    assert "SET TRANSACTION READ ONLY" in events
    assert events[-2:] == ["rollback", "close"]


def test_one_table_read_failure_does_not_remove_later_table_data(monkeypatch):
    from app.targets.plugins.postgresql import export_sql

    class Cursor:
        def __init__(self, connection, named=False):
            self.connection = connection
            self.named = named
            self.served = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, *_params):
            self.statement = statement

        def fetchall(self):
            if "FROM pg_class" in self.statement:
                return [
                    {"oid": 1, "relname": "bad_table"},
                    {"oid": 2, "relname": "good_table"},
                ]
            if "FROM pg_attribute" in self.statement:
                return [{"attname": "object_id", "data_type": "text", "attnotnull": True, "default_expr": None}]
            return []

        def fetchmany(self, _size):
            if self.connection.table_name == "bad_table" and not self.served:
                self.served = True
                raise RuntimeError("unsupported custom type")
            if not self.served:
                self.served = True
                return [("ok-1",)]
            return []

    class Connection:
        autocommit = True

        def __init__(self, table_name=None):
            self.table_name = table_name

        def cursor(self, name=None, row_factory=None):
            return Cursor(self, named=name is not None)

        def rollback(self):
            return None

        def close(self):
            return None

    calls = iter([
        Connection(),
        Connection("bad_table"),
        Connection("good_table"),
    ])
    monkeypatch.setattr(export_sql, "connect_postgresql", lambda _target: next(calls))

    chunks = list(export_sql.iter_postgresql_sql_dump(
        {},
        schema="public",
        include_data=True,
        data_format="copy",
        publication_plan={
            "ontology": {
                "classes": [
                    {
                        "entity_key": "missing_planned",
                        "class_name": "missing_planned",
                        "attributes": [{"field_name": "name", "canonical_type": "string"}],
                    }
                ],
                "relationships": [],
            }
        },
    ))
    sql = "".join(chunks)

    assert "-- table data failed bad_table" in sql
    assert "-- rows exported good_table: 1" in sql
    assert "ok-1" in sql
    assert "-- planned table not materialized in target: missing_planned" in sql
    assert 'CREATE TABLE IF NOT EXISTS "public"."missing_planned"' in sql
    assert "DATAGOV_EXPORT_INCOMPLETE=true" in sql


def test_plan_tables_are_still_exported_when_target_schema_is_empty(monkeypatch):
    from app.targets.plugins.postgresql import export_sql

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _statement, *_params):
            return None

        def fetchall(self):
            return []

    class Connection:
        autocommit = True

        def cursor(self, *_args, **_kwargs):
            return Cursor()

        def rollback(self):
            return None

        def close(self):
            return None

    monkeypatch.setattr(export_sql, "connect_postgresql", lambda _target: Connection())
    sql = "".join(export_sql.iter_postgresql_sql_dump(
        {},
        schema="fresh_schema",
        include_data=True,
        data_format="insert",
        publication_plan={
            "ontology": {
                "classes": [
                    {
                        "entity_key": "expected_table",
                        "class_name": "expected_table",
                        "attributes": [{"field_name": "name", "canonical_type": "string"}],
                    }
                ],
                "relationships": [],
            }
        },
    ))

    assert "-- planned table not materialized in target: expected_table" in sql
    assert 'CREATE TABLE IF NOT EXISTS "fresh_schema"."expected_table"' in sql
