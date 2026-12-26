"""Exercise the real native diagnostic route with isolated SQLite metadata and HTTP dependencies."""
from unittest.mock import AsyncMock, patch
import json
import copy

import httpx
from fastapi import FastAPI
from sqlalchemy import func, select

from app.api.ontology import core
from app import models
from app.database import get_db
from app.deps import get_current_user, get_current_identity
from app.exceptions import BadRequestException
from tests.test_gewu_native_mappings import GeWuNativeMappings


class GeWuMappingDiagnosticReview(GeWuNativeMappings):
    async def http_diagnostic(self, params=None, write=None):
        app = FastAPI()
        app.include_router(core.router)

        async def database():
            async with self.session() as db:
                yield db

        app.dependency_overrides[get_db] = database
        app.dependency_overrides[get_current_user] = lambda: self.user
        app.dependency_overrides[get_current_identity] = lambda: self.user
        # Route permissions stay real, with synthetic policy data. Source project access is real SQL.
        with patch("app.deps.resolve_permission_scope", AsyncMock(return_value=("project", 7))), \
             patch("app.deps.AuthorizationService.has_permission", AsyncMock(return_value=True)), \
             patch("app.api.ontology._common._has_project_permission", AsyncMock(return_value=True)):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture.invalid") as client:
                if write is not None:
                    from tests.test_gewu_native_mappings import mapping_proof
                    return await client.post("/9/write-ontology",params={"project_id":7},json={
                        "action":"field_mappings","session_id":"fixture","payload":write,
                        "approval":mapping_proof(write),
                    })
                return await client.get("/9/mapping-diagnostic", params={"project_id":7, **(params or {})})

    async def test_http_current_identity_without_project_membership_cannot_read_source_metadata(self):
        await self.seed_mapping_fixture()
        approved_payload = await self.mapping_request()
        self.user.is_superuser = False
        response = await self.http_diagnostic()
        self.assertEqual(response.status_code, 404, response.text)
        self.assertNotIn("orders", response.text)
        self.assertNotIn("field_0", response.text)
        async with self.session() as db:
            db.add(models.ProjectMember(project_id=7, user_id=4))
            await db.commit()
        response = await self.http_diagnostic()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["totals"]["attributes"], 134)
        async with self.session() as db:
            await db.execute(models.ProjectMember.__table__.delete())
            await db.commit()
        second = await self.http_diagnostic({"offset":100,"expected_revision":response.json()["data"]["expected_revision"]})
        self.assertEqual(second.status_code, 404, second.text)
        self.assertNotIn("orders", second.text)
        with patch("services.tools.adapters.ontology._auto_compile_mapping_rules_after_write", AsyncMock()) as trial:
            denied_write = await self.http_diagnostic(write=approved_payload)
            self.assertEqual(denied_write.status_code,404,denied_write.text)
            self.assertNotIn("orders",denied_write.text)
            trial.assert_not_awaited()
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)),34)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyChangeSet)),0)

    async def test_http_foreign_source_redacts_metadata_counts_and_blocks_the_entire_write_before_trial(self):
        await self.seed_mapping_fixture()
        original = await self.mapping_request()
        forbidden = copy.deepcopy(original["field_mappings"][0])
        forbidden["source"].update(datasource_id=999, table_name="private_table", field_name="private_field")
        async with self.session() as db:
            db.add(models.Project(id=8, name="private fixture", work_dir="."))
            db.add(models.DataSource(id=999,project_id=8,name="private_source",type="postgresql",config={}))
            db.add(models.TableSchema(data_source_id=999,table_name="private_table",
                                      columns=[{"name":"private_field","type":"PRIVATE_TYPE"}]))
            attr = await db.get(models.OntologyAttribute, 1034)
            attr.source_field_refs = forbidden["source"]
            await db.commit()
        first = await self.http_diagnostic({"limit":100})
        self.assertEqual(first.status_code, 200, first.text)
        data = first.json()["data"]
        second = await self.http_diagnostic({"offset":100,"expected_revision":data["expected_revision"]})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(data["totals"]["attributes"], 133)
        self.assertEqual(data["totals"]["deterministic_candidates"], 85)
        self.assertEqual(data["totals"]["source_referenced"], 119)
        self.assertEqual(len(data["items"] + second.json()["data"]["items"]), 133)
        for secret in ("private_table","private_field","private_source","PRIVATE_TYPE",'"datasource_id":999'):
            self.assertNotIn(secret, first.text + second.text)
        attempt = {"field_mappings":[original["field_mappings"][1],forbidden],
                   "scope_hash":data["scope_hash"],"expected_revision":data["expected_revision"]}
        with patch("services.tools.adapters.ontology._auto_compile_mapping_rules_after_write", AsyncMock()) as trial:
            result = await self.execute("field_mappings", attempt)
            self.assertNotEqual(result.code, 200)
            self.assertIn("visibility", result.message)
            trial.assert_not_awaited()
            self.assertNotIn("private_", json.dumps(result.model_dump()))
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 34)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyChangeSet)), 0)

    async def test_business_exclusion_keeps_authorized_names_but_has_no_evidence_or_proposal(self):
        await self.seed_mapping_fixture()
        from services.gewu_native_mappings import load_snapshot
        from services.gewu_mapping_contract import diagnose
        async with self.session() as db:
            snapshot = await load_snapshot(db,7,9,user=self.user)
        snapshot["schemas"][0]["columns"][34]["excluded"] = True
        row = next(r for r in diagnose(snapshot,limit=200)["items"] if r["attribute_key"] == "attr_034")
        self.assertEqual(row["reason"],"source_out_of_scope")
        self.assertEqual(row["sources"][0]["table_name"],"orders")
        self.assertEqual(row["type_evidence"],[])
        self.assertIsNone(row["proposal"])

    async def test_revision_bound_pages_refuse_changes_and_keep_all_keys(self):
        await self.seed_mapping_fixture()
        first = await self.diagnostic()
        second = await self.diagnostic(offset=100, expected_revision=first["expected_revision"])
        keys = [(row["object_key"], row["attribute_key"]) for row in first["items"] + second["items"]]
        self.assertEqual(len(keys), 134)
        self.assertEqual(len(set(keys)), 134)
        with self.assertRaises(BadRequestException):
            await self.diagnostic(offset=100)
        async with self.session() as db:
            (await db.get(models.OntologyAttribute, 1034)).description = "synthetic metadata change"
            await db.commit()
        with self.assertRaises(BadRequestException):
            await self.diagnostic(offset=100, expected_revision=first["expected_revision"])
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 34)

    async def test_http_permission_dependency_refuses_diagnostic_before_snapshot(self):
        app = FastAPI()
        app.include_router(core.router)

        async def database():
            async with self.session() as db:
                yield db

        app.dependency_overrides[get_db] = database
        app.dependency_overrides[get_current_user] = lambda: self.user
        app.dependency_overrides[get_current_identity] = lambda: self.user
        with patch("app.deps.resolve_permission_scope", AsyncMock(return_value=("project", 7))), \
             patch("app.deps.AuthorizationService.has_permission", AsyncMock(return_value=False)), \
             patch("services.gewu_native_mappings.load_snapshot", AsyncMock()) as snapshot:
            # Keep require_permission real. Only its identity and authorization data sources are synthetic.
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture.invalid") as client:
                response = await client.get("/9/mapping-diagnostic", params={"project_id": 7})
                self.assertEqual(response.status_code, 403, response.text)
                self.assertIn("缺少权限", response.json()["detail"])
            snapshot.assert_not_awaited()

    async def test_saved_definition_with_compile_rejection_is_not_executable(self):
        await self.seed_mapping_fixture()
        request = await self.mapping_request()
        request["field_mappings"] = request["field_mappings"][:1]
        with patch("services.tools.adapters.ontology._auto_compile_mapping_rules_after_write", AsyncMock(
            return_value={"generated_count": 0, "rejected_count": 1, "rejected_items": [
                {"mapping_definition_id": request["field_mappings"][0]["id"], "reason": "synthetic compiler rejection"}]}
        )):
            result = await self.execute("field_mappings", request)
        self.assertEqual(result.code, 200, result.message)
        self.assertEqual(result.data["saved_mapping_count"], 1)
        self.assertEqual(result.data["deterministic_completion"]["compile"]["rejected_count"], 1)
        after = await self.diagnostic(limit=200)
        self.assertEqual(after["totals"]["definition_present"], 35)
        self.assertEqual(after["totals"]["rule_executable"], 0)

    async def test_project_scope_denied_before_metadata_loading(self):
        from app.exceptions import ForbiddenException
        with patch.object(core, "verify_project_access", AsyncMock(side_effect=ForbiddenException("synthetic denial"))), \
             patch("services.gewu_native_mappings.load_snapshot", AsyncMock()) as snapshot:
            with self.assertRaises(ForbiddenException):
                await self.diagnostic()
            snapshot.assert_not_awaited()
