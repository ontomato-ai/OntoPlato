"""Network-free native target tests using the real registry and publication checksum."""
import unittest
from unittest.mock import patch

import httpx

from app.publication.contracts import recompute_publication_plan_checksum
from app.targets.base import PipelineRunContext
from app.targets.registry import build_target_plugin_registry
from app.targets.plugins.platform import sink


def fixture():
    binding = dict(ontology_id=9, ontology_version="v2", semantic_revision_id=17, mapping_bundle_id=23,
                   semantic_revision_hash="revision", mapping_bundle_hash="bundle", release_candidate_id=31,
                   release_candidate_status="published", release_candidate_hash="a" * 64, release_content_hash="release",
                   release_validation_snapshot_id=82, validation_snapshot_hash="validation", release_quality_status="passed",
                   target_eligibility={"platform:2": "ready"})
    attrs = [dict(attr_key="id", data_type="string", is_primary_key=True), dict(attr_key="parent", data_type="string")]
    ontology = dict(binding, classes=[dict(class_name="Unit", attributes=attrs)], relationships=[], mapping_rule_version_ids=[4])
    plan = recompute_publication_plan_checksum(dict(binding, project_id=42, version_binding=binding,
        contract="data-sync-plan/v1", ontology=ontology, mapping={}, sources=[], quality_policy={}))
    rule = {"classDef": [{"className": "Unit", "attrs": [{"name": "id", "type": "varchar", "primaryKey": True},
                                                        {"name": "parent", "type": "varchar"}]}]}
    return PipelineRunContext("manual", 42, 5, plan["plan_id"], plan["plan_checksum"], plan), rule


class NativeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.target = dict(id=2, project_id=42, target_type="platform", target_key="example", config={"category": "platform"},
                           is_active=True, last_test_status="success")
        self.context, self.rule = fixture()
        self.binding = dict(domain_id="example", revision=1, rule_digest="a" * 64, adapter_digest="b" * 64)
        self.calls = []
        self.row = dict(class_name="Unit", object_id="a", values=dict(id="a", parent=None))
        self.enterContext(patch.multiple(sink.settings, GEWU_NATIVE_PROJECT_ID=42, DATA_SYNC_INTERNAL_TOKEN="fixture",
                                         MAIN_BACKEND_API_BASE="https://governance.invalid/api/v1"))
        self.enterContext(patch.object(sink, "read_binding", side_effect=lambda _: (self.binding.copy(), self.rule)))
        self.enterContext(patch.object(httpx.AsyncClient, "post", self.post))
        self.registry = build_target_plugin_registry()
        self.writer = self.registry.build_sink(self.target, native_session=("Bearer fixture", lambda: self.target))
        self.fail = False

    async def post(self, url, *, headers, json):
        self.assertEqual(url, "https://governance.invalid/api/v1/plugins/runtime-context/native-batch")
        self.assertNotIn("X-Ontomato-Query-Service-Token", headers)
        self.assertNotIn("fixture", str(json))
        self.calls.append(json)
        if json["kind"] == "check":
            return httpx.Response(200, json=dict(approved=True, plan_checksum=json["plan_checksum"]))
        op = "upsert" if json["kind"] == "objects" else "upsert-relations"
        return httpx.Response(200, json=dict(operation=op, requested=len(json["rows"]), affected=0 if self.fail else len(json["rows"])))

    async def test_disabled_or_unbound(self):
        with patch.object(sink.settings, "GEWU_NATIVE_PROJECT_ID", 0):
            self.assertIsNone(build_target_plugin_registry().get("platform"))
        for bad in [dict(project_id=43), dict(endpoint="forbidden"), dict(auth_config={"user": "x"}),
                    dict(is_primary=True), dict(config=dict(category="platform", url="forbidden"))]:
            with self.assertRaises(sink.NativeWriteError):
                self.registry.build_sink({**self.target, **bad})
        with self.assertRaises(sink.NativeWriteError):
            await self.registry.build_sink(self.target).open(self.context)
        self.assertFalse(self.calls)

    async def test_frozen_target_and_empty_skip_sets(self):
        from app import main
        from app.pipeline.orchestrator import PipelineOrchestrator
        from app.publication.quality import build_execution_skip_scope
        snapshot = main.release_target_snapshot_with_sync_execution_policy(self.target, None)
        live = main.runtime_release_target_snapshot(snapshot)
        self.assertEqual(sink.target_identity(live), sink.target_identity(self.target))
        self.assertFalse(any(build_execution_skip_scope([]).values()))
        self.assertFalse(PipelineOrchestrator._is_target_row_error(sink.NativeWriteError("invalid")))
        with patch.object(main, "local_active_targets", return_value=[self.target, {"target_type": "mysql"}]):
            self.assertEqual(main.get_available_targets(42), [{"target_type": "mysql"}])
        with patch.object(main, "get_target_detail", return_value=self.target):
            self.assertEqual(main.resolve_onn_sync_target_id(42, None, 2), 2)
        self.assertFalse(self.calls)

    async def test_lease_and_drift(self):
        await self.writer.open(self.context)
        self.target["is_active"] = False
        with self.assertRaises(sink.NativeWriteError):
            await self.writer.write_objects([self.row])
        self.target["is_active"] = True
        self.binding["revision"] = 2
        with self.assertRaises(sink.NativeWriteError):
            await self.writer.write_objects([self.row])
        self.binding["revision"] = 1
        self.writer.set_before_target_commit(lambda: self.fail_lease())
        with self.assertRaises(PermissionError):
            await self.writer.write_objects([self.row])
        self.assertEqual(len(self.calls), 1)

    def fail_lease(self):
        raise PermissionError()

    async def test_model_conflict_and_bad_checksum(self):
        self.rule["classDef"][0]["attrs"][0]["type"] = "double"
        with self.assertRaises(sink.NativeWriteError):
            await self.writer.open(self.context)
        self.context.plan["ontology"]["classes"][0]["class_name"] = "Drift"
        with self.assertRaises(ValueError):
            await self.writer.open(self.context)
        self.assertFalse(self.calls)

    async def test_unknown_and_no_delete(self):
        await self.writer.open(self.context)
        for method in (self.writer.delete_objects, self.writer.delete_relations, self.writer.tombstone_objects):
            with self.assertRaises(sink.NativeWriteError):
                await method([self.row])
        for bad in [dict(object_id="other"), dict(values={"id": "a", "extra": 1}), dict(row_state="deleted")]:
            with self.assertRaises(sink.NativeWriteError):
                await self.writer.write_objects([{**self.row, **bad}])
        self.fail = True
        with self.assertRaises(sink.NativeWriteError) as error:
            await self.writer.write_objects([self.row])
        self.assertTrue(error.exception.commit_unknown)
        self.assertFalse(error.exception.retryable)
        self.assertEqual(self.writer.object_count, 0)
        self.assertEqual(len(self.calls), 2)

    async def test_preflight_is_not_an_open_writer(self):
        from dataclasses import replace
        await self.writer.preflight(replace(self.context, release_batch_id=None))
        self.assertIsNone(self.calls[0]["release_id"])
        with self.assertRaises(sink.NativeWriteError):
            await self.writer.write_objects([self.row])
        self.assertEqual(len(self.calls), 1)

    def test_scope_excludes_only_explicit_nonwriters(self):
        plan = self.context.plan
        cls = plan["ontology"]["classes"][0]
        cls["attributes"][1].update(mapping_status="unmapped", required=False)
        plan["ontology"]["classes"].append(dict(class_name="Concept", source_refs=[], attributes=[dict(mapping_status="unmapped")]))
        plan["mapping"] = {"rules": [{"mapping_ir": {"target_ref": dict(entity_key="Unit", field_name="id")}}]}
        model, writers = sink.instance_contract(plan)
        self.assertEqual(sink.contracts(model, self.rule, writers), ({"Unit": {"id": "id"}}, {}))
        cls["attributes"][1]["required"] = True
        with self.assertRaises(sink.NativeWriteError):
            sink.contracts(model, self.rule, writers)
        self.assertEqual(len(plan["ontology"]["classes"]), 2)

    def test_isolation_pin_is_mandatory(self):
        for url, match in [("", True), ("jdbc:postgresql://db:5432/test", False),
                           ("jdbc:postgresql://db:5432/test?user=x", True)]:
            with patch.object(sink.settings, "GEWU_NATIVE_ISOLATED_JDBC_URL", url), self.assertRaises(sink.NativeWriteError):
                sink.check_isolation(match)
        with patch.object(sink.settings, "GEWU_NATIVE_ISOLATED_JDBC_URL", "jdbc:postgresql://db:5432/test"):
            sink.check_isolation(True)

    def test_refuse_ambiguous_keys(self):
        for kind, val in [("long", 2**63), ("int", -2**31-1), ("long", True), ("int", "01"), ("int", 1.1),
                          ("text", " "), ("varchar", "trailing "), ("text", None)]:
            with self.assertRaises(sink.NativeWriteError):
                sink.physical_id(val, kind)
        self.assertEqual(sink.physical_id(-2**31, "int"), "-2147483648")
        self.rule["classDef"][0]["attrs"][1]["primaryKey"] = True
        with self.assertRaises(sink.NativeWriteError):
            sink.contracts(self.context.plan["ontology"], self.rule)

    async def test_natural_key_maps_logical_ids_and_parent(self):
        model = self.context.plan["ontology"]
        attrs = model["classes"][0]["attributes"]
        attrs[0].update(attr_key="unit_no", data_type="bigint", field_name="unit_code")
        attrs[1].update(data_type="bigint")
        dbattrs = self.rule["classDef"][0]["attrs"]
        dbattrs[0].update(name="unit_no", type="long")
        dbattrs[1].update(type="long")
        model["relationships"] = [dict(relationship_key="reports", edge_name="reports", from_class="Unit", to_class="Unit")]
        self.rule["relationship_rule"] = dict(reports=dict(fromclass="Unit", toclass="Unit", fromField="parent", toField="unit_no"))
        plan = recompute_publication_plan_checksum(self.context.plan)
        await self.writer.open(PipelineRunContext("manual", 42, 5, plan["plan_id"], plan["plan_checksum"], plan))
        self.assertEqual(self.calls[0]["primary_keys"], {"Unit": dict(name="unit_no", type="long")})
        rows = [dict(class_name="Unit", object_id="rid-a", values=dict(unit_code=83, parent=None)),
                dict(class_name="Unit", object_id="rid-b", values=dict(unit_code=84, parent=83))]
        await self.writer.write_objects(rows)
        for bad in [dict(object_id="rid-c"), dict(values=dict(unit_code=85, parent=None))]:
            with self.assertRaises(sink.NativeWriteError):
                await self.writer.write_objects([{**rows[0], **bad}])
        await self.writer.write_relations([dict(relationship_key="reports", from_class="Unit", to_class="Unit",
                                                from_id="rid-b", to_id="rid-a")])
        self.assertEqual(self.calls[-1]["rows"], [dict(sourceId="84", targetId="83")])

    async def test_objects_and_realized_edge(self):
        context = self.context
        model = context.plan["ontology"]
        model["relationships"] = [dict(relationship_key="reports", edge_name="reports", from_class="Unit", to_class="Unit")]
        with self.assertRaises(sink.NativeWriteError):
            sink.contracts(model, self.rule)
        self.rule["relationship_rule"] = dict(reports=dict(fromclass="Unit", toclass="Unit", fromField="parent", toField="id"))
        plan = recompute_publication_plan_checksum(context.plan)
        await self.writer.open(PipelineRunContext("manual", 42, 5, plan["plan_id"], plan["plan_checksum"], plan))
        edge = dict(relationship_key="reports", from_class="Unit", to_class="Unit", from_id="b", to_id="a")
        with self.assertRaises(sink.NativeWriteError):
            await self.writer.write_relations([edge])
        second = dict(class_name="Unit", object_id="b", values=dict(id="b", parent="a"))
        await self.writer.write_objects([self.row, second])
        with self.assertRaises(sink.NativeWriteError):
            await self.writer.write_relations([{**edge, "to_id": "b"}])
        await self.writer.write_relations([edge])
        receipt = await self.writer.finish()
        self.assertEqual((receipt["objects_written"], receipt["relations_written"]), (2, 1))
        self.assertEqual([r["kind"] for r in self.calls], ["check", "objects", "relations"])
        self.assertEqual(self.calls[2]["rows"], [dict(sourceId="b", targetId="a")])


if __name__ == "__main__":
    unittest.main()
