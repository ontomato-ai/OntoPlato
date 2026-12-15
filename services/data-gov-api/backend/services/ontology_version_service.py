"""Immutable ontology version snapshots.

The editable ontology lives in structured ontology tables. Version rows are
snapshots of that current fact source and are used for history, diff and
rollback.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict, Iterable, Optional
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models import (
    OntologyMappingBundle,
    OntologyMappingRuleVersion,
    OntologyMappingRuleNode,
    OntologyMappingRuleEdge,
    OntologyModel,
    OntologyReleaseCandidate,
    OntologyVersion,
)
from app.time_utils import utc_datetime_iso, utc_now, utc_now_iso
from services.ontology_repository import OntologyRepository
from services.ontology_snapshot_service import OntologySnapshotService


def _as_list(value: Any) -> list[dict]:
    return [item for item in (value or []) if isinstance(item, dict)]


# 版本号规则的**唯一事实源**。此前只存在于前端 `frontend/src/utils/ontologyVersion.js`，
# 后端（含 Harness 工具）因此无法自己创建待提交版本——必须先有人在页面上把候选建好。
# 规则与前端逐条对齐：只认 `v?<major>.<minor>...` 形态（小写 v），取最大 major.minor 后
# minor+1；没有任何可用版本时从 v1.0 起。
_VERSION_SHAPE_RE = re.compile(r"^v?\d+(\.\d+)*$")


def suggest_next_ontology_version(values: Any) -> str:
    """从「已有版本 + 待提交候选 + 当前模型版本」推出下一个版本名。

    ``values`` 可以是单个值或可迭代集合；非法形态（空、中文版本名、draft 等）直接忽略。
    """

    raw: Iterable[Any]
    if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
        raw = [values]
    else:
        raw = values
    normalized = [
        str(value).strip()
        for value in raw
        if value is not None and _VERSION_SHAPE_RE.match(str(value).strip())
    ]
    if not normalized:
        return "v1.0"
    major = minor = 0
    for value in normalized:
        parts = value[1:].split(".") if value[:1] in {"v", "V"} else value.split(".")
        current_major = int(parts[0]) if parts and parts[0].isdigit() else 0
        current_minor = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        if current_major > major or (current_major == major and current_minor > minor):
            major, minor = current_major, current_minor
    return f"v{major}.{minor + 1}"


def _snapshot_type(record: OntologyVersion) -> str:
    details = record.change_details if isinstance(record.change_details, dict) else {}
    snapshot_type = str(details.get("snapshot_type") or "").strip()
    if snapshot_type:
        return snapshot_type
    # Older rows may have been backfilled with release_kind without the
    # original change-details discriminator. Keep those rows in the correct
    # history section instead of treating every missing detail as published.
    release_kind = str(getattr(record, "release_kind", "") or "").strip().lower()
    if release_kind == "checkpoint":
        return "checkpoint"
    return "published_release"


_STALE_REASON_TEXT = {
    "ontology_structure": "本体结构在发布后有改动（属性/关系/身份规则）",
    "source_schema": "来源表结构有变化",
    "source_data": "来源数据有变化",
    "target_context": "同步目标能力有变化",
    "data_preview": "映射预览结果有变化",
    "llm_runtime": "大模型运行时配置有变化",
    "prompt": "受治理的提示词资产有变化",
}
_DIMENSION_TEXT = {
    "ontology_structure": "本体结构",
    "source_schema": "来源表结构",
    "source_data": "来源数据",
    "target_context": "同步目标",
    "data_preview": "映射预览",
    "llm_runtime": "大模型运行时",
    "prompt": "提示词资产",
}


def _stale_message(
    stale_reasons: Any,
    unproven_dimensions: Any,
    status: Any = None,
) -> str:
    """把 freshness 的英文维度码翻成一句中文，供版本列表/治理待办直接展示。

    用户 2026-09-30 拍板：结论不可变、但漂移必须**显式可见**，且"算不出来要说算不出来"。
    """

    reasons = [str(item) for item in (stale_reasons or []) if str(item).strip()]
    unproven = [str(item) for item in (unproven_dimensions or []) if str(item).strip()]
    parts: list[str] = []
    if reasons:
        described = "、".join(_STALE_REASON_TEXT.get(item, item) for item in reasons)
        parts.append(f"校验结论已过时（{described}），建议重新校验后再发布")
    if unproven:
        described = "、".join(_DIMENSION_TEXT.get(item, item) for item in unproven)
        parts.append(f"发布时未记录这些维度的指纹（{described}），本次无法证明仍然新鲜")
    if not parts:
        if str(status or "").strip().lower() == "fresh":
            parts.append("校验结论仍然有效")
        return ""
    return "；".join(parts)

def _status_from_snapshot_type(snapshot_type: str) -> str:
    if snapshot_type == "published_release":
        return "published"
    if snapshot_type == "rollback_checkpoint":
        return "rollback"
    return "checkpoint"


def _release_kind_from_snapshot_type(snapshot_type: str) -> str:
    return "published" if snapshot_type == "published_release" else "checkpoint"


def collect_snapshot_stats(snapshot: Dict[str, Any]) -> Dict[str, int]:
    classes = _as_list((snapshot or {}).get("classes"))
    relationships = _as_list((snapshot or {}).get("relationships"))
    domains = _as_list((snapshot or {}).get("domains"))
    attribute_count = sum(len(_as_list(item.get("attributes"))) for item in classes)
    return {
        "class_count": len(classes),
        "attribute_count": attribute_count,
        "relationship_count": len(relationships),
        "domain_count": len(domains),
    }


def _json_safe(value: Any) -> Any:
    """Normalize snapshot payloads before writing JSON columns."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return str(value)


def _keyed(items: list[dict], keys: tuple[str, ...]) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for item in items:
        for key in keys:
            value = str(item.get(key) or "").strip()
            if value:
                result[value] = item
                break
    return result


def _diff_items(current_items: dict[str, dict], compare_items: dict[str, dict]) -> dict[str, list]:
    added = [current_items[key] for key in sorted(set(current_items) - set(compare_items))]
    removed = [compare_items[key] for key in sorted(set(compare_items) - set(current_items))]
    modified = [
        {
            "name": key,
            "before": compare_items[key],
            "after": current_items[key],
        }
        for key in sorted(set(current_items) & set(compare_items))
        if current_items[key] != compare_items[key]
    ]
    return {"added": added, "removed": removed, "modified": modified}


def _without_keys(item: dict[str, Any], excluded: set[str]) -> dict[str, Any]:
    """Compare semantic fields; legacy imports store an absent description as either null or empty."""
    fields = {key: value for key, value in item.items() if key not in excluded}
    if not fields.get("description"):
        fields.pop("description", None)
    return fields


def _attribute_key(entity: dict[str, Any], attribute: dict[str, Any]) -> str:
    entity_key = str(
        entity.get("entity_key")
        or entity.get("class_name")
        or entity.get("name_en")
        or entity.get("name")
        or entity.get("id")
        or "object"
    ).strip()
    attribute_key = str(
        attribute.get("attr_key")
        or attribute.get("attribute_key")
        or attribute.get("name_en")
        or attribute.get("name")
        or attribute.get("id")
        or "attribute"
    ).strip()
    return f"{entity_key}:{attribute_key}"


def _snapshot_attributes(snapshot: Dict[str, Any]) -> dict[str, dict]:
    attributes: dict[str, dict] = {}
    for entity in _as_list(snapshot.get("classes")):
        for attribute in _as_list(entity.get("attributes") or entity.get("properties")):
            key = _attribute_key(entity, attribute)
            attributes[key] = {
                **dict(attribute),
                "entity_key": entity.get("entity_key") or entity.get("class_name") or entity.get("name"),
                "entity_name": entity.get("name_zh") or entity.get("class_alias") or entity.get("name"),
            }
    return attributes


def _logical_attribute_type(value: Any) -> str:
    kind = str(value or "").strip().lower()
    return "string" if kind == "varchar" else kind


def _attribute_constraint_projection(item: dict[str, Any]) -> dict[str, Any]:
    from services.ontology_contracts import ATTRIBUTE_CONTRACT_VERSION

    constraints = dict(item.get("constraint_spec") or {})
    generation = dict(item.get("generation_spec") or {})
    for spec in (constraints, generation):
        if spec.get("schema_version") == ATTRIBUTE_CONTRACT_VERSION:
            spec.pop("schema_version")
    if "null_policy" not in constraints and item.get("required") is not None:
        constraints["null_policy"] = {"allowed": not bool(item["required"])}
    return {
        "entity_key": item.get("entity_key"),
        "attribute_key": item.get("attr_key") or item.get("attribute_key") or item.get("name_en") or item.get("name"),
        "data_type": _logical_attribute_type(item.get("data_type") or item.get("type")),
        "required": item.get("required"),
        "constraint_spec": constraints,
        "generation_spec": generation,
    }


def _attribute_structure_projection(item: dict[str, Any]) -> dict[str, Any]:
    """Compare attribute meaning separately from constraints and persistence metadata."""

    excluded = {
        "constraint_spec",
        "generation_spec",
        # Type and nullability are part of the executable attribute contract;
        # keep them in the dedicated constraint diff instead of double-counting
        # the same change as a semantic-definition change.
        "data_type",
        "type",
        "required",
        "id",
        "entity_id",
        "ontology_id",
        "created_at",
        "updated_at",
    }
    return _without_keys(item, excluded)


def _mapping_manifest(snapshot: Dict[str, Any] | None) -> dict[str, Any]:
    source = snapshot if isinstance(snapshot, dict) else {}
    manifest = source.get("mapping_manifest")
    if not isinstance(manifest, dict):
        manifest = source.get("release_manifest") if isinstance(source.get("release_manifest"), dict) else {}
    nested_snapshot = manifest.get("mapping_snapshot")
    if not isinstance(nested_snapshot, dict):
        nested_snapshot = source.get("mapping_snapshot") if isinstance(source.get("mapping_snapshot"), dict) else {}
    rules = manifest.get("rules")
    if rules is None:
        rules = manifest.get("mapping_rule_versions")
    if rules is None:
        rules = nested_snapshot.get("rules")
    if rules is None:
        rules = source.get("mapping_rule_versions") or []
    sources = manifest.get("sources")
    if sources is None:
        sources = manifest.get("source_schema_refs")
    if sources is None:
        sources = nested_snapshot.get("source_schema_refs")
    if sources is None:
        sources = source.get("source_schema_refs") or []
    definitions = manifest.get("definitions")
    if definitions is None:
        definitions = manifest.get("mapping_definitions")
    if definitions is None:
        definitions = nested_snapshot.get("mapping_definitions")
    if definitions is None:
        definitions = source.get("mapping_definitions") or []
    return {
        "rules": [dict(item) for item in rules if isinstance(item, dict)],
        "sources": [dict(item) for item in sources if isinstance(item, dict)],
        "definitions": [dict(item) for item in definitions if isinstance(item, dict)],
    }


def _mapping_rule_key(item: dict[str, Any]) -> str:
    return str(
        item.get("mapping_definition_id")
        or item.get("id")
        or item.get("rule_version_id")
        or item.get("version_id")
        or ""
    ).strip()


def _mapping_rule_projection(item: dict[str, Any]) -> dict[str, Any]:
    # Validation and samples can change independently of the immutable rule version.
    from app.services.ontology_mapping.publishing import _mapping_rule_ir_hash

    version = item.get("restored_from_rule_version_id") or item.get("rule_version_id") or item.get("version_id") or item.get("id")
    return {key: value for key, value in {
        "mapping_definition_id": item.get("mapping_definition_id"), "version_id": version,
        "ir_hash": item.get("ir_hash") or _mapping_rule_ir_hash(item), "source_hash": item.get("source_hash"),
    }.items() if value is not None}


def _source_schema_projection(item: dict[str, Any]) -> dict[str, Any]:
    # Row counts, sampling results and watermarks are data, not changes to the source schema.
    keys = ("datasource_id", "table_name", "table_ref", "schema_fingerprint", "resource_binding_id",
            "schema_name", "schema_snapshot_id", "row_scope_fingerprint")
    return {key: item[key] for key in keys if item.get(key) is not None}


def _source_schema_key(item: dict[str, Any]) -> str:
    datasource_id = item.get("datasource_id")
    table_name = item.get("table_name") or item.get("table_ref")
    if datasource_id is not None or table_name:
        return f"{datasource_id}:{table_name or ''}"
    return str(item.get("scan_id") or item.get("source_key") or "schema").strip()


def _mapping_definition_key(item: dict[str, Any]) -> str:
    return str(
        item.get("mapping_definition_id")
        or item.get("id")
        or item.get("mapping_key")
        or item.get("key")
        or ""
    ).strip()


def _mapping_definition_projection(item: dict[str, Any]) -> dict[str, Any]:
    """Compare source/target mapping intent separately from executable rule metadata."""

    excluded = {
        "audit",
        "rule_canvas_status",
        "rule_ir_status",
        "rule_version_id",
        "rule_version_no",
        "rule_mapping_type",
        "rule_summary",
        "has_executable_rule",
    }
    definition = {key: value for key, value in item.items() if key not in excluded}
    target = definition.get("target")
    if isinstance(target, dict) and target.get("target_type_final"):
        definition["target"] = {**target, "target_type_final": _logical_attribute_type(target["target_type_final"])}
    return definition


def _snapshot_text(item: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def _domain_key(item: dict[str, Any]) -> str:
    return _snapshot_text(
        item,
        ("domain_key", "key", "name_en", "id", "name_zh", "name"),
    )


def _domain_projection(item: dict[str, Any], *, domain_key: str) -> dict[str, Any]:
    """Project domains to their user-visible definition, not storage metadata."""

    return {
        "domain_key": domain_key,
        "parent_domain_key": _snapshot_text(item, ("parent_domain_key", "parentDomainKey")),
        "name_zh": _snapshot_text(item, ("name_zh", "name", "display_name", "alias")),
        "name_en": _snapshot_text(item, ("name_en",)),
        "description": _snapshot_text(item, ("description", "desc")),
        "color": _snapshot_text(item, ("color",)),
    }


def _snapshot_domains(snapshot: Dict[str, Any]) -> dict[str, dict[str, Any]]:
    domains: dict[str, dict[str, Any]] = {}
    for item in _as_list(snapshot.get("domains")):
        domain_key = _domain_key(item)
        if domain_key:
            domains[domain_key] = _domain_projection(item, domain_key=domain_key)
    return domains


def build_release_manifest(candidate: Any, *, snapshot: Any) -> dict[str, Any]:
    """Build the immutable manifest stored on a published ontology version."""

    publication_plan = candidate.publication_plan if isinstance(getattr(candidate, "publication_plan", None), dict) else {}
    mapping_bundle = publication_plan.get("mapping_bundle") if isinstance(publication_plan.get("mapping_bundle"), dict) else {}
    mapping_snapshot = publication_plan.get("mapping_snapshot")
    if not isinstance(mapping_snapshot, dict):
        mapping_snapshot = mapping_bundle.get("mapping_snapshot")
    mapping_snapshot = _json_safe(mapping_snapshot) if isinstance(mapping_snapshot, dict) else {}
    mapping_rules = publication_plan.get("mapping_rule_versions")
    if not isinstance(mapping_rules, list):
        mapping_rules = [{"id": item} for item in (getattr(candidate, "mapping_rule_version_ids", None) or [])]
    # Keep the rule payload alongside the compact version binding.  The
    # database row is an implementation detail and may be cleaned up by
    # mapping reconciliation; a published version must remain replayable from
    # its own immutable manifest.
    snapshot_rules = {
        str(item.get("rule_version_id") or item.get("version_id") or item.get("id") or "").strip(): item
        for item in (mapping_snapshot.get("rules") or [])
        if isinstance(item, dict)
        and str(item.get("rule_version_id") or item.get("version_id") or item.get("id") or "").strip()
    }
    normalized_mapping_rules = []
    for raw_item in mapping_rules:
        if not isinstance(raw_item, dict):
            continue
        item = dict(raw_item)
        rule_key = str(item.get("rule_version_id") or item.get("version_id") or item.get("id") or "").strip()
        snapshot_item = snapshot_rules.get(rule_key)
        if snapshot_item:
            for key in (
                "mapping_definition_id",
                "restored_from_rule_version_id",
                "mapping_type",
                "status",
                "mapping_ir",
                "validation_summary",
                "source_hash",
            ):
                if key not in item and key in snapshot_item:
                    item[key] = snapshot_item[key]
        normalized_mapping_rules.append(item)
    mapping_definitions = publication_plan.get("mapping_definitions")
    if not isinstance(mapping_definitions, list):
        mapping_definitions = mapping_snapshot.get("mapping_definitions")
    if not isinstance(mapping_definitions, list):
        mapping_definitions = []
    inactive_mapping_definitions = publication_plan.get("inactive_mapping_definitions")
    if not isinstance(inactive_mapping_definitions, list):
        inactive_mapping_definitions = []
    model_snapshot = candidate.model_snapshot if isinstance(getattr(candidate, "model_snapshot", None), dict) else {}
    quality_policy = candidate.quality_policy if isinstance(getattr(candidate, "quality_policy", None), dict) else {}
    target_eligibility = publication_plan.get("target_eligibility")
    if not isinstance(target_eligibility, dict):
        target_eligibility = getattr(candidate, "target_eligibility", None)
    target_eligibility = dict(target_eligibility) if isinstance(target_eligibility, dict) else {}
    return {
        "candidate_id": getattr(candidate, "id", None),
        "release_candidate_id": getattr(candidate, "id", None),
        "semantic_revision": {
            "id": getattr(candidate, "semantic_revision_id", None),
            "hash": model_snapshot.get("semantic_revision_hash"),
        },
        "mapping_bundle": {
            "id": getattr(candidate, "mapping_bundle_id", None),
            "hash": mapping_bundle.get("hash"),
        },
        "mapping_rule_versions": [_json_safe(item) for item in normalized_mapping_rules],
        "mapping_definitions": [dict(item) for item in mapping_definitions if isinstance(item, dict)],
        "inactive_mapping_definitions": [dict(item) for item in inactive_mapping_definitions if isinstance(item, dict)],
        "mapping_snapshot": mapping_snapshot,
        "source_schema_refs": list(
            getattr(candidate, "source_schema_refs", None)
            or publication_plan.get("source_schema_refs")
            or publication_plan.get("source_scans")
            or []
        ),
        "target_eligibility": target_eligibility,
        "validation": {
            "snapshot_id": getattr(snapshot, "id", None),
            "snapshot_hash": getattr(snapshot, "snapshot_hash", None),
            "policy_version": getattr(snapshot, "policy_version", None),
            "source_context_hash": getattr(snapshot, "source_context_hash", None),
            "target_context_hash": getattr(snapshot, "target_context_hash", None),
            "llm_runtime_fingerprint": getattr(snapshot, "llm_runtime_fingerprint", None),
            "preview_fingerprint": quality_policy.get("preview_fingerprint"),
            "prompt_fingerprint": quality_policy.get("prompt_fingerprint"),
            # 用户 2026-09-30（第 2 步）：把校验时记录的本体结构指纹抄进 manifest，
            # 它才是 freshness 第 7 维比对的 bound（不抄进来 ⇒ bound 永远为空 ⇒ 只能显示 unproven）。
            "ontology_fingerprint": quality_policy.get("ontology_fingerprint"),
            "preview_snapshot_id": getattr(snapshot, "preview_snapshot_id", None),
            "input_fingerprint": getattr(snapshot, "input_fingerprint", None),
        },
        "waiver": {
            "decision_id": getattr(candidate, "waiver_decision_id", None),
            "accepted_finding_hashes": list(getattr(candidate, "accepted_finding_hashes", None) or []),
        },
        "release_content_hash": getattr(candidate, "release_content_hash", None),
        "release_quality_status": getattr(candidate, "release_quality_status", None),
    }


def build_version_diff(current_snapshot: Dict[str, Any], compare_snapshot: Dict[str, Any]) -> Dict[str, Any]:
    class_excluded = {"attributes", "properties", "id", "ontology_id", "domain_id", "created_at", "updated_at"}
    current_classes = {
        key: _without_keys(item, class_excluded)
        for key, item in _keyed(_as_list(current_snapshot.get("classes")), ("entity_key", "class_name", "name", "id")).items()
    }
    compare_classes = {
        key: _without_keys(item, class_excluded)
        for key, item in _keyed(_as_list(compare_snapshot.get("classes")), ("entity_key", "class_name", "name", "id")).items()
    }
    current_domains = _snapshot_domains(current_snapshot)
    compare_domains = _snapshot_domains(compare_snapshot)
    relation_excluded = {"id", "ontology_id", "source_entity_id", "target_entity_id", "created_at", "updated_at"}
    current_rels = {
        key: _without_keys(item, relation_excluded)
        for key, item in _keyed(_as_list(current_snapshot.get("relationships")), ("relationship_key", "edge_name", "name", "id")).items()
    }
    compare_rels = {
        key: _without_keys(item, relation_excluded)
        for key, item in _keyed(_as_list(compare_snapshot.get("relationships")), ("relationship_key", "edge_name", "name", "id")).items()
    }

    class_changes = _diff_items(current_classes, compare_classes)
    domain_changes = _diff_items(current_domains, compare_domains)
    relationship_changes = _diff_items(current_rels, compare_rels)
    current_manifest = _mapping_manifest(current_snapshot)
    compare_manifest = _mapping_manifest(compare_snapshot)
    current_rules = {
        _mapping_rule_key(item): _mapping_rule_projection(item)
        for item in current_manifest["rules"]
        if _mapping_rule_key(item)
    }
    compare_rules = {
        _mapping_rule_key(item): _mapping_rule_projection(item)
        for item in compare_manifest["rules"]
        if _mapping_rule_key(item)
    }
    current_definitions = {
        _mapping_definition_key(item): _mapping_definition_projection(item)
        for item in current_manifest["definitions"]
        if _mapping_definition_key(item)
    }
    compare_definitions = {
        _mapping_definition_key(item): _mapping_definition_projection(item)
        for item in compare_manifest["definitions"]
        if _mapping_definition_key(item)
    }
    current_sources = {
        _source_schema_key(item): _source_schema_projection(item)
        for item in current_manifest["sources"]
        if _source_schema_key(item)
    }
    compare_sources = {
        _source_schema_key(item): _source_schema_projection(item)
        for item in compare_manifest["sources"]
        if _source_schema_key(item)
    }
    mapping_changes = _diff_items(current_rules, compare_rules)
    mapping_definition_changes = _diff_items(current_definitions, compare_definitions)
    source_changes = _diff_items(current_sources, compare_sources)
    current_attribute_facts = _snapshot_attributes(current_snapshot)
    compare_attribute_facts = _snapshot_attributes(compare_snapshot)
    current_attributes = {
        key: _attribute_structure_projection(item)
        for key, item in current_attribute_facts.items()
    }
    compare_attributes = {
        key: _attribute_structure_projection(item)
        for key, item in compare_attribute_facts.items()
    }
    attribute_changes = _diff_items(current_attributes, compare_attributes)
    current_constraints = {
        key: _attribute_constraint_projection(item)
        for key, item in current_attribute_facts.items()
    }
    compare_constraints = {
        key: _attribute_constraint_projection(item)
        for key, item in compare_attribute_facts.items()
    }
    attribute_constraint_changes = _diff_items(current_constraints, compare_constraints)
    current_quality = current_snapshot.get("release_quality") or current_snapshot.get("release_quality_status")
    compare_quality = compare_snapshot.get("release_quality") or compare_snapshot.get("release_quality_status")
    quality_changes = {
        "added": [],
        "removed": [],
        "modified": [],
    }
    if current_quality != compare_quality and (current_quality is not None or compare_quality is not None):
        quality_changes["modified"].append({"name": "release_quality", "before": compare_quality, "after": current_quality})
    summary = {
            "class_delta": len(class_changes["added"]) - len(class_changes["removed"]),
            "relationship_delta": len(relationship_changes["added"]) - len(relationship_changes["removed"]),
            "modified_class_count": len(class_changes["modified"]),
            "modified_relationship_count": len(relationship_changes["modified"]),
    }
    if current_attributes or compare_attributes:
        summary.update({
            "attribute_delta": len(attribute_changes["added"]) - len(attribute_changes["removed"]),
            "modified_attribute_count": len(attribute_changes["modified"]),
            "modified_attribute_constraint_count": len(attribute_constraint_changes["modified"]),
        })
    if current_domains or compare_domains:
        summary.update({
            "domain_delta": len(domain_changes["added"]) - len(domain_changes["removed"]),
            "modified_domain_count": len(domain_changes["modified"]),
        })
    if current_manifest["definitions"] or compare_manifest["definitions"]:
        summary.update({
            "mapping_definition_delta": len(mapping_definition_changes["added"]) - len(mapping_definition_changes["removed"]),
            "modified_mapping_definition_count": len(mapping_definition_changes["modified"]),
        })
    if current_manifest["rules"] or compare_manifest["rules"]:
        summary["modified_mapping_rule_count"] = len(mapping_changes["modified"])
    if current_manifest["sources"] or compare_manifest["sources"]:
        summary["modified_source_schema_count"] = len(source_changes["modified"])
    if current_quality is not None or compare_quality is not None:
        summary["modified_release_quality_count"] = len(quality_changes["modified"])
    return {
        "summary": summary,
        "changes": {
            "domains": domain_changes,
            "classes": class_changes,
            "attributes": attribute_changes,
            "attribute_constraints": attribute_constraint_changes,
            "relationships": relationship_changes,
            "mapping_definitions": mapping_definition_changes,
            "mapping_rules": mapping_changes,
            "source_schema": source_changes,
            "release_quality": quality_changes,
        },
    }


# 版本历史列表只展示元数据与发布结论，不需要每个版本的完整映射快照。
# 现场实测 24 个已发布版本时 `release_manifest` 单次响应 ~72MB、耗时 20s+，
# 远端网络下会直接顶到前端超时。列表序列化把大体积数组折叠成计数，保留
# UI 需要的语义版本/映射包/回退来源等轻量字段；查看单个版本时仍走
# `getVersionSnapshot`（那里保留完整 manifest）。
_VERSION_MANIFEST_LIST_COUNT_KEYS = {
    "mapping_definitions": "mapping_definition_count",
    "inactive_mapping_definitions": "inactive_mapping_definition_count",
    "mapping_rule_versions": "mapping_rule_count",
    "definitions": "definition_count",
    "rules": "rule_count",
}


def compact_release_manifest(value: Any) -> Any:
    """Collapse bulky mapping arrays inside a release manifest into counts."""

    if isinstance(value, dict):
        compact: dict[str, Any] = {}
        for key, item in value.items():
            count_key = _VERSION_MANIFEST_LIST_COUNT_KEYS.get(key)
            if count_key is not None:
                if isinstance(item, list):
                    compact[count_key] = len(item)
                continue
            compact[key] = compact_release_manifest(item)
        return compact
    return value


def serialize_version_record(
    record: OntologyVersion,
    *,
    current_version_id: Optional[int] = None,
    freshness: Optional[Dict[str, Any]] = None,
    include_release_manifest: bool = True,
) -> dict:
    snapshot_type = _snapshot_type(record)
    stats = collect_snapshot_stats(record.model_snapshot or {})
    published_at = utc_datetime_iso(record.published_at)
    release_manifest = getattr(record, "release_manifest", None)
    release_manifest = release_manifest if isinstance(release_manifest, dict) else {}
    release_quality_status = str(
        getattr(record, "release_quality_status", None) or "legacy_unverified"
    ).strip().lower()
    projected_freshness = dict(freshness or {})
    if not projected_freshness:
        projected_freshness = {
            "status": "unverified" if release_quality_status == "legacy_unverified" else "not_evaluated",
            "release_quality_status": release_quality_status,
            "release_content_hash": str(
                getattr(record, "content_hash", None)
                or release_manifest.get("release_content_hash")
                or ""
            ),
            "stale_reasons": [],
            "target_eligibility": "blocked"
            if release_quality_status != "passed"
            else "not_evaluated",
        }
    projected_freshness["release_quality_status"] = release_quality_status
    projected_eligibility = str(
        projected_freshness.get("target_eligibility") or "not_evaluated"
    ).strip().lower()
    target_eligibility = release_manifest.get("target_eligibility")
    target_eligibility = dict(target_eligibility) if isinstance(target_eligibility, dict) else {}
    if not target_eligibility:
        target_eligibility = {"*": projected_eligibility}
    release_aggregate = aggregate_target_eligibility(target_eligibility)
    current_eligibility = (
        projected_eligibility
        if projected_eligibility in {"stale", "blocked", "unverified", "not_evaluated"}
        else release_aggregate
    )
    nested_snapshot = release_manifest.get("mapping_snapshot")
    nested_snapshot = nested_snapshot if isinstance(nested_snapshot, dict) else {}
    rollback_manifest = release_manifest.get("rollback_source_manifest")
    rollback_manifest = rollback_manifest if isinstance(rollback_manifest, dict) else {}
    rollback_nested_snapshot = rollback_manifest.get("mapping_snapshot")
    rollback_nested_snapshot = (
        rollback_nested_snapshot if isinstance(rollback_nested_snapshot, dict) else {}
    )
    mapping_bundle = release_manifest.get("mapping_bundle")
    mapping_bundle = mapping_bundle if isinstance(mapping_bundle, dict) else {}

    def _first_list_count(*candidates: Any) -> int:
        for candidate in candidates:
            if isinstance(candidate, list):
                return len(candidate)
        return 0

    mapping_definition_count = _first_list_count(
        release_manifest.get("mapping_definitions"),
        mapping_bundle.get("definitions"),
        nested_snapshot.get("mapping_definitions"),
        rollback_manifest.get("mapping_definitions"),
        rollback_nested_snapshot.get("mapping_definitions"),
    )
    mapping_rule_count = _first_list_count(
        release_manifest.get("mapping_rule_versions"),
        release_manifest.get("mapping_rules"),
        nested_snapshot.get("rules"),
        nested_snapshot.get("mapping_rule_versions"),
        rollback_manifest.get("mapping_rule_versions"),
        rollback_nested_snapshot.get("rules"),
    )
    serialized_manifest = (
        release_manifest
        if include_release_manifest
        else compact_release_manifest(release_manifest)
    )
    return {
        "version_id": record.id,
        "ontology_id": record.ontology_id,
        "version": record.version,
        "snapshot_type": snapshot_type,
        "release_kind": str(
            getattr(record, "release_kind", None)
            or _release_kind_from_snapshot_type(snapshot_type)
        ).strip().lower(),
        "status": _status_from_snapshot_type(snapshot_type),
        "comment": record.change_summary or "",
        "change_summary": record.change_summary or "",
        "change_details": record.change_details or {},
        "published_by": record.published_by,
        "semantic_revision_id": getattr(record, "semantic_revision_id", None),
        "mapping_bundle_id": getattr(record, "mapping_bundle_id", None),
        "release_manifest": serialized_manifest,
        "release_content_hash": str(
            getattr(record, "content_hash", None)
            or release_manifest.get("release_content_hash")
            or ""
        ),
        "release_validation_snapshot_id": getattr(record, "release_validation_snapshot_id", None),
        "release_quality_status": release_quality_status,
        "waiver_decision_id": getattr(record, "waiver_decision_id", None),
        "known_defect_count": getattr(record, "known_defect_count", 0) or 0,
        "validation": (
            release_manifest.get("validation")
            if isinstance(release_manifest, dict)
            else {}
        ) or {},
        "freshness": projected_freshness,
        "stale_reasons": list(projected_freshness.get("stale_reasons") or []),
        # 用户 2026-09-30（第 3 步）：给 UI/待办一句**可读原因**，不要把 stale_reasons 的英文码丢给用户。
        "stale_message": _stale_message(
            projected_freshness.get("stale_reasons"),
            projected_freshness.get("unproven_dimensions"),
            projected_freshness.get("status"),
        ),
        "current_target_eligibility": current_eligibility,
        "target_eligibility": target_eligibility,
        "author": "系统",
        "created_at": published_at,
        "updated_at": published_at,
        "published_at": published_at,
        "current": bool(current_version_id and record.id == current_version_id),
        "object_count": stats.get("class_count", 0),
        "mapping_definition_count": mapping_definition_count,
        "mapping_rule_count": mapping_rule_count,
        **stats,
    }


def aggregate_target_eligibility(target_eligibility: dict[str, Any] | None) -> str:
    """Collapse per-target states without hiding a blocked target."""

    states = {
        str(value or "").strip().lower()
        for value in (target_eligibility or {}).values()
        if str(value or "").strip()
    }
    if not states:
        return "not_evaluated"
    if "blocked" in states:
        return "blocked"
    if "stale" in states:
        return "stale"
    if "unverified" in states:
        return "unverified"
    if "not_evaluated" in states:
        return "not_evaluated"
    return "ready" if states.issubset({"ready"}) else "blocked"


class OntologyVersionService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repository = OntologyRepository(db)
        self.snapshot_service = OntologySnapshotService(self.repository)

    async def suggest_next_version(self, *, project_id: int, ontology_id: int) -> str:
        """收集该本体下所有可用版本号并给出下一个（与前端旧规则同口径）。

        来源三处：已固化版本 + 待提交候选 + 当前模型版本——缺任何一处都会算出已被占用的
        版本号（这正是把规则放到后端要避免的漂移）。
        """

        versions = list((await self.db.execute(
            select(OntologyVersion.version).where(OntologyVersion.ontology_id == ontology_id)
        )).scalars().all())
        candidate_versions = list((await self.db.execute(
            select(OntologyReleaseCandidate.version).where(
                OntologyReleaseCandidate.project_id == project_id,
                OntologyReleaseCandidate.ontology_id == ontology_id,
            )
        )).scalars().all())
        ontology = await self.repository.get_model(
            project_id=project_id, ontology_id=ontology_id
        )
        return suggest_next_ontology_version(
            [*versions, *candidate_versions, getattr(ontology, "version", None)]
        )

    async def ensure_version_available(self, *, ontology_id: int, version: str) -> None:
        existing = await self.db.scalar(
            select(OntologyVersion).where(
                OntologyVersion.ontology_id == ontology_id,
                OntologyVersion.version == version,
            )
        )
        if existing is not None:
            raise BadRequestException(f"版本号 {version} 已存在，请使用新的版本号")

    async def check_identity_baseline(self, *, ontology_id: int, snapshot: dict, lock: bool = False, revision_id: int | None = None, project_id: int | None = None):
        from services.object_identity_stability import identity_contract_changes

        if lock:
            # All official publishers serialize on the ontology, including different candidates.
            await self.db.execute(select(OntologyModel.id).where(OntologyModel.id == ontology_id).with_for_update())
        previous = await self.get_latest_published_release(ontology_id=ontology_id)
        if previous is None:
            return
        blockers = [item for item in identity_contract_changes(previous.model_snapshot, snapshot)
                    if item["blocks_data_sync"]]
        alias_jobs = list((getattr(previous, 'change_details', None) or {}).get('identity_alias_jobs') or [])
        if blockers and revision_id and project_id:
            from services.identity_rekey import approved_binding
            alias_jobs, blockers = await approved_binding(self.db, project_id, ontology_id, previous, revision_id, snapshot)
        if blockers:
            raise ConflictException({"code": "identity_contract_changed", "baseline_version": previous.version,
                                     "message": "身份契约改变，请先处理既有实例和关系的重键迁移。", "issues": blockers})

        return alias_jobs

    async def create_snapshot(
        self,
        *,
        project_id: int,
        ontology: OntologyModel,
        version: str,
        snapshot_type: str,
        summary: Optional[str],
        details: Optional[Dict[str, Any]] = None,
        user_id: Optional[int] = None,
        model_snapshot: Optional[Dict[str, Any]] = None,
    ) -> OntologyVersion:
        await self.ensure_version_available(ontology_id=ontology.id, version=version)
        snapshot = model_snapshot or await self.snapshot_service.export_snapshot(
            project_id=project_id,
            ontology_id=ontology.id,
        )
        alias_jobs = []
        if _release_kind_from_snapshot_type(snapshot_type) == "published":
            alias_jobs = await self.check_identity_baseline(ontology_id=ontology.id, snapshot=snapshot, lock=True)
        change_details = dict(details or {})
        change_details["identity_alias_jobs"] = alias_jobs or []
        if _release_kind_from_snapshot_type(snapshot_type) == "published":
            previous = await self.get_latest_published_release(ontology_id=ontology.id)
            change_details["identity_rebuild_namespace"] = (getattr(previous, "change_details", None) or {}).get("identity_rebuild_namespace")
        change_details["snapshot_type"] = snapshot_type
        change_details.setdefault("created_at", utc_now_iso())
        record = OntologyVersion(
            ontology_id=ontology.id,
            version=version,
            model_snapshot=_json_safe(snapshot),
            change_summary=summary or "",
            change_details=_json_safe(change_details),
            published_by=user_id,
            release_kind=_release_kind_from_snapshot_type(snapshot_type),
        )
        self.db.add(record)
        await self.db.flush()
        return record

    async def list_snapshots(self, *, ontology_id: int) -> list[OntologyVersion]:
        result = await self.db.execute(
            select(OntologyVersion)
            .where(OntologyVersion.ontology_id == ontology_id)
            .order_by(OntologyVersion.published_at.desc(), OntologyVersion.id.desc())
        )
        return list(result.scalars().all())

    async def list_published_releases(self, *, ontology_id: int) -> list[OntologyVersion]:
        result = await self.db.execute(
            select(OntologyVersion)
            .where(
                OntologyVersion.ontology_id == ontology_id,
                OntologyVersion.release_kind == "published",
            )
            .order_by(OntologyVersion.published_at.desc(), OntologyVersion.id.desc())
        )
        return list(result.scalars().all())

    async def get_latest_published_release(self, *, ontology_id: int) -> Optional[OntologyVersion]:
        return await self.db.scalar(
            select(OntologyVersion)
            .where(
                OntologyVersion.ontology_id == ontology_id,
                OntologyVersion.release_kind == "published",
            )
            .order_by(OntologyVersion.published_at.desc(), OntologyVersion.id.desc())
            .limit(1)
        )

    # 回退记录（release_kind="checkpoint"）：回退只改工作稿、另记一条 checkpoint，
    # 已固化版本不受影响。lifecycle-summary / 工作台据此告诉用户「草稿是回退来的」。
    async def get_latest_checkpoint(self, *, ontology_id: int) -> Optional[OntologyVersion]:
        return await self.db.scalar(
            select(OntologyVersion)
            .where(
                OntologyVersion.ontology_id == ontology_id,
                OntologyVersion.release_kind == "checkpoint",
            )
            .order_by(OntologyVersion.published_at.desc(), OntologyVersion.id.desc())
            .limit(1)
        )

    # 回退记录列表（只取元数据即可展示；调用方不要在这里带出 model_snapshot，
    # 回退 checkpoint 的快照动辄数 MB，混进版本列表会把接口负载翻倍）。
    async def list_checkpoints(self, *, ontology_id: int, limit: int = 50) -> list[OntologyVersion]:
        result = await self.db.execute(
            select(OntologyVersion)
            .where(
                OntologyVersion.ontology_id == ontology_id,
                OntologyVersion.release_kind == "checkpoint",
            )
            .order_by(OntologyVersion.published_at.desc(), OntologyVersion.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_published_release(
        self,
        *,
        ontology_id: int,
        version_id: Optional[int] = None,
        version: Optional[str] = None,
    ) -> OntologyVersion:
        stmt = select(OntologyVersion).where(
            OntologyVersion.ontology_id == ontology_id,
            OntologyVersion.release_kind == "published",
        )
        if version_id is not None:
            stmt = stmt.where(OntologyVersion.id == version_id)
        elif version:
            stmt = stmt.where(OntologyVersion.version == version)
        else:
            stmt = stmt.order_by(OntologyVersion.published_at.desc(), OntologyVersion.id.desc()).limit(1)
        record = await self.db.scalar(stmt)
        if record is None:
            raise NotFoundException("PublishedOntologyVersion", version_id or version or ontology_id)
        return record

    async def get_snapshot(
        self,
        *,
        ontology_id: int,
        version_id: Optional[int] = None,
        version: Optional[str] = None,
    ) -> OntologyVersion:
        stmt = select(OntologyVersion).where(OntologyVersion.ontology_id == ontology_id)
        if version_id is not None:
            stmt = stmt.where(OntologyVersion.id == version_id)
        elif version:
            stmt = stmt.where(OntologyVersion.version == version)
        else:
            stmt = stmt.order_by(OntologyVersion.published_at.desc(), OntologyVersion.id.desc()).limit(1)
        record = await self.db.scalar(stmt)
        if record is None:
            raise NotFoundException("OntologyVersion", version_id or version or ontology_id)
        return record

    async def _create_reconfirmation_rule_versions(
        self,
        *,
        project_id: int,
        ontology_id: int,
        mapping_keys: list[str],
        source_rule_ids: dict[str, int] | None = None,
        source_rule_payloads: dict[str, dict[str, Any]] | None = None,
    ) -> int:
        if not mapping_keys:
            return 0
        source_rule_ids = source_rule_ids or {}
        source_rule_payloads = source_rule_payloads or {}
        rows = (
            await self.db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_keys),
                )
                .order_by(
                    OntologyMappingRuleVersion.mapping_definition_id,
                    OntologyMappingRuleVersion.version_no.desc(),
                    OntologyMappingRuleVersion.id.desc(),
                )
            )
        ).scalars().all()
        latest_by_mapping: dict[str, OntologyMappingRuleVersion] = {}
        for row in rows:
            latest_by_mapping.setdefault(str(row.mapping_definition_id), row)
        max_version_by_mapping = {
            mapping_key: max(
                [
                    int(row.version_no or 0)
                    for row in rows
                    if str(row.mapping_definition_id) == mapping_key
                ]
                or [0]
            )
            for mapping_key in mapping_keys
        }
        current_by_mapping = dict(latest_by_mapping)
        if source_rule_ids:
            exact_rows = (
                await self.db.execute(
                    select(OntologyMappingRuleVersion).where(
                        OntologyMappingRuleVersion.project_id == project_id,
                        OntologyMappingRuleVersion.ontology_id == ontology_id,
                        OntologyMappingRuleVersion.id.in_(list(source_rule_ids.values())),
                    )
                )
            ).scalars().all()
            exact_by_id = {int(row.id): row for row in exact_rows if row.id is not None}
            for mapping_key, rule_id in source_rule_ids.items():
                exact = exact_by_id.get(int(rule_id))
                # A missing historical row must never select a newer rule for the same mapping.
                latest_by_mapping[mapping_key] = exact if exact and str(exact.mapping_definition_id) == mapping_key else None

        now = utc_now()
        created = 0
        for mapping_key in mapping_keys:
            source = latest_by_mapping.get(mapping_key)
            payload = source_rule_payloads.get(mapping_key) or {}
            source_status = str(
                getattr(source, "status", None) or payload.get("status") or "ready"
            ).strip().lower()
            if source is None and not payload:
                continue
            if source_status == "needs_reconfirmation":
                continue
            source_version_no = int(getattr(source, "version_no", None) or payload.get("version_no") or 0)
            graph_snapshot = _json_safe(
                getattr(source, "graph_snapshot", None)
                if source is not None
                else payload.get("graph_snapshot") or {}
            )
            ir_snapshot = _json_safe(
                getattr(source, "ir_snapshot", None)
                if source is not None
                else payload.get("ir_snapshot") or {}
            )
            if not ir_snapshot and isinstance(payload.get("mapping_ir"), dict):
                ir_snapshot = {"mapping_ir": _json_safe(payload["mapping_ir"])}
            source_summary = str(
                getattr(source, "summary", None) or payload.get("summary") or mapping_key
            )
            source_mapping_type = getattr(source, "mapping_type", None) or payload.get("mapping_type")
            source_validation = (
                getattr(source, "validation_summary", None)
                if source is not None
                else payload.get("validation_summary")
            )
            from app.services.ontology_mapping.publishing import _mapping_rule_ir_hash
            frozen_hash = payload.get("ir_hash")
            frozen_id = source_rule_ids.get(mapping_key)
            frozen_ir = payload.get("mapping_ir") or {}
            verified = bool(
                frozen_id and frozen_hash and frozen_ir and payload.get("status") in {"ready", "published"}
                and _mapping_rule_ir_hash({"mapping_ir": frozen_ir}) == frozen_hash
            )
            if verified:
                # A byte-equivalent frozen rule can be re-used, but a copy gets fresh sample evidence.
                origin_id = payload.get("restored_from_rule_version_id") or frozen_id
                current = current_by_mapping.get(mapping_key)
                current_snapshot = (current.ir_snapshot or {}) if current else {}
                if current and current.status in {"ready", "published"} and (
                    current.id == frozen_id or current_snapshot.get("restored_from_rule_version_id") == origin_id
                ) and _mapping_rule_ir_hash(current_snapshot) == frozen_hash:
                    continue
                ir_snapshot = {**(ir_snapshot or {}), "mapping_ir": frozen_ir,
                               "restored_from_rule_version_id": origin_id, "source_hash": payload.get("source_hash")}
            replacement = OntologyMappingRuleVersion(
                project_id=project_id,
                ontology_id=ontology_id,
                ontology_revision_id=None,
                mapping_definition_id=mapping_key,
                version_no=max(max_version_by_mapping.get(mapping_key, 0), source_version_no) + 1,
                status="ready" if verified else "needs_reconfirmation",
                summary=source_summary if verified else f"恢复历史版本后待重新检查：{source_summary}",
                mapping_type=source_mapping_type,
                graph_snapshot=graph_snapshot or {},
                ir_snapshot=ir_snapshot or {},
                validation_summary={
                    "status": "not_run",
                    "reason": "restored_frozen_rule" if verified else "ontology_rollback_requires_reconfirmation",
                    "source_rule_version_id": getattr(source, "id", None) or payload.get("id") or payload.get("version_id"),
                    "source_validation_summary": _json_safe(source_validation or {}),
                },
                created_by="ontology_release_rollback",
                created_at=now,
                updated_at=now,
            )
            self.db.add(replacement)
            await self.db.flush()

            source_nodes = []
            if source is not None:
                source_nodes = (
                    await self.db.execute(
                        select(OntologyMappingRuleNode)
                        .where(OntologyMappingRuleNode.rule_version_id == source.id)
                        .order_by(OntologyMappingRuleNode.order_index, OntologyMappingRuleNode.id)
                    )
                ).scalars().all()
            if not source_nodes and isinstance(graph_snapshot, dict):
                source_nodes = [
                    SimpleNamespace(**item)
                    for item in graph_snapshot.get("nodes") or []
                    if isinstance(item, dict)
                ]
            for node in source_nodes:
                self.db.add(OntologyMappingRuleNode(
                    rule_version_id=replacement.id,
                    node_key=getattr(node, "node_key", None) or getattr(node, "key", "node"),
                    node_type=getattr(node, "node_type", None) or getattr(node, "type", "transform"),
                    node_subtype=getattr(node, "node_subtype", None) or getattr(node, "subtype", None),
                    title=getattr(node, "title", None),
                    description=getattr(node, "description", None),
                    order_index=getattr(node, "order_index", 0),
                    source_ref=_json_safe(getattr(node, "source_ref", None) or {}),
                    target_ref=_json_safe(getattr(node, "target_ref", None) or {}),
                    params=_json_safe(getattr(node, "params", None) or {}),
                    enabled=getattr(node, "enabled", True),
                    created_at=now,
                ))
            source_edges = []
            if source is not None:
                source_edges = (
                    await self.db.execute(
                        select(OntologyMappingRuleEdge)
                        .where(OntologyMappingRuleEdge.rule_version_id == source.id)
                        .order_by(OntologyMappingRuleEdge.order_index, OntologyMappingRuleEdge.id)
                    )
                ).scalars().all()
            if not source_edges and isinstance(graph_snapshot, dict):
                source_edges = [
                    SimpleNamespace(**item)
                    for item in graph_snapshot.get("edges") or []
                    if isinstance(item, dict)
                ]
            for edge in source_edges:
                self.db.add(OntologyMappingRuleEdge(
                    rule_version_id=replacement.id,
                    edge_key=getattr(edge, "edge_key", None) or getattr(edge, "key", "edge"),
                    source_node_key=getattr(edge, "source_node_key", None) or getattr(edge, "source", ""),
                    target_node_key=getattr(edge, "target_node_key", None) or getattr(edge, "target", ""),
                    edge_type=getattr(edge, "edge_type", None) or getattr(edge, "type", "main"),
                    condition_ref=_json_safe(getattr(edge, "condition_ref", None) or {}),
                    order_index=getattr(edge, "order_index", 0),
                    created_at=now,
                ))
            if not verified:
                created += 1
        await self.db.flush()
        return created

    async def rollback_to_snapshot(
        self,
        *,
        project_id: int,
        ontology: OntologyModel,
        record: OntologyVersion,
        user_id: Optional[int] = None,
    ) -> OntologyVersion:
        await self.snapshot_service.import_snapshot(
            project_id=project_id,
            ontology_id=ontology.id,
            snapshot=record.model_snapshot or {},
            restore_frozen_facts=True,
        )
        release_manifest = record.release_manifest if isinstance(record.release_manifest, dict) else {}
        mapping_definitions = release_manifest.get("mapping_definitions")
        if not isinstance(mapping_definitions, list):
            mapping_definitions = []
        mapping_snapshot = release_manifest.get("mapping_snapshot")
        if not isinstance(mapping_snapshot, dict):
            mapping_snapshot = {}
        if not mapping_definitions and isinstance(mapping_snapshot.get("mapping_definitions"), list):
            mapping_definitions = mapping_snapshot.get("mapping_definitions") or []
        mapping_bundle_info = release_manifest.get("mapping_bundle") if isinstance(release_manifest.get("mapping_bundle"), dict) else {}
        mapping_bundle_id = mapping_bundle_info.get("id") or getattr(record, "mapping_bundle_id", None)
        if not mapping_definitions and mapping_bundle_id:
            bundle = await self.db.scalar(
                select(OntologyMappingBundle).where(
                    OntologyMappingBundle.id == int(mapping_bundle_id),
                    OntologyMappingBundle.project_id == int(project_id),
                    OntologyMappingBundle.ontology_id == int(ontology.id),
                )
            )
            if bundle is not None and isinstance(bundle.manifest, dict):
                mapping_definitions = bundle.manifest.get("mapping_definitions") or []
        restored_definitions = [dict(item) for item in mapping_definitions if isinstance(item, dict)]
        # 回退需同时恢复「忽略/未解决」等不活跃字段处置：发布清单单独冻结了
        # inactive_mapping_definitions，否则枚举表/测试表的忽略处置会丢失。
        inactive_definitions = release_manifest.get("inactive_mapping_definitions")
        if not isinstance(inactive_definitions, list):
            inactive_definitions = []
        restored_definitions.extend(
            dict(item) for item in inactive_definitions if isinstance(item, dict)
        )
        # Always replace the working mapping set, including the empty case.
        # Otherwise a historical version without mappings would leave newer
        # draft mappings behind after rollback.
        await self.repository.restore_field_mappings(
            project_id=int(project_id),
            ontology_id=int(ontology.id),
            definitions=restored_definitions,
            updated_by="ontology_release_rollback",
        )
        mapping_keys = sorted({
            _mapping_definition_key(item)
            for item in restored_definitions
            if _mapping_definition_key(item)
        })
        source_rule_ids = {}
        source_rule_payloads: dict[str, dict[str, Any]] = {}
        rule_items = [
            item
            for item in (release_manifest.get("mapping_rule_versions") or [])
            if isinstance(item, dict)
        ]
        rule_items.extend(
            item
            for item in (mapping_snapshot.get("rules") or [])
            if isinstance(item, dict)
        )
        for item in rule_items:
            if not isinstance(item, dict):
                continue
            mapping_key = _mapping_rule_key(item)
            if mapping_key:
                existing_payload = source_rule_payloads.setdefault(mapping_key, {})
                for payload_key, payload_value in item.items():
                    if payload_key not in existing_payload or existing_payload[payload_key] in (None, "", {}):
                        existing_payload[payload_key] = payload_value
            raw_id = item.get("rule_version_id") or item.get("version_id") or item.get("id")
            try:
                rule_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            if mapping_key and rule_id > 0:
                source_rule_ids[mapping_key] = rule_id
        # A published mapping rule may be preserved in the immutable rule
        # snapshot even when its source field mapping was removed later.  The
        # rule itself is still part of the rollback contract and must receive
        # a fresh reconfirmation version.
        mapping_keys = sorted(
            set(mapping_keys)
            | set(source_rule_payloads)
            | set(source_rule_ids)
        )
        invalidated_rule_count = await self._create_reconfirmation_rule_versions(
            project_id=int(project_id),
            ontology_id=int(ontology.id),
            mapping_keys=mapping_keys,
            source_rule_ids=source_rule_ids,
            source_rule_payloads=source_rule_payloads,
        )
        candidate_result = await self.db.execute(
            update(OntologyReleaseCandidate)
            .where(
                OntologyReleaseCandidate.project_id == int(project_id),
                OntologyReleaseCandidate.ontology_id == int(ontology.id),
                OntologyReleaseCandidate.status.in_((
                    "validating",
                    "pending_confirmation",
                    "pending_review",
                    "approved",
                )),
            )
            .values(
                status="superseded",
                # 回退后这些候选的「校验绑定」必须一起解绑（2026-10-16）：
                # 候选保留 active_validation_snapshot_id 时，同步计划/复核侧会把它读成
                # 「仍然有效的校验绑定」并拿旧快照去比对内容哈希与建模范围，派生出一个
                # 两头都走不通的 release_validation_stale 硬阻断——它的 target_type
                # （release_validation_snapshot / ontology_modeling_scope）不在忽略作用域
                # 前缀表里，用户忽略不掉；而 superseded 是终态，重新校验也会被拒。
                # 语义与既有「清绑定」一致（见 release_validation_service.backfill_legacy_release
                # 对无依据版本置空 release_validation_snapshot_id 的做法）：只解绑指针，
                # release_content_hash / candidate_hash 是候选冻结内容的身份标识，保持不动。
                active_validation_snapshot_id=None,
                review_comment="本体恢复后版本基线已变化，需要重新生成并检查待提交版本",
                updated_at=utc_now(),
            )
        )
        invalidated_candidate_count = int(getattr(candidate_result, "rowcount", 0) or 0)
        # The editable model is a new draft after rollback.  Never reuse the
        # historical release number as the working model's current version.
        ontology.version = "draft"
        ontology.status = "draft"
        ontology.updated_at = utc_now()

        rollback_version = f"{record.version}-rollback-{record.id}-{utc_now_iso().replace(':', '').replace('-', '')[:15]}"
        rollback_record = await self.create_snapshot(
            project_id=project_id,
            ontology=ontology,
            version=rollback_version,
            snapshot_type="rollback_checkpoint",
            summary=f"回退到版本 {record.version}",
            details={
                "rollback_source_version_id": record.id,
                "rollback_source_version": record.version,
                "reconfirmation_required": bool(invalidated_rule_count),
                "invalidated_rule_count": invalidated_rule_count,
                "invalidated_candidate_count": invalidated_candidate_count,
            },
            user_id=user_id,
        )
        # The checkpoint now provides the read boundary. Freeze only the restored
        # facts, not an AI narrative exported before the boundary existed.
        await self.repository.save_current_build_report(project_id=project_id, ontology_id=ontology.id)
        report, _ = await self.repository._build_current_modeling_report(project_id=project_id, ontology_id=ontology.id)
        snapshot = dict(rollback_record.model_snapshot or {})
        snapshot["metadata"] = {**(snapshot.get("metadata") or {}), "modeling_report": report,
                                "modeling_report_sections": {}}
        rollback_record.model_snapshot = snapshot
        rollback_record.semantic_revision_id = (
            (release_manifest.get("semantic_revision") or {}).get("id")
            if isinstance(release_manifest.get("semantic_revision"), dict)
            else getattr(record, "semantic_revision_id", None)
        )
        rollback_record.mapping_bundle_id = mapping_bundle_id
        rollback_record.release_manifest = {
            "rollback_source_version_id": record.id,
            "rollback_source_manifest": release_manifest,
            "mapping_bundle": mapping_bundle_info,
            "mapping_definitions": restored_definitions,
            "mapping_rule_versions": (
                release_manifest.get("mapping_rule_versions")
                if isinstance(release_manifest.get("mapping_rule_versions"), list)
                and release_manifest.get("mapping_rule_versions")
                else mapping_snapshot.get("rules") or []
            ),
            "mapping_snapshot": _json_safe(mapping_snapshot),
            "source_schema_refs": (
                release_manifest.get("source_schema_refs")
                if isinstance(release_manifest.get("source_schema_refs"), list)
                and release_manifest.get("source_schema_refs")
                else mapping_snapshot.get("source_schema_refs") or []
            ),
            "reconfirmation_required": bool(invalidated_rule_count),
        }
        rollback_record.release_quality_status = "checkpoint"
        return rollback_record


def _attribute_technical_key(attribute: Dict[str, Any]) -> str:
    """返回属性的稳定技术键（attr_key 优先，其次 attribute_key/name_en）。"""
    return str(
        attribute.get("attr_key")
        or attribute.get("attribute_key")
        or attribute.get("name_en")
        or attribute.get("name")
        or ""
    ).strip()


def _attribute_source_field(attribute: Dict[str, Any]) -> str:
    """返回属性绑定的来源字段名，用于识别 rename（同一来源字段、技术键变化）。"""
    raw = attribute.get("source_field")
    if raw:
        return str(raw).strip()
    refs = attribute.get("source_field_refs")
    if isinstance(refs, dict):
        return str(refs.get("field_name") or refs.get("field") or "").strip()
    if isinstance(refs, list):
        for item in refs:
            if isinstance(item, dict):
                value = str(item.get("field_name") or item.get("field") or "").strip()
                if value:
                    return value
    return ""


def _attribute_is_identity_derived(attribute: Dict[str, Any]) -> bool:
    """判断属性值是否由身份规则派生（而非直接映射某个源字段）。

    身份属性的 ``source_field`` 实际指向身份来源键（``identity_rule.source_key_fields``），
    与同名普通映射字段共享 source_field 时，会被误配成 rename，进而把普通字段并入
    系统 ``id`` 造成数据丢失。身份派生属性不参与字段重命名识别。
    """
    if str(attribute.get("generation_rule_ref") or "").strip() == "identity_rule":
        return True
    refs = attribute.get("source_field_refs")
    return isinstance(refs, dict) and isinstance(refs.get("identity_rule"), dict)


def _unambiguous_rename_pairs(previous, current):
    """只配对消失的旧键和新出现的键，按来源签名做一对一匹配。"""
    def group_missing(items, other):
        groups = {}
        for key, signature in items.items():
            if key not in other and signature:
                groups.setdefault(signature, []).append(key)
        return groups

    removed = group_missing(previous, current)
    added = group_missing(current, previous)
    for signature, old_keys in removed.items():
        new_keys = added.get(signature, [])
        if len(old_keys) == len(new_keys) == 1:
            yield old_keys[0], new_keys[0]


def detect_attribute_renames(
    current_snapshot: Dict[str, Any],
    compare_snapshot: Dict[str, Any],
) -> Dict[str, Dict[str, str]]:
    """识别属性重命名：同一实体下，旧修订 attr_key A 与当前修订 attr_key B 绑定同一来源字段。

    返回 ``{entity_key: {old_attr_key: new_attr_key}}``。仅当新旧属性都绑定同一个非空
    来源字段时才判定为 rename，避免把「删除 + 新增」误判成 rename。该映射供数据同步
    目标侧执行 ``rename``（保留数据），替代「drop 旧 + add 新」导致的数据丢失。
    身份派生属性（值由 identity_rule 生成）不参与匹配，见 ``_attribute_is_identity_derived``。
    """
    current_attrs = _snapshot_attributes(current_snapshot)
    compare_attrs = _snapshot_attributes(compare_snapshot)

    def index(attributes):
        result = {}
        for attribute in attributes.values():
            entity_key = str(attribute.get("entity_key") or "").strip()
            key = _attribute_technical_key(attribute)
            if not entity_key or not key:
                continue
            source = _attribute_source_field(attribute).casefold()
            signature = (entity_key, source) if source and not _attribute_is_identity_derived(attribute) else None
            result[(entity_key, key)] = signature
        return result

    renames: Dict[str, Dict[str, str]] = {}
    for (_, old_key), (entity_key, new_key) in _unambiguous_rename_pairs(index(compare_attrs), index(current_attrs)):
        if old_key.casefold() != new_key.casefold():
            renames.setdefault(entity_key, {})[old_key] = new_key
    return renames


def _class_identity_source(class_item: Dict[str, Any]) -> str:
    """返回对象类绑定的确定性身份来源（primary_source_table），用于识别对象重命名。"""
    identity_rule = class_item.get("identity_rule")
    if isinstance(identity_rule, dict):
        value = str(identity_rule.get("primary_source_table") or "").strip()
        if value:
            return value
    refs = class_item.get("source_refs")
    if isinstance(refs, list):
        for item in refs:
            if isinstance(item, dict) and isinstance(item.get("identity_rule"), dict):
                value = str(item["identity_rule"].get("primary_source_table") or "").strip()
                if value:
                    return value
    return ""


def _class_identity_key_fields(class_item: Dict[str, Any]) -> tuple[str, ...]:
    """返回身份来源的键字段（小写、排序后的元组）；取不到返回空元组。"""

    candidates: list[Any] = [class_item.get("identity_rule")]
    refs = class_item.get("source_refs")
    if isinstance(refs, list):
        candidates.extend(
            item.get("identity_rule")
            for item in refs
            if isinstance(item, dict) and isinstance(item.get("identity_rule"), dict)
        )
    for rule in candidates:
        if not isinstance(rule, dict):
            continue
        fields = rule.get("source_key_fields")
        if isinstance(fields, list):
            normalized = tuple(sorted(
                str(field).strip().casefold() for field in fields if str(field or "").strip()
            ))
            if normalized:
                return normalized
    return ()


def _class_identity_signature(class_item: Dict[str, Any]) -> str:
    """身份签名 = 身份来源主表 + 身份键字段。

    只用主表会把「同一张物理表拆出的多个类」混为一谈（真机 2026-09-20 项目 226：
    ``order`` 与 ``product`` 同源 ``table_bb6d4f05``，键分别是 OrderID / SKUId，
    结果互相被报成「对象改名」）。
    """

    source = _class_identity_source(class_item)
    if not source:
        return ""
    return f"{source.casefold()}::{'|'.join(_class_identity_key_fields(class_item))}"


def detect_object_renames(
    current_snapshot: Dict[str, Any],
    compare_snapshot: Dict[str, Any],
) -> Dict[str, str]:
    """识别对象类重命名：同一身份来源（主表 + 身份键字段），但 entity_key/class_name 变化。

    返回 ``{old_entity_key: new_entity_key}``。两条约束避免误判：
    1. 新旧类必须绑定**同一身份来源主表且同一身份键字段**（只看主表会把同表拆出的多个类混为一谈）；
    2. **两份快照里都存在的类不参与配对** —— rename 意味着旧键消失、新键出现；
       否则同一张来源表上的两个共存类会永远互相报改名，而该误判在 SQL 目标上会触发
       真正的 ``RENAME TABLE``（``targets/sql/base.py::_reconcile_schema``）。
    """

    def _keyed_classes(snapshot: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        for item in _as_list(snapshot.get("classes")):
            if not isinstance(item, dict):
                continue
            key = str(
                item.get("entity_key")
                or item.get("class_name")
                or item.get("name_en")
                or item.get("name")
                or ""
            ).strip()
            if key:
                result[key] = item
        return result

    current_classes = _keyed_classes(current_snapshot)
    compare_classes = _keyed_classes(compare_snapshot)
    current_keys = {key.casefold() for key in current_classes}

    compare_by_signature: Dict[str, str] = {}
    for key, item in compare_classes.items():
        if key.casefold() in current_keys:
            continue  # 新旧都在：不是改名
        signature = _class_identity_signature(item)
        if signature:
            compare_by_signature.setdefault(signature, key)

    renames: Dict[str, str] = {}
    for key, item in current_classes.items():
        if key in compare_classes:
            continue  # 新旧都在：不是改名
        signature = _class_identity_signature(item)
        if not signature:
            continue
        old_key = compare_by_signature.get(signature)
        if not old_key or old_key.casefold() == key.casefold():
            continue
        renames[old_key] = key
    return renames


def _relationship_endpoints(relation: Dict[str, Any]) -> tuple[str, str] | None:
    from_entity = str(
        relation.get("from_class")
        or relation.get("source_entity_key")
        or relation.get("from_entity_key")
        or ""
    ).strip()
    to_entity = str(
        relation.get("to_class")
        or relation.get("target_entity_key")
        or relation.get("to_entity_key")
        or ""
    ).strip()
    if not from_entity or not to_entity:
        return None
    return (from_entity.casefold(), to_entity.casefold())


def detect_relationship_renames(
    current_snapshot: Dict[str, Any],
    compare_snapshot: Dict[str, Any],
) -> Dict[str, str]:
    """识别关系重命名：同一 from/to 端点对，但 relationship_key 变化。

    返回 ``{old_relationship_key: new_relationship_key}``。
    """
    def _keyed_relations(snapshot: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        for item in _as_list(snapshot.get("relationships")):
            if not isinstance(item, dict):
                continue
            key = str(
                item.get("relationship_key")
                or item.get("relation_key")
                or item.get("edge_name")
                or item.get("name")
                or ""
            ).strip()
            if key:
                result[key] = item
        return result

    current_relations = _keyed_relations(current_snapshot)
    compare_relations = _keyed_relations(compare_snapshot)

    return {
        old_key: new_key
        for old_key, new_key in _unambiguous_rename_pairs(
            {key: _relationship_endpoints(item) for key, item in compare_relations.items()},
            {key: _relationship_endpoints(item) for key, item in current_relations.items()},
        )
        if old_key.casefold() != new_key.casefold()
    }


def build_structure_change_intents(
    current_snapshot: Dict[str, Any],
    compare_snapshot: Dict[str, Any],
) -> Dict[str, Any]:
    """归一化「上一个修订 vs 当前修订」为 8 种目标无关结构变更意图。

    供数据同步目标侧按能力矩阵翻译收敛动作，也供前端展示变更预览。包含：
    object_added/removed/renamed、attribute_added/removed/renamed/type_changed、
    relationship_added/removed/renamed。
    """
    version_diff = build_version_diff(current_snapshot, compare_snapshot)
    changes = version_diff.get("changes") if isinstance(version_diff.get("changes"), dict) else {}
    classes = changes.get("classes") if isinstance(changes.get("classes"), dict) else {}
    attributes = changes.get("attributes") if isinstance(changes.get("attributes"), dict) else {}
    attribute_constraints = changes.get("attribute_constraints") if isinstance(changes.get("attribute_constraints"), dict) else {}
    relationships = changes.get("relationships") if isinstance(changes.get("relationships"), dict) else {}

    # 类型/约束变更在 attribute_constraints（attribute_structure_projection 排除了 data_type/type）
    attribute_type_changed = [
        item for item in (attribute_constraints.get("modified") or [])
        if isinstance(item, dict) and _attribute_type_changed(item)
    ]

    return {
        "object_added": classes.get("added") or [],
        "object_removed": classes.get("removed") or [],
        "object_renamed": detect_object_renames(current_snapshot, compare_snapshot),
        "attribute_added": attributes.get("added") or [],
        "attribute_removed": attributes.get("removed") or [],
        "attribute_renamed": detect_attribute_renames(current_snapshot, compare_snapshot),
        "attribute_type_changed": attribute_type_changed,
        "relationship_added": relationships.get("added") or [],
        "relationship_removed": relationships.get("removed") or [],
        "relationship_renamed": detect_relationship_renames(current_snapshot, compare_snapshot),
    }


def structure_change_intent_count(intents: Dict[str, Any] | None) -> int:
    """结构变更意图总数（对象/属性/关系 增删改、属性类型变更）。

    lifecycle 的「未发布变更」与治理待办必须用同一个计数函数，否则会出现
    「版本与发布说一致、待办说有 1 项」这种自相矛盾（真机 630）。
    """
    if not isinstance(intents, dict):
        return 0
    return sum(len(value or []) for value in intents.values())


def _attribute_type_changed(modified_item: Dict[str, Any]) -> bool:
    """判断 attribute 的 modified 项是否发生类型变更（before/after 的 data_type 或 type 不同）。"""
    before = modified_item.get("before") if isinstance(modified_item.get("before"), dict) else {}
    after = modified_item.get("after") if isinstance(modified_item.get("after"), dict) else {}
    before_type = _logical_attribute_type(before.get("data_type") or before.get("type"))
    after_type = _logical_attribute_type(after.get("data_type") or after.get("type"))
    return bool(before_type and after_type and before_type != after_type)

