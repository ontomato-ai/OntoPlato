"""收尾契约：结构化输出、运行环境冻结、依赖影响及 DAG 条件执行。"""
import asyncio
from contextlib import contextmanager
from copy import deepcopy
import json
from types import SimpleNamespace
import threading

import pytest
from app.script_runtime import build_script,execute_script,validate_script,validate_dag
from app.snapshot_contract import freeze_context,compare_lineage,checksum
from app.dag_worker import execute_job
from app.script_contracts import validate_schema


def test_output_contract_and_frozen_runtime():
    source='import os,json; open(os.environ["DATAGOV_RESULT_PATH"],"w").write(json.dumps({"count":3}))'
    package=build_script(validate_script({'language':'python','source':source,
        'output_schema':{'type':'object','required':['count'],'properties':{'count':{'type':'integer'}}}}))
    assert execute_script(package,{})['output']=={'count':3}
    broken=deepcopy(package);broken['runtime']['fingerprint']='changed'
    broken['checksum']=checksum({k:v for k,v in broken.items() if k!='checksum'})
    with pytest.raises(ValueError,match='运行环境'):execute_script(broken,{})
    package=build_script(validate_script({'language':'python','source':'print("no structured result")',
        'output_schema':{'type':'object'}}))
    with pytest.raises(ValueError,match='契约'):execute_script(package,{})


def test_schema_does_not_silently_ignore_constraints():
    with pytest.raises(ValueError,match='暂不支持'):validate_schema({'minimum':0})


def test_lineage_references_only_ignore_unrelated_changes():
    old={'project_id':1,'resources':{'publication_plan':{'mapping':{'rules':[
        {'mapping_definition_id':'one','expression':'A'}, {'mapping_definition_id':'two','expression':'B'}]}}}}
    new=deepcopy(old);new['resources']['publication_plan']['mapping']['rules'][1]['expression']='C'
    a,b=freeze_context(1,old),freeze_context(1,new)
    assert not compare_lineage(a,b,['mapping:one'])['requires_review']
    assert compare_lineage(a,b,['mapping:two'])['requires_review']
    assert compare_lineage(a,b,['mapping:unknown'])['requires_review']
    assert compare_lineage(a,b)['requires_review']


def test_semantic_snapshot_revision_refresh_keeps_unchanged_dag_compatible():
    old = {'project_id': 1, 'resources': {'publication_plan': {
        'ontology': {'semantic_revision_id': 5, 'classes': [
            {'class_name': 'order', 'identity_rule': {'source_key_fields': ['ID']}}
        ]}}, 'semantic_snapshot': {'assets': []}}}
    new = deepcopy(old)
    new['resources']['publication_plan']['ontology']['semantic_revision_id'] = 6
    a, b = freeze_context(1, old), freeze_context(1, new)
    assert not compare_lineage(a, b)['requires_review']
    assert not compare_lineage(a, b, ['class:order'])['requires_review']
    new['resources']['publication_plan']['ontology']['classes'][0]['identity_rule']['source_key_fields'] = ['ORDER_NO']
    assert compare_lineage(a, freeze_context(1, new))['requires_review']
    assert compare_lineage(a, freeze_context(1, new), ['class:order'])['requires_review']


@pytest.mark.asyncio
async def test_dag_condition_propagates_skip_and_summary_receives_output():
    script=build_script(validate_script({'language':'python','source':
        'import os,json; open(os.environ["DATAGOV_RESULT_PATH"],"w").write(json.dumps({"ok":False}))'}))
    nodes=validate_dag({'nodes':[{'id':'a','script_id':'s'},
        {'id':'gate','kind':'condition','depends_on':['a'],'condition':{'source':'a','path':['ok'],'equals':True}},
        {'id':'blocked','script_id':'s','depends_on':['gate']},
        {'id':'summary','kind':'summary','depends_on':['a']}]},{'s':script})
    dag={'nodes':nodes,'scripts':{'s':script}};dag['checksum']=checksum(dag)
    class Conn:
        def execute(self,*args):return self
    @contextmanager
    def connection():yield Conn()
    job={'id':'test','project_id':1,'kind':'dag','payload':{'dag':dag}}
    result=await execute_job(SimpleNamespace(db_conn=connection),job,threading.Event(),'owner')
    assert result['nodes']['blocked']['status']=='skipped'
    assert result['nodes']['summary']['output']=={'a':{'ok':False}}


@pytest.mark.asyncio
async def test_independent_nodes_can_start_together(monkeypatch):
    import app.dag_worker as worker
    started=[];ready=threading.Event()
    def execute(package,*args,**kwargs):
        started.append(package['label'])
        if len(started)==2:ready.set()
        assert ready.wait(3), '独立节点被串行执行'
        return {'exit_code':0,'output':package['label']}
    monkeypatch.setattr(worker,'execute_script',execute)
    monkeypatch.setenv('SCRIPT_NODE_CONCURRENCY','2')
    scripts={key:{'label':key,'manifest':{'target_ids':[]}} for key in ('a','b')}
    nodes=validate_dag({'nodes':[{'id':key,'script_id':key} for key in scripts]},scripts)
    dag={'nodes':nodes,'scripts':scripts};dag['checksum']=checksum(dag)
    class Conn:
        def execute(self,*args):return self
    @contextmanager
    def connection():yield Conn()
    result=await execute_job(SimpleNamespace(db_conn=connection),
        {'id':'parallel','project_id':1,'kind':'dag','payload':{'dag':dag}},threading.Event(),'owner')
    assert set(result['nodes'])=={'a','b'}


@pytest.mark.asyncio
async def test_offline_hydration_never_contacts_host(monkeypatch):
    from app import main
    monkeypatch.setattr(main.settings,'DATA_SYNC_CONTEXT_MODE','offline')
    cached={'project_id':1,'source':'offline-import','resources':{'publication_plan':{'ontology':{'publish_namespace':'offline'}}}}
    monkeypatch.setattr(main,'get_plugin_context_payload',lambda _:cached)
    monkeypatch.setattr(main,'cached_runtime_context_validation_detail',lambda _:None)
    monkeypatch.setattr(main,'runtime_context_publish_namespace',lambda _: 'offline')
    assert await main.hydrate_runtime_context_url(1,'http://unreachable-host',runtime_mode='execution',
        scope_config={'namespace':'offline'},strict=True)==cached
    monkeypatch.setattr(main,'get_plugin_context_payload',lambda _:None)
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        await main.hydrate_runtime_context_url(1,'http://unreachable-host',runtime_mode='execution',strict=True)


@pytest.mark.asyncio
async def test_standalone_management_requires_distinct_admin_key(monkeypatch):
    from app.config import settings
    from app.execution_api import require_control_token
    from fastapi import HTTPException
    monkeypatch.setattr(settings,'DATA_SYNC_CONTEXT_MODE','offline')
    monkeypatch.setattr(settings,'DATA_SYNC_STANDALONE_ACCESS_TOKEN','browser-only-key')
    monkeypatch.setattr(settings,'DATA_SYNC_INTERNAL_TOKEN','internal-only-key')
    await require_control_token('', 'Bearer browser-only-key')
    await require_control_token('internal-only-key','')
    with pytest.raises(HTTPException):await require_control_token('browser-only-key','')


def test_live_logs_are_redacted_before_callback():
    from app.script_runtime import _redact_log
    assert _redact_log('password-value grant-value',{
        'DATAGOV_CONNECTION_1':json.dumps({'auth_config':{'password':'password-value'}}),
        'DATAGOV_SOURCE_GRANT':'grant-value'})=='*** ***'


@pytest.mark.asyncio
async def test_standalone_middleware_protects_non_dag_api(monkeypatch):
    import httpx
    from app import main
    monkeypatch.setattr(main.settings,'DATA_SYNC_CONTEXT_MODE','offline')
    monkeypatch.setattr(main.settings,'DATA_SYNC_STANDALONE_ACCESS_TOKEN','standalone-browser-key')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://test') as client:
        assert (await client.get('/api/v1/auth/permission-snapshot')).status_code==403
        # 浏览器加载 JS/CSS 时不会附带 bearer；静态前缀不能被管理接口鉴权误拦。
        assert (await client.get('/api/v1/plugins/remote-ui/remote.data_sync_service/ui/assets/missing.js')).status_code != 403
        response=await client.get('/api/v1/auth/permission-snapshot',headers={'Authorization':'Bearer standalone-browser-key'})
        assert response.status_code==200
        preview=await client.get('/api/v1/application/sync-schedule-preview?project_id=1',headers={'Authorization':'Bearer standalone-browser-key'})
        assert preview.status_code==200 and preview.json()['data']['source']=='offline'
