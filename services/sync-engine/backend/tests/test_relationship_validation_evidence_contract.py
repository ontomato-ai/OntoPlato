from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

from app.publication.relationship_validation_evidence import (
    RELATIONSHIP_SOURCE_VALIDATION_CONTRACT, relationship_source_evidence_state, RelationshipEvidenceUpgradeRequired,
)
from app.publication.context import is_publishable_relationship, publication_relationships
from app.publication.contracts import _validate_relationship_materialization_drivers


def relationship():
    from test_publication_plan_contract import controlled_edge_evidence
    return {"relationship_key": "order_customer", "materialization_mode": "source_backed",
        "materialization_status": "validated", "relationship_rule": {"materialization_driver": {"table": "orders"}},
        "evidence_refs": controlled_edge_evidence("order_customer")}


@pytest.mark.parametrize("case", ["legacy", "missing", "unverified", "current", "semantic"])
def test_both_consumer_gates_require_current_real_endpoint_evidence(case):
    row = relationship()
    if case == "legacy": row["evidence_refs"][0]["contract"] = "relationship_source_validation/v1"
    elif case == "missing": row["evidence_refs"] = []
    elif case == "unverified": row["evidence_refs"][0]["relation_fetch"]["endpoint_presence_verified"] = False
    elif case == "semantic": row.update(materialization_mode="semantic_only", evidence_refs=[])
    original = deepcopy(row)
    if case in {"current", "semantic"}:
        _validate_relationship_materialization_drivers({"relationships": [row]})
        assert is_publishable_relationship(row) is (case == "current")
    else:
        for gate in (lambda value: _validate_relationship_materialization_drivers({"relationships": [value]}), is_publishable_relationship):
            with pytest.raises(RelationshipEvidenceUpgradeRequired, match="relationship_validation_upgrade_required") as exc:
                gate(row)
            assert exc.value.required_action == "revalidate_new_release"
    assert row == original


def test_old_checkpoint_plan_is_rejected_instead_of_silently_losing_relationships():
    row = relationship()
    row["evidence_refs"][0]["contract"] = "relationship_source_validation/v1"
    plan = {"ontology": {"relationships": [row]}}
    with pytest.raises(RelationshipEvidenceUpgradeRequired):
        publication_relationships(plan)


def test_platform_and_consumer_evidence_contracts_are_identical(monkeypatch):
    path = Path(__file__).resolve().parents[3] / "backend/services/relationship_validation_evidence.py"
    if not path.exists():
        pytest.skip("platform source tree is absent in the standalone service image")
    # Import just the portable verifier; the two independent services both name their application `app`.
    # Do not boot the platform package inside the sync worker process.
    import sys, types
    from importlib import util
    name = 'services.sample_evidence'
    pkg = types.ModuleType('services'); pkg.__path__=[]
    monkeypatch.setitem(sys.modules,'services',pkg)
    spec = util.spec_from_file_location(name,path.with_name('sample_evidence.py'))
    verifier=util.module_from_spec(spec); spec.loader.exec_module(verifier); monkeypatch.setitem(sys.modules,name,verifier)
    spec = importlib.util.spec_from_file_location("platform_evidence_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    row = relationship()
    assert module.relationship_source_evidence_state(row) == relationship_source_evidence_state(row)
    assert module.RELATIONSHIP_SOURCE_VALIDATION_CONTRACT == RELATIONSHIP_SOURCE_VALIDATION_CONTRACT
