import pytest

from app.targets.sql.identifiers import safe_identifier
from app.targets.sql.model import compile_sql_target_model, relation_rid_column, relation_fk_name


def one_to_many_plan():
    return {
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "Customer", "class_name": "Customer", "name_zh": "客户", "attributes": [{"field_name": "name", "name_zh": "名称", "data_type": "string"}]},
                {"entity_key": "Order", "class_name": "Order", "name_zh": "订单", "attributes": [{"field_name": "amount", "data_type": "decimal"}]},
            ],
            "relationships": [{"relationship_key": "customer_places_order", "from_class": "Customer", "to_class": "Order", "cardinality": "one_to_many", "predicate_zh": "下单", "edge_name": "places", "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}]}],
        }
    }


def test_publication_plan_compiles_object_tables_and_foreign_keys():
    model = compile_sql_target_model(one_to_many_plan())

    assert model.tables["customer"].primary_key == ("object_id",)
    assert model.tables["order"].foreign_keys[0].column == relation_rid_column("customer_places_order")
    assert model.tables["order"].foreign_keys[0].target == ("customer", "object_id")
    assert model.tables["order"].columns[relation_rid_column("customer_places_order")].comment == "下单 / places"


def test_many_to_many_compiles_only_minimal_link_table():
    plan = one_to_many_plan()
    plan["ontology"]["classes"].append({"entity_key": "Product", "class_name": "Product"})
    plan["ontology"]["relationships"] = [{"relationship_key": "order_contains_product", "from_class": "Order", "to_class": "Product", "cardinality": "many_to_many", "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}]}]

    link = compile_sql_target_model(plan).tables["order_product_link"]

    assert link.primary_key == ("order_id", "product_id")
    assert set(link.columns) == {"order_id", "product_id"}
    assert len(link.foreign_keys) == 2


def test_identifiers_reject_sql_injection_and_normalize_camel_case():
    assert safe_identifier("PaperTradeRecord") == "paper_trade_record"
    with pytest.raises(ValueError):
        safe_identifier("orders;drop table users")


def test_model_emits_ai_discoverable_ontology_metadata_rows():
    model = compile_sql_target_model(one_to_many_plan())

    assert model.metadata_rows["_datagov_ontology_classes"][0][0] == "customer"
    assert any(key == "order.amount" for key, _ in model.metadata_rows["_datagov_ontology_fields"])
    assert any(key == relation_fk_name("customer_places_order") for key, _ in model.metadata_rows["_datagov_ontology_relations"])
    assert model.metadata_rows["_datagov_ontology_publications"]


def test_relation_owner_follows_materialization_driver_for_high_fanout_safety():
    plan = {
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "Order", "class_name": "Order"},
                {"entity_key": "Customer", "class_name": "Customer"},
            ],
            "relationships": [{
                "relationship_key": "order_belongs_customer",
                "from_class": "Order",
                "to_class": "Customer",
                "materialization_mode": "source_backed",
                "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
                "relationship_rule": {
                    "materialization_driver": {"side": "from", "table": "Order"},
                },
            }],
        }
    }
    model = compile_sql_target_model(plan)
    # 驱动行在 Order：外键必须落 Order，不能落到 Customer，
    # 否则一个 Customer 被百万 Order 扇出时会反复 UPDATE 同一行。
    assert model.tables["order"].foreign_keys[0].column == relation_rid_column("order_belongs_customer")
    assert model.tables["order"].foreign_keys[0].target == ("customer", "object_id")
    assert model.tables["customer"].foreign_keys == []
