"""按稳定端点和完整键组解析已确认的身份引用。"""
from collections import defaultdict
from collections.abc import Mapping


_AUTHORITIES = frozenset({"native_foreign_key", "confirmed_source_relation", "declared_source_reference"})


def _endpoint_key(endpoint):
    if not isinstance(endpoint, Mapping):
        return None
    datasource = endpoint.get("datasource_id")
    table = endpoint.get("table_name")
    field = endpoint.get("field_name")
    if type(datasource) is not int or datasource <= 0:
        return None
    if not all(isinstance(value, str) and value.strip() for value in (table, field)):
        return None
    schema = endpoint.get("schema_name") or ""
    ref = endpoint.get("table_ref") or ""
    if not isinstance(schema, str) or not isinstance(ref, str):
        return None
    return datasource, table, schema, ref, field


def expand_identity_reference(source, target_fields, facts):
    """Expand only a complete declared key group containing the selected source field."""
    anchor = _endpoint_key(source)
    targets = [_endpoint_key(target) for target in target_fields]
    if not anchor or not targets or any(not target for target in targets):
        return None, [{"code": "identity_reference_invalid_keys"}]
    required = set(targets)
    groups = defaultdict(dict)
    for fact in facts:
        if fact.get("authority") not in _AUTHORITIES or not fact.get("reference"):
            continue
        left, right = _endpoint_key(fact.get("source")), _endpoint_key(fact.get("target"))
        group = fact.get("group") or fact["reference"]
        if left and right and isinstance(group, str):
            groups[fact["authority"], group][left, right] = fact["source"], fact["target"]
    possible = {}
    for components in groups.values():
        if len(components) != len(targets) or {right for _, right in components} != required:
            continue
        lefts = {left for left, _ in components}
        if anchor not in lefts or len(lefts) != len(targets) or any(left[:-1] != anchor[:-1] for left in lefts):
            continue
        key = tuple(sorted(components))
        possible[key] = {right: components[left, right] for left, right in components}
    if len(possible) > 1:
        return None, [{"code": "identity_reference_evidence_conflict"}]
    if not possible:
        return None, [{"code": "identity_reference_evidence_required"}]
    pairs = next(iter(possible.values()))
    return resolve_identity_reference([pairs[target] for target in targets], facts)


def resolve_identity_reference(pairs, facts):
    """仅消费已完成来源认证且以完整表标识归一化的事实。"""
    requested = [(_endpoint_key(source), _endpoint_key(target)) for source, target in pairs]
    required = set(requested)
    if (not requested or any(not source or not target for source, target in requested)
            or len({source for source, _ in requested}) != len(requested)
            or len({target for _, target in requested}) != len(requested)):
        return None, [{"code": "identity_reference_invalid_keys"}]
    source_keys = {source for source, _ in requested}
    groups = defaultdict(set)
    references = defaultdict(set)
    conflicts = set()
    for fact in facts:
        reference = fact.get("reference")
        if fact.get("authority") not in _AUTHORITIES or not isinstance(reference, str) or not reference:
            continue
        source = _endpoint_key(fact.get("source"))
        target = _endpoint_key(fact.get("target"))
        if not source or not target:
            continue
        pair = source, target
        group = fact.get("group") or reference
        if not isinstance(group, str):
            continue
        group_key = fact["authority"], group
        groups[group_key].add(pair)
        references[group_key, pair].add(reference)
        if source in source_keys and pair not in required:
            conflicts.add(reference)
    if conflicts:
        return None, [{"code": "identity_reference_evidence_conflict", "evidence": sorted(conflicts)}]
    matching_groups = [group for group, components in groups.items() if components == required]
    if not matching_groups:
        return None, [{"code": "identity_reference_evidence_required"}]
    return [
        {"source": dict(source), "target": dict(target), "evidence": sorted({
            reference for group in matching_groups for reference in references[group, pair]
        })}
        for (source, target), pair in zip(pairs, requested)
    ], []
