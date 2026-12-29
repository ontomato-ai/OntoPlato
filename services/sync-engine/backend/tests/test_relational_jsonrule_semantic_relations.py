"""Passthrough ontomap keeps semantic edges without creating physical projections."""
import hashlib
from copy import deepcopy

import pytest

from app.targets.smartqa.client import verify_jsonrule_readback
from app.targets.sql.model import compile_sql_target_model, relation_rid_column
from app.targets.sql.relational_jsonrule import build_relational_jsonrule


def _rid(key: str) -> str:
    return "rid_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _classes():
    return [
        {
            "entity_key": "feeder",
            "class_name": "feeder",
            "class_alias": "馈线",
            "attributes": [
                {"field_name": "feeder_no", "attr_key": "feeder_no", "alias": "馈线编号", "canonical_type": "string"},
            ],
        },
        {
            "entity_key": "reliability_segment",
            "class_name": "reliability_segment",
            "class_alias": "可靠性线段",
            "attributes": [
                {"field_name": "segment_no", "attr_key": "segment_no", "alias": "线段编号", "canonical_type": "string"},
            ],
        },
    ]


def _ontology(*, mode: str = "semantic_only", **relation_extra):
    relation = {
        "relationship_key": "feeder_covers_reliability_segment",
        "from_class": "feeder",
        "to_class": "reliability_segment",
        "cardinality": "many_to_one",
        "relation_alias": "覆盖",
        "materialization_mode": mode,
    }
    relation.update(relation_extra)
    return {"classes": _classes(), "relationships": [relation]}


def _attrs(jsonrule, class_name):
    cls = next(item for item in jsonrule["classDefs"] if item["name"] == class_name)
    return {item["name"]: item for item in cls["attrs"]}


def test_semantic_only_relation_is_a_fieldless_ontomap_edge():
    jsonrule, summary = build_relational_jsonrule(_ontology())

    attrs = _attrs(jsonrule, "feeder")
    rid = relation_rid_column("feeder_covers_reliability_segment")
    assert rid == _rid("feeder_covers_reliability_segment")
    assert rid not in attrs and all(not name.startswith("rid_") for name in attrs)
    assert jsonrule["relationshipDefs"] == {
        "feeder_covers_reliability_segment": {
            "fromClass": "feeder",
            "toClass": "reliability_segment",
            "desc": "覆盖",
        }
    }
    assert jsonrule["classList"] == ["feeder", "reliability_segment"]
    assert summary["relationship_count"] == 0
    assert summary["semantic_relationship_count"] == 1
    assert summary["query_relationship_count"] == 1
    assert verify_jsonrule_readback(jsonrule, deepcopy(jsonrule))["matched"]


def test_deferred_definition_has_no_foreign_key_column():
    ontology = _ontology(mode="source_backed")
    ontology["relationships"][0]["relationship_definition"] = {
        "version": "object-relationship/v1",
        "realization": "deferred",
    }

    jsonrule, summary = build_relational_jsonrule(ontology)

    assert all(not name.startswith("rid_") for name in _attrs(jsonrule, "feeder"))
    edge = jsonrule["relationshipDefs"]["feeder_covers_reliability_segment"]
    assert edge == {"fromClass": "feeder", "toClass": "reliability_segment", "desc": "覆盖"}
    assert "fromField" not in edge and "toField" not in edge
    assert summary["relationship_count"] == 0 and summary["semantic_relationship_count"] == 1


def test_materialized_relation_keeps_technical_rid_column():
    jsonrule, summary = build_relational_jsonrule(
        _ontology(mode="source_backed", materialization_status="validated")
    )

    rid = relation_rid_column("feeder_covers_reliability_segment")
    attr = _attrs(jsonrule, "feeder")[rid]
    assert attr["technical"] is True and attr["bizzKey"] is False
    assert "对象ID" not in attr["showName"] and "技术列" in attr["desc"]
    assert list(jsonrule["relationshipDefs"]) == ["feeder_covers_reliability_segment"]
    assert jsonrule["relationshipDefs"]["feeder_covers_reliability_segment"].keys() >= {"fromField", "toField"}
    assert summary["relationship_count"] == 1 and summary["semantic_relationship_count"] == 0


def test_many_to_many_semantic_relation_creates_no_link_view():
    jsonrule, summary = build_relational_jsonrule(_ontology(mode="semantic_only", cardinality="many_to_many"))

    edge = jsonrule["relationshipDefs"]["feeder_covers_reliability_segment"]
    assert "fromField" not in edge and "toField" not in edge
    assert jsonrule["classList"] == ["feeder", "reliability_segment"]
    assert summary["query_table_count"] == 2 and summary["query_relationship_count"] == 1
    assert summary["semantic_relationship_count"] == 1


@pytest.mark.parametrize("mode", ["semantic_only", "deferred"])
def test_both_non_materialized_modes_are_fieldless(mode):
    jsonrule, summary = build_relational_jsonrule(_ontology(mode=mode))
    assert all(not name.startswith("rid_") for name in _attrs(jsonrule, "feeder"))
    assert summary["semantic_relationship_count"] == 1
    assert "fromField" not in jsonrule["relationshipDefs"]["feeder_covers_reliability_segment"]


def test_mixed_relations_count_physical_and_semantic_edges_separately():
    ontology = _ontology(mode="source_backed", materialization_status="validated")
    ontology["relationships"].append({
        "relationship_key": "feeder_semantically_mentions_segment",
        "from_class": "feeder",
        "to_class": "reliability_segment",
        "cardinality": "many_to_many",
        "relation_alias": "语义提及",
        "materialization_mode": "semantic_only",
    })

    jsonrule, summary = build_relational_jsonrule(ontology)

    assert set(jsonrule["relationshipDefs"]) == {
        "feeder_covers_reliability_segment", "feeder_semantically_mentions_segment"
    }
    assert "fromField" in jsonrule["relationshipDefs"]["feeder_covers_reliability_segment"]
    assert jsonrule["relationshipDefs"]["feeder_semantically_mentions_segment"] == {
        "fromClass": "feeder", "toClass": "reliability_segment", "desc": "语义提及"
    }
    assert summary["relationship_count"] == 1
    assert summary["semantic_relationship_count"] == 1
    assert summary["query_relationship_count"] == 2


def test_sql_model_never_projects_a_semantic_placeholder_definition():
    plan = {
        "project_id": 1,
        "ontology": _ontology(mode="semantic_only", relationship_definition={
            "version": "object-relationship/v1", "realization": "deferred",
        }),
    }
    model = compile_sql_target_model(plan)
    assert all(not name.startswith("rid_") for name in model.tables["feeder"].columns)
    assert model.relations == {}


def test_duplicate_semantic_relationship_keys_are_rejected():
    ontology = _ontology()
    ontology["relationships"].append(deepcopy(ontology["relationships"][0]))
    with pytest.raises(ValueError, match="sql_query_relationship_key_collision"):
        build_relational_jsonrule(ontology)
