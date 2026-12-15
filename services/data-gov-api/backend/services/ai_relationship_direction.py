"""Direction review for AI proposals. Not a repository naming/validation policy."""

from __future__ import annotations

import re
from collections.abc import Mapping
from services.ontology_cardinality import normalize_cardinality

# Recognisable inverse constructions, not a vocabulary of allowed active predicates.
_MEMBERSHIP_ZH = {"属于", "归属", "归属于", "隶属", "隶属于", "从属", "从属于", "所属"}
_ACTIONS = {
    "负责",
    "创建",
    "处理",
    "审批",
    "发起",
    "生成",
    "签署",
    "引用",
    "支撑",
    "应诺",
    "管理",
    "拥有",
    "参考",
    "使用",
    "说明",
    "对应",
    "经过",
    "执行",
    "包含",
    "分配",
    "记录",
    "审核",
    "提交",
    "授权",
}
_BY_ACTION = re.compile(
    r"(?:(?:is|are|was|were) )?(?:[a-z]+ed|written|given|sent|held|built|run|made|led|driven|taken) by$"
)
_INVERSE = {
    "one_to_many": "many_to_one",
    "many_to_one": "one_to_many",
    "one_to_one": "one_to_one",
    "many_to_many": "many_to_many",
}


def _endpoint(item, side, entities):
    endpoint = item.get(f"{side}_entity")
    key = str(
        item.get(f"{side}_entity_key")
        or (endpoint.get("entity_key") if isinstance(endpoint, Mapping) else endpoint)
        or ""
    ).strip()
    entity = (entities or {}).get(key) or endpoint
    name = (
        entity.get("name_zh")
        if isinstance(entity, Mapping)
        else getattr(entity, "name_zh", "")
    )
    return key, str(name or key)


def review_relationship_direction(item, *, entities=None):
    """Return evidence for a review, never an executable replacement edge."""
    if not isinstance(item, Mapping):
        return None
    src, subject = _endpoint(item, "source", entities)
    dst, obj = _endpoint(item, "target", entities)
    zh = str(item.get("predicate_zh") or item.get("edge_alias") or "").strip()
    en = str(item.get("predicate_en") or "").strip()
    words = " ".join(
        re.sub(r"([a-z])([A-Z])", r"\1 \2", en)
        .lower()
        .replace("_", " ")
        .replace("-", " ")
        .split()
    )
    membership = zh in _MEMBERSHIP_ZH or words in {"belongs to", "belong to"}
    passive_zh = any(
        zh == prefix + action
        for prefix in ("被", "由", f"由{obj}", f"被{obj}")
        for action in _ACTIONS
    )
    passive_en = bool(_BY_ACTION.fullmatch(words))
    # Catch a label-only change when the submitted business sentence still identifies
    # the opposite actor. Match the whole sentence, not mentions in long descriptions.
    statements = {
        str(item.get(k) or "").strip().rstrip("。.!！")
        for k in ("description", "business_semantics")
    }
    reversed_statement = bool(
        src
        and dst
        and src != dst
        and subject != obj
        and zh in _ACTIONS
        and ({f"{obj}{zh}{subject}", f"{subject}由{obj}{zh}"} & statements)
    )
    if not (membership or passive_zh or passive_en or reversed_statement):
        return None
    reason = (
        "反向归属读法"
        if membership
        else "业务句与提交端点相反"
        if reversed_statement
        else "被动谓词"
    )
    reversed_cardinality = _INVERSE.get(normalize_cardinality(item.get("cardinality")))
    hint = (
        f"当前读法「{subject} → {zh or en} → {obj}」：{reason}。先根据业务依据确认谁发出动作；"
        f"若主动方为「{obj}」，以它为起点、以「{subject}」为终点，"
        + ("成员关系可用「包含 / contains」。" if membership else "使用具体主动谓词。")
        + "不能只换标签：互换一/多基数，核对匹配属性、桥表两侧和身份表达式的角色；物理外键及驱动表仍按实际来源。依据不足就暂缓。"
    )
    return {
        "reason": reason,
        "submitted_reading": f"{subject} → {zh or en} → {obj}",
        "if_endpoints_reversed": {
            "source_entity_key": dst,
            "target_entity_key": src,
            **({"cardinality": reversed_cardinality} if reversed_cardinality else {}),
        },
        "fix_hint": hint,
    }


def new_relationship_direction_issues(items, existing_keys, *, entities=None):
    issues = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        key = str(item.get("relationship_key") or "").strip()
        if key and key in existing_keys:
            continue  # edits to historical/imported rows do not silently change their meaning
        review = review_relationship_direction(item, entities=entities)
        if review:
            issues.append(
                {
                    "code": "ai_relationship_direction_review_required",
                    "severity": "error",
                    "message": review["fix_hint"],
                    "target_type": "relationship",
                    "target": key,
                    "details": review,
                }
            )
    return issues
