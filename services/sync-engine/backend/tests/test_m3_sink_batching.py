"""M3 object write batching: object statements can use a larger batch than relations."""

import pytest

from app.targets.m3.sink import M3Sink


class RecordingTransport:
    def __init__(self):
        self.statements = []

    async def execute(self, statement):
        self.statements.append(str(statement))


def m3_target():
    return {
        "id": 1,
        "target_type": "m3",
        "endpoint": "http://m3.example.com:8080",
        "config": {},
    }


@pytest.mark.asyncio
async def test_object_batch_is_larger_than_relation_batch_and_reduces_requests():
    sink = M3Sink(m3_target())
    transport = RecordingTransport()

    await sink._execute_records(
        "object",
        (f"insert object {index}" for index in range(300)),
        transport,
        batch_rows=sink.object_batch_rows,
    )

    assert sink.object_batch_rows > 100
    assert len(transport.statements) == 2
    assert transport.statements[0].count("insert object") == sink.object_batch_rows
