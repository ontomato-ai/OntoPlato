from services.ontology_governance_v2 import review_ontology_governance


def _documented_class(name: str, **extra):
    return {
        "class_name": name,
        "description": f"{name}的业务定义",
        "governance_spec": {"owner": "业务负责人", "synonyms": [f"{name}别名"], "design_decisions": ["定义独立类"]},
        **extra,
    }


def test_review_reports_advisory_governance_findings_and_metrics():
    ontology = {
        "classes": [
            _documented_class("核心客户"),
            {
                "class_name": "深层类",
                "description": "",
                "parent_class": "中间类",
                "properties": [
                    {"name": "flag", "alias": "是否在编", "description": "是否在编"},
                    {"name": "count", "alias": "下属人数", "description": "人数", "derivation": {"expression": "count()"}},
                ] + [
                    {"name": f"a{i}", "alias": f"属性{i}", "description": "属性"}
                    for i in range(34)
                ],
            },
            _documented_class("中间类", parent_class="上层类"),
            _documented_class("上层类", parent_class="顶层类"),
            _documented_class("顶层类"),
        ],
        "relationships": [
            {"predicate_zh": "相关", "description": "", "governance_spec": {}},
        ],
    }
    report = review_ontology_governance(ontology)
    codes = {item["code"] for item in report["findings"]}
    assert report["advisory_only"] is True
    assert {"description_missing", "owner_missing", "synonyms_missing"} <= codes
    assert "inheritance_depth_over_2" in codes
    assert "attribute_count_over_35" in codes
    assert "boolean_question_naming" in codes
    assert "derived_attribute_unregistered" in codes
    assert "generic_relationship_name" in codes
    assert report["metrics"]["max_inheritance_depth"] == 3
    assert report["metrics"]["attribute_count_over_20_objects"] == 1
    # All findings are advisory and never block.
    assert all(item["severity"] == "advisory" for item in report["findings"])


def test_review_empty_and_none_ontology_are_safe():
    assert review_ontology_governance(None)["summary"]["classes"] == 0
    assert review_ontology_governance({})["findings"] == []


def test_unified_validation_report_exposes_v2_governance_without_changing_validity():
    from utils.validators.ontology_checker import OntologyChecker

    report = OntologyChecker().get_validation_report({
        "classes": [{"class_name": "Customer", "description": "客户", "properties": []}],
        "relationships": [],
    })
    assert report["governance_v2"]["advisory_only"] is True
    assert report["governance_v2"]["summary"]["classes"] == 1
    assert report["governance_v2"]["findings"]
    # Governance findings are advisory and must never turn the report into a hard failure.
    assert report["is_valid"] is True
