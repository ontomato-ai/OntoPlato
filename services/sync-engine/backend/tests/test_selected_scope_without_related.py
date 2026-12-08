from test_pipeline_scope_source_scans import _plan,_scan,_relationship
from app.pipeline.orchestrator import resolve_pipeline_scope


def test_explicit_selected_only_does_not_require_unselected_relation_scan():
    p=_plan(sources=[_scan('ds-7-order','crm_order')],relationships=[_relationship(driver_table='crm_order_bridge')])
    scope=resolve_pipeline_scope(p,{'selected_classes':['Order'],'include_related_classes':False})
    assert scope['enabled_classes']=={'Order'}
    assert scope['auto_included_classes']==[]
    assert scope['skipped_relationship_keys']==['order_belongs_customer']


def test_selected_both_keeps_their_relation_and_missing_driver_remains_error():
    import pytest
    from app.pipeline.orchestrator import PipelineScopeContractError
    p=_plan(sources=[_scan('ds-7-order','crm_order'),_scan('ds-7-customer','crm_customer')],relationships=[_relationship(driver_table='crm_order_bridge')])
    with pytest.raises(PipelineScopeContractError):
        resolve_pipeline_scope(p,{'selected_classes':['Order','Customer'],'include_related_classes':False})
