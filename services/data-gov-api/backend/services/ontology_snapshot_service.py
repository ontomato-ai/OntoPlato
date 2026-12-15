"""Ontology structured snapshot import/export helpers.

JSON is an interchange format here. The runtime fact source is the structured
ontology tables exposed through OntologyRepository.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

from services.ontology_relation_naming import unique_relationship_key

def _string(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _first_string(item: Dict[str, Any], keys: Iterable[str], default: str = "") -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, dict):
            continue
        text = _string(value)
        if text:
            return text
    return default


def _stable_key(value: str, prefix: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in value.strip())
    cleaned = "_".join(part for part in cleaned.split("_") if part)
    return cleaned or prefix


def _unique_key(base: str, seen: set[str], fallback: str) -> str:
    key = _stable_key(base, fallback)
    if key not in seen:
        seen.add(key)
        return key
    index = 2
    while f"{key}_{index}" in seen:
        index += 1
    unique = f"{key}_{index}"
    seen.add(unique)
    return unique


def _contains_cjk(value: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(value or ""))


def _split_zh_en(name_zh: str, name_en: str) -> tuple[str, str]:
    zh = _string(name_zh)
    en = _string(name_en)
    if en and _contains_cjk(en) and zh and not _contains_cjk(zh):
        return en, zh
    return zh or en, en or zh


def _list(value: Any) -> List[Dict[str, Any]]:
    return [item for item in (value or []) if isinstance(item, dict)]


def _domain_name_from_class(cls: Dict[str, Any]) -> str:
    domain = cls.get("domain")
    if isinstance(domain, dict):
        return _first_string(domain, ("name_zh", "name", "label", "domain_name"), "")
    return _string(domain)


def _attribute_source_field(attr: Dict[str, Any]) -> Dict[str, Any]:
    source = attr.get("source_field") or attr.get("source_column") or attr.get("source")
    if isinstance(source, dict):
        return source
    table = _first_string(attr, ("source_table", "table_name"), "")
    field = _first_string(attr, ("source_field", "source_column", "field_name", "column_name"), "")
    return {"table_name": table, "field_name": field} if table or field else {}


def _json_object(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _json_list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, list) else []


def _domain_parent_reference(item: Dict[str, Any]) -> str:
    for key in (
        "parent_domain_key",
        "parentDomainKey",
        "parent_domain_id",
        "parentDomainId",
        "parent_domain",
        "parentDomain",
    ):
        if key not in item:
            continue
        value = item.get(key)
        if isinstance(value, dict):
            return _first_string(
                value,
                ("domain_key", "key", "id", "domain_id", "name_en", "name_zh", "name"),
                "",
            )
        return _string(value)
    return ""


def _normalize_action(item: Dict[str, Any], *, entity_key: str, sort_order: int) -> Dict[str, Any]:
    action_key = _first_string(item, ("action_key", "key", "name_en", "name", "id"), f"action_{sort_order + 1}")
    return {
        "entity_key": entity_key,
        "action_key": action_key,
        "name_zh": _first_string(item, ("name_zh", "alias", "label", "name"), action_key),
        "name_en": _first_string(item, ("name_en", "action_key", "name"), action_key),
        "description": _first_string(item, ("description", "desc"), ""),
        "input_schema": _json_object(item.get("input_schema") or item.get("inputSchema")),
        "preconditions": _json_object(item.get("preconditions") or item.get("preconditions_schema")),
        "effects": _json_list(item.get("effects") or item.get("effect")),
        "permission_policy": _json_object(item.get("permission_policy") or item.get("permissionPolicy")),
        "execution_binding": _json_object(item.get("execution_binding") or item.get("executionBinding")),
        "status": _first_string(item, ("status", "lifecycle_status"), "draft"),
        "risk_level": _first_string(item, ("risk_level", "risk"), "medium"),
        "requires_confirmation": bool(item.get("requires_confirmation", item.get("requiresConfirmation", True))),
        **({"capability_anchor": _json_object(item.get("capability_anchor") or item.get("capabilityAnchor"))} if "capability_anchor" in item or "capabilityAnchor" in item else {}),
        **({"capability_evidence": _json_list(item.get("capability_evidence") or item.get("capabilityEvidence"))} if "capability_evidence" in item or "capabilityEvidence" in item else {}),
        **({"runtime_feedback": _json_object(item.get("runtime_feedback") or item.get("runtimeFeedback"))} if "runtime_feedback" in item or "runtimeFeedback" in item else {}),
        "sort_order": int(item.get("sort_order", sort_order) or 0),
    }


def _normalize_function(item: Dict[str, Any], *, entity_key: str, sort_order: int) -> Dict[str, Any]:
    function_key = _first_string(item, ("function_key", "key", "name_en", "name", "id"), f"function_{sort_order + 1}")
    purity = _first_string(item, ("purity", "side_effect_policy"), "pure").lower()
    execution_mode = "http_api" if purity == "external" else "sandbox_code"
    return {
        "entity_key": entity_key,
        "function_key": function_key,
        "name_zh": _first_string(item, ("name_zh", "alias", "label", "name"), function_key),
        "name_en": _first_string(item, ("name_en", "function_key", "name"), function_key),
        "description": _first_string(item, ("description", "desc"), ""),
        "input_schema": _json_object(item.get("input_schema") or item.get("inputSchema")),
        "output_schema": _json_object(item.get("output_schema") or item.get("outputSchema")),
        "expression": _string(item.get("expression") or item.get("logic") or item.get("query")),
        "purity": purity,
        "data_scope": _json_object(item.get("data_scope") or item.get("dataScope")),
        "permission_policy": _json_object(item.get("permission_policy") or item.get("permissionPolicy")),
        "execution_binding": _json_object(item.get("execution_binding") or item.get("executionBinding")),
        "execution_mode": execution_mode,
        **({"capability_anchor": _json_object(item.get("capability_anchor") or item.get("capabilityAnchor"))} if "capability_anchor" in item or "capabilityAnchor" in item else {}),
        **({"capability_evidence": _json_list(item.get("capability_evidence") or item.get("capabilityEvidence"))} if "capability_evidence" in item or "capabilityEvidence" in item else {}),
        **({"runtime_feedback": _json_object(item.get("runtime_feedback") or item.get("runtimeFeedback"))} if "runtime_feedback" in item or "runtimeFeedback" in item else {}),
        "status": _first_string(item, ("status", "lifecycle_status"), "draft"),
        "sort_order": int(item.get("sort_order", sort_order) or 0),
    }


def normalize_ontology_snapshot(snapshot: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Convert legacy/export JSON into structured ontology facts.

    The function is deliberately deterministic and conservative: it extracts
    known fields, keeps raw evidence in source_refs/evidence_refs, and does not
    invent business semantics when the snapshot does not contain them.
    """
    if not isinstance(snapshot, dict):
        snapshot = {}

    raw_domains = _list(snapshot.get("domains"))
    domain_by_name: Dict[str, Dict[str, Any]] = {}
    domain_by_reference: Dict[str, Dict[str, Any]] = {}
    raw_parent_references: List[tuple[Dict[str, Any], str]] = []
    domains: List[Dict[str, Any]] = []
    for index, item in enumerate(raw_domains):
        name_zh_raw = _first_string(item, ("name_zh", "nickname", "alias", "label", "domain_name", "name"), f"业务域{index + 1}")
        name_en_raw = _first_string(item, ("name_en", "id", "domain_key", "key", "name"), "")
        name_zh, name_en = _split_zh_en(name_zh_raw, name_en_raw)
        domain_key = _stable_key(_first_string(item, ("domain_key", "id", "key", "name_en"), name_en or name_zh), f"domain_{index + 1}")
        domain = domain_by_name.get(domain_key)
        if domain is not None:
            if not domain.get("description"):
                domain["description"] = _first_string(item, ("description", "desc"), "")
            if not domain.get("color"):
                domain["color"] = _first_string(item, ("color",), "")
        else:
            domain = {
                "domain_key": domain_key,
                "name_zh": name_zh,
                "name_en": name_en or domain_key,
                "description": _first_string(item, ("description", "desc"), ""),
                "color": _first_string(item, ("color",), ""),
                "source_refs": item,
            }
            domains.append(domain)
        domain_by_name[name_zh] = domain
        if name_en:
            domain_by_name[name_en] = domain
        domain_by_name[domain_key] = domain
        for reference in (
            domain_key,
            name_zh,
            name_en,
            item.get("id"),
            item.get("domain_id"),
            item.get("domain_key"),
        ):
            reference_key = _string(reference)
            if reference_key:
                domain_by_reference[reference_key] = domain
        parent_reference = _domain_parent_reference(item)
        if parent_reference:
            raw_parent_references.append((domain, parent_reference))

    for domain, parent_reference in raw_parent_references:
        parent = domain_by_reference.get(parent_reference)
        parent_key = parent.get("domain_key") if parent else ""
        if parent_key and parent_key != domain.get("domain_key"):
            domain["parent_domain_key"] = parent_key

    # Exported snapshots may carry a numeric parent_domain_id. Resolve it to
    # the stable domain key used by the structured repository and tree UI.
    domain_by_reference: Dict[str, Dict[str, Any]] = {}
    for item in raw_domains:
        domain_key = _stable_key(_first_string(item, ("domain_key", "id", "key", "name_en"), ""), "")
        if domain_key:
            domain_by_reference[domain_key] = domain_by_name.get(domain_key, {})
        raw_id = _first_string(item, ("domain_id",), "")
        if raw_id:
            domain_by_reference[raw_id] = domain_by_name.get(domain_key, {})
    for domain in domains:
        raw_parent = _string(domain.get("parent_domain_key"))
        if raw_parent and raw_parent in domain_by_reference:
            parent = domain_by_reference[raw_parent]
            domain["parent_domain_key"] = parent.get("domain_key") or raw_parent
        elif raw_parent and raw_parent in domain_by_name:
            domain["parent_domain_key"] = domain_by_name[raw_parent].get("domain_key") or raw_parent
        else:
            domain["parent_domain_key"] = raw_parent or None

    entities: List[Dict[str, Any]] = []
    attributes: List[Dict[str, Any]] = []
    entity_key_by_name: Dict[str, str] = {}
    seen_entity_keys: set[str] = set()
    for index, cls in enumerate(_list(snapshot.get("classes") or snapshot.get("classDefs"))):
        name_en_raw = _first_string(cls, ("name_en", "class_name", "name", "id"), f"Entity{index + 1}")
        name_zh_raw = _first_string(cls, ("name_zh", "class_alias", "nickname", "alias", "label"), name_en_raw)
        name_zh, name_en = _split_zh_en(name_zh_raw, name_en_raw)
        entity_key = _unique_key(
            _first_string(cls, ("entity_key", "class_key", "id", "class_name", "name"), name_en),
            seen_entity_keys,
            f"entity_{index + 1}",
        )
        domain_name = _domain_name_from_class(cls)
        domain = domain_by_name.get(domain_name) if domain_name else None
        if domain_name and not domain:
            domain = {
                "domain_key": _stable_key(domain_name, f"domain_from_entity_{index + 1}"),
                "name_zh": domain_name,
                "name_en": _stable_key(domain_name, f"domain_from_entity_{index + 1}"),
                "description": "",
                "color": "",
                "source_refs": {"from_class": name_en},
            }
            domains.append(domain)
            domain_by_name[domain_name] = domain

        identity_rule = cls.get("identity_rule") if isinstance(cls.get("identity_rule"), dict) else {}
        platform_identity_uid = cls.get("platform_identity_uid")
        if not platform_identity_uid and identity_rule.get("object_id_algorithm") == "object_id_v2":
            platform_identity_uid = identity_rule.get("object_type_uid")
        entity = {
            "entity_key": entity_key,
            "name_zh": name_zh,
            "name_en": name_en,
            "description": _first_string(cls, ("description", "desc"), ""),
            "entity_type": _first_string(cls, ("entity_type", "type"), ""),
            "domain_key": domain.get("domain_key") if domain else "",
            "quality_status": _first_string(cls, ("quality_status", "status"), "draft"),
            # Historical snapshots used the singular ``source_table`` key;
            # keep it as a source ref so source recovery remains possible
            # during the structured-facts migration.
            "source_refs": (
                cls.get("source_refs")
                or cls.get("source_tables")
                or ([{"table_name": cls.get("source_table")}] if cls.get("source_table") else [])
            ),
            "platform_identity_uid": platform_identity_uid,
            "identity_rule": identity_rule,
            "evidence_refs": cls.get("evidence_refs") or cls.get("evidence") or [],
            "raw": cls,
        }
        entities.append(entity)
        for alias in {
            entity_key,
            name_en,
            name_zh,
            _first_string(cls, ("class_name",), ""),
            _first_string(cls, ("class_alias",), ""),
            _first_string(cls, ("nickname",), ""),
            _first_string(cls, ("id",), ""),
        }:
            if alias:
                entity_key_by_name[alias] = entity_key

        seen_attr_keys: set[str] = set()
        for attr_index, attr in enumerate(_list(cls.get("attributes") or cls.get("properties"))):
            attr_name_en_raw = _first_string(attr, ("name_en", "name", "field_name", "id"), f"attr{attr_index + 1}")
            attr_name_zh_raw = _first_string(attr, ("name_zh", "alias", "label", "nickname"), attr_name_en_raw)
            attr_name_zh, attr_name_en = _split_zh_en(attr_name_zh_raw, attr_name_en_raw)
            attr_key = _stable_key(_first_string(attr, ("attr_key", "id", "name"), attr_name_en), f"attr_{attr_index + 1}")
            if attr_key in seen_attr_keys:
                continue
            seen_attr_keys.add(attr_key)
            attributes.append(
                {
                    "entity_key": entity_key,
                    "attr_key": attr_key,
                    "name_zh": attr_name_zh,
                    "name_en": attr_name_en,
                    "data_type": _first_string(attr, ("data_type", "type"), "string"),
                    "required": bool(attr.get("required") or attr.get("nullable") is False),
                    "description": _first_string(attr, ("description", "desc"), ""),
                    "constraint_spec": attr.get("constraint_spec") or {},
                    "generation_spec": attr.get("generation_spec") or {},
                    "source_field_refs": attr.get("source_field_refs", _attribute_source_field(attr)),
                    "evidence_refs": attr.get("evidence_refs") or attr.get("evidence") or [],
                    "mapping_status": _first_string(attr, ("mapping_status",), "unmapped"),
                    "enabled": bool(
                        attr.get("enabled")
                        if "enabled" in attr
                        else attr.get("enable", True)
                    ),
                    "quality_status": _first_string(attr, ("quality_status", "status"), "draft"),
                    # 2026-11-01：度量口径 / 派生定义 / 敏感标签 / 建议-认证分开透出，
                    # 供导出、发布检查与脱敏消费（缺省给空值，不伪造"已声明"）。
                    "measure_contract": attr.get("measure_contract") or {},
                    "derivation": attr.get("derivation") or {},
                    "sensitivity_label": _first_string(
                        attr, ("sensitivity_label",), ""
                    ) or None,
                    "origin": _first_string(attr, ("origin",), "unknown"),
                    "review_status": _first_string(
                        attr, ("review_status",), "unreviewed"
                    ),
                    "raw": attr,
                }
            )

    actions: List[Dict[str, Any]] = []
    functions: List[Dict[str, Any]] = []

    def append_capabilities(raw_items: Any, *, kind: str, default_entity_key: str = "") -> None:
        target = actions if kind == "action" else functions
        for index, item in enumerate(_list(raw_items)):
            entity_name = default_entity_key or _first_string(
                item,
                ("entity_key", "class_name", "object_type", "object", "target_entity", "target"),
                "",
            )
            entity_key = entity_key_by_name.get(entity_name, entity_name)
            if not entity_key:
                continue
            target.append(
                _normalize_action(item, entity_key=entity_key, sort_order=index)
                if kind == "action"
                else _normalize_function(item, entity_key=entity_key, sort_order=index)
            )

    append_capabilities(snapshot.get("actions"), kind="action")
    append_capabilities(snapshot.get("functions"), kind="function")
    for cls in _list(snapshot.get("classes") or snapshot.get("classDefs")):
        entity_name = _first_string(cls, ("entity_key", "class_name", "name", "id"), "")
        entity_key = entity_key_by_name.get(entity_name, entity_name)
        append_capabilities(cls.get("actions"), kind="action", default_entity_key=entity_key)
        append_capabilities(cls.get("functions"), kind="function", default_entity_key=entity_key)

    relationships: List[Dict[str, Any]] = []
    seen_relationship_keys: set[str] = set()
    for index, rel in enumerate(_list(snapshot.get("relationships") or snapshot.get("relations") or snapshot.get("relationshipDefs"))):
        source_name = _first_string(rel, ("source_entity", "source_entity_key", "from_class", "source", "from"), "")
        target_name = _first_string(rel, ("target_entity", "target_entity_key", "to_class", "target", "to"), "")
        source_key = entity_key_by_name.get(source_name, source_name)
        target_key = entity_key_by_name.get(target_name, target_name)
        if not source_key or not target_key:
            continue
        predicate_en = _first_string(rel, ("predicate_en", "edge_name", "relation_name", "name"), "")
        predicate_zh = _first_string(rel, ("predicate_zh", "edge_alias", "relation_alias", "nickname", "alias", "label"), predicate_en)
        raw_relationship_key = _first_string(rel, ("relationship_key", "id", "edge_name", "relation_name", "name"), predicate_en)
        relationship_key = unique_relationship_key(
            raw_relationship_key,
            source_entity=source_key,
            target_entity=target_key,
            predicate=predicate_en,
            existing_relationship_keys=seen_relationship_keys,
        )
        seen_relationship_keys.add(relationship_key)
        payload = {
            "relationship_key": relationship_key,
            "source_entity_key": source_key,
            "target_entity_key": target_key,
            "predicate_zh": predicate_zh,
            "predicate_en": predicate_en,
            "description": _first_string(rel, ("description", "desc"), ""),
            "cardinality": _first_string(rel, ("cardinality",), ""),
            "direction": _first_string(rel, ("direction",), "forward"),
            "relationship_definition": rel.get('relationship_definition') or {},
            "relationship_mapping": rel.get('relationship_mapping') or {},
            "relationship_rule": rel.get("relationship_rule") or rel.get("rule") or {},
            "evidence_refs": rel.get("evidence_refs") or rel.get("evidence") or [],
            "source_field_refs": rel.get("source_field_refs") or rel.get("source_fields") or [],
            "quality_status": _first_string(rel, ("quality_status", "status"), "draft"),
            "materialization_mode": _first_string(rel, ("materialization_mode",), "source_backed"),
            "materialization_status": _first_string(rel, ("materialization_status",), "pending"),
            "semantic_strength": _first_string(rel, ("semantic_strength",), "medium"),
            "decision_reason": rel.get("decision_reason"),
            "source_scope_hash": rel.get("source_scope_hash"),
            "schema_fingerprint": rel.get("schema_fingerprint"),
            "raw": rel,
        }
        if payload['relationship_mapping']:
            from services.object_relationship_binding import normalize_relationship_mapping
            payload['relationship_mapping'] = normalize_relationship_mapping(payload['relationship_mapping'])
        if payload['relationship_definition']:
            from services.ontology_relationship_lifecycle import normalize_relationship_lifecycle
            normalized = normalize_relationship_lifecycle(payload)
            payload.update(normalized)
            payload['evidence_refs'] = [r for r in payload.get('evidence_refs') or [] if not isinstance(r, dict) or r.get('evidence_type') != 'relationship_source_validation']
        relationships.append(payload)

    return {
        "domains": domains,
        "entities": entities,
        "attributes": attributes,
        "relationships": relationships,
        "actions": actions,
        "functions": functions,
    }


@dataclass
class OntologySnapshotService:
    """JSON snapshot facade for repository-backed ontology facts."""

    repository: Any

    async def import_snapshot(
        self,
        *,
        project_id: int,
        ontology_id: int,
        snapshot: Dict[str, Any],
        validate_predicates: bool = True,
        restore_frozen_facts: bool = False,
    ) -> Dict[str, int]:
        normalized = normalize_ontology_snapshot(snapshot)
        return await self.repository.import_normalized_snapshot(
            project_id=project_id,
            ontology_id=ontology_id,
            normalized=normalized,
            validate_predicates=validate_predicates,
            **({"restore_frozen_facts": True} if restore_frozen_facts else {}),
        )

    async def export_snapshot(
        self,
        *,
        project_id: int,
        ontology_id: int,
        prepare_legacy: bool = True,
        validate_relationships: bool = True,
        include_modeling_report: bool = True,
    ) -> Dict[str, Any]:
        return await self.repository.export_snapshot(
            project_id=project_id,
            ontology_id=ontology_id,
            prepare_legacy=prepare_legacy,
            validate_relationships=validate_relationships,
            include_modeling_report=include_modeling_report,
        )
