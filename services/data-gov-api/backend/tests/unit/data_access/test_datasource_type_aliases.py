"""Regression tests for datasource type aliases and fast optional profiling."""
from inspect import getsource

from services.datasource_types import normalize_datasource_type
from services.field_value_profile import _sample_table_tags


def test_common_database_type_aliases_are_canonical():
    assert normalize_datasource_type("postgres") == "postgresql"
    assert normalize_datasource_type(" PGSQL ") == "postgresql"
    assert normalize_datasource_type("mssql") == "sqlserver"
    assert normalize_datasource_type("sql-server") == "sqlserver"
    assert normalize_datasource_type("postgresql") == "postgresql"


def test_optional_value_profile_uses_one_bounded_page_not_many_key_seeks():
    source = getsource(_sample_table_tags)
    assert 'strategy="first_n"' in source
    assert 'strategy="spread"' not in source
