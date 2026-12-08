"""Canonicalize platform identity on write and resolve working-copy rules without backfills."""
from __future__ import annotations

from typing import Any

from services.ontology_identity_applicability import DOCUMENT_CONCEPT_MARKERS
from services.platform_object_id import ALGORITHM, platform_identity_rule


def _ordered_fields(rule: dict[str, Any], key: str) -> list[str]:
    value = rule.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(field, str) or not field.strip() for field in value):
        raise ValueError(f"{key} 必须是有序的非空字段名列表")
    fields = [field.strip() for field in value]
    if len(set(fields)) != len(fields):
        raise ValueError(f"{key} 含重复身份字段")
    return fields


def prepare_platform_identity(rule: dict[str, Any], uid: str) -> dict[str, Any]:
    """Compile a declared v2 identity. Drafts may explicitly leave identity unresolved."""
    strategy = str(rule.get('strategy') or rule.get('rule_type') or '').strip().lower()
    if not rule or strategy in DOCUMENT_CONCEPT_MARKERS or strategy == 'identity_unresolved':
        return dict(rule)
    canonical = _ordered_fields(rule, 'source_key_fields')
    alias = _ordered_fields(rule, 'source_columns')
    if canonical and alias and canonical != alias:
        raise ValueError('source_key_fields 与 source_columns 的字段或顺序不一致')
    normalized = {**rule, 'source_key_fields': canonical or alias}
    normalized.pop('source_columns', None)
    if not normalized['source_key_fields'] or not str(rule.get('primary_source_table') or '').strip():
        raise ValueError('对象身份规则需要 primary_source_table 与非空 source_key_fields')
    compiled = platform_identity_rule(normalized, uid)
    if str(rule.get('id_expression') or '').strip() != compiled['id_expression']:
        compiled.pop('sample_validation', None)
    return compiled


def persisted_identity(source_refs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    refs = source_refs if isinstance(source_refs, list) else [source_refs]
    for ref in refs:
        if isinstance(ref, dict) and isinstance(ref.get('identity_rule'), dict):
            return dict(ref['identity_rule']), ref
    return {}, {}


def working_identity_projection(entity: Any) -> dict[str, Any]:
    """Preserve serialized legacy contracts; project only a recoverable empty v2 rule."""
    rule, _ = persisted_identity(getattr(entity, 'source_refs', None))
    if rule and not str(rule.get('id_expression') or '').strip():
        effective = effective_entity_identity(entity)
        if effective.get('id_expression'):
            return effective
    return rule


def effective_entity_identity(entity: Any) -> dict[str, Any]:
    """Resolve an ORM working-copy row without mutating it or changing an existing ID."""
    refs = getattr(entity, 'source_refs', None)
    rule, carrier = persisted_identity(refs)
    if not rule:
        return rule
    # Metadata belongs to the primary source only, never to an unrelated evidence ref.
    table = rule.get('primary_source_table') or rule.get('table_name')
    declared_datasource = rule.get('datasource_id') or rule.get('data_source_id')

    def table_of(ref: dict) -> Any:
        return ref.get('table_name') or ref.get('table')

    if table and (table_of(carrier) != table or (declared_datasource and str(carrier.get('datasource_id')) != str(declared_datasource))):
        candidates = [ref for ref in (refs if isinstance(refs, list) else [refs])
                      if isinstance(ref, dict) and table_of(ref) == table
                      and (not declared_datasource or str(ref.get('datasource_id')) == str(declared_datasource))]
        carrier = candidates[0] if len(candidates) == 1 else {}
    for key, value in {'primary_source_table': table_of(carrier), 'datasource_id': carrier.get('datasource_id'),
                       'schema_name': carrier.get('schema_name'), 'table_ref': carrier.get('table_ref'),
                       'scan_id': carrier.get('scan_id')}.items():
        if value and not rule.get(key):
            rule[key] = value
    uid = getattr(entity, 'platform_identity_uid', None)
    if not uid and rule.get('object_id_algorithm') == ALGORITHM:
        uid = rule.get('object_type_uid')
    if not uid or str(rule.get('id_expression') or '').strip():
        return rule
    try:
        return prepare_platform_identity(rule, uid)
    except ValueError as exc:
        return {**rule, 'identity_resolution_error': str(exc)}
