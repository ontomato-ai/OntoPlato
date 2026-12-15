"""项目52：知识新增ID拒绝不能被其它代理404覆盖。"""
import httpx
import pytest
from app.targets.smartqa import semantics as sem


@pytest.mark.asyncio
async def test_semantic_business_error_is_not_overwritten_by_fallback_404():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        if '/api/data-query/' in str(request.url):
            return httpx.Response(200, json={'success':False,'message':'Business knowledge not found in the current domain'})
        return httpx.Response(404, text='Not Found')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match='Business knowledge not found in the current domain'):
            await sem.smartqa_semantic_post(client,endpoint='https://qa.example',auth={'business_access_mode':'frontend_proxy','business_proxy_base':'/api/data-query'},path='/admin/addBussinessKnowledge',tk='tk',payload={'knowledgeID':'client-id'})
    assert len(calls)==1


def test_domain_id_rejection_only_applies_to_knowledge_identity():
    error=ValueError('Business knowledge not found in the current domain')
    assert sem.smartqa_rejected_client_external_id(error,id_field='knowledgeID')
    assert not sem.smartqa_rejected_client_external_id(error,id_field='termID')
    assert not sem.smartqa_rejected_client_external_id(ValueError('permission denied'),id_field='knowledgeID')


@pytest.mark.asyncio
@pytest.mark.parametrize('asset_type',['term','rule'])
async def test_add_retries_without_id_then_binds_verified_remote_id(monkeypatch,asset_type):
    endpoint='https://domain-id-compat.example'
    sem._remember_term_mode(endpoint,True)
    target={'id':86,'endpoint':endpoint,'auth_config':{},'config':{}}
    async def fetch(**kwargs):return target,{'term':[],'rule':[]}
    async def token(*args,**kwargs):return 'tk'
    requests=[]
    remote=[]
    async def post(client,**kwargs):
        p=dict(kwargs['payload']);path=kwargs['path']
        if 'getBussinessKnowledge' in path:return {'success':True,'data':{'server-id':remote[0]} if remote else {}}
        requests.append(p)
        if p.get('knowledgeID'):raise ValueError('Business knowledge not found in the current domain')
        remote.append({**p,'knowledgeID':'server-id'})
        return {'success':True}
    monkeypatch.setattr(sem,'fetch_smartqa_semantic_items',fetch)
    monkeypatch.setattr(sem,'get_smartqa_token',token)
    monkeypatch.setattr(sem,'smartqa_semantic_post',post)
    result=await sem.publish_semantics_to_smartqa(project_id=52,asset_type=asset_type,asset_ids=None,target_id=86,auth_header='',context_url=None,local_assets=[{'id':1,'asset_type':asset_type,'name':'业务口径','description':'正确口径','status':'active'}],target_override=target)
    assert len(requests)==2
    assert requests[0]['knowledgeID']
    assert requests[1]['knowledgeID']==''
    assert result['results'][0]['external_id']=='server-id'
    assert result['asset_updates'][0]['metadata']['smartqa']['external_id']=='server-id'
