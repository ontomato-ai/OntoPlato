"""Describe which published outputs must be acknowledged for each physical scan."""
from collections import defaultdict
from hashlib import sha256
import json

from services.mapping_source_coherence import _SourceScans, _identity_rule
from services.mapping_lookup import table_lookup_source
from services.relationship_source_roles import relationship_table_sources
from services.object_row_policy import entity_object_row_policy


def scoped_anchor(scan, anchor, ontology, window):
    """Resolve one table's position for the outputs selected in this frozen request."""
    coverage = scan.get('scope_coverage') or {}
    if not anchor or coverage.get('signature') != anchor.get('signature'):
        return {}
    if anchor.get('revision'):
        return anchor
    positions = anchor.get('outputs') or {}
    outputs = set(coverage.get('outputs') or [])
    selected = set(window.get('selected_classes') or [])
    if selected:
        objects = set(selected)
        relations = set()
        for edge in ontology.get('relationships') or ontology.get('relations') or []:
            ends = {edge.get('from_class'), edge.get('to_class')}
            if ends <= selected or window.get('include_related_classes', True) and ends & selected:
                objects.update(ends)
                relations.add('relation:' + str(edge.get('relationship_key') or edge.get('edge_name')))
        outputs &= {'object:' + str(name) for name in objects} | relations
    revisions = {positions.get(name) for name in outputs}
    return {**anchor, 'revision': next(iter(revisions)) if len(revisions) == 1 else None,
            'selected_outputs': sorted(outputs)}


def published_scope_coverage(scans, ontology, mapping, release_hash):
    classes = ontology.get('classes') or []
    catalog = _SourceScans(scans, classes)
    all_ids = set(catalog.scans)
    inputs = defaultdict(set)

    def resolve(ref):
        return set(catalog.candidates(ref.get('table_name') or ref.get('table') or '', ref)) or all_ids

    def lookups(steps):
        result = set()
        for step in steps or []:
            if step.get('type') in {'lookup_map', 'dictionary_lookup', 'lookup'}:
                source = table_lookup_source(step.get('params') or {})
                if source:
                    result.update(resolve(vars(source)))
        return result

    for item in classes:
        name = item.get('class_name') or item.get('entity_key')
        identity = _identity_rule(item)
        primary = identity.get('primary_source_table')
        deps = inputs['object:' + str(name)]
        if primary:
            deps.update(catalog.identity_candidates(primary, identity, item.get('source_refs')) or all_ids)
        composition = identity.get('composition') or {}
        for ref in [*(identity.get('source_key_mappings') or []), *(composition.get('sources') or [])]:
            if isinstance(ref, dict) and (ref.get('table_name') or ref.get('table')):
                deps.update(resolve(ref))
        for join in composition.get('joins') or []:
            for side in ('left_projection', 'right_projection'):
                deps.update(lookups((join.get(side) or {}).get('execution_plan')))
        if not deps and primary:
            deps.update(all_ids)
    for rule in mapping.get('rules') or []:
        ir = rule.get('mapping_ir') or {}
        target = ir.get('target_ref') or {}
        deps = inputs['object:' + str(target.get('entity_key') or target.get('class_name'))]
        for ref in ir.get('source_refs') or []:
            if isinstance(ref, dict):
                deps.update(resolve(ref))
        deps.update(lookups(ir.get('execution_plan')))
    for item in ontology.get('relationships') or ontology.get('relations') or []:
        if item.get('materialization_mode') in {'semantic_only', 'deferred'}:
            continue
        key = item.get('relationship_key') or item.get('relation_key') or item.get('edge_name')
        deps = inputs['relation:' + str(key)]
        for endpoint in ('from_class', 'to_class'):
            deps.update(inputs.get('object:' + str(item.get(endpoint))) or all_ids)
        for rule in (item.get('relationship_rule') or {}, item.get('relation_fetch_spec') or {}):
            refs = relationship_table_sources(rule)
            for alias, ref in refs.items():
                deps.update(resolve({'table_name': alias, **ref}))
            for table, ds in (rule.get('table_datasources') or {}).items():
                deps.update(resolve({'table_name': table, 'datasource_id': ds}))
            driver = rule.get('materialization_driver')
            if isinstance(driver, dict) and driver.get('table'):
                deps.update(resolve({**driver, **refs.get(driver['table'], {})}))
            for projection in (rule.get('join_projections') or {}).values():
                deps.update(lookups(projection.get('execution_plan')))
    coverage = {}
    for scan_id, scan in catalog.scans.items():
        consumers = sorted(key for key, ids in inputs.items() if scan_id in ids)
        identity = [release_hash, scan_id, consumers,
                    *[scan.get(key) for key in ('datasource_id', 'storage', 'schema_name', 'table_name',
                                                'table_ref', 'schema_fingerprint', 'row_scope_fingerprint')]]
        dependencies = set().union(*(inputs[key] for key in consumers))
        identity.append(sorted((key, catalog.scans[key].get('row_scope_fingerprint'),
                                catalog.scans[key].get('schema_fingerprint')) for key in dependencies))
        objects = [item for item in classes if 'object:' + str(item.get('class_name') or item.get('entity_key')) in consumers]
        direct = bool(objects) and all(entity_object_row_policy(item) == 'per_row'
            and inputs['object:' + str(item.get('class_name') or item.get('entity_key'))] == {scan_id}
            and (_identity_rule(item).get('composition') or {}).get('kind') != 'join' for item in objects)
        coverage[scan_id] = {'outputs': consumers, 'dependencies': sorted(dependencies), 'direct_row_delete': direct,
                            'output_dependencies': {key: sorted(inputs[key]) for key in consumers}, 'signature': sha256(
            json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()}
    return coverage
