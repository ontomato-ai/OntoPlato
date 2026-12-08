import pytest

from app import main
from app.api.schemas import OnnSyncRunPayload
from app.main import runtime_context_scope_config,build_onn_data_scope


@pytest.mark.asyncio
async def test_wizard_selected_only_flag_survives_into_release_batch(monkeypatch):
    captured = {}

    async def create_release(project_id, payload):
        captured.update(payload.scope_config)
        return {"id": 15}

    async def execute_batch(*args, **kwargs):
        return {"status": "running"}

    monkeypatch.setattr(main, 'default_namespace_id_for_project', lambda *_: None)
    monkeypatch.setattr(main, 'infer_project_namespace_name', lambda *_: 'test')
    monkeypatch.setattr(main, 'create_release', create_release)
    monkeypatch.setattr(main, 'pin_publication_plan', lambda *_: None)
    monkeypatch.setattr(main, 'execute_release_batch_with_onn_progress', execute_batch)
    monkeypatch.setattr(main, 'collect_release_batch_skipped_ddl', lambda *_: [])
    monkeypatch.setattr(main, 'release_batch_progress_summary_for_onn', lambda *_: {})
    payload = OnnSyncRunPayload.model_validate({'selected_classes': ['Order'], 'include_related_classes': False})
    await main.execute_onn_sync_step(42, 'data', payload)
    assert captured['selected_classes'] == ['Order']
    assert captured['include_related_classes'] is False


def test_selected_only_scope_is_forwarded_without_unrelated_settings():
    scope=runtime_context_scope_config({'selected_classes':['employee','department'],'include_related_classes':False,'password':'secret'})
    assert scope['selected_classes']==['employee','department']
    assert scope['include_related_classes'] is False
    assert 'password' not in scope


def test_pipeline_scope_builder_keeps_selected_only_flag():
    from app.release_pipeline import build_pipeline_sync_scope
    scope=build_pipeline_sync_scope(selected_classes=['employee'],class_row_limits={},include_related_classes=False)
    assert scope['include_related_classes'] is False


def test_preflight_does_not_report_auto_included_when_selected_only():
    from test_pipeline_scope_source_scans import _plan,_scan,_relationship
    p=_plan(sources=[_scan('order','crm_order'),_scan('customer','crm_customer')],relationships=[_relationship(driver_table='crm_order')])
    result=build_onn_data_scope(p,['Order'],{},include_related_classes=False)
    assert result['auto_included_classes']==[]
