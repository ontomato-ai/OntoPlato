import asyncio

from app.targets.platform_sink import PlatformTargetSink, build_platform_sink, test_platform_connection as probe_platform_connection


class FakeClient:
    def __init__(self):
        self.calls = []

    async def materialize(self, **kw):
        self.calls.append(("materialize", kw)); return {"success": True}

    async def batch_upsert(self, **kw):
        self.calls.append(("batch_upsert", kw)); return len(kw["objects"])

    async def upsert_relations(self, **kw):
        self.calls.append(("upsert_relations", kw)); return len(kw["edges"])

    async def batch_delete(self, **kw):
        self.calls.append(("batch_delete", kw)); return len(kw["primary_keys"])


def _sink():
    client = FakeClient()
    sink = PlatformTargetSink(target_key="platform", client=client, sandbox_id="sb_", domain_id="d1",
                              class_names=["customer"], edge_types=["owns"])
    return sink, client


def test_platform_sink_materializes_and_maps_objects_relations_deletes():
    sink, client = _sink()
    asyncio.run(sink.open(None))
    assert client.calls[0][0] == "materialize"
    asyncio.run(sink.write_objects([
        {"class_name": "customer", "object_id": "c1", "values": {"name": "甲"}},
        {"class_name": "customer", "object_id": "c2", "values": {}},
    ]))
    kind, kw = client.calls[1]
    assert kind == "batch_upsert" and kw["class_name"] == "customer"
    assert kw["objects"] == [{"object_id": "c1", "name": "甲"}, {"object_id": "c2"}]
    asyncio.run(sink.write_relations([{"relationship_key": "owns", "from_class": "customer", "from_id": "c1", "to_class": "order", "to_id": "o1"}]))
    assert client.calls[2][1]["edges"] == [
        {"relationName": "owns", "sourceClassName": "customer", "sourceObjId": "c1", "targetClassName": "order", "targetObjId": "o1"}
    ]
    asyncio.run(sink.tombstone_objects([{"class_name": "customer", "object_id": "c1"}]))
    assert client.calls[3] == ("batch_delete", {"class_name": "customer", "primary_keys": ["c1"], "sandbox_id": "sb_", "domain_id": "d1"})
    assert asyncio.run(sink.finish()) == {"objects_written": 2, "relations_written": 1, "objects_deleted": 1}


def test_build_platform_sink_reads_target_config_and_auth():
    target = {
        "target_key": "platform_write",
        "config": {"platform_base_url": "http://data-engine.example/", "sandbox_id": "sb_", "domain_id": "d1",
                   "class_names": ["customer"], "edge_types": ["owns"]},
        "auth_config": {"service_token": "secret-token"},
    }
    sink = build_platform_sink(target)
    assert isinstance(sink, PlatformTargetSink)
    assert sink.target_key == "platform_write"
    assert sink._client._base_url == "http://data-engine.example"
    assert sink._client._headers["X-Data-Sync-Write-Token"] == "secret-token"
    assert sink._sandbox_id == "sb_" and sink._domain_id == "d1"
    assert probe_platform_connection({"config": {"platform_base_url": "http://127.0.0.1:1/"}})["status"] == "failed"
    assert probe_platform_connection({"config": {}})["status"] == "failed"
    for missing in ("platform_base_url", "domain_id"):
        broken = {"config": {**target["config"]}, "auth_config": target["auth_config"]}
        del broken["config"][missing]
        try:
            build_platform_sink(broken)
            raise AssertionError(f"expected ValueError for missing {missing}")
        except ValueError:
            pass
    real_domain = {"config": {**target["config"], "sandbox_id": ""}, "auth_config": target["auth_config"]}
    assert build_platform_sink(real_domain)._sandbox_id == ""


def test_platform_sink_keeps_pipeline_identity_and_refuses_incomplete_records():
    sink, client = _sink()
    asyncio.run(sink.write_objects([{"class_name": "customer", "object_id": "pipeline-id",
                                     "values": {"object_id": "stale-value", "name": "甲"}}]))
    assert client.calls[0][1]["objects"] == [{"name": "甲", "object_id": "pipeline-id"}]
    try:
        asyncio.run(sink.write_relations([{"relationship_key": "owns", "from_class": "customer", "from_id": "", "to_class": "order", "to_id": "o1"}]))
        raise AssertionError("expected ValueError for incomplete relation")
    except ValueError:
        pass
    try:
        asyncio.run(sink.write_objects([{"class_name": "", "object_id": "c1", "values": {}}]))
        raise AssertionError("expected ValueError for missing class name")
    except ValueError:
        pass
    assert len(client.calls) == 1
