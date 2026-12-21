"""Advisory V2.0 ontology governance review.

The existing ontology checker answers structural/semantic hard gates.  This
module adds the governance observations introduced by the Ontology Data
Governance Handbook V2.0 without turning any of them into a blocking gate:
metric thresholds and metadata completeness are review signals.
"""

from __future__ import annotations

from typing import Any, Mapping


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _non_empty(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set)):
        return any(_non_empty(item) for item in value)
    return value is not None and value != {}


def _governance(item: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(item.get("governance_spec"))


def _class_name(cls: Mapping[str, Any]) -> str:
    return _text(cls.get("class_name") or cls.get("name_en") or cls.get("entity_key") or cls.get("name_zh") or cls.get("name"))


def _attributes(cls: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [item for item in (cls.get("properties") or cls.get("attributes") or []) if isinstance(item, Mapping)]


class _Collector:
    def __init__(self) -> None:
        self.findings: list[dict[str, Any]] = []

    def add(self, code: str, target: str, message: str, *, metric: str | None = None) -> None:
        self.findings.append({
            "code": code,
            "severity": "advisory",
            "target": target,
            "message": message,
            **({"metric": metric} if metric else {}),
        })


def _documentation_item(
    collector: _Collector,
    item: Mapping[str, Any],
    target: str,
    *,
    require_synonyms: bool = True,
) -> bool:
    """Return True when the item has all five documentation fields."""
    if not _text(item.get("description")):
        collector.add("description_missing", target, "缺少一句话语义描述")
    gov = _governance(item)
    if not _non_empty(gov.get("owner")):
        collector.add("owner_missing", target, "未登记对定义有最终解释权的负责人（governance_spec.owner）")
    if require_synonyms and not _non_empty(gov.get("synonyms")):
        collector.add("synonyms_missing", target, "未登记各部门叫法（governance_spec.synonyms）")
    if not _non_empty(gov.get("design_decisions")) and not _text(item.get("decision_reason")):
        collector.add("design_decision_missing", target, "未登记关键取舍理由（governance_spec.design_decisions 或 decision_reason）")
    return bool(_text(item.get("description")) and _non_empty(gov.get("owner"))
                and (not require_synonyms or _non_empty(gov.get("synonyms"))))


def _inheritance_depths(classes: list[Mapping[str, Any]]) -> dict[str, int]:
    parents = {_class_name(cls): _text(cls.get("parent_class")) for cls in classes if _class_name(cls)}
    memo: dict[str, int] = {}
    for name in parents:
        depth = 0
        seen: set[str] = set()
        current = name
        while current and current not in seen:
            seen.add(current)
            current = parents.get(current, "")
            depth += 1
        memo[name] = max(0, depth - 1)
    return memo


def review_ontology_governance(ontology: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return advisory V2.0 checks plus observation metrics.

    Only fields actually present in the ontology snapshot are evaluated.  Gaps
    are recommendations, never modifications of ``is_valid`` or scores.
    """
    ontology = _mapping(ontology)
    classes = [item for item in (ontology.get("classes") or ontology.get("entities") or []) if isinstance(item, Mapping)]
    relationships = [item for item in (ontology.get("relationships") or ontology.get("relations") or []) if isinstance(item, Mapping)]
    collector = _Collector()
    attributes_total = 0
    attributes_documented = 0
    relationships_total = len(relationships)
    relationships_five_fields = 0

    parent_depths = _inheritance_depths(classes)
    for cls in classes:
        cname = _class_name(cls) or "<unnamed class>"
        cls_target = f"class:{cname}"
        _documentation_item(collector, cls, cls_target)
        gov = _governance(cls)
        if _text(gov.get("model_tier")).lower() == "core" and not gov.get("core_locked"):
            collector.add("core_not_locked", cls_target, "核心对象类尚标记为未锁定；核心属性/关系变更应按分级评审")
        attrs = _attributes(cls)
        attributes_total += len(attrs)
        count = len(attrs)
        if count > 35:
            collector.add("attribute_count_over_35", cls_target, f"暴露属性数为 {count}（>35 观察阈值，考虑拆分或筛选）", metric="attribute_count")
        elif count > 20:
            collector.add("attribute_count_over_20", cls_target, f"暴露属性数为 {count}（21–35 观察区间，考虑筛选或拆分）", metric="attribute_count")
        depth = parent_depths.get(cname, 0)
        if depth > 2:
            collector.add("inheritance_depth_over_2", cls_target, f"分类继承链深度为 {depth}，超过手册建议的 ≤2 层", metric="inheritance_depth")
        for attr in attrs:
            aname = _text(attr.get("name") or attr.get("attr_key") or attr.get("name_en") or attr.get("alias") or attr.get("name_zh")) or "<unnamed attribute>"
            atarget = f"attribute:{cname}.{aname}"
            if _documentation_item(collector, attr, atarget):
                attributes_documented += 1
            alias = _text(attr.get("alias") or attr.get("name_zh") or attr.get("name"))
            if alias.startswith("是否"):
                collector.add("boolean_question_naming", atarget, "布尔属性建议使用状态式名称（如“在编状态”），不要用“是否…”疑问式命名")
            if attr.get("derivation"):
                attr_gov = _governance(attr)
                if not _non_empty(attr_gov.get("exposure_rule")) or not _non_empty(attr_gov.get("retirement_condition")):
                    collector.add("derived_attribute_unregistered", atarget, "存在派生定义但未登记 exposure_rule / retirement_condition 等派生属性治理项")

    for rel in relationships:
        rname = _text(rel.get("predicate_zh") or rel.get("edge_alias") or rel.get("name") or rel.get("relationship_key")) or "<unnamed relation>"
        rtarget = f"relationship:{rname}"
        if _text(rel.get("predicate_zh") or rel.get("name")) in {"相关", "关联", "related", "associated"}:
            collector.add("generic_relationship_name", rtarget, "使用了“相关/关联”类万能关系名，请使用有方向、有业务语义的谓词")
        if _documentation_item(collector, rel, rtarget, require_synonyms=False):
            relationships_five_fields += 1

    def ratio(numerator: int, denominator: int) -> float:
        return round(numerator / denominator, 4) if denominator else 1.0

    return {
        "advisory_only": True,
        "handbook": "ontology-data-governance-v2.0",
        "summary": {
            "classes": len(classes),
            "attributes": attributes_total,
            "relationships": relationships_total,
            "findings": len(collector.findings),
        },
        "metrics": {
            "attribute_documentation_coverage": ratio(attributes_documented, attributes_total),
            "relationship_governance_coverage": ratio(relationships_five_fields, relationships_total),
            "max_inheritance_depth": max(parent_depths.values(), default=0),
            "attribute_count_over_20_objects": sum(1 for cls in classes if len(_attributes(cls)) > 20),
            "source_table_mirror_rate": None,
            "near_duplicate_class_count": None,
            "exposed_non_semantic_field_count": None,
            "core_breaking_change_count": None,
            "held_out_question_inferability": None,
        },
        "findings": collector.findings,
    }

