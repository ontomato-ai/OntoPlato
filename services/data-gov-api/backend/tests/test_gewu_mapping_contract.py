"""Run metadata planning against isolated synthetic snapshots using the standard library."""

import copy
import sys
import unittest

if __name__ == "__main__" and "--metadata-only" in sys.argv:
    # Load the real pure modules without the application package's SQLAlchemy startup imports.
    from pathlib import Path
    from types import ModuleType
    package = ModuleType("services")
    package.__path__ = [str(Path(__file__).resolve().parents[1] / "services")]
    sys.modules["services"] = package
    sys.argv.remove("--metadata-only")

from services.gewu_mapping_contract import (
    diagnose, diagnose_attribute, mapping_effect, plan_write, revision, definition_signature, canonical,
)


def fixture(mapped=34, candidates=86, missing=14):
    snapshot = {"project_id": 7, "ontology_id": 9, "scope_hash": "fixture-scope",
                "datasource_types": {12: "postgresql"}, "schemas": [],
                "attributes": [], "mappings": []}
    columns = []
    for i in range(mapped + candidates + missing):
        source = {"datasource_id": 12, "table_name": "orders", "field_name": f"field_{i}"}
        attr = {"id": i + 1, "object_key": "Order", "attribute_key": f"attr_{i:03}",
                "data_type": "varchar", "enabled": True, "identity": False, "locked": False,
                "constraints": {}, "evidence_refs": [], "sources": [source] if i < mapped + candidates else [],
                "simple_source": source if i < mapped + candidates else {}}
        snapshot["attributes"].append(attr)
        columns.append({"field_name": f"field_{i}", "aliases": [f"field_{i}"],
                        "metadata": {"name": f"field_{i}", "type": "varchar"}, "excluded": False})
    snapshot["schemas"] = [{"datasource_id": 12, "table_name": "orders", "aliases": ["orders"],
                            "columns": columns}]
    for attr in snapshot["attributes"][:mapped]:
        definition = diagnose_attribute(snapshot, attr)["proposal"]
        snapshot["mappings"].append({"key": definition["id"], "attribute_id": attr["id"],
            "definition": definition, "status": "", "suppressed": False,
            "rule_readiness": {"executable": False, "freshness": "not_evaluated"}})
    return snapshot


def payload(snapshot, definitions):
    return {"expected_revision": revision(snapshot), "scope_hash": snapshot["scope_hash"],
            "field_mappings": definitions}


class NativeMappingContract(unittest.TestCase):
    def test_mapping_confirmation_effect_matches_workbench_canonical_json(self):
        payload = {"scope_hash": "fixture", "expected_revision": "a" * 64,
                   "field_mappings": [{"id": "mapping_fixture",
                       "source": {"datasource_id": 12, "table_name": "orders", "field_name": "status"},
                       "target": {"class_name": "Order", "attribute_name": "status"},
                       "semantic_mapping": {"mapping_type": "direct"}}]}
        self.assertEqual(mapping_effect(7, 9, "fixture-session", payload),
                         "e0b00524449a96c5802be8adf128e21c9a0df56b11e41a71758b7b324040b6b3")

    def test_134_attribute_conservation_and_pagination(self):
        snapshot = fixture()
        before = copy.deepcopy(snapshot)
        first = diagnose(snapshot)
        self.assertEqual(first["totals"]["attributes"], 134)
        self.assertEqual(first["totals"]["definition_present"], 34)
        self.assertEqual(first["totals"]["deterministic_candidates"], 86)
        self.assertEqual(first["totals"]["reason_counts"]["no_source_reference"], 14)
        self.assertEqual(sum(first["totals"]["reason_counts"].values()), 134)
        self.assertEqual(first["next_offset"], 100)
        second = diagnose(snapshot, offset=100)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(len(first["items"] + second["items"]), 134)
        definitions = [i["proposal"] for i in first["items"] + second["items"] if i["proposal"]]
        additions, unchanged = plan_write(snapshot, payload(snapshot, definitions))
        self.assertEqual((len(additions), len(unchanged)), (86, 0))
        for definition in additions:
            attr = next(a for a in snapshot["attributes"] if a["attribute_key"] ==
                        definition["target"]["attribute_name"])
            snapshot["mappings"].append({"key": definition["id"], "attribute_id": attr["id"],
                "definition": definition, "status": "", "suppressed": False,
                "rule_readiness": {"executable": False}})
        after = diagnose(snapshot)
        self.assertEqual(after["totals"]["definition_present"], 120)
        self.assertEqual(after["totals"]["rule_executable"], 0)
        self.assertEqual(after["totals"]["reason_counts"]["no_source_reference"], 14)
        # This is an in-memory planning simulation, not a database write.
        self.assertEqual(len(before["mappings"]), 34)
        self.assertEqual(plan_write(snapshot, payload(before, definitions)), ([], [d["id"] for d in definitions]))

    def test_duplicate_rows_do_not_inflate_attributes(self):
        snapshot = fixture()
        snapshot["mappings"].append(copy.deepcopy(snapshot["mappings"][0]))
        self.assertEqual(diagnose(snapshot)["totals"]["definition_present"], 34)

    def test_type_conversion_reuses_declared_evidence_contract(self):
        snapshot = fixture(0, 1, 0)
        snapshot["attributes"][0]["data_type"] = "boolean"
        snapshot["schemas"][0]["columns"][0]["metadata"].update(
            type="tinyint(1)", value_profile={"non_null_count": 2, "top_values": [{"value": 0}, {"value": 1}]})
        self.assertEqual(diagnose(snapshot)["items"][0]["proposal"]["semantic_mapping"]["mapping_type"], "type_cast")

    def test_unknown_ambiguous_missing_and_complex_reasons(self):
        cases = [
            ("multiple_sources", lambda s, a: a["sources"].append(copy.deepcopy(a["sources"][0]))),
            ("explicit_conversion_required", lambda s, a: a.update(simple_source={})),
            ("no_source_reference", lambda s, a: a.update(sources=[])),
            ("type_evidence_insufficient", lambda s, a: s["schemas"][0]["columns"][0].update(metadata={})),
            ("source_out_of_scope", lambda s, a: s["schemas"][0]["columns"][0].update(excluded=True)),
            ("identity_rule_protected", lambda s, a: a.update(identity=True)),
            ("target_locked", lambda s, a: a.update(locked=True)),
        ]
        for reason, edit in cases:
            with self.subTest(reason=reason):
                snapshot = fixture(0, 1, 0)
                edit(snapshot, snapshot["attributes"][0])
                self.assertEqual(diagnose(snapshot)["items"][0]["reason"], reason)

    def test_unproven_source_metadata_is_omitted_from_rows_counts_and_proposals(self):
        for mutate in [
            lambda s: s["schemas"].append(copy.deepcopy(s["schemas"][0])),
            lambda s: s["schemas"][0].update(columns=[]),
            lambda s: s["attributes"][0]["sources"][0].update(datasource_id=999,table_name="private_table"),
        ]:
            snapshot = fixture(0, 1, 0)
            mutate(snapshot)
            result = diagnose(snapshot)
            self.assertEqual(result["totals"]["attributes"], 0)
            self.assertEqual(result["items"], [])
            private = diagnose_attribute(snapshot, snapshot["attributes"][0])
            self.assertEqual(private["reason"], "source_visibility_unverified")
            self.assertEqual(private["sources"], [])
            self.assertEqual(private["type_evidence"], [])
            self.assertNotIn("private_table", canonical(private))

    def test_stale_same_count_metadata_scope_and_duplicate_requests(self):
        snapshot = fixture(0, 2, 0)
        definitions = [i["proposal"] for i in diagnose(snapshot)["items"]]
        request = payload(snapshot, definitions)
        for mutate in [
            lambda s: s["attributes"][0].update(data_type="boolean"),
            lambda s: s["schemas"][0]["columns"][0]["metadata"].update(type="integer"),
            lambda s: s.update(scope_hash="changed"),
        ]:
            changed = copy.deepcopy(snapshot)
            mutate(changed)
            with self.assertRaises(ValueError):
                plan_write(changed, request)
        with self.assertRaisesRegex(ValueError, "unique"):
            plan_write(snapshot, payload(snapshot, [definitions[0], definitions[0]]))
        forged = copy.deepcopy(definitions[0])
        forged["id"] = "another"
        with self.assertRaisesRegex(ValueError, "duplicate source"):
            plan_write(snapshot, payload(snapshot, [definitions[0], forged]))

    def test_manual_identity_and_existing_disposition_are_preserved(self):
        snapshot = fixture(1, 0, 0)
        original = copy.deepcopy(snapshot)
        definition = copy.deepcopy(snapshot["mappings"][0]["definition"])
        definition["id"] = "try_different_id"
        with self.assertRaisesRegex(ValueError, "protected"):
            plan_write(snapshot, payload(snapshot, [definition]))
        snapshot["mappings"][0]["status"] = "ignored"
        definition["id"] = snapshot["mappings"][0]["key"]
        with self.assertRaisesRegex(ValueError, "protected"):
            plan_write(snapshot, payload(snapshot, [definition]))
        self.assertEqual(original["mappings"][0]["definition"], snapshot["mappings"][0]["definition"])

    def test_complex_evidence_and_forged_direct_rejected(self):
        snapshot = fixture(0, 1, 0)
        attr = snapshot["attributes"][0]
        definition = diagnose(snapshot)["items"][0]["proposal"]
        attr["simple_source"] = {}
        definition["semantic_mapping"] = {"mapping_type": "regex_extract", "pattern": r"(\d+)", "group": 1}
        with self.assertRaisesRegex(ValueError, "evidence"):
            plan_write(snapshot, payload(snapshot, [definition]))
        attr["evidence_refs"] = ["fixture-evidence"]
        definition["evidence_refs"] = ["invented"]
        with self.assertRaisesRegex(ValueError, "evidence"):
            plan_write(snapshot, payload(snapshot, [definition]))
        definition["evidence_refs"] = ["fixture-evidence"]
        self.assertEqual(len(plan_write(snapshot, payload(snapshot, [definition]))[0]), 1)
        definition["semantic_mapping"]["mapping_type"] = "direct"
        with self.assertRaisesRegex(ValueError, "direct"):
            plan_write(snapshot, payload(snapshot, [definition]))

    def test_target_source_extra_fields_and_scope_limits(self):
        snapshot = fixture(0, 1, 0)
        definition = diagnose(snapshot)["items"][0]["proposal"]
        for edit in [
            lambda d: d["source"].update(datasource_id=99),
            lambda d: d["target"].update(class_name="Other"),
            lambda d: d.update(status="ignored"),
            lambda d: d.update(source_fields=[{"datasource_id": 99}]),
        ]:
            changed = copy.deepcopy(definition)
            edit(changed)
            with self.assertRaises(ValueError):
                plan_write(snapshot, payload(snapshot, [changed]))
        with self.assertRaises(ValueError):
            plan_write(snapshot, {**payload(snapshot, [definition]), "remove_mapping_keys": ["x"]})
        for query in ({"limit": 201}, {"offset": -1}, {"attribute_key": "attr_000"}, {"object_key": "missing"}):
            with self.assertRaises(ValueError):
                diagnose(snapshot, **query)

    def test_readback_signature_uses_semantics_and_preserves_transform_parameters(self):
        snapshot = fixture(0, 1, 0)
        definition = diagnose(snapshot)["items"][0]["proposal"]
        enriched = copy.deepcopy(definition)
        enriched["source_fields"] = [enriched["source"]]
        enriched["target"].update(class_alias="订单", target_type_final="varchar")
        enriched["semantic_mapping"].update(is_manual=False, confidence=0.0)
        self.assertEqual(definition_signature(definition), definition_signature(enriched))
        enriched["semantic_mapping"]["expression"] = "value + 1"
        self.assertNotEqual(definition_signature(definition), definition_signature(enriched))

    def test_evidenced_multiple_rows_for_one_attribute_count_once(self):
        snapshot = fixture(0, 2, 0)
        definitions = [i["proposal"] for i in diagnose(snapshot)["items"]]
        attr = snapshot["attributes"][0]
        attr["sources"].extend(snapshot["attributes"][1]["sources"])
        attr["simple_source"] = {}
        attr["evidence_refs"] = ["two-source-fixture"]
        for definition in definitions:
            definition["target"]["attribute_name"] = attr["attribute_key"]
            definition["semantic_mapping"] = {"mapping_type": "regex_extract", "pattern": "(.*)", "group": 1}
            definition["evidence_refs"] = attr["evidence_refs"]
        additions, _ = plan_write(snapshot, payload(snapshot, definitions))
        self.assertEqual(len(additions), 2)
        for d in additions:
            snapshot["mappings"].append({"key": d["id"], "attribute_id": attr["id"], "definition": d,
                "status": "", "suppressed": False, "rule_readiness": {"executable": False}})
        self.assertEqual(diagnose(snapshot)["totals"]["definition_present"], 1)

    def test_source_disposition_aliases_block_diagnosis_and_write(self):
        snapshot = fixture(1, 1, 0)
        attr = snapshot["attributes"][1]
        attr["sources"] = copy.deepcopy(snapshot["attributes"][0]["sources"])
        attr["simple_source"] = attr["sources"][0]
        definition = diagnose_attribute(snapshot, attr)["proposal"]
        snapshot["schemas"][0]["aliases"].append("orders alias")
        snapshot["mappings"][0]["definition"]["source"]["table_name"] = "orders alias"
        snapshot["mappings"][0]["status"] = "ignored"
        self.assertEqual(diagnose_attribute(snapshot, attr)["reason"], "existing_source_disposition_protected")
        self.assertIsNone(diagnose_attribute(snapshot, attr)["proposal"])
        with self.assertRaisesRegex(ValueError, "disposition"):
            plan_write(snapshot, payload(snapshot, [definition]))

    def test_conversion_cannot_reference_undeclared_columns_or_identity(self):
        snapshot = fixture(0, 2, 0)
        definition = diagnose(snapshot)["items"][0]["proposal"]
        attr = snapshot["attributes"][0]
        attr["evidence_refs"] = ["fixture"]
        definition["evidence_refs"] = ["fixture"]
        for semantic in (
            {"mapping_type": "concat", "fields": ["field_0", "field_1"]},
            {"mapping_type": "compute", "expression": "value + invented"},
            {"mapping_type": "lookup_map", "lookup": {"datasource_id": 99, "table": "orders",
                                                        "match_field": "field_0", "return_field": "field_1"}},
            {"mapping_type": "field_delete"},
            {"mapping_type": "identity"},
        ):
            definition["semantic_mapping"] = semantic
            with self.assertRaises(ValueError):
                plan_write(snapshot, payload(snapshot, [definition]))
        definition["semantic_mapping"] = {"mapping_type": "compute", "expression": "value + 1"}
        self.assertEqual(len(plan_write(snapshot, payload(snapshot, [definition]))[0]), 1)

    def test_nested_conversion_dictionary_keys_are_not_discarded_in_signature(self):
        definition = diagnose(fixture(0, 1, 0))["items"][0]["proposal"]
        definition["semantic_mapping"] = {"mapping_type": "enum_map", "enum_mappings": {"confidence": "high"}}
        changed = copy.deepcopy(definition)
        changed["semantic_mapping"]["enum_mappings"]["confidence"] = "low"
        self.assertNotEqual(definition_signature(definition), definition_signature(changed))

    def test_nested_null_conversion_values_remain_part_of_readback(self):
        definition = diagnose(fixture(0, 1, 0))["items"][0]["proposal"]
        definition["semantic_mapping"] = {"mapping_type": "enum_map", "enum_mappings": {"missing": None}}
        changed = copy.deepcopy(definition)
        changed["semantic_mapping"]["enum_mappings"] = {}
        self.assertNotEqual(definition_signature(definition), definition_signature(changed))

    def test_malformed_conversion_parameters_fail_visibly(self):
        snapshot = fixture(0, 1, 0)
        definition = diagnose(snapshot)["items"][0]["proposal"]
        snapshot["attributes"][0]["evidence_refs"] = ["fixture"]
        definition["evidence_refs"] = ["fixture"]
        for params in (
            {"fields": "field_0"}, {"steps": [1]}, {"steps": [{"params": 1}]},
            {"lookup": "orders"}, {"lookup": {"table": "orders", "match_fields": 1}},
            {"expression": 1},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                definition["semantic_mapping"] = {"mapping_type": "compute", **params}
                plan_write(snapshot, payload(snapshot, [definition]))


if __name__ == "__main__":
    unittest.main()
