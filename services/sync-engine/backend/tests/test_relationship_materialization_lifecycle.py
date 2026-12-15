import pytest


def _plan():
    return {
        "ontology": {
            "publish_namespace": "demo",
            "classes": [
                {"class_name": "Order"},
                {"class_name": "Customer"},
            ],
            "relationships": [
                {
                    "relationship_key": "semantic_order_customer",
                    "edge_name": "belongsTo",
                    "from_class": "Order",
                    "to_class": "Customer",
                    "materialization_mode": "semantic_only",
                    "materialization_status": "not_required",
                },
                {
                    "relationship_key": "materialized_order_customer",
                    "edge_name": "shipsTo",
                    "from_class": "Order",
                    "to_class": "Customer",
                    "materialization_mode": "source_backed",
                    "materialization_status": "validated",
                    "relationship_rule": {
                        "materialization_driver": {"table": "orders"},
                    },
                },
            ],
        }
    }


def test_m3_contract_only_declares_validated_source_backed_relations():
    from app.targets.m3.mql import M3MQLContract

    contract = M3MQLContract(_plan())

    assert set(contract.relations) == {"materialized_order_customer"}
    assert all("semantic_order_customer" not in statement for statement in contract.schema_statements())


def test_sql_target_model_omits_semantic_only_relation_shape():
    from app.targets.sql.model import compile_sql_target_model

    model = compile_sql_target_model(_plan())

    assert not any("semantic_order_customer" in key for key in model.tables)


def test_m3_contract_rejects_pending_source_backed_relation():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    pending = plan["ontology"]["relationships"][1]
    pending["materialization_status"] = "pending"

    with pytest.raises(ValueError, match="物化状态"):
        M3MQLContract(plan)

