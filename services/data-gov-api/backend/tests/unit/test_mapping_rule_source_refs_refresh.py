from types import SimpleNamespace

from app.services.ontology_mapping_service import ontology_mapping_service


def _version(source_field="feeder_code", *, datasource_id=805, table_name="feeder"):
    return SimpleNamespace(
        mapping_type="direct",
        ir_snapshot={"mapping_ir": {
            "mapping_type": "direct",
            "source_refs": [{"datasource_id": datasource_id, "table_name": table_name,
                             "field_name": source_field}],
            "target_ref": {
                "entity_key": "feeder", "attribute_key": "feeder_code",
                "field_name": "feeder_code", "canonical_type": "string",
            },
            "execution_plan": [],
        }},
    )


def _refresh(version, expected, *, mapping_type="direct"):
    return ontology_mapping_service._rule_canvas_needs_refresh(
        version,
        mapping_type=mapping_type,
        target={"class_name": "feeder", "attribute_name": "feeder_code",
                "target_type_final": "string", "field_name": "feeder_code"},
        expected_field_name="feeder_code",
        expected_source_refs=expected,
    )


def test_simple_rule_recompiles_when_mapping_source_field_is_renamed():
    expected = [{"datasource_id": 805, "table_name": "feeder", "field_name": "feeder_code"}]
    assert _refresh(_version("feeder_code"), expected) is False
    assert _refresh(_version("feederCode"), expected) is True
    assert _refresh(_version("feeder_code"), expected, mapping_type="type_cast") is True


def test_source_refs_comparison_uses_identity_not_optional_metadata():
    expected = [{"datasource_id": 805, "table_name": "feeder", "field_name": "feeder_code",
                 "datasource_name": "运营库"}]
    version = _version("feeder_code")
    version.ir_snapshot["mapping_ir"]["source_refs"][0]["datasource_name"] = "旧名称"
    assert _refresh(version, expected) is False
    assert _refresh(_version("feeder_code", table_name="feeder_archive"), expected) is True
    assert _refresh(_version("feeder_code", datasource_id=806), expected) is True
    assert _refresh(_version("feeder_code"), [
        {"datasource_id": "805", "table_name": "feeder", "field_name": "feeder_code"}
    ]) is False


def test_missing_expected_source_refs_keeps_legacy_predicate_behavior():
    assert _refresh(_version("feeder_code"), None) is False
    # A rule with no recorded source_refs cannot be proven unchanged against a required source.
    missing = _version("feeder_code")
    missing.ir_snapshot["mapping_ir"].pop("source_refs")
    assert _refresh(missing, [{"datasource_id": 805, "table_name": "feeder", "field_name": "feeder_code"}]) is True
