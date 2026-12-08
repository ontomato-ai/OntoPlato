"""脚本短期来源授权与冻结表边界，禁止跨项目或结束任务继续读。"""
from contextlib import contextmanager
from pathlib import Path
import sys

import pytest
from fastapi import FastAPI
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import script_sources as sources


def test_grant_rejects_tampering_and_expiry(monkeypatch):
    monkeypatch.setattr(sources.settings, "DATA_SYNC_INTERNAL_TOKEN", "test-signing-key")
    grant = sources.issue_grant(7, "task", "checksum", 30)
    assert sources.verify_grant(grant)["project_id"] == 7
    with pytest.raises(Exception) as error:
        sources.verify_grant(grant + "x")
    assert error.value.status_code == 403
    monkeypatch.setattr(sources.time, "time", lambda: 10**12)
    with pytest.raises(Exception) as error:
        sources.verify_grant(grant)
    assert error.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("storage", ["external_source", "postgresql_view_v2"])
async def test_source_proxy_enforces_task_and_scan_and_preserves_schema(monkeypatch, storage):
    from app.sources import reader_factory
    monkeypatch.setattr(sources.settings, "DATA_SYNC_INTERNAL_TOKEN", "test-signing-key")
    seen = {}
    state = {"active": True}
    scan = {"scan_id": "s1", "datasource_id": 9, "table_name": "items",
            "storage": storage, "schema_name": "private", "table_ref": "private.items"}

    class Reader:
        def iter_rows(self, **kwargs):
            seen.update(kwargs)
            try:
                yield {"row_index": 0, "row_key": "key-b", "data": {"id": 1}}
                yield {"row_index": 1, "data": {"id": 2}}
            finally:
                seen["closed"] = True

    class Registry:
        def create(self, binding):
            assert binding == scan
            return Reader()

    monkeypatch.setattr(reader_factory, "build_source_reader_registry", lambda **kwargs: Registry())
    from app.sources import postgres
    class Pool:
        def __init__(self, *_args, **_kwargs): pass
        def connection(self): pass
        def close(self): seen["pool_closed"] = True
    monkeypatch.setattr(postgres, "PostgresSourcePool", Pool)

    class Connection:
        def execute(self, sql, params):
            assert params == (7, "task")
            return self

        def fetchone(self):
            return {"payload": {"dag": {"scripts": {"script": {"checksum": "checksum",
                    "manifest": {"source_bindings": [scan]}}}}}} if state["active"] else None

    @contextmanager
    def connection():
        yield Connection()

    app = FastAPI()
    app.include_router(sources.build_router(connection))
    headers = {"X-Script-Source-Grant": sources.issue_grant(7, "task", "checksum", 60)}
    url = "/api/v1/application/script-source/rows"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(url, headers=headers, json={"scan_id": "other"})).status_code == 403
        response = await client.post(url, headers=headers, json={"scan_id": "s1", "batch_size": 1, "after_row_key": "key-a"})
        assert response.status_code == 200
        assert len(response.json()["data"]["rows"]) == 1
        if storage == "external_source":
            assert seen["schema_name"] == "private" and seen["table_ref"] == "private.items"
        else:
            assert seen["after_row_key"] == "key-a" and seen["pool_closed"]
        assert response.json()["data"]["next_row_key"] == "key-b"
        assert seen["closed"]
        state["active"] = False
        assert (await client.post(url, headers=headers, json={"scan_id": "s1"})).status_code == 403
