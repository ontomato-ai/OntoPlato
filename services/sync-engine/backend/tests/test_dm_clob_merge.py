"""CLOB destination types must survive DM MERGE's derived-table binding."""
from app.targets.plugins.dm.sink import DMSink
from app.targets.sql.model import SQLColumn, SQLTable, SQLTargetModel
from test_dm_sink import RecordingDMConnection, target

import pytest


def _sink():
    sink = DMSink(target(schema=""))
    sink.model = SQLTargetModel(tables={"document": SQLTable("document", {
        "object_id": SQLColumn("object_id", "string"), "label": SQLColumn("label", "string"),
        "body": SQLColumn("body", "text"), "payload": SQLColumn("payload", "json")})})
    sink.connection = RecordingDMConnection()
    sink.context = object()
    return sink


def test_clob_object_metadata_and_tombstone_merge_use_explicit_clob_expression():
    sink = _sink()
    body = "中文🙂e\u0301" + "a" * (1024 * 1024)
    statement, parameters = sink._object_merge_plan({"class_name": "document", "object_id": "D1", "values": {"label": "name", "body": body, "payload": '{"a":1}'}})
    assert 'cast(? as clob) as "body"' in statement
    assert 'cast(? as clob) as "payload"' in statement
    assert '? as "label"' in statement and '? as "object_id"' in statement
    assert parameters == ["D1", "name", body, '{"a":1}']
    metadata_sql, metadata_values = sink._metadata_upsert_plan("metadata", "key", body)
    assert 'cast(? as clob) as "metadata_value"' in metadata_sql and metadata_values == ["key", body]
    tombstone_sql, tombstone_values = sink._tombstone_plan({"class_name": "document", "object_id": "D1", "values": {"body": body}})
    assert 'cast(? as clob) as "values"' in tombstone_sql and body in tombstone_values[2]


@pytest.mark.asyncio
async def test_clob_cast_keeps_one_executemany_and_one_commit_without_truncation():
    sink = _sink()
    records = [{"class_name": "document", "object_id": f"D{i}", "values": {"body": value}}
               for i, value in enumerate([None, "", "中🙂" + "a" * (100 * 1024), "中🙂" + "b" * (1024 * 1024)])]
    await sink._write_batches(records, sink._object_merge_plan)
    assert len(sink.connection.many) == 1 and sink.connection.commit_count == 1
    sql, rows = sink.connection.many[0]
    assert 'cast(? as clob) as "body"' in sql
    assert [row[1] for row in rows] == [record["values"]["body"] for record in records]
