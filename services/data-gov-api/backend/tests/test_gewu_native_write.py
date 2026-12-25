"""Run the GeWu structural writer in memory. No live project or LLM."""
import asyncio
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
                          models.DataSource, models.DocumentChunk, models.TableSchema, models.ConfirmedLogicalTable, models.OntologyQualityFinding,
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

    async def seed_document_source(self, datasource_id=100):
        async with self.session() as db:
            db.add(models.DataSource(id=datasource_id, project_id=7, name="资料库",
                                    type="document_source", config={}, status="connected"))
            db.add(models.DocumentChunk(
                project_id=7, datasource_id=datasource_id, document_id="doc-1",
                chunk_index=0, chunk_key="chunk-0", content="文档原文证据",
                summary="文档原文证据",
            ))
            await db.commit()

    async def seed_published_model(self, *, existing_draft=False):
        async with self.session() as db:
            model = await db.get(models.OntologyModel, 9)
            entities = []
            for index in range(12):
                entity = models.OntologyEntity(
                    ontology_id=9, project_id=7,
                    entity_key=f"SeedEntity{index}",
                    name_zh=f"种子对象{index}", name_en=f"SeedEntity{index}",
                    platform_identity_uid=f"seed_objtype_{index}",
                    source_refs=[{"identity_rule": {"rule_type": "document_concept"}}],
                )
                db.add(entity)
                entities.append(entity)
            await db.flush()
            attr_counts = [0] * len(entities)
            for index in range(139):
                entity = entities[index % len(entities)]
                attr_index = attr_counts[index % len(entities)]
                attr_counts[index % len(entities)] += 1
                db.add(models.OntologyAttribute(
                    ontology_id=9, entity_id=entity.id,
                    attr_key=f"attr_{attr_index}",
                    name_zh=f"种子属性{index}", name_en=f"attr_{index}",
                    data_type="varchar",
                ))
            for index in range(15):
                source = entities[index % len(entities)]
                target = entities[(index + 1) % len(entities)]
                db.add(models.OntologyRelationship(
                    ontology_id=9, project_id=7,
                    relationship_key=f"seed_rel_{index}",
                    source_entity_id=source.id, target_entity_id=target.id,
                    predicate_zh=f"种子关联{index}", predicate_en=f"seedrel{index}",
                    relationship_definition={"version": "object-relationship/v1", "realization": "deferred", "match": {}},
                    materialization_mode="semantic_only", materialization_status="ready",
                    decision_reason="种子关系",
                ))
            model.status = "published"
            model.version = "v1.0"
            release = models.OntologyVersion(
                ontology_id=9, version="v1.0",
                model_snapshot={"classes": [], "release_sentinel": True},
                change_summary="fixture release", change_details={},
                content_hash="c" * 64, release_manifest={},
                release_kind="published", compatibility={},
            )
            db.add(release)
            if existing_draft:
                db.add(models.OntologyModelingDraft(
                    ontology_id=9, project_id=7, draft_key="manual_canvas",
                    revision=2, title="已有草稿", status="draft",
                    payload={"objects": [{"keep": True}]}, summary={},
                ))
            await db.commit()
            return int(release.id) if release.id is not None else None

    def document_concept_batch(self, datasource_id=100):
        attribute_counts = [12, 11, 11, 11]
        objects = []
        for index, attr_count in enumerate(attribute_counts):
            objects.append({
                "class_name": f"DocConcept{index + 1}",
                "name_zh": f"文档概念{index + 1}",
                "name_en": f"DocConcept{index + 1}",
                "identity_rule": {"rule_type": "document_concept"},
                "evidence_refs": [{
                    "source_type": "document_source",
                    "datasource_id": datasource_id,
                    "document_id": "doc-1",
                    "chunk_id": "chunk-0",
                    "chunk_index": 0,
                    "snippet": "文档原文证据",
                }],
                "attributes": [{
                    "attr_key": f"field_{attr_index}",
                    "name_en": f"field_{attr_index}",
                    "name_zh": f"文档属性{index + 1}-{attr_index}",
                    "data_type": "varchar",
                } for attr_index in range(attr_count)],
            })
        relationships = []
        pairs = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3), (0, 1)]
        predicates = ["links", "relates", "references", "describes", "contains", "supports", "precedes"]
        for index, (source, target) in enumerate(pairs):
            relationships.append({
                "relationship_key": f"doc_rel_{index}",
                "source_entity_key": f"DocConcept{source + 1}",
                "target_entity_key": f"DocConcept{target + 1}",
                "predicate_en": predicates[index],
                "predicate_zh": f"文档关联{index}",
                "boundary_decision": "keep_as_relationship",
                "relationship_definition": {
                    "version": "object-relationship/v1",
                    "realization": "deferred",
                    "match": {},
                },
                "decision_reason": "文档依据",
            })
        return {"objects": objects, "relationships": relationships}

    async def read_counts(self):
        async with self.session() as db:
            snapshot = await core.get_ontology(7, 9, self.user, db)
            classes = snapshot.model_json.classes
            return (
                len(classes),
                sum(len(item.attributes) for item in classes),
                len(snapshot.model_json.relationships),
            )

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
    async def test_published_working_copy_first_write_reads_back_16_184_22(self):
        await self.seed_document_source()
        release_id = await self.seed_published_model(existing_draft=False)
        batch = self.document_concept_batch()
        result = await self.execute("batch_write", batch)
        self.assertEqual(result.code, 200, result.message)
        self.assertEqual(result.data["written"]["entity_count"], 4)
        self.assertEqual(result.data["written"]["attribute_count"], 45)
        self.assertEqual(result.data["written"]["relationship_count"], 7)
        self.assertEqual(await self.read_counts(), (16, 184, 22))
        async with self.session() as db:
            model = await db.get(models.OntologyModel, 9)
            self.assertEqual(model.status, "draft")
            document = await db.scalar(select(models.OntologyEntity).where(
                models.OntologyEntity.name_zh == "文档概念1"))
            self.assertEqual(document.evidence_refs[0]["datasource_id"], 100)
            self.assertEqual(document.source_refs[0]["identity_rule"]["rule_type"], "document_concept")
            self.assertFalse(any(ref.get("table_name") for ref in document.source_refs if isinstance(ref, dict)))
            release = await db.get(models.OntologyVersion, release_id)
            self.assertEqual(release.content_hash, "c" * 64)
            self.assertEqual(release.model_snapshot, {"classes": [], "release_sentinel": True})
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyVersion)), 1)

    async def test_published_working_copy_with_existing_draft_keeps_it_on_append(self):
        await self.seed_document_source()
        release_id = await self.seed_published_model(existing_draft=True)
        result = await self.execute("batch_write", self.document_concept_batch())
        self.assertEqual(result.code, 200, result.message)
        self.assertEqual(await self.read_counts(), (16, 184, 22))
        async with self.session() as db:
            draft = await db.scalar(select(models.OntologyModelingDraft).where(
                models.OntologyModelingDraft.draft_key == "manual_canvas"))
            self.assertEqual(draft.revision, 2)
            self.assertEqual(draft.payload, {"objects": [{"keep": True}]})
            release = await db.get(models.OntologyVersion, release_id)
            self.assertEqual(release.model_snapshot, {"classes": [], "release_sentinel": True})
            self.assertEqual(release.content_hash, "c" * 64)

    async def test_document_concept_rejects_unverifiable_evidence_with_specific_path(self):
        await self.seed_published_model(existing_draft=False)
        batch = {"objects": [{
            "class_name": "GhostDocument",
            "name_zh": "虚构文档概念",
            "identity_rule": {"rule_type": "document_concept"},
            "evidence_refs": [{
                "source_type": "document_source",
                "datasource_id": 999,
                "document_id": "missing-doc",
                "chunk_id": "missing-chunk",
                "chunk_index": 0,
            }],
        }]}
        result = await self.execute("batch_write", batch)
        self.assertEqual(result.code, 409)
        self.assertIn("文档证据无法核验", result.message)
        self.assertIn("GhostDocument", result.message)
        self.assertIn("evidence_refs[0]", result.message)
        self.assertIn("datasource_id=999", result.message)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyEntity)), 12)
            model = await db.get(models.OntologyModel, 9)
            self.assertEqual(model.status, "published")

    async def test_mixed_batch_keeps_physical_table_object_decisions_guard(self):
        await self.seed_document_source()
        async with self.session() as db:
            db.add(models.DataSource(id=200, project_id=7, name="physical", type="postgresql",
                                     config={}, status="connected"))
            for table_name in ("orders", "customers", "products"):
                db.add(models.TableSchema(
                    data_source_id=200, table_name=table_name,
                    columns=[{"name": "id", "type": "varchar", "primary_key": True}],
                    primary_key=["id"],
                ))
            await db.commit()
        batch = self.document_concept_batch()
        batch["objects"] = [
            {"class_name": "Orders", "name_zh": "订单表", "datasource_id": 200,
             "source_refs": [{"datasource_id": 200, "table_name": "orders"}]},
            {"class_name": "Customers", "name_zh": "客户表", "datasource_id": 200,
             "source_refs": [{"datasource_id": 200, "table_name": "customers"}]},
            {"class_name": "Products", "name_zh": "产品表", "datasource_id": 200,
             "source_refs": [{"datasource_id": 200, "table_name": "products"}]},
            batch["objects"][0],
        ]
        batch["relationships"] = []
        result = await self.execute("batch_write", batch)
        self.assertEqual(result.code, 409)
        self.assertIn("object_decisions", result.message)
        self.assertIn("orders", result.message)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyEntity)), 0)
    async def test_concurrent_active_working_copy_change_does_not_write(self):
        await self.seed_document_source()
        await self.seed_published_model(existing_draft=False)
        async with self.session() as db:
            db.add(models.OntologyModel(id=10, project_id=7, namespace="other",
                                        model_json={"classes": []}, status="draft"))
            await db.commit()
        from services.active_ontology import resolve_active_ontology
        started, switched = asyncio.Event(), asyncio.Event()
        calls = 0
        async def racing_resolve(db, project_id):
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                await switched.wait()
            return await resolve_active_ontology(db, project_id)
        async def switch_active_working_copy():
            await started.wait()
            async with self.session() as db:
                project = await db.get(models.Project, 7)
                project.config = {**(project.config or {}), "active_ontology_id": 10}
                await db.commit()
            switched.set()
        with patch("services.active_ontology.resolve_active_ontology", racing_resolve):
            writer = asyncio.create_task(self.execute("batch_write", self.document_concept_batch()))
            switcher = asyncio.create_task(switch_active_working_copy())
            with self.assertRaisesRegex(BadRequestException, "当前可编辑本体已变化"):
                await writer
            await switcher
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyEntity)), 12)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyAttribute)), 139)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyRelationship)), 15)
            model = await db.get(models.OntologyModel, 9)
            self.assertEqual(model.status, "published")
            self.assertIsNotNone(await db.get(models.OntologyModel, 10))
