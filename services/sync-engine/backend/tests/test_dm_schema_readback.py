"""Configured physical DM schemas must not be renamed as ontology identifiers."""
import pytest

from app.targets.plugins.dm.sink import DMSink
from app.targets.sql.model import SQLForeignKey, SQLTable, SQLTargetModel
from test_dm_sink import RecordingDMConnection, target


@pytest.mark.asyncio
async def test_physical_schema_spelling_is_preserved_in_all_metadata_queries():
    connection = RecordingDMConnection(metadata_rows={"all_tab_columns": [("child", "parent_id", "VARCHAR", 255, None, 0)],
        "all_constraints": [("fk_child_parent",)], "all_cons_columns": [("child", "parent_id", "fk_child_parent", "parent")]})
    sink = DMSink(target(schema="SSDMT_20261111A"))
    sink.connection = connection
    assert sink.schema == "SSDMT_20261111A"
    assert "child" in await sink._fetch_existing_columns()
    assert await sink._fetch_existing_foreign_keys() == {"fk_child_parent"}
    assert await sink._fetch_foreign_key_dependencies() == [("child", "parent_id", "fk_child_parent", "parent")]
    assert connection.params == [["SSDMT_20261111A"]] * 3
    sink.model = SQLTargetModel({"child": SQLTable("child", foreign_keys=[SQLForeignKey("fk_child_parent", "parent_id", ("parent", "object_id"))])})
    for _ in range(2):
        await sink._ensure_foreign_keys()
    assert not sink.schema_errors
    assert not any("add constraint" in sql.lower() for sql in connection.sql)


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["_fetch_existing_foreign_keys", "_fetch_foreign_key_dependencies"])
@pytest.mark.parametrize("stage", ["cursor", "execute", "fetchall"])
async def test_unknown_metadata_failures_propagate_before_ddl(method, stage):
    original = RuntimeError("permission denied" if stage == "execute" else "connection lost")
    class Broken(RecordingDMConnection):
        def cursor(self):
            if stage == "cursor":
                raise original
            return self
        def execute(self, *_args):
            if stage == "execute":
                raise original
        def fetchall(self):
            if stage == "fetchall":
                raise original
    sink = DMSink(target(schema="SSDMT_20261111A"))
    sink.connection = Broken()
    with pytest.raises(RuntimeError, match="读取达梦目标外键") as caught:
        await getattr(sink, method)()
    assert caught.value.__cause__ is original
