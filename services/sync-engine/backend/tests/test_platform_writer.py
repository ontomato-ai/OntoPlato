import asyncio

from app.targets.platform_writer import PlatformWriteClient, PlatformWriteError


def _client(calls, response=(200, {"success": True, "count": 2})):
    def sender(url, body, headers, timeout):
        calls.append((url, body, headers, timeout))
        return response

    return PlatformWriteClient("http://data-engine.example/", headers={"Authorization": "Bearer service"}, sender=sender)


def test_platform_write_client_posts_explicit_contracts():
    calls = []
    client = _client(calls)
    assert asyncio.run(client.batch_upsert(class_name="customer", objects=[{"id": "c1"}, {"id": "c2"}], sandbox_id="sb_", domain_id="d1")) == 2
    assert asyncio.run(client.batch_delete(class_name="customer", primary_keys=["c1"], sandbox_id="sb_", domain_id="d1")) == 2
    assert asyncio.run(client.upsert_relations(edges=[{"relationName": "owns", "sourceClassName": "customer", "sourceObjId": "c1", "targetClassName": "order", "targetObjId": "o1"}], sandbox_id="sb_", domain_id="d1")) == 2
    materialize = asyncio.run(client.materialize(class_names=["customer"], edge_types=["owns"], sandbox_id="sb_", domain_id="d1"))
    assert materialize["success"] is True
    urls = [call[0] for call in calls]
    assert urls == [
        "http://data-engine.example/writeFunctionOperation/batchUpsert",
        "http://data-engine.example/writeFunctionOperation/batchDelete",
        "http://data-engine.example/writeFunctionOperation/upsertRelations",
        "http://data-engine.example/writeFunctionOperation/materializeSyncTarget",
    ]
    assert calls[0][1]["objs"] == [{"id": "c1"}, {"id": "c2"}]
    assert calls[0][1]["sandboxId"] == "sb_" and calls[0][1]["domainId"] == "d1"
    assert calls[0][2]["Authorization"] == "Bearer service"
    assert calls[3][1]["edgeTypes"] == ["owns"]


def test_platform_write_client_refuses_unsuccessful_response():
    calls = []
    client = _client(calls, response=(200, {"success": False, "message": "target is read-only"}))
    try:
        asyncio.run(client.batch_delete(class_name="customer", primary_keys=["c1"], sandbox_id="sb_", domain_id="d1"))
        raise AssertionError("expected PlatformWriteError")
    except PlatformWriteError as error:
        assert "target is read-only" in str(error)
        assert error.status == 200
