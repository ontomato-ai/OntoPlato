"""Run the GeWu structural writer in memory. No live project or LLM."""
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
from sqlalchemy import select, func
from sqlalchemy.schema import CreateTable
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.api.ontology import core
from app import models
from app.models.knowledge_v2 import (OntologyKnowledgeReference, KnowledgeObject, KnowledgeObjectAttribute,
                                     KnowledgeRelation, KnowledgeEvidence, KnowledgeSource, KnowledgeTerm,
                                     KnowledgeRule, KnowledgeFlow, KnowledgeFlowParticipant)
from app.models.business_question import BusinessQuestion, OntologyQuestionValidation
from app.models import mapping_rule_canvas as rules
from app.models.ontology_modeling_scope import OntologyModelingScopeRule, OntologyModelingScopeState
from app.exceptions import BadRequestException, ForbiddenException


class GeWuNativeWrite(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        except ModuleNotFoundError as error:
            if error.name != "aiosqlite":
                raise
            self.skipTest("optional aiosqlite not installed")
        self.addAsyncCleanup(engine.dispose)
        # Keep PostgreSQL type aliases local to this in-memory engine.
        compiler = engine.dialect.type_compiler_instance
        compiler.visit_JSONB = compiler.visit_JSON
        async with engine.begin() as conn:
            driver = (await conn.get_raw_connection()).driver_connection
            await driver.create_function("jsonb_typeof", 1, lambda raw: "array" if isinstance(json.loads(raw or "null"), list) else None)
            await driver.create_function("jsonb_array_length", 1, lambda raw: len(json.loads(raw)))
            for model in (models.Project, models.ProjectMember, models.OntologyModel, models.OntologyDomain,
                          models.ExternalIdentity, models.OntologyChangeSet,
                          models.OntologyEntity, models.OntologyAttribute, models.OntologyRelationship,
                          models.OntologyAction, models.OntologyFunction, models.OntologyGraphLayout,
                          models.OntologyModelingDraft, models.OntologyVersion, models.OntologyLock,
                          models.OntologyFieldMapping, models.OntologyModelingEvidenceAnalysis,
                          models.DataSource, models.TableSchema, models.ConfirmedLogicalTable, models.OntologyQualityFinding,
                          models.QualityReport,
                          OntologyModelingScopeRule, OntologyModelingScopeState, models.OntologyModelingReport,
                          OntologyKnowledgeReference, BusinessQuestion, OntologyQuestionValidation,
                          KnowledgeObject, KnowledgeObjectAttribute, KnowledgeRelation, KnowledgeEvidence, KnowledgeSource,
                          KnowledgeTerm, KnowledgeRule, KnowledgeFlow, KnowledgeFlowParticipant,
                          models.GovernanceQualityFinding, rules.OntologyMappingRuleVersion,
                          rules.OntologyMappingRuleNode, rules.OntologyMappingRuleEdge,
                          rules.OntologyMappingRuleValidationRun, rules.OntologyMappingRuleValidationResult):
                ddl = str(CreateTable(model.__table__).compile(dialect=engine.dialect))
                await conn.exec_driver_sql(ddl.replace("::jsonb", ""))
        self.session = async_sessionmaker(engine, expire_on_commit=False)
        self.user = SimpleNamespace(id=4, is_superuser=True)
        async with self.session() as db:
            db.add(models.Project(id=7, name="fixture", work_dir=".", config={"active_ontology_id": 9}))
            db.add(models.OntologyModel(id=9, project_id=7, namespace="fixture", model_json={"classes": []}))
            await db.commit()
        self.access = self.enterContext(patch.object(core, "verify_project_access", AsyncMock()))

    async def execute(self, action, payload, oid=9):
        request = core.OntologyWrite(action=action, payload=payload, session_id="fixture")
        async with self.session() as db:
            return await core.write_ontology(oid, 7, request, self.user, db)

    async def test_scope_permission_and_actions(self):
        for action in ("commit_revision", "modeling_draft", "publish"):
            with self.assertRaises(ValidationError):
                await self.execute(action, {})
        with self.assertRaises(BadRequestException):
            await self.execute("apply_operations", {})
        with self.assertRaisesRegex(BadRequestException, "平台本人确认"):
            await GeWuNativeWrite.execute(self, "field_mappings", {})
        for payload in ({"entities": [{}], "current_user_id": 1}, {"entities": [{}], "project_id": 8},
                        {"entities": [{}], "skip_predicate_contract": True}):
            with self.assertRaises(BadRequestException):
                await self.execute("entities", payload)
        for oid in (0, 10):
            with self.assertRaises(BadRequestException):
                await self.execute("entities", {"entities": [{"class_name": "Order"}]}, oid)
        self.user.is_superuser = False
        with patch("app.api.ontology._common._has_project_permission", AsyncMock(return_value=False)):
            with self.assertRaises(ForbiddenException):
                await self.execute("entities", {"entities": [{"class_name": "Order"}]})

    async def test_refuses_embedded_delete_or_hide(self):
        for marker in [{'deleteFlag': 1}, {'$remove': True}, {'enabled': False}, {'op': 'delete_attribute'}]:
            with self.assertRaises(BadRequestException):
                await self.execute('batch_write', {'objects': [{'class_name': 'Member', 'attributes': [marker]}]})
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyEntity)), 0)

    async def test_first_batch_creates_the_model_not_a_canvas_draft(self):
        async with self.session() as db:
            db.add(models.Project(id=8, name="new", work_dir=".", config={}))
            await db.commit()
            request = core.OntologyWrite(action="batch_write", session_id="first",
                payload={"objects":[{"class_name":"Customer","name_zh":"客户"}]})
            result = await core.write_ontology(0, 8, request, self.user, db)
            self.assertEqual(result.code, 200, result.message)
        async with self.session() as db:
            target = await db.scalar(select(models.OntologyModel).where(models.OntologyModel.project_id == 8))
            self.assertEqual(result.data["ontology_id"], target.id)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyModelingDraft)), 0)

    async def test_failed_relation_rolls_back_even_committed_chunks(self):
        async def rejected(writer, **kwargs):
            writer.add(models.DataSource(project_id=7, name="chunk", type="http_api", config={}))
            await writer.commit()
            return {"success":False, "detail":{"validation":{"issues":[
                {"code":"invalid_relationship_predicate"}]}}}, "failed", False

        with patch("services.tools.adapters.ontology.adapter_write_ontology", rejected):
            result = await self.execute("batch_write", {"objects":[{"class_name":"Visit"}]})
        self.assertEqual(result.code, 409)
        self.assertIn("关系谓词", result.message)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.DataSource)), 0)

    async def test_bound_source_to_native_model(self):
        async with self.session() as db:
            db.add(models.DataSource(id=12,project_id=7,name="fixture",type="postgresql",config={},status="connected"))
            db.add(models.TableSchema(data_source_id=12,table_name="orders",
                columns=[{"name":"order_no","type":"varchar","primary_key":True}],primary_key=["order_no"]))
            await db.commit()
        change = {"objects":[{"class_name":"Order","name_zh":"订单","datasource_id":12,"table_name":"orders",
            "attributes":[{"name_en":"order_no","name_zh":"订单号","data_type":"varchar",
                           "source_field_refs":{"datasource_id":12,"table_name":"orders","field_name":"order_no"}}]}],
            "object_decisions":[{"source_table":"orders","decision":"core_object","target_object":"Order","reason":"每行一笔订单"}]}
        result = await self.execute("batch_write", change)
        self.assertEqual(result.code, 200, result.message)
        async with self.session() as db:
            snapshot = await core.get_ontology(7, 9, self.user, db)
            self.assertEqual(len(snapshot.model_json.classes), 1)
            self.assertEqual(snapshot.model_json.classes[0].attributes[0].name, "order_no")
            entity = await db.scalar(select(models.OntologyEntity))
            self.assertEqual(entity.source_refs[0]["table_name"], "orders")
            self.assertEqual((await db.scalar(select(models.OntologyAttribute))).name_zh, "订单号")
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyModelingDraft)), 0)
        change["objects"][0]["attributes"][0]["source_field_refs"]["field_name"] = "not_a_field"
        blocked = await self.execute("batch_write", change)
        self.assertNotEqual(blocked.code, 200)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyEntity)), 1)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyAttribute)), 1)

    async def test_five_original_actions(self):
        for action, payload in [
            ("domains", {"domains": [{"domain_key": "sales", "name_zh": "销售"}]}),
            ("batch_write", {"objects": [{"class_name": "Customer", "name_zh": "客户"}]}),
            ("entities", {"entities": [{"entity_key": "Order", "class_name": "Order", "name_zh": "订单"}]}),
            ("attributes", {"entity_key": "Order", "attributes": [
                {"attr_key": "amount", "name_en": "amount", "name_zh": "金额", "data_type": "decimal"}]}),
            ("relationships", {"relationships": [dict(relationship_key="places", source_entity_key="Customer",
                target_entity_key="Order", predicate_en="places", predicate_zh="下单", cardinality="one_to_many",
                boundary_decision="keep_as_relationship", relationship_definition={
                    "version": "object-relationship/v1", "realization": "deferred", "match": {}})]}),
        ]:
            result = await self.execute(action, payload)
            self.assertEqual(result.code, 200, (action, result.message))
            self.assertEqual(result.data["action"], action)
        async with self.session() as db:
            for table, count in [(models.OntologyDomain, 1), (models.OntologyEntity, 2),
                                 (models.OntologyAttribute, 1), (models.OntologyRelationship, 1)]:
                self.assertEqual(await db.scalar(select(func.count()).select_from(table)), count)

    async def test_native_write_and_lock(self):
        domain = {"domain_key":"sales", "name_zh":"销售"}
        response = await self.execute("domains", {"domains":[domain]})
        self.assertTrue(response.data["success"])
        async with self.session() as db:
            self.assertEqual((await db.scalar(select(models.OntologyDomain))).name_zh, "销售")
            db.add(models.OntologyLock(ontology_id=9,project_id=7,target_type="domain",target_key="sales"))
            await db.commit()
        locked = await self.execute("domains", {"domains":[{**domain, "name_zh":"已变更"}]})
        self.assertEqual(locked.code, 409)
        self.assertIn("锁定", locked.message)
        async with self.session() as db:
            self.assertEqual((await db.scalar(select(models.OntologyDomain))).name_zh, "销售")

    async def test_native_cancellation_is_not_a_successful_write(self):
        with patch("services.tools.adapters.ontology.adapter_write_ontology", AsyncMock(
            return_value=({"success": True, "outcome": "not_applied"}, "completed", True)
        )):
            response = await self.execute("entities", {"entities": [{"entity_key": "Order"}]})
            self.assertEqual(response.code, 409)
            self.assertIsNone(response.data)

    async def test_native_batch_without_intermediate_draft(self):
        change = {"objects":[{"class_name":"Order","name_zh":"订单",
                             "attributes":[{"name_en":"order_no","name_zh":"订单号","data_type":"varchar"}]}]}
        with patch("services.tools.adapters.ontology.adapter_validate_ontology_modeling_completion", AsyncMock()) as check:
            result = await self.execute("batch_write", change)
            check.assert_not_awaited()
        self.assertEqual(result.code, 200, result.message)
        self.assertEqual(result.data["written"]["entity_count"], 1)
        async with self.session() as db:
            self.assertEqual((await db.scalar(select(models.OntologyEntity))).name_zh, "订单")
            self.assertEqual((await db.scalar(select(models.OntologyAttribute))).name_zh, "订单号")
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyModelingDraft)), 0)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyVersion)), 0)
