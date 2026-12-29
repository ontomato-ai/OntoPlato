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


def prepare_new_source_identities(entities, schemas):
    """Derive only declared single-table SQL primary keys, never sampled uniqueness."""
    from services.ontology_identity_applicability import object_identity_rule, object_requires_identity_rule

    decisions = []
    for item in entities:
        if not object_requires_identity_rule(item) or object_identity_rule(item):
            continue
        name = item.get("entity_key") or item.get("class_name") or item.get("name_en")
        refs = item.get("source_refs") or []
        refs = [refs] if isinstance(refs, dict) else refs
        sources = {(str(r.get("datasource_id") or ""), str(r.get("table_name") or r.get("table") or ""))
                   for r in refs if isinstance(r, dict)}
        candidates = [s for s in schemas if (str(s["datasource_id"]), s["table_name"]) in sources]
        if len(sources) == 1 and len(candidates) == 1 and len(refs) == 1:
            schema = candidates[0]
            keys = schema.get("physical_primary_key")
            if (isinstance(keys, list) and keys and all(isinstance(k, str) and k and k in schema["physical_fields"] for k in keys)
                    and len(set(keys)) == len(keys) and schema.get("source_object_kind") in {None, "", "none", "table"}
                    and item.get("source_tables") in (None, [], [schema["table_name"]]) and not item.get("primary_key_fields")):
                item["identity_rule"] = {"primary_source_table": schema["table_name"],
                                         "datasource_id": schema["datasource_id"], "source_key_fields": list(keys)}
                decisions.append({"entity_key": name, "action": "compile_declared_primary_key", "fields": list(keys)})
                continue
        decisions.append({"entity_key": name, "action": "resolve_multi_source" if len(sources) > 1 else "confirm_business_key",
                          "recommendation": ("先核对多表是否为同一粒度；同构分表可按来源标识和业务键联合，异构来源先确认关联或拆分。"
                                             if len(sources) > 1 else "请核对来源表和有序唯一键，勿使用行号或随机标识。"),
                          "sources": [{"datasource_id": s["datasource_id"], "table_name": s["table_name"],
                                       "candidate_key": s.get("candidate_primary_key") or []} for s in candidates]})
    return decisions


def instance_source_coverage(entities, attributes, mappings):
    """Expose absent writers to AI without synthesizing nulls or changing the virtual model."""
    from app.schemas.field_mapping import mapping_definition_is_inactive
    from services.generated_identity_attribute_contract import is_generated_identity_attribute
    from services.ontology_identity_applicability import object_requires_identity_rule

    writers = {(m.entity_id, m.attribute_id) for m in mappings if not mapping_definition_is_inactive(m)
               and getattr(m, "status", None) != "superseded"}
    by_id = {e.id: e for e in entities}
    coverage = []
    for attr in attributes:
        entity = by_id.get(attr.entity_id)
        if (entity is None or getattr(attr, "enabled", True) is False or is_generated_identity_attribute(attr)
                or (attr.entity_id, attr.id) in writers):
            continue
        if not object_requires_identity_rule({"source_refs": entity.source_refs}):
            continue
        refs = getattr(attr, "source_field_refs", None) or {}
        fields = refs.get("fields") if isinstance(refs, dict) else []
        candidates = [{k: f.get(k) for k in ("datasource_id", "table_name", "field_name")} for f in fields or []
                      if isinstance(f, dict) and f.get("field_name") and f.get("table_name") and f.get("datasource_id")]
        coverage.append({"entity_key": entity.entity_key, "attribute_key": attr.attr_key,
                         "required": bool(getattr(attr, "required", False)), "source_candidates": candidates,
                         "action": "verify_mapping" if candidates else "confirm_source"})
    return coverage
