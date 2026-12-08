"""Object identity contract stability checks.

Plan A keeps object IDs deterministic from source business identity. Ordinary
model edits must not change them. Identity contract changes are allowed only as
an explicit, reviewable migration boundary; they must not silently re-key rows
in the next sync.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from services.ontology_identity_compatibility import prepare_platform_identity
from services.platform_object_id import ALGORITHM


# 历史快照中的字段引用和当前规则中的顶层绑定是同一来源的两种存储形状。
_LEGACY_V2_SERIALIZATION_FIELDS = {
    "datasource_id", "data_source_id", "primary_source_table", "table_name", "source_table",
    "source_field_refs", "source_key_fields", "source_columns", "id_expression",
    "strategy", "rule_type", "row_policy", "sample_validation",
}


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else ([] if value is None else [value])


def _identity_rule(entity: Mapping[str, Any]) -> dict[str, Any]:
    direct = _as_dict(entity.get("identity_rule") or entity.get("identityRule"))
    if direct:
        return direct
    refs = entity.get("source_refs") or entity.get("sourceRefs") or []
    if isinstance(refs, Mapping):
        nested = _as_dict(refs.get("identity_rule"))
        if nested:
            return nested
        refs = refs.get("fields") or []
    for ref in _as_list(refs):
        if isinstance(ref, Mapping):
            nested = _as_dict(ref.get("identity_rule"))
            if nested:
                return nested
    return {}


def _entity_key(entity: Mapping[str, Any]) -> str:
    return str(entity.get("entity_key") or entity.get("class_name") or entity.get("name") or "").strip()


def _contract_payload(entity: Mapping[str, Any]) -> dict[str, Any]:
    rule = _identity_rule(entity)
    raw_fields = rule.get("source_key_fields") or rule.get("source_columns") or []
    if isinstance(raw_fields, (str, bytes)):
        raw_fields = [raw_fields]
    fields = [str(item).strip() for item in raw_fields if str(item or "").strip()]
    return {
        "object_type_uid": str(
            rule.get("object_type_uid")
            or entity.get("object_type_uid")
            or entity.get("entity_uid")
            or _entity_key(entity)
        ).strip(),
        "datasource_id": str(rule.get("datasource_id") or ""),
        "value_contract": {key: rule[key] for key in ("normalization", "normalization_rules", "canonicalization", "null_policy", "empty_policy", "trim", "casefold", "hash_algorithm", "algorithm_version", "identity_contract_version", "identity_value_contract", "object_id_algorithm") if key in rule},
        "primary_source_table": str(rule.get("primary_source_table") or "").strip(),
        "source_key_fields": fields,
        "strategy": str(rule.get("strategy") or rule.get("rule_type") or "").strip().lower(),
        "id_expression": str(rule.get("id_expression") or "").strip(),
        "row_policy": str(rule.get("row_policy") or "per_row").strip().lower(),
        "value_bindings": _as_dict(rule.get("value_bindings")),
        "source_key_mappings": _as_list(rule.get("source_key_mappings")),
    }


def _contract_hash(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _entities_by_key(ontology: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    entities = ontology.get("classes") or ontology.get("entities") or ontology.get("objects") or []
    return {
        key: entity
        for entity in entities if isinstance(entity, Mapping) and (key := _entity_key(entity))
    } if isinstance(entities, list) else {}


def _contract_snapshot(entities: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    snapshot = {}
    for key, entity in entities.items():
        payload = _contract_payload(entity)
        snapshot[key] = {**payload, "contract_hash": _contract_hash(payload)}
    return snapshot


def identity_contract_snapshot(ontology: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return _contract_snapshot(_entities_by_key(ontology))


def _datasource_id(value: Any) -> str:
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and value.isascii() and value.isdecimal() and not value.startswith("0"):
        return value
    return ""


def _legacy_field_ref_binding(rule: Mapping[str, Any], fields: list[str]) -> tuple[str, str] | None:
    refs = rule.get("source_field_refs")
    if not isinstance(refs, list) or not refs:
        return None
    bindings = set()
    covered = set()
    for ref in refs:
        if not isinstance(ref, Mapping):
            return None
        field = ref.get("field_name")
        datasource = _datasource_id(ref.get("datasource_id"))
        table = ref.get("table_name")
        if not isinstance(field, str) or field not in fields or not datasource or not isinstance(table, str) or not table:
            return None
        # 当前已确认的旧形状只保存这三项。其他定位元数据不能静默丢弃。
        if ref.keys() - {"field_name", "datasource_id", "table_name"}:
            return None
        bindings.add((datasource, table))
        covered.add(field)
    if len(bindings) == 1 and covered == set(fields):
        return next(iter(bindings))
    return None


def _legacy_v2_compatibility(
    old: Mapping[str, Any],
    new: Mapping[str, Any],
    old_rule: dict[str, Any],
    new_rule: dict[str, Any],
) -> str | None:
    # 只有旧快照中明确声明 v2 且未序列化表达式、新快照中已规范编译的规则属于此兼容路径。
    if (
        old_rule.get("object_id_algorithm") != ALGORITHM
        or new_rule.get("object_id_algorithm") != ALGORITHM
        or old_rule.get("id_expression") not in (None, "")
        or not new["id_expression"]
        or not old_rule.get("object_type_uid")
        or old_rule["object_type_uid"] != new_rule.get("object_type_uid")
    ):
        return None
    serialization_keys = {"datasource_id", "primary_source_table", "id_expression", "contract_hash"}
    if any(old[key] != new[key] for key in old.keys() - serialization_keys):
        return None
    behavior_keys = (old_rule.keys() | new_rule.keys()) - _LEGACY_V2_SERIALIZATION_FIELDS
    if any(old_rule.get(key) != new_rule.get(key) for key in behavior_keys):
        return None

    new_binding = (_datasource_id(new_rule.get("datasource_id")), new["primary_source_table"])
    if not all(new_binding):
        return None
    try:
        compiled = prepare_platform_identity(new_rule, new["object_type_uid"])
    except ValueError:
        return None
    if compiled.get("id_expression") != new_rule.get("id_expression"):
        return None

    # 两侧任何可验证的主来源差异，都属于实际变更。
    if any(old[key] and old[key] != expected for key, expected in zip(("datasource_id", "primary_source_table"), new_binding)):
        return None
    binding = _legacy_field_ref_binding(old_rule, old["source_key_fields"])
    if binding is not None and binding != new_binding:
        return None

    # 有来源歧义时保留后台诊断，不能用序列化差异本身推定实例会重键。
    if binding is None:
        return "unknown"
    for rule in (old_rule, new_rule):
        for key, expected in (("data_source_id", new_binding[0]), ("table_name", new_binding[1]), ("source_table", new_binding[1])):
            if rule.get(key) and str(rule[key]) != expected:
                return "unknown"
    if new_rule.get("source_field_refs") and _legacy_field_ref_binding(new_rule, new["source_key_fields"]) != new_binding:
        return "unknown"
    old_input = {**old_rule, "primary_source_table": binding[1]}
    if old_rule.get("source_columns") == old_rule.get("source_field_refs"):
        # 有些旧快照还把同一组字段引用重复记录到 source_columns。
        old_input.pop("source_columns", None)
    try:
        recovered = prepare_platform_identity(old_input, old["object_type_uid"])
    except ValueError:
        return "unknown"
    return "equivalent" if recovered.get("id_expression") == compiled["id_expression"] else None


def identity_contract_changes(
    previous_ontology: Mapping[str, Any] | None,
    current_ontology: Mapping[str, Any] | None,
    *,
    compatibility_diagnostics: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compare identity contracts, optionally collecting legacy upgrade diagnostics."""

    previous_entities = _entities_by_key(previous_ontology or {})
    current_entities = _entities_by_key(current_ontology or {})
    previous = _contract_snapshot(previous_entities)
    current = _contract_snapshot(current_entities)
    if not previous:
        return []
    issues: list[dict[str, Any]] = []
    by_uid = {item["object_type_uid"]: key for key, item in current.items()}
    remaining = dict(current)
    pairs = []
    for old_key, old in previous.items():
        key = by_uid.get(old["object_type_uid"], old_key)
        new = remaining.pop(key, None)
        if new and old["object_type_uid"] == old_key == key:
            # Backfilling the stable type identifier alone preserves legacy RIDs.
            old = dict(old, object_type_uid=new["object_type_uid"])
            old["contract_hash"] = _contract_hash({k: v for k, v in old.items() if k != "contract_hash"})
        previous_namespace = (previous_ontology or {}).get("namespace") or (previous_ontology or {}).get("publish_namespace")
        current_namespace = (current_ontology or {}).get("namespace") or (current_ontology or {}).get("publish_namespace")
        if any(token in old["id_expression"] for token in ("{namespace}", "{datagov}")) and previous_namespace != current_namespace:
            old = dict(old, contract_hash=None)
        pairs.append((old_key, key, old, new))
    pairs.extend((None, key, None, new) for key, new in remaining.items())
    for old_key, key, old, new in pairs:
        if old and new:
            if old["contract_hash"] == new["contract_hash"]:
                continue
            compatibility = _legacy_v2_compatibility(
                old, new, _identity_rule(previous_entities[old_key]), _identity_rule(current_entities[key]),
            )
            if compatibility:
                if compatibility_diagnostics is not None:
                    compatibility_diagnostics.append({
                        "target": key,
                        "status": compatibility,
                        "code": "legacy_v2_identity_serialization",
                    })
                continue
        if old and not new:
            reason = f"对象 {key} 在新本体中不存在；删除对象会改变既有 object_id 的对应关系。"
            severity = "error"
            details = {"old": old, "new": None}
        elif new and not old:
            reason = f"对象 {key} 是新增对象；不会影响既有对象，但需要确认是否与旧对象重命名重复。"
            severity = "warning"
            details = {"old": None, "new": new}
        else:
            labels = {"source_key_fields": "身份字段", "datasource_id": "数据源", "primary_source_table": "身份主表",
                      "source_tables": "来源表", "object_type_uid": "对象类型标识", "strategy": "生成策略",
                      "id_expression": "标识表达式", "source_key_mappings": "来源键映射"}
            differences = [f"{label} {old.get(field)} → {new.get(field)}" for field, label in labels.items()
                           if old.get(field) != new.get(field)]
            detail = "，".join(differences) or "标识值的生成或归一化规则发生变化"
            reason = f"对象 {key} 的身份契约发生变化（{detail}）。同步前需确认既有实例的 ID 如何处理。"
            severity = "error"
            details = {"old": old, "new": new}
        issues.append({
            "code": "identity_contract_changed",
            "severity": severity,
            "target_type": "entity",
            "target": key,
            "scope": f"entity:{key}",
            "reason": reason,
            "recommendation": (
                "同步实例前，可确认在独立目标空间全量重建，或核对历史 ID 对应关系。"
            ),
            "waivable": False,
            "blocks_version_publish": False,
            "blocks_data_sync": severity == "error",
            "details": details,
        })
    return issues


__all__ = ["identity_contract_changes", "identity_contract_snapshot"]
