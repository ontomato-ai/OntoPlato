from copy import deepcopy

import pytest

from app.publication.platform_handoff import freeze_platform_release
from app.snapshot_contract import checksum, validate_bundle
from test_publication_plan_contract import published_candidate_plan


def fixture():
    plan = published_candidate_plan()
    semantics = {'contract': 'data-sync-semantics/v1', 'assets': []}
    receipt = {**plan['version_binding'], 'domain_id': 'pilot-a', 'project_id': plan['project_id'],
               'plan_checksum': plan['plan_checksum'], 'semantic_snapshot_checksum': checksum(semantics)}
    return dict(domain_id='pilot-a', project_id=plan['project_id'], receipt=receipt, plan=plan, semantics=semantics)


def test_freeze_passes_existing_engine_validator_and_does_not_mutate():
    args = fixture()
    saved = deepcopy(args)
    bundle = freeze_platform_release(**args)
    assert args == saved
    context = validate_bundle(args['project_id'], bundle)
    assert context['resources']['publication_plan'] == args['plan']
    assert freeze_platform_release(**args)['checksum'] == bundle['checksum']


@pytest.mark.parametrize('field,value', [('domain_id', 'pilot-b'), ('project_id', 5),
    ('release_candidate_status', 'draft'), ('plan_checksum', 'x'), ('mapping_bundle_id', 8),
    ('validation_snapshot_hash', 'different'), ('target_eligibility', {'*': 'blocked'})])
def test_refuses_mismatched_owner_binding(field, value):
    args = fixture()
    args['receipt'][field] = value
    with pytest.raises(ValueError):
        freeze_platform_release(**args)


def test_tampered_plan_and_foreign_semantics_are_not_resealed():
    args = fixture()
    args['plan']['ontology']['publish_namespace'] = 'changed'
    with pytest.raises(ValueError, match='checksum'):
        freeze_platform_release(**args)
    args = fixture()
    args['semantics']['assets'] = [{'project_id': args['project_id'] + 1}]
    with pytest.raises(ValueError, match='其他项目'):
        freeze_platform_release(**args)


def test_rejects_substituted_same_project_semantics_and_missing_receipt_digest():
    args = fixture()
    args['semantics']['assets'] = [{'project_id': args['project_id'], 'name': 'different release'}]
    with pytest.raises(ValueError, match='semantic snapshot checksum'):
        freeze_platform_release(**args)
    args = fixture()
    del args['receipt']['semantic_snapshot_checksum']
    with pytest.raises(ValueError, match='semantic snapshot checksum'):
        freeze_platform_release(**args)
