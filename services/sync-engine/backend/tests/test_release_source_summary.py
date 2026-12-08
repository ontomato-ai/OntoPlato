from app.release_source_summary import release_source_tables


def test_frozen_sources_override_current_scope_labels_and_keep_multiple_tables():
    plan={'sources':[{'scan_id':'binding-1','datasource_id':304,'datasource_name':'收入明细','table_name':'sheet-a','table_label':'收入约定','source_ref':{'resource_binding_id':1}}, {'scan_id':'binding-2','datasource_id':290,'datasource_name':'明道','table_name':'sheet-b','table_label':'员工','source_ref':{'resource_binding_id':2}}]}
    rows=release_source_tables({'api_source_sync':{'resources':[{'resource_id':'sheet-a','resource_name':'后来改名'}]}},plan)
    assert [r['table_label'] for r in rows]==['收入约定','员工']
    assert rows[0]['datasource_name']=='收入明细'


def test_old_scope_without_plan_keeps_explicit_resource_ids_without_inventing_names():
    rows=release_source_tables({'api_source_sync':{'resource_binding_ids':[1,2],'resources':[{'binding_id':1,'resource_id':'a'},{'binding_id':2,'resource_id':'b'}]}})
    assert [r['table_name'] for r in rows]==['a','b']
    assert [r['resource_binding_id'] for r in rows]==[1,2]
    assert all(r['table_label']=='' for r in rows)


def test_same_table_in_different_sources_is_not_merged():
    p={'sources':[{'datasource_id':1,'table_name':'shared'},{'datasource_id':2,'table_name':'shared'}]}
    assert len(release_source_tables({},p))==2
