"""Deterministic ontology modeling write executors."""
from __future__ import annotations
import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.schemas.field_mapping import mapping_disposition
from services.tools.adapters.ontology._context import ToolContext


class SaveOntologyFieldMappingsArgs(BaseModel):
    """save_ontology_field_mappings 参数。"""
    model_config = ConfigDict(extra="forbid")

    field_mappings: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description=(
            "源字段到本体属性的映射。semantic_mapping.mapping_type 必须与转换语义匹配："
            "字符串/数值类型转换用 type_cast，日期用 date_format，身份用 identity；"
            "expression/compute 只支持变量、数字和基础四则运算，不支持 CAST/CASE 等 SQL。"
        ),
    )
    ignored_fields: Optional[List[Dict[str, Any]]] = Field(default=None, description="有理由忽略的源字段")
    unresolved_fields: Optional[List[Dict[str, Any]]] = Field(default=None, description="尚未解决的源字段")
    mapping_report: Optional[Dict[str, Any]] = Field(default=None, description="字段覆盖和映射决策报告")
    scope_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)


class CheckOntologyFieldCoverageArgs(BaseModel):
    """check_ontology_field_coverage 参数。"""
    datasource_id: Optional[int] = Field(default=None, description="可选数据源 ID")
    table_names: Optional[List[str]] = Field(default=None, description="可选表名范围")
    field_mappings: Optional[List[Dict[str, Any]]] = Field(default=None, description="待检查字段映射")
    ignored_fields: Optional[List[Dict[str, Any]]] = Field(default=None, description="有理由忽略的字段")
    unresolved_fields: Optional[List[Dict[str, Any]]] = Field(default=None, description="已知未解决字段")


def _field_ref(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    table = str(
        item.get("source_table")
        or item.get("sourceTable")
        or item.get("source_table_name")
        or item.get("table_name")
        or item.get("table")
        or source.get("table")
        or source.get("table_name")
        or source.get("source_table")
        or ""
    ).strip()
    field = str(
        item.get("source_field")
        or item.get("sourceField")
        or item.get("source_column")
        or item.get("sourceColumn")
        or item.get("field_name")
        or item.get("column_name")
        or item.get("column")
        or item.get("field")
        or source.get("field")
        or source.get("field_name")
        or source.get("column")
        or source.get("column_name")
        or source.get("source_field")
        or ""
    ).strip()
    if not field and "." in table:
        return table.lower()
    return f"{table}.{field}".lower() if table and field else field.lower()


def _field_refs(item: Any) -> set[str]:
    refs = {_field_ref(item)}
    if isinstance(item, dict):
        for source in item.get("source_fields") or item.get("sourceFields") or []:
            refs.add(_field_ref(source))
    return {ref for ref in refs if ref}


def _nested_dict(item: Dict[str, Any], key: str) -> Dict[str, Any]:
    value = item.get(key)
    return value if isinstance(value, dict) else {}


def _first_non_empty(*values: Any) -> str:
    for value in values:
        if value is None:
            continue
        if isinstance(value, (int, float)):
            return str(value)
        text = str(value).strip()
        if text:
            return text
    return ""


def _mapping_confidence(item: Dict[str, Any]) -> float:
    semantic = _nested_dict(item, "semantic_mapping")
    raw = item.get("confidence") if item.get("confidence") is not None else semantic.get("confidence")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if value > 1:
        value = value / 100
    return max(0.0, min(1.0, value))


def _validate_llm_structuring_profile(
    profile: Any,
    *,
    target_class: str = "",
    target_attribute: str = "",
) -> List[Dict[str, Any]]:
    """Validate the persisted semantic extraction contract without inventing defaults."""

    if not isinstance(profile, dict) or not profile:
        return [
            {
                "path": "semantic_extraction_profile",
                "message": "llm_structuring 映射必须提供完整 semantic_extraction_profile。",
            }
        ]

    from app.schemas.field_mapping import SemanticExtractionProfile

    try:
        validated = SemanticExtractionProfile.model_validate(profile)
    except ValidationError as exc:
        return [
            {
                "path": ".".join(str(part) for part in error.get("loc") or ()),
                "message": str(error.get("msg") or "文本结构化画像不完整"),
            }
            for error in exc.errors()
        ]

    issues: List[Dict[str, Any]] = []
    # 身份比较必须与建模层同口径：画像里的 target_class/attribute 可能是 class_name 或
    # camelCase 风格，本体侧是 snake_case，只 casefold 会把同一身份判成不一致
    # （形如「output_contract.target_class 必须与字段映射目标对象一致」的假报错）。
    from services.technical_naming import identity_key

    expected_class = identity_key(target_class)
    contract_class = identity_key(validated.output_contract.target_class)
    if expected_class and contract_class != expected_class:
        issues.append(
            {
                "path": "semantic_extraction_profile.output_contract.target_class",
                "message": "output_contract.target_class 必须与字段映射目标对象一致。",
            }
        )
    expected_attribute = identity_key(target_attribute)
    output_attributes = [
        identity_key(field.attribute)
        for field in validated.output_contract.fields
        if str(field.attribute or "").strip()
    ]
    if expected_attribute and output_attributes != [expected_attribute]:
        issues.append(
            {
                "path": "semantic_extraction_profile.output_contract.fields",
                "message": "文本结构化输出契约必须且只能声明当前字段映射目标属性。",
            }
        )
    return issues


# 常见误写 → 规范字段名。2026-10-20 真机：模型连续 3 次用 attribute_id/entity_id、
# attribute_key/entity_key、attribute/class 尝试字段映射 target，工具只回「包含非标准字段」
# 不告诉正确字段名，白烧 3 轮。这里把「该改哪个名」直接写进报错，并附规范示例。
_NONCANONICAL_FIELD_HINTS = {
    "attribute_id": "attribute_name",
    "attribute_key": "attribute_name",
    "attribute": "attribute_name",
    "attr_name": "attribute_name",
    "attributename": "attribute_name",
    "attributeName": "attribute_name",
    "class_id": "class_name",
    "class_key": "class_name",
    "class": "class_name",
    "classname": "class_name",
    "className": "class_name",
    "entity_id": "class_name",
    "entity_key": "class_name",
    "entity": "class_name",
    "entity_name": "class_name",
    "object_name": "class_name",
    "domain": "domain_name",
    "semantic": "semantic_mapping",
}


def _noncanonical_field_error(
    path: str,
    unsupported: List[str] | Tuple[str, ...],
    allowed: Any,
    *,
    example: Dict[str, Any] | None = None,
) -> ValueError:
    """构造可行动的「非标准字段」报错：列出非法名、允许名、改法与规范示例。"""

    names = [str(item) for item in unsupported]
    hints = [
        f"{name} → {_NONCANONICAL_FIELD_HINTS[name]}"
        for name in names
        if name in _NONCANONICAL_FIELD_HINTS
    ]
    parts = [
        f"{path} 包含非标准字段：{', '.join(names)}。",
        f"允许的字段：{', '.join(sorted(str(item) for item in allowed))}。",
    ]
    if hints:
        parts.append("改法：" + "；".join(hints) + "。")
    if example:
        parts.append("示例：" + json.dumps(example, ensure_ascii=False) + "。")
    return ValueError("".join(parts))


def _require_canonical_mapping_input(item: Dict[str, Any]) -> None:
    """Reject legacy aliases before field mapping persistence."""

    source = item.get("source")
    target = item.get("target")
    semantic = item.get("semantic_mapping")
    if not all(isinstance(value, dict) for value in (source, target, semantic)):
        raise ValueError(
            "字段映射必须使用 source/target/semantic_mapping 顶层规范对象。"
            "示例："
            + json.dumps(
                {
                    "source": {"datasource_id": 1, "table_name": "t", "field_name": "f"},
                    "target": {"class_name": "c", "attribute_name": "a"},
                    "semantic_mapping": {"mapping_type": "direct"},
                },
                ensure_ascii=False,
            )
        )

    allowed_top_level = {
        "id",
        "status",
        "source",
        "source_fields",
        "target",
        "semantic_mapping",
        "semantic_extraction_profile",
        "evidence_refs",
        "audit",
    }
    allowed_source = {
        "datasource_id",
        "datasource_type",
        "table_name",
        "field_name",
        "field_type",
        "field_comment",
    }
    allowed_target = {
        "domain_name",
        "class_name",
        "class_alias",
        "attribute_name",
        "attribute_alias",
        "target_type_draft",
        "target_type_final",
    }
    allowed_semantic = {
        "mapping_type",
        "confidence",
        "is_manual",
        "reasoning_summary",
        "source_lineage_type",
        "transform_description",
        # 确定性编译结构化参数（与 SemanticMapping schema 同口径）：enum_map/lookup_map/
        # expression/regex_extract/split/concat/merge/coalesce 在字段映射阶段落盘，
        # 规则编译阶段确定性消费。缺了会被工具适配器拒绝，复杂规则永远编译不出来。
        "enum_mappings",
        "output_kind",
        "steps",
        "classification",
        "lookup",
        "expression",
        "pattern",
        "json_path",
        "as_json",
        "group",
        "separator",
        "index",
        "fields",
        "default",
        "input_format",
        "output_format",
        "empty_values",
    }

    checks = (
        ("字段映射", item, allowed_top_level),
        ("source", source, allowed_source),
        ("target", target, allowed_target),
        ("semantic_mapping", semantic, allowed_semantic),
    )
    examples = {
        "字段映射": {
            "source": {"datasource_id": 1, "table_name": "t", "field_name": "f"},
            "target": {
                "domain_name": "客户域",
                "class_name": "customer",
                "attribute_name": "customer_name",
            },
            "semantic_mapping": {"mapping_type": "direct", "confidence": 1.0},
        },
        "source": {"datasource_id": 1, "table_name": "t", "field_name": "f"},
        "target": {
            "domain_name": "客户域",
            "class_name": "customer",
            "attribute_name": "customer_name",
        },
        "semantic_mapping": {"mapping_type": "direct", "confidence": 1.0},
    }
    for path, payload, allowed in checks:
        unsupported = sorted(set(payload) - allowed)
        if unsupported:
            raise _noncanonical_field_error(path, unsupported, allowed, example=examples.get(path))

    source_fields = item.get("source_fields") or []
    if not isinstance(source_fields, list):
        raise ValueError("source_fields 必须是规范对象数组")
    for index, source_field in enumerate(source_fields):
        if not isinstance(source_field, dict):
            raise ValueError(f"source_fields[{index}] 必须是规范对象")
        unsupported = sorted(set(source_field) - allowed_source)
        if unsupported:
            raise _noncanonical_field_error(
                f"source_fields[{index}]",
                unsupported,
                allowed_source,
                example={"datasource_id": 1, "table_name": "t", "field_name": "f"},
            )

    missing = []
    if not source.get("datasource_id"):
        missing.append("source.datasource_id")
    if not str(source.get("table_name") or "").strip():
        missing.append("source.table_name")
    if not str(source.get("field_name") or "").strip():
        missing.append("source.field_name")
    if not str(target.get("class_name") or "").strip():
        missing.append("target.class_name")
    if not str(target.get("attribute_name") or "").strip():
        missing.append("target.attribute_name")
    if not str(semantic.get("mapping_type") or "").strip():
        missing.append("semantic_mapping.mapping_type")
    if missing:
        raise ValueError(f"字段映射缺少标准字段：{', '.join(missing)}")


def _normalize_mapping_definition(item: Dict[str, Any], *, project_id: int) -> Dict[str, Any]:
    del project_id
    if not isinstance(item, dict):
        raise ValueError("字段映射必须是规范对象")
    _require_canonical_mapping_input(item)

    source = _nested_dict(item, "source")
    target = _nested_dict(item, "target")
    semantic = _nested_dict(item, "semantic_mapping")
    source_fields = list(item.get("source_fields") or [])
    source_table = str(source.get("table_name") or "").strip()
    source_field = str(source.get("field_name") or "").strip()
    target_class = str(target.get("class_name") or "").strip()
    target_attribute = str(target.get("attribute_name") or "").strip()
    datasource_id = int(source["datasource_id"])
    mapping_type = str(semantic.get("mapping_type") or "").strip().lower()
    from services.mapping_expression_contract import expression_contract_error

    expression_error = expression_contract_error(
        semantic.get("expression"),
        mapping_type=mapping_type,
    )
    if expression_error:
        raise ValueError(expression_error)
    semantic_extraction_profile = item.get("semantic_extraction_profile")
    if semantic_extraction_profile is not None and not isinstance(semantic_extraction_profile, dict):
        raise ValueError("semantic_extraction_profile 必须是符合字段映射 Schema 的规范对象。")
    definition_id = _first_non_empty(
        item.get("id"),
        f"map_ds{datasource_id}_{source_table}_{source_field}_{target_class}_{target_attribute}",
    )
    safe_id = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in definition_id)
    if len(safe_id) > 255:
        if str(item.get("id") or "").strip():
            raise ValueError("字段映射 id 不能超过 255 个字符")
        digest = hashlib.sha256(safe_id.encode("utf-8")).hexdigest()[:16]
        safe_id = f"{safe_id[:238]}_{digest}"
    disposition = mapping_disposition(item.get("status"))
    normalized = {
        "id": safe_id,
        "source": {
            "datasource_id": datasource_id,
            "datasource_type": _first_non_empty(source.get("datasource_type")) or None,
            "table_name": source_table,
            "field_name": source_field,
            "field_type": _first_non_empty(source.get("field_type")) or None,
            "field_comment": _first_non_empty(source.get("field_comment")) or None,
        },
        "source_fields": source_fields,
        "target": {
            "domain_name": _first_non_empty(target.get("domain_name")) or None,
            "class_name": target_class,
            "class_alias": _first_non_empty(target.get("class_alias")) or None,
            "attribute_name": target_attribute,
            "attribute_alias": _first_non_empty(target.get("attribute_alias")) or None,
            "target_type_draft": _first_non_empty(target.get("target_type_draft")) or None,
            "target_type_final": _first_non_empty(target.get("target_type_final")) or None,
        },
        "semantic_mapping": {
            "mapping_type": mapping_type,
            "confidence": _mapping_confidence({"semantic_mapping": semantic}),
            "is_manual": bool(semantic.get("is_manual") or False),
            "reasoning_summary": _first_non_empty(semantic.get("reasoning_summary")) or None,
            "source_lineage_type": _first_non_empty(semantic.get("source_lineage_type")) or None,
            "transform_description": _first_non_empty(semantic.get("transform_description")) or None,
            # 确定性编译结构化参数：enum_map/lookup_map/expression/regex_extract/split/
            # concat/merge/coalesce 在字段映射阶段落盘，规则编译阶段确定性消费。
            # 这里必须透传，否则工具适配器保存会把这些意向丢掉、自动编译只产出
            # 直连或拒绝（回归：字段映射保存后自动编译复杂规则失败）。
            "enum_mappings": semantic.get("enum_mappings"),
            "output_kind": semantic.get("output_kind"),
            "steps": semantic.get("steps"),
            "classification": semantic.get("classification"),
            "lookup": semantic.get("lookup"),
            "expression": _first_non_empty(semantic.get("expression")) or None,
            "pattern": _first_non_empty(semantic.get("pattern")) or None,
            "json_path": _first_non_empty(semantic.get("json_path")) or None,
            "as_json": bool(semantic.get("as_json")) or None,
            "group": semantic.get("group"),
            "separator": _first_non_empty(semantic.get("separator")) or None,
            "index": semantic.get("index"),
            "fields": semantic.get("fields"),
            "default": semantic.get("default"),
            "input_format": _first_non_empty(semantic.get("input_format")) or None,
            "output_format": _first_non_empty(semantic.get("output_format")) or None,
            "empty_values": _first_non_empty(semantic.get("empty_values")) or None,
        },
    }
    if disposition:
        normalized["status"] = disposition
    if semantic_extraction_profile is not None:
        normalized["semantic_extraction_profile"] = semantic_extraction_profile
    evidence_refs = item.get("evidence_refs")
    if evidence_refs is not None:
        if not isinstance(evidence_refs, list):
            raise ValueError("evidence_refs 必须是数组")
        normalized["evidence_refs"] = evidence_refs
    for optional_key in ("audit",):
        optional_value = item.get(optional_key)
        if optional_value is not None:
            normalized[optional_key] = optional_value
    return normalized


def _normalize_disposition_source(source: Any, *, path: str) -> Dict[str, Any]:
    if not isinstance(source, dict):
        raise ValueError(f"{path}.source 必须是规范对象")
    unsupported_source = sorted(set(source) - {
        "datasource_id", "datasource_type", "table_name", "field_name", "field_type", "field_comment",
    })
    if unsupported_source:
        raise _noncanonical_field_error(
            f"{path}.source",
            unsupported_source,
            {"datasource_id", "datasource_type", "table_name", "field_name", "field_type", "field_comment"},
            example={"datasource_id": 1, "table_name": "t", "field_name": "f"},
        )
    try:
        datasource_id = int(source.get("datasource_id") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{path}.source.datasource_id 必须是正整数") from exc
    source_table = str(source.get("table_name") or "").strip()
    source_field = str(source.get("field_name") or "").strip()
    if datasource_id <= 0 or not source_table or not source_field:
        raise ValueError(f"{path}.source 必须提供 datasource_id/table_name/field_name")
    return {
        "datasource_id": datasource_id,
        "datasource_type": _first_non_empty(source.get("datasource_type")) or None,
        "table_name": source_table,
        "field_name": source_field,
        "field_type": _first_non_empty(source.get("field_type")) or None,
        "field_comment": _first_non_empty(source.get("field_comment")) or None,
    }


def _normalize_disposition_target(target: Any, *, path: str, required: bool) -> Dict[str, Any]:
    if target is None and not required:
        return {"class_name": "", "attribute_name": ""}
    if target is None and required:
        raise ValueError(f"{path} 必须提供 target.class_name/attribute_name")
    if not isinstance(target, dict):
        raise ValueError(f"{path}.target 必须是规范对象")
    allowed_target = {
        "domain_name", "class_name", "class_alias", "attribute_name", "attribute_alias",
        "target_type_draft", "target_type_final",
    }
    unsupported_target = sorted(set(target) - allowed_target)
    if unsupported_target:
        raise _noncanonical_field_error(
            f"{path}.target",
            unsupported_target,
            allowed_target,
            example={
                "domain_name": "客户域",
                "class_name": "customer",
                "attribute_name": "customer_name",
            },
        )
    class_name = str(target.get("class_name") or "").strip()
    attribute_name = str(target.get("attribute_name") or "").strip()
    if required and (not class_name or not attribute_name):
        raise ValueError(f"{path} 必须提供 target.class_name/attribute_name")
    if not required and bool(class_name) != bool(attribute_name):
        raise ValueError(f"{path}.target 同时提供 class_name 和 attribute_name，或两者都不提供")
    return {
        "domain_name": _first_non_empty(target.get("domain_name")) or None,
        "class_name": class_name,
        "class_alias": _first_non_empty(target.get("class_alias")) or None,
        "attribute_name": attribute_name,
        "attribute_alias": _first_non_empty(target.get("attribute_alias")) or None,
        "target_type_draft": _first_non_empty(target.get("target_type_draft")) or None,
        "target_type_final": _first_non_empty(target.get("target_type_final")) or None,
    }


def _normalize_ignored_field(item: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(item, dict) or set(item) - {"source", "target", "reason", "evidence_refs", "audit"}:
        raise ValueError("ignored_fields 只接受 source/target/reason/evidence_refs/audit")
    source = _normalize_disposition_source(item.get("source"), path="ignored_fields[]")
    # ignored 是字段级处置：无本体对象的纯技术字段不传 target（不要求先造对象或
    # enabled=false 属性）；属于真实业务对象且仅不对外发布的字段才传 target。
    target = _normalize_disposition_target(
        item.get("target"),
        path="ignored_fields[]",
        required=False,
    )
    reason = str(item.get("reason") or "").strip()
    if not reason:
        raise ValueError("ignored_fields 必须提供 reason")
    safe_id = "".join(
        ch if ch.isalnum() or ch in {"_", "-"} else "_"
        for ch in f"ignore_ds{source['datasource_id']}_{source['table_name']}_{source['field_name']}"
    )
    return {
        "id": safe_id,
        "status": "ignored",
        "source": source,
        "source_fields": [],
        "target": target,
        "semantic_mapping": {
            "mapping_type": "field_ignore",
            "confidence": 1.0,
            "is_manual": True,
            "reasoning_summary": reason,
            "transform_description": "该源字段已明确标记为忽略，不进入可执行映射规则。",
        },
        "evidence_refs": list(item.get("evidence_refs") or []),
        **({"audit": item["audit"]} if isinstance(item.get("audit"), dict) else {}),
    }


def _normalize_unresolved_field(
    item: Dict[str, Any]
) -> Dict[str, Any]:
    """Persist an unresolved source field as a first-class coverage fact."""
    if not isinstance(item, dict) or set(item) - {"source", "target", "reason", "evidence_refs", "audit"}:
        raise ValueError("unresolved_fields 只接受 source/target/reason/evidence_refs/audit")
    source = _normalize_disposition_source(item.get("source"), path="unresolved_fields[]")
    target = _normalize_disposition_target(
        item.get("target"),
        path="unresolved_fields[]",
        required=False,
    )
    reason = str(item.get("reason") or "").strip()
    if not reason:
        raise ValueError("unresolved_fields 必须提供 reason")
    safe_id = "".join(
        ch if ch.isalnum() or ch in {"_", "-"} else "_"
        for ch in (
            f"unresolved_ds{source.get('datasource_id')}_"
            f"{source.get('table_name')}_{source.get('field_name')}"
        )
    )
    return {
        "id": safe_id,
        "status": "unresolved",
        "source": source,
        "source_fields": [],
        "target": target,
        "semantic_mapping": {
            "mapping_type": "field_unresolved",
            "confidence": _mapping_confidence(item),
            "is_manual": True,
            "reasoning_summary": reason,
            "transform_description": "该字段暂未确认目标或语义，不进入可执行映射规则。",
        },
        "evidence_refs": list(item.get("evidence_refs") or []),
        **({"audit": item["audit"]} if isinstance(item.get("audit"), dict) else {}),
    }


async def _save_unified_mapping_definitions(
    ctx: ToolContext,
    field_mappings: List[Dict[str, Any]],
    *,
    remove_keys: list[str] | None = None,
    remove_reason: str = "",
) -> Tuple[List[Dict[str, Any]], int]:
    from sqlalchemy import func, select

    from app.models import OntologyFieldMapping
    from app.schemas.field_mapping import MappingDefinition
    from app.services.ontology_mapping_service import ontology_mapping_service
    from services.ontology_repository import OntologyRepository

    ontology_id = (ctx.extra or {}).get("ontology_id") or (ctx.extra or {}).get("model_id")
    normalized_items: List[Dict[str, Any]] = []
    for item in field_mappings:
        if (
            isinstance(item, dict)
            and str(item.get("status") or "").lower() in {"ignored", "unresolved"}
            and isinstance(item.get("source"), dict)
            and isinstance(item.get("target"), dict)
        ):
            normalized = item
        else:
            normalized = _normalize_mapping_definition(item, project_id=int(ctx.project_id))
        if normalized:
            normalized_items.append(normalized)
    definitions = [MappingDefinition(**item) for item in normalized_items]
    repo = OntologyRepository(ctx.db_session)
    if remove_keys:
        model = await repo.get_model(project_id=int(ctx.project_id), ontology_id=ontology_id)
        if model is None:
            raise ValueError("当前项目不存在指定本体")
        result = await ontology_mapping_service.replace_mapping_definitions(
            ctx.db_session, int(ctx.project_id), int(model.id), definitions, remove_keys,
            reason=remove_reason, updated_by="harness_agent",
        )
        saved = result["mapping_definitions"]
    else:
        saved = await ontology_mapping_service.save_mapping_definitions(
            ctx.db_session, int(ctx.project_id), definitions,
            updated_by="harness_agent", ontology_id=ontology_id,
        )
    model = await repo.get_model(
        project_id=int(ctx.project_id),
        ontology_id=int(ontology_id) if ontology_id is not None else None,
    )
    total = 0
    if model is not None:
        total = int(
            (
                await ctx.db_session.execute(
                    select(func.count())
                    .select_from(OntologyFieldMapping)
                    .where(
                        OntologyFieldMapping.project_id == int(ctx.project_id),
                        OntologyFieldMapping.ontology_id == int(model.id),
                    )
                )
            ).scalar_one()
            or 0
        )
    return [item.model_dump(exclude_none=True) for item in saved], total


def _mapping_definition_summary(item: Dict[str, Any]) -> Dict[str, Any]:
    source = _nested_dict(item, "source")
    target = _nested_dict(item, "target")
    semantic = _nested_dict(item, "semantic_mapping")
    summary = {
        "mapping_definition_id": str(item.get("id") or item.get("mapping_key") or "").strip(),
        "source": {
            "datasource_id": source.get("datasource_id"),
            "table_name": str(source.get("table_name") or source.get("table") or "").strip(),
            "field_name": str(source.get("field_name") or source.get("field") or "").strip(),
        },
        "target": {
            "entity_key": str(target.get("class_name") or target.get("entity_key") or "").strip(),
            "attribute_key": str(target.get("attribute_name") or target.get("attr_key") or "").strip(),
        },
        "mapping_type": str(semantic.get("mapping_type") or item.get("mapping_type") or "direct").strip().lower(),
    }
    disposition = mapping_disposition(item.get("status"))
    if disposition:
        summary["status"] = disposition
    return summary


async def execute_save_ontology_field_mappings(
    args: SaveOntologyFieldMappingsArgs,
    ctx: ToolContext,
    *,
    remove_keys: list[str] | None = None,
    remove_reason: str = "",
) -> Dict[str, Any]:
    """保存 Agent 产出的字段映射事实到结构化映射事实源。"""
    field_mappings = args.field_mappings or []
    ignored_fields = args.ignored_fields or []
    unresolved_fields = args.unresolved_fields or []
    if not isinstance(field_mappings, list):
        return {
            "success": False,
            "error": "field_mappings 必须是数组。",
        }
    normalized_field_mappings: List[Dict[str, Any]] = []
    mapping_contract_issues: List[Dict[str, Any]] = []
    # 字段映射「中文表名/table_ref → 物理表名」归一化统一在保存层
    # ``ontology_mapping_service.save_mapping_definitions`` 做（覆盖 Harness 工具、
    # 规则画布 profile、HTTP upsert 等所有写入入口）；这里不再重复归一化。
    for index, raw in enumerate(field_mappings):
        try:
            normalized = _normalize_mapping_definition(
                raw, project_id=int(ctx.project_id)
            )
        except ValueError as exc:
            mapping_contract_issues.append(
                {
                    "index": index,
                    "code": "invalid_mapping_definition_contract",
                    "message": str(exc),
                }
            )
            continue
        if not normalized:
            continue
        semantic = normalized.get("semantic_mapping") if isinstance(normalized.get("semantic_mapping"), dict) else {}
        mapping_type = str(semantic.get("mapping_type") or "direct").strip().lower()
        profile = normalized.get("semantic_extraction_profile")
        target = normalized.get("target") if isinstance(normalized.get("target"), dict) else {}
        steps = semantic.get("steps") or []
        compound_extraction = (mapping_type == "compound" and isinstance(steps, list) and bool(steps)
                               and isinstance(steps[0], dict) and steps[0].get("type") == "llm_structuring")
        if mapping_type == "llm_structuring" or compound_extraction:
            for issue in _validate_llm_structuring_profile(
                profile,
                target_class=str(target.get("class_name") or ""),
                target_attribute=str(target.get("attribute_name") or ""),
            ):
                mapping_contract_issues.append(
                    {
                        "index": index,
                        "code": "invalid_llm_structuring_contract",
                        **issue,
                    }
                )
        elif profile:
            mapping_contract_issues.append(
                {
                    "index": index,
                    "code": "llm_structuring_mapping_type_required",
                    "path": "semantic_mapping.mapping_type",
                    "message": "提供 semantic_extraction_profile 时必须显式声明 mapping_type=llm_structuring。",
                }
            )
        normalized_field_mappings.append(normalized)
    if mapping_contract_issues:
        issue_messages = [
            str(item.get("message") or "").strip()
            for item in mapping_contract_issues[:6]
            if isinstance(item, dict) and str(item.get("message") or "").strip()
        ]
        error_message = "字段映射契约不符合规范，未写入结构化映射事实源。"
        if issue_messages:
            error_message += "具体问题：" + "；".join(issue_messages) + "。请逐条修正后重试。"
        return {
            "success": False,
            "status": "validation_failed",
            "error": error_message,
            "validation_issues": mapping_contract_issues,
            "mapping_definitions": [],
        }
    try:
        normalized_ignored = [_normalize_ignored_field(raw) for raw in ignored_fields]
        normalized_unresolved = [_normalize_unresolved_field(raw) for raw in unresolved_fields]
    except ValueError as exc:
        return {
            "success": False,
            "status": "validation_failed",
            "error": str(exc),
            "mapping_definitions": [],
        }
    normalized_definitions = [
        *normalized_field_mappings,
        *normalized_ignored,
        *normalized_unresolved,
    ]
    if field_mappings and not normalized_field_mappings:
        return {
            "success": False,
            "status": "failed",
            "error": "字段映射缺少可识别的源表、源字段、目标对象或目标属性，未写入结构化映射事实源。",
            "field_mappings": field_mappings,
            "mapping_definitions": [],
        }
    try:
        mapping_definitions, mapping_definition_count = await _save_unified_mapping_definitions(
            ctx,
            normalized_definitions,
            **({"remove_keys": remove_keys, "remove_reason": remove_reason} if remove_keys else {}),
        )
    except Exception as exc:
        from services.ontology_repository import FieldMappingContractError

        if not isinstance(exc, FieldMappingContractError):
            raise
        invalid_source_fields = [
            item
            for item in exc.issues
            if str(item.get("code") or "").startswith("invalid_source_")
        ]
        # 把逐条问题直接写进 error 文案：批量整批拒绝时模型只读 error 字段，
        # 不带定位信息的笼统错误会让 Agent 反复盲目重试同一次保存
        issue_lines = []
        for item in (exc.issues or [])[:6]:
            if not isinstance(item, dict):
                continue
            location = ".".join(
                str(item.get(key) or "").strip(".")
                for key in ("table_name", "field_name")
                if str(item.get(key) or "").strip()
            ) or str(item.get("mapping_key") or "").strip() or "未知映射"
            target = ".".join(
                str(item.get(key) or "").strip(".")
                for key in ("target_class", "target_attribute")
                if str(item.get(key) or "").strip()
            )
            message = str(item.get("message") or "").strip()
            line = f"{location}"
            if target:
                line += f" → {target}"
            if message:
                line += f"：{message}"
            issue_lines.append(line)
        extra = f"；等共 {len(exc.issues)} 条" if len(exc.issues or []) > 6 else ""
        error_message = "字段映射未通过本体目标与数据源 Schema 校验，整批未写入。"
        if issue_lines:
            error_message += "具体问题：" + "；".join(issue_lines) + extra + "。请逐条修正后重试。"
        return {
            "success": False,
            "status": "validation_failed",
            "error": error_message,
            "field_mappings": field_mappings,
            "mapping_definitions": [],
            "error_code": "invalid_field_mapping_contract",
            "outcome": "not_applied",
            "validation_issues": exc.issues,
            "invalid_source_fields": invalid_source_fields,
        }
    saved_mapping_summaries = [_mapping_definition_summary(item) for item in normalized_definitions]

    result_payload = {
        "success": True,
        "status": "completed",
        "message": (
            "字段映射已写入结构化映射事实源；"
            "规则画布和可执行映射规则会在映射规则阶段生成。"
        ),
        # 明确区分“字段映射已保存”和“可执行规则已生成”：Agent 不应因为回读
        # mapping_rules_ready=false 就改写 mapping_type 或改用 SQL expression 绕过规则阶段。
        "mapping_only_saved": True,
        "rules_generated": False,
        "next_action": "调用 batch_compile_mapping_rules 为本次字段映射生成可执行规则，再按返回的阻断/验证清单处理。",
        "refresh_events": ["refresh_mapping", "refresh_ontology"],
        "submitted_mapping_count": len(normalized_definitions),
        "saved_mapping_count": len(normalized_definitions),
        "mapping_definition_count": mapping_definition_count,
        "rule_generation": {
            "status": "deferred",
            "reason": "字段映射保存阶段不生成可执行映射规则",
            "next_step": (
                "进入映射规则阶段：可确定性编译的字段映射（simple 类型，以及结构化参数"
                "已落盘的复杂类型与 llm_structuring）调用 batch_compile_mapping_rules；"
                "结构化参数缺失或需要自定义复杂逻辑时调用 generate_mapping_rule_canvas。"
                "规则画布保存为已就绪或已发布状态时系统会自动编译可执行映射规则。"
            ),
        },
    }
    result_payload["field_mappings"] = saved_mapping_summaries
    result_payload["mapping_definitions"] = saved_mapping_summaries
    result_payload["invalid_source_fields"] = []
    result_payload["ignored_fields"] = ignored_fields
    result_payload["unresolved_fields"] = [
        _mapping_definition_summary(item) for item in normalized_unresolved
    ]
    result_payload["mapping_report"] = args.mapping_report or {}
    result_payload["display"] = {
        "title": "保存字段映射",
        "summary": f"本次保存 {len(normalized_definitions)} 条字段处置事实，当前共 {mapping_definition_count} 条；{len(normalized_ignored)} 个忽略字段、{len(normalized_unresolved)} 个未解决字段",
        "highlights": [
            f"本次 {len(normalized_definitions)} 条",
            f"总计 {mapping_definition_count} 条",
            f"{len(normalized_ignored)} 个忽略",
            f"{len(normalized_unresolved)} 个未解决",
        ],
        "metrics": {
            "submitted_mapping_count": len(normalized_definitions),
            "mapped_field_count": sum(
                1
                for item in normalized_definitions
                if mapping_disposition(item.get("status")) is None
            ),
            "mapping_definition_count": mapping_definition_count,
            "ignored_field_count": len(normalized_ignored),
            "unresolved_field_count": len(normalized_unresolved),
            "invalid_source_field_count": 0,
        },
        "action_links": [{"label": "查看本体模型", "type": "navigate", "route": {"path": "/ontology-modeling"}}],
    }
    result_payload["display"]["action_links"].append({
        "label": "进入映射规则",
        "type": "navigate",
        "target": "mapping_rules_view",
    })
    return result_payload


async def execute_check_ontology_field_coverage(
    args: CheckOntologyFieldCoverageArgs,
    ctx: ToolContext,
) -> Dict[str, Any]:
    """确定性检查源字段是否已映射、忽略或标记未解决。"""
    from app.models import DataSource, OntologyAttribute, OntologyEntity, TableSchema
    from services.ontology_repository import OntologyRepository
    from sqlalchemy import select

    ontology_id = (ctx.extra or {}).get("ontology_id") or (ctx.extra or {}).get("model_id")
    if ontology_id is None:
        current_model = await OntologyRepository(ctx.db_session).get_model(
            project_id=int(ctx.project_id)
        )
        ontology_id = current_model.id if current_model is not None else None
    use_persisted_scope = (
        args.field_mappings is None
        and not args.ignored_fields
        and not args.unresolved_fields
        and not args.datasource_id
        and not args.table_names
        and ontology_id
    )
    if use_persisted_scope:
        from services.ontology_workbench_coverage import (
            build_workbench_coverage_summary,
            coverage_completion_state,
        )

        summary = await build_workbench_coverage_summary(
            ctx.db_session,
            project_id=int(ctx.project_id),
            ontology_id=int(ontology_id),
        )
        source_coverage = summary.get("source_coverage") or {}
        total = int(source_coverage.get("total_field_count") or 0)
        mapped = int(source_coverage.get("mapped_field_count") or 0)
        ignored = int(source_coverage.get("ignored_field_count") or 0)
        hidden = int(source_coverage.get("hidden_field_count") or 0)
        modeled = int(source_coverage.get("modeled_field_count") or (mapped + hidden))
        unresolved = int(source_coverage.get("unresolved_field_count") or 0)
        handled = int(source_coverage.get("handled_field_count") or (modeled + unresolved))
        # 统一口径：已忽略/待确认是已处置状态，未映射缺口只统计真正未处理的字段。
        unhandled = int(source_coverage.get("unhandled_field_count") or max(total - handled, 0))
        missing = unhandled
        completion = coverage_completion_state(
            total=total,
            modeled=modeled,
            handled=handled,
            ignored=ignored,
            hidden=hidden,
        )
        coverage_rate = completion["coverage_rate"]
        handled_rate = completion["handled_rate"]
        missing_fields = [
            {
                "datasource_id": item.get("datasource_id"),
                "table_name": item.get("table_name"),
                "field_name": item.get("field_name"),
                "field_ref": ".".join(filter(None, [item.get("table_name"), item.get("field_name")])),
                "data_type": item.get("field_type"),
            }
            for item in summary.get("coverage_gaps") or []
            if item.get("category") in {
                "源字段未处理",
            }
        ]
        unhandled_tables = list(summary.get("unhandled_table_coverage") or [])
        genuine_unresolved = int(source_coverage.get("genuine_unresolved_field_count") or 0)
        stale_resolved = int(source_coverage.get("stale_resolved_field_count") or 0)
        invalid_reason = source_coverage.get("invalid_reason")
        disposition_summary = source_coverage.get("disposition_summary") or {}
        synthetic_field_count = int((summary.get("source_inventory") or {}).get("synthetic_field_count") or 0)
        # 用户 2026-09-30（口径归一）：**把"属性维度"一并透出来**。
        # 背景：AI 只报「源字段覆盖率 100%」，而发布却被 `source_backed_attribute_without_field_mapping`
        # （"N 个属性尚未完成字段映射"）阻断 —— 因为两者是**不同维度**：源侧覆盖 ≠ 目标属性都有来源。
        # 门禁（build_manual_modeling_readiness）站在**属性维度**，所以这里把同一份 `attribute_coverage`
        # （由 build_workbench_coverage_summary 计算，与建模报告/字段覆盖面板同源）一起返回，
        # 让 AI 引用与门禁一致的数字，避免"报 100% 却发不出去"。
        attribute_coverage = summary.get("attribute_coverage") or {}
        attr_total = int(attribute_coverage.get("total_attribute_count") or 0)
        attr_mapped = int(attribute_coverage.get("mapped_attribute_count") or 0)
        attr_unmapped = int(attribute_coverage.get("unmapped_attribute_count") or 0)
        attr_required_unmapped = int(attribute_coverage.get("required_unmapped_count") or 0)
        # 已按「依据不足」落定到属性的处置：属性维度算已处置（发布门禁不再报缺映射），
        # 但要单列报出来，避免 AI 把它当成"已映射"或当成缺口（2026-10-12 口径归一）。
        attr_unresolved_disposed = int(attribute_coverage.get("unresolved_attribute_count") or 0)
        attr_rate = attribute_coverage.get("coverage_rate")
        # `attribute_coverage.coverage_rate` 是百分数（与 workbench coverage API 同源），
        # 本工具载荷里的 `coverage_rate` 是 0–1 小数；这里统一成小数再格式化，
        # 否则 `:.0%` 会把 100 渲染成「10000%」（历史显示 BUG）。
        attr_rate_fraction = (
            float(attr_rate) / 100.0 if isinstance(attr_rate, (int, float)) else None
        )
        return {
            "success": True,
            "valid": completion["valid"] and missing == 0 and unhandled == 0,
            "status": completion["status"],
            "coverage_source": "workbench_coverage_summary",
            "coverage_scope": "project",
            "project_wide": True,
            "project_id": ctx.project_id,
            "datasource_id": args.datasource_id,
            "ontology_id": int(ontology_id),
            # ── 源字段维度（诊断用；本身不参与发布门禁）──
            "dimension": "source_field",
            "total_field_count": total,
            "covered_field_count": modeled,
            "modeled_field_count": modeled,
            "handled_field_count": handled,
            "missing_field_count": missing,
            "unhandled_field_count": unhandled,
            "coverage_rate": coverage_rate,
            "handled_rate": handled_rate,
            # ── 属性维度（与发布门禁同源；AI 结算时应引用这一组）──
            "attribute_total_count": attr_total,
            "attribute_mapped_count": attr_mapped,
            "attribute_unmapped_count": attr_unmapped,
            "attribute_required_unmapped_count": attr_required_unmapped,
            "attribute_unresolved_disposed_count": attr_unresolved_disposed,
            "attribute_coverage_rate": attr_rate_fraction,
            "missing_fields": missing_fields,
            "unhandled_tables": unhandled_tables,
            "mapped_field_count": mapped,
            "ignored_field_count": ignored,
            "hidden_field_count": hidden,
            "unresolved_field_count": unresolved,
            "genuine_unresolved_field_count": genuine_unresolved,
            "stale_resolved_field_count": stale_resolved,
            "synthetic_field_count": synthetic_field_count,
            "invalid_reason": invalid_reason,
            "disposition_summary": disposition_summary,
            "display": {
                "title": "统一字段覆盖检查",
                "summary": (
                    "与建模报告、字段覆盖面板共用同一口径："
                    + (
                        "当前没有参与本体建模的结构化字段，该维度不适用，"
                        if coverage_rate is None
                        else f"已建模 {modeled}/{total}（覆盖率 {coverage_rate:.0%}），"
                    )
                    + f"忽略 {ignored}，待确认 {genuine_unresolved}，未处理 {unhandled}"
                    + (
                        f"，另有 {stale_resolved} 条历史僵尸行已被映射覆盖"
                        if stale_resolved
                        else ""
                    )
                    # 属性维度：与发布门禁同源，必须一起报，否则会出现"覆盖率很高却发不出去"
                    + (
                        (
                            f"；属性映射 {attr_mapped}/{attr_total}"
                            + (f"（{attr_rate_fraction:.0%}）" if attr_rate_fraction is not None else "")
                            + (f"，其中 {attr_required_unmapped} 个必填属性未映射" if attr_required_unmapped else "")
                            + (
                                f"，{attr_unresolved_disposed} 个属性已按依据不足处置（不计入未完成映射、不阻断发布）"
                                if attr_unresolved_disposed
                                else ""
                            )
                            + (
                                f"，{attr_unmapped} 个属性待补映射（发布门禁按此判定，请在规则画布补齐）"
                                if attr_unmapped
                                else ""
                            )
                        )
                        if attr_total
                        else ""
                    )
                ),
                "highlights": [
                    f"{modeled}/{total} 已建模" if total else "结构化字段覆盖不适用",
                    f"{ignored} 个忽略",
                    f"{genuine_unresolved} 个待确认",
                    f"{unhandled} 个未处理",
                    *( [f"属性映射 {attr_mapped}/{attr_total}"] if attr_total else [] ),
                    *( [f"{attr_unresolved_disposed} 个属性按依据不足处置"] if attr_total and attr_unresolved_disposed else [] ),
                    *( [f"{attr_unmapped} 个属性待补映射"] if attr_total and attr_unmapped else [] ),
                    *( [f"{stale_resolved} 条僵尸残留可自动清理"] if stale_resolved else [] ),
                ],
                "metrics": {
                    "total_field_count": total,
                    "covered_field_count": modeled,
                    "handled_field_count": handled,
                    "missing_field_count": missing,
                    "unhandled_field_count": unhandled,
                    "genuine_unresolved_field_count": genuine_unresolved,
                    "stale_resolved_field_count": stale_resolved,
                    "coverage_rate": coverage_rate,
                    "handled_rate": handled_rate,
                },
                "action_links": [],
            },
        }

    stmt = select(TableSchema).join(DataSource, TableSchema.data_source_id == DataSource.id).where(
        DataSource.project_id == int(ctx.project_id)
    )
    if args.datasource_id:
        stmt = stmt.where(TableSchema.data_source_id == int(args.datasource_id))
    if args.table_names:
        normalized_tables = [str(item).strip() for item in args.table_names if str(item).strip()]
        if normalized_tables:
            stmt = stmt.where(TableSchema.table_name.in_(normalized_tables))
    result = await ctx.db_session.execute(stmt)
    source_fields: list[dict[str, Any]] = []
    for schema in result.scalars().all():
        columns = schema.columns if isinstance(schema.columns, list) else []
        for column in columns:
            if not isinstance(column, dict):
                continue
            name = str(column.get("name") or column.get("field_name") or "").strip()
            if not name:
                continue
            source_fields.append(
                {
                    "datasource_id": schema.data_source_id,
                    "table_name": schema.table_name,
                    "field_name": name,
                    "field_ref": f"{schema.table_name}.{name}",
                    "data_type": column.get("type") or column.get("data_type"),
                }
            )

    field_mappings = args.field_mappings
    if field_mappings is None:
        mapping_data = await OntologyRepository(ctx.db_session).list_field_mappings(
            project_id=int(ctx.project_id),
            ontology_id=ontology_id,
        )
        field_mappings = mapping_data.get("mapping_definitions") or []

    persisted_ignored_refs = {
        ref
        for item in field_mappings or []
        if isinstance(item, dict)
        and str(item.get("status") or "").lower() == "ignored" and _field_ref(item)
        for ref in _field_refs(item)
    }
    persisted_unresolved_refs = {
        ref
        for item in field_mappings or []
        if isinstance(item, dict)
        and str(item.get("status") or "").lower() == "unresolved" and _field_ref(item)
        for ref in _field_refs(item)
    }
    mapped_refs = {
        ref
        for item in field_mappings or []
        if isinstance(item, dict)
        and mapping_disposition(item.get("status")) is None
        and not bool(item.get("scope_suppressed", False))
        and _field_ref(item)
        for ref in _field_refs(item)
    }
    ignored_items = [
        item
        for item in field_mappings or []
        if isinstance(item, dict) and str(item.get("status") or "").lower() == "ignored"
    ]
    ignored_items.extend(item for item in args.ignored_fields or [] if isinstance(item, dict))
    ignored_refs = persisted_ignored_refs | {
        ref for item in args.ignored_fields or [] for ref in _field_refs(item)
    }
    known_unresolved_refs = persisted_unresolved_refs | {
        ref for item in args.unresolved_fields or [] for ref in _field_refs(item)
    }

    hidden_attribute_ids: set[int] = set()
    hidden_target_keys: set[tuple[str, str]] = set()
    if ontology_id:
        attributes = (
            await ctx.db_session.execute(
                select(OntologyAttribute).where(OntologyAttribute.ontology_id == int(ontology_id))
            )
        ).scalars().all()
        entity_ids = {int(item.entity_id) for item in attributes if item.entity_id is not None}
        entities = (
            (
                await ctx.db_session.execute(
                    select(OntologyEntity).where(OntologyEntity.id.in_(entity_ids))
                )
            ).scalars().all()
            if entity_ids
            else []
        )
        entities_by_id = {int(item.id): item for item in entities}
        for attribute in attributes:
            if bool(getattr(attribute, "enabled", True)) or attribute.id is None:
                continue
            hidden_attribute_ids.add(int(attribute.id))
            entity = entities_by_id.get(int(attribute.entity_id))
            if entity is None:
                continue
            for entity_key in (entity.entity_key, entity.name_en, entity.name_zh):
                for attribute_key in (attribute.attr_key, attribute.name_en, attribute.name_zh):
                    if entity_key and attribute_key:
                        hidden_target_keys.add(
                            (str(entity_key).strip().lower(), str(attribute_key).strip().lower())
                        )

    def _targets_hidden_attribute(item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        for key in ("attribute_id", "attributeId"):
            value = item.get(key)
            if value not in (None, ""):
                try:
                    if int(value) in hidden_attribute_ids:
                        return True
                except (TypeError, ValueError):
                    pass
        target = item.get("target") if isinstance(item.get("target"), dict) else item
        entity_key = (
            target.get("class_name")
            or target.get("className")
            or target.get("entity_key")
            or target.get("entityKey")
        )
        attribute_key = (
            target.get("attribute_name")
            or target.get("attributeName")
            or target.get("attr_key")
            or target.get("attrKey")
        )
        return (
            str(entity_key or "").strip().lower(),
            str(attribute_key or "").strip().lower(),
        ) in hidden_target_keys

    hidden_refs = {
        ref
        for item in ignored_items
        if _targets_hidden_attribute(item)
        for ref in _field_refs(item)
    }
    modeled_refs = mapped_refs | hidden_refs | ignored_refs
    handled_refs = modeled_refs | known_unresolved_refs

    missing = [
        item
        for item in source_fields
        if str(item["field_ref"]).lower() not in modeled_refs
    ]
    unhandled = [
        item
        for item in source_fields
        if str(item["field_ref"]).lower() not in handled_refs
    ]
    total = len(source_fields)
    modeled = max(total - len(missing), 0)
    handled = max(total - len(unhandled), 0)
    coverage_rate = round(modeled / total, 4) if total else 1.0
    handled_rate = round(handled / total, 4) if total else 1.0
    source_ref_set = {str(item["field_ref"]).lower() for item in source_fields}
    coverage_scope = (
        "datasource"
        if args.datasource_id
        else "tables"
        if args.table_names
        else "provided_mappings"
    )
    return {
        "success": True,
        "valid": not missing and not unhandled,
        "coverage_source": "scoped_or_provided_arguments",
        "coverage_scope": coverage_scope,
        "project_wide": False,
        "project_id": ctx.project_id,
        "datasource_id": args.datasource_id,
        "total_field_count": total,
        "covered_field_count": modeled,
        "modeled_field_count": modeled,
        "handled_field_count": handled,
        "missing_field_count": len(missing),
        "unhandled_field_count": len(unhandled),
        "coverage_rate": coverage_rate,
        "handled_rate": handled_rate,
        "missing_fields": missing,
        "mapped_field_count": len(mapped_refs),
        "ignored_field_count": len(ignored_refs & source_ref_set),
        "hidden_field_count": len(hidden_refs & source_ref_set),
        "unresolved_field_count": len(known_unresolved_refs),
        "display": {
            "title": "统一字段覆盖检查",
            "summary": f"字段已建模 {modeled}/{total}，待确认 {len(known_unresolved_refs)}，未处理 {len(unhandled)}",
            "highlights": [f"{modeled}/{total} 已建模", f"{len(unhandled)} 个未处理"],
            "metrics": {
                "total_field_count": total,
                "covered_field_count": modeled,
                "handled_field_count": handled,
                "missing_field_count": len(missing),
                "unhandled_field_count": len(unhandled),
                "coverage_rate": coverage_rate,
                "handled_rate": handled_rate,
            },
            "action_links": [],
        },
    }


