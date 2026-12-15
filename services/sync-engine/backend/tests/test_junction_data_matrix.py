"""Real PostgreSQL junction data matrix using certified plan fixtures."""
from dataclasses import asdict
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from app.pipeline.mapping_ir import MappingIRExecutor
from app.sources.api_relation_context import ApiRelationContextReader
from app.targets.base import PipelineRunContext
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.model import compile_sql_target_model
from tests.test_many_to_many_ontomap_pipeline import apply_platform_junction_compiler, junction_plan


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["nn", "duplicate", "empty", "null", "orphan", "unicode_zero"])
async def test_certified_junction_row_data_matrix(case):
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATA_SYNC_DATABASE_URL requires isolated PostgreSQL")
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row

    schema = "jmatrix_" + uuid4().hex[:12]
    plan = apply_platform_junction_compiler(junction_plan())
    rows_by_case = {
        "nn": ([('s1','S001'),('s2','S002')],[('c1','C001'),('c2','C002')],[('s1','c1'),('s1','c2'),('s2','c2')]),
        "duplicate": ([('s1','S001')],[('c1','C001')],[('s1','c1'),('s1','c1')]),
        "empty": ([('s1','S001')],[('c1','C001')],[]),
        "null": ([('s1','S001')],[('c1','C001')],[(None,'c1')]),
        "orphan": ([('s1','S001')],[('c1','C001')],[('missing','c1')]),
        "unicode_zero": ([('s1','0007')],[('c1','课程甲')],[('s1','c1')]),
    }
    students, courses, bridges = rows_by_case[case]
    sink = PostgreSQLSink({"id":1,"config":{"schema":schema,"sync_execution_policy":{"ddl_mode":"auto"}}},
                          connection_factory=lambda _: psycopg.connect(url))
    try:
        with psycopg.connect(url) as conn:
            assert conn.execute("select current_database()").fetchone()[0].endswith("_test")
            conn.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
            for table, ddl, rows in (("student","id text primary key, code text",students),
                ("course","id text primary key, code text",courses),("enrollment","student_id text, course_id text",bridges)):
                conn.execute(sql.SQL("create table {}.{} ({})").format(sql.Identifier(schema),sql.Identifier("source_"+table),sql.SQL(ddl)))
                if rows:
                    ph=sql.SQL(",").join([sql.Placeholder()]*len(rows[0]))
                    conn.cursor().executemany(sql.SQL("insert into {}.{} values ({})").format(sql.Identifier(schema),sql.Identifier("source_"+table),ph),rows)
        class Rows:
            def iter_rows(self, **kwargs):
                with psycopg.connect(url,row_factory=dict_row) as conn:
                    data=conn.execute(sql.SQL("select * from {}.{}").format(sql.Identifier(schema),sql.Identifier("source_"+kwargs["table_name"]))).fetchall()
                yield from ({"row_index":i,"data":r} for i,r in enumerate(data))
        class Registry:
            def create(self, source):
                assert source in plan["sources"]
                return Rows()
        executor=MappingIRExecutor(plan)
        reader=ApiRelationContextReader(Rows(),scan=plan["sources"][0],sources=plan["sources"],project_id=42,registry=Registry())
        specs=list(executor.relation_context_specs_for_scan("association_row"))
        assert len(specs)==1 and len(specs[0]["joins"])==2
        objects=[]; edges=[]
        for alias,table in (("source_row","student"),("target_row","course")):
            for row in Rows().iter_rows(table_name=table):
                out=executor.transform_row(scan_id=alias,row_index=row["row_index"],row=row["data"])
                assert not out.failures
                objects.extend(out.objects)
        for row in Rows().iter_rows(table_name="enrollment"):
            ctx=reader.resolve_relation_contexts(project_id=42,row_indices=[row["row_index"]],relation_specs=specs,driver_rows={row["row_index"]:row["data"]})
            out=executor.transform_row(scan_id="association_row",row_index=row["row_index"],row=row["data"],relation_contexts=ctx[row["row_index"]])
            assert not out.failures
            edges.extend(out.relations)
        expected_count={"nn":3,"duplicate":2,"empty":0,"null":0,"orphan":0,"unicode_zero":1}[case]
        assert len(objects)==len(students)+len(courses) and len(edges)==expected_count
        if case in {"nn","duplicate"}:
            sid={row[0]:obj.object_id for row,obj in zip(students,[o for o in objects if o.class_name=="student"])}
            cid={row[0]:obj.object_id for row,obj in zip(courses,[o for o in objects if o.class_name=="course"])}
            assert {(e.from_id,e.to_id) for e in edges}=={(sid[a],cid[b]) for a,b in bridges}
        if case=="unicode_zero":
            assert (edges[0].from_id,edges[0].to_id)==(objects[0].object_id,objects[1].object_id)
        await sink.open(PipelineRunContext("matrix",42,None,case,case,plan))
        await sink.write_objects([asdict(o) for o in objects]); await sink.write_relations([asdict(e) for e in edges])
        projection=compile_sql_target_model(plan).relations["student_takes_course"]
        with psycopg.connect(url) as conn:
            actual=conn.execute(sql.SQL("select {},{} from {}.{}").format(sql.Identifier(projection.from_column),sql.Identifier(projection.to_column),sql.Identifier(schema),sql.Identifier(projection.table))).fetchall()
            assert set(actual)=={(e.from_id,e.to_id) for e in edges}
            assert len(actual)==len(set((e.from_id,e.to_id) for e in edges))
    finally:
        await sink.abort(RuntimeError("matrix complete"))
        with psycopg.connect(url) as conn: conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))


@pytest.mark.asyncio
async def test_certified_self_relation_reader_ir_and_postgresql_sink():
    url=os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url: pytest.skip("TEST_DATA_SYNC_DATABASE_URL requires isolated PostgreSQL")
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row
    schema="jself_"+uuid4().hex[:12]
    base=junction_plan()
    backend=str(Path(__file__).resolve().parents[3]/"backend")
    script='''
import json
from services.object_relationship_definition import compile_relationship_definition
entity={"entity_key":"student","attributes":[{"attribute_key":"id","data_type":"string"}]}
mapping={"source":{"datasource_id":1,"table_name":"student","field_name":"id","data_type":"string"},"target":{"entity_key":"student","attribute_key":"id"},"mapping_type":"direct"}
identity={"student":{"datasource_id":1,"table_name":"student","id_expression":"hash_v1({student.id})"}}
binding={"version":"object-relationship-mapping/v1","kind":"junction","datasource_id":1,"table_name":"enrollment","source_conditions":[{"relationship_field":"student_id","object_attribute":"id"}],"target_conditions":[{"relationship_field":"course_id","object_attribute":"id"}]}
r=compile_relationship_definition({"version":"object-relationship/v1","realization":"materialize","match":{}},source_entity=entity,target_entity=entity,mapping_definitions=[mapping],identity_rules=identity,relationship_mapping=binding)
print("RESULT="+json.dumps(r))
'''
    proc=subprocess.run([sys.executable,"-c",script],cwd=backend,capture_output=True,text=True,check=True)
    compiled=json.loads(next(x[7:] for x in proc.stdout.splitlines() if x.startswith("RESULT=")))
    assert compiled["status"]=="ready",compiled
    rule=compiled["relationship_rule"]; rule["object_binding_digest"]=compiled["binding_digest"]
    plan=base
    sources=[dict(s,datasource_id=1) for s in plan["sources"]]; plan["sources"]=sources
    relation=plan["ontology"]["relationships"][0]
    relation.update(relationship_key="student_links_student",from_class="student",to_class="student",relationship_definition=compiled["definition"],relationship_rule=rule,
      relationship_compilation={"status":"ready","dependencies":[],"binding_digest":compiled["binding_digest"]},
      relation_fetch_spec={"contract":"relation_fetch_spec/v1","driver":rule["materialization_driver"],"table_sources":rule["table_sources"],
       "hops":[{"operator":"field_eq","left_table":"association_row","left_field":"student_id","right_table":"source_row","right_field":"id"},{"operator":"field_eq","left_table":"association_row","left_field":"course_id","right_table":"target_row","right_field":"id"}],
       "endpoint_ids":{"from":rule["from_id_expression"],"to":rule["to_id_expression"]},"object_binding_digest":compiled["binding_digest"]})
    plan["ontology"]["classes"]=[{"entity_key":"student","class_name":"student","attributes":[],"identity_rule":{"datasource_id":1,"primary_source_table":"source_row","source_ref":sources[1],"id_expression":"hash_v1({source_row.id})"}}]
    sink=PostgreSQLSink({"id":1,"config":{"schema":schema,"sync_execution_policy":{"ddl_mode":"auto"}}},connection_factory=lambda _:psycopg.connect(url))
    try:
      with psycopg.connect(url) as conn:
        assert conn.execute("select current_database()").fetchone()[0].endswith("_test")
        conn.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.source_student(id text,code text)").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.source_course(id text)").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.source_enrollment(student_id text,course_id text)").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("insert into {}.source_student values ('n1','one'),('n2','two')").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("insert into {}.source_course values ('n2')").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("insert into {}.source_enrollment values ('n1','n2')").format(sql.Identifier(schema)))
      class Rows:
        def iter_rows(self,**kwargs):
          with psycopg.connect(url,row_factory=dict_row) as conn: data=conn.execute(sql.SQL("select * from {}.{}").format(sql.Identifier(schema),sql.Identifier("source_"+kwargs["table_name"]))).fetchall()
          yield from ({"row_index":i,"data":r} for i,r in enumerate(data))
      class Registry:
        def create(self,source): return Rows()
      executor=MappingIRExecutor(plan); specs=list(executor.relation_context_specs_for_scan("association_row"))
      reader=ApiRelationContextReader(Rows(),scan=sources[0],sources=sources,project_id=42,registry=Registry())
      objects=[]; edges=[]
      for row in Rows().iter_rows(table_name="student"):
        out=executor.transform_row(scan_id="source_row",row_index=row["row_index"],row=row["data"]); assert not out.failures; objects.extend(out.objects)
      for row in Rows().iter_rows(table_name="enrollment"):
        ctx=reader.resolve_relation_contexts(project_id=42,row_indices=[row["row_index"]],relation_specs=specs,driver_rows={row["row_index"]:row["data"]})
        out=executor.transform_row(scan_id="association_row",row_index=row["row_index"],row=row["data"],relation_contexts=ctx[row["row_index"]]); assert not out.failures; edges.extend(out.relations)
      assert len(objects)==2 and len(edges)==1
      assert edges[0].from_id != edges[0].to_id
      assert edges[0].from_id in {o.object_id for o in objects} and edges[0].to_id in {o.object_id for o in objects}
      await sink.open(PipelineRunContext("self",42,None,"self","self",plan)); await sink.write_objects([asdict(o) for o in objects]); await sink.write_relations([asdict(e) for e in edges])
      projection=compile_sql_target_model(plan).relations["student_links_student"]; assert projection.from_column!=projection.to_column
      with psycopg.connect(url) as conn:
        actual=conn.execute(sql.SQL("select {},{} from {}.{}").format(sql.Identifier(projection.from_column),sql.Identifier(projection.to_column),sql.Identifier(schema),sql.Identifier(projection.table))).fetchall()
        assert actual==[(edges[0].from_id,edges[0].to_id)]
    finally:
      await sink.abort(RuntimeError("self matrix complete"))
      with psycopg.connect(url) as conn: conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))
