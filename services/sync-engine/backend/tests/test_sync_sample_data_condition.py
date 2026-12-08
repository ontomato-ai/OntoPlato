"""消费侧不得把未验证样本条件冒充通过，也不得扩大到真实失败。"""
import pytest

from app.publication.contracts import _validate_mapping_rule_dry_runs


@pytest.mark.parametrize("failed_rows,blocked", [(0, False), (1, True)])
def test_consumer_sample_condition_preserves_real_failures(failed_rows, blocked):
    mapping = {"rules": [{"mapping_definition_id": "r1", "mapping_ir": {
        "validation_policy": {"required_before_publish": True}},
        "validation_summary": {"status": "insufficient", "passed_rows": 0,
                               "failed_rows": failed_rows, "skipped_rows": 20, "sample_insufficient": True}}]}
    if blocked:
        with pytest.raises(ValueError, match="Dry Run"):
            _validate_mapping_rule_dry_runs(mapping)
    else:
        _validate_mapping_rule_dry_runs(mapping)
