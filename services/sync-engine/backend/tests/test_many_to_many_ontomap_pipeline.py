"""桥表三行经过真实 PG 来源、关系 reader、MappingIR、PG sink 产出三条边。"""
from pathlib import Path
import sys
from copy import deepcopy
from dataclasses import asdict
import os
from uuid import uuid4

import pytest

from app.pipeline.mapping_ir import MappingIRExecutor
from app.sources.api_relation_context import ApiRelationContextReader
from app.targets.base import PipelineRunContext
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.smartqa.client import verify_jsonrule_readback
from app.targets.smartqa.jsonrule import build_jsonrule_from_snapshot
from app.targets.sql.model import compile_sql_target_model
from app.targets.sql.relational_jsonrule import build_relational_jsonrule


def junction_plan():
    sources = [{"scan_id": alias, "scan_alias": alias, "datasource_id": index,
                "table_name": table, "storage": "postgresql_view_v2", "data_revision_id": 1,
                "read_context": {"read_mode": "full", "upper_bound": "2026-11-18T00:00:00Z"}}
               for index, alias, table in [(1, "association_row", "enrollment"),
                                            (2, "source_row", "student"),
                                            (3, "target_row", "course")]]
    identities = {"from": "{namespace}_student:{source_row.code}",
                  "to": "{namespace}_course:{target_row.code}"}
    hops = [{"operator": "field_eq", "left_table": "association_row", "left_field": fk,
             "right_table": alias, "right_field": "id"}
            for fk, alias in [("student_id", "source_row"), ("course_id", "target_row")]]
    return {"project_id": 42, "sources": sources,
            "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
            "ontology": {"publish_namespace": "campus", "identity_value_contract": "typed-numeric/v2",
                         "sql_relation_projection_contract": "relationship-rid/v2",
                         "classes": [{"entity_key": name, "class_name": name, "attributes": [],
                                      "identity_rule": {"datasource_id": source["datasource_id"],
                                                        "primary_source_table": alias, "source_ref": source,
                                                        "id_expression": expression}}
                                     for name, alias, source, expression in [
                                         ("student", "source_row", sources[1], identities["from"]),
                                         ("course", "target_row", sources[2], identities["to"])]],
                         "relationships": [{"relationship_key": "student_takes_course", "edge_name": "takes",
                                            "from_class": "student", "to_class": "course",
                                            "cardinality": "many_to_many", "description": "学生选修课程",
                                            "materialization_mode": "source_backed", "materialization_status": "validated",
                                            "evidence_refs": [{"evidence_type": "relationship_source_validation",
                                                               "contract": "relationship_source_validation/v2", "status": "validated",
                                                               "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
                                            "relationship_rule": {"materialization_driver": {**sources[0], "table": "association_row", "side": "association"}},
                                            "relation_fetch_spec": {"contract": "relation_fetch_spec/v1", "driver": {**sources[0], "table": "association_row"},
                                                                    "table_sources": dict(zip(("association_row", "source_row", "target_row"), sources)),
                                                                    "hops": hops, "endpoint_ids": identities}}]}}


@pytest.mark.parametrize("builder", [lambda ontology: build_jsonrule_from_snapshot(ontology, "campus"), build_relational_jsonrule])
def test_bridge_semantics_survive_ontomap_and_readback_without_bridge_class(builder):
    ontology = junction_plan()["ontology"]
    jsonrule, summary = builder(ontology)
    assert summary["class_count"] == 2
    assert summary["relationship_cardinalities"] == {"student_takes_course": "many_to_many"}
    assert not any("enrollment" in name or "link" in name for name in jsonrule["classList"])
    definition = next(iter(jsonrule["relationshipDefs"].values()))
    assert "cardinality" not in definition
    assert verify_jsonrule_readback(jsonrule, deepcopy(jsonrule))["matched"]
    wrong = deepcopy(jsonrule)
    next(iter(wrong["relationshipDefs"].values()))["desc"] = "错误关系"
    assert not verify_jsonrule_readback(jsonrule, wrong)["matched"]


@pytest.mark.parametrize("realization", ["materialize", "deferred", "semantic_only"])
@pytest.mark.parametrize("builder", [lambda ontology: build_jsonrule_from_snapshot(ontology, "campus"), build_relational_jsonrule])
def test_source_free_three_intents_retain_many_to_many_structure(realization, builder):
    plan = junction_plan()
    plan["sources"] = []
    for cls in plan["ontology"]["classes"]:
        cls.pop("identity_rule")
    rel = plan["ontology"]["relationships"][0]
    rel["relationship_definition"] = {"version": "object-relationship/v1", "realization": realization, "match": {}}
    rel["relationship_rule"] = {}
    rel.pop("relation_fetch_spec")
    rel["evidence_refs"] = []
    rel["materialization_status"] = "pending"
    jsonrule, summary = builder(plan["ontology"])
    assert summary["class_count"] == 2
    if builder is build_relational_jsonrule and realization != "materialize":
        # 非物化意图只输出无语义字段的 ontomap 边；不生成物理列或联接视图。
        assert summary["relationship_count"] == 0
        assert summary["semantic_relationship_count"] == 1
        assert summary["query_relationship_count"] == 1
        assert len(jsonrule["classDefs"]) == 2
        assert summary["relationship_cardinalities"] == {}
        assert jsonrule["relationshipDefs"]["student_takes_course"].keys() >= {"fromClass", "toClass", "desc"}
        assert not {"fromField", "toField"} & jsonrule["relationshipDefs"]["student_takes_course"].keys()
    else:
        assert summary["relationship_count"] == 1
        assert len(jsonrule["classDefs"]) == (3 if builder is build_relational_jsonrule else 2)
        assert summary["relationship_cardinalities"] == {"student_takes_course": "many_to_many"}
    # 结构可输出不等于数据可执行；缺少验证证据的 materialize 关系不得进入执行器。
    executor = MappingIRExecutor(plan)
    assert executor.relation_context_specs_for_scan("association_row") == ()


@pytest.mark.parametrize("family", ["postgresql", "mysql", "dm"])
def test_query_view_ddl_dialects_and_self_link_names(family):
    from app.targets.plugins.mysql.sink import MySQLSink
    from app.targets.plugins.dm.sink import DMSink
    from app.targets.sql.model import relation_query_view_name
    plan = junction_plan()
    first = plan["ontology"]["relationships"][0]
    first["to_class"] = "student"
    second = deepcopy(first)
    second["relationship_key"] = "student_knows_student"
    plan["ontology"]["relationships"].append(second)
    model = compile_sql_target_model(plan)
    sink = {"postgresql": PostgreSQLSink, "mysql": MySQLSink, "dm": DMSink}[family]({"id": 1, "config": {"schema": "owned"}}, connection_factory=lambda _: None)
    statements = [sink._relation_query_view_statement(relation) for relation in model.relations.values()]
    assert len(set(statements)) == 2
    for relation, statement in zip(model.relations.values(), statements):
        assert relation_query_view_name(relation.relationship_key) in statement
        assert "from_object_id" in statement and "to_object_id" in statement
        assert "CREATE OR REPLACE VIEW" in statement
        assert relation.from_column != relation.to_column
    assert ("CONCAT(" in statements[0]) == (family == "mysql")
    assert ("TO_CHAR(" in statements[0]) == (family == "dm")


def apply_platform_junction_compiler(plan):
    """使用平台纯编译器实际产物，避免手写规则掩盖角色接线缺口。"""
    backend_path = str(Path(__file__).resolve().parents[3] / "backend")
    # 两个后端均叫 app；独立进程调用真实平台编译器，避免误导入同步端 app。
    import json
    import subprocess
    definition = {"version": "object-relationship/v1", "realization": "materialize", "match": {}}
    script = '''
import json
from services.object_relationship_definition import compile_relationship_definition
entities = [{"entity_key": name, "attributes": [{"attribute_key": "id", "data_type": "string"}]} for name in ("student", "course")]
mappings = [{"source": {"datasource_id": 1, "table_name": name, "field_name": "id", "data_type": "string"}, "target": {"entity_key": name, "attribute_key": "id"}, "mapping_type": "direct"} for name in ("student", "course")]
result = compile_relationship_definition({"version": "object-relationship/v1", "realization": "materialize", "match": {}}, source_entity=entities[0], target_entity=entities[1], mapping_definitions=mappings, identity_rules={name: {"datasource_id": 1, "table_name": name, "id_expression": "hash_v1({" + name + ".id})"} for name in ("student", "course")}, relationship_mapping={"version": "object-relationship-mapping/v1", "kind": "junction", "datasource_id": 1, "table_name": "enrollment", "source_conditions": [{"relationship_field": "student_id", "object_attribute": "id"}], "target_conditions": [{"relationship_field": "course_id", "object_attribute": "id"}]})
print("COMPILER_RESULT=" + json.dumps(result))
'''
    process = subprocess.run([sys.executable, "-c", script], cwd=backend_path, capture_output=True, text=True, check=True)
    result = json.loads(next(line.removeprefix("COMPILER_RESULT=") for line in process.stdout.splitlines() if line.startswith("COMPILER_RESULT=")))
    assert result["status"] == "ready"
    rule = result["relationship_rule"]
    rule["object_binding_digest"] = result["binding_digest"]
    relation = plan["ontology"]["relationships"][0]
    relation.update(relationship_definition=definition, relationship_rule=rule,
                    relationship_compilation={"status": "ready", "dependencies": [], "binding_digest": result["binding_digest"]})
    spec = relation["relation_fetch_spec"]
    spec.update(driver=rule["materialization_driver"], table_sources=rule["table_sources"],
                endpoint_ids={"from": rule["from_id_expression"], "to": rule["to_id_expression"]},
                object_binding_digest=result["binding_digest"])
    for source in plan["sources"]:
        source["datasource_id"] = 1
    for cls, alias in zip(plan["ontology"]["classes"], ("source_row", "target_row")):
        cls["identity_rule"]["datasource_id"] = 1
        cls["identity_rule"]["source_ref"]["datasource_id"] = 1
        cls["identity_rule"]["id_expression"] = f"hash_v1({{{alias}.id}})"
    return plan


@pytest.mark.asyncio
@pytest.mark.parametrize("platform_compiled", [False, True])
async def test_real_pg_junction_three_rows_produce_exactly_three_links(platform_compiled):
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row

    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("需要显式隔离 PostgreSQL 测试库")
    schema = "junction_" + uuid4().hex[:12]
    plan = junction_plan()
    if platform_compiled:
        plan = apply_platform_junction_compiler(plan)
    with psycopg.connect(url) as conn:
        assert conn.execute("select current_database()").fetchone()[0].endswith("_test")
        conn.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.source_student(id text primary key, code text)").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.source_course(id text primary key, code text)").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.source_enrollment(student_id text, course_id text)").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("insert into {}.source_student values ('s1','S001'),('s2','S002')").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("insert into {}.source_course values ('c1','C001'),('c2','C002')").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("insert into {}.source_enrollment values ('s1','c1'),('s1','c2'),('s2','c2')").format(sql.Identifier(schema)))

    class Rows:
        def iter_rows(self, **kwargs):
            with psycopg.connect(url, row_factory=dict_row) as conn:
                rows = conn.execute(sql.SQL("select * from {}.{}").format(
                    sql.Identifier(schema), sql.Identifier("source_" + kwargs["table_name"]))).fetchall()
            for index, row in enumerate(rows):
                yield {"row_index": index, "data": row}

    class Registry:
        def create(self, source):
            assert source in plan["sources"]
            return Rows()

    sink = PostgreSQLSink({"id": 1, "config": {"schema": schema, "sync_execution_policy": {"ddl_mode": "auto"}}},
                          connection_factory=lambda _: psycopg.connect(url))
    try:
        executor = MappingIRExecutor(plan)
        source = plan["sources"][0]
        reader = ApiRelationContextReader(Rows(), scan=source, sources=plan["sources"], project_id=42, registry=Registry())
        specs = list(executor.relation_context_specs_for_scan("association_row"))
        assert len(specs) == 1 and len(specs[0]["joins"]) == 2
        objects, edges = [], []
        for alias, source in zip(("source_row", "target_row"), plan["sources"][1:]):
            for row in Rows().iter_rows(table_name=source["table_name"]):
                output = executor.transform_row(scan_id=alias, row_index=row["row_index"], row=row["data"])
                assert not output.failures
                objects.extend(output.objects)
        for row in Rows().iter_rows(table_name="enrollment"):
            index, data = row["row_index"], row["data"]
            contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[index], relation_specs=specs, driver_rows={index: data})
            output = executor.transform_row(scan_id="association_row", row_index=index, row=data, relation_contexts=contexts[index])
            assert not output.failures and not output.objects
            edges.extend(output.relations)
        if platform_compiled:
            student_ids = [obj.object_id for obj in objects if obj.class_name == "student"]
            course_ids = [obj.object_id for obj in objects if obj.class_name == "course"]
            assert {(edge.from_id, edge.to_id) for edge in edges} == {
                (student_ids[0], course_ids[0]), (student_ids[0], course_ids[1]), (student_ids[1], course_ids[1])}
        else:
            assert {(edge.from_id, edge.to_id) for edge in edges} == {
                ("campus_student:S001", "campus_course:C001"),
                ("campus_student:S001", "campus_course:C002"),
                ("campus_student:S002", "campus_course:C002")}
        assert len(edges) == 3 and len(objects) == 4
        await sink.open(PipelineRunContext("junction", 42, None, "plan", "checksum", plan))
        await sink.write_objects([asdict(obj) for obj in objects])
        await sink.write_relations([asdict(edge) for edge in edges])
        projection = compile_sql_target_model(plan).relations["student_takes_course"]
        with psycopg.connect(url) as conn:
            actual = conn.execute(sql.SQL("select {}, {} from {}.{}").format(
                sql.Identifier(projection.from_column), sql.Identifier(projection.to_column),
                sql.Identifier(schema), sql.Identifier(projection.table))).fetchall()
            assert set(actual) == {(edge.from_id, edge.to_id) for edge in edges}
            assert len(actual) == 3
        for builder in (lambda ontology: build_jsonrule_from_snapshot(ontology, "campus"), build_relational_jsonrule):
            jsonrule, summary = builder(plan["ontology"])
            assert summary["class_count"] == 2 and summary["relationship_count"] == 1
            assert projection.table not in jsonrule["classList"]
            if builder is build_relational_jsonrule:
                from app.targets.sql.model import relation_query_view_name
                view = relation_query_view_name("student_takes_course")
                assert view in jsonrule["classList"] and summary["query_table_count"] == 3
                first = jsonrule["relationshipDefs"]["student_takes_course__from"]
                second = jsonrule["relationshipDefs"]["student_takes_course__to"]
                with psycopg.connect(url) as conn:
                    joined = conn.execute(sql.SQL("SELECT s.object_id,c.object_id FROM {}.student s JOIN {}.{} q ON s.{}=q.{} JOIN {}.course c ON q.{}=c.{}").format(
                        sql.Identifier(schema), sql.Identifier(schema), sql.Identifier(view),
                        sql.Identifier(first["fromField"]), sql.Identifier(first["toField"]), sql.Identifier(schema),
                        sql.Identifier(second["fromField"]), sql.Identifier(second["toField"]))).fetchall()
                    assert set(joined) == set(actual) and len(joined) == 3
                    ids = conn.execute(sql.SQL("select object_id from {}.{}").format(sql.Identifier(schema), sql.Identifier(view))).fetchall()
                    assert len(set(ids)) == 3
                remote = deepcopy(jsonrule)
                remote["relationshipDefs"]["student_takes_course__from"].pop("fromField")
                assert not verify_jsonrule_readback(jsonrule, remote)["matched"]
        # 关系改名可复用旧 link 物理表，但旧 query view 必须按原 key 清理。
        renamed = deepcopy(plan)
        renamed["ontology"]["relationships"][0]["relationship_key"] = "student_chooses_course"
        await sink.abort(RuntimeError("完成首轮，验证改名生命周期"))
        renamed_sink = PostgreSQLSink({"id": 1, "config": {"schema": schema, "sync_execution_policy": {"ddl_mode": "auto"}}}, connection_factory=lambda _: psycopg.connect(url))
        try:
            await renamed_sink.open(PipelineRunContext("junction-rename", 42, None, "plan2", "checksum2", renamed))
            from app.targets.sql.model import relation_query_view_name
            with psycopg.connect(url) as conn:
                views = {item[0] for item in conn.execute("select table_name from information_schema.views where table_schema=%s", (schema,)).fetchall()}
                assert relation_query_view_name("student_takes_course") not in views
                assert relation_query_view_name("student_chooses_course") in views
        finally:
            await renamed_sink.abort(RuntimeError("改名验证结束"))
        removed = deepcopy(plan)
        removed["ontology"]["relationships"] = []
        removed_sink = PostgreSQLSink({"id": 1, "config": {"schema": schema, "sync_execution_policy": {"ddl_mode": "auto"}}}, connection_factory=lambda _: psycopg.connect(url))
        try:
            await removed_sink.open(PipelineRunContext("junction-remove", 42, None, "plan3", "checksum3", removed))
            with psycopg.connect(url) as conn:
                assert conn.execute("select count(*) from information_schema.views where table_schema=%s", (schema,)).fetchone()[0] == 0
        finally:
            await removed_sink.abort(RuntimeError("删除验证结束"))
    finally:
        await sink.abort(RuntimeError("隔离关联表测试结束"))
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))
