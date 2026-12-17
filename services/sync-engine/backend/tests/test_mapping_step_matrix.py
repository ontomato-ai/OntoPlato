import json
from pathlib import Path

import pytest

from app.pipeline.mapping_ir import (
    MappingIRConversionError, _apply_step, _normalize_target_null, _validate_target_value,
)


FIXTURE = Path(__file__).resolve().parents[3] / 'backend' / 'tests' / 'fixtures' / 'mapping_step_cases.json'
CASES = json.loads(FIXTURE.read_text(encoding='utf-8'))


@pytest.mark.parametrize('case', CASES, ids=lambda case: case['id'])
def test_sync_mapping_step_matrix(case):
    value = case['input']
    failure = case.get('failure')
    if failure == 'step':
        with pytest.raises((MappingIRConversionError, ValueError)):
            for step in case['steps']:
                value = _apply_step(value, step, {}, target_type=case['target'])
        return
    for step in case['steps']:
        value = _apply_step(value, step, {}, target_type=case['target'])
    value = _normalize_target_null(value, case['target'])
    if failure == 'target':
        with pytest.raises(MappingIRConversionError):
            _validate_target_value(value, case['target'])
    else:
        _validate_target_value(value, case['target'])
        assert value == case['expected']
        assert isinstance(value, bool) == isinstance(case['expected'], bool)
