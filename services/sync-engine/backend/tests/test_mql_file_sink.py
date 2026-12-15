import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.targets.base import PipelineRunContext


def _context(tmp_path: Path) -> PipelineRunContext:
    plan = {
        "ontology": {
            "publish_namespace": "sales",
            "classes": [{
                "class_name": "Customer",
                "class_alias": "客户",
                "attributes": [
                    {"attr_key": "name", "field_name": "name", "data_type": "string", "name_zh": "姓名"},
                    {"attr_key": "age", "field_name": "age", "data_type": "integer", "name_zh": "年龄"},
                ],
            }, {
                "class_name": "Order",
                "class_alias": "订单",
                "attributes": [
                    {"attr_key": "amount", "field_name": "amount", "data_type": "double", "name_zh": "金额"},
                ],
            }, {
                "class_name": "OrderItem",
                "class_alias": "订单项",
                "attributes": [],
            }],
            "relationships": [{
                "relationship_key": "customer_places_order",
                "edge_name": "places",
                "edge_alias": "下单",
                "from_class": "Customer",
                "to_class": "Order",
            }, {
                "relationship_key": "order_contains_item",
                "edge_name": "contains",
                "edge_alias": "包含",
                "from_class": "Order",
                "to_class": "OrderItem",
            }],
        },
        "mapping": {
            "rules": [{
                "mapping_ir": {
                    "target_ref": {
                        "entity_key": "Customer",
                        "field_name": "name",
                        "canonical_type": "string",
                    },
                },
            }],
        },
    }
    return PipelineRunContext(
        run_id="run-export",
        project_id=42,
        release_batch_id=10,
        plan_id="dsp-plan",
        plan_checksum="a" * 64,
        plan=plan,
    )


def test_mql_file_sink_streams_schema_objects_and_relations_to_atomic_files(tmp_path):
    from app.targets.mql_file import MQLFileSink

    sink = MQLFileSink(tmp_path)
    context = _context(tmp_path)

    async def execute():
        await sink.open(context)
        await sink.write_objects([
            {
                "class_name": "Customer",
                "object_id": "sales_customer:C-1",
                "values": {"name": "Ada", "age": 36},
            },
        ])
        await sink.write_objects([
            {
                "class_name": "Customer",
                "object_id": "sales_customer:C-2",
                "values": {"name": "Grace", "age": 40},
            },
            {
                "class_name": "Order",
                "object_id": "sales_order:O-1",
                "values": {"amount": 19.8},
            },
        ])
        await sink.write_relations([
            {
                "relationship_key": "customer_places_order",
                "edge_name": "places",
                "from_class": "Customer",
                "to_class": "Order",
                "from_id": "sales_customer:C-1",
                "to_id": "sales_order:O-1",
            },
            {
                "relationship_key": "order_contains_item",
                "edge_name": "contains",
                "from_class": "Order",
                "to_class": "OrderItem",
                "from_id": "sales_order:O-1",
                "to_id": "OrderItem:I-1",
            },
        ])
        return await sink.finish()

    result = asyncio.run(execute())

    artifacts = result["artifacts"]
    assert len(artifacts) == 5
    assert len({item["artifact_key"] for item in artifacts}) == 5
    schema_artifact = next(item for item in artifacts if item["artifact_type"] == "m3_schema_mql")
    object_artifacts = [item for item in artifacts if item["artifact_type"] == "m3_object_data_mql"]
    relation_artifacts = [item for item in artifacts if item["artifact_type"] == "m3_relation_data_mql"]
    assert {item["metadata"]["class_name"] for item in object_artifacts} == {"customer", "f_order"}
    assert {item["metadata"]["relationship_key"] for item in relation_artifacts} == {
        "customer_places_order",
        "order_contains_item",
    }
    assert {item["metadata"]["record_count"] for item in object_artifacts} == {1, 2}
    assert {item["metadata"]["record_count"] for item in relation_artifacts} == {1}

    schema_path = Path(schema_artifact["path"])
    assert schema_path.is_file()
    assert all(Path(item["path"]).is_file() for item in artifacts)
    assert not list(tmp_path.glob("*.tmp"))
    schema = schema_path.read_text(encoding="utf-8")
    assert "create class if not exists /sales/customer" in schema
    assert "create edge type sales.places" in schema
    assert "create edge type sales.contains" in schema
    object_contents = {
        item["metadata"]["class_name"]: Path(item["path"]).read_text(encoding="utf-8")
        for item in object_artifacts
    }
    relation_contents = {
        item["metadata"]["relationship_key"]: Path(item["path"]).read_text(encoding="utf-8")
        for item in relation_artifacts
    }
    assert object_contents["customer"].count("insert into /sales/customer") == 2
    assert "insert into /sales/order" not in object_contents["customer"]
    assert object_contents["f_order"].count("insert into /sales/f_order") == 1
    assert "insert into /sales/customer" not in object_contents["f_order"]
    assert "sales_customer:C-1" in object_contents["customer"]
    assert "create ('sales_customer:C-1')-[:places]->('sales_f_order:O-1')" in relation_contents["customer_places_order"]
    assert "order_contains_item" not in relation_contents["customer_places_order"]
    assert "create ('sales_f_order:O-1')-[:contains]->('sales_orderitem:I-1')" in relation_contents["order_contains_item"]
    assert "customer_places_order" not in relation_contents["order_contains_item"]
    assert result["object_count"] == 3
    assert result["relation_count"] == 2


def test_mql_file_sink_normalizes_bare_object_ids_for_objects_and_relations(tmp_path):
    from app.targets.mql_file import MQLFileSink

    sink = MQLFileSink(tmp_path)
    context = _context(tmp_path)

    async def execute():
        await sink.open(context)
        await sink.write_objects([{
            "class_name": "Customer",
            "object_id": "1000001",
            "values": {"id": "1000001", "name": "Ada"},
        }])
        await sink.write_relations([{
            "relationship_key": "customer_places_order",
            "from_class": "Customer",
            "to_class": "Order",
            "from_id": "1000001",
            "to_id": "2000001",
        }])
        return await sink.finish()

    result = asyncio.run(execute())

    object_artifact = next(
        item for item in result["artifacts"]
        if item["artifact_type"] == "m3_object_data_mql"
    )
    relation_artifact = next(
        item for item in result["artifacts"]
        if item["artifact_type"] == "m3_relation_data_mql"
    )
    object_mql = Path(object_artifact["path"]).read_text(encoding="utf-8")
    relation_mql = Path(relation_artifact["path"]).read_text(encoding="utf-8")

    assert "'sales_customer:1000001'" in object_mql
    assert "'1000001'" not in object_mql
    assert "create ('sales_customer:1000001')-[:places]->('sales_f_order:2000001')" in relation_mql
    assert "'1000001'" not in relation_mql


def test_mql_file_sink_removes_partial_files_when_pipeline_aborts(tmp_path):
    from app.targets.mql_file import MQLFileSink

    sink = MQLFileSink(tmp_path)

    async def execute():
        await sink.open(_context(tmp_path))
        await sink.write_objects([{
            "class_name": "Customer",
            "object_id": "sales_customer:C-1",
            "values": {"name": "Ada"},
        }])
        await sink.write_relations([{
            "relationship_key": "customer_places_order",
            "edge_name": "places",
            "from_class": "Customer",
            "to_class": "Order",
            "from_id": "sales_customer:C-1",
            "to_id": "sales_order:O-1",
        }])
        await sink.abort(RuntimeError("interrupted"))

    asyncio.run(execute())

    assert not [path for path in tmp_path.iterdir() if path.name != ".locks"]


def test_mql_file_sink_removes_stale_artifacts_when_run_id_is_reused(tmp_path):
    from app.targets.mql_file import MQLFileSink

    async def first_export():
        sink = MQLFileSink(tmp_path)
        await sink.open(_context(tmp_path))
        await sink.write_objects([
            {
                "class_name": "Customer",
                "object_id": "sales_customer:C-1",
                "values": {"name": "Ada"},
            },
            {
                "class_name": "Order",
                "object_id": "sales_order:O-1",
                "values": {"amount": 19.8},
            },
        ])
        await sink.write_relations([{
            "relationship_key": "customer_places_order",
            "edge_name": "places",
            "from_class": "Customer",
            "to_class": "Order",
            "from_id": "sales_customer:C-1",
            "to_id": "sales_order:O-1",
        }])
        return await sink.finish()

    async def second_export():
        sink = MQLFileSink(tmp_path)
        await sink.open(_context(tmp_path))
        await sink.write_objects([{
            "class_name": "Customer",
            "object_id": "sales_customer:C-2",
            "values": {"name": "Grace"},
        }])
        return await sink.finish()

    asyncio.run(first_export())
    result = asyncio.run(second_export())

    assert [item["metadata"].get("class_name") for item in result["artifacts"] if item["artifact_type"] == "m3_object_data_mql"] == ["customer"]
    assert not list(tmp_path.glob("run-export-object-f_order-*.mql"))
    assert not list(tmp_path.glob("run-export-relation-*.mql"))
    assert not list(tmp_path.glob(".run-export-*.tmp"))


def test_mql_file_sink_rejects_single_export_byte_overflow_and_cleans_partials(tmp_path):
    from app.targets.mql_file import MQLExportResourceError, MQLFileSink

    sink = MQLFileSink(tmp_path, max_mql_bytes=1)

    async def execute():
        with pytest.raises(MQLExportResourceError) as raised:
            await sink.open(_context(tmp_path))
        assert raised.value.code == "mql_export_mql_budget_exceeded"

    asyncio.run(execute())

    assert not list(tmp_path.glob("*.mql"))
    assert not list(tmp_path.glob("*.tmp"))


def test_mql_file_sink_rejects_root_quota_and_free_space_guard(tmp_path, monkeypatch):
    from app.targets import mql_file
    from app.targets.mql_file import MQLExportResourceError, MQLFileSink

    existing = tmp_path / "existing.bin"
    existing.write_bytes(b"12345678")
    quota_sink = MQLFileSink(
        tmp_path / "quota",
        quota_root=tmp_path,
        root_quota_bytes=8,
    )

    async def reject_quota():
        with pytest.raises(MQLExportResourceError) as raised:
            await quota_sink.open(_context(tmp_path))
        assert raised.value.code == "mql_export_root_quota_exceeded"

    asyncio.run(reject_quota())

    disk_usage = mql_file.shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        mql_file.shutil,
        "disk_usage",
        lambda _path: type(disk_usage)(disk_usage.total, disk_usage.used, 10),
    )
    free_sink = MQLFileSink(
        tmp_path / "free",
        quota_root=tmp_path,
        min_free_bytes=10,
    )

    async def reject_free_space():
        with pytest.raises(MQLExportResourceError) as raised:
            await free_sink.open(_context(tmp_path))
        assert raised.value.code == "mql_export_free_space_guard"

    asyncio.run(reject_free_space())


def test_mql_file_sink_cancellation_interrupts_batch_and_cleans_partial_files(tmp_path):
    from app.targets.mql_file import MQLFileSink

    class Cancelled(RuntimeError):
        pass

    calls = 0

    def cancellation_check():
        nonlocal calls
        calls += 1
        if calls >= 3:
            raise Cancelled("cancelled")

    sink = MQLFileSink(tmp_path, cancellation_check=cancellation_check)

    async def execute():
        await sink.open(_context(tmp_path))
        records = [
            {
                "class_name": "Customer",
                "object_id": f"sales_customer:C-{index}",
                "values": {"name": "Ada"},
            }
            for index in range(128)
        ]
        with pytest.raises(Cancelled):
            try:
                await sink.write_objects(records)
            except BaseException as exc:
                await sink.abort(exc)
                raise

    asyncio.run(execute())

    assert not list(tmp_path.glob("*.mql"))
    assert not list(tmp_path.glob("*.tmp"))


def test_mql_file_sink_same_run_lock_fences_concurrent_retry(tmp_path):
    from app.targets.mql_file import MQLExportResourceError, MQLFileSink

    first = MQLFileSink(tmp_path, lock_timeout_seconds=0.05)
    second = MQLFileSink(tmp_path, lock_timeout_seconds=0.05)

    async def hold_first():
        await first.open(_context(tmp_path))

    asyncio.run(hold_first())

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(asyncio.run, second.open(_context(tmp_path)))
        with pytest.raises(MQLExportResourceError) as raised:
            future.result(timeout=2)
    assert raised.value.code == "mql_export_lock_timeout"
    assert list(tmp_path.glob(".run-export-schema.mql.tmp"))

    asyncio.run(first.abort(RuntimeError("done")))
    assert not list(tmp_path.glob("*.mql"))
    assert not list(tmp_path.glob("*.tmp"))
