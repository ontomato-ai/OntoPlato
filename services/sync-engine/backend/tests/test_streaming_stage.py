import pytest

from app.pipeline.mapping_ir import (
    ObjectRecord,
    RelationQualityRecord,
    RelationRecord,
    RowFailure,
    RowOutput,
)
from app.pipeline.streaming_stage import (
    StreamingStage,
    StreamingStageOverflow,
    StreamingStageRepository,
)


def _object(class_name, object_id, values, row_index=1, **kwargs):
    return ObjectRecord(
        class_name=class_name,
        object_id=object_id,
        values=values,
        datasource_id=kwargs.get("datasource_id", 7),
        table_name=kwargs.get("table_name", "t"),
        row_index=row_index,
    )


def _relation(relationship_key, from_class, to_class, from_id, to_id, row_index=1):
    return RelationRecord(
        relationship_key=relationship_key,
        edge_name=relationship_key,
        from_class=from_class,
        to_class=to_class,
        from_id=from_id,
        to_id=to_id,
        datasource_id=7,
        table_name="t",
        row_index=row_index,
    )


def _output(objects=None, relations=None, relation_quality=None, failures=None):
    return RowOutput(
        objects=objects or [],
        relations=relations or [],
        relation_quality=relation_quality or [],
        failures=failures or [],
    )


def test_dedup_identical_object_emitted_once():
    store = StreamingStage(max_objects=100, max_relations=100)
    store.stage_rows(
        run_id="r",
        scan_id="s",
        rows=[
            (1, _output(objects=[_object("Customer", "C-1", {"name": "Ada"})])),
            (2, _output(objects=[_object("Customer", "C-1", {"name": "Ada"})])),
        ],
    )
    assert store.ready_object_count == 1
    assert store.conflict_object_count == 0
    assert list(store.iter_objects())[0]["values"] == {"name": "Ada"}


def test_conflicting_object_marked_and_excluded():
    store = StreamingStage(max_objects=100, max_relations=100)
    store.stage_rows(
        run_id="r",
        scan_id="s",
        rows=[
            (1, _output(objects=[_object("Customer", "C-1", {"name": "Ada"})])),
            (2, _output(objects=[_object("Customer", "C-1", {"name": "Bob"})])),
        ],
    )
    assert store.conflict_object_count == 1
    assert list(store.iter_objects()) == []
    assert store.quality_filter_summary()["excluded_object_count"] == 1


def test_relation_orphan_endpoint_excluded():
    store = StreamingStage(max_objects=100, max_relations=100)
    store.stage_rows(
        run_id="r",
        scan_id="s",
        rows=[
            (
                1,
                _output(
                    objects=[_object("Customer", "C-1", {"name": "Ada"})],
                    relations=[_relation("r1", "Customer", "Order", "C-1", "O-9")],
                ),
            ),
        ],
    )
    assert list(store.iter_relations()) == []
    assert store.prepare_relation_endpoints()["excluded_object_reference_count"] == 1


def test_relation_ready_endpoint_included():
    store = StreamingStage(max_objects=100, max_relations=100)
    store.stage_rows(
        run_id="r",
        scan_id="s",
        rows=[
            (
                1,
                _output(
                    objects=[
                        _object("Customer", "C-1", {"name": "Ada"}),
                        _object("Order", "O-1", {"amount": 5}),
                    ],
                    relations=[_relation("r1", "Customer", "Order", "C-1", "O-1")],
                ),
            ),
        ],
    )
    relations = list(store.iter_relations())
    assert len(relations) == 1
    assert relations[0]["from_id"] == "C-1"
    assert store.prepare_relation_endpoints()["publishable_relation_count"] == 1


def test_cardinality_preflight_ignores_exact_duplicates_and_orphans():
    store = StreamingStage(max_objects=100, max_relations=100)
    repository = StreamingStageRepository(object(), store)
    first = _relation("r1", "Customer", "Order", "C-1", "O-1")
    orphan = _relation("r1", "Customer", "Order", "C-1", "O-9")
    conflict = _relation("r1", "Customer", "Order", "C-1", "O-2")
    store.stage_rows(run_id="r", scan_id="s", rows=[(1, _output(
        objects=[_object("Customer", "C-1", {}), _object("Order", "O-1", {})],
        relations=[first, orphan],
    ))])
    store.stage_rows(run_id="r", scan_id="s", rows=[(2, _output(relations=[first]))])
    assert len(list(store.iter_relations())) == 1
    assert repository.relation_cardinality_conflicts(run_id="r", constraints={"r1": ("from",)}) == (0, [])
    store.stage_rows(run_id="r", scan_id="s", rows=[(3, _output(
        objects=[_object("Order", "O-2", {})], relations=[conflict],
    ))])
    assert repository.relation_cardinality_conflicts(run_id="r", constraints={"r1": ("from",)}) == (1, [{
        "relationship_key": "r1", "constrained_side": "from", "object_id": "C-1",
        "first_peer_id": "O-1", "last_peer_id": "O-2",
    }])


def test_overflow_raises():
    store = StreamingStage(max_objects=1, max_relations=100)
    with pytest.raises(StreamingStageOverflow):
        store.stage_rows(
            run_id="r",
            scan_id="s",
            rows=[
                (1, _output(objects=[_object("Customer", "C-1", {"name": "Ada"})])),
                (2, _output(objects=[_object("Customer", "C-2", {"name": "Bob"})])),
            ],
        )


def test_failure_collected():
    store = StreamingStage(max_objects=100, max_relations=100)
    store.stage_rows(
        run_id="r",
        scan_id="s",
        rows=[
            (
                1,
                _output(
                    objects=[_object("Customer", "C-1", {"name": "Ada"})],
                    failures=[RowFailure(
                        code="mapping_conversion_error",
                        message="bad value",
                        datasource_id=7,
                        table_name="t",
                        row_index=1,
                    )],
                ),
            ),
        ],
    )
    assert store.row_failure_count() == 1
    failures = store.list_row_failures()
    assert failures[0]["code"] == "mapping_conversion_error"
    assert failures[0]["scan_id"] == "s"


def test_relation_quality_summary():
    store = StreamingStage(max_objects=100, max_relations=100)
    store.stage_rows(
        run_id="r",
        scan_id="s",
        rows=[
            (
                1,
                _output(
                    objects=[_object("Customer", "C-1", {"name": "Ada"})],
                    relation_quality=[RelationQualityRecord(
                        relationship_key="r1",
                        datasource_id=7,
                        table_name="t",
                        row_index=1,
                        driver_row_count=10,
                        blank_join_count=1,
                        unmatched_join_count=2,
                        endpoint_id_failure_count=0,
                        materialized_relation_count=7,
                        required=True,
                        scan_scope="full",
                    )],
                ),
            ),
        ],
    )
    summary = store.relationship_quality_summary()
    assert len(summary) == 1
    assert summary[0]["driver_row_count"] == 10
    assert summary[0]["unmatched_join_count"] == 2


def test_repository_routes_big_methods_to_store():
    store = StreamingStage(max_objects=100, max_relations=100)
    delegate = _StubRepository()
    repo = StreamingStageRepository(delegate, store)
    store.stage_rows(
        run_id="r",
        scan_id="s",
        rows=[(1, _output(objects=[_object("Customer", "C-1", {"name": "Ada"})]))],
    )
    assert repo.quality_filter_summary(run_id="r")["excluded_object_count"] == 0
    assert list(repo.iter_objects(run_id="r"))[0]["object_id"] == "C-1"
    # 小方法委托给 Postgres 仓库
    repo.create_run(
        run_id="r2",
        project_id=1,
        release_batch_id=None,
        plan_id="p",
        plan_checksum="c",
    )
    assert delegate.created == ["r2"]


class _StubRepository:
    def __init__(self):
        self.created = []

    def create_run(self, *, run_id, **kwargs):
        self.created.append(run_id)

    def delete_run(self, *, run_id):
        pass
