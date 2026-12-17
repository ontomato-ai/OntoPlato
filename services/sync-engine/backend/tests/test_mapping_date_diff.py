import pytest

from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor
from test_mapping_ir_executor import _plan, _rule


def _date_plan():
    plan = _plan()
    scan = plan['sources'][0]
    table = scan['table_name']
    added = _rule('outage_duration', table=table, source_field='start_time', entity='PaperTradeRecord',
                  target_field='duration_class', mapping_type='compound')
    plan['mapping']['rules'].append(added)
    ir = added['mapping_ir']
    ir['source_refs'].append({**ir['source_refs'][0], 'field_name': 'end_time'})
    ir['execution_plan'] = [
        {'type': 'date_diff', 'params': {
            'fields': [{'table_name': table, 'field_name': field} for field in ('start_time', 'end_time')],
            'unit': 'minutes', 'timezone': 'UTC', 'on_null': 'null', 'on_invalid': 'fail',
        }},
        {'type': 'classify', 'params': {'value_type': 'decimal', 'cases': [
            {'max': 0, 'result': 'negative'}, {'min': 0, 'max': 30, 'result': 'short'},
            {'min': 30, 'result': 'long'},
        ], 'on_null': 'default', 'default': 'missing'}},
    ]
    identity = next(item['identity_rule'] for item in plan['ontology']['classes'] if item['class_name'] == 'PaperTradeRecord')
    row = {field: f'id-{index}' for index, field in enumerate(identity['source_key_fields'])}
    return plan, scan['scan_id'], ir, row


@pytest.mark.parametrize(('end', 'label'), [
    ('2026-11-30T10:29:59.999999Z', 'short'), ('2026-11-30T18:30:00+08:00', 'long'),
    ('2026-11-30T09:59:00Z', 'negative'), (None, 'missing'),
])
def test_date_diff_classifies_same_row_through_sync_executor(end, label):
    plan, scan_id, ir, row = _date_plan()
    row.update(start_time='2026-11-30 10:00:00', end_time=end)
    result = MappingIRExecutor(plan).transform_row(scan_id=scan_id, row_index=0, row=row)
    assert not result.failures
    assert result.objects[0].values[ir['target_ref']['attribute_key']] == label


@pytest.mark.parametrize('problem', ['reversed_fields', 'foreign_table', 'foreign_scan', 'single_source', 'later_step', 'standalone', 'invalid_zone'])
def test_date_diff_rejects_invalid_rule_before_reading_rows(problem):
    plan, _, ir, _ = _date_plan()
    if problem == 'reversed_fields':
        ir['execution_plan'][0]['params']['fields'].reverse()
    elif problem == 'foreign_table':
        ir['source_refs'][1]['table_name'] = 'archive'
    elif problem == 'foreign_scan':
        ir['source_refs'][1]['source_scan_id'] = 'archive'
    elif problem == 'single_source':
        ir['source_refs'].pop()
    elif problem == 'later_step':
        ir['execution_plan'].reverse()
    elif problem == 'standalone':
        ir['mapping_type'] = 'direct'
    else:
        ir['execution_plan'][0]['params']['timezone'] = 'unknown-zone'
    with pytest.raises(MappingIRContractError, match='组合|timezone'):
        MappingIRExecutor(plan)
