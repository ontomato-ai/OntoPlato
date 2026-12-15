"""身份规则**适用性**的唯一判据：哪些对象必须有可执行身份规则。

背景（2026-09-21 用户要求"必须归一化"）：同一件事曾有三套判定 ——
- 就绪度 `ontology_workbench_quality._identity_rule_is_ready`：**对每个对象**都要求规则就绪（没有适用性过滤）；
- 发布/同步 `publishing._missing_identity_rule_blockers`：只对 **source-backed**（`source_refs` 里有表）
  且非文档概念的对象要求；
- 完成校验 `identity_rule_schema_issues` / `_identity_rule_contract_issues`：按"有没有来源表/字段依据"判。

实测矩阵（六类对象）显示差异**只落在两类**：纯语义对象、无来源对象 —— 就绪度要求身份规则、
发布侧不要求。发布侧代码注释已写明意图："Semantic-only objects and document concepts are
deliberately excluded so the release gate does not require a database identity where none applies."

本模块把该意图固化为**唯一谓词**，就绪度与发布侧共用：没有可物化来源（`source_refs` 里没有表）
的对象、以及文档概念对象，都不要求身份规则。这样两处不可能再各自漂移。
"""

from __future__ import annotations

from typing import Any, Mapping

# 文档概念标记：出现在身份规则 strategy/evidence_mode 或来源引用的 source_type/datasource_type
DOCUMENT_CONCEPT_MARKERS = frozenset({
    "document_concept",
    "document_evidence",
    "document_source",
})

# 纯语义对象（保留在本体里表达含义、不生成数据）
SEMANTIC_ONLY_MATERIALIZATION_MODES = frozenset({"semantic_only", "semantic"})

_TABLE_NAME_KEYS = ("table_name", "table", "source_table")


def object_identity_rule(item: Any) -> dict[str, Any]:
    """提取一个对象（快照 dict 或落库行的视图）上的身份规则。

    与发布侧 `_snapshot_entity_identity_rule` 同形状：顶层 `identity_rule` / `primary_key`，
    或嵌在 `source_refs[].identity_rule` 里。
    """

    if not isinstance(item, Mapping):
        return {}
    identity_rule = item.get("identity_rule")
    if isinstance(identity_rule, Mapping) and identity_rule:
        return dict(identity_rule)
    primary_key = item.get("primary_key")
    if isinstance(primary_key, Mapping) and primary_key:
        return dict(primary_key)
    source_refs = item.get("source_refs")
    if isinstance(source_refs, Mapping):
        nested = source_refs.get("identity_rule")
        if isinstance(nested, Mapping):
            return dict(nested)
    elif isinstance(source_refs, list):
        for ref in source_refs:
            if isinstance(ref, Mapping) and isinstance(ref.get("identity_rule"), Mapping):
                return dict(ref["identity_rule"])
    return {}


def _source_ref_items(item: Any) -> list[Mapping[str, Any]]:
    if not isinstance(item, Mapping):
        return []
    source_refs = item.get("source_refs")
    if isinstance(source_refs, Mapping):
        nested_fields = source_refs.get("fields")
        if isinstance(nested_fields, list):
            return [ref for ref in nested_fields if isinstance(ref, Mapping)]
        return [source_refs]
    if isinstance(source_refs, list):
        return [ref for ref in source_refs if isinstance(ref, Mapping)]
    return []


def is_document_concept_object(item: Any) -> bool:
    """文档概念对象（没有数据库列可做身份，只能靠文档证据）。"""

    markers: set[str] = set()
    rule = object_identity_rule(item)
    markers.add(str(rule.get("strategy") or rule.get("rule_type") or "").strip().lower())
    markers.add(str(rule.get("evidence_mode") or "").strip().lower())
    for ref in _source_ref_items(item):
        markers.add(str(ref.get("source_type") or "").strip().lower())
        markers.add(str(ref.get("datasource_type") or "").strip().lower())
        for field in ref.get("fields") or []:
            if isinstance(field, Mapping):
                markers.add(str(field.get("source_type") or "").strip().lower())
                markers.add(str(field.get("datasource_type") or "").strip().lower())
    return bool(markers & DOCUMENT_CONCEPT_MARKERS)


def object_is_source_backed(item: Any) -> bool:
    """对象是否有可物化的来源表（`source_refs` 里出现过表名）。"""

    return any(
        str(ref.get(key) or "").strip()
        for ref in _source_ref_items(item)
        for key in _TABLE_NAME_KEYS
    )


def object_requires_identity_rule(item: Any) -> bool:
    """这个对象是否**必须**有可执行身份规则（唯一判据，就绪度/发布/同步共用）。

    不需要身份规则的情形：
    - 纯语义对象（`materialization_mode=semantic_only`）：保留含义、不生成数据行；
    - 文档概念对象：身份来自文档证据，没有数据库身份可言；
    - 没有来源表的对象：没有可物化的行，要求身份规则没有意义。
    """

    if not isinstance(item, Mapping):
        return False
    mode = str(item.get("materialization_mode") or "").strip().lower()
    if mode in SEMANTIC_ONLY_MATERIALIZATION_MODES:
        return False
    if is_document_concept_object(item):
        return False
    return object_is_source_backed(item)


__all__ = [
    "DOCUMENT_CONCEPT_MARKERS",
    "SEMANTIC_ONLY_MATERIALIZATION_MODES",
    "is_document_concept_object",
    "object_identity_rule",
    "object_is_source_backed",
    "object_requires_identity_rule",
]
