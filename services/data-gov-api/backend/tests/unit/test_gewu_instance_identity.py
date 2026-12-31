"""Regression cases for new projects and mixed virtual/physical models."""
import unittest
from types import SimpleNamespace as Row

from services.ontology_identity_compatibility import (
    instance_source_coverage, prepare_new_source_identities, prepare_platform_identity,
)
from services.direct_mapping_commit import _fill_relationship_identity_expressions
from services.ontology_relationship_contract import non_materialized_relationship
from services.platform_object_id import render_platform_id


class IdentityTest(unittest.TestCase):
    def setUp(self):
        self.ref = dict(datasource_id=84, table_name="depots")
        self.schema = dict(self.ref, physical_primary_key=["tenant", "number"], physical_fields=["number", "tenant"])

    def test_fresh_projects_stable_order_and_independent_ids(self):
        obj = dict(entity_key="Depot", source_refs=[self.ref])
        self.assertEqual(prepare_new_source_identities([obj], [self.schema])[0]["fields"], ["tenant", "number"])
        uid = "objtype_" + "1" * 32
        rule = prepare_platform_identity(obj["identity_rule"], uid)
        rows = {"depots": {"tenant": "north", "number": 82}}
        rid = render_platform_id(rule["id_expression"], rows)
        self.assertTrue(rid)
        other = prepare_platform_identity(obj["identity_rule"], "objtype_" + "2" * 32)
        self.assertNotEqual(rid, render_platform_id(other["id_expression"], rows))
        self.assertEqual(rid, render_platform_id(prepare_platform_identity(rule, uid)["id_expression"], rows))
        self.assertFalse(prepare_new_source_identities([obj], [self.schema]))
        with self.assertRaises(ValueError):
            prepare_platform_identity(dict(rule, source_columns=["number", "tenant"]), uid)

    def test_multisource_unknown_or_concept_never_guesses(self):
        multi = dict(entity_key="M", source_refs=[self.ref, dict(self.ref, datasource_id=30)])
        data = dict(entity_key="Source", source_refs=[self.ref])
        concept = dict(entity_key="Concept", source_refs=[])
        actions = prepare_new_source_identities([multi, data, concept], [dict(self.schema, physical_primary_key=None)])
        self.assertEqual([a["action"] for a in actions], ["resolve_multi_source", "confirm_business_key"])
        for row in (multi, data, concept):
            self.assertNotIn("identity_rule", row)

    def test_unmapped_candidate_not_a_writer(self):
        entities = [Row(id=1, entity_key="Depot", source_refs=[self.ref]), Row(id=2, entity_key="Concept", source_refs=[])]
        attrs = [Row(id=i, entity_id=1 if i != 3 else 2, attr_key=str(i),
                     source_field_refs={"fields": [dict(self.ref, field_name="number")]}) for i in range(1, 4)]
        gaps = instance_source_coverage(entities, attrs, [Row(entity_id=1, attribute_id=2, status="ready")])
        self.assertEqual([a["attribute_key"] for a in gaps], ["1"])
        self.assertEqual(gaps[0]["source_candidates"][0]["field_name"], "number")

    def test_deferred_and_semantic_edges_are_not_rewritten(self):
        for mode in ("semantic_only", "deferred"):
            for flags in [dict(materialization_mode=mode), dict(relationship_definition={"realization": mode})]:
                edge = dict(flags, source_entity_key="a", target_entity_key="b", relationship_rule={})
                self.assertTrue(non_materialized_relationship(edge))
                _fill_relationship_identity_expressions({"a": "first", "b": "second"}, [edge])
                self.assertFalse(edge["relationship_rule"])
        self.assertFalse(non_materialized_relationship(dict(materialization_mode="source_backed")))
