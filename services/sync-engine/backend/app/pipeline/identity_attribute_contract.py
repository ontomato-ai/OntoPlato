"""System-generated identity attributes; ordinary business ``id`` is unrelated.

Mirrored in data-sync app/pipeline/identity_attribute_contract.py. This module
contains only the immutable IR contract, not rendering or database access.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

IDENTITY_ATTRIBUTE_CONTRACT_VERSION = "identity-attribute-rid/v1"
IDENTITY_ATTRIBUTE_CONTRACT = IDENTITY_ATTRIBUTE_CONTRACT_VERSION
GENERATED_IDENTITY_ATTRIBUTE_CONTRACT = IDENTITY_ATTRIBUTE_CONTRACT_VERSION


def _get(value: Any, key: str, default: Any = None) -> Any:
    return value.get(key, default) if isinstance(value, Mapping) else getattr(value, key, default)


def is_generated_identity_attribute(attribute: Any) -> bool:
    if _get(attribute, "generation_rule_ref") == "identity_rule":
        return True
    spec = _get(attribute, "generation_spec") or {}
    return isinstance(spec, Mapping) and spec.get("system_generated") is True and spec.get("identity_attribute_contract") == IDENTITY_ATTRIBUTE_CONTRACT_VERSION


def identity_step_params(*, identity_rule: Mapping[str, Any], entity_key: str, namespace: str = "") -> dict[str, Any]:
    rule = dict(identity_rule)
    params = {"identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
              "generation_rule_ref": "identity_rule", "entity_key": str(entity_key), "namespace": str(namespace),
              "identity_rule": rule, "fields": list(rule.get("source_key_fields") or rule.get("source_columns") or [])}
    validate_identity_step_params(params)
    return params


def validate_identity_step_params(params: Any) -> dict[str, Any]:
    if not isinstance(params, Mapping) or params.get("identity_attribute_contract") != IDENTITY_ATTRIBUTE_CONTRACT_VERSION or params.get("generation_rule_ref") != "identity_rule":
        raise ValueError("generated_identity_attribute_upgrade_required: 缺少系统派生标识契约，请重新编译并创建新发布候选/批次")
    rule = params.get("identity_rule")
    if not isinstance(rule, Mapping) or not str(rule.get("id_expression") or "").strip() or not str(rule.get("primary_source_table") or "").strip():
        raise ValueError("系统派生标识必须绑定完整对象 identity_rule 与主来源表")
    fields = list(rule.get("source_key_fields") or rule.get("source_columns") or [])
    if not fields or list(params.get("fields") or []) != fields or not str(params.get("entity_key") or "").strip():
        raise ValueError("系统派生标识必须包含全部身份组件与对象技术键")
    return dict(params)


def _identity_rule(entity: Mapping[str, Any]) -> dict[str, Any]:
    rule = entity.get("identity_rule") or entity.get("primary_key")
    if isinstance(rule, Mapping):
        return dict(rule)
    refs = entity.get("source_refs") or []
    if isinstance(refs, Mapping): refs = [refs, *(refs.get("fields") or [])]
    return next((dict(ref["identity_rule"]) for ref in refs if isinstance(ref, Mapping) and isinstance(ref.get("identity_rule"), Mapping)), {})


def _rule_signature(rule: Mapping[str, Any]) -> tuple[Any, ...]:
    """Source-column aliases name the same ordered identity components."""
    return (str(rule.get("id_expression") or "").strip(),
            str(rule.get("primary_source_table") or "").strip(),
            list(rule.get("source_key_fields") or rule.get("source_columns") or []),
            rule.get("value_bindings") or {})


def generated_identity_plan_issues(plan: Mapping[str, Any], *, require_plan_contract: bool = True) -> list[dict[str, Any]]:
    ontology = plan.get("ontology") or {}
    targets = {}
    for entity in ontology.get("classes") or []:
        key = str(entity.get("entity_key") or entity.get("class_name") or "")
        for attribute in entity.get("attributes") or []:
            if is_generated_identity_attribute(attribute):
                field = str(attribute.get("field_name") or attribute.get("attr_key") or attribute.get("name") or "")
                targets[(key, field)] = _identity_rule(entity)
    if not targets:
        return []
    issues = []
    if require_plan_contract and ontology.get("identity_attribute_contract") != IDENTITY_ATTRIBUTE_CONTRACT_VERSION:
        issues.append({"code": "generated_identity_attribute_upgrade_required", "reason": "plan_contract_missing"})
    rules = (plan.get("mapping") or {}).get("rules") or []
    for (key, field), identity in targets.items():
        writers = []
        for rule in rules:
            ir = rule.get("mapping_ir") or rule
            target = ir.get("target_ref") or {}
            if str(target.get("entity_key") or target.get("class_name") or "") == key and str(target.get("field_name") or target.get("attribute_key") or "") == field:
                writers.append((rule, ir))
        reason = ""
        if len(writers) != 1:
            reason = "generated_identity_requires_one_writer"
        else:
            _rule, ir = writers[0]
            steps = ir.get("execution_plan") or []
            try:
                if len(steps) != 1 or steps[0].get("type") != "identity":
                    raise ValueError("generated_identity_requires_identity_step")
                params = validate_identity_step_params(steps[0].get("params"))
                declared = params["identity_rule"]
                if _rule_signature(declared) != _rule_signature(identity):
                    raise ValueError("generated_identity_rule_mismatch")
                if params["entity_key"] != key:
                    raise ValueError("generated_identity_entity_mismatch")
            except ValueError as error:
                reason = str(error)
        if reason:
            issues.append({"code": "generated_identity_attribute_upgrade_required", "entity_key": key, "attribute_key": field,
                           "mapping_definition_ids": [rule.get("mapping_definition_id") or rule.get("id") for rule, _ in writers], "reason": reason})
    return issues


def identity_attribute_contract_issues(ontology: Mapping[str, Any], mapping: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Frozen authoring bundles precede runtime plan stamping; never mutate them."""
    return generated_identity_plan_issues({"ontology": ontology, "mapping": mapping}, require_plan_contract=False)


__all__ = ["IDENTITY_ATTRIBUTE_CONTRACT_VERSION", "IDENTITY_ATTRIBUTE_CONTRACT", "GENERATED_IDENTITY_ATTRIBUTE_CONTRACT", "is_generated_identity_attribute",
           "identity_step_params", "validate_identity_step_params", "generated_identity_plan_issues", "identity_attribute_contract_issues"]


def publish_identity_writer_issues(ontology: Mapping[str, Any], mapping: Mapping[str, Any]) -> list[dict[str, Any]]:
    # Unbound attributes are handled by mapping readiness. An existing writer must implement the identity rule.
    return [item for item in identity_attribute_contract_issues(ontology, mapping) if item.get("mapping_definition_ids")]
