"""Frozen legacy semantic skip receipts must not block the first sync baseline."""
from app.publication.quality import build_execution_skip_scope, data_sync_skip_receipts


def _plan():
    return {
        "ontology": {
            "classes": [],
            "relationships": [
                {"relationship_key": "semantic_rel", "from_class": "a", "to_class": "b",
                 "materialization_mode": "semantic_only",
                 "relationship_definition": {"realization": "semantic_only"}},
                {"relationship_key": "deferred_rel", "from_class": "a", "to_class": "b",
                 "materialization_mode": "deferred"},
                {"relationship_key": "definition_deferred_rel", "from_class": "a", "to_class": "b",
                 "relationship_definition": {"realization": "deferred"}},
                {"relationship_key": "pending_rel", "from_class": "a", "to_class": "b",
                 "materialization_mode": "source_backed",
                 "relationship_definition": {"realization": "materialize"}},
            ],
        },
        "quality_policy": {
            "data_sync_skips": [
                {"level": "relationship", "relationship_key": "semantic_rel",
                 "code": "relationship_semantic_only", "message": "该关系仅用于语义建模。"},
                {"level": "relationship", "relationship_key": "deferred_rel",
                 "code": "relationship_materialization_deferred", "message": "暂缓物化。"},
                {"level": "relationship", "relationship_key": "definition_deferred_rel",
                 "code": "relationship_materialization_deferred", "message": "暂缓物化。"},
                {"level": "relationship", "relationship_key": "pending_rel",
                 "code": "relationship_definition_binding_pending", "message": "关系绑定待完成。"},
            ]
        },
    }


def test_semantic_and_deferred_receipts_are_filtered_but_pending_relation_is_kept():
    receipts = data_sync_skip_receipts(_plan())
    keys = {item.get("relationship_key") for item in receipts if item.get("level") == "relationship"}
    assert keys == {"pending_rel"}
    assert build_execution_skip_scope(receipts)["relationships"] == ["pending_rel"]


def test_only_semantic_relationships_leave_skip_scope_empty():
    plan = _plan()
    plan["quality_policy"]["data_sync_skips"] = [
        item for item in plan["quality_policy"]["data_sync_skips"]
        if item["relationship_key"] != "pending_rel"
    ]
    receipts = data_sync_skip_receipts(plan)
    assert not any(item.get("level") == "relationship" for item in receipts)
    assert build_execution_skip_scope(receipts)["relationships"] == []


def test_unrelated_skips_are_not_removed():
    plan = _plan()
    plan["quality_policy"]["data_sync_skips"].append({
        "level": "attribute", "mapping_definition_id": "map-feeder-voltage",
        "code": "mapping_conflict", "message": "字段映射冲突。",
    })
    receipts = data_sync_skip_receipts(plan)
    assert [(item["level"], item["code"]) for item in receipts] == [
        ("relationship", "relationship_definition_binding_pending"),
        ("attribute", "mapping_conflict"),
    ]
