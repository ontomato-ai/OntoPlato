"""第 1 层：字段映射确定性批量编译（P0 tiered pipeline）。

只做物理确定性判断，零 LLM 推理：为每个源字段生成 direct/type_cast/
date_format/boolean 候选映射（confidence=deterministic），或标记
semantic_review / unresolved / ignored 留给第 2 层（Harness 语义层）与
第 3 层（覆盖门禁）。事实源与判定谓词全部复用 field_type_contract 与
save_ontology_field_mappings 的既有契约，本模块不发明新规则。

设计文档：docs/architecture/2026-08-24-field-mapping-tiered-pipeline.md
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from services.field_type_contract import (
    TYPE_EVIDENCE_CONTRACT,
    canonical_governance_type,
    deterministic_direct_mapping_safe,
    deterministic_transform_for_target,
)
# 「已确认依据」是确定性编译的入场条件；具体走 direct 还是显式转换，由字段类型契约按值域判定
# （文本承载的数值/日期/布尔一律转换，见 services/field_type_contract.py）。
_CONFIRMED = "confirmed"

# 转换类型的说明文案（判定在 field_type_contract 的唯一实现里，这里只负责措辞）
_TRANSFORM_REASONING = {
    "type_cast": "[确定性编译] 物理表示需显式转换（数值/布尔文本按已证实值域转换）。",
    "date_format": "[确定性编译] 物理表示需显式转换（日期/时间文本按已证实值域解析）。",
    "null_normalize": "[确定性编译] 空值与占位符需归一。",
}
_TRANSFORM_DESCRIPTION = {
    "type_cast": "按已证实值域将文本转换为目标类型。",
    "date_format": "按已证实值域解析日期/时间。",
    "null_normalize": "按已证实值域把空值与占位符归一为空值。",
}


def normalize_mapping_name(value: Any) -> str:
    """机械归一化字段名/属性名：小写 + 去除非字母数字。

    这是纯键归一化（不是语义判断），因此命中仍然属于确定性层。
    使用 isalnum() 而非 ASCII 白名单：保留中文字符，避免不同中文名
    全部归一成空串互相误匹配。
    """
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def _evidence(column: Mapping[str, Any]) -> Dict[str, Any]:
    for key in ("field_type_evidence", "type_evidence"):
        value = column.get(key)
        if isinstance(value, Mapping):
            return dict(value)
    return {}


def _confirmed_evidence(column: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    evidence = _evidence(column)
    if evidence.get("contract") == TYPE_EVIDENCE_CONTRACT:
        if str(evidence.get("status") or "").strip().lower() == _CONFIRMED:
            return evidence
        return None
    # 2026-10-20 真机（项目 590 / 接口型数据源）：在线关系型与 API 源按设计**不产出**
    # columns[].type_evidence（只存声明类型 + 受控样本画像）。批量编译如果只认真实画像证据，
    # 这类源的每个字段都会落 unresolved（insufficient_evidence），92 条手工映射也只落 4 条。
    # 这里用「来源声明类型 + 受控样本」合成同形契约证据（与属性弹框/自动映射同一实现）。
    # 本地文件型仍要求真实画像依据：缺依据必须报错重识别，不能拿声明类型糊过去。
    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    datasource_type = str(column.get("datasource_type") or "").strip().lower()
    if datasource_type in LOCAL_STRUCTURED_SOURCE_TYPES:
        return None
    from services.declared_source_type_evidence import build_declared_source_evidence

    declared = build_declared_source_evidence(column, datasource_type=datasource_type)
    if declared and str(declared.get("status") or "").strip().lower() == _CONFIRMED:
        return declared
    return None


def _source_type(column: Mapping[str, Any]) -> str:
    for key in ("field_type", "type", "data_type"):
        resolved = canonical_governance_type(column.get(key))
        if resolved:
            return resolved
    return "varchar"


def _non_null_count(evidence: Mapping[str, Any]) -> int:
    try:
        return int(evidence.get("non_null_count") or 0)
    except (TypeError, ValueError):
        return 0


def _raw_counts(evidence: Mapping[str, Any]) -> Dict[str, int]:
    raw = evidence.get("raw_value_types")
    if not isinstance(raw, Mapping):
        return {}
    counts: Dict[str, int] = {}
    for key, value in raw.items():
        try:
            count = int(value or 0)
        except (TypeError, ValueError):
            continue
        if count:
            counts[str(key)] = count
    return counts


def _mapping_key(source: Mapping[str, Any]) -> str:
    return (
        f"{source.get('datasource_id')}|{source.get('table_name')}"
        f"|{source.get('field_name')}"
    )


def _canonical_candidate(
    *,
    column: Mapping[str, Any],
    class_name: str,
    attribute: Mapping[str, Any],
    mapping_type: str,
    reasoning_summary: str,
    transform_description: Optional[str] = None,
) -> Dict[str, Any]:
    semantic: Dict[str, Any] = {
        "mapping_type": mapping_type,
        "confidence": 1.0,
        "is_manual": False,
        "reasoning_summary": reasoning_summary,
    }
    if transform_description:
        semantic["transform_description"] = transform_description
    return {
        "source": {
            "datasource_id": column.get("datasource_id"),
            "datasource_type": column.get("datasource_type"),
            "table_name": column.get("table_name"),
            "field_name": column.get("field_name"),
            "field_type": _source_type(column),
            "field_comment": column.get("field_comment") or column.get("comment"),
        },
        "target": {
            "class_name": class_name,
            "attribute_name": str(attribute.get("attribute_name") or ""),
        },
        "semantic_mapping": semantic,
    }


def _find_attribute(
    attributes: List[Dict[str, Any]],
    field_name: str,
) -> Optional[Dict[str, Any]]:
    normalized_field = normalize_mapping_name(field_name)
    for attribute in attributes:
        names = [attribute.get("attribute_name")]
        aliases = attribute.get("aliases")
        if isinstance(aliases, list):
            names.extend(str(item) for item in aliases)
        for name in names:
            if name and normalize_mapping_name(name) == normalized_field:
                return attribute
    return None


def compile_field_mapping_candidates(
    *,
    columns: List[Dict[str, Any]],
    attributes_by_class: Dict[str, List[Dict[str, Any]]],
    table_class_bindings: Dict[Tuple[Any, str], Any],
    existing_mapping_keys: Optional[Set[str]] = None,
    source_kind: str = "",
    field_bindings: Optional[Dict[Tuple[Any, str, str], str]] = None,
    field_class_bindings: Optional[Dict[Tuple[Any, str, str], str]] = None,
) -> Dict[str, Any]:
    """编译一批源字段的确定性映射候选。

    输出四桶：
    - mappings：可直接经 save_ontology_field_mappings 保存的候选
      （direct/type_cast/date_format/boolean，confidence=1.0，确定性层）
    - ignored_candidates：目标属性存在但 enabled=false 的字段
    - semantic_review：需要第 2 层语义判断（附原因码）
    - unresolved：依据不足，交由覆盖门禁列出

    每个字段恰好落入一桶（或计入 already_handled），不存在静默丢弃。
    """
    handled = existing_mapping_keys or set()
    mappings: List[Dict[str, Any]] = []
    semantic_review: List[Dict[str, Any]] = []
    unresolved: List[Dict[str, Any]] = []
    ignored_candidates: List[Dict[str, Any]] = []
    already_handled_count = 0

    for column in columns:
        if not isinstance(column, Mapping):
            continue
        datasource_id = column.get("datasource_id")
        table_name = str(column.get("table_name") or "").strip()
        field_name = str(column.get("field_name") or "").strip()
        if not table_name or not field_name:
            continue
        source = {
            "datasource_id": datasource_id,
            "table_name": table_name,
            "field_name": field_name,
        }
        if _mapping_key(source) in handled:
            already_handled_count += 1
            continue

        raw_class_binding = table_class_bindings.get((datasource_id, table_name), "")
        if isinstance(raw_class_binding, str):
            class_names = [raw_class_binding] if raw_class_binding.strip() else []
        elif isinstance(raw_class_binding, (list, tuple, set)):
            class_names = [str(item).strip() for item in raw_class_binding if str(item).strip()]
        else:
            class_names = []
        bound_class_name = str(
            (field_class_bindings or {}).get((datasource_id, table_name, field_name)) or ""
        ).strip()
        if bound_class_name:
            class_names = [bound_class_name]
        if not class_names:
            semantic_review.append({
                **source,
                "reason_code": "object_binding_missing",
                "reason": "该表未绑定本体对象，需语义层确认对象归属。",
            })
            continue
        bound_attribute_name = (field_bindings or {}).get(
            (datasource_id, table_name, field_name)
        )
        class_name = ""
        attribute = None
        for candidate_class in class_names:
            attributes = attributes_by_class.get(candidate_class) or []
            if bound_attribute_name:
                candidate_attribute = next(
                    (
                        item for item in attributes
                        if str(item.get("attribute_name") or "").strip() == bound_attribute_name
                    ),
                    None,
                )
            else:
                candidate_attribute = _find_attribute(attributes, field_name)
            if candidate_attribute is not None:
                class_name = candidate_class
                attribute = candidate_attribute
                break
        if not class_name:
            semantic_review.append({
                **source,
                "class_name": class_names[0],
                "class_names": class_names,
                "attribute_name": bound_attribute_name or "",
                "reason_code": "target_binding_missing" if bound_attribute_name else "no_attribute_match",
                "reason": (
                    "AI 指定的目标属性在候选对象中不存在，需修正 target_bindings 或先建属性。"
                    if bound_attribute_name
                    else "候选对象属性中没有与源字段名归一化匹配的属性，需语义层判断目标属性或明确忽略；不能把源字段直接标为依据不足。"
                ),
            })
            continue
        evidence = _confirmed_evidence(column)
        source_type = _source_type(column)

        if attribute is None:
            # 对象属性没有匹配上，本质是“对象/属性还没建模”，不是源字段依据不足。
            # 旧逻辑在样本/类型依据为空时把它塞进 unresolved，导致 AI 批量编译一次就能
            # 把几千个未建模字段标成“已处置”，覆盖率 16% 也能过完成门禁。
            semantic_review.append({
                **source,
                "class_name": class_name,
                "reason_code": "no_attribute_match",
                "reason": "对象属性中没有与源字段名归一化匹配的属性，需语义层判断目标属性或明确忽略；不能把源字段直接标为依据不足。",
            })
            continue

        if attribute.get("enabled") is False:
            ignored_candidates.append({
                **source,
                "class_name": class_name,
                "attribute_name": str(attribute.get("attribute_name") or ""),
                "reason_code": "disabled_attribute",
                "reason": "目标属性已禁用，按契约归入 ignored 处置。",
            })
            continue

        attribute_type = canonical_governance_type(attribute.get("data_type"))
        if not attribute_type:
            semantic_review.append({
                **source,
                "class_name": class_name,
                "attribute_name": str(attribute.get("attribute_name") or ""),
                "reason_code": "attribute_type_missing",
                "reason": "目标属性缺少治理类型，需语义层确认。",
            })
            continue

        target = str(attribute.get("attribute_name") or "")
        raw_evidence = _evidence(column)
        if (
            raw_evidence
            and raw_evidence.get("contract") == TYPE_EVIDENCE_CONTRACT
            and str(raw_evidence.get("status") or "").strip().lower() == "conflict"
        ):
            # 冲突依据是"确定有歧义"：直接交给第 2 层语义判断，而不是 unresolved。
            semantic_review.append({
                **source,
                "class_name": class_name,
                "attribute_name": target,
                "reason_code": "requires_semantic_mapping",
                "reason": "字段名与属性名匹配，但物理值域存在冲突类型，需语义转换（枚举/复合编码/混合类型）。",
            })
            continue
        evidence_safe = evidence or {}
        if evidence is None:
            unresolved.append({
                **source,
                "class_name": class_name,
                "attribute_name": target,
                "reason_code": "insufficient_evidence",
                "reason": "字段缺少已确认的字段类型依据，无法做确定性判定。",
            })
            continue

        if deterministic_direct_mapping_safe(
            evidence_safe,
            source_kind=source_kind,
            source_type=source_type,
            target_type=attribute_type,
        ):
            mappings.append(_canonical_candidate(
                column=column,
                class_name=class_name,
                attribute=attribute,
                mapping_type="direct",
                reasoning_summary="[确定性编译] 字段物理表示与目标属性类型兼容，直连映射。",
            ))
            continue

        # 确定性转换层：转换类型由**唯一实现**给出（`deterministic_transform_for_target`），
        # 与写入漏斗的 `recommended_simple_mapping_type` 同口径——这里不再自己判一遍，
        # 否则两处必然漂移（2026-09-17：收紧 direct 后编译器仍在给文本布尔发 direct）。
        transform_type = deterministic_transform_for_target(
            source_evidence=evidence_safe,
            source_kind=source_kind,
            source_type=source_type,
            target_type=attribute_type,
        )
        if transform_type:
            mappings.append(_canonical_candidate(
                column=column,
                class_name=class_name,
                attribute=attribute,
                mapping_type=transform_type,
                reasoning_summary=_TRANSFORM_REASONING.get(
                    transform_type,
                    "[确定性编译] 物理表示需显式转换，按已证实值域生成转换映射。",
                ),
                transform_description=_TRANSFORM_DESCRIPTION.get(transform_type, ""),
            ))
            continue

        semantic_review.append({
            **source,
            "class_name": class_name,
            "attribute_name": target,
            "reason_code": "requires_semantic_mapping",
            "reason": "字段名与属性名匹配但物理表示需语义转换（如枚举/复合编码/混合类型）。",
        })

    total = len(mappings) + len(semantic_review) + len(unresolved) + len(ignored_candidates)
    return {
        "mappings": mappings,
        "ignored_candidates": ignored_candidates,
        "semantic_review": semantic_review,
        "unresolved": unresolved,
        "coverage": {
            "total_fields": total + already_handled_count,
            "already_handled": already_handled_count,
            "deterministic": len(mappings),
            "semantic_review": len(semantic_review),
            "unresolved": len(unresolved),
            "ignored": len(ignored_candidates),
            "deterministic_rate": round(len(mappings) / max(1, total + already_handled_count), 4),
        },
    }
