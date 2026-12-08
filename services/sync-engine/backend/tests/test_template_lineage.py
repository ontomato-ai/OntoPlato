import json
from io import BytesIO
from types import SimpleNamespace
import zipfile
import pytest
from app.script_templates import build_template

@pytest.mark.parametrize('language', ['python', 'java', 'javascript'])
def test_project_template_explains_actual_lineage_without_source_credentials(language):
    plugin = SimpleNamespace(manifest={}, target_type='postgresql')
    context = {'project_id': 2, 'checksum': 'snapshot', 'plan': {
        'sources': [{'scan_id':'ds-orders','table_name':'ORDERS','fields':['ID'], 'access_ref':'secret-grant'}],
        'ontology': {'classes':[{'class_name':'order','identity_rule':{'source_key_fields':['ID']}}]},
        'mapping': {'rules':[{'mapping_ir':{'mapping_type':'direct','source_refs':[{'table_name':'ORDERS','field_name':'ID'}],
            'target_ref':{'entity_key':'order','attribute_key':'id'}}}]}}}
    with zipfile.ZipFile(BytesIO(build_template(plugin, language, lineage=context))) as archive:
        facts=json.loads(archive.read('project-lineage.json'))
        guide=archive.read('当前项目血缘说明.md').decode()
        assert facts['sources'][0]['scan_id']=='ds-orders'
        assert 'ORDERS.ID' in guide and 'order.id' in guide
        assert 'source_refs' in guide and 'execution_plan' in guide
        assert 'secret-grant' not in archive.read('project-lineage.json').decode()

@pytest.mark.parametrize('language,entry', [('python','main.py'),('java','Main.java'),('javascript','main.js')])
def test_template_uses_selected_target_and_source_without_exporting_password(language, entry):
    plugin=SimpleNamespace(manifest={}, target_type='postgresql')
    target={'id':37,'name':'测试目标','target_type':'postgresql','endpoint':'postgresql://user:never-export@db/test',
        'config':{'host':'db','port':5432,'database':'test','schema':'public','password':'never-export'},'auth_config':{'password':'never-export'}}
    lineage={'project_id':2,'plan':{'sources':[{'scan_id':'ds-orders','table_name':'ORDERS','datasource_type':'dm','fields':['ID']}]}}
    with zipfile.ZipFile(BytesIO(build_template(plugin,language,lineage=lineage,targets=[target]))) as z:
        manifest=json.loads(z.read('manifest.json'))
        assert manifest['target_ids']==[37] and manifest['source_refs']==['ds-orders']
        assert '37' in z.read(entry).decode()
        assert json.loads(z.read('connection.example.json'))['config']['host']=='db'
        assert all('never-export' not in z.read(name).decode() for name in z.namelist())
