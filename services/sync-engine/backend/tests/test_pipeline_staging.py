import os
import uuid
from dataclasses import replace

import pytest

from app.database import PostgresRuntime
from app.pipeline.mapping_ir import (
    ObjectRecord,
    RelationQualityRecord,
    RelationRecord,
    RowOutput,
)


DATABASE_URL = os.getenv(
    "TEST_DATA_SYNC_DATABASE_URL",
    "postgresql://datagov:datagov@127.0.0.1:15432/datagov_test",
)


def _runtime():
    schema = f"data_sync_test_stage_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    runtime.reset_schema()
    runtime.initialize()
    return runtime


def _object(values, *, row_index=1, object_id="sales_Customer:C-1"):
    return ObjectRecord(
        class_name="Customer",
        object_id=object_id,
        values=values,
        datasource_id=7,
        table_name="customers",
        row_index=row_index,
    )


def _relation(*, row_index=1):
    return RelationRecord(
        relationship_key="customer_places_order",
        edge_name="places",
        from_class="Customer",
        to_class="Order",
        from_id="sales_Customer:C-1",
        to_id="sales_Order:O-1",
        datasource_id=7,
        table_name="orders",
        row_index=row_index,
    )


def _order(*, row_index=1, object_id="sales_Order:O-1"):
    return ObjectRecord(
        class_name="Order",
        object_id=object_id,
        values={"orderid": object_id.rsplit(":", 1)[-1]},
        datasource_id=7,
        table_name="orders",
        row_index=row_index,
    )


def test_quality_filter_counts_each_edge_once_and_isolates_runs():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repo = PipelineStageRepository(runtime.connection)
        for run in ('quality', 'other'):
            repo.create_run(run_id=run, project_id=88, release_batch_id=None,
                            plan_id='p', plan_checksum='a' * 64)
            repo.stage_row(run_id=run, scan_id='s', row_index=1,
                           output=RowOutput(objects=[_object({'name': 'A'}), _order()],
                                            relations=[_relation()]))
        assert repo.quality_filter_summary(run_id='quality')['excluded_relation_count'] == 0
        with runtime.connection() as conn:
            conn.execute("update pipeline_objects set status='conflict' where run_id=?", ('other',))
        assert repo.quality_filter_summary(run_id='quality')['excluded_object_count'] == 0
        with runtime.connection() as conn:
            conn.execute("update pipeline_objects set status='conflict' where run_id=?", ('quality',))
        summary = repo.quality_filter_summary(run_id='quality')
        assert summary['excluded_object_count'] == 2
        # 同一条边两个端点都冲突，也只能计一次。
        assert summary['excluded_relation_count'] == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_cardinality_candidates_count_only_distinct_publishable_peers_on_each_side():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repo = PipelineStageRepository(runtime.connection)
        repo.create_run(run_id="check", project_id=7, release_batch_id=None, plan_id="p", plan_checksum="b" * 64)
        key = _relation().relationship_key
        edges = [
            ("A", "X"), ("A", "Y"), ("B", "X"), ("B", "missing"), ("A", "X"),
        ]
        repo.stage_row(run_id="check", scan_id="s", row_index=1, output=RowOutput(
            objects=[_object({}, object_id=i) for i in ("A", "B")] + [_order(object_id=i) for i in ("X", "Y")],
            relations=[replace(_relation(), from_id=a, to_id=b) for a, b in edges] + [
                replace(_relation(), from_id="B", to_id="Y", row_state="deleted", verified_old_edge=True),
                replace(_relation(), relationship_key="other", from_id="A", to_id="X"),
                replace(_relation(), relationship_key="other", from_id="A", to_id="Y"),
            ],
        ))
        bad_keys = set()
        count, sample = repo.relation_cardinality_conflicts(run_id="check", constraints={
            key: ("from", "to"), "other": ("from",), "free": (),
        }, limit=1, conflicted_keys=bad_keys)
        assert count == 3 and bad_keys == {key, "other"} and len(sample) == 1
        assert sample[0] == dict(relationship_key=key, constrained_side="from", object_id="A",
                                 first_peer_id="X", last_peer_id="Y")
        with runtime.connection() as connection:
            # Sealed scopes validate cardinality before the final endpoint check.
            stats = connection.execute("select reltuples from pg_class where oid='pipeline_relations'::regclass").fetchone()
            assert stats["reltuples"] > 0
            connection.execute("update pipeline_objects set status='conflict' where run_id=? and object_id=?",
                               ("check", "A"))
        assert repo.relation_cardinality_conflicts(run_id="check", constraints={key: ("from", "to")}) == (0, [])
    finally:
        runtime.drop_schema()
        runtime.close()


def test_relation_page_staging_does_not_advance_source_checkpoint_until_batch_complete():
    from app.pipeline.staging import PipelineStageRepository
    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(run_id="paged-checkpoint", project_id=42, release_batch_id=100,
                              plan_id="plan", plan_checksum="a" * 64)
        repository.stage_rows(run_id="paged-checkpoint", scan_id="s", advance_checkpoint=False,
                              rows=[(7, RowOutput(relations=[_relation()], source_row_key="key-7"))])
        assert repository.get_checkpoint(run_id="paged-checkpoint", scan_id="s") is None
        # 未完成批次重读同一页仍去重；最终只按真实源行数量推进一次。
        repository.stage_rows(run_id="paged-checkpoint", scan_id="s", advance_checkpoint=False,
                              rows=[(7, RowOutput(relations=[_relation()], source_row_key="key-7"))])
        repository.stage_rows(run_id="paged-checkpoint", scan_id="s",
                              rows=[(7, RowOutput(objects=[_object({}), _order()], source_row_key="key-7"))])
        checkpoint = repository.get_checkpoint(run_id="paged-checkpoint", scan_id="s")
        assert checkpoint["processed_rows"] == 1 and checkpoint["last_row_key"] == "key-7"
        assert len(list(repository.iter_relations(run_id="paged-checkpoint"))) == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_first_endpoint_join_analyzes_cold_tables_and_reuses_run_summary():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(run_id="cold-endpoints", project_id=42, release_batch_id=100,
                              plan_id="plan", plan_checksum="a" * 64)
        with runtime.connection() as connection:
            connection.execute("alter table pipeline_objects set (autovacuum_enabled=false)")
            connection.execute("alter table pipeline_relations set (autovacuum_enabled=false)")
        repository.stage_rows(run_id="cold-endpoints", scan_id="s", rows=[
            (1, RowOutput(objects=[_object({}), _order()], relations=[_relation()]))])
        assert repository.prepare_relation_endpoints(run_id="cold-endpoints") == {
            "publishable_relation_count": 1, "excluded_object_reference_count": 0,
        }
        with runtime.connection() as connection:
            counts = connection.execute(
                "select relname,reltuples from pg_class where oid in "
                "('pipeline_objects'::regclass,'pipeline_relations'::regclass)"
            ).fetchall()
        assert {row["relname"]: int(row["reltuples"]) for row in counts} == {
            "pipeline_objects": 2, "pipeline_relations": 1,
        }
        assert repository.prepare_relation_endpoints(run_id="cold-endpoints") == {
            "publishable_relation_count": 1, "excluded_object_reference_count": 0,
        }
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_merges_complementary_objects_and_deduplicates_relations():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-1",
            project_id=42,
            release_batch_id=100,
            plan_id="dsp-plan",
            plan_checksum="a" * 64,
        )

        repository.stage_row(
            run_id="run-1",
            scan_id="customers",
            row_index=1,
            output=RowOutput(
                objects=[
                    _object({"customerid": "C-1", "name": "Ada"}),
                    _order(),
                ],
                relations=[_relation()],
            ),
        )
        repository.stage_row(
            run_id="run-1",
            scan_id="customers",
            row_index=2,
            output=RowOutput(
                objects=[_object({"customerid": "C-1", "email": "ada@example.com"}, row_index=2)],
                relations=[_relation(row_index=2)],
            ),
        )

        objects = list(repository.iter_objects(run_id="run-1", batch_size=1))
        relations = list(repository.iter_relations(run_id="run-1", batch_size=1))
        checkpoint = repository.get_checkpoint(run_id="run-1", scan_id="customers")

        assert objects == [
            {
                "class_name": "Customer",
                "object_id": "sales_Customer:C-1",
                "values": {
                    "customerid": "C-1",
                    "name": "Ada",
                    "email": "ada@example.com",
                },
                "status": "ready",
                "row_state": "active",
                "datasource_id": 7,
                "table_name": "customers",
                "first_row_index": 1,
                "last_row_index": 2,
            },
            {
                "class_name": "Order",
                "object_id": "sales_Order:O-1",
                "values": {"orderid": "O-1"},
                "status": "ready",
                "row_state": "active",
                "datasource_id": 7,
                "table_name": "orders",
                "first_row_index": 1,
                "last_row_index": 1,
            },
        ]
        assert len(relations) == 1
        assert relations[0]["from_id"] == "sales_Customer:C-1"
        assert relations[0]["to_id"] == "sales_Order:O-1"
        assert checkpoint == {"last_row_index": 2, "processed_rows": 2, "status": "running"}
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_preserves_deleted_object_and_relation_state():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-delete-state",
            project_id=42,
            release_batch_id=100,
            plan_id="dsp-plan",
            plan_checksum="d" * 64,
        )
        deleted_object = ObjectRecord(
            class_name="Customer",
            object_id="sales_Customer:C-9",
            values={"customerid": "C-9"},
            datasource_id=7,
            table_name="customers",
            row_index=9,
            row_state="deleted",
        )
        order_object = ObjectRecord(
            class_name="Order",
            object_id="sales_Order:O-9",
            values={"orderid": "O-9"},
            datasource_id=7,
            table_name="orders",
            row_index=9,
        )
        deleted_relation = RelationRecord(
            relationship_key="customer_places_order",
            edge_name="places",
            from_class="Customer",
            to_class="Order",
            from_id="sales_Customer:C-9",
            to_id="sales_Order:O-9",
            datasource_id=7,
            table_name="orders",
            row_index=9,
            row_state="deleted",
        )
        repository.stage_row(
            run_id="run-delete-state",
            scan_id="customers",
            row_index=9,
            output=RowOutput(objects=[deleted_object, order_object], relations=[deleted_relation]),
        )

        objects = list(repository.iter_objects(run_id="run-delete-state"))
        relations = list(repository.iter_relations(run_id="run-delete-state"))

        assert objects[0]["row_state"] == "deleted"
        assert len(relations) == 1
        assert relations[0]["row_state"] == "deleted"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_excludes_relations_whose_endpoints_are_not_materialized():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-missing-relation-endpoint",
            project_id=42,
            release_batch_id=100,
            plan_id="dsp-plan",
            plan_checksum="e" * 64,
        )
        repository.stage_row(
            run_id="run-missing-relation-endpoint",
            scan_id="customers",
            row_index=1,
            output=RowOutput(
                objects=[_object({"customerid": "C-1", "name": "Ada"})],
                relations=[_relation()],
                relation_quality=[RelationQualityRecord(
                    relationship_key="customer_places_order",
                    datasource_id=7,
                    table_name="orders",
                    row_index=1,
                    materialized_relation_count=1,
                )],
            ),
        )

        assert list(repository.iter_relations(
            run_id="run-missing-relation-endpoint"
        )) == []
        assert repository.sink_progress_counts(
            run_id="run-missing-relation-endpoint"
        ) == [{
            "class_name": "Customer",
            "class_label": "Customer",
            "class_type": "object",
            "total_rows": 1,
        }]
        assert repository.relationship_quality_summary(
            run_id="run-missing-relation-endpoint"
        )[0]["excluded_object_reference_count"] == 1
        assert repository.relationship_quality_skipped_row_count(
            run_id="run-missing-relation-endpoint"
        ) == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_prepares_relation_endpoints_once_for_all_consumers(monkeypatch):
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-relation-endpoint-index",
            project_id=42,
            release_batch_id=100,
            plan_id="dsp-plan",
            plan_checksum="f" * 64,
        )
        missing_order_relation = RelationRecord(
            relationship_key="customer_places_order",
            edge_name="places",
            from_class="Customer",
            to_class="Order",
            from_id="sales_Customer:C-1",
            to_id="sales_Order:O-404",
            datasource_id=7,
            table_name="orders",
            row_index=2,
        )
        repository.stage_row(
            run_id="run-relation-endpoint-index",
            scan_id="customers",
            row_index=1,
            output=RowOutput(
                objects=[
                    _object({"customerid": "C-1", "name": "Ada"}),
                    _order(),
                ],
                relations=[_relation(), missing_order_relation],
                relation_quality=[RelationQualityRecord(
                    relationship_key="customer_places_order",
                    datasource_id=7,
                    table_name="orders",
                    row_index=1,
                    materialized_relation_count=2,
                )],
            ),
        )

        prepared = repository.prepare_relation_endpoints(
            run_id="run-relation-endpoint-index",
            batch_size=1,
        )
        assert prepared == {
            "publishable_relation_count": 1,
            "excluded_object_reference_count": 1,
        }

        prepared_internal = repository._prepare_relation_endpoint_index(
            run_id="run-relation-endpoint-index",
            batch_size=1,
        )
        assert "ready_object_keys" not in prepared_internal
        assert prepared_internal["publishable_relation_count"] == 1

        assert repository._prepare_relation_endpoint_index(
            run_id="run-relation-endpoint-index",
            batch_size=1,
        ) is prepared_internal

        progress = repository.sink_progress_counts(
            run_id="run-relation-endpoint-index"
        )
        relation_progress = [
            item for item in progress if item["class_type"] == "relation"
        ]
        assert relation_progress == [{
            "class_name": "customer_places_order",
            "class_label": "places",
            "class_type": "relation",
            "total_rows": 1,
        }]
        assert len(list(repository.iter_relations(
            run_id="run-relation-endpoint-index",
            batch_size=1,
        ))) == 1
        assert repository.relationship_quality_summary(
            run_id="run-relation-endpoint-index"
        )[0]["excluded_object_reference_count"] == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_persists_and_aggregates_relationship_quality_facts(monkeypatch):
    from app.database import ConnectionProxy
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        quality_batch_sizes = []
        original_executemany = ConnectionProxy.executemany

        def recording_executemany(connection, statement, params_seq):
            params = list(params_seq)
            if "insert into pipeline_relation_quality" in statement:
                quality_batch_sizes.append(len(params))
            return original_executemany(connection, statement, params)

        monkeypatch.setattr(ConnectionProxy, "executemany", recording_executemany)
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-relation-quality",
            project_id=42,
            release_batch_id=100,
            plan_id="dsp-plan",
            plan_checksum="f" * 64,
        )
        repository.stage_rows(
            run_id="run-relation-quality",
            scan_id="customers",
            rows=[
                (
                    1,
                    RowOutput(
                        relation_quality=[
                            RelationQualityRecord(
                                relationship_key="customer_places_order",
                                datasource_id=7,
                                table_name="orders",
                                row_index=1,
                                blank_join_count=1,
                                required=False,
                            )
                        ]
                    ),
                ),
                (
                    2,
                    RowOutput(
                        relation_quality=[
                            RelationQualityRecord(
                                relationship_key="customer_places_order",
                                datasource_id=7,
                                table_name="orders",
                                row_index=2,
                                unmatched_join_count=1,
                                fanout_limit_exceeded_count=1,
                                required=True,
                            )
                        ]
                    ),
                ),
            ],
        )

        summary = repository.relationship_quality_summary(run_id="run-relation-quality")
        assert summary == [
            {
                "relationship_key": "customer_places_order",
                "datasource_id": 7,
                "table_name": "orders",
                "driver_row_count": 2,
                "blank_join_count": 1,
                "unmatched_join_count": 1,
                "endpoint_id_failure_count": 0,
                "fanout_limit_exceeded_count": 1,
                "materialized_relation_count": 0,
                "excluded_object_reference_count": 0,
                "required": True,
                "scan_scope": "full",
            }
        ]
        assert repository.relationship_quality_skipped_row_count(
            run_id="run-relation-quality"
        ) == 3
        assert quality_batch_sizes == [1]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_marks_conflicting_duplicate_object_and_excludes_it_from_sink():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-conflict",
            project_id=42,
            release_batch_id=101,
            plan_id="dsp-plan",
            plan_checksum="b" * 64,
        )
        repository.stage_row(
            run_id="run-conflict",
            scan_id="customers",
            row_index=1,
            output=RowOutput(objects=[_object({"customerid": "C-1", "name": "Ada"})]),
        )
        repository.stage_row(
            run_id="run-conflict",
            scan_id="customers",
            row_index=2,
            output=RowOutput(objects=[_object({"customerid": "C-1", "name": "Grace"}, row_index=2)]),
        )

        assert list(repository.iter_objects(run_id="run-conflict")) == []
        conflicts = repository.list_failures(run_id="run-conflict")
        assert len(conflicts) == 1
        assert conflicts[0]["code"] == "object_field_conflict"
        assert conflicts[0]["details"]["fields"] == ["name"]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_checkpoint_and_rows_commit_atomically():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-atomic",
            project_id=42,
            release_batch_id=102,
            plan_id="dsp-plan",
            plan_checksum="c" * 64,
        )

        try:
            repository.stage_row(
                run_id="run-atomic",
                scan_id="customers",
                row_index=1,
                output=RowOutput(objects=[_object({"customerid": "C-1"})]),
                before_commit=lambda: (_ for _ in ()).throw(RuntimeError("interrupt")),
            )
        except RuntimeError as exc:
            assert str(exc) == "interrupt"

        assert list(repository.iter_objects(run_id="run-atomic")) == []
        assert repository.get_checkpoint(run_id="run-atomic", scan_id="customers") is None
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_writes_a_bounded_source_batch_and_advances_one_checkpoint():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-batch",
            project_id=42,
            release_batch_id=103,
            plan_id="dsp-plan",
            plan_checksum="d" * 64,
        )

        repository.stage_rows(
            run_id="run-batch",
            scan_id="customers",
            rows=[
                (1, RowOutput(objects=[_object({"customerid": "C-1", "name": "Ada"})])),
                (2, RowOutput(objects=[_object(
                    {"customerid": "C-2", "name": "Grace"},
                    row_index=2,
                    object_id="sales_Customer:C-2",
                )])),
            ],
        )

        assert [item["object_id"] for item in repository.iter_objects(run_id="run-batch")] == [
            "sales_Customer:C-1",
            "sales_Customer:C-2",
        ]
        assert repository.get_checkpoint(run_id="run-batch", scan_id="customers") == {
            "last_row_index": 2,
            "processed_rows": 2,
            "status": "running",
        }
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_preserves_duplicate_identity_semantics_inside_one_source_batch():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-batch-duplicates",
            project_id=42,
            release_batch_id=105,
            plan_id="dsp-plan",
            plan_checksum="f" * 64,
        )

        repository.stage_rows(
            run_id="run-batch-duplicates",
            scan_id="customers",
            rows=[
                (
                    1,
                    RowOutput(
                        objects=[
                            _object({"customerid": "C-1", "name": "Ada"}),
                            _order(),
                        ],
                        relations=[_relation()],
                    ),
                ),
                (
                    2,
                    RowOutput(
                        objects=[_object(
                            {"customerid": "C-1", "email": "ada@example.com"},
                            row_index=2,
                        )],
                        relations=[_relation(row_index=2)],
                    ),
                ),
                (
                    3,
                    RowOutput(objects=[_object(
                        {"customerid": "C-2", "name": "Grace"},
                        row_index=3,
                        object_id="sales_Customer:C-2",
                    )]),
                ),
                (
                    4,
                    RowOutput(objects=[_object(
                        {"customerid": "C-2", "name": "Katherine"},
                        row_index=4,
                        object_id="sales_Customer:C-2",
                    )]),
                ),
            ],
        )

        assert list(repository.iter_objects(run_id="run-batch-duplicates")) == [
            {
                "class_name": "Customer",
                "object_id": "sales_Customer:C-1",
                "values": {
                    "customerid": "C-1",
                    "name": "Ada",
                    "email": "ada@example.com",
                },
                "status": "ready",
                "row_state": "active",
                "datasource_id": 7,
                "table_name": "customers",
                "first_row_index": 1,
                "last_row_index": 2,
            },
            {
                "class_name": "Order",
                "object_id": "sales_Order:O-1",
                "values": {"orderid": "O-1"},
                "status": "ready",
                "row_state": "active",
                "datasource_id": 7,
                "table_name": "orders",
                "first_row_index": 1,
                "last_row_index": 1,
            },
        ]
        assert len(list(repository.iter_relations(run_id="run-batch-duplicates"))) == 1
        assert repository.list_failures(run_id="run-batch-duplicates") == [
            {
                "code": "object_field_conflict",
                "message": "同一对象稳定 ID 存在冲突字段",
                "class_name": "Customer",
                "object_id": "sales_Customer:C-2",
                "conflict_fields": ["name"],
                "details": {
                    "class_name": "Customer",
                    "object_id": "sales_Customer:C-2",
                    "fields": ["name"],
                    "conflict_fields": ["name"],
                    "source_row_range": {
                        "first_row_index": 3,
                        "last_row_index": 4,
                    },
                    "datasource_id": 7,
                    "table_name": "customers",
                    "recommended_action": (
                        "检查该对象 identity_rule 的源字段是否稳定且足以区分实体；"
                        "若身份规则正确，则修正冲突源值或拆分对象边界。"
                    ),
                },
            }
        ]
        assert repository.get_checkpoint(
            run_id="run-batch-duplicates",
            scan_id="customers",
        ) == {
            "last_row_index": 4,
            "processed_rows": 4,
            "status": "running",
        }
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_rolls_back_the_entire_source_batch_before_checkpoint_commit():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-batch-atomic",
            project_id=42,
            release_batch_id=104,
            plan_id="dsp-plan",
            plan_checksum="e" * 64,
        )

        with pytest.raises(RuntimeError, match="interrupt"):
            repository.stage_rows(
                run_id="run-batch-atomic",
                scan_id="customers",
                rows=[
                    (1, RowOutput(objects=[_object({"customerid": "C-1"})])),
                    (2, RowOutput(objects=[_object(
                        {"customerid": "C-2"},
                        row_index=2,
                        object_id="sales_Customer:C-2",
                    )])),
                ],
                before_commit=lambda: (_ for _ in ()).throw(RuntimeError("interrupt")),
            )

        assert list(repository.iter_objects(run_id="run-batch-atomic")) == []
        assert repository.get_checkpoint(
            run_id="run-batch-atomic",
            scan_id="customers",
        ) is None
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_reconciles_only_terminal_parent_runs():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        with runtime.connection() as connection:
            cancelled_record_id = int(connection.execute(
                """
                insert into manual_export_records
                (project_id,namespace,status,created_at,updated_at)
                values (42,'sales','cancelled',now(),now())
                returning id
                """
            ).fetchone()["id"])
            running_record_id = int(connection.execute(
                """
                insert into manual_export_records
                (project_id,namespace,status,created_at,updated_at)
                values (42,'sales','running',now(),now())
                returning id
                """
            ).fetchone()["id"])

        cancelled_run_id = f"manual-export-{cancelled_record_id}"
        running_run_id = f"manual-export-{running_record_id}"
        for run_id, marker in (
            (cancelled_run_id, 201),
            (running_run_id, 202),
            ("completed-run", 203),
        ):
            repository.create_run(
                run_id=run_id,
                project_id=42,
                release_batch_id=None,
                plan_id=f"plan-{marker}",
                plan_checksum=str(marker).zfill(64),
            )
            repository.stage_row(
                run_id=run_id,
                scan_id="customers",
                row_index=1,
                output=RowOutput(objects=[_object(
                    {"customerid": str(marker)},
                    object_id=f"sales_Customer:{marker}",
                )]),
            )
        repository.set_run_status(run_id=cancelled_run_id, status="failed")
        repository.set_run_status(run_id="completed-run", status="completed")

        summary = repository.reconcile_terminal_runs()

        assert summary == {
            "removed_run_count": 1,
            "cleaned_completed_run_count": 1,
        }
        assert repository.get_run(run_id=cancelled_run_id) is None
        assert repository.get_run(run_id=running_run_id) is not None
        assert repository.get_run(run_id="completed-run")["status"] == "completed"
        assert list(repository.iter_objects(run_id=cancelled_run_id)) == []
        assert len(list(repository.iter_objects(run_id=running_run_id))) == 1
        assert list(repository.iter_objects(run_id="completed-run")) == []
        assert repository.get_checkpoint(
            run_id="completed-run",
            scan_id="customers",
        ) is None
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_reconcile_applies_terminal_ttl_and_batch_limit():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        run_ids = []
        with runtime.connection() as connection:
            for marker in range(3):
                record_id = int(connection.execute(
                    """
                    insert into manual_export_records
                    (project_id,namespace,status,created_at,updated_at)
                    values (42,?,'cancelled',now(),now())
                    returning id
                    """,
                    (f"sales-{marker}",),
                ).fetchone()["id"])
                run_ids.append(f"manual-export-{record_id}")

        for marker, run_id in enumerate(run_ids):
            repository.create_run(
                run_id=run_id,
                project_id=42,
                release_batch_id=None,
                plan_id=f"plan-{marker}",
                plan_checksum=str(marker).zfill(64),
            )
            repository.stage_row(
                run_id=run_id,
                scan_id="customers",
                row_index=1,
                output=RowOutput(objects=[_object(
                    {"customerid": str(marker)},
                    object_id=f"sales_Customer:{marker}",
                )]),
            )

        assert repository.reconcile_terminal_runs(
            terminal_run_ttl_seconds=3_600,
            batch_size=2,
        ) == {
            "removed_run_count": 0,
            "cleaned_completed_run_count": 0,
        }

        with runtime.connection() as connection:
            connection.execute(
                "update pipeline_runs set updated_at=now() - interval '2 hours'"
            )

        first = repository.reconcile_terminal_runs(
            terminal_run_ttl_seconds=3_600,
            batch_size=2,
        )
        assert first == {
            "removed_run_count": 2,
            "cleaned_completed_run_count": 0,
        }
        assert sum(repository.get_run(run_id=run_id) is not None for run_id in run_ids) == 1

        second = repository.reconcile_terminal_runs(
            terminal_run_ttl_seconds=3_600,
            batch_size=2,
        )
        assert second == {
            "removed_run_count": 1,
            "cleaned_completed_run_count": 0,
        }
        assert all(repository.get_run(run_id=run_id) is None for run_id in run_ids)
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_reconcile_keeps_row_problem_list_for_finished_batch():
    """暂存清理只能删暂存态，不能删「问题清单」（用户口径 2026-09-21）。

    被跳过的行级问题数据是面向用户的运行记录（数据同步记录 → 问题清单），
    清理 completed 运行的 checkpoints/objects 时必须保留 pipeline_failures。
    """

    from app.pipeline.mapping_ir import RowFailure
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        with runtime.connection() as connection:
            record_id = int(connection.execute(
                """
                insert into manual_export_records
                (project_id,namespace,status,created_at,updated_at)
                values (42,'problem-list','completed',now(),now())
                returning id
                """
            ).fetchone()["id"])
        run_id = f"manual-export-{record_id}"
        repository.create_run(
            run_id=run_id,
            project_id=42,
            release_batch_id=None,
            plan_id="problem-list-plan",
            plan_checksum="e" * 64,
        )
        repository.stage_row(
            run_id=run_id,
            scan_id="customers",
            row_index=1,
            output=RowOutput(
                objects=[_object({"customerid": "C-1"})],
                failures=[
                    RowFailure(
                        code="mapping_conversion_error",
                        message="值 '企业' 无法转换为integer",
                        datasource_id=7,
                        table_name="customers",
                        row_index=2,
                        field_name="approved_funding",
                    )
                ],
            ),
        )
        repository.set_run_status(run_id=run_id, status="completed")

        summary = repository.reconcile_terminal_runs()

        assert summary["cleaned_completed_run_count"] == 1
        assert list(repository.iter_objects(run_id=run_id)) == []
        # 问题清单明细仍在，前端「数据同步记录 → 问题清单」还能逐行展示
        failures = repository.list_row_failures(run_id=run_id, limit=10)
        assert [(item["row_index"], item["code"]) for item in failures] == [
            (2, "mapping_conversion_error"),
        ]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_staging_reconcile_retains_recent_failed_run_until_ttl():
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        with runtime.connection() as connection:
            record_id = int(connection.execute(
                """
                insert into manual_export_records
                (project_id,namespace,status,created_at,updated_at)
                values (42,'stalled-parent','running',now(),now())
                returning id
                """
            ).fetchone()["id"])
        run_id = f"manual-export-{record_id}"
        repository.create_run(
            run_id=run_id,
            project_id=42,
            release_batch_id=None,
            plan_id="orphan-plan",
            plan_checksum="f" * 64,
        )
        repository.stage_row(
            run_id=run_id,
            scan_id="customers",
            row_index=1,
            output=RowOutput(objects=[_object({"customerid": "orphan"})]),
        )
        repository.set_run_status(run_id=run_id, status="failed")

        repository.reconcile_terminal_runs(stale_failed_run_ttl_seconds=3_600)
        assert repository.get_run(run_id=run_id) is not None

        with runtime.connection() as connection:
            connection.execute(
                """
                update pipeline_runs
                set updated_at=now() - interval '2 hours'
                where run_id=?
                """,
                (run_id,),
            )

        assert repository.reconcile_terminal_runs(
            stale_failed_run_ttl_seconds=3_600,
        ) == {
            "removed_run_count": 1,
            "cleaned_completed_run_count": 0,
        }
        assert repository.get_run(run_id=run_id) is None
    finally:
        runtime.drop_schema()
        runtime.close()

def test_iter_object_changes_tracks_new_and_merged_objects():
    """微批直写依赖 updated_at 水位：新增对象要读到，后续批次合并同一对象要再读到。"""

    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(
            run_id="run-delta",
            project_id=42,
            release_batch_id=101,
            plan_id="dsp-plan",
            plan_checksum="b" * 64,
        )
        repository.stage_row(
            run_id="run-delta",
            scan_id="scan-customers",
            row_index=1,
            output=RowOutput(objects=[_object({"name": "Ada"})]),
        )

        first = list(repository.iter_object_changes(run_id="run-delta"))
        assert [(item["class_name"], item["object_id"]) for item in first] == [
            ("Customer", "sales_Customer:C-1")
        ]
        assert first[0]["values"] == {"name": "Ada"}
        watermark = (
            first[0]["updated_at"],
            first[0]["class_name"],
            first[0]["object_id"],
        )
        assert list(repository.iter_object_changes(
            run_id="run-delta", after_key=watermark
        )) == []

        # 第二批合并同一对象（补字段）后必须再次出现在水位之后，且带合并后的最终值。
        repository.stage_row(
            run_id="run-delta",
            scan_id="scan-customers",
            row_index=2,
            output=RowOutput(objects=[_object({"email": "ada@example.com"}, row_index=2)]),
        )
        changes = list(repository.iter_object_changes(
            run_id="run-delta", after_key=watermark
        ))
        assert len(changes) == 1
        assert changes[0]["values"] == {
            "name": "Ada",
            "email": "ada@example.com",
        }
        # 同一事务里的多对象拥有相同时间戳；分页不能漏掉后续同时间戳对象。
        repository.stage_rows(run_id='run-delta', scan_id='scan-customers', rows=[
            (index, RowOutput(objects=[_object({'name': str(index)}, row_index=index,
                                              object_id=f'sales_Customer:C-{index}')]))
            for index in range(3, 8)
        ])
        paged = list(repository.iter_object_changes(run_id='run-delta', batch_size=1,
            after_key=(changes[0]['updated_at'], changes[0]['class_name'], changes[0]['object_id'])))
        assert [record['object_id'] for record in paged] == [f'sales_Customer:C-{i}' for i in range(3, 8)]
    finally:
        runtime.drop_schema()
        runtime.close()
