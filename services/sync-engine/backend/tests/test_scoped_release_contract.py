"""Scope, physical projection and receipt regressions across release entry points."""
import asyncio
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from app import identity_rebuild as rebuild, main
from app.pipeline.orchestrator import resolve_pipeline_scope
from app.targets.sql.model import compile_sql_target_model
from postgres_test_support import DATABASE_URL
from test_destination_initialization import policy56, add_batch
from test_pipeline_orchestrator import _runtime


@pytest.mark.parametrize("dispatch", ["manual", "scheduled", "api"])
def test_scoped_quality_and_scans_keep_source_binding(dispatch):
    plan = policy56()
    a, b = plan["ontology"]["classes"]
    first = plan["sources"][0]
    second = {**first, "scan_id": "binding-183", "datasource_id": 8}
    plan["sources"].append(second)
    b["source_refs"][0]["datasource_id"] = 8
    b["identity_rule"]["datasource_id"] = 8
    plan["quality_policy"]["data_sync_skips"] = [
        {"class_name": b["class_name"], "level": "attribute", "code": "invalid_mapping", "field_name": "name"}]
    if dispatch == "api":
        requested = {}
    else:
        plan["release_scope"] = {"scope_type": "full", "trigger": dispatch}
        requested = {"selected_classes": [a["class_name"]]}
    run = resolve_pipeline_scope(plan, requested)
    assert run["enabled_classes"] == {a["class_name"]}
    assert second["scan_id"] in run["skipped_scan_ids"]
    assert first["scan_id"] not in run["skipped_scan_ids"]
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    from test_pipeline_orchestrator import _refresh_plan_checksum, RecordingSink, FakeSourceReader

    resolution = main.scoped_plan_quality(plan, requested)
    assert not resolution["execution_skips"]
    runtime = _runtime()
    sink = RecordingSink()
    try:
        receipt = asyncio.run(PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda scan: FakeSourceReader()).execute(
                plan=_refresh_plan_checksum(plan), run_id="scope-" + dispatch, release_batch_id=1,
                sink=sink, sync_scope=requested, issue_skip_scope=resolution["skip_scope"]))
        assert receipt["write_outcome"] == "completed"
        assert [row["scan_id"] for row in receipt["scan_reports"]] == [first["scan_id"]]
        assert [row["class_name"] for batch in sink.object_batches for row in batch] == [a["class_name"]] * 2
    finally:
        runtime.drop_schema()
        runtime.close()
    if dispatch == "api":
        preview = main.build_onn_data_scope(plan, [], {})
        assert preview["effective_selected_classes"] == [a["class_name"]]
        other = deepcopy(plan)
        other["release_scope"]["api_source_sync"]["resource_binding_ids"] = [183]
        assert rebuild._scope_signature(plan, {}) != rebuild._scope_signature(other, {})


def test_unselected_class_with_ambiguous_source_does_not_block_selected_class():
    plan = policy56()
    plan["release_scope"] = {"scope_type": "full"}
    a, b = plan["ontology"]["classes"]
    scan = plan["sources"][0]
    scan["storage"] = "postgresql_view_v2"
    plan["sources"].append({**scan, "datasource_id": 8, "scan_id": "other"})
    b["source_refs"] = []
    b["identity_rule"].pop("datasource_id", None)
    scope = {"selected_classes": [a["class_name"]]}
    assert resolve_pipeline_scope(plan, scope)["enabled_classes"] == {a["class_name"]}
    assert main.build_onn_data_scope(plan, scope["selected_classes"], {})["effective_selected_classes"] == scope["selected_classes"]
    with pytest.raises(ValueError, match=b["class_name"]):
        resolve_pipeline_scope(plan, {"selected_classes": [b["class_name"]]})


@pytest.mark.parametrize("kind", ["postgresql", "mysql", "dm", "m3"])
@pytest.mark.parametrize("generation", [True, False])
def test_required_value_needs_executable_rule(kind, generation):
    plan = policy56()
    if not generation:
        plan["ontology"].pop("identity_rebuild_namespace")
    a = plan["ontology"]["classes"][0]
    field = a["attributes"][0]
    field.update(required=True, mapping_status="mapped")
    scope = {"selected_classes": [a["class_name"]]}
    target = {"target_type": kind}
    rebuild.check_destination_mappings(plan, target, scope)
    rule = plan["mapping"]["rules"][0]
    for change in ("draft", "other_binding", "missing"):
        broken = deepcopy(plan)
        if change == "missing":
            broken["mapping"]["rules"] = []
        elif change == "draft":
            broken["mapping"]["rules"][0]["status"] = "draft"
        else:
            broken["mapping"]["rules"][0]["mapping_ir"]["source_refs"][0]["datasource_id"] = 999
        with pytest.raises(rebuild.RequiredMappingsMissing) as issue:
            rebuild.check_destination_mappings(broken, target, scope, {})
        assert issue.value.fields == [a["class_name"] + "." + field["field_name"]]
        rebuild.check_destination_mappings(broken, target, {**scope, "write_data": False})
    assert rule["mapping_ir"]["target_ref"]["field_name"] == field["field_name"]


def test_only_pg_claims_postgresql_managed_fields():
    plan = policy56()
    attr = {"field_name": "origin", "data_type": "text", "constraint_spec": {"physical": {"postgresql_write_role": "write_origin"}}}
    plan["ontology"]["classes"][0]["attributes"] += [attr, {**attr, "field_name": "origin2"}]
    with pytest.raises(ValueError, match="PostgreSQL"):
        rebuild.check_destination_mappings(plan, {"target_type": "postgresql"}, {})
    for kind in ("mysql", "dm"):
        assert not compile_sql_target_model(plan, target_type=kind).tables["business_task"].write_roles
    rebuild.check_destination_mappings(plan, {"target_type": "m3"}, {})


@pytest.mark.parametrize("kind", ["postgresql", "mysql", "dm", "m3"])
def test_frozen_field_writers_reach_only_capable_adapters(kind):
    from app.targets.base import PipelineRunContext
    from app.targets.m3.mql import M3MQLContract
    from app.targets.plugins.dm.sink import DMSink
    from app.targets.plugins.mysql.sink import MySQLSink
    from app.targets.field_writers import system_values

    plan = policy56()
    entity = plan["ontology"]["classes"][0]
    name = entity["class_name"]
    key = entity.get("entity_key") or name
    origin, rid, revision = "ingress", "technical_uuid", "revision"
    fields = {origin: {"operation": "write_origin"}, rid: {"operation": "stable_uuid"}}
    plan["mapping"]["system_field_writers"] = {"contract": "system-field-writers/v1", "classes": {key: fields}}
    entity["attributes"].extend({"field_name": field, "data_type": "varchar", "required": True} for field in fields)
    rebuild.validate_required_mappings(plan, [name], target_type=kind)
    record = {"class_name": name, "object_id": "event_1", "values": {}}
    expected = system_values({"stable_uuid": rid}, plan["project_id"], plan["release_scope"], record)[rid]
    if kind == "m3":
        statement = M3MQLContract(plan).object_statement(record)
        assert expected in statement and "api" in statement
    else:
        model = compile_sql_target_model(plan, target_type=kind)
        assert model.tables[name].write_roles == {"write_origin": origin, "stable_uuid": rid}
        if kind in {"dm", "mysql"}:
            sink = (DMSink if kind == "dm" else MySQLSink)({"id": 1, "config": {}})
            sink.model = model
            sink.context = PipelineRunContext("qa", plan["project_id"], None, "qa", "qa", plan)
            if kind == "dm":
                stmt, params = sink._object_merge_plan(record)
                assert expected in params and "api" in params and "coalesce" in stmt.lower()
            else:
                _, columns, values = sink._object_parts(record)
                assert values[rid] == expected and values[origin] == "api"
                assert "COALESCE" in sink._object_insert_statement(name, columns, 2)
    fields[revision] = {"operation": "sync_revision"}
    entity["attributes"].append({"field_name": revision, "data_type": "int", "required": True})
    if kind == "postgresql":
        rebuild.validate_required_mappings(plan, [name], target_type=kind)
    else:
        with pytest.raises(rebuild.UnsupportedFieldWriters, match=revision):
            rebuild.validate_required_mappings(plan, [name], target_type=kind)


@pytest.mark.parametrize("problem", [{"scan_reports": [{"unresolved_delete_outputs": ["object:a"]}]},
                                    {"sink": {"schema_operation_error_count": 1}},
                                    {"partial_commit": True}, {"target_failed_rows": 1}])
def test_partial_cannot_certify_either_baseline(problem):
    def no_insert():
        pytest.fail("an incomplete result must not create a completion artifact")
    result = {"write_outcome": "completed", **problem}
    rebuild.record_initialized_scope(no_insert, 1, {"full_input": True}, result)
    assert result["destination_scope"]["state"] == "partial"
    rebuild.record_full(no_insert, 1, "key", True, result)


def test_full_then_incremental_mode_uses_the_frozen_read_window():
    plan = policy56()
    plan["release_scope"] = {"scope_type": "full_incremental"}
    assert not rebuild._incremental_input(plan)
    assert rebuild._full_input(plan, {}, {}) and rebuild.complete_scope(plan, {})
    plan["sources"][0]["incremental_data_revision_ids"] = [7, 8]
    assert rebuild._incremental_input(plan)
    assert not rebuild._full_input(plan, {}, {}) and not rebuild.complete_scope(plan, {})


def relation_plan(cardinality):
    plan = policy56()
    plan["release_scope"] = {"scope_type": "full"}
    from test_sql_target_model import one_to_many_plan
    edge = deepcopy(one_to_many_plan()["ontology"]["relationships"][0])
    table = plan["sources"][0]["table_name"]
    edge.update(from_class="business_task", to_class="stage_task", cardinality=cardinality,
                relationship_rule={"materialization_driver": {"table": table}})
    plan["ontology"].update(relationships=[edge], sql_relation_projection_contract="relationship-rid/v2")
    return plan


@pytest.mark.parametrize("kind", ["postgresql", "mysql", "dm", "m3"])
@pytest.mark.parametrize("cardinality", ["many_to_many", "one_to_many"])
def test_required_relation_projection_uses_native_model(kind, cardinality):
    plan = relation_plan(cardinality)
    target = {"target_type": kind, "config": {"table_prefix": "QA_"}}
    tables, members = rebuild._required_projection(target, plan, {}, {})
    if kind == "m3":
        assert members == {"edge:places"}
        assert tables == {"business_task", "stage_task"}
    else:
        assert len(tables) == (3 if cardinality == "many_to_many" else 2)
        assert len(members) == (2 if cardinality == "many_to_many" else 1)
        assert all(col.split(".")[0] in tables for col in members)
        if kind == "dm":
            assert all(name.startswith("qa_") for name in tables)


def set_generation(plan, isolated):
    if not isolated:
        plan["ontology"].pop("identity_rebuild_namespace")
        plan["ontology"]["publish_namespace"] = "qa_projection"
    return plan


@pytest.mark.parametrize("isolated", [True, False])
def test_missing_link_rejects_delta_until_full_scope_has_new_receipt(isolated):
    plan = set_generation(relation_plan("many_to_many"), isolated)
    runtime = _runtime()
    schema = "qa_relation_" + uuid4().hex[:12]
    params = conninfo_to_dict(DATABASE_URL)
    target = {"id": 203, "target_type": "postgresql", "config": {"schema": schema,
              "database": params["dbname"], "host": params["host"], "port": params.get("port", 5432)},
              "auth_config": {"username": params["user"], "password": params.get("password", "")}}
    def inspect(p, batch=None, scope=None):
        return asyncio.run(rebuild.assess_destination(runtime.connection, 89, p, target, scope or {}, reserve_batch=batch))
    def ddl(cur, statement, *names):
        cur.execute(sql.SQL(statement).format(*(sql.Identifier(name) for name in names)))
    with psycopg.connect(DATABASE_URL, autocommit=True) as db:
        ddl(db, "CREATE SCHEMA {}", schema)
        try:
            tables, members = rebuild._required_projection(target, plan, {}, {})
            link = next(table for table in tables if table.endswith("_link"))
            left, right = sorted(col.split(".")[1] for col in members)
            batch = add_batch(runtime, target)
            delta = {**plan, "release_scope": {"scope_type": "incremental"}}
            if isolated:
                key, state = inspect(plan, batch)
                assert key
            for name in tables - {link}:
                ddl(db, "CREATE TABLE {}.{} (object_id text)", schema, name)
            def create_link():
                ddl(db, "CREATE TABLE {}.{} ({} text, {} text)", schema, link, left, right)
            create_link()
            if not isolated:
                # Existing ordinary installations have target source checkpoints but no rebuild receipt.
                assert inspect(delta)[0] is None
                key, state = inspect(plan, batch)
                assert key is None
            rebuild.record_initialized_scope(runtime.connection, batch, state, {"write_outcome": "completed"})
            assert inspect(delta)[1]["state"] == "initialized"
            ddl(db, "ALTER TABLE {}.{} DROP COLUMN {}", schema, link, left)
            with pytest.raises(rebuild.FullScopeRequired, match=left):
                inspect(delta)
            from app.release_pipeline import publication_target_run_id
            interrupted = add_batch(runtime, target)
            run_id = publication_target_run_id(interrupted, target)
            with runtime.connection() as conn:
                conn.execute("insert into pipeline_runs(run_id,project_id,release_batch_id,plan_id,plan_checksum) "
                             "values (?,89,?,'qa','qa')", (run_id, interrupted))
                conn.execute("insert into pipeline_sink_checkpoints(run_id,target_key,record_kind,processed_rows) "
                             "values (?,'qa','objects',1)", (run_id,))
            ddl(db, "DROP TABLE {}.{}", schema, link)
            with pytest.raises(rebuild.FullScopeRequired, match=link):
                inspect(delta)
            unaffected = {"selected_classes": ["business_task"], "include_related_classes": False}
            assert inspect(delta, scope=unaffected)[1]["state"] == "initialized"
            repair = add_batch(runtime, target)
            _, partial = inspect(plan, repair)
            # Structure jobs need no release batch. Retrying an older write stays unsafe even after DDL succeeds.
            inspect(plan, 0, {"write_data": False})
            create_link()
            with pytest.raises(rebuild.FullScopeRequired, match="本批次"):
                inspect(plan, interrupted)
            rebuild.record_initialized_scope(runtime.connection, repair, partial,
                                             {"write_outcome": "completed", "sink": {"schema_operation_error_count": 1}})
            with pytest.raises(rebuild.FullScopeRequired):
                inspect(delta)
            assert inspect(delta, scope=unaffected)[1]["state"] == "initialized"
            with runtime.connection() as conn:
                conn.execute("delete from release_batches where id=?", (repair,))
            with pytest.raises(rebuild.FullScopeRequired):
                inspect(delta)
            corrected = add_batch(runtime, target)
            _, new_scope = inspect(plan, corrected)
            rebuild.record_initialized_scope(runtime.connection, corrected, new_scope, {"write_outcome": "completed"})
            assert inspect(delta)[1]["state"] == "initialized"
        finally:
            ddl(db, "DROP SCHEMA {} CASCADE", schema)
            runtime.drop_schema()
            runtime.close()


@pytest.mark.parametrize("isolated", [True, False])
def test_catalog_loss_in_local_target(monkeypatch, isolated):
    import json
    import os
    from contextlib import closing
    from app.targets.plugins.dm.driver import connect_dm
    from app.targets.plugins.mysql.driver import connect_mysql

    raw = os.getenv("TEST_DESTINATION_56")
    if not raw:
        pytest.skip("requires an empty dedicated MySQL, DM or M3 HTTP test target")
    target = json.loads(raw)
    kind = target["target_type"]
    if kind not in {"mysql", "dm", "m3"} or os.getenv("TEST_DESTINATION_M3_LIVE"):
        pytest.skip("local catalog replay")
    assert "dest56_" in str(target["config"])
    plan = set_generation(relation_plan("many_to_many"), isolated)
    tables, members = rebuild._required_projection(target, plan, {}, {})
    remote_classes, edge_names = {}, []
    db = None
    created = set()
    if kind == "m3":
        import httpx
        from app.targets.m3.client import M3Transport
        original_connect = M3Transport.connect
        def respond(req):
            return httpx.Response(200, json={"status": "ok", "message": [
                {"name": "/" + rebuild.publication_namespace(plan) + "/" + name,
                 "fields": [], "relation": edge_names if name == "business_task" else []}
                for name in remote_classes]})
        async def connect(frozen):
            return await original_connect(frozen, transport=httpx.MockTransport(respond))
        monkeypatch.setattr(M3Transport, "connect", staticmethod(connect))
    else:
        db = (connect_dm if kind == "dm" else connect_mysql)(target)
    runtime = _runtime()
    def ddl(statement):
        with closing(db.cursor()) as cursor:
            cursor.execute(statement)
        db.commit()
    def quote(name):
        delimiter = '"' if kind == "dm" else "`"
        return delimiter + name.replace(delimiter, delimiter * 2) + delimiter
    try:
        batch = add_batch(runtime, target)
        _, scope = asyncio.run(rebuild.assess_destination(runtime.connection, 89, plan, target, {}, reserve_batch=batch))
        if kind == "m3":
            remote_classes.update(dict.fromkeys(tables))
            edge_names.append("places")
        else:
            for name in tables:
                fields = [quote(member.split(".")[1]) + " varchar(48)" for member in members
                          if member.startswith(name + ".")]
                ddl("create table " + quote(name) + " (" + ", ".join(fields or ["object_id varchar(48)"]) + ")")
                created.add(name)
        rebuild.record_initialized_scope(runtime.connection, batch, scope, {"write_outcome": "completed"})
        delta = {**plan, "release_scope": {"scope_type": "incremental"}}
        assert asyncio.run(rebuild.assess_destination(runtime.connection, 89, delta, target, {}))[1]["state"] == "initialized"
        if kind == "m3":
            edge_names.clear()
            lost = "edge:places"
        else:
            lost = next(name for name in tables if name.endswith("_link"))
            ddl("drop table " + quote(lost))
            created.remove(lost)
        with pytest.raises(rebuild.FullScopeRequired, match=lost):
            asyncio.run(rebuild.assess_destination(runtime.connection, 89, delta, target, {}))
    finally:
        if db:
            for name in created:
                ddl("drop table " + quote(name))
            db.close()
        runtime.drop_schema()
        runtime.close()


@pytest.mark.parametrize("singular", [False, True])
def test_legacy_receipt_requires_matching_frozen_api_binding(monkeypatch, singular):
    import json
    plan = policy56()
    target = {"target_type": "postgresql", "id": 203, "config": {"database": "qa", "schema": "public"}}
    classes = [item["class_name"] for item in plan["ontology"]["classes"]]
    scope = {"selected_classes": classes}
    existing = set()
    monkeypatch.setattr(rebuild, "inspect_sql_tables", lambda *_: (set(classes), existing, existing, set()))
    runtime = _runtime()
    try:
        batch = add_batch(runtime, target)
        key, initial = asyncio.run(rebuild.assess_destination(runtime.connection, 89, plan, target, scope, reserve_batch=batch))
        existing.update(classes)
        initial.pop("resource_scope")
        initial.pop("resource_binding_ids")
        initial["scope_key"] = key + ":" + rebuild._scope_signature(plan, scope, qualify_bindings=False)
        rebuild.record_initialized_scope(runtime.connection, batch, initial, {"write_outcome": "completed"})
        delta = deepcopy(plan)
        delta["release_scope"]["api_source_sync"]["read_mode"] = "incremental"
        with pytest.raises(rebuild.FullScopeRequired):
            asyncio.run(rebuild.assess_destination(runtime.connection, 89, delta, target, scope))
        if singular:
            plan["release_scope"]["api_source_sync"].update(resource_binding_ids=None, resource_binding_id=182)
        with runtime.connection() as conn:
            conn.execute("""insert into release_artifacts
                (batch_id,artifact_type,artifact_key,artifact_version,content,artifact_metadata,created_at)
                values (?,'publication_plan_snapshot','plan','v1',?,'{}',now())""", (batch, json.dumps(plan)))
        assert asyncio.run(rebuild.assess_destination(runtime.connection, 89, delta, target, scope))[1]["state"] == "initialized"
        delta["release_scope"]["api_source_sync"]["resource_binding_ids"] = [183]
        with pytest.raises(rebuild.FullScopeRequired):
            asyncio.run(rebuild.assess_destination(runtime.connection, 89, delta, target, scope))
    finally:
        runtime.drop_schema()
        runtime.close()
