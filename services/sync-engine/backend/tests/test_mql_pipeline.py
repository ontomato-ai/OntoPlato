import asyncio
import hashlib
import json
from zipfile import ZipFile
from datetime import datetime, timedelta, timezone

import pytest

from postgres_test_support import DATABASE_URL


def _plan():
    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": 42,
        "release_scope": {"scope_type": "full"},
        "ontology": {
            "publish_namespace": "sales",
            "classes": [{
                "class_name": "Customer",
                "identity_rule": {
                    "primary_source_table": "customers",
                    "id_expression": "{namespace}_Customer:{customers.customer_id}",
                },
                "attributes": [{
                    "attr_key": "name",
                    "field_name": "name",
                    "data_type": "string",
                }],
            }],
            "relationships": [],
        },
        "mapping": {
            "contract": "mapping-ir-bundle/v1",
            "rules": [{
                "mapping_definition_id": "customer-name",
                "status": "ready",
                "mapping_ir": {
                    "mapping_type": "direct",
                    "source_refs": [{"datasource_id": 7, "table_name": "customers", "field_name": "name"}],
                    "target_ref": {"entity_key": "Customer", "field_name": "name"},
                    "execution_plan": [],
                    "validation_policy": {"required_before_publish": True},
                },
                "validation_summary": {
                    "status": "passed",
                    "total_rows": 1,
                    "passed_rows": 1,
                    "failed_rows": 0,
                },
            }],
        },
        "sources": [{
            "scan_id": "customers",
            "datasource_id": 7,
            "table_name": "customers",
            "storage": "postgresql_view",
            "row_count": 1,
        }],
        "quality_policy": {},
    }
    version_binding = {
        "ontology_id": 9,
        "ontology_version": "v2",
        "semantic_revision_id": 17,
        "mapping_bundle_id": 23,
        "semantic_revision_hash": "revision-17",
        "mapping_bundle_hash": "bundle-23",
        "release_candidate_id": 31,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
        "release_content_hash": "release-31",
        "release_validation_snapshot_id": 82,
        "validation_snapshot_hash": "snapshot-82",
        "release_quality_status": "passed",
        "target_eligibility": {"*": "ready"},
    }
    plan["ontology"].update({
        key: version_binding[key]
        for key in (
            "ontology_id",
            "ontology_version",
            "semantic_revision_id",
            "mapping_bundle_id",
            "semantic_revision_hash",
            "mapping_bundle_hash",
            "release_candidate_id",
            "release_candidate_status",
            "release_candidate_hash",
        )
    })
    plan.update(version_binding)
    plan["version_binding"] = version_binding
    from app.publication.contracts import recompute_publication_plan_checksum

    return recompute_publication_plan_checksum(plan)


def test_mql_pipeline_persists_only_file_artifact_metadata(monkeypatch, tmp_path):
    from app.database import PostgresRuntime
    from app.manual_exports import pipeline

    class FakePool:
        def __init__(self, *_args, **_kwargs):
            pass

        def close(self):
            pass

        def connection(self):
            return None

    class FakeReader:
        def __init__(self, _connection_factory):
            pass

        def iter_rows(self, **_kwargs):
            yield {"row_index": 1, "data": {"customer_id": "C-1", "name": "Ada"}}

    monkeypatch.setattr(pipeline, "PostgresSourcePool", FakePool)
    monkeypatch.setattr(pipeline, "PostgresSourceReader", FakeReader)
    monkeypatch.setattr(pipeline.settings, "DATA_SYNC_EXPORT_ROOT", str(tmp_path))

    runtime = PostgresRuntime(DATABASE_URL, schema="data_sync_mql_pipeline_test")
    runtime.reset_schema()
    runtime.initialize()
    try:
        result = asyncio.run(pipeline.execute_mql_export(
            plan=_plan(),
            run_id="manual-export-1",
            release_batch_id=None,
            control_runtime=runtime,
            project_id=42,
            record_id=1,
        ))
        assert result["objects_written"] == 1
        assert result["sink"]["artifacts"]
        assert [item["artifact_type"] for item in result["sink"]["artifacts"]] == [
            "m3_schema_mql",
            "m3_object_data_mql",
        ]
        object_artifact = result["sink"]["artifacts"][1]
        assert object_artifact["metadata"] == {
            "artifact_kind": "object",
            "class_name": "customer",
            "record_count": 1,
        }
        assert all("storage_path" in item and "path" not in item for item in result["sink"]["artifacts"])
        assert all((tmp_path / item["storage_path"]).is_file() for item in result["sink"]["artifacts"])
    finally:
        runtime.drop_schema()
        runtime.close()


def test_mql_pipeline_discards_retry_state_after_execution_failure(monkeypatch, tmp_path):
    from app.database import PostgresRuntime
    from app.manual_exports import pipeline
    from app.pipeline.mapping_ir import ObjectRecord, RowOutput

    class FakePool:
        def __init__(self, *_args, **_kwargs):
            pass

        def close(self):
            pass

        def connection(self):
            return None

    class FakeReader:
        def __init__(self, _connection_factory):
            pass

    class FailingOrchestrator:
        def __init__(self, *, repository, **_kwargs):
            self.repository = repository

        async def execute(self, *, plan, run_id, release_batch_id, **_kwargs):
            self.repository.create_run(
                run_id=run_id,
                project_id=int(plan["project_id"]),
                release_batch_id=release_batch_id,
                plan_id=str(plan["plan_id"]),
                plan_checksum=str(plan["plan_checksum"]),
            )
            self.repository.stage_row(
                run_id=run_id,
                scan_id="customers",
                row_index=1,
                output=RowOutput(objects=[ObjectRecord(
                    class_name="Customer",
                    object_id="sales_Customer:C-1",
                    values={"name": "Ada"},
                    datasource_id=7,
                    table_name="customers",
                    row_index=1,
                )]),
            )
            raise RuntimeError("interrupted")

    monkeypatch.setattr(pipeline, "PostgresSourcePool", FakePool)
    monkeypatch.setattr(pipeline, "PostgresSourceReader", FakeReader)
    monkeypatch.setattr(pipeline, "PipelineOrchestrator", FailingOrchestrator)
    monkeypatch.setattr(pipeline.settings, "DATA_SYNC_EXPORT_ROOT", str(tmp_path))

    runtime = PostgresRuntime(DATABASE_URL, schema="data_sync_mql_failure_cleanup_test")
    runtime.reset_schema()
    runtime.initialize()
    try:
        with pytest.raises(RuntimeError, match="interrupted"):
            asyncio.run(pipeline.execute_mql_export(
                plan=_plan(),
                run_id="manual-export-99",
                release_batch_id=None,
                control_runtime=runtime,
                project_id=42,
                record_id=99,
            ))
        with runtime.connection() as connection:
            assert connection.execute(
                "select count(*) as count from pipeline_runs where run_id=?",
                ("manual-export-99",),
            ).fetchone()["count"] == 0
            assert connection.execute(
                "select count(*) as count from pipeline_objects where run_id=?",
                ("manual-export-99",),
            ).fetchone()["count"] == 0
    finally:
        runtime.drop_schema()
        runtime.close()


def test_mql_export_resolves_lookup_with_frozen_dictionary_source(monkeypatch, tmp_path):
    from app.database import PostgresRuntime
    from app.manual_exports import pipeline
    from app.publication.contracts import recompute_publication_plan_checksum

    calls = []

    class FakePool:
        def __init__(self, *_args, **_kwargs): pass
        def connection(self): return None
        def close(self): calls.append("pool_closed")

    class FakeReader:
        def __init__(self, _factory): pass
        def close(self): pass
        def iter_rows(self, **kwargs):
            calls.append(kwargs["table_name"])
            if kwargs["table_name"] == "dictionary":
                yield {"row_index": 1, "data": {"code": "A", "label": "Resolved outside sample"}}
            else:
                yield {"row_index": 1, "data": {"customer_id": "C-1", "name": "A"}}

    monkeypatch.setattr(pipeline, "PostgresSourcePool", FakePool)
    monkeypatch.setattr(pipeline, "PostgresSourceReader", FakeReader)
    monkeypatch.setattr(pipeline.settings, "DATA_SYNC_EXPORT_ROOT", str(tmp_path))
    plan = _plan()
    ir = plan["mapping"]["rules"][0]["mapping_ir"]
    ir["mapping_type"] = "lookup_map"
    ir["execution_plan"] = [{"type": "lookup_map", "params": {
        "datasource_id": 7, "table": "dictionary", "match_field": "code", "return_field": "label",
    }}]
    plan["sources"].append({"scan_id": "dictionary", "datasource_id": 7, "table_name": "dictionary",
                            "storage": "postgresql_view", "source_role": "lookup", "row_count": 1})
    plan = recompute_publication_plan_checksum(plan)
    runtime = PostgresRuntime(DATABASE_URL, schema="data_sync_mql_lookup_test")
    runtime.reset_schema()
    runtime.initialize()
    try:
        result = asyncio.run(pipeline.execute_mql_export(
            plan=plan, run_id="manual-export-lookup", release_batch_id=None,
            control_runtime=runtime, project_id=42, record_id=1,
        ))
        assert result["objects_written"] == 1
        artifact = next(item for item in result["sink"]["artifacts"] if item["metadata"].get("artifact_kind") == "object")
        assert "Resolved outside sample" in (tmp_path / artifact["storage_path"]).read_text(encoding="utf-8")
        assert calls == ["dictionary", "customers", "pool_closed"]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_manual_export_lease_fences_a_reclaimed_worker(monkeypatch):
    from app.database import PostgresRuntime
    from app.manual_exports import service

    runtime = PostgresRuntime(DATABASE_URL, schema="data_sync_mql_lease_test")
    runtime.reset_schema()
    runtime.initialize()
    try:
        with runtime.connection() as conn:
            record_id = int(conn.execute(
                """
                insert into manual_export_records
                (project_id,namespace,status,created_at,updated_at)
                values (42, 'sales', 'queued', now(), now())
                returning id
                """
            ).fetchone()["id"])

        monkeypatch.setattr(service, "postgres_db_conn", runtime.connection)
        first = service._claim_manual_export("worker-1", lease_seconds=30)
        assert first and int(first["id"]) == record_id
        with runtime.connection() as conn:
            conn.execute(
                "update manual_export_records set lease_until=? where id=?",
                (
                    (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
                    record_id,
                ),
            )
        second = service._claim_manual_export("worker-2", lease_seconds=30)
        assert second and second["lease_owner"] == "worker-2"

        stale = service._store_artifacts_and_complete(
            record_id,
            {"sink": {"artifacts": []}},
            worker_id="worker-1",
        )
        assert stale is False
        with runtime.connection() as conn:
            row = conn.execute(
                "select status,lease_owner from manual_export_records where id=?",
                (record_id,),
            ).fetchone()
        assert row["status"] == "running"
        assert row["lease_owner"] == "worker-2"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_manual_export_persists_multiple_artifacts_of_the_same_type(monkeypatch):
    from app.database import PostgresRuntime
    from app.manual_exports import service

    runtime = PostgresRuntime(DATABASE_URL, schema="data_sync_mql_artifact_test")
    runtime.reset_schema()
    runtime.initialize()
    try:
        with runtime.connection() as conn:
            record_id = int(conn.execute(
                """
                insert into manual_export_records (project_id, namespace, created_at)
                values (42, 'sales', now()::text)
                returning id
                """
            ).fetchone()["id"])

        monkeypatch.setattr(service, "postgres_db_conn", runtime.connection)
        service._store_artifacts(record_id, {
            "objects_written": 3,
            "relations_written": 0,
            "quality_filter": {"mode": "block"},
            "sink": {
                "artifacts": [
                    {
                        "artifact_key": "m3_object_data_mql_customer_11111111",
                        "artifact_type": "m3_object_data_mql",
                        "label": "对象数据：customer",
                        "filename": "customer.mql",
                        "storage_path": "42/1/customer.mql",
                        "content_type": "text/plain; charset=utf-8",
                        "byte_size": 100,
                        "metadata": {"class_name": "customer", "record_count": 2},
                    },
                    {
                        "artifact_key": "m3_object_data_mql_order_22222222",
                        "artifact_type": "m3_object_data_mql",
                        "label": "对象数据：order",
                        "filename": "order.mql",
                        "storage_path": "42/1/order.mql",
                        "content_type": "text/plain; charset=utf-8",
                        "byte_size": 80,
                        "metadata": {"class_name": "order", "record_count": 1},
                    },
                ],
            },
        })

        with runtime.connection() as conn:
            rows = conn.execute(
                """
                select artifact_key, artifact_type, label, metadata
                from manual_export_artifacts
                where record_id=?
                order by artifact_key
                """,
                (record_id,),
            ).fetchall()

        assert [row["artifact_key"] for row in rows] == [
            "m3_object_data_mql_customer_11111111",
            "m3_object_data_mql_order_22222222",
        ]
        assert {row["artifact_type"] for row in rows} == {"m3_object_data_mql"}
        assert {row["label"] for row in rows} == {"对象数据：customer", "对象数据：order"}
        assert {row["metadata"]["record_count"] for row in rows} == {1, 2}
        assert all(row["metadata"]["quality_filter"] == {"mode": "block"} for row in rows)
    finally:
        runtime.drop_schema()
        runtime.close()


def test_manual_export_does_not_store_artifacts_after_cancellation(monkeypatch):
    from app.database import PostgresRuntime
    from app.manual_exports import service

    runtime = PostgresRuntime(DATABASE_URL, schema="data_sync_mql_cancel_test")
    runtime.reset_schema()
    runtime.initialize()
    try:
        with runtime.connection() as conn:
            record_id = int(conn.execute(
                """
                insert into manual_export_records
                (project_id,namespace,status,created_at,updated_at)
                values (42, 'sales', 'cancelled', now(), now())
                returning id
                """
            ).fetchone()["id"])

        monkeypatch.setattr(service, "postgres_db_conn", runtime.connection)
        stored = service._store_artifacts_and_complete(record_id, {
            "objects_written": 1,
            "relations_written": 0,
            "sink": {
                "artifacts": [{
                    "artifact_key": "cancelled-artifact",
                    "artifact_type": "m3_object_data_mql",
                    "label": "对象数据",
                    "filename": "cancelled.mql",
                    "storage_path": "42/1/cancelled.mql",
                    "content_type": "text/plain; charset=utf-8",
                    "byte_size": 10,
                }],
            },
        }, worker_id="test-worker")

        with runtime.connection() as conn:
            artifact_count = conn.execute(
                "select count(*) as count from manual_export_artifacts where record_id=?",
                (record_id,),
            ).fetchone()["count"]

        assert stored is False
        assert artifact_count == 0
    finally:
        runtime.drop_schema()
        runtime.close()


def test_manual_export_archive_contains_all_artifacts_and_reuses_completed_archive(tmp_path):
    from app.manual_exports import service

    first = tmp_path / "42" / "31" / "manual-export-31-schema.mql"
    second = tmp_path / "42" / "31" / "manual-export-31-object.mql"
    first.parent.mkdir(parents=True)
    first.write_bytes(b"create schema;\n")
    second.write_bytes(b"insert object;\n")
    artifacts = [
        {
            "filename": "schema.mql",
            "storage_path": "42/31/manual-export-31-schema.mql",
        },
        {
            "filename": "object.mql",
            "storage_path": "42/31/manual-export-31-object.mql",
        },
    ]

    archive = service.build_manual_export_archive(
        project_id=42,
        record_id=31,
        artifacts=artifacts,
        export_root=tmp_path,
    )
    assert archive == tmp_path / "42" / "31" / "manual-export-31.zip"
    with ZipFile(archive) as opened:
        assert opened.namelist() == ["schema.mql", "object.mql"]
        assert opened.read("schema.mql") == b"create schema;\n"
        assert opened.read("object.mql") == b"insert object;\n"

    archive_mtime = archive.stat().st_mtime_ns
    reused = service.build_manual_export_archive(
        project_id=42,
        record_id=31,
        artifacts=artifacts,
        export_root=tmp_path,
    )
    assert reused == archive
    assert reused.stat().st_mtime_ns == archive_mtime


def test_manual_export_archive_rejects_artifact_outside_export_root(tmp_path):
    from app.manual_exports import service

    with pytest.raises(service.ManualExportArchiveError, match="不在导出根目录内"):
        service.build_manual_export_archive(
            project_id=42,
            record_id=31,
            artifacts=[{"filename": "escape.mql", "storage_path": "../escape.mql"}],
            export_root=tmp_path,
        )
