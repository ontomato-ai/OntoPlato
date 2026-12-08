import asyncio
from types import SimpleNamespace

import pytest

from app.failure_accounting import failure_accounting_from_records, project_failure_accounting
from app.targets.sql.base import SQLTargetBase, SQLTargetSchemaError
from app.targets.sql.model import SQLForeignKey, SQLTable, SQLTargetModel


def test_legacy_schema_diagnostics_are_not_failed_data_rows_and_truncated_evidence_stays_unknown():
    records = {"failure_count": 28, "failures": [{"code": "target_schema_error", "row_index": 0}] * 28}
    assert failure_accounting_from_records(records) == {"failed_row_count": 0, "schema_operation_error_count": 28}
    assert failure_accounting_from_records({**records, "failures": records["failures"][:2]}) == {}
    assert failure_accounting_from_records({"failure_count": 3, "failures": [{"code": "target_schema_error"}, {"code": "target_write_error"}, {"code": "mapping_conversion_error"}]}) == {"failed_row_count": 2, "schema_operation_error_count": 1}
    payload = {"data_quality_bypass": {"failure_count": 28, "records": records["failures"]},
               "tasks": [{"runtime_summary": {"record_counts": {"failure_count": 28, "objects_written": 75555}}}]}
    result = project_failure_accounting(payload)
    assert result["failed_row_count"] == 0 and result["schema_operation_error_count"] == 28
    assert "failed_row_count" not in payload
    from app.release_quality import build_release_quality_summary
    summary = build_release_quality_summary([{"id": 1, "status": "completed", "runtime_summary": {"records": records}}], [])
    assert summary["failure_count"] == summary["schema_operation_error_count"] == 28
    assert summary["failed_row_count"] == summary["blocking_failure_count"] == 0
    assert summary["has_schema_operation_errors"] and not summary["has_quality_failures"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["execute", "fetchall"])
async def test_mysql_unknown_foreign_key_metadata_is_not_an_empty_catalog(stage):
    from app.targets.plugins.mysql.sink import MySQLSink
    class Broken:
        def cursor(self): return self
        def execute(self, *_args):
            if stage == "execute": raise RuntimeError("permission denied")
        def fetchall(self): raise RuntimeError("connection lost")
        def close(self): pass
    sink = MySQLSink({"id": 1, "config": {"database": "target"}})
    sink.connection = Broken()
    sink.model = SQLTargetModel({"child": SQLTable("child", foreign_keys=[SQLForeignKey("fk_child_parent", "parent_id", ("parent", "object_id"))])})
    with pytest.raises(SQLTargetSchemaError, match="读取 MySQL 目标外键失败"):
        await sink._ensure_foreign_keys()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["metadata", "add", None])
async def test_required_nullable_foreign_key_open_fails_for_unknown_or_rejected_structure(failure):
    class Probe(SQLTargetBase):
        target_type = "probe"
        async def _connect(self): return object()
        async def _begin(self): pass
        async def _ensure_schema(self): pass
        async def _reconcile_schema(self): pass
        async def reconcile_renamed_relation_metadata(self): return []
        async def _commit(self): self.committed = True
        def _prepare_model(self, _model):
            return SQLTargetModel({"child": SQLTable("child", foreign_keys=[SQLForeignKey("fk_child_parent", "parent_id", ("parent", "object_id"))])})
        async def _fetch_existing_foreign_keys(self):
            if failure == "metadata": raise RuntimeError("metadata permission denied")
            return {"fk_child_parent"} if failure is None else set()
        def _add_foreign_key_statement(self, *_args): return "ADD FOREIGN KEY"
        async def _execute_isolated(self, *_args): raise RuntimeError("ADD rejected")

    sink = Probe({"id": 1, "config": {"sync_execution_policy": {"ddl_mode": "auto"}}})
    context = SimpleNamespace(plan={"project_id": 7, "ontology": {"classes": [], "relationships": []}})
    if failure is None:
        await sink.open(context)
        assert sink.committed
    else:
        with pytest.raises(SQLTargetSchemaError) as error:
            await sink.open(context)
        assert error.value.failed_row_count == 0
        assert error.value.schema_operation_error_count == 1
        assert not getattr(sink, "committed", False)
        assert error.value.__cause__ is not None


def test_open_schema_failure_preserves_earlier_acknowledgements_and_aborts_partial_connection():
    from test_pipeline_orchestrator import _runtime, _plan, FakeSourceReader, RecordingSink
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        def execute(sink):
            return asyncio.run(PipelineOrchestrator(repository=repository, source_reader_factory=lambda _: FakeSourceReader(), sink_batch_size=1).execute(
                plan=_plan(), run_id="schema-failure-after-commit", release_batch_id=100, sink=sink))
        with pytest.raises(RuntimeError, match="sink interrupted"):
            execute(RecordingSink(fail_on_object_batch=2))
        class SchemaFailure(RecordingSink):
            async def open(self, _context):
                raise SQLTargetSchemaError("required foreign key unavailable", errors=[{"kind": "add_foreign_key", "table": "customer", "error": "permission denied"}])
        sink = SchemaFailure()
        with pytest.raises(SQLTargetSchemaError) as error:
            execute(sink)
        result = error.value.pipeline_result
        assert result["objects_written"] == 1
        assert result["partial_commit"] is True
        assert result["failed_row_count"] == 0
        assert result["schema_operation_error_count"] == result["failure_count"] == 1
        assert sink.aborted
        assert not sink.object_batches
    finally:
        runtime.drop_schema()
        runtime.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("marker,logical,error", [(None, "EMPTY_DIM_CODE", "upgrade_required"), ("future/v2", "same", "unsupported"), (None, "same", None), ("attribute-column-map/v1", "EMPTY_DIM_CODE", None)])
async def test_attribute_projection_contract_guard_runs_before_connect(marker, logical, error):
    from app.targets.sql.model import SQLColumn, compile_sql_target_model
    from app.targets.sql.base import SQLTargetError
    ontology = {"classes": [{"class_name": "Object", "attributes": [{"field_name": logical, "data_type": "string"}]}]}
    if marker is not None: ontology["sql_attribute_projection_contract"] = marker
    plan = {"project_id": 7, "ontology": ontology}
    assert compile_sql_target_model(plan)  # Standalone compilation remains available.
    class Probe(SQLTargetBase):
        target_type = "probe"
        async def _connect(self):
            self.connected = True
            raise RuntimeError("reached connection")
    sink = Probe({"id": 1})
    with pytest.raises(SQLTargetError if error else RuntimeError, match=error or "reached connection"):
        await sink.open(SimpleNamespace(plan=plan))
    assert bool(getattr(sink, "connected", False)) is (error is None)


def test_attribute_binding_contract_error_is_never_a_skippable_row():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.targets.sql.model import SQLAttributeBindingError
    assert not PipelineOrchestrator._is_target_row_error(SQLAttributeBindingError("sql_attribute_binding_invalid: undeclared attribute"))
    assert PipelineOrchestrator._is_target_row_error(ValueError("value too long for column name"))


@pytest.mark.asyncio
@pytest.mark.parametrize("schema,marker,blocked", [("SSDMT_20261111A", None, True), ("TenantData", None, True),
                                                  ("public", None, False), ("TenantData", "attribute-column-map/v1", False)])
async def test_physical_schema_contract_upgrade_is_checked_before_connection(schema, marker, blocked):
    from app.targets.sql.base import SQLTargetError
    class Probe(SQLTargetBase):
        target_type = "probe"
        async def _connect(self):
            self.connected = True
            raise RuntimeError("reached connection")
    ontology = {"classes": [{"class_name": "object", "attributes": [{"field_name": "name", "data_type": "string"}]}]}
    if marker is not None: ontology["sql_attribute_projection_contract"] = marker
    sink = Probe({"id": 1})
    sink.schema = schema
    with pytest.raises(SQLTargetError if blocked else RuntimeError, match="upgrade_required" if blocked else "reached connection"):
        await sink.open(SimpleNamespace(plan={"project_id": 7, "ontology": ontology}))
    assert bool(getattr(sink, "connected", False)) is not blocked
