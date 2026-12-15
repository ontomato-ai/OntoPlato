"""Replay policy 56's frozen API selection against isolated local target databases."""
import asyncio
import json
import os
import time
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import identity_rebuild as rebuild
from app import release_pipeline
from app.targets.destination import physical_location
from test_pipeline_orchestrator import _plan, _refresh_plan_checksum, _runtime


RESOURCE = "5e8fdc03958ddb0001b752a8"
GENERATION = "dg_rebuild_" + "a" * 18


def policy56():
    from app.main import api_source_resource_selected_classes
    snapshot = json.loads((Path(__file__).parent / "fixtures/project89_policy56_selection.json").read_text(encoding="utf8"))
    plan = _plan()
    plan["project_id"] = 89
    plan["release_scope"] = snapshot["dispatch"]
    resources = plan["release_scope"]["api_source_sync"]["resource_ids"]
    selected = api_source_resource_selected_classes(snapshot, resources)
    scan, = [s for s in snapshot["sources"] if s["table_name"] in resources]
    assert scan["scan_id"] == "binding-182" and selected == ["business_task", "stage_task"]
    plan["release_scope"]["api_source_sync"]["resource_binding_ids"] = [182]
    plan["sources"][0].update(scan)
    ontology = plan["ontology"]
    ontology.update(identity_rebuild_namespace=GENERATION, publish_namespace=GENERATION)
    plan["version_binding"].update(release_candidate_id=227, ontology_version="v3.14")
    plan.update(plan["version_binding"])
    classes, rules = [], []
    for name in selected:
        item = deepcopy(ontology["classes"][0])
        item.update(class_name=name, entity_key=name, attributes=[{"field_name": "name", "data_type": "string"}],
                    source_refs=[{"datasource_id": 7, "table_name": RESOURCE}])
        item["identity_rule"].update(primary_source_table=RESOURCE,
            id_expression="{namespace}_" + name + ":{" + RESOURCE + ".customer_id}")
        classes.append(item)
        rule = deepcopy(plan["mapping"]["rules"][0])
        rule["mapping_definition_id"] = "map-" + name
        rule["mapping_ir"]["source_refs"][0]["table_name"] = RESOURCE
        rule["mapping_ir"]["target_ref"]["entity_key"] = name
        rules.append(rule)
    ontology["classes"], plan["mapping"]["rules"] = classes, rules
    return _refresh_plan_checksum(plan)


@pytest.mark.parametrize("kind,space", [
    ("postgresql", {"database": "orders", "schema": "public"}), ("mysql", {"database": "orders"}),
    ("dm", {"schema": "ORDERS", "table_prefix": "P_"}), ("m3", {"company": "example"}),
])
def test_same_names_do_not_identify_destinations(kind, space):
    target = dict(id=203, target_type=kind, endpoint="db-one:1234", config=space)
    location = physical_location(target, "orders")
    assert location != physical_location({**target, "endpoint": "db-two:1234"}, "orders")
    assert location == physical_location({**target, "id": 99}, "orders")
    if kind == "dm":
        assert location != physical_location({**target, "config": {**space, "table_prefix": "Q_"}}, "orders")
    if kind == "m3":
        assert location != physical_location({**target, "config": {"company": "second"}}, "orders")
        assert location != physical_location(target, "orders2")


def add_batch(runtime, target):
    with runtime.connection() as conn:
        return conn.execute("""insert into release_batches
            (project_id,batch_code,name,scope_type,source_type,target_summary,status,created_at,updated_at)
            values (89,?,'policy 56','full','data_sync',?,'running',now(),now()) returning id""",
            (uuid4().hex, json.dumps([{k:v for k,v in target.items() if k != 'auth_config'}]))).fetchone()["id"]


def test_m3_catalog_with_null_message_and_populated_data_is_occupied():
    from app.targets.m3.client import schema_rows
    rows = [{"name": "/orders/original"}]
    assert schema_rows({"message": None, "data": rows}, empty_children=True) == rows
    assert schema_rows({"message": None}, empty_children=True) == []


def test_first_sql_write_reports_only_unmapped_required_fields_of_selected_tables():
    plan = policy56()
    for item in plan["ontology"]["classes"]:
        item["attributes"].extend([
            {"field_name": "record_origin", "required": True, "mapping_status": "unmapped",
             "generation_spec": {"strategy": "enum_choice"}},
            {"field_name": "notes", "required": False, "mapping_status": "unmapped"},
        ])
    with pytest.raises(rebuild.RequiredMappingsMissing) as error:
        rebuild.validate_required_mappings(plan, ["business_task"])
    assert error.value.fields == ["business_task.record_origin"]
    business = next(cls for cls in plan["ontology"]["classes"] if cls["class_name"] == "business_task")
    origin = next(attr for attr in business["attributes"] if attr["field_name"] == "record_origin")
    origin["constraint_spec"] = {"physical": {"postgresql_write_role": "write_origin"}}
    rebuild.validate_required_mappings(plan, ["business_task"], target_type="postgresql")
    for target_type in ("dm", "mysql"):
        with pytest.raises(rebuild.RequiredMappingsMissing):
            rebuild.validate_required_mappings(plan, ["business_task"], target_type=target_type)
    ir = {"target_ref": {"entity_key": "business_task", "field_name": "record_origin"}}
    ir["source_refs"] = deepcopy(plan["mapping"]["rules"][0]["mapping_ir"]["source_refs"])
    plan["mapping"]["rules"].append({"status": "published", "mapping_ir": ir})
    with pytest.raises(ValueError, match=r"business_task\.record_origin.*映射冲突"):
        rebuild.validate_required_mappings(plan, ["business_task"], target_type="postgresql")
    rebuild.validate_required_mappings(plan, ["business_task"])


def test_local_policy56_pipeline(monkeypatch):
    raw = os.environ.get("TEST_DESTINATION_56")
    if not raw:
        pytest.skip("requires an empty, dedicated local target")
    target = json.loads(raw)
    assert "dest56_" in str(target["config"]) and target["id"] == 203
    from postgres_test_support import DATABASE_URL
    monkeypatch.setattr(release_pipeline.settings, "DATA_SYNC_SOURCE_DATABASE_URL", DATABASE_URL)
    m3_ids = {}
    live_m3 = target["target_type"] == "m3" and os.environ.get("TEST_DESTINATION_M3_LIVE") == "1"
    if target["target_type"] == "m3" and not live_m3:
        import re
        from urllib.parse import parse_qs
        import httpx
        from app.targets.m3.client import M3Transport
        classes = {}
        async def handle(req):
            if req.method == "GET":
                namespace = req.url.params.get("id", "").strip("/")
                rows = [{"name": f"/{namespace}/{name}", "fields": []} for name in sorted(classes.get(namespace, set()))]
                return httpx.Response(200, json={"status":"ok", "message": rows})
            mql = parse_qs(req.content.decode())["mql"][0]
            namespace = next((name for name in (GENERATION, isolated_namespace) if name in mql), GENERATION)
            if "create class" in mql.lower():
                classes.setdefault(namespace, set()).update(n for n in ("business_task", "stage_task") if f"/{n}" in mql)
            if "insert into" in mql.lower():
                m3_ids.setdefault(namespace, set()).update(re.findall(r"(?:business_task|stage_task):[0-9]+", mql))
            return httpx.Response(200, json={"status": "ok", "message": []})
        transport = httpx.MockTransport(handle)
        connect_m3 = M3Transport.connect
        async def connect_local(target, **kwargs):
            return await connect_m3(target, **{**kwargs, "transport": transport})
        monkeypatch.setattr(M3Transport, "connect", staticmethod(connect_local))
    plan = policy56()
    isolated_namespace = "dg_rebuild_" + uuid4().hex[:18]
    first_namespace = GENERATION
    if live_m3:
        first_namespace = "dg_rebuild_" + uuid4().hex[:18]
        plan["ontology"].update(identity_rebuild_namespace=first_namespace, publish_namespace=first_namespace)
        plan = _refresh_plan_checksum(plan)
    runtime = _runtime()
    count = int(os.getenv("TEST_DESTINATION_ROWS", "1000"))
    from app.targets.lease_guard import LeaseGuardedSink
    writes = 0

    async def interrupt_after_ack(self, records):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise RuntimeError("interrupted after a committed microbatch")
        return await self.__getattr__("write_objects")(records)

    class VisitPage:
        def iter_rows(self, **kwargs):
            for i in range(max(1, kwargs.get("after_row_index", 0) + 1), count + 1):
                yield {"row_index": i, "data": {"customer_id": str(i), "name": "visit " + str(i)}}

    monkeypatch.setattr(release_pipeline, "build_source_reader_registry",
                        lambda **_: SimpleNamespace(create=lambda scan: VisitPage()))
    async def exercise():
        selected = ["business_task", "stage_task"]
        if target["target_type"] == "postgresql":
            from unittest.mock import AsyncMock
            from app import main
            from app.api.schemas import ReleaseBatchPayload
            from app.targets.destination import digest
            monkeypatch.setattr(main, "db_conn", runtime.connection)
            monkeypatch.setattr(main, "get_available_targets", lambda project, ids: [target] if project == 89 and ids == [203] else [])
            monkeypatch.setattr(main, "hydrate_runtime_context", AsyncMock(return_value={
                "contract": "PluginRuntimeContextV2", "resources": {"publication_plan": plan}}))
            request = SimpleNamespace(headers={"x-plugin-runtime-context-url": "http://local-replay/context"})
            payload = ReleaseBatchPayload(name="策略 56 · 拜访", source_type="data_sync", scope_type="full", target_ids=[203],
                scope_config={**plan["release_scope"], "release_candidate_id": 227, "namespace": first_namespace,
                              "api_destination_fingerprints": {"203": digest(physical_location(target))}})
            created = (await main.create_release(89, payload, request)).data
            assert created["scope_config"]["selected_classes"] == selected
            batch = created["id"]
            assert (await main.create_release(89, payload, request)).data["id"] == batch
            pinned = main.load_publication_plan(batch, require_published_candidate=True, strict=True)
        else:
            batch = add_batch(runtime, target)
            pinned = plan
        scope = {"selected_classes": selected}
        first_key, initial = await rebuild.assess_destination(runtime.connection, 89, plan, target, scope)
        assert initial["state"] == "initializing"
        started = time.perf_counter()
        async def run():
            return await release_pipeline.execute_publication_target(plan=pinned, project_id=89, target=target,
                release_batch_id=batch, control_runtime=runtime, selected_classes=selected)
        with monkeypatch.context() as interrupted:
            interrupted.setattr(LeaseGuardedSink, "write_objects", interrupt_after_ack, raising=False)
            with pytest.raises(Exception, match="interrupted after a committed microbatch"):
                await run()
        with runtime.connection() as conn:
            assert not conn.execute("select id from release_artifacts where artifact_type='identity_scope_completed'").fetchone()
        result = await run()
        assert result["destination_scope"]["state"] == "initialized", result
        print(f"{target['target_type']}: {2*count} objects, {time.perf_counter()-started:.3f}s")
        from app.targets.plugins.postgresql.driver import connect_postgresql
        from app.targets.plugins.mysql.driver import connect_mysql
        from app.targets.plugins.dm.driver import connect_dm
        from app.targets.plugins.dm.sink import DMSink
        kind = target["target_type"]
        if live_m3:
            await check_live_m3(first_namespace)
        elif kind == "m3":
            assert len(m3_ids[GENERATION]) == count * 2
        else:
            connect = {"postgresql": connect_postgresql, "mysql": connect_mysql, "dm": connect_dm}[kind]
            with closing(connect(target)) as conn, closing(conn.cursor()) as cur:
                for name in ("business_task", "stage_task"):
                    if kind == "dm":
                        name = '"' + DMSink(target)._physical_table_name(name) + '"'
                    cur.execute("select count(*) from " + name)
                    assert cur.fetchone()[0] == count
        delta = deepcopy(plan)
        delta["release_scope"]["api_source_sync"]["read_mode"] = "incremental"
        key, admission = await rebuild.assess_destination(runtime.connection, 89, delta, target, scope)
        assert key == first_key and admission["state"] == "initialized"
        with pytest.raises(ValueError):
            await rebuild.assess_destination(runtime.connection, 90, plan, target, {})
        delta["release_scope"]["api_source_sync"]["resource_ids"] = ["another-table"]
        with pytest.raises(ValueError):
            await rebuild.assess_destination(runtime.connection, 89, delta, target, {})
        next_plan = deepcopy(plan)
        next_plan["ontology"]["identity_rebuild_namespace"] = isolated_namespace
        next_plan["release_scope"] = {"scope_type": "full"}
        with pytest.raises(rebuild.IsolatedTargetRequired):
            await rebuild.assess_destination(runtime.connection, 89, next_plan, target, {})
        isolated = deepcopy(target)
        if kind == "m3":
            next_plan["ontology"]["publish_namespace"] = isolated_namespace
        else:
            field = "database" if kind == "mysql" else "schema"
            isolated["config"][field] = isolated_namespace
            if field in isolated.get("auth_config", {}):
                isolated["auth_config"][field] = isolated_namespace
            if kind == "mysql":
                with closing(connect_mysql(target)) as conn, conn.cursor() as cursor:
                    cursor.execute("CREATE DATABASE `" + isolated_namespace + "`")
        next_plan = _refresh_plan_checksum(next_plan)
        next_batch = add_batch(runtime, isolated)
        isolated_key, fresh = await rebuild.assess_destination(runtime.connection, 89, next_plan, isolated, {})
        assert fresh["state"] == "initializing"
        isolated_result = await release_pipeline.execute_publication_target(plan=next_plan, project_id=89,
            target=isolated, release_batch_id=next_batch, control_runtime=runtime)
        assert isolated_result["destination_scope"]["state"] == "initialized"
        with runtime.connection() as conn:
            assert conn.execute("""select id from release_artifacts where batch_id=? and
                artifact_type='identity_rebuild_completed' and artifact_key=?""", (next_batch, isolated_key)).fetchone()
            assert not conn.execute("""select id from release_artifacts where batch_id=?
                and artifact_type='identity_rebuild_completed'""", (batch,)).fetchone()
        if live_m3:
            await check_live_m3(first_namespace)
            await check_live_m3(isolated_namespace)
        elif kind == "m3":
            assert len(m3_ids[GENERATION]) == len(m3_ids[isolated_namespace]) == count * 2
        else:
            for existing in (target, isolated):
                with closing(connect(existing)) as conn, closing(conn.cursor()) as cur:
                    for name in ("business_task", "stage_task"):
                        if kind == "dm":
                            name = '"' + DMSink(existing)._physical_table_name(name) + '"'
                        if kind == "postgresql":
                            name = '"' + existing["config"]["schema"] + '".' + name
                        cur.execute("select count(*) from " + name)
                        assert cur.fetchone()[0] == count
    async def check_live_m3(namespace):
        from app.targets.m3.client import M3Transport
        transport = await M3Transport.connect(target)
        try:
            for name in ("business_task", "stage_task"):
                rows = (await transport.execute(f"select * from /{namespace}/{name} limit {count + 1}"))["message"]
                assert len(rows) == count, (name, len(rows))
                assert len({row["id"] for row in rows}) == count
        finally:
            await transport.close()

    async def run_and_clean():
        if not live_m3:
            return await exercise()
        from app.targets.m3.client import M3Transport
        transport = await M3Transport.connect(target)
        try:
            for namespace in (first_namespace, isolated_namespace):
                assert not await transport.fetch_class_fields(namespace)
            try:
                await exercise()
            finally:
                for namespace in (first_namespace, isolated_namespace):
                    for name in await transport.fetch_class_fields(namespace):
                        assert name in {"business_task", "stage_task"}
                        await transport.execute(f"delete from /{namespace}/{name} with version")
                        await transport.execute(f"drop class if exists /{namespace}/{name}")
                    await transport.execute(f"drop class if exists /{namespace}")
        finally:
            await transport.close()

    try:
        asyncio.run(run_and_clean())
    finally:
        runtime.drop_schema()
