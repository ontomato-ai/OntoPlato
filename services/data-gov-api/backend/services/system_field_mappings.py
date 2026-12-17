"""Compile declared record metadata into the immutable mapping used for this release."""
from __future__ import annotations

import re

from services.generated_identity_attribute_contract import is_generated_identity_attribute


_TEXT = {"varchar", "text", "string"}
_INTEGER = {"int", "integer", "bigint"}
_BOOLEAN = {"boolean", "bool"}
_SYSTEM_SEMANTICS = {
    "system_record_uuid": ("stable_uuid", _TEXT),
    "system_content_revision": ("sync_revision", _INTEGER),
    "system_soft_delete_flag": ("logical_delete", _BOOLEAN),
    "system_write_origin": ("write_origin", _TEXT),
}


def _declared_writer(attr):
    constraints = attr.get("constraint_spec") or {}
    kind = str(attr.get("canonical_type") or attr.get("data_type") or attr.get("type") or "").lower()
    # The structured semantic type is independent of field names, language and dialect.
    if semantic_type := constraints.get("semantic_type"):
        declared = _SYSTEM_SEMANTICS.get(str(semantic_type))
        return declared[0] if declared and kind in declared[1] else None
    # Earlier imports stored governance evidence in their data dictionaries.
    if (not attr.get("required") and attr.get("nullable") is not False
            or constraints.get("maintenance") not in (None, "", "系统")):
        return None
    text = kind in _TEXT
    rule = str(constraints.get("business_rule") or attr.get("description") or "")
    # Legacy imports can carry an affirmative UUID primary-key declaration in two clauses.
    # Match complete clauses, so "不能由系统生成" or an example mentioning UUID is insufficient.
    clauses = {term.strip().removeprefix("规则：").strip().casefold()
               for term in re.split(r"[，,；;。\n]", rule)}
    if text and clauses & {"uuid主键", "uuid 主键"} and clauses & {"系统生成", "由系统生成"}:
        return "stable_uuid"
    if constraints.get("maintenance") != "系统":
        return None
    if (kind in _INTEGER
            and re.search(r"(?:^|[;；])乐观锁[^;；。]*(?:[，,]成功后|成功时)\+1(?:[;；。]|$)", rule)):
        return "sync_revision"
    if (kind in _BOOLEAN and attr.get("name_zh") in {"逻辑删除标志", "软删除标志"}
            and any(re.fullmatch(r"(?:[^不禁勿否]*(?:采用|使用))?(?:逻辑删除|软删除)", clause) for clause in clauses)):
        return "logical_delete"
    codes = set(re.findall(r"[a-z_]+", str(constraints.get("enum_options_text") or "").lower()))
    if text and attr.get("name_zh") == "写入来源" and {"import", "api"} <= codes:
        return "write_origin"
    return None


def compile_system_field_mappings(ontology, mapping):
    # New plans are compiled from mapping facts. A previous compilation is derived data.
    # Resuming a batch does not enter this compiler.
    mapping.pop("system_field_writers", None)
    bound = set()
    for rule in mapping.get("rules") or []:
        target = (rule.get("mapping_ir") or {}).get("target_ref") or {}
        if target.get("entity_key") and target.get("field_name"):
            bound.add((target["entity_key"], target["field_name"]))
    writers = {}
    has_legacy = False
    for entity in ontology.get("classes") or []:
        key = entity.get("entity_key") or entity.get("class_name")
        for attr in entity.get("attributes") or []:
            field = attr.get("field_name") or attr.get("attr_key")
            legacy = ((attr.get("constraint_spec") or {}).get("physical") or {}).get("postgresql_write_role")
            has_legacy |= bool(legacy)
            if (not key or not field or field == "object_id" or is_generated_identity_attribute(attr)
                    or (key, field) in bound or (entity.get("class_name"), field) in bound):
                continue
            if legacy:
                binding = {"operation": legacy, "targets": ["postgresql"]}
            elif operation := _declared_writer(attr):
                binding = {"operation": operation}
            else:
                continue
            writers.setdefault(key, {})[field] = binding
    if writers or has_legacy:
        mapping["system_field_writers"] = {"contract": "system-field-writers/v1", "classes": writers}
