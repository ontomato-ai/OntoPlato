"""Exercise the native batch boundary without credentials, storage or a live adapter."""
import json
import time
import unittest
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import native_sync as api


class BatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.binding = dict(project_id=42, target_id=2, domain_id="example", revision=1,
                            rule_digest="a" * 64, adapter_digest="b" * 64, candidate_id=31, plan_checksum="d" * 64)
        self.approval = dict(self.binding, expires=int(time.time()) + 600, subject="member",
                             fields={"Unit": ["id", "parent"]}, edges={"reports": ["Unit", "Unit"]})
        self.batch = dict(self.binding, release_id=5, candidate_hash="a" * 64, content_hash="release",
                          validation_hash="validation", mapping_bundle_id=23, rule_versions=[4],
                          kind="objects", name="Unit", rows=[dict(id="a", parent=None)])
        self.enterContext(patch.multiple(api.settings, GEWU_NATIVE_PROJECT_ID=42, GEWU_NATIVE_APPROVAL=json.dumps(self.approval),
                                        DATA_SYNC_INTERNAL_TOKEN="fixture", DATA_ENGINE_INTERNAL_URL="https://engine.invalid",
                                        ONTOMATO_QUERY_SERVICE_TOKEN="internal-fixture"))
        self.candidate = Row(id=31, status="published", published_at=1, project_id=42, ontology_id=9, ontology_version_id=8,
                             candidate_hash="a" * 64, release_content_hash="release", release_quality_status="passed",
                             active_validation_snapshot_id=82, mapping_bundle_id=23, mapping_rule_version_ids=[4])
        self.db = AsyncMock()
        result = {api.Project: Row(status="active", config=dict(platform_domain_id="example")),
                  api.OntologyReleaseCandidate: self.candidate,
                  api.OntologyReleaseValidationSnapshot: Row(project_id=42, ontology_id=9, candidate_id=31, status="completed",
                      snapshot_hash="validation", release_content_hash="release")}
        self.db.get.side_effect = lambda model, key: result[model]
        self.db.scalars.side_effect = lambda sql: Row(all=lambda: ["example:member"] if "external_user_id" in str(sql) else [4])
        self.db.scalar.return_value = 1
        self.enterContext(patch.object(api, "get_current_identity", AsyncMock(return_value=Row(id=7, status="active", is_active=True))))
        self.enterContext(patch.object(api, "verify_project_access", AsyncMock()))
        self.permission = self.enterContext(patch.object(api.AuthorizationService, "has_permission", AsyncMock(return_value=True)))
        self.claims = set()
        redis = self.enterContext(patch.object(api, "Redis")).from_url.return_value.__aenter__.return_value
        redis.set.side_effect = self.claim
        redis.get.return_value = b"5"
        self.post = self.enterContext(patch.object(httpx.AsyncClient, "post", AsyncMock()))

    def claim(self, key, value, nx, exat):
        self.assertTrue(nx and exat > time.time())
        if key in self.claims:
            return False
        self.claims.add(key)
        return True

    async def send(self, token="fixture", **overrides):
        return await api.native_batch(api.Batch(**{**self.batch, **overrides}), "Bearer user-fixture", token, self.db)

    async def test_dual_authority_and_current_version(self):
        with self.assertRaises(HTTPException):
            await self.send(token="wrong")
        self.db.get.assert_not_awaited()
        for bad in [dict(domain_id="other"), dict(revision=2), dict(target_id=4), dict(plan_checksum="e" * 64),
                    dict(validation_hash="stale"), dict(rule_versions=[5]), dict(rows=[dict(id="a", surprise=1)]),
                    dict(name="Other"), dict(mapping_bundle_id=1)]:
            with self.assertRaises(HTTPException):
                await self.send(**bad)
        self.candidate.status = "superseded"
        with self.assertRaises(HTTPException):
            await self.send()
        self.candidate.status = "published"
        self.permission.return_value = False
        with self.assertRaises(HTTPException):
            await self.send()
        self.assertFalse(self.claims)
        self.post.assert_not_awaited()

    async def test_approval_is_required_and_never_extends_to_changed_fields(self):
        with self.assertRaises(HTTPException):
            await self.send(kind="check", rows=[], fields={"Unit": ["id", "extra"]})
        with patch.object(api.settings, "GEWU_NATIVE_APPROVAL", ""):
            with self.assertRaises(HTTPException):
                await self.send()
        with patch.object(api.settings, "GEWU_NATIVE_APPROVAL", json.dumps({**self.approval, "expires": 1})):
            with self.assertRaises(HTTPException):
                await self.send()
        self.post.assert_not_awaited()

    async def test_natural_key_is_operator_owned_and_canonical(self):
        keys = {"Unit": dict(name="unit_no", type="long")}
        fields = {"Unit": ["parent", "unit_no"]}
        check = dict(kind="check", fields=fields, edges=self.approval["edges"], rows=[])
        with self.assertRaises(HTTPException):
            await self.send(**check, primary_keys=keys)
        with patch.object(api.settings, "GEWU_NATIVE_APPROVAL", json.dumps(dict(self.approval, fields=fields, primary_keys=keys))):
            with self.assertRaises(HTTPException):
                await self.send(**check)
            self.assertTrue((await self.send(**check, primary_keys=keys))["approved"])
            for value in [None, "01", True, 2**63, 1.0]:
                with self.assertRaises(HTTPException):
                    await self.send(rows=[dict(unit_no=value, parent=None)])
            with self.assertRaises(HTTPException):
                await self.send(kind="relations", name="reports", rows=[dict(sourceId="not-an-int", targetId="1")])
            self.post.return_value = httpx.Response(200, json=dict(adapterType="postgresql", operation="upsert", requested=1, affected=1))
            await self.send(rows=[dict(unit_no=23, parent=None)])
            with self.assertRaises(HTTPException):
                await self.send(rows=[dict(unit_no="23", parent=None)])
            self.post.assert_awaited_once()

    async def test_edge_keys_validate_non_primary_join_fields(self):
        edge_keys = {"reports": {"source": {"name": "parent", "type": "int"},
                                 "target": {"name": "id", "type": "varchar"}}}
        approval = dict(self.approval, edge_keys=edge_keys)
        self.post.return_value = httpx.Response(200, json=dict(
            adapterType="postgresql", operation="upsert-relations", requested=1, affected=1))
        with patch.object(api.settings, "GEWU_NATIVE_APPROVAL", json.dumps(approval)):
            checked = await self.send(kind="check", fields=self.approval["fields"],
                                      edges=self.approval["edges"], edge_keys=edge_keys, rows=[])
            self.assertTrue(checked["approved"])
            with self.assertRaises(HTTPException):
                await self.send(kind="relations", name="reports",
                                edge_keys=edge_keys, rows=[dict(sourceId="not-an-int", targetId="a")])
            receipt = await self.send(kind="relations", name="reports",
                                      edge_keys=edge_keys, rows=[dict(sourceId="42", targetId="a")])
        self.assertEqual(receipt["operation"], "upsert-relations")
        payload = json.loads(self.post.await_args.kwargs["content"])
        self.assertEqual(payload["relations"][0]["sourceId"], "42")

    async def test_preview_has_no_release_or_claim(self):
        with self.assertRaises(HTTPException):
            await self.send(release_id=None)
        check = await self.send(kind="check", release_id=None, fields=self.approval["fields"], edges=self.approval["edges"], rows=[])
        self.assertTrue(check["approved"])
        self.post.assert_not_awaited()

    async def test_unknown_kinds_and_unapproved_proxy_fields_are_rejected(self):
        for bad in [dict(kind="delete"), dict(kind="drop_table"), dict(url="custom"), dict(token_override="x")]:
            with self.assertRaises(ValidationError):
                await self.send(**bad)
        self.assertTrue((await self.send(kind="check", rows=[], fields=self.approval["fields"], edges=self.approval["edges"]))["approved"])
        self.post.assert_not_awaited()

    async def test_materialize_uses_attention_scoped_classes_and_relationships(self):
        self.post.return_value = httpx.Response(200, json=dict(
            adapterType="postgresql", createdTables=["Unit"], existingTables=[], addedColumns=[],
            createdRelationshipTables=[], existingRelationshipTables=[],
        ))
        result = await self.send(kind="materialize", name="schema", rows=[],
                                 class_names=["Unit"], relationship_names=["reports"])
        self.assertEqual(result["createdTables"], ["Unit"])
        self.assertEqual(self.post.await_args.args[0], "https://engine.invalid/internal/ontology/data/materialize")
        payload = json.loads(self.post.await_args.kwargs["content"])
        self.assertEqual(payload, {"domainId": "example", "classNames": ["Unit"], "relationshipNames": ["reports"]})
        self.assertFalse(any(key.startswith("gewu:native:") for key in self.claims))

    async def test_materialize_rejects_unapproved_class_or_relationship(self):
        for overrides, status in [
            (dict(class_names=["Other"], relationship_names=[]), 403),
            (dict(class_names=[], relationship_names=["unknown"]), 403),
            (dict(class_names=["Unit", "Unit"], relationship_names=[]), 422),
        ]:
            with self.assertRaises(HTTPException) as error:
                await self.send(kind="materialize", name="schema", rows=[], **overrides)
            self.assertEqual(error.exception.status_code, status)
        self.post.assert_not_awaited()

    async def test_migrate_requires_exact_operator_approved_operations(self):
        migration = dict(kind="change_column_type", className="Unit", attributeName="parent", newType="text")
        approval = dict(self.approval, migrations=[migration])
        self.post.return_value = httpx.Response(200, json=dict(adapterType="postgresql", applied=[migration]))
        with patch.object(api.settings, "GEWU_NATIVE_APPROVAL", json.dumps(approval)):
            with self.assertRaises(HTTPException):
                await self.send(kind="migrate", name="schema", rows=[], migrations=[dict(migration, newType="long")])
            with self.assertRaises(HTTPException):
                await self.send(kind="migrate", name="schema", rows=[],
                                migrations=[migration, dict(migration, attributeName="id", newType="varchar")])
            receipt = await self.send(kind="migrate", name="schema", rows=[], migrations=[migration])
        self.assertEqual(receipt["adapterType"], "postgresql")
        self.assertEqual(self.post.await_args.args[0], "https://engine.invalid/internal/ontology/data/migrate")
        payload = json.loads(self.post.await_args.kwargs["content"])
        self.assertEqual(payload["operations"], [migration])

    async def test_migrate_allows_explicitly_approved_unmapped_attribute(self):
        migration = dict(kind="change_column_type", className="Unit", attributeName="legacy_note", newType="text")
        approval = dict(self.approval, fields={"Unit": ["id"]}, edges={}, migrations=[migration])
        self.post.return_value = httpx.Response(200, json=dict(adapterType="postgresql", applied=[migration]))
        with patch.object(api.settings, "GEWU_NATIVE_APPROVAL", json.dumps(approval)):
            receipt = await self.send(kind="migrate", name="schema", rows=[], migrations=[migration])
        self.assertEqual(receipt["adapterType"], "postgresql")
        payload = json.loads(self.post.await_args.kwargs["content"])
        self.assertEqual(payload["operations"], [migration])

    async def test_object_and_relation_delete_payloads(self):
        self.post.return_value = httpx.Response(200, json=dict(
            adapterType="postgresql", operation="delete", requested=1, affected=1))
        receipt = await self.send(kind="objects_delete", name="Unit", rows=[dict(id="a")])
        self.assertEqual(receipt, {"operation": "delete", "requested": 1, "affected": 1})
        self.assertEqual(self.post.await_args.args[0], "https://engine.invalid/internal/ontology/data/objects/delete")
        self.assertEqual(json.loads(self.post.await_args.kwargs["content"]),
                         {"domainId": "example", "className": "Unit", "keys": [{"id": "a"}]})

        self.post.return_value = httpx.Response(200, json=dict(
            adapterType="postgresql", operation="delete-relations", requested=1, affected=1))
        receipt = await self.send(kind="relations_delete", name="reports",
                                  rows=[dict(sourceId="b", targetId="a")])
        self.assertEqual(receipt, {"operation": "delete-relations", "requested": 1, "affected": 1})
        self.assertEqual(self.post.await_args.args[0], "https://engine.invalid/internal/ontology/data/relations/delete")
        payload = json.loads(self.post.await_args.kwargs["content"])
        self.assertEqual(payload["relations"], [dict(relationName="reports", sourceClassName="Unit",
                                                     targetClassName="Unit", sourceId="b", targetId="a")])

    async def test_contract_and_distinct_operations(self):
        for kind, name, rows, op in [("objects", "Unit", self.batch["rows"], "upsert"),
                                      ("relations", "reports", [dict(sourceId="b", targetId="a")], "upsert-relations")]:
            self.post.return_value = httpx.Response(200, json=dict(adapterType="postgresql", operation=op, requested=1, affected=1))
            receipt = await self.send(kind=kind, name=name, rows=rows)
            self.assertEqual(receipt["operation"], op)
            call = self.post.await_args
            self.assertEqual(call.args[0], "https://engine.invalid/internal/ontology/data/" + kind + "/upsert")
            self.assertNotIn("Authorization", call.kwargs["headers"])
            data = json.loads(call.kwargs["content"])
            self.assertEqual(data["domainId"], "example")
            if kind == "relations":
                self.assertEqual(data[kind][0], dict(sourceId="b", targetId="a", relationName="reports",
                                                     sourceClassName="Unit", targetClassName="Unit"))
            else:
                self.assertEqual(data[kind], rows)
        self.assertEqual(self.post.await_count, 2)

    async def test_no_second_dispatch_after_uncertain_receipt(self):
        self.post.return_value = httpx.Response(200, json=dict(adapterType="postgresql", operation="upsert", requested=1, affected=0))
        for status in (502, 409):
            with self.assertRaises(HTTPException) as error:
                await self.send()
            self.assertEqual(error.exception.status_code, status)
        with self.assertRaises(HTTPException):
            await self.send(release_id=6, rows=[dict(id="new", parent=None)])
        self.post.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
