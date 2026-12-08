"""upgrade legacy LLM field-mapping profiles to the canonical contract

Revision ID: 20260728_llm_mapping_profiles
Revises: 20260727_llm_timeout_seconds
Create Date: 2026-07-28 18:30:00.000000
"""

from __future__ import annotations

from copy import deepcopy
import logging
from typing import Any

from alembic import op
import sqlalchemy as sa


revision = "20260728_llm_mapping_profiles"
down_revision = "20260727_llm_timeout_seconds"
branch_labels = None
depends_on = None


logger = logging.getLogger("alembic.runtime.migration")


_PROFILE_KEYS = {
    "eligibility_reason",
    "sample_evidence",
    "rejected_alternatives",
    "output_contract",
    "extraction_policy",
    "automation_policy",
    "validation_policy",
}
_OUTPUT_FIELD_KEYS = {
    "attribute",
    "label",
    "type",
    "required",
    "evidence_required",
    "enum_values",
    "extraction_instruction",
    "evidence_criteria",
    "value_scope",
}


class LegacyProfileUpgradeError(ValueError):
    """Raised when a legacy profile cannot be upgraded without inventing facts."""


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
    return ""


def _as_non_empty_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return deepcopy(value) if value else []
    if value is None:
        return []
    if isinstance(value, str) and not value.strip():
        return []
    return [deepcopy(value)]


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y"}:
            return True
        if normalized in {"false", "0", "no", "n"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _positive_int(value: Any) -> int | None:
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return None
    return normalized if normalized > 0 else None


def _identity(value: Any) -> str:
    return "".join(char for char in str(value or "").casefold() if char.isalnum())


def _legacy_output_fields(contract: Any) -> list[dict[str, Any]]:
    if not isinstance(contract, dict):
        return []
    for key in ("fields", "output_fields", "outputFields"):
        value = contract.get(key)
        if isinstance(value, list):
            return [deepcopy(item) for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            return [
                {"name": name, **(deepcopy(item) if isinstance(item, dict) else {"description": item})}
                for name, item in value.items()
            ]

    reserved = {"target_class", "targetClass", "class_name", "className"}
    return [
        {"name": name, **(deepcopy(item) if isinstance(item, dict) else {"description": item})}
        for name, item in contract.items()
        if name not in reserved
    ]


def _field_identity(field: dict[str, Any]) -> str:
    return _identity(
        field.get("attribute")
        or field.get("name")
        or field.get("attribute_name")
        or field.get("attributeName")
        or field.get("field")
        or field.get("field_name")
        or field.get("fieldName")
        or field.get("key")
    )


def _select_output_field(fields: list[dict[str, Any]], target_attribute: str) -> dict[str, Any]:
    target_identity = _identity(target_attribute)
    matches = [field for field in fields if _field_identity(field) == target_identity]
    if matches:
        return matches[0]
    if len(fields) == 1:
        return fields[0]
    raise LegacyProfileUpgradeError(
        f"output_contract 中找不到目标属性 {target_attribute!r} 对应的唯一输出字段"
    )


def _normalize_output_field(
    field: dict[str, Any],
    *,
    target_attribute: str,
    target_type: str,
    policy_instruction: str,
) -> dict[str, Any]:
    enum_values = field.get("enum_values")
    if not isinstance(enum_values, list):
        enum_values = field.get("enumValues")
    if not isinstance(enum_values, list):
        enum_values = field.get("allowed_values")
    if not isinstance(enum_values, list):
        enum_values = field.get("options")
    if not isinstance(enum_values, list):
        enum_values = []

    extraction_instruction = _first_text(
        field.get("extraction_instruction"),
        field.get("extractionInstruction"),
        field.get("instruction"),
        field.get("prompt"),
        field.get("rule"),
    )
    evidence_criteria = _first_text(
        field.get("evidence_criteria"),
        field.get("evidenceCriteria"),
        field.get("evidence_requirement"),
        field.get("evidenceRequirement"),
        field.get("description"),
    )
    value_scope = _first_text(
        field.get("value_scope"),
        field.get("valueScope"),
        field.get("scope"),
    )
    if not any((extraction_instruction, evidence_criteria, value_scope, enum_values)):
        extraction_instruction = policy_instruction
    if not any((extraction_instruction, evidence_criteria, value_scope, enum_values)):
        raise LegacyProfileUpgradeError(
            f"目标属性 {target_attribute!r} 缺少可保留的抽取说明或取值范围"
        )

    normalized = {
        "attribute": target_attribute,
        "type": _first_text(
            field.get("type"),
            field.get("data_type"),
            field.get("dataType"),
            field.get("output_type"),
            field.get("outputType"),
            target_type,
            "string",
        ),
        "required": _as_bool(field.get("required"), True),
        "evidence_required": _as_bool(
            field.get("evidence_required", field.get("evidenceRequired")),
            True,
        ),
        "enum_values": deepcopy(enum_values),
    }
    optional_values = {
        "label": _first_text(
            field.get("label"),
            field.get("display_name"),
            field.get("displayName"),
            field.get("alias"),
            field.get("title"),
            field.get("name_zh"),
        ),
        "extraction_instruction": extraction_instruction,
        "evidence_criteria": evidence_criteria,
        "value_scope": value_scope,
    }
    normalized.update({key: value for key, value in optional_values.items() if value})
    return {key: value for key, value in normalized.items() if key in _OUTPUT_FIELD_KEYS}


def _normalize_extraction_policy(value: Any, *, fallback_instruction: str) -> dict[str, Any]:
    if isinstance(value, str):
        raw: dict[str, Any] = {"instruction": value}
    elif isinstance(value, dict):
        raw = value
    else:
        raw = {}
    instruction = _first_text(
        raw.get("instruction"),
        raw.get("extraction_instruction"),
        raw.get("extractionInstruction"),
        raw.get("prompt"),
        raw.get("description"),
        fallback_instruction,
    )
    if not instruction:
        raise LegacyProfileUpgradeError("extraction_policy 缺少可保留的 instruction")
    normalized: dict[str, Any] = {"instruction": instruction}
    for target_key, aliases in (
        ("max_input_chars", ("max_input_chars", "maxInputChars")),
        ("max_output_tokens", ("max_output_tokens", "maxOutputTokens")),
    ):
        candidate = next((_positive_int(raw.get(alias)) for alias in aliases if raw.get(alias) is not None), None)
        if candidate is not None:
            normalized[target_key] = candidate
    return normalized


def _normalize_automation_policy(value: Any) -> dict[str, Any]:
    return {
        "mode": "auto",
        "manual_review": False,
        "on_parse_error": "mark_row_failed",
        "on_required_missing": "mark_row_failed",
        "on_enum_out_of_range": "mark_row_failed",
    }


def _normalize_validation_policy(value: Any) -> dict[str, Any]:
    raw = value if isinstance(value, dict) else {}
    return {
        "sample_required": _as_bool(raw.get("sample_required"), True),
    }


def normalize_legacy_semantic_extraction_profile(
    profile: Any,
    *,
    target_class: str,
    target_attribute: str,
    target_type: str = "string",
    rule_params: Any = None,
) -> dict[str, Any]:
    """Convert a persisted pre-v3.1 profile without accepting it at runtime."""
    if not isinstance(profile, dict) or not profile:
        raise LegacyProfileUpgradeError("缺少 semantic_extraction_profile")
    if not target_class or not target_attribute:
        raise LegacyProfileUpgradeError("字段映射缺少规范目标对象或属性")

    ready_params = rule_params if isinstance(rule_params, dict) else {}
    eligibility_reason = _first_text(
        profile.get("eligibility_reason"),
        profile.get("eligibilityReason"),
        profile.get("reason"),
    )
    if not eligibility_reason:
        raise LegacyProfileUpgradeError("缺少可保留的 eligibility_reason")

    sample_evidence = _as_non_empty_list(
        profile.get("sample_evidence", profile.get("sampleEvidence"))
    )
    rejected_alternatives = _as_non_empty_list(
        profile.get("rejected_alternatives", profile.get("rejectedAlternatives"))
    ) or _as_non_empty_list(
        profile.get("alternatives_rejected", profile.get("rejected_options"))
    )
    if not sample_evidence:
        raise LegacyProfileUpgradeError("缺少可保留的 sample_evidence")
    if not rejected_alternatives:
        raise LegacyProfileUpgradeError("缺少可保留的 rejected_alternatives")

    legacy_policy = ready_params.get("extraction_policy")
    if not isinstance(legacy_policy, (dict, str)):
        legacy_policy = profile.get("extraction_policy")
    policy_hint = ""
    if isinstance(legacy_policy, dict):
        policy_hint = _first_text(
            legacy_policy.get("instruction"),
            legacy_policy.get("extraction_instruction"),
            legacy_policy.get("prompt"),
            legacy_policy.get("description"),
        )
    elif isinstance(legacy_policy, str):
        policy_hint = legacy_policy.strip()

    output_contract = ready_params.get("output_contract")
    if not isinstance(output_contract, dict) or not output_contract:
        output_contract = profile.get("output_contract")
    fields = _legacy_output_fields(output_contract)
    selected_field = _select_output_field(fields, target_attribute)
    normalized_field = _normalize_output_field(
        selected_field,
        target_attribute=target_attribute,
        target_type=target_type,
        policy_instruction=policy_hint,
    )
    extraction_policy = _normalize_extraction_policy(
        legacy_policy,
        fallback_instruction=_first_text(
            normalized_field.get("extraction_instruction"),
            normalized_field.get("evidence_criteria"),
            normalized_field.get("value_scope"),
        ),
    )

    automation_policy = ready_params.get("automation_policy")
    if not isinstance(automation_policy, dict):
        automation_policy = profile.get("automation_policy")
    validation_policy = ready_params.get("validation_policy")
    if not isinstance(validation_policy, dict):
        validation_policy = profile.get("validation_policy")

    normalized = {
        "eligibility_reason": eligibility_reason,
        "sample_evidence": sample_evidence,
        "rejected_alternatives": rejected_alternatives,
        "output_contract": {
            "target_class": target_class,
            "fields": [normalized_field],
        },
        "extraction_policy": extraction_policy,
        "automation_policy": _normalize_automation_policy(automation_policy),
        "validation_policy": _normalize_validation_policy(validation_policy),
    }
    return {key: value for key, value in normalized.items() if key in _PROFILE_KEYS}


def _effective_mapping_type(
    current_type: Any,
    *,
    rule_version_id: Any,
    rule_mapping_type: Any,
    rule_has_llm: Any,
) -> str:
    current = str(current_type or "direct").strip().lower() or "direct"
    if current == "identity":
        return "identity"
    if rule_version_id is None:
        return current
    if bool(rule_has_llm):
        return "llm_structuring"
    return str(rule_mapping_type or "direct").strip().lower() or "direct"


def _upgraded_mapping_payload(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    raw_payload = deepcopy(row.get("raw_payload")) if isinstance(row.get("raw_payload"), dict) else {}
    semantic_mapping = (
        deepcopy(raw_payload.get("semantic_mapping"))
        if isinstance(raw_payload.get("semantic_mapping"), dict)
        else {}
    )
    mapping_type = _effective_mapping_type(
        row.get("mapping_type") or semantic_mapping.get("mapping_type"),
        rule_version_id=row.get("rule_version_id"),
        rule_mapping_type=row.get("rule_mapping_type"),
        rule_has_llm=row.get("rule_has_llm"),
    )
    semantic_mapping["mapping_type"] = mapping_type
    raw_payload["semantic_mapping"] = semantic_mapping

    rule_params = row.get("llm_rule_params") if isinstance(row.get("llm_rule_params"), dict) else {}
    rule_contract = rule_params.get("output_contract") if isinstance(rule_params.get("output_contract"), dict) else {}
    rule_fields = _legacy_output_fields(rule_contract)
    target_class = _first_text(
        row.get("entity_key"),
        row.get("raw_target_class"),
        rule_contract.get("target_class"),
        rule_contract.get("targetClass"),
    )
    target_attribute = _first_text(
        row.get("attribute_key"),
        row.get("raw_target_attribute"),
        next(
            (
                field.get("attribute")
                or field.get("name")
                or field.get("attribute_name")
                or field.get("attributeName")
                for field in rule_fields
                if _field_identity(field)
            ),
            "",
        ),
    )
    if target_class or target_attribute:
        raw_target = deepcopy(raw_payload.get("target")) if isinstance(raw_payload.get("target"), dict) else {}
        if target_class:
            raw_target["class_name"] = target_class
        if target_attribute:
            raw_target["attribute_name"] = target_attribute
        raw_payload["target"] = raw_target

    if mapping_type != "llm_structuring":
        raw_payload.pop("semantic_extraction_profile", None)
        return mapping_type, raw_payload

    current_profile = raw_payload.get("semantic_extraction_profile")
    if isinstance(current_profile, dict) and current_profile:
        upgraded_profile = normalize_legacy_semantic_extraction_profile(
            current_profile,
            target_class=target_class,
            target_attribute=target_attribute,
            target_type=_first_text(row.get("attribute_type"), row.get("raw_target_type"), "string"),
            rule_params=row.get("llm_rule_params"),
        )
    else:
        raise LegacyProfileUpgradeError(
            "缺少 semantic_extraction_profile；不会从规则画布或验证样本补造画像"
        )
    raw_payload["semantic_extraction_profile"] = upgraded_profile
    return mapping_type, raw_payload


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT
                mapping.id,
                mapping.mapping_key,
                mapping.mapping_type,
                mapping.raw_payload,
                entity.entity_key,
                attribute.attr_key AS attribute_key,
                attribute.data_type AS attribute_type,
                coalesce(
                    mapping.raw_payload::jsonb #>> '{target,class_name}',
                    mapping.raw_payload::jsonb #>> '{target,className}',
                    mapping.raw_payload::jsonb #>> '{target,entity_key}',
                    mapping.raw_payload::jsonb #>> '{target,entityKey}'
                ) AS raw_target_class,
                coalesce(
                    mapping.raw_payload::jsonb #>> '{target,attribute_name}',
                    mapping.raw_payload::jsonb #>> '{target,attributeName}',
                    mapping.raw_payload::jsonb #>> '{target,attr_key}',
                    mapping.raw_payload::jsonb #>> '{target,attributeKey}'
                ) AS raw_target_attribute,
                coalesce(
                    mapping.raw_payload::jsonb #>> '{target,target_type_final}',
                    mapping.raw_payload::jsonb #>> '{target,targetTypeFinal}'
                ) AS raw_target_type,
                latest.id AS rule_version_id,
                latest.mapping_type AS rule_mapping_type,
                EXISTS (
                    SELECT 1
                    FROM ontology_mapping_rule_nodes AS node
                    WHERE node.rule_version_id = latest.id
                      AND lower(coalesce(node.node_subtype, '')) = 'llm_structuring'
                      AND node.enabled IS NOT FALSE
                ) AS rule_has_llm,
                (
                    SELECT node.params
                    FROM ontology_mapping_rule_nodes AS node
                    WHERE node.rule_version_id = latest.id
                      AND lower(coalesce(node.node_subtype, '')) = 'llm_structuring'
                      AND node.enabled IS NOT FALSE
                    ORDER BY node.order_index, node.id
                    LIMIT 1
                ) AS llm_rule_params
            FROM ontology_field_mappings AS mapping
            LEFT JOIN ontology_entities AS entity ON entity.id = mapping.entity_id
            LEFT JOIN ontology_attributes AS attribute ON attribute.id = mapping.attribute_id
            LEFT JOIN LATERAL (
                SELECT version.id, version.version_no, version.mapping_type
                FROM ontology_mapping_rule_versions AS version
                WHERE version.project_id = mapping.project_id
                  AND version.ontology_id = mapping.ontology_id
                  AND version.mapping_definition_id = mapping.mapping_key
                  AND version.status IN ('ready', 'published')
                ORDER BY version.version_no DESC, version.id DESC
                LIMIT 1
            ) AS latest ON TRUE
            WHERE lower(coalesce(mapping.mapping_type, 'direct')) = 'llm_structuring'
               OR jsonb_typeof(mapping.raw_payload::jsonb -> 'semantic_extraction_profile') = 'object'
               OR latest.id IS NOT NULL
            ORDER BY mapping.id
            """
        )
    ).mappings().all()

    mapping_table = sa.table(
        "ontology_field_mappings",
        sa.column("id", sa.Integer()),
        sa.column("mapping_type", sa.String()),
        sa.column("raw_payload", sa.JSON()),
    )
    for result in rows:
        row = dict(result)
        try:
            mapping_type, raw_payload = _upgraded_mapping_payload(row)
        except LegacyProfileUpgradeError as exc:
            logger.warning(
                "Skipping non-deterministic legacy LLM mapping profile upgrade: "
                "mapping_id=%s mapping_key=%s reason=%s",
                row.get("id"),
                row.get("mapping_key"),
                exc,
            )
            continue
        if mapping_type == row.get("mapping_type") and raw_payload == row.get("raw_payload"):
            continue
        bind.execute(
            mapping_table.update()
            .where(mapping_table.c.id == row["id"])
            .values(mapping_type=mapping_type, raw_payload=raw_payload)
        )

def downgrade() -> None:
    raise RuntimeError(
        "20260728_llm_mapping_profiles is irreversible because legacy profile fields "
        "are removed after being converted to the canonical v3.1 contract"
    )
