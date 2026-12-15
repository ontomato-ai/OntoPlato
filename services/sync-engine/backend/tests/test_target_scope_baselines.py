from copy import deepcopy

import pytest

from app.change_review_baseline import read_change_review_baselines
from app.target_scope_baselines import begin_scope_write, finish_scope_write, read_scope_positions
from app.target_scope_baselines import scope_positions
from test_pipeline_orchestrator import _runtime


def test_skipped_attribute_and_unresolved_delete_only_hold_dependent_receipts():
    keys = ['object:A', 'object:B', 'object:C', 'relation:R']
    plan = {'sources': [{'scan_id':'s', 'data_revision_id':4, 'storage':'postgresql_view_v2',
                         'scope_coverage': {'outputs':keys,'output_dependencies':{key:['s'] for key in keys}}}],
            'ontology': {'relationships': [{'from_class':'A','to_class':'B','relationship_key':'R'}]}}
    def row(key):
        return {'key':key,'status':'completed','total':1,'synced':1}
    result = {'record_receipts':{'objects':[row(k) for k in 'ABC'],'relations':[row('R')]},
              'scan_reports':[{'scan_id':'s', 'unresolved_delete_outputs':['object:B']}],
              'execution_skips':[{'level':'attribute','class_name':'A','field_name':'amount'}]}
    actual = {key:revision for _,key,revision,_ in scope_positions(
        plan,result,success=True,skip_scope={},class_limits={})}
    assert actual == {'object:A':None,'object:B':None,'object:C':4,'relation:R':None}


def test_independent_target_and_projection_positions_survive_a_partial_batch_and_resume():
    runtime = _runtime()
    target = dict(id=1, target_key='one', target_type='postgresql', endpoint='pg', config={}, auth_config={})
    other = {**target, 'id': 2, 'target_key': 'two'}
    scan = dict(scan_id='orders', storage='postgresql_view_v2', datasource_id=766, table_name='gy_city_report',
                data_revision_id=709, scope_coverage={'signature':'model1', 'outputs':['object:Order','relation:R'],
                'output_dependencies':{'object:Order':['orders'], 'relation:R':['orders','bridge']}})
    plan = {'sources':[scan], 'release_scope':{}}
    receipt = {'scan_reports':[{'scan_id':'orders'},{'scan_id':'bridge'}], 'record_receipts':{
        'objects':[{'key':'Order','total':3,'synced':3,'status':'completed'}],
        'relations':[{'key':'R','total':2,'synced':2,'status':'completed'}]}}
    try:
        with runtime.connection() as c:
            c.execute("insert into namespaces(id,project_id,name,is_default,created_at,updated_at) values(1,127,'ns',1,'a','a')")
            for t in (target, other):
                c.execute("""insert into publish_targets(id,project_id,target_key,name,target_type,endpoint,auth_type,created_at,updated_at)
                    values(?,127,?,'db','postgresql','pg','none','a','a')""",(t['id'], t['target_key']))
            for batch in (1,2):
                c.execute("""insert into release_batches(id,project_id,namespace_id,batch_code,name,source_type,scope_type,status,created_at,updated_at)
                    values(?,127,1,?,'run','data_sync','full','failed','a','a')""",(batch,str(batch)))
                for t in (target, other):
                    c.execute("""insert into release_tasks(batch_id,target_id,task_code,task_type,status,created_at,updated_at)
                        values(?,?,?,'publish','running','a','a')""",(batch,t['id'],f"{batch}-{t['id']}"))
            for t in (target, other):
                reserved = begin_scope_write(c,127,1,t,plan)
                if t == target:
                    finish_scope_write(c,reserved,plan,receipt,skip_scope={},class_limits={})
            assert read_scope_positions(c,127,1,other)['orders']['revision'] is None
            assert read_scope_positions(c,127,1,target)['orders']['revision'] == 709
            assert read_change_review_baselines(c,127)[0]['target_id'] in {1,2}
        delta = deepcopy(plan)
        delta['release_scope'] = {'target_source_window': {'target_id':1,'scans':{'orders':{'signature':'model1','revision':709}}}}
        delta['release_scope']['change_review_source'] = {'datasource_id':766,'before':709,'after':710}
        delta['sources'][0].update(incremental_data_revision_id=710,data_revision_id=710)
        with runtime.connection() as c:
            begin_scope_write(c,127,2,target,delta)
            assert read_scope_positions(c,127,1,target)['orders']['revision'] is None
        with runtime.connection() as c:
            reserved = begin_scope_write(c,127,2,target,delta)
            partial = {**receipt,'scan_reports':[{'scan_id':'orders'}]}
            finish_scope_write(c,reserved,delta,partial,skip_scope={},class_limits={})
            read = read_scope_positions(c,127,1,target)['orders']
            assert read['outputs'] == {'object:Order':710,'relation:R':None}
            assert read['revision'] is None
            # Reading every row of a frozen group still cannot advance a dependent
            # relation past the groups outside it. The independent object can advance.
            grouped = deepcopy(delta)
            grouped['sources'].append({'scan_id':'bridge','materialization_scope':{'absence_is_delete_evidence':False}})
            finish_scope_write(c,reserved,grouped,receipt,skip_scope={},class_limits={})
            assert read_scope_positions(c,127,1,target)['orders']['outputs'] == {'object:Order':710,'relation:R':None}
            assert read_scope_positions(c,127,1,{**target,'endpoint':'new-db'})['orders']['outputs']['object:Order'] is None
            with pytest.raises(ValueError,match='重新预检'):
                begin_scope_write(c,127,1,target,delta)
            full = begin_scope_write(c,127,1,target,plan)
            finish_scope_write(c,full,plan,receipt,skip_scope={},class_limits={})
            gap = deepcopy(delta)
            gap['release_scope']['change_review_source']['before'] = 708
            reserved = begin_scope_write(c,127,2,target,gap)
            finish_scope_write(c,reserved,gap,receipt,skip_scope={},class_limits={})
            assert read_scope_positions(c,127,1,target)['orders']['revision'] is None
    finally:
        runtime.drop_schema()
        runtime.close()
