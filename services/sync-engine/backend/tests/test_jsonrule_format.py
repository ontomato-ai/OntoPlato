from copy import deepcopy

import httpx
import pytest
from fastapi import HTTPException

from app import main
from app.targets.sql.relational_jsonrule import build_relational_jsonrule
from test_smartqa_jsonrule import publication_context


@pytest.fixture
def ontology():
    return {
        "ontology_id": 42,
        "description": "客户与组织",
        "classes": [
            {"entity_key": "customer", "class_name": "customer", "class_alias": "客户",
             "attributes": [{"field_name": "name", "alias": "姓名", "canonical_type": "string"}]},
            {"entity_key": "organization", "class_name": "organization", "class_alias": "组织",
             "attributes": [{"field_name": "name", "alias": "名称", "canonical_type": "string"}]},
        ],
        "relationships": [{
            "relationship_key": "customer_belongs_to_organization",
            "edge_name": "belongs_to", "from_class": "customer", "to_class": "organization",
            "cardinality": "many_to_one", "description": "客户所属组织",
            "materialization_mode": "source_backed", "materialization_status": "validated",
            "relationship_rule": {"materialization_driver": {"table": "customers"}},
            "evidence_refs": [{
                "evidence_type": "relationship_source_validation",
                "contract": "relationship_source_validation/v2",
                "status": "validated",
                "relation_fetch": {"available": True, "endpoint_presence_verified": True},
            }],
        }],
    }


@pytest.fixture
def targets(monkeypatch):
    target = {"id": 8, "name": "问数", "target_type": "smart_qa", "endpoint": "http://qa"}
    monkeypatch.setattr(main, "get_namespace_row", lambda *_: {"id": 5, "name": "demo"})
    monkeypatch.setattr(main, "get_project_smartqa_target", lambda *_: target)
    return target


@pytest.mark.asyncio
@pytest.mark.parametrize("jsonrule_format", ["standard", "passthrough"])
@pytest.mark.parametrize("published", [False, True])
async def test_format_projects_the_whole_ontology_contract(ontology, targets, jsonrule_format, published):
    inputs = {"ontology_snapshot": ontology}
    if published:
        inputs = {"publication_plan": publication_context(
            "demo", ontology["classes"], ontology["relationships"], project_id=42,
        )["resources"]["publication_plan"]}
    preview = await main.resolve_smartqa_jsonrule_preview(
        project_id=42, namespace_id=5, jsonrule_format=jsonrule_format, **inputs,
    )
    assert preview["jsonrule_format"] == jsonrule_format
    assert preview["source_kind"] == "ontology"
    if jsonrule_format == "passthrough":
        expected, summary = build_relational_jsonrule(
            inputs["publication_plan"]["ontology"] if published else ontology,
        )
        assert preview["jsonrule"] == expected
        assert preview["summary"] == summary
        relation = next(iter(preview["jsonrule"]["relationshipDefs"].values()))
        if relation.get("fromField"):
            from app.targets.sql.model import relation_rid_column
            assert relation["fromField"] == relation_rid_column("customer_belongs_to_organization")
            assert relation["toField"] == "object_id"
        assert "relationType" not in relation
    else:
        assert preview["jsonrule"]["classList"] == ["/demo/customer", "/demo/organization"]
        assert all("relationType" in rel for rel in preview["jsonrule"]["relationshipDefs"].values())
        assert all(set(rel) == {"fromClass", "toClass", "relationType", "desc", "relationshipKey", "predicate"} for rel in preview["jsonrule"]["relationshipDefs"].values())
        assert preview["summary"]["relationship_cardinalities"] == {
            "customer_belongs_to_organization": "many_to_one",
        }
    assert preview["text_content"] == main.json.dumps(preview["jsonrule"], ensure_ascii=False, indent=2)


@pytest.mark.asyncio
async def test_standard_ontomap_keeps_distinct_many_to_many_and_self_relationships(ontology, targets):
    ontology["classes"].append({
        "entity_key": "customer_link_fact",
        "class_name": "customer_link_fact",
        "class_alias": "客户关联事实",
        "attributes": [{"field_name": "started_at", "alias": "生效时间", "canonical_type": "datetime"}],
    })
    ontology["relationships"] = [
        {"relationship_key": "customer_knows_customer", "edge_name": "knows", "relation_alias": "认识", "from_class": "customer", "to_class": "customer", "cardinality": "many_to_many", "description": "客户间的认识关系"},
        {"relationship_key": "customer_refers_customer", "edge_name": "refers", "relation_alias": "推荐", "from_class": "customer", "to_class": "customer", "cardinality": "many_to_many", "description": "客户间的推荐关系"},
        {"relationship_key": "fact_links_customer", "edge_name": "links_customer", "relation_alias": "关联客户", "from_class": "customer_link_fact", "to_class": "customer", "cardinality": "many_to_many", "description": "承载业务事实的客户关联"},
    ]

    preview = await main.resolve_smartqa_jsonrule_preview(
        project_id=42, namespace_id=5, jsonrule_format="standard", ontology_snapshot=ontology,
    )

    jsonrule = preview["jsonrule"]
    assert len(jsonrule["relationshipDefs"]) == 3
    assert jsonrule["classList"] == ["/demo/customer", "/demo/organization", "/demo/customer_link_fact"]
    assert all(set(item) == {"fromClass", "toClass", "relationType", "desc", "relationshipKey", "predicate"} for item in jsonrule["relationshipDefs"].values())
    assert preview["summary"]["relationship_cardinalities"] == {
        "customer_knows_customer": "many_to_many",
        "customer_refers_customer": "many_to_many",
        "fact_links_customer": "many_to_many",
    }
    assert any(attr["name"] == "started_at" for cls in jsonrule["classDefs"] if cls["name"] == "/demo/customer_link_fact" for attr in cls["attrs"])


@pytest.mark.asyncio
@pytest.mark.parametrize("jsonrule_format", ["standard", "passthrough"])
async def test_snapshot_preview_needs_no_source_mapping_data_or_identity(monkeypatch, ontology, jsonrule_format):
    async def forbidden_hydrate(*_args, **_kwargs):
        raise AssertionError("structure-only preview must not hydrate publication data")

    monkeypatch.setattr(main, "hydrate_runtime_context", forbidden_hydrate)

    async def current_snapshot(*_args, **_kwargs):
        return ontology

    monkeypatch.setattr(main, "fetch_current_ontology_snapshot", current_snapshot)
    monkeypatch.setattr(main, "get_project_smartqa_target", lambda *_args, **_kwargs: None)
    request = httpx.Request("GET", "http://test/api/v1/application/ontology-sync/jsonrule/preview")

    preview_response = await main.jsonrule_preview(
        project_id=42, request=request, jsonrule_format=jsonrule_format,
    )
    preview = preview_response.data

    assert preview["draft_based"] is True
    assert preview["jsonrule_format"] == jsonrule_format
    assert preview["summary"]["class_count"] == 2
    assert preview["jsonrule"]["classDefs"]

    def missing_target(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="no target")

    monkeypatch.setattr(main, "get_project_smartqa_target", missing_target)
    with pytest.raises(HTTPException) as exc_info:
        await main.resolve_smartqa_jsonrule_preview(
            project_id=42,
            require_target=True,
            ontology_snapshot=ontology,
            jsonrule_format=jsonrule_format,
        )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested_format", "data_target_type", "expected_format"),
    [
        ("standard", "postgresql", "standard"),
        ("passthrough", "m3", "passthrough"),
        (None, "postgresql", "passthrough"),
        (None, "m3", "standard"),
    ],
)
async def test_preview_and_push_use_the_same_selected_format(
    monkeypatch, ontology, targets, requested_format, data_target_type, expected_format,
):
    captured = {"require_published": []}

    async def inputs(*args, **kwargs):
        captured["require_published"].append(kwargs.get("require_published"))
        return None, ontology

    async def target(*args, **kwargs):
        return targets

    async def sync(_target, jsonrule):
        captured["jsonrule"] = deepcopy(jsonrule)
        return {"schema_response": {}, "data_permission_report": {"status": "completed", "counts": {}}}

    def record(**kwargs):
        captured["record"] = kwargs
        return {"id": 1}

    monkeypatch.setattr(main, "resolve_jsonrule_ontology_inputs", inputs)
    monkeypatch.setattr(main, "resolve_smartqa_target_for_sync", target)
    monkeypatch.setattr(main, "sync_jsonrule_to_smartqa", sync)
    monkeypatch.setattr(main, "record_jsonrule_sync_result", record)
    monkeypatch.setattr(main, "get_target_detail", lambda *_: targets)
    monkeypatch.setattr(
        main, "local_active_targets",
        lambda _project_id: [targets, {"id": 9, "target_type": data_target_type}],
    )
    request = httpx.Request("POST", "http://test/api/v1/application/ontology-sync/jsonrule/run")
    params = {"namespace_id": 5, "target_id": 8}
    if requested_format is not None:
        params["jsonrule_format"] = requested_format
    preview = await main.jsonrule_preview(42, request, **params)
    result = await main.jsonrule_run(42, request, **params)
    assert captured["jsonrule"] == preview.data["jsonrule"]
    assert captured["require_published"] == [False, False]
    assert captured["record"]["jsonrule_format"] == expected_format
    assert result.data["jsonrule_format"] == expected_format
    expected_classes = (
        ["customer", "organization"]
        if expected_format == "passthrough"
        else ["/demo/customer", "/demo/organization"]
    )
    assert captured["jsonrule"]["classList"] == expected_classes


@pytest.mark.asyncio
async def test_unknown_format_is_rejected_before_generating_or_pushing():
    with pytest.raises(HTTPException) as exc_info:
        await main.resolve_smartqa_jsonrule_preview(project_id=42, jsonrule_format="unknown")
    assert exc_info.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("jsonrule_format", ["standard", "passthrough"])
async def test_structure_formats_keep_relationships_without_materialization_evidence(ontology, targets, jsonrule_format):
    from app.publication.contracts import recompute_publication_plan_checksum

    ontology["relationships"][0]["materialization_status"] = "failed"
    plan = publication_context(
        "demo", ontology["classes"], ontology["relationships"], project_id=42,
    )["resources"]["publication_plan"]
    plan["waived_blocker_tokens"] = ["relationship:customer_belongs_to_organization"]
    recompute_publication_plan_checksum(plan)
    preview = await main.resolve_smartqa_jsonrule_preview(
        project_id=42, namespace_id=5, publication_plan=plan, jsonrule_format=jsonrule_format,
    )
    assert preview["jsonrule"]["relationshipDefs"]
