"""真实 PostgreSQL：冻结旧边、精准删除、检查点和断点重放。"""
import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from app.database import PostgresRuntime
from app.pipeline.mapping_ir import ObjectRecord, RelationRecord, RowOutput
from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.staging import PipelineStageRepository
from app.targets.base import PipelineRunContext
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.base import SQLRelationCardinalityConflict, SQLTargetError
from app.targets.sql.model import relation_rid_column
from test_sql_relation_rid_projection import plan, record


@pytest.mark.asyncio
@pytest.mark.parametrize('relationship_key', ['billing_customer', 'order_liked_customer'])
async def test_incremental_old_edge_delete_before_add_and_durable_retry(monkeypatch, relationship_key):
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("需要显式的 PostgreSQL 测试库")
    with psycopg.connect(url) as conn:
        assert "test" in conn.execute("select current_database()").fetchone()[0]
    suffix = uuid4().hex[:10]
    control = PostgresRuntime(url, schema=f"incremental_control_{suffix}")
    target_schema = f"incremental_target_{suffix}"
    repo = PipelineStageRepository(control.connection)
    pipeline = PipelineOrchestrator(repository=repo, source_reader_factory=lambda _: None, sink_batch_size=1)
    value = plan()
    value["release_scope"] = {"scope_type": "incremental"}
    ctx = PipelineRunContext("delta", 1, None, "plan", "checksum", value, frozenset({"billing_customer"}))
    target = {"id": 1, "config": {"schema": target_schema, "ddl_mode": "auto"}}
    def factory(_):
        return psycopg.connect(url)
    sink = PostgreSQLSink(target, connection_factory=factory)
    resumed = PostgreSQLSink(target, connection_factory=factory)
    rel = relationship_key
    column = relation_rid_column(rel)
    is_link = rel == 'order_liked_customer'

    def assignments():
        with psycopg.connect(url) as conn:
            if is_link:
                table = sink.model.relations[rel]
                return conn.execute(sql.SQL("SELECT {}, {} FROM {}.{} ORDER BY 1, 2").format(
                    sql.Identifier(table.from_column), sql.Identifier(table.to_column),
                    sql.Identifier(target_schema), sql.Identifier(table.table),
                )).fetchall()
            return conn.execute(sql.SQL("SELECT object_id, {} FROM {}.sales_order ORDER BY object_id").format(
                sql.Identifier(column), sql.Identifier(target_schema),
            )).fetchall()

    try:
        control.initialize()
        await sink.open(ctx)
        await sink.write_objects([
            {"class_name": klass, "object_id": obj, "values": {}}
            for klass, obj in [("customer", "C1"), ("customer", "C2"), ("sales_order", "O1"), ("sales_order", "O2")]
        ])
        initial_edges = [record(rel), {**record(rel), "from_id": "O2"}]
        if is_link:
            await sink.write_objects([{"class_name": "customer", "object_id": "C3", "values": {}}])
            initial_edges.append(record(rel, "C3"))
        await sink.write_relations(initial_edges)
        if not is_link:
            with pytest.raises(SQLRelationCardinalityConflict):
                await sink.write_relations([record(rel, "C2")])
            with pytest.raises(SQLTargetError, match="新增回读未通过"):
                await sink.write_relations([{**record(rel), "from_id": "missing"}])
        expected_initial = [("O1", "C1"), ("O2", "C1")]
        if is_link:
            expected_initial.insert(1, ("O1", "C3"))
        assert assignments() == expected_initial

        prior_edges = [("O1", "C1"), ("O2", "C1")]
        if is_link:
            prior_edges.append(("O1", "C3"))
        next_edges = [(source, "C2" if (source, target) == ("O1", "C1") else target)
                      for source, target in prior_edges]

        def stage_snapshot(run_id, edges):
            repo.create_run(run_id=run_id, project_id=1, release_batch_id=None, plan_id="plan", plan_checksum="checksum")
            endpoints = {("sales_order", source) for source, _ in edges} | {("customer", target) for _, target in edges}
            repo.stage_row(run_id=run_id, scan_id="orders", row_index=0, output=RowOutput(
                objects=[ObjectRecord(klass, obj, {}, 1, "orders", 0) for klass, obj in sorted(endpoints)],
                relations=[RelationRecord(rel, rel, "sales_order", "customer", source, target, 1, "orders", 0)
                           for source, target in edges],
            ))

        stage_snapshot("prior", prior_edges)
        stage_snapshot("delta", next_edges)
        with pytest.raises(ValueError, match="同项目同目标"):
            repo.stage_relation_snapshot_difference(run_id="delta", baseline_run_id="prior",
                                                    target_key=sink.target_key, relationship_keys={rel})
        repo.advance_sink_checkpoint(run_id="prior", target_key=sink.target_key, record_kind="relation",
                                     last_key=None, processed_rows=len(prior_edges), status="completed")
        repo.set_run_status(run_id="prior", status="completed")
        repo.create_run(run_id="other_project", project_id=2, release_batch_id=None,
                        plan_id="plan", plan_checksum="checksum")
        with pytest.raises(ValueError, match="同项目同目标"):
            repo.stage_relation_snapshot_difference(run_id="other_project", baseline_run_id="prior",
                                                    target_key=sink.target_key, relationship_keys={rel})
        with pytest.raises(ValueError, match="同项目同目标"):
            repo.stage_relation_snapshot_difference(run_id="delta", baseline_run_id="prior",
                                                    target_key="other_target", relationship_keys={rel})
        assert repo.stage_relation_snapshot_difference(run_id="delta", baseline_run_id="prior",
                                                       target_key=sink.target_key, relationship_keys={rel}) == 1
        assert repo.stage_relation_snapshot_difference(run_id="delta", baseline_run_id="prior",
                                                       target_key=sink.target_key, relationship_keys={rel}) == 0
        progress = repo.sink_progress_counts(run_id="delta")
        kwargs = {"run_id": "delta", "class_progress": progress, "class_progress_callback": None}

        async def interrupt_after_delete(_):
            expected = [("O1", "C3"), ("O2", "C1")] if is_link else [("O1", None), ("O2", "C1")]
            assert assignments() == expected
            raise RuntimeError("simulated process interruption")

        monkeypatch.setattr(sink, "write_relations", interrupt_after_delete)
        with pytest.raises(RuntimeError, match="simulated process interruption"):
            await pipeline._write_relations(sink=sink, **kwargs)
        checkpoint = repo.get_sink_checkpoint(run_id="delta", target_key=sink.target_key, record_kind="relation_deletes")
        assert checkpoint["status"] == "completed" and checkpoint["succeeded_rows"] == 1
        await sink.abort(RuntimeError("restart"))
        await resumed.open(ctx)

        async def forbid_old_replay(_):
            pytest.fail("完成的关系删除阶段不应再次执行")

        monkeypatch.setattr(resumed, "delete_relations", forbid_old_replay)
        assert await pipeline._write_relations(sink=resumed, **kwargs) == len(next_edges) + 1
        expected_final = [("O1", "C2"), ("O2", "C1")]
        if is_link:
            expected_final.insert(1, ("O1", "C3"))
        assert assignments() == expected_final

        repo.set_run_status(run_id="delta", status="completed")
        stage_snapshot("next_delta", prior_edges)
        assert repo.stage_relation_snapshot_difference(run_id="next_delta", baseline_run_id="delta",
                                                       target_key=sink.target_key, relationship_keys={rel}) == 1
        removed, = repo.iter_relation_deletes(run_id="next_delta")
        assert (removed['from_id'], removed['to_id']) == ('O1', 'C2')

        repo.discard_staged_records(run_id="prior")
        with pytest.raises(ValueError, match="保留记录与目标写入回执不一致"):
            repo.stage_relation_snapshot_difference(run_id="delta", baseline_run_id="prior",
                                                    target_key=sink.target_key, relationship_keys={rel})
    finally:
        await sink.abort(RuntimeError("fixture cleanup"))
        await resumed.abort(RuntimeError("fixture cleanup"))
        with psycopg.connect(url) as conn:
            for schema in (target_schema, control.schema):
                conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
