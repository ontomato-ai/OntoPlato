from datetime import date, datetime
from decimal import Decimal

from app.targets.plugins.dm.export_sql import _column_type, _literal


def test_dm_export_type_mapping():
    assert _column_type({"data_type": "VARCHAR", "char_length": 255}) == "varchar(255)"
    assert _column_type({"data_type": "CLOB"}) == "clob"
    assert _column_type({"data_type": "DECIMAL", "precision": 18, "scale": 2}) == "decimal(18,2)"
    assert _column_type({"data_type": "DATETIME"}) == "datetime"


def test_dm_export_literals_are_executable():
    assert _literal("O'Reilly") == "'O''Reilly'"
    assert _literal(None) == "NULL"
    assert _literal(Decimal("12.30")) == "12.30"
    assert _literal(date(2026, 10, 24)) == "TO_DATE('2026-10-24','YYYY-MM-DD')"
    assert _literal(datetime(2026, 10, 24, 12, 3, 4)) == (
        "TO_DATE('2026-10-24 12:03:04','YYYY-MM-DD HH24:MI:SS')"
    )
    clob = _literal("中文clob", column_type="CLOB")
    assert clob == "TO_CLOB('中文clob')"
    long_clob = _literal("x" * 4500, column_type="CLOB")
    assert long_clob.count("TO_CLOB(") == 3


def test_dm_export_table_query_filters_metadata_for_prefixed_targets():
    from app.targets.plugins.dm.export_sql import _table_query

    sql = _table_query("p42_")
    assert "LIKE ? ESCAPE" in sql
    assert "NOT LIKE ? ESCAPE" in sql
    assert sql.count("?") == 3
    assert _table_query().count("?") == 1
