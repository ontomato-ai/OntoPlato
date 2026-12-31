"""Persist logical JOIN and UNION plans, freeze them, and verify PostgreSQL sync.

From this backend, run with ``TEST_LOGICAL_COMPOSITION_DATABASE_URL`` (a local
``postgresql://`` URI for a test-named database) and
``python -m pytest -q tests/integration/test_logical_composition_sync_postgres.py``.
Install both backends' Python dependencies. The PostgreSQL role must be able to
create/drop a temporary database and install pgvector in that database.
"""

import asyncio
import hmac
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from uuid import uuid4

import pytest


@pytest.fixture
def postgres_url():
    value = os.getenv("TEST_LOGICAL_COMPOSITION_DATABASE_URL")
    if not value:
        pytest.skip("set TEST_LOGICAL_COMPOSITION_DATABASE_URL to opt in to local PostgreSQL")

    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import make_url

    url = make_url(value)
    if (url.drivername != "postgresql" or url.host not in {"127.0.0.1", "::1"}
            or url.query or "test" not in (url.database or "").lower()):
        pytest.fail("expected a postgresql:// URI for a loopback, test-named database, without query options")

    name = f"composition_test_{uuid4().hex}"
    with psycopg.connect(value, autocommit=True, connect_timeout=5) as admin:
        assert admin.execute("SELECT current_database()").fetchone() == (url.database,)
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            yield url.set(database=name).render_as_string(hide_password=False)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


async def _seed_source(db, project_id, name, rows):
    from app.models import DataSource, DatasourceRow, SourceDataRevision, TableSchema

    source = DataSource(project_id=project_id, name=name, type="csv", config={})
    db.add(source)
    await db.flush()
    revision = SourceDataRevision(project_id=project_id, datasource_id=source.id,
                                  content_fingerprint=f"fixture-{name}", origin="fixture", row_count=len(rows))
    db.add(revision)
    db.add(TableSchema(data_source_id=source.id, table_name=name, row_count=len(rows), columns=[
        {"name": key, "type": "integer" if isinstance(value, int) else "string"}
        for key, value in rows[0].items()
    ]))
    await db.flush()
    source.current_data_revision_id = revision.id
    db.add_all(DatasourceRow(datasource_id=source.id, table_name=name, row_index=index,
                            row_data=row, data_revision_id=revision.id) for index, row in enumerate(rows))
    return source.id, name, revision.id


async def _persist_composition(db, sessions, kind):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import select

    from app.api.ontology.composition import router
    from app.database import _DEFAULT_PERMISSIONS, get_db
    from app.deps import get_current_identity
    from app.models import OntologyAttribute, OntologyEntity, OntologyModel, Project, User
    from app.models import OntologyFieldMapping, OntologyGraphLayout
    from app.models.roles import Permission

    actor = User(username="composition_fixture", password_hash="unused-fixture", is_superuser=True)
    project = Project(name="Composition acceptance", work_dir="tests")
    permission = next(item for item in _DEFAULT_PERMISSIONS if item["code"] == "ontology.model.edit")
    db.add_all([actor, project, Permission(**permission)])
    await db.flush()
    ontology = OntologyModel(project_id=project.id, namespace="composition_acceptance", model_json={}, status="draft")
    db.add(ontology)
    await db.flush()
    entity = OntologyEntity(project_id=project.id, ontology_id=ontology.id, entity_key="sales_order",
                            name_en="Sales order", name_zh="Sales order", source_refs=[])
    db.add(entity)
    await db.flush()
    db.add_all(OntologyAttribute(ontology_id=ontology.id, entity_id=entity.id, attr_key=key,
                                 name_en=key, name_zh=key, data_type=data_type)
               for key, data_type in [("order_number", "integer"), ("label", "string")])
    left_rows = ([{"id": 100, "title": "Branch A shared"}, {"id": 200, "title": "Branch A unique"}]
                 if kind == "union" else [{"id": 100}, {"id": 200}])
    left = await _seed_source(db, project.id, "orders", left_rows)
    right = await _seed_source(db, project.id, "order_detail", [
        {"order_id": 100, "label": "Matched detail"}, {"order_id": 300, "label": "Orphan detail"},
    ])
    await db.commit()
    sources = [f"{source_id}::{table}" for source_id, table, _ in (left, right)]
    plan = {"kind": kind, "target": entity.entity_key, "sources": sources, "key_fields": ["order_number"], "columns": [
        {"name": "order_number", "target": "order_number", "type": "integer"},
        {"name": "label", "target": "label", "type": "string"},
    ]}
    if kind == "join":
        plan["joins"] = [{"type": "left", "leftTable": sources[0], "leftField": "id", "rightField": "order_id"}]
        plan["columns"][0]["projection"] = {"table": sources[0], "field": "id"}
        plan["columns"][1]["projection"] = {"table": sources[1], "field": "label"}
    else:
        plan["columns"][0]["inputs"] = ["id", "order_id"]
        plan["columns"][1]["inputs"] = ["title", "label"]
    payload = {"project_id": project.id, "ontology_id": ontology.id,
               "composition_target": entity.entity_key, "composition_plan": plan}

    async def get_test_db():
        async with sessions() as session:
            yield session

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[get_current_identity] = lambda: actor
    params = {"project_id": project.id}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        reviewed = await client.post("/object-composition/preview", params=params, json=payload)
        assert reviewed.status_code == 200, reviewed.text
        preview = reviewed.json()["data"]
        assert preview["outcome"] == "preview_only"
        feedback = preview["feedback"]
        assert feedback["disposition"] == "ready"
        if kind == "join":
            assert feedback["sample"] == [
                {"order_number": 100, "label": "Matched detail"}, {"order_number": 200, "label": None},
            ]
        else:
            assert feedback["evidence_scope"] == "metadata_only"

        digest = preview["feedback"]["preview_plan_digest"]
        save = {**payload, "expected_preview_plan_digest": digest}
        endpoint = "/object-composition/materialize"
        unauthorized = await client.post(endpoint, params=params, json={**save, "platform_approval": "invalid"})
        assert unauthorized.status_code == 400, unauthorized.text
        async with sessions() as check:
            assert await check.scalar(select(OntologyGraphLayout.id)) is None
            assert await check.scalar(select(OntologyFieldMapping.id)) is None

        body = json.dumps([project.id, ontology.id, digest, int(time.time()) + 60], separators=(",", ":"))
        signature = hmac.digest(os.environ["PLATFORM_ASSERTION_SECRET"].encode(),
                                ("gewu.composition.v1:" + body).encode(), "sha256").hex()
        applied = await client.post(endpoint, params=params, json={**save, "platform_approval": f"{signature}.{body}"})
        assert applied.status_code == 200, applied.text
        assert applied.json()["data"]["outcome"] == "applied", applied.text
        replay = await client.post(endpoint, params=params, json={**save, "platform_approval": f"{signature}.{body}"})
        assert replay.status_code == 400 and "GEWU_COMPOSITION_PREVIEW_CHANGED" in replay.text, replay.text
    return actor.id, project.id, ontology.id, entity.id, left, right


async def _freeze_published_fixture(db, actor_id, project_id, ontology_id):
    from app.api.ontology.release_candidates import _freeze_working_copy, _publish_approved_release
    from app.models import OntologyReleaseValidationSnapshot, User

    actor = await db.get(User, actor_id)
    candidate, created = await _freeze_working_copy(db, project_id, ontology_id, "1.0.0", "Composition acceptance", actor)
    assert created and candidate.release_content_hash
    # Seed the validation result and approval; use the actual publisher to persist
    # the formal version. The validation worker and approval UI are separate tests.
    snapshot = OntologyReleaseValidationSnapshot(
        project_id=project_id, ontology_id=ontology_id, candidate_id=candidate.id, validation_no=1,
        policy_key="fixture", policy_version="1", release_content_hash=candidate.release_content_hash,
        input_fingerprint="fixture", source_context_hash="fixture", target_context_hash="fixture",
        llm_runtime_fingerprint="fixture", snapshot_hash=uuid4().hex, quality_status="passed",
    )
    db.add(snapshot)
    await db.flush()
    candidate.active_validation_snapshot_id = snapshot.id
    candidate.validation_status = "completed"
    candidate.release_quality_status = "passed"
    candidate.status = "approved"
    candidate.publication_plan = {**candidate.publication_plan, "target_eligibility": {"*": "ready"}}
    await _publish_approved_release(db, candidate, snapshot, None, actor, binding_verified=True)
    assert candidate.status == "published" and candidate.ontology_version_id
    return candidate.id, snapshot.id, candidate.release_content_hash


async def _publication_plan(url, kind):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.api.plugin_runtime_context import _build_publication_plan
    from app.models import DataSource, OntologyEntity, OntologyFieldMapping, OntologyGraphLayout
    from services.platform_object_id import render_platform_id

    engine = create_async_engine(url.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            actor_id, project_id, ontology_id, entity_id, left, right = await _persist_composition(db, sessions, kind)
        async with sessions() as db:
            assert set((await db.scalars(select(DataSource.id))).all()) == {left[0], right[0]}
            layout = (await db.scalars(select(OntologyGraphLayout))).one()
            assert layout.node_positions["union"]["kind"] == kind
            mappings = (await db.scalars(select(OntologyFieldMapping))).all()
            assert len(mappings) == (2 if kind == "join" else 4)
            assert {item.datasource_id for item in mappings} == {left[0], right[0]}
            candidate_id, snapshot_id, content_hash = await _freeze_published_fixture(db, actor_id, project_id, ontology_id)

            # An unpublished draft edit must not leak into the frozen plan.
            entity = await db.get(OntologyEntity, entity_id)
            entity.entity_key = "unpublished_order"
            await db.commit()
        async with sessions() as db:
            plan = await _build_publication_plan(
                project_id=project_id, db=db, scope_type="full", runtime_mode="execution",
                scope_config={"release_candidate_id": candidate_id, "release_content_hash": content_hash},
            )
    finally:
        await engine.dispose()

    assert plan["version_binding"]["release_candidate_id"] == candidate_id
    assert plan["version_binding"]["release_validation_snapshot_id"] == snapshot_id
    assert plan["version_binding"]["release_content_hash"] == content_hash
    assert {(scan["datasource_id"], scan["table_name"], scan["data_revision_id"]) for scan in plan["sources"]} == {left, right}
    klass, = plan["ontology"]["classes"]
    assert klass["class_name"] == "sales_order"
    identity = klass["identity_rule"]
    assert identity["composition"]["kind"] == kind
    assert identity["primary_source_table"] == left[1]
    label_branches = [rule["mapping_ir"]["composition"]["branch_alias"] for rule in plan["mapping"]["rules"]
                      if rule["mapping_ir"]["target_ref"]["field_name"] == "label"]
    if kind == "join":
        assert identity["strategy"] == "single_table"
        assert identity["composition"].get("driver_alias", "c0") == "c0"
        assert label_branches == ["c1"]
        operands = [(100, "Matched detail", {}), (200, None, {})]
    else:
        assert identity["strategy"] == "multi_table_merge"
        assert sorted(label_branches) == ["c0", "c1"]
        extra, = identity["source_key_mappings"]
        assert (extra["datasource_id"], extra["table_name"], extra["source_key_fields"], extra["materialize_rows"]) == (
            right[0], right[1], ["order_id"], True,
        )
        first, second = identity["source_constants"], extra["source_constants"]
        assert first["composition_source"] != second["composition_source"]
        operands = [(100, "Branch A shared", first), (200, "Branch A unique", first),
                    (100, "Matched detail", second), (300, "Orphan detail", second)]
    expected = [(render_platform_id(identity["id_expression"], {left[1]: {"id": key, **branch}}), key, label)
                for key, label, branch in operands]
    assert len({row[0] for row in expected}) == len(expected) and all(row[0] for row in expected)
    return plan, expected


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["join", "union"])
def test_persisted_logical_composition_from_frozen_release_reaches_postgresql(postgres_url, monkeypatch, kind):
    import psycopg

    from app.database_schema import prepare_database_schema

    monkeypatch.setenv("ONTOLOGY_MODELING_DECISION_HMAC_KEY", secrets.token_hex(32))
    monkeypatch.setenv("PLATFORM_ASSERTION_SECRET", secrets.token_hex(32))
    assert prepare_database_schema(postgres_url) == "initialized"
    plan, expected = asyncio.run(_publication_plan(postgres_url, kind))
    script = Path(__file__).resolve()
    sync_backend = script.parents[4] / "sync-engine" / "backend"
    result = subprocess.run(
        [sys.executable, str(script)], cwd=sync_backend, capture_output=True, encoding="utf-8", timeout=60,
        input=json.dumps({"url": postgres_url, "plan": plan}),
        env={**os.environ, "PYTHONPATH": str(sync_backend), "PYTHONIOENCODING": "utf-8",
             "MAIN_BACKEND_API_BASE": "http://127.0.0.1:1/api/v1"},
    )
    assert result.returncode == 0, result.stderr or result.stdout
    receipt = json.loads(result.stdout)
    assert receipt["objects_written"] == len(expected), receipt
    assert receipt["failed_row_count"] == 0, receipt
    assert receipt["write_outcome"] == "completed", receipt
    with psycopg.connect(postgres_url) as conn:
        run = conn.execute("SELECT plan_checksum, status FROM composition_stage.pipeline_runs WHERE run_id = %s",
                           ("composition",)).fetchone()
        rows = conn.execute("SELECT object_id, order_number, label FROM composition_target.sales_order").fetchall()
    assert run == (plan["plan_checksum"], "completed")
    assert sorted(rows) == sorted(expected)


async def _sync(url, plan):
    import psycopg

    from app.database import PostgresRuntime
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    from app.sources.postgres import PostgresSourceReader
    from app.sources.reader_factory import build_source_reader_registry
    from app.targets.plugins.postgresql.sink import PostgreSQLSink

    runtime = PostgresRuntime(url, schema="composition_stage")
    sink = PostgreSQLSink({"id": 1, "target_type": "postgresql", "config": {
        "schema": "composition_target", "sync_execution_policy": {"ddl_mode": "auto"},
    }}, connection_factory=lambda _: psycopg.connect(url))
    try:
        runtime.initialize()
        registry = build_source_reader_registry(
            postgres_reader=PostgresSourceReader(lambda: psycopg.connect(url)),
            project_id=plan["project_id"], plan=plan, release_batch_id=None,
        )
        pipeline = PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
                                        source_reader_factory=registry.create, source_batch_size=1, sink_batch_size=1)
        return await pipeline.execute(plan=plan, run_id="composition", release_batch_id=None, sink=sink)
    finally:
        await sink.abort(RuntimeError("fixture cleanup"))
        runtime.close()


if __name__ == "__main__":
    # The two backends use the same top-level `app` package; only the JSON wire
    # plan and local PostgreSQL are shared with this sync backend subprocess.
    print(json.dumps(asyncio.run(_sync(**json.load(sys.stdin)))))
