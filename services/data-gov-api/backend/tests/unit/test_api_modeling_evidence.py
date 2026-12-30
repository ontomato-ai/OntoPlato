from types import SimpleNamespace

from services.api_sources.modeling_evidence import api_identity, binding_keys, sample_evidence


def test_declared_keys_are_not_guessed_or_truncated():
    columns = [{"name": "rowid"}, {"name": "tenant"}]
    assert binding_keys({"primary_key": "rowid"}, columns) == ["rowid"]
    assert binding_keys({"identity_field": "rowid"}, columns) == ["rowid"]
    assert binding_keys({"primary_key": ["tenant", "rowid"]}, columns) == ["tenant", "rowid"]
    assert not binding_keys({"primary_key": ["tenant", "unknown"]}, columns)
    assert not binding_keys({}, columns)


def test_restore_historical_identity_read_only():
    schema = SimpleNamespace(table_name="visit", columns=[{"name": "rowid"}], primary_key=["id"])
    assert api_identity(schema, {"primary_key": "rowid"}, {})["fields"] == ["rowid"]
    assert schema.primary_key == ["id"]
    assert api_identity(schema, {"primary_key": "rowid"},
                        {"quality_identity_check_exclusions": {"visit": {"excluded": True}}})["excluded"]


def test_observations_are_not_raw_values_or_invented_edges():
    snapshot = {"sample_rows": [{"rowId": "private", "a": []}, {"rowid": "private", "a": None}, {}]}
    cols = [{"name": "rowid", "source_key": "rowId"}, {"name": "a", "value_binding": {"key_path": "[*].key"}},
            {"name": "rel", "source_type": "Relation", "metadata": {"raw": {"dataSource": "order"}}},
            {"name": "x", "source_type": "Relation", "metadata": {"raw": {"dataSource": "external"}}}]
    facts = sample_evidence(snapshot, cols, {"order"})
    assert facts["sampleRows"] == 3
    key, array = facts["observedFields"]
    assert key["present"] == 2 and key["distinct"] == 1
    assert array["emptyArrays"] == 1 and array["nulls"] == 1 and array["populated"] == 0
    assert array["keyPath"] == "[*].key"
    assert facts["declaredLinks"] == [{"field": "rel", "targetResource": "order"}]
    assert "private" not in str(facts)


def test_multivalue_samples_do_not_look_like_single_select():
    column = {"name": "a", "value_binding": {"key_path": "[*].key"}}
    snapshot = {"sample_rows": [{"a": [{"key": "A"}, {"key": "B"}]}, {"a": []}, {"a": [{}]}]}
    field = sample_evidence(snapshot, [column], set())["observedFields"][0]
    assert field["maxItems"] == 2 and field["arrayRows"] == 3
    assert field["maxKeysPerRow"] == 2 and field["rowsWithKeys"] == 1


def test_compiled_native_identity_is_not_a_missing_legacy_strategy():
    from services.ontology_identity_compatibility import prepare_platform_identity
    from services.ontology_workbench_quality import _identity_rule_is_ready

    rule = prepare_platform_identity({"datasource_id": 3, "primary_source_table": "orders",
                                      "source_key_fields": ["rowid"]}, "objtype_" + "a" * 32)
    assert _identity_rule_is_ready(rule)
    for changes in ({"source_key_fields": ["other"]}, {"id_expression": "not-compiled"},
                    {"object_type_uid": "wrong"}, {"strategy": "identity_unresolved"},
                    {"needs_confirmation": True}, {"object_id_algorithm": ""}):
        assert not _identity_rule_is_ready({**rule, **changes})
