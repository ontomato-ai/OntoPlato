"""Freeze a full 2000-row plan using the same shape as the first verified run (batch #1)."""
import hashlib
import json
import os
import urllib.request

from app.publication.contracts import recompute_publication_plan_checksum, validate_publication_plan
from app.snapshot_contract import freeze_context

PROJECT = 82
ROWS = 50000
NAMESPACE = 'worker_resume5'
HEADERS = {'X-Data-Sync-Token': os.environ['DATA_SYNC_INTERNAL_TOKEN'], 'Content-Type': 'application/json'}


def call(path, data=None):
    request = urllib.request.Request(
        f'http://127.0.0.1:19081/api/v1/application{path}?project_id={PROJECT}',
        headers=HEADERS, data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)['data']


def main():
    binding = {
        'ontology_id': 9, 'ontology_version': 'probe-r62', 'semantic_revision_id': 17,
        'mapping_bundle_id': 23, 'release_candidate_id': 31, 'release_candidate_status': 'published',
        'release_candidate_hash': 'c' * 64, 'release_content_hash': 'fixture-r62',
        'release_validation_snapshot_id': 82, 'validation_snapshot_hash': 'fixture-r62-v',
        'release_quality_status': 'passed', 'target_eligibility': {'*': 'ready'},
    }
    model = {**binding, 'publish_namespace': NAMESPACE, 'classes': [{
        'entity_key': 'ProbeCustomer', 'class_name': 'ProbeCustomer',
        'attributes': [{'field_name': 'name', 'data_type': 'string'}],
        'identity_rule': {'primary_source_table': 'probe_customer',
                          'id_expression': '{namespace}_ProbeCustomer:{probe_customer.customer_id}'},
    }], 'relationships': []}
    plan = recompute_publication_plan_checksum({
        'contract': 'data-sync-plan/v1', 'project_id': PROJECT,
        'release_scope': {'scope_type': 'full'}, 'ontology': model,
        'mapping': {'contract': 'mapping-ir-bundle/v1', 'rules': [{
            'mapping_definition_id': 'probe-customer-name', 'status': 'ready',
            'mapping_ir': {
                'source_refs': [{'datasource_id': 901, 'table_name': 'probe_customer', 'field_name': 'name'}],
                'target_ref': {'entity_key': 'ProbeCustomer', 'field_name': 'name'},
                'execution_plan': [{'type': 'clean', 'params': {'trim': True}}],
                'validation_policy': {'required_before_publish': False},
                'error_policy': {'on_failure': 'quarantine'},
            }}]},
        'sources': [{'scan_id': 'probe-customer', 'datasource_id': 901, 'datasource_type': 'excel',
                     'table_name': 'probe_customer', 'storage': 'postgresql_view',
                     'row_count': ROWS, 'data_fingerprint': hashlib.sha256(b'r62').hexdigest()}],
        'quality_policy': {}, **binding, 'version_binding': binding,
    })
    validate_publication_plan(plan, require_published_candidate=True)
    bundle = freeze_context(PROJECT, {'resources': {
        'publication_plan': plan,
        'semantic_snapshot': {'contract': 'data-sync-semantics/v1', 'assets': []}}})
    call('/lineage/snapshots', {'bundle': bundle})
    print('snapshot frozen', PROJECT, ROWS)


if __name__ == '__main__':
    main()

