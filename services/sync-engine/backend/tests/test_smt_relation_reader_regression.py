"""SMT 维修人员关联与精确 JSON 读取的回归，覆盖实际 reader 入口。"""
from contextlib import contextmanager
from decimal import Decimal

import pytest

from app.sources.postgres import PostgresSourceReader, _configure_read_session
from tests.test_postgres_source_reader import FakeConnection


@pytest.mark.parametrize("binding,key", [(None, "001"), ({"key_path": "$[*]"}, ["001", "002"])])
def test_supplied_driver_relation_compiles_complete_helper_dependencies(binding, key):
    connection = FakeConnection([[{
        "driver_row_index": 1,
        "driver_row_data": {"engineer_id": key},
        "t0_row_data": {"emp_name": "001", "emp_id": "E1"},
    }]])

    @contextmanager
    def factory():
        yield connection

    result = PostgresSourceReader(factory).resolve_relation_contexts(
        project_id=88, row_indices=[1], driver_rows={1: {"engineer_id": key}},
        relation_specs=[{
            "relationship_key": "fault_repaired_by_employee",
            "driver_table": "repair", "driver_datasource_id": 360,
            "table_datasources": {"repair": 360, "employee": 360},
            "joins": [{"left_table": "repair", "left_field": "engineer_id",
                       "right_table": "employee", "right_field": "emp_name",
                       "operator": "field_eq", "left_binding": binding}],
        }],
    )
    assert result[1]["fault_repaired_by_employee"][0]["employee"]["emp_id"] == "E1"
    sql, params = connection.cursor_instance.executed
    assert sql.count("%s") == len(params)
    assert "001" in str(params)


def test_read_session_installs_connection_scoped_decimal_json_loader(monkeypatch):
    import app.sources.postgres as module

    connection = FakeConnection([])
    connection.adapters = object()
    installed = []
    monkeypatch.setattr(module, "set_json_loads", lambda loader, *, context: installed.append((loader, context)))
    _configure_read_session(connection)
    assert len(installed) == 1
    loader, context = installed[0]
    assert context is connection
    value = loader(b'{"amount":12345678901234567890.123456789,"code":"001"}')
    assert value == {"amount": Decimal("12345678901234567890.123456789"), "code": "001"}
    assert connection.commands[0] == "set transaction read only"
