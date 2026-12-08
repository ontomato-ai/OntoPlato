"""正常来源数据条件可发布，验证事实与结构门禁仍保持严格。"""
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

from app.publication.context import is_publishable_relationship
from app.publication.contracts import _validate_relationship_materialization_drivers
from app.publication.relationship_validation_evidence import relationship_validation_is_nonblocking


def _relationship(condition="no_matches"):
    return {
        "relationship_key": "repairs", "materialization_mode": "source_backed",
        "materialization_status": "stale",
        "relationship_rule": {"materialization_driver": {"table": "repairs"}},
        "evidence_refs": [{
            "evidence_type": "relationship_source_validation",
            "contract": "relationship_source_validation/v2", "status": "stale",
            "data_condition": {"status": condition, "blocking": False},
            "issues": [{"code": "relationship_join_no_matches", "severity": "warning", "blocking": False, "data_condition": True}],
            "relation_fetch": {"available": False, "endpoint_presence_verified": False},
        }],
    }


@pytest.mark.parametrize("condition", ["no_matches", "partial_matches", "empty_driver", "not_verified"])
def test_legacy_data_conditions_pass_both_gates_without_faking_verified(condition):
    relation = _relationship(condition)
    before = deepcopy(relation)
    assert relationship_validation_is_nonblocking(relation)
    assert is_publishable_relationship(relation)
    _validate_relationship_materialization_drivers({"relationships": [relation]})
    assert relation == before
    assert relation["materialization_status"] == "stale"


@pytest.mark.parametrize("mutation", ["technical", "structural", "old_contract", "unknown_condition", "unknown_status", "missing_evidence", "latest_error"])
def test_unknown_contract_and_platform_errors_still_block(mutation):
    relation = _relationship()
    evidence = relation["evidence_refs"][-1]
    if mutation == "technical": evidence["issues"][0]["technical_issue"] = True
    elif mutation == "structural": evidence["issues"].append({"code": "field_not_found", "severity": "error"})
    elif mutation == "old_contract": evidence["contract"] = "relationship_source_validation/v1"
    elif mutation == "unknown_condition": evidence["data_condition"]["status"] = "unknown"
    elif mutation == "unknown_status": relation["materialization_status"] = "unknown"
    elif mutation == "missing_evidence": relation["evidence_refs"] = []
    elif mutation == "latest_error": relation["evidence_refs"].append({**evidence, "issues": [{"severity": "error"}]})
    assert not relationship_validation_is_nonblocking(relation)
    with pytest.raises(ValueError): is_publishable_relationship(relation)
    with pytest.raises(ValueError): _validate_relationship_materialization_drivers({"relationships": [relation]})


def test_data_condition_does_not_waive_missing_driver_contract():
    relation = _relationship()
    relation["relationship_rule"] = {}
    with pytest.raises(ValueError, match="materialization_driver"):
        _validate_relationship_materialization_drivers({"relationships": [relation]})


def test_data_condition_does_not_waive_new_definition_binding_contract():
    from app.publication.context import is_materializable_relationship
    relation = _relationship()
    relation['relationship_definition'] = {'realization': 'materialize'}
    relation['relationship_compilation'] = {'status': 'pending', 'dependencies': []}
    with pytest.raises(ValueError, match='物化依赖未就绪'):
        is_materializable_relationship(relation)
    with pytest.raises(ValueError, match='物化依赖未就绪'):
        _validate_relationship_materialization_drivers({'relationships': [relation]})


def test_platform_and_data_plane_share_nonblocking_classification():
    path = Path(__file__).resolve().parents[3] / "backend/services/relationship_validation_evidence.py"
    spec = spec_from_file_location("platform_relationship_evidence", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    for condition in ["no_matches", "partial_matches", "empty_driver", "not_verified", "unknown"]:
        relation = _relationship(condition)
        assert module.relationship_validation_is_nonblocking(relation) == relationship_validation_is_nonblocking(relation)
