from unittest.mock import MagicMock
import pytest
from app.identity_rebuild import rebuild_destination, complete_scope, require_initial_full, record_full

NS = 'dg_rebuild_' + 'e'*18
PLAN = {'ontology': {'identity_rebuild_namespace': NS, 'publish_namespace': NS, 'classes': [{'entity_key':'task'}, {'entity_key':'person'}]}}

@pytest.mark.parametrize('kind,config', [('postgresql', {'schema':NS}), ('mysql',{'database':NS}), ('dm',{'schema':NS}), ('m3',{})])
def test_physical_destination(kind,config):
    target = {'id':3,'target_type':kind, 'config':config}
    assert rebuild_destination(PLAN,target).startswith(NS+':')
    with pytest.raises(ValueError):
        rebuild_destination({'ontology':{'publish_namespace':NS}},target)
    with pytest.raises(ValueError):
        rebuild_destination({'ontology':{**PLAN['ontology'],'publish_namespace':'old'}}, {**target,'config':{}})

@pytest.mark.parametrize('scope,selection,skip', [({'scope_type':'incremental'}, {}, {}), ({'api_source_sync':{'resource_id':'a'}},{},{}), ({},{'class_row_limits':{'task':1}},{}), ({},{'selected_classes':['task']},{}), ({},{'write_data':False},{}), ({},{},{'relationships':['r']})])
def test_partial_never_initializes(scope,selection,skip):
    assert not complete_scope({**PLAN,'release_scope':scope}, selection,skip)
    assert complete_scope(PLAN,{'selected_classes':['person','task']})


def test_only_successful_full_opens_delta():
    factory = MagicMock(); conn=factory.return_value.__enter__.return_value
    conn.execute.return_value.fetchone.return_value=None
    with pytest.raises(ValueError): require_initial_full(factory,1,'key',False)
    conn.reset_mock()
    for complete, result in [(False,{'write_outcome':'completed'}),(True,{'write_outcome':'completed_with_skips'}),(True,{'write_outcome':'completed','partial_commit':True})]:
        record_full(factory,2,'key',complete,result)
    conn.execute.assert_not_called()
    record_full(factory,2,'key',True,{'write_outcome':'completed'})
    conn.execute.assert_called_once()
    conn.execute.return_value.fetchone.return_value=(1,)
    require_initial_full(factory,1,'key',False)


@pytest.mark.asyncio
async def test_prepare_frozen_postgres_destination_creates_then_reuses(monkeypatch):
    from app import main
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException

    config = {'schema': 'old', 'write_mode': 'upsert'}
    source = dict(id=23, is_active=True, target_type='postgresql', name='orders', endpoint='pg',
                  auth_type='basic', auth_config={}, config=config)
    monkeypatch.setattr(main, 'get_target_detail', lambda project, target: source)
    detail = dict(code='postgresql_rebuild_target_required', target_id=23, release_candidate_id=5, schema=NS)
    monkeypatch.setattr(main, 'prepare_onn_sync_preflight', AsyncMock(side_effect=HTTPException(409, detail)))
    existing = []
    monkeypatch.setattr(main, '_existing_rebuild_target', lambda *args: 24 if existing else None)
    async def create(project, payload):
        assert project == 2 and payload.config == {**config, 'schema': NS} and not payload.is_primary
        existing.append(payload.target_key)
        return SimpleNamespace(data={'id': 24})
    monkeypatch.setattr(main, 'create_target', create)
    check = AsyncMock()
    monkeypatch.setattr(main, 'ensure_target_connection_verified', check)
    for _ in range(2):
        assert (await main.prepare_postgres_rebuild_target(2, 23, 5, None)).data['target_id'] == 24
    assert len(existing) == 1 and check.await_count == 2 and source['config']['schema'] == 'old'
    with pytest.raises(HTTPException):
        await main.prepare_postgres_rebuild_target(2, 23, 999, None)
    assert len(existing) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,config', [
    ('postgresql', {'schema': NS}), ('mysql', {'database': NS}), ('dm', {'schema': NS}), ('m3', {}),
])
async def test_generic_rebuild_scope_resolves_target_destination(monkeypatch, kind, config):
    from app import main
    from unittest.mock import AsyncMock, Mock

    target = {'id': 23, 'is_active': True, 'target_type': kind, 'config': config}
    monkeypatch.setattr(main, 'get_namespace_row', lambda *args: None)
    monkeypatch.setattr(main, 'get_target_detail', lambda project, target_id: target)
    hydrate = AsyncMock(return_value={})
    monkeypatch.setattr(main, 'hydrate_runtime_context', hydrate)
    monkeypatch.setattr(main, 'publication_plan_from_runtime_context', lambda *args, **kwargs: PLAN)
    from app import identity_rebuild
    monkeypatch.setattr(identity_rebuild, 'assess_destination',
                        AsyncMock(return_value=(rebuild_destination(PLAN, target), {})))
    readiness = Mock()
    monkeypatch.setattr(main, 'require_batch_targets_ready', readiness)
    result = await main.get_rebuild_target_scope(2, 23, 5, None)
    assert result.data == {
        'target_id': 23, 'namespace': NS, 'identity_generation': NS, 'initialization_state': None, 'publish_namespace': NS, 'model_contract': None,
        'destination_fingerprint': rebuild_destination(PLAN, target).rsplit(':', 1)[-1],
    }
    assert hydrate.await_args.kwargs['scope_config'] == {'release_candidate_id': 5}
    readiness.assert_called_once_with(PLAN, [target])


@pytest.mark.asyncio
async def test_generic_prepare_rejects_unapproved_generation(monkeypatch):
    from app import main
    from fastapi import HTTPException
    from unittest.mock import AsyncMock
    monkeypatch.setattr(main, 'get_namespace_row', lambda *args: None)

    monkeypatch.setattr(main, 'get_target_detail', lambda project, target_id: {
        'id': target_id, 'is_active': True, 'target_type': 'mysql', 'config': {'database': 'existing'},
    })
    monkeypatch.setattr(main, 'hydrate_runtime_context', AsyncMock(return_value={}))
    monkeypatch.setattr(main, 'publication_plan_from_runtime_context', lambda *a, **kw: {'ontology':{}})
    prepare = AsyncMock()
    monkeypatch.setattr(main, 'prepare_postgres_rebuild_target', prepare)
    with pytest.raises(HTTPException) as failure:
        await main.prepare_rebuild_target(2, 23, 5, None)
    assert failure.value.status_code == 409
    assert '没有已批准' in failure.value.detail
    prepare.assert_not_awaited()
