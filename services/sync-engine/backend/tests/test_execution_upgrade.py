"""真实 PostgreSQL 上验证旧版本累计升级、幂等初始化与队列并发。

TEST_EXECUTION_DATABASE_URL 必须指向独立测试库；每个用例仅创建/删除自己的随机 schema。
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import PostgresRuntime
from app.migrations import MIGRATIONS
from app.onn_jobs import enqueue, claim, renew, CURRENT_LEASE, assert_lease
from app.snapshot_contract import freeze_context

URL = os.environ.get("TEST_EXECUTION_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="需要独立 PostgreSQL 测试库")


@pytest.fixture(params=[MIGRATIONS[0].version, "20260920_drop_m3_sync_state_tables", MIGRATIONS[-2].version])
def legacy_runtime(request):
    schema = "execution_upgrade_" + uuid4().hex[:12]
    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute(sql.SQL("create schema {} ").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("set search_path to {} ").format(sql.Identifier(schema)))
        conn.execute("create table schema_migrations(version text primary key,applied_at timestamptz not null default now())")
        for migration in MIGRATIONS[:-1]:
            with conn.transaction():
                for statement in migration.statements:
                    conn.execute(statement)
                conn.execute("insert into schema_migrations(version) values (%s)", (migration.version,))
            if migration.version == request.param:
                break
        conn.execute("""insert into plugin_contexts(project_id,source,context_payload,created_at,updated_at)
            values (919,'legacy','{"marker":"keep"}',now(),now())""")
    runtime = PostgresRuntime(URL, schema=schema)
    try:
        runtime.initialize()
        yield runtime
    finally:
        runtime.close()
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))


def test_legacy_upgrade_preserves_data_and_is_repeatable(legacy_runtime):
    runtime = legacy_runtime
    runtime.initialize()
    with runtime.connection() as conn:
        marker = conn.execute("select context_payload from plugin_contexts where project_id=919").fetchone()
        assert json.loads(marker["context_payload"])["marker"] == "keep"
        applied = conn.execute("select count(*) as count from schema_migrations").fetchone()
        assert applied["count"] == len(MIGRATIONS)
        assert conn.execute("select count(*) as count from onn_execution_jobs").fetchone()["count"] == 0


def test_sink_accounting_upgrade_preserves_legacy_processed_without_claiming_success():
    schema = "sink_accounting_upgrade_" + uuid4().hex[:12]
    runtime = None
    try:
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute(sql.SQL("create schema {} ").format(sql.Identifier(schema)))
            conn.execute(sql.SQL("set search_path to {} ").format(sql.Identifier(schema)))
            conn.execute("create table schema_migrations(version text primary key,applied_at timestamptz not null default now())")
            for migration in MIGRATIONS:
                if migration.version == "20261111_sink_commit_counts":
                    break
                with conn.transaction():
                    for statement in migration.statements:
                        conn.execute(statement)
                    conn.execute("insert into schema_migrations(version) values (%s)", (migration.version,))
            conn.execute("insert into pipeline_runs(run_id,project_id,plan_id,plan_checksum,status) values ('old',919,'p','c','sinking')")
            conn.execute("""insert into pipeline_sink_checkpoints
                (run_id,target_key,record_kind,last_key,processed_rows,status)
                values ('old','target','object','{}',17,'running')""")
        runtime = PostgresRuntime(URL, schema=schema)
        runtime.initialize()
        runtime.initialize()
        with runtime.connection() as conn:
            row = conn.execute("select processed_rows,succeeded_rows,failed_rows,accounting_contract from pipeline_sink_checkpoints where run_id='old'").fetchone()
            assert dict(row) == {"processed_rows": 17, "succeeded_rows": 0, "failed_rows": 0,
                                 "accounting_contract": "legacy-processed/v1"}
    finally:
        if runtime is not None:
            runtime.close()
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))


def test_durable_job_has_one_owner_and_stale_owner_cannot_renew(legacy_runtime):
    runtime = legacy_runtime
    with runtime.connection() as conn:
        cursor = conn.execute("""insert into onn_sync_runs(project_id,run_code,run_mode,status,
            progress_percent,selected_steps,summary,created_at,updated_at)
            values (919,'upgrade-test','one_click','pending',0,'[]','{}',now(),now())""")
        run_id = cursor.lastrowid
        enqueue(conn, 919, run_id, {}, freeze_context(919, {"project_id": 919,
            "resources": {"publication_plan": {"ontology": {}, "mapping": {}, "sources": []}}}))
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda owner: (owner, claim(runtime.connection, owner)), ["one", "two"]))
    claimed = [(owner, result) for owner, result in results if result]
    assert len(claimed) == 1
    owner = claimed[0][0]
    assert renew(runtime.connection, run_id, owner)
    with runtime.connection() as conn:
        conn.execute("update onn_execution_jobs set lease_until=now()-interval '1 second' where run_id=?", (run_id,))
    assert not renew(runtime.connection, run_id, owner)
    assert claim(runtime.connection, "new-owner")
    token = CURRENT_LEASE.set((run_id, owner))
    try:
        with pytest.raises(RuntimeError, match="租约"):
            assert_lease(runtime.connection)
    finally:
        CURRENT_LEASE.reset(token)


@pytest.mark.asyncio
async def test_optional_plugin_publish_and_execute_end_to_end(legacy_runtime, monkeypatch):
    from fastapi import FastAPI
    import httpx
    from types import SimpleNamespace
    from app.config import settings
    from app.execution_api import build_router, decode
    from app.dag_worker import claim as claim_script, execute_job
    import threading

    monkeypatch.setattr(settings, "DATA_SYNC_INTERNAL_TOKEN", "isolated-execution-test-token")
    api = FastAPI()
    api.include_router(build_router(legacy_runtime.connection, lambda *_: None, lambda: None))
    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        base = "/api/v1/application/execution"
        assert (await client.get(base + "/overview", params={"project_id": 919})).status_code == 403
        client.headers["X-Data-Sync-Token"] = settings.DATA_SYNC_INTERNAL_TOKEN
        assert (await client.post(base + "/scripts", params={"project_id": 919},
            json={"name": "demo", "language": "python", "source": "print('executed')"})).status_code == 409
        assert (await client.put(base + "/plugin", params={"project_id": 919}, json={"enabled": True})).status_code == 409
        from app.execution_plugin_package import build_package
        assert (await client.post(base + '/package/upload', files={'file': ('dag.zip', build_package(), 'application/zip')})).status_code == 200
        assert (await client.put(base + "/plugin", params={"project_id": 919}, json={"enabled": True})).status_code == 409
        response = await client.post(base + "/scripts", params={"project_id": 919},
            json={"name": "demo", "language": "python", "source": "print('executed')"})
        assert response.status_code == 200
        script_id = response.json()["data"]["id"]
        assert (await client.get(base + f"/assets/{script_id}", params={"project_id": 920})).status_code == 404
        build = claim_script(legacy_runtime.connection, "build-owner", {"python"})
        result = await execute_job(SimpleNamespace(db_conn=legacy_runtime.connection), build, threading.Event(), "build-owner")
        assert result["checksum"]
        with legacy_runtime.connection() as conn:
            conn.execute("update execution_tasks set status='completed' where id=?", (build["id"],))
        response = await client.post(base + "/dags", params={"project_id": 919},
            json={"name": "demo dag", "nodes": [{"id": "first", "script_id": script_id}]})
        assert response.status_code == 200
        dag_id = response.json()["data"]["id"]
        assert (await client.post(base + f"/dags/{dag_id}/runs", params={"project_id": 919}, json={})).status_code == 200
        job = claim_script(legacy_runtime.connection, "run-owner", {"python"})
        assert (await client.delete(base + '/package')).status_code == 409
        assert (await client.put(base + '/package', json={'enabled': False})).status_code == 409
        result = await execute_job(SimpleNamespace(db_conn=legacy_runtime.connection), job, threading.Event(), "run-owner")
        assert result["nodes"]["first"]["log"].strip() == "executed"
        assert (await client.delete(base + '/plugin', params={'project_id': 919})).status_code == 409
        with legacy_runtime.connection() as conn:
            conn.execute("update execution_tasks set status='completed' where id=?", (job['id'],))
        assert (await client.put(base + '/package', json={'enabled': False})).status_code == 200
        assert (await client.get(base + f'/assets/{script_id}', params={'project_id': 919})).status_code == 200
        assert (await client.post(base + f'/dags/{dag_id}/runs', params={'project_id': 919}, json={})).status_code == 409
        assert (await client.put(base + '/package', json={'enabled': True})).status_code == 200
        assert (await client.put(base + '/package', json={'enabled': False})).status_code == 200
        assert (await client.post(base + f'/dags/{dag_id}/runs', params={'project_id': 919}, json={})).status_code == 409
        assert (await client.delete(base + '/package')).status_code == 200
        assert (await client.put(base + '/plugin', params={'project_id': 919}, json={'enabled': True})).status_code == 409
        assert (await client.post(base + '/package/upload', files={'file': ('dag.zip', build_package(), 'application/zip')})).status_code == 200
        assert (await client.post(base + f'/dags/{dag_id}/runs', params={'project_id': 919}, json={})).status_code == 200


def test_frozen_retry_creates_only_selected_steps_and_keeps_history(legacy_runtime):
    from app.onn_jobs import clone_frozen_run
    runtime = legacy_runtime
    with runtime.connection() as conn:
        cursor = conn.execute("""insert into onn_sync_runs(project_id,run_code,run_mode,status,
            progress_percent,selected_steps,summary,created_at,updated_at)
            values (919,'retry-test','one_click','failed',100,'["data","term"]','{}',now(),now())""")
        run_id = cursor.lastrowid
        for index, key in enumerate(("data", "term")):
            conn.execute("""insert into onn_sync_run_steps(run_id,project_id,step_key,label,status,progress_percent,
                step_index,summary,result_payload,created_at,updated_at)
                values (?,919,?,?,?,100,?,'{}','{}',now(),now())""",
                (run_id, key, key, "completed" if key == "data" else "failed", index))
        enqueue(conn, 919, run_id, {}, freeze_context(919, {"project_id": 919,
            "resources": {"publication_plan": {}, "semantic_snapshot": {"assets": []}}}))
    retry_id = clone_frozen_run(runtime.connection, 919, run_id, step_keys=["term"], run_mode="retry")
    with runtime.connection() as conn:
        rows = conn.execute("select step_key from onn_sync_run_steps where run_id=?", (retry_id,)).fetchall()
        assert [r["step_key"] for r in rows] == ["term"]
        assert conn.execute("select status from onn_sync_runs where id=?", (run_id,)).fetchone()["status"] == "failed"


def test_snapshot_import_and_changed_script_lineage_requires_review(legacy_runtime):
    from app.fact_snapshots import save_snapshot
    from app.snapshot_contract import checksum
    runtime = legacy_runtime
    old = {"project_id": 919, "resources": {"publication_plan": {"project_id": 919, "mapping": {"rule": 1}}}}
    with runtime.connection() as conn:
        first = save_snapshot(conn, 919, old)
        assert not first["impact"]["requires_review"]
        second = save_snapshot(conn, 919, old)
        assert second["checksum"] == first["checksum"]
        assert conn.execute("select count(*) as n from sync_fact_snapshots where project_id=919").fetchone()["n"] == 1
        new = {"project_id": 919, "resources": {"publication_plan": {"project_id": 919, "mapping": {"rule": 2}}}}
        changed = save_snapshot(conn, 919, new)
        assert changed["impact"]["requires_review"]


def test_snapshot_revert_updates_current_head_without_copying_versions(legacy_runtime):
    from app.fact_snapshots import save_snapshot,latest_snapshot
    a={'project_id':919,'resources':{'publication_plan':{'mapping':{'rule':'A'}}}}
    b={'project_id':919,'resources':{'publication_plan':{'mapping':{'rule':'B'}}}}
    with legacy_runtime.connection() as conn:
        first=save_snapshot(conn,919,a)
        save_snapshot(conn,919,b)
        restored=save_snapshot(conn,919,a)
        same=save_snapshot(conn,919,a)
        assert latest_snapshot(conn,919)['checksum']==first['checksum']
        assert restored['revision']==same['revision']==3
        assert conn.execute('select count(*) as n from sync_fact_snapshots where project_id=919').fetchone()['n']==2


def test_dag_cancel_only_cancels_owned_child_and_revokes_lease(legacy_runtime):
    from app.execution_lifecycle import start_child,cancel_children
    with legacy_runtime.connection() as conn:
        original=conn.execute("""insert into onn_sync_runs(project_id,run_code,run_mode,status,
            progress_percent,selected_steps,summary,created_at,updated_at)
            values (919,'cancel-template','one_click','completed',100,'[]','{}',now(),now())""").lastrowid
        enqueue(conn,919,original,{},freeze_context(919,{'project_id':919,'resources':{'publication_plan':{}}}))
        conn.execute("insert into execution_assets(project_id,id,kind,name,status,payload) values (919,'dag','dag','parent','ready','{}')")
        conn.execute("""insert into execution_tasks(id,project_id,asset_id,kind,status,payload,lease_owner,lease_until)
            values ('parent',919,'dag','dag','running','{}','owner',now()+interval '45 seconds')""")
    job={'id':'parent','project_id':919}
    child=start_child(legacy_runtime.connection,job,'node',original,'owner')
    with legacy_runtime.connection() as conn:
        conn.execute("update execution_tasks set status='cancelled' where id='parent'")
        cancel_children(conn,'parent')
        assert conn.execute('select status from onn_sync_runs where id=?',(child,)).fetchone()['status']=='cancelled'
        assert conn.execute('select status from onn_sync_runs where id=?',(original,)).fetchone()['status']=='completed'
        assert conn.execute('select status from onn_execution_jobs where run_id=?',(child,)).fetchone()['status']=='cancelled'
    with pytest.raises(RuntimeError,match='取消'):start_child(legacy_runtime.connection,job,'later',original,'owner')


@pytest.mark.asyncio
async def test_retry_requires_side_effect_ack_and_keeps_finished_outputs(legacy_runtime,monkeypatch):
    from fastapi import FastAPI
    import httpx
    from app.config import settings
    from app.execution_api import build_router
    from app.execution_plugin_package import build_package
    monkeypatch.setattr(settings,'DATA_SYNC_INTERNAL_TOKEN','finish-test')
    app=FastAPI();app.include_router(build_router(legacy_runtime.connection,lambda *_:None,lambda:None))
    dag={'nodes':[{'id':'done','kind':'script','script_id':'s','depends_on':[]},
                  {'id':'retry','kind':'script','script_id':'s','depends_on':['done']}],
         'scripts':{'s':{'manifest':{'retry_safe':False}}}}
    with legacy_runtime.connection() as conn:
        conn.execute("insert into execution_assets(project_id,id,kind,name,status,payload) values (919,'dag','dag','retry','ready',?::jsonb)", (json.dumps(dag),))
        conn.execute("""insert into execution_tasks(id,project_id,asset_id,kind,status,payload,result)
            values ('failed',919,'dag','dag','failed',?::jsonb,?::jsonb)""",
            (json.dumps({'dag':dag}),json.dumps({'nodes':{'done':{'exit_code':0,'output':{'keep':1}},'retry':{'status':'failed'}}})))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test',headers={'X-Data-Sync-Token':'finish-test'}) as client:
        assert (await client.post('/api/v1/application/execution/package/upload',files={'file':('dag.zip',build_package(),'application/zip')})).status_code==200
        endpoint='/api/v1/application/execution/runs/failed/retry?project_id=919'
        assert (await client.post(endpoint,json={})).status_code==409
        response=await client.post(endpoint,json={'acknowledge_side_effects':True})
        assert response.status_code==200
        with legacy_runtime.connection() as conn:
            row=conn.execute('select payload from execution_tasks where id=?',(response.json()['data']['id'],)).fetchone()
            body=json.loads(row['payload']) if isinstance(row['payload'],str) else row['payload']
            assert body['resume_results']=={'done':{'exit_code':0,'output':{'keep':1}}}
            assert conn.execute("select status from execution_tasks where id='failed'").fetchone()['status']=='failed'
