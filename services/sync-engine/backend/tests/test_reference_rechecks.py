"""真实 PostgreSQL 上验证欠关联留痕、租约、回填及旧运行隔离。"""
import json
import os
import asyncio
from dataclasses import asdict
from types import SimpleNamespace
from uuid import uuid4

import pytest
import psycopg
from psycopg import sql

from app.database import PostgresRuntime
from app.pipeline.mapping_ir import RowOutput, RelationQualityRecord, MappingIRExecutor
from app import reference_rechecks as refs
from test_mapping_ir_executor import _plan

URL = os.environ.get('TEST_EXECUTION_DATABASE_URL')
pytestmark = pytest.mark.skipif(not URL, reason='需要独立 PostgreSQL')


@pytest.fixture
def runtime():
    runtime = PostgresRuntime(URL, schema='reference_test_' + uuid4().hex[:12])
    runtime.initialize()
    yield runtime
    runtime.drop_schema(); runtime.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('many_to_many', [False, True])
async def test_postgres_relation_batch_preserves_cardinality_and_atomic_rollback(many_to_many):
    from app.targets.base import PipelineRunContext
    from app.targets.plugins.postgresql.sink import PostgreSQLSink
    from app.targets.sql.base import SQLRelationCardinalityConflict
    schema = 'relation_batch_' + uuid4().hex[:12]
    plan = _plan()
    plan['mapping']['rules'] = []  # This fixture publishes identities and relations only.
    plan['ontology']['relationships'][0]['cardinality'] = 'many_to_many' if many_to_many else 'many_to_one'
    executor = MappingIRExecutor(plan)
    sink = PostgreSQLSink({'id': 1, 'config': {'schema': schema}},
                          connection_factory=lambda _: psycopg.connect(URL))
    try:
        await sink.open(PipelineRunContext('bulk-test',956255,None,'plan','checksum',plan))
        objects = []
        for index in (1, 2):
            objects.extend(asdict(r) for r in executor.transform_row(scan_id='ds-4676-counterparty',
                row_index=index,row={'counterparty_id':'C'+str(index),'cp':'测试'}).objects)
            objects.extend(asdict(r) for r in executor.transform_row(scan_id='ds-4676-fact',
                row_index=index,row={'trade_record_id':'T'+str(index),'price':'1','trade_date':'2026-10-28'}).objects)
        await sink.write_objects(objects)
        relation = {'relationship_key': plan['ontology']['relationships'][0]['relationship_key'],
                    'from_class':'PaperTradeRecord','to_class':'Counterparty',
                    'from_id':'paper_PaperTradeRecord:T1','to_id':'paper_Counterparty:C1'}
        assignments = [relation] * 1000 + [{**relation,'to_id':'paper_Counterparty:C2'}]
        if many_to_many:
            await sink.write_relations(assignments)
        else:
            await sink.write_relations([relation])
            with pytest.raises(SQLRelationCardinalityConflict):
                await sink.write_relations(assignments)
        projection = sink.model.relations[relation['relationship_key']]
        def value():
            with psycopg.connect(URL) as conn:
                if many_to_many:
                    return conn.execute(sql.SQL('select {} from {}.{} where {}=%s order by {}').format(
                        sql.Identifier(projection.to_column),sql.Identifier(schema),sql.Identifier(projection.table),
                        sql.Identifier(projection.from_column),sql.Identifier(projection.to_column)),
                        (relation['from_id'],)).fetchall()
                return conn.execute(sql.SQL('select {} from {}.{} where object_id=%s').format(
                    sql.Identifier(projection.column),sql.Identifier(schema),sql.Identifier(projection.table)),
                    (relation['from_id'],)).fetchone()[0]
        expected = [('paper_Counterparty:C1',),('paper_Counterparty:C2',)] if many_to_many else 'paper_Counterparty:C1'
        assert value() == expected
        # 后一语句触发外键失败时，前一语句也必须回滚，不留下半批写入。
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            await sink.write_relations([relation] * 1000 + [{**relation,
                'from_id':'paper_PaperTradeRecord:T2','to_id':'missing-parent'}])
        assert value() == expected
    finally:
        await sink.abort('acceptance test cleanup')
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute(sql.SQL('drop schema if exists {} cascade').format(sql.Identifier(schema)))


def test_pending_is_encrypted_claimed_once_and_success_requires_completed_pipeline(runtime):
    plan = _plan()
    quality = RelationQualityRecord(relationship_key='r', datasource_id=1, table_name='items',
                                    row_index=7, unmatched_join_count=1)
    output = RowOutput(source_row_key='key7', source_data={'private': 'sensitive-input'}, relation_quality=[quality])
    with runtime.connection() as conn:
        conn.execute("""insert into pipeline_runs(run_id,project_id,release_batch_id,plan_id,plan_checksum,status)
            values ('r1',1,null,'p','hash','staging')""")
    with refs.recording_scope(runtime.connection, 1, 2, plan):
        with runtime.connection() as conn: refs.record_outcomes(conn, 'r1', 'scan', [(7, output)])
    assert refs.claim(runtime.connection, 'a') is None
    with runtime.connection() as conn:
        conn.execute("update pipeline_runs set status='completed' where run_id='r1'")
        stored = conn.execute('select source_row from pending_references').fetchone()['source_row']
        assert 'sensitive-input' not in json.dumps(stored)
    claimed = refs.claim(runtime.connection, 'a')
    assert claimed and refs.claim(runtime.connection, 'b') is None
    refs.finish(runtime.connection, claimed, 'wrong-owner', 'resolved')
    with runtime.connection() as conn:
        assert conn.execute('select status from pending_references').fetchone()['status'] == 'pending'
    refs.finish(runtime.connection, claimed, 'a', 'pending', '仍等待')
    with refs.recording_scope(runtime.connection, 1, 2, plan):
        with runtime.connection() as conn:
            refs.record_outcomes(conn, 'r1', 'scan', [(7, RowOutput(source_row_key='key7', relation_quality=[
                RelationQualityRecord(relationship_key='r', datasource_id=1, table_name='items', row_index=7,
                                      materialized_relation_count=1)]))])
    refs.claim(runtime.connection, 'c')
    with runtime.connection() as conn:
        stored = conn.execute('select status,source_row from pending_references').fetchone()
        assert stored['status'] == 'resolved' and stored['source_row'] == {}


def test_relationship_recheck_does_not_rewrite_objects_or_require_llm():
    executor = MappingIRExecutor(_plan())
    output = executor._transform_row(scan_id='ds-4676-fact', row_index=7, llm_values={},
        row={'trade_record_id': 'T7', 'counterparty_id': 'C1'}, relationships_only=True)
    assert output.objects == [] and len(output.relations) == 1


def test_scope_stable_for_data_updates_and_changes_for_mapping():
    plan = _plan()
    before = refs.scope_identity(1, 2, plan)
    plan['sources'][0]['data_revision_id'] = 9
    assert refs.scope_identity(1, 2, plan) == before
    plan['mapping']['new'] = True
    assert refs.scope_identity(1, 2, plan) != before


def test_late_reference_still_retries_after_twenty_attempts(runtime):
    plan = _plan()
    output = RowOutput(source_row_key='late', source_data={'key': 'late'}, relation_quality=[
        RelationQualityRecord(relationship_key='r', datasource_id=1, table_name='items', row_index=1,
                              unmatched_join_count=1)])
    with runtime.connection() as conn:
        conn.execute("insert into pipeline_runs(run_id,project_id,plan_id,plan_checksum,status) values ('late',1,'p','hash','completed')")
    with refs.recording_scope(runtime.connection, 1, 2, plan):
        with runtime.connection() as conn:
            refs.record_outcomes(conn, 'late', 'scan', [(1, output)])
            conn.execute("update pending_references set attempts=25,created_at=now()-interval '90 days'")
    row = refs.claim(runtime.connection, 'owner')
    assert row and row['attempts'] == 26
    refs.finish(runtime.connection, row, 'owner', 'pending', '仍等待')
    with runtime.connection() as conn:
        result = conn.execute('select status,source_row,next_check_at>now() as delayed from pending_references').fetchone()
        assert result['status'] == 'pending' and result['source_row'] and result['delayed']


def test_target_lock_excludes_recheck_and_releases_after_error(runtime):
    with refs.target_write_scope(runtime.connection, 1, 2):
        with pytest.raises(RuntimeError, match='目标正在'):
            with refs.target_write_scope(runtime.connection, 1, 2):
                pytest.fail('不允许两个写者')
        with refs.target_write_scope(runtime.connection, 1, 3):
            pass
    with pytest.raises(ValueError):
        with refs.target_write_scope(runtime.connection, 1, 2):
            raise ValueError('退出')
    with refs.target_write_scope(runtime.connection, 1, 2):
        pass


def test_user_sync_waits_for_short_recheck_instead_of_failing(runtime):
    async def scenario():
        async def ordinary():
            async with refs.wait_for_target(runtime.connection, 1, 2):
                return 'acquired'
        with refs.target_write_scope(runtime.connection, 1, 2):
            task = asyncio.create_task(ordinary())
            await asyncio.sleep(0.05)
            assert not task.done()
        assert await asyncio.wait_for(task, timeout=2) == 'acquired'
    asyncio.run(scenario())


@pytest.mark.asyncio
async def test_reference_api_requires_auth_scopes_retry_and_hides_source(runtime, monkeypatch):
    from fastapi import FastAPI
    import httpx
    from app.config import settings
    monkeypatch.setattr(settings, 'DATA_SYNC_INTERNAL_TOKEN', 'reference-isolated-token')
    api = FastAPI()
    api.include_router(refs.build_router(runtime.connection))
    with runtime.connection() as conn:
        conn.execute("insert into reference_scopes(scope_key,project_id,target_id,namespace,plan) values ('scope',1,2,'ns','{}')")
        result = conn.execute("""insert into pending_references(scope_key,scan_id,row_key,row_index,relationship_key,
            source_row,last_run_id,status) values ('scope','s','k',1,'r','{"encrypted":"private"}','run','pending') returning id""")
        identity = result.fetchone()['id']
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://test') as client:
        base = '/api/v1/application/references'
        assert (await client.get(base, params={'project_id': 1, 'target_id': 2})).status_code == 403
        client.headers['X-Data-Sync-Token'] = settings.DATA_SYNC_INTERNAL_TOKEN
        response = await client.get(base, params={'project_id': 1, 'target_id': 2, 'page_size': 10})
        assert response.status_code == 200
        assert response.json()['data']['counts'] == {'pending': 1}
        assert 'private' not in response.text and 'source_row' not in response.text
        assert (await client.get(base, params={'project_id': 1, 'target_id': 2, 'page_size': 1000})).status_code == 422
        assert (await client.post(base + f'/{identity}/retry', params={'project_id': 99})).status_code == 409
        assert (await client.post(base + f'/{identity}/retry', params={'project_id': 1})).status_code == 200
        with runtime.connection() as conn:
            conn.execute("update pending_references set lease_owner='active',lease_until=now()+interval '1 minute'")
        assert (await client.post(base + f'/{identity}/retry', params={'project_id': 1})).status_code == 409


def test_excluded_target_endpoint_is_recorded_without_copying_all_success_rows(runtime):
    from app.pipeline.staging import PipelineStageRepository
    executor = MappingIRExecutor(_plan())
    output = executor.transform_row(scan_id='ds-4676-fact', row_index=7,
        row={'trade_record_id': 'T7', 'counterparty_id': 'C1'})
    assert output.relations
    repository = PipelineStageRepository(runtime.connection)
    repository.create_run(run_id='missing-endpoint', project_id=956255, release_batch_id=None, plan_id='p', plan_checksum='hash')
    with refs.recording_scope(runtime.connection, 956255, 2, _plan()):
        repository.stage_rows(run_id='missing-endpoint', scan_id='ds-4676-fact', rows=[(7, output)])
        repository.prepare_relation_endpoints(run_id='missing-endpoint')
    with runtime.connection() as conn:
        pending = conn.execute('select source_row,status from pending_references').fetchone()
        assert pending and pending['status'] == 'pending'
        payload = json.loads(refs.decrypt_runtime_secret(pending['source_row']['encrypted']))
        assert payload['locator_only'] and payload['relation']['to_id'] == 'paper_Counterparty:C1'
        assert 'row_data' not in payload


def test_relation_paging_continues_after_an_entire_missing_endpoint_page(runtime):
    from app.pipeline.staging import PipelineStageRepository
    executor = MappingIRExecutor(_plan())
    repository = PipelineStageRepository(runtime.connection)
    repository.create_run(run_id='paging',project_id=956255,release_batch_id=None,plan_id='p',plan_checksum='hash')
    facts = [(i, executor.transform_row(scan_id='ds-4676-fact',row_index=i,
        row={'trade_record_id':'T'+str(i),'counterparty_id':'C'+str(i)})) for i in (1,2)]
    repository.stage_rows(run_id='paging',scan_id='ds-4676-fact',rows=facts)
    repository.stage_rows(run_id='paging',scan_id='ds-4676-counterparty',rows=[(2,
        executor.transform_row(scan_id='ds-4676-counterparty',row_index=2,row={'counterparty_id':'C2','cp':'测试'}))])
    with runtime.connection() as conn:
        conn.execute("update pipeline_relations set identity_hash=case when row_index=1 then 'a' else 'b' end where run_id='paging'")
    # 第一候选页只有缺失端点，不能把它误判为结果结束。
    rows = list(repository.iter_relations(run_id='paging',batch_size=1))
    assert len(rows) == 1 and rows[0]['to_id'] == 'paper_Counterparty:C2'
    assert 'endpoints_ready' not in rows[0]
    assert not list(repository.iter_relations(run_id='paging',batch_size=1,
        after_key=(rows[0]['relationship_key'],rows[0]['identity_hash'])))


def test_real_late_reference_recheck_fills_only_relation_and_rejects_changed_source():
    """独立库模拟晚到主数据，真实来源 join 和 PostgreSQL 目标回填，不 mock 转换或 sink。"""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from urllib.parse import urlsplit, urlunsplit
    from app.targets.base import PipelineRunContext
    from app.targets.plugins.postgresql.sink import PostgreSQLSink
    database = 'reference_e2e_' + uuid4().hex[:12]
    params = conninfo_to_dict(URL)
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute(sql.SQL('create database {}').format(sql.Identifier(database)))
    params['dbname'] = database
    database_url = make_conninfo(**params)
    # PostgresRuntime 要求 URL；来源池和目标工厂可以复用同一独立数据库。
    # 只替换库名，保留密码、转义字符和 SSL 参数，兼容需要认证的测试服务器。
    runtime_url = urlunsplit(urlsplit(URL)._replace(path='/' + database))
    runtime = PostgresRuntime(runtime_url)
    try:
        runtime.initialize()
        plan = _plan()
        plan.update(plan_id='late-test', plan_checksum='frozen')
        # Attribute lookup must not be compiled/executed by relation-only
        # compensation; it has no bearing on this relationship's endpoints.
        lookup = plan['mapping']['rules'][0]['mapping_ir']
        lookup['execution_plan'] = [{'type': 'lookup_map', 'params': {
            'datasource_id': 4676, 'table': 'attribute_dictionary', 'match_field': 'id', 'return_field': 'label'}}]
        plan['ontology']['classes'][1]['identity_rule']['source_key_fields'] = ['external_id']
        plan['ontology']['classes'][1]['identity_rule']['id_expression'] = '{namespace}_Counterparty:{dim_counterparty.external_id}'
        relation = plan['ontology']['relationships'][0]
        relation['relationship_rule']['to_id_expression'] = '{namespace}_Counterparty:{dim_counterparty.external_id}'
        for scan in plan['sources']: scan['storage'] = 'postgresql_view_v2'
        target = {'id': 2, 'target_type': 'postgresql', 'is_active': True, 'endpoint': 'postgresql://test', 'config': {}}
        def sink():
            return PostgreSQLSink(target, connection_factory=lambda _: psycopg.connect(database_url))
        main = SimpleNamespace(db_conn=runtime.connection, settings=SimpleNamespace(DATA_SYNC_SOURCE_DATABASE_URL=runtime_url),
            get_target_detail=lambda project_id, target_id: target,
            target_plugin_registry=SimpleNamespace(build_sink=lambda _: sink()))
        driver = {'trade_record_id': 'T7', 'counterparty_id': 'C1', '__datagov_row_key': 'key7'}
        with psycopg.connect(database_url, autocommit=True) as conn:
            # This fixture also creates the platform source view, so install
            # its source-DB dependency (control migrations do not own it).
            from runpy import run_path
            from pathlib import Path
            assets = Path(__file__).resolve().parents[3] / 'backend/services'
            conn.execute(run_path(str(assets / 'source_value_binding_sql.py'))['DATA_SYNC_TRY_JSONB_SQL'])
            conn.execute(run_path(str(assets / 'typed_values_sql.py'))['DATA_SYNC_TYPED_JSON_SQL'])
            conn.execute('create table public.data_sync_source_rows_v2(project_id bigint,datasource_id bigint,table_name text,row_key text,row_index bigint,row_state text,row_data jsonb,data_revision_id bigint default 1,source_row_ref jsonb)')
            conn.execute("create view public.data_sync_source_rows_v1 as select * from public.data_sync_source_rows_v2 where row_state<>'deleted'")
            conn.execute('insert into public.data_sync_source_rows_v2 values (956255,4676,%s,%s,7,%s,%s::jsonb)',
                ('fact_paper_trade_record', 'key7', 'active', json.dumps(driver)))
        context = PipelineRunContext('late', 956255, None, 'late-test', 'frozen', plan)
        executor = MappingIRExecutor({**plan, 'mapping': {**plan['mapping'], 'rules': []}})
        initial = executor._transform_row(scan_id='ds-4676-fact', row_index=7, row=driver, llm_values={}, relation_contexts={})
        initial.source_row_key = 'key7'
        async def write_objects(records):
            output_sink = sink()
            await output_sink.open(context)
            await output_sink.write_objects([asdict(r) for r in records])
            await output_sink.finish()
        asyncio.run(write_objects(initial.objects))
        with runtime.connection() as conn:
            conn.execute("insert into pipeline_runs(run_id,project_id,plan_id,plan_checksum,status) values ('late',956255,'late-test','frozen','completed')")
        with refs.recording_scope(runtime.connection, 956255, 2, plan, target):
            with runtime.connection() as conn: refs.record_outcomes(conn, 'late', 'ds-4676-fact', [(7, initial)])
        row = refs.claim(runtime.connection, 'owner')
        assert row
        external_plan = json.loads(json.dumps(plan))
        for scan in external_plan['sources']:
            scan['storage'] = 'external_source'
        external_row = {**row, 'plan': json.dumps(external_plan)}
        status, message = asyncio.run(refs.recheck(main, external_row, 'owner'))
        assert status == 'review' and '稳定键重查' in message
        assert asyncio.run(refs.recheck(main, row, 'owner'))[0] == 'pending'
        counterparty = {'counterparty_id': 'C1', 'external_id': 'E1', 'cp': 'late-arrival'}
        with psycopg.connect(database_url, autocommit=True) as conn:
            conn.execute('insert into public.data_sync_source_rows_v2 values (956255,4676,%s,%s,1,%s,%s::jsonb)',
                ('dim_counterparty', 'cp1', 'active', json.dumps(counterparty)))
        cp = executor.transform_row(scan_id='ds-4676-counterparty', row_index=1, row=counterparty)
        asyncio.run(write_objects(cp.objects))
        assert asyncio.run(refs.recheck(main, row, 'owner'))[0] == 'resolved'
        with psycopg.connect(database_url) as conn:
            foreign_keys = conn.execute("select * from public.paper_trade_record").fetchone()
            assert 'paper_Counterparty:E1' in foreign_keys
            assert conn.execute('select count(*) from public.paper_trade_record').fetchone()[0] == 1
        target['endpoint'] = 'postgresql://another-host'
        assert asyncio.run(refs.recheck(main, row, 'owner'))[0] == 'review'
        target['endpoint'] = 'postgresql://test'
        with psycopg.connect(database_url, autocommit=True) as conn:
            conn.execute("update public.data_sync_source_rows_v2 set row_data=row_data || '{\"counterparty_id\":\"C2\"}' where row_key='key7'")
        assert asyncio.run(refs.recheck(main, row, 'owner'))[0] == 'review'
    finally:
        runtime.close()
        with psycopg.connect(URL, autocommit=True) as admin:
            admin.execute(sql.SQL('drop database {} with (force)').format(sql.Identifier(database)))
