"""Thin native API contract around the existing logical composition service."""
import asyncio
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api.ontology import composition
from app.api.ontology.composition import ObjectCompositionRequest, ObjectCompositionSaveRequest
from app.exceptions import BadRequestException


class _DB:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


def _request(**extra):
    return ObjectCompositionRequest(**{
        "ontology_id": 9, "composition_target": "channel_store",
        "composition_plan": {"kind": "union", "target": "channel_store", "sources": ["1::a", "2::b"],
                             "columns": [{"name": "store_key", "target": "store_key", "inputs": ["a_id", "b_id"]}]},
        "key_fields": ["store_key"], **extra,
    })


def _proof(digest, *, project=7, ontology=9, seconds=60):
    body = json.dumps([project, ontology, digest, int(time.time()) + seconds], separators=(",", ":"))
    return hmac.new(b"fixture", ("gewu.composition.v1:" + body).encode(), hashlib.sha256).hexdigest() + "." + body


def _save_request(digest="a" * 64, *, request=None, proof=None):
    return ObjectCompositionSaveRequest(
        **(request or _request()).model_dump(exclude={"expected_preview_plan_digest"}),
        expected_preview_plan_digest=digest,
        platform_approval=_proof(digest) if proof is None else proof,
    )


def _patch_access(monkeypatch):
    seen = []

    async def verify(project_id, user, db):
        seen.append(("verify", project_id, user.id))

    async def edit(db, user, project_id):
        seen.append(("edit", project_id, user.id))

    monkeypatch.setattr(composition, "verify_project_access", verify)
    from app.api.ontology import core
    monkeypatch.setattr(core, "_ensure_global_ontology_edit", edit)
    monkeypatch.setattr("app.api.platform_bridge._secret", lambda: b"fixture")
    return seen


def test_request_is_strict_and_project_is_bound_by_the_route(monkeypatch):
    request = _request(project_id=99, replace_existing_mappings=False)
    with pytest.raises(BadRequestException, match="不属于当前项目"):
        composition._payload(request, 7)
    payload = composition._payload(_request(), 7)
    assert payload["project_id"] == 7
    assert payload["ontology_id"] == 9
    assert payload["composition_target"] == "channel_store"
    with pytest.raises(ValidationError):
        _request(current_user_id=42)
    with pytest.raises(ValidationError):
        _request(project_id="not-an-int")
    with pytest.raises(ValidationError):
        _request(conversation_id="spoofed")
    with pytest.raises(ValidationError):
        _request(platform_approval="unused")


def test_logical_preview_passes_scope_and_does_not_write(monkeypatch):
    seen = _patch_access(monkeypatch)
    db = _DB()
    user = SimpleNamespace(id=42)
    received = {}

    async def preview(db_arg, payload, conversation, *, native):
        assert native
        received.update(payload=payload, conversation=conversation)
        return {"success": True, "outcome": "preview_only", "feedback": {"plan_digest": "a" * 64}}, "completed", True

    monkeypatch.setattr(composition, "preview_composition", preview)
    response = asyncio.run(composition.preview_object_composition(7, _request(), user, db))
    assert response.data["outcome"] == "preview_only"
    assert received["payload"]["project_id"] == 7
    assert received["conversation"].project_id == 7 and received["conversation"].user_id == 42
    assert seen == [("verify", 7, 42), ("edit", 7, 42)]
    assert db.commits == 0 and db.rollbacks == 0


def test_logical_preview_refusal_never_reports_success(monkeypatch):
    _patch_access(monkeypatch)

    async def preview(*_args, **_kwargs):
        return {"success": False, "error": "组合来源不可见"}, "validation_failed", False

    monkeypatch.setattr(composition, "preview_composition", preview)
    with pytest.raises(BadRequestException, match="组合来源不可见"):
        asyncio.run(composition.preview_object_composition(7, _request(), SimpleNamespace(id=42), _DB()))


def test_logical_materialize_is_scoped_committed_once_and_returns_identity_receipt(monkeypatch):
    seen = _patch_access(monkeypatch)
    db = _DB()
    user = SimpleNamespace(id=42)
    received = {}
    receipt = {"success": True, "outcome": "applied", "target": "channel_store",
               "identity_rule": {"strategy": "multi_table_merge"}, "mapping_count": 2}

    async def materialize(db_arg, payload, conversation, *, native):
        assert native and "platform_approval" not in payload
        received.update(payload=payload, conversation=conversation)
        return receipt, "completed", True

    monkeypatch.setattr(composition, "materialize", materialize)
    response = asyncio.run(composition.materialize_object_composition(7, _save_request(), user, db))
    assert response.data == receipt
    assert received["payload"]["project_id"] == 7
    assert received["conversation"].user_id == 42
    assert seen == [("verify", 7, 42), ("edit", 7, 42)]
    assert db.commits == 1 and db.rollbacks == 0


def test_logical_materialize_refusal_and_exception_roll_back(monkeypatch):
    _patch_access(monkeypatch)

    async def refused(*_args, **_kwargs):
        return {"success": False, "error": "不能替换旧映射"}, "validation_failed", False

    monkeypatch.setattr(composition, "materialize", refused)
    db = _DB()
    with pytest.raises(BadRequestException, match="不能替换旧映射"):
        asyncio.run(composition.materialize_object_composition(7, _save_request(), SimpleNamespace(id=42), db))
    assert db.commits == 0 and db.rollbacks >= 1

    async def broken(*_args, **_kwargs):
        raise RuntimeError("database failed")

    monkeypatch.setattr(composition, "materialize", broken)
    db = _DB()
    with pytest.raises(RuntimeError, match="database failed"):
        asyncio.run(composition.materialize_object_composition(7, _save_request(), SimpleNamespace(id=42), db))
    assert db.commits == 0 and db.rollbacks >= 1


@pytest.mark.parametrize("proof", ["forged", _proof("b" * 64), _proof("a" * 64, project=8), _proof("a" * 64, seconds=-1)])
def test_platform_approval_must_match_unexpired_bound_receipt(monkeypatch, proof):
    _patch_access(monkeypatch)
    with pytest.raises(BadRequestException, match="平台确认无效|确认目标不符或已过期"):
        asyncio.run(composition.materialize_object_composition(7, _save_request(proof=proof), SimpleNamespace(id=42), _DB()))


@pytest.fixture
def composition_db(monkeypatch):
    pytest.importorskip("aiosqlite")
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from services import modeling_operation_feedback

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    compiler = engine.dialect.type_compiler_instance
    compiler.visit_JSONB = compiler.visit_JSON
    _patch_access(monkeypatch)
    monkeypatch.setattr(modeling_operation_feedback, "_signing_key", lambda: b"fixture-preview")
    yield engine, async_sessionmaker(engine, expire_on_commit=False)
    asyncio.run(engine.dispose())


async def _seed_composition(engine, session, *, direct=True):
    from sqlalchemy.schema import CreateTable
    from app import models
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
    from app.models.ontology_modeling_scope import OntologyModelingScopeRule, OntologyModelingScopeState

    async with engine.begin() as conn:
        for model in (models.Project, models.OntologyModel, models.OntologyGraphLayout, models.OntologyEntity,
                      models.OntologyDomain,
                      models.OntologyAttribute, models.OntologyFieldMapping, models.OntologyLock, models.AuditLog,
                      models.OntologyVersion, models.DataSource, models.TableSchema, OntologyMappingRuleVersion,
                      OntologyModelingScopeRule, OntologyModelingScopeState):
            ddl = str(CreateTable(model.__table__).compile(dialect=engine.dialect))
            await conn.exec_driver_sql(ddl.replace("::jsonb", ""))
    async with session() as db:
        db.add_all([
            models.Project(id=7, name="fixture", work_dir=".", config={"active_ontology_id": 9}),
            models.OntologyModel(id=9, project_id=7, namespace="fixture", model_json={"classes": []}),
            models.DataSource(id=1, project_id=7, name="first", type="csv", config={}, status="connected"),
            models.DataSource(id=2, project_id=7, name="second", type="mysql", config={}, status="connected"),
            models.TableSchema(data_source_id=1, table_name="a", columns=[{"name": "a_id"}, {"name": "prior_id"}]),
            models.TableSchema(data_source_id=2, table_name="b", columns=[{"name": "b_id"}]),
            models.OntologyEntity(id=21, project_id=7, ontology_id=9, entity_key="channel_store",
                                  name_en="channel_store", name_zh="门店"),
            models.OntologyAttribute(id=31, entity_id=21, ontology_id=9, attr_key="store_key",
                                     name_en="store_key", name_zh="门店键", data_type="varchar"),
        ])
        if direct:
            db.add(models.OntologyFieldMapping(id=11, project_id=7, ontology_id=9, entity_id=21, attribute_id=31,
                                              mapping_key="prior_mapping", mapping_type="direct", datasource_id=1,
                                              table_name="a", field_name="prior_id", raw_payload={}))
        await db.commit()


def test_native_union_cross_source_preview_and_atomic_save(composition_db):
    from sqlalchemy import func, select
    from app import models
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion

    async def run():
        engine, session = composition_db
        await _seed_composition(engine, session)
        user = SimpleNamespace(id=42)
        request = _request(replace_existing_mappings=True)
        async with session() as db:
            feedback = (await composition.preview_object_composition(7, request, user, db)).data["feedback"]
            digest = feedback["preview_plan_digest"]
            assert feedback["evidence_scope"] == "metadata_only"
            assert feedback["source_tables"] == [{"datasource_id": 1, "table_name": "a"}, {"datasource_id": 2, "table_name": "b"}]
            assert feedback["affected_mappings"] == ["prior_mapping"]
            assert feedback["requires_existing_mapping_replacement"] is True
            assert feedback["affected_mapping_details"][0]["field_name"] == "prior_id"
            assert not db.new and not db.dirty
            assert await db.scalar(select(func.count()).select_from(models.OntologyGraphLayout)) == 0
            assert await db.scalar(select(func.count()).select_from(OntologyMappingRuleVersion)) == 0
        async with session() as db:
            with pytest.raises(BadRequestException, match="须重新预览"):
                await composition.materialize_object_composition(7, _save_request(digest, request=request),
                                                                   SimpleNamespace(id=99), db)
        async with session() as db:
            with pytest.raises(BadRequestException, match="须重新预览"):
                await composition.materialize_object_composition(7, _save_request(digest, request=_request()), user, db)
        async with session() as db:
            prior = await db.get(models.OntologyFieldMapping, 11)
            prior.field_name = "a_id"
            await db.commit()
        async with session() as db:
            with pytest.raises(BadRequestException, match="须重新预览"):
                await composition.materialize_object_composition(7, _save_request(digest, request=request), user, db)
            assert await db.scalar(select(func.count()).select_from(models.OntologyGraphLayout)) == 0
        async with session() as db:
            feedback = (await composition.preview_object_composition(7, request, user, db)).data["feedback"]
            response = await composition.materialize_object_composition(
                7, _save_request(feedback["preview_plan_digest"], request=request), user, db,
            )
            assert response.data["outcome"] == "applied"
            assert response.data["identity_rule"]["strategy"] == "multi_table_merge"
            assert response.data["mapping_count"] == 2
        async with session() as db:
            assert (await db.get(models.OntologyFieldMapping, 11)).scope_suppressed
            assert await db.scalar(select(func.count()).select_from(models.OntologyGraphLayout)) == 1
            assert await db.scalar(select(func.count()).select_from(models.DataSource)) == 2

    asyncio.run(run())


def test_native_union_refuses_incomplete_ambiguous_unapproved_or_locked_plans(composition_db):
    from sqlalchemy import func, select
    from app import models

    async def run():
        engine, session = composition_db
        await _seed_composition(engine, session)
        user = SimpleNamespace(id=42)
        async with session() as db:
            request = _request()
            request.composition_plan["columns"][0]["inputs"][1] = None
            with pytest.raises(BadRequestException, match="缺少业务键"):
                await composition.preview_object_composition(7, request, user, db)
            request.composition_plan["columns"][0]["inputs"][1] = "not_visible"
            with pytest.raises(BadRequestException, match="GEWU_COMPOSITION_SOURCE_SCOPE"):
                await composition.preview_object_composition(7, request, user, db)
            request.composition_plan["sources"][1] = "999::b"
            request.composition_plan["columns"][0]["inputs"][1] = "b_id"
            with pytest.raises(BadRequestException, match="当前项目建模范围"):
                await composition.preview_object_composition(7, request, user, db)
            request = _request()
            result = await composition.preview_object_composition(7, request, user, db)
            digest = result.data["feedback"]["preview_plan_digest"]
            save_result = await composition.materialize_object_composition(7, _save_request(digest), user, db)
            assert save_result.data["outcome"] == "needs_confirmation"
            assert await db.scalar(select(func.count()).select_from(models.OntologyGraphLayout)) == 0
            db.add(models.OntologyLock(project_id=7, ontology_id=9, target_type="entity", target_key="channel_store"))
            await db.commit()
            with pytest.raises(BadRequestException, match="锁定"):
                await composition.materialize_object_composition(7, _save_request(digest), user, db)
            assert await db.scalar(select(func.count()).select_from(models.OntologyGraphLayout)) == 0

    asyncio.run(run())


def test_native_join_keeps_bounded_execution_and_requires_matching_receipt(composition_db, monkeypatch):
    from services import canvas_composition_dataset

    async def read_only_join(db, *, project_id, request, preview):
        assert preview and project_id == 7 and request.kind == "join"
        assert request.columns[0].field == "a_id"
        return {"sample": [{"store_key": "example"}], "row_count": 1}

    monkeypatch.setattr(canvas_composition_dataset, "materialize_canvas_composition", read_only_join)

    async def run():
        engine, session = composition_db
        await _seed_composition(engine, session, direct=False)
        user = SimpleNamespace(id=42)
        request = _request()
        request.composition_plan.update(kind="join", joins=[{
            "type": "left", "leftTable": "1::a", "leftField": "a_id", "rightField": "b_id",
        }], columns=[{"name": "store_key", "target": "store_key", "projection": {"table": "1::a", "field": "a_id"}}])
        async with session() as db:
            result = await composition.preview_object_composition(7, request, user, db)
            feedback = result.data["feedback"]
            assert feedback["sample"] == [{"store_key": "example"}]
            assert feedback["evidence_scope"] == "bounded_execution"
            with pytest.raises(BadRequestException, match="须重新预览"):
                await composition.materialize_object_composition(7, _save_request(request=request), user, db)
            save_result = await composition.materialize_object_composition(
                7, _save_request(feedback["preview_plan_digest"], request=request), user, db,
            )
            assert save_result.data["identity_rule"]["strategy"] == "single_table"

    asyncio.run(run())


def test_only_proven_union_branch_token_is_exempt_from_physical_identity_schema():
    from app.services.ontology_mapping.identity_contract import identity_rule_schema_issues
    from services.platform_object_id import platform_identity_rule

    records = [{"datasource_id": 1, "table_name": "orders", "field_names": ["id"]},
               {"datasource_id": 2, "table_name": "orders_b", "field_names": ["order_id"]}]
    rule = platform_identity_rule({
        "strategy": "multi_table_merge", "datasource_id": 1, "primary_source_table": "orders",
        "source_key_fields": ["id"], "source_constants": {"composition_source": "branch_aaaaaaaaaaaaaaaa"},
        "source_key_mappings": [{"datasource_id": 2, "table_name": "orders_b", "source_key_fields": ["order_id"]}],
        "composition": {"contract": "object-composition-lineage/v1", "kind": "union", "sources": [
            {"datasource_id": 1, "table_name": "orders", "branch_id": "branch_aaaaaaaaaaaaaaaa"},
            {"datasource_id": 2, "table_name": "orders_b", "branch_id": "branch_bbbbbbbbbbbbbbbb"},
        ]},
    }, "objtype_" + "a" * 32)

    def issues(identity, schema=records):
        return identity_rule_schema_issues(identity, schema_records=schema, require_schema_evidence=True)

    assert issues(rule) == []
    assert issues({**rule, "source_constants": {}})[0]["details"]["missing_fields"] == ["orders.composition_source"]
    assert issues({**rule, "composition": {**rule["composition"], "kind": "join"}})[0]["details"]["missing_fields"] == ["orders.composition_source"]
    assert issues({**rule, "id_expression": rule["id_expression"].replace("orders.id", "orders.other")})[0]["details"]["missing_fields"] == ["orders.other"]
    assert issues({**rule, "source_key_fields": ["composition_source", "id"]})[0]["code"] == "identity_source_field_not_found"
    assert issues(rule, records[:1])[0]["code"] == "identity_source_schema_not_found"
    assert issues(rule, [{**records[0], "field_names": ["unrelated"]}, records[1]])[0]["details"]["missing_fields"] == ["id"]
