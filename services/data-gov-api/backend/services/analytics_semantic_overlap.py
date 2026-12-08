"""问数语义与本体/已有语义的重复候选：只给清单，不给结论（确定性，不调用模型）。

背景（2026-09-20 评估取证，用户提出）：问数语义是为了把「AI 不知道、且和这套数据强相关」
的语义（术语、专名、口径）交给问数 AI；而枚举值清单与编码映射在本平台**已经有法定落点**
——本体属性说明（`ontology_enum_contract` 的「可选值 / 值域 / 样本值」契约，且
`enum_value_domain_description_incomplete` 是发布阻断项）与映射层 `enum_map`。模型看不到
本体时，就把属性说明里已有的值域又写了一遍业务知识，重复且互相矛盾时无人发现。

本模块补的是那张清单，口径与 `knowledge_duplicate_guard` 一致：

1. **只给候选、不改数据**：平台不自动合并、不自动删除，由模型回读后裁决；
2. **每条都能复核**：给 `reason_codes` + 中文说明 + 涉及的双方名称/键 + 下一步建议；
3. **不阻断保存**：重复候选不是拒绝理由，资产照常写入（否则可观测性变成硬门禁）。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AnalyticsSemanticAsset,
    KnowledgeRule,
    KnowledgeTerm,
    OntologyAttribute,
    OntologyEntity,
)

DEFAULT_SIMILARITY_THRESHOLD = 0.75
MAX_ITEMS = 40
MAX_EXISTING_ASSETS = 500
MAX_KNOWLEDGE_NAMES = 500
# 「纯名称复述」判据：名称与本体条目同名，且既没有别名也没有超过该长度的边界说明
BARE_RESTATEMENT_MAX_DESCRIPTION = 40
MIN_DOMAIN_VALUE_LENGTH = 2
MAX_DETAIL_VALUES = 8

REASON_LABELS = {
    "ontology_value_domain_restated": "与本体属性的值域说明重复",
    "same_name_as_ontology_attribute": "名称等于本体属性中文名，且没有别名或边界说明",
    "same_name_as_ontology_object": "名称等于本体对象中文名，且没有别名或边界说明",
    "other_channel_same_target": "同一本体要素已被另一类问数语义引用",
    "existing_semantic_similar": "与本项目已有问数语义高度相似",
    "knowledge_layer_same_name": "与建模依据（知识层）同名",
}

REASON_NEXT_STEP = {
    "ontology_value_domain_restated": (
        "值域清单归本体属性说明（本体里没有就补本体，不要在问数语义里再列一遍）；"
        "问数语义只写「问数侧怎么用」——默认过滤、口语到取值的对应、状态集合口径分组。"
    ),
    "same_name_as_ontology_attribute": "术语只在有别名或与相邻概念的边界澄清时才写；只有名称复述就不必保存。",
    "same_name_as_ontology_object": "术语只在有别名或与相邻概念的边界澄清时才写；只有名称复述就不必保存。",
    "other_channel_same_target": (
        "同一本体要素不要在业务术语与业务知识两个通道各写一遍；保留一条，"
        "另一条改写成不重复的用法说明，或删除。"
    ),
    "existing_semantic_similar": "先回读已有问数语义，确认是否同一件事；是则更新已有条目而不是新增。",
    "knowledge_layer_same_name": "建模依据是「待确认的依据」，问数语义是「已定的问数口径」；同名时说明差异，不要原样搬运。",
}

_TYPE_ALIASES = {
    "object": "object",
    "entity": "object",
    "class": "object",
    "object_type": "object",
    "ontology_entity": "object",
    "attribute": "attribute",
    "attr": "attribute",
    "property": "attribute",
    "field": "attribute",
    "ontology_attribute": "attribute",
    "relation": "relation",
    "relationship": "relation",
    "ontology_relationship": "relation",
    "domain": "domain",
    "business_domain": "domain",
    "flow": "flow",
    "process": "flow",
}

_ENTITY_KEYS = ("entity_key", "object_key", "class_key", "class_name", "entity", "object_name", "entity_name")
_ATTRIBUTE_KEYS = ("attribute_key", "attr_key", "property_key", "attribute", "property", "field_key")
_TARGET_KEYS = ("target_key", "key", "name", "target")
_TYPE_KEYS = ("target_type", "type", "ref_type")

_DOMAIN_RE = re.compile(r"[（(]\s*(?:可选值|值域|样本值|样本已观察值)\s*[：:]\s*([^）)]*)[）)]")
_DOMAIN_SPLIT_RE = re.compile(r"[、,，;；\s]+")
_DOMAIN_PAIR_SPLIT_RE = re.compile(r"[=:：]")
# 契约形态之前的模型（2026-09-20 真机：项目 217 的属性说明是「售后类型：退货退款、仅退款、换货、维修」，
# 没有「（可选值：…）」括号），需要一条更宽松的兜底通道，用更高的命中门槛压住误报。
_QUALIFIER_RE = re.compile(r"[（(][^）)]*[）)]")
_PLAIN_VALUE_SPLIT_RE = re.compile(r"[、,，;；/|]+")
LOOSE_VALUE_MAX_LENGTH = 12
DOMAIN_MATCH_BAR_CONTRACT = 2
DOMAIN_MATCH_BAR_LOOSE = 3


def _text(value: Any) -> str:
    return str(value or "").strip()


def normalized_name(value: Any) -> str:
    """名称归一口径，与知识写入漏斗/AnalyticsSemanticAsset 回查保持一致。"""

    text = _text(value).casefold()
    return re.sub(r"[\s_\-（）()【】\[\]：:，,。.、/]+", "", text)


def name_similarity(left: Any, right: Any) -> float:
    """字符二元组 Dice 相似度（与 `knowledge_duplicate_guard` 同口径，可复算）。"""

    def bigrams(text: str) -> set[str]:
        cleaned = normalized_name(text)
        if len(cleaned) < 2:
            return {cleaned} if cleaned else set()
        return {cleaned[index:index + 2] for index in range(len(cleaned) - 1)}

    a, b = bigrams(left), bigrams(right)
    if not a or not b:
        return 0.0
    return round(2 * len(a & b) / (len(a) + len(b)), 4)


def extract_domain_values(description: Any) -> list[str]:
    """从本体属性说明里抽出值域清单（`A=有效` 两侧都算一个取值）。"""

    values: list[str] = []
    for match in _DOMAIN_RE.finditer(_text(description)):
        for chunk in _DOMAIN_SPLIT_RE.split(match.group(1)):
            for token in _DOMAIN_PAIR_SPLIT_RE.split(chunk):
                token = _text(token)
                if len(token) < MIN_DOMAIN_VALUE_LENGTH or token in values:
                    continue
                values.append(token)
    return values


def extract_loose_domain_values(description: Any) -> list[str]:
    """兜底：从「业务含义：值1、值2」这类散文式说明里抽取值清单。

    只用于补充契约形态缺失的老模型；门槛更高（见 `DOMAIN_MATCH_BAR_LOOSE`），
    命中的候选仍然只报不拦。
    """

    text = _QUALIFIER_RE.sub("、", _text(description))
    values: list[str] = []
    for chunk in _PLAIN_VALUE_SPLIT_RE.split(text):
        chunk = chunk.strip(" 。.：:；;")
        if not chunk:
            continue
        candidate = _DOMAIN_PAIR_SPLIT_RE.split(chunk)[-1].strip()
        if not (MIN_DOMAIN_VALUE_LENGTH <= len(candidate) <= LOOSE_VALUE_MAX_LENGTH):
            continue
        if candidate not in values:
            values.append(candidate)
    return values


def restated_domain_values(attribute_description: Any, asset_text: Any) -> list[str]:
    """资产正文里重复列出的本体值域取值。

    先按契约形态（可选值/值域/样本值）判定，命中不足再走散文式兜底通道。
    """

    text = _text(asset_text)
    if not text:
        return []
    contract = [value for value in extract_domain_values(attribute_description) if value in text]
    if len(contract) >= DOMAIN_MATCH_BAR_CONTRACT:
        return contract
    loose = [value for value in extract_loose_domain_values(attribute_description) if value in text]
    return loose if len(loose) >= DOMAIN_MATCH_BAR_LOOSE else []



def normalize_ontology_ref(ref: Any) -> dict[str, Any] | None:
    """把 Agent 写的本体引用归一化成可解析的 `target_type` + `target_key`。

    历史坑（2026-09-20 取证）：Agent 按 `{"entity_key": ..., "attribute_key": ...}` 写引用，
    而明细引用落库要求 `target_type` + `target_key`；缺类型时旧实现直接丢弃，全平台
    153 条带引用的资产只落了 13 行明细。这里按字段推断类型，不再要求调用方显式写类型。
    """

    if isinstance(ref, Mapping):
        raw = dict(ref)
    else:
        raw = {"target_key": _text(ref)}
    if not raw:
        return None

    explicit_type = next((_text(raw.get(key)) for key in _TYPE_KEYS if _text(raw.get(key))), "")
    entity_key = next((_text(raw.get(key)) for key in _ENTITY_KEYS if _text(raw.get(key))), "")
    attribute_key = next((_text(raw.get(key)) for key in _ATTRIBUTE_KEYS if _text(raw.get(key))), "")
    target_key = next((_text(raw.get(key)) for key in _TARGET_KEYS if _text(raw.get(key))), "")

    target_type = _TYPE_ALIASES.get(explicit_type.casefold(), "")
    if not target_type:
        if attribute_key:
            target_type = "attribute"
        elif entity_key:
            target_type = "object"
        elif "." in target_key:
            target_type = "attribute"
    if not target_type:
        return None

    if target_type == "attribute":
        if not target_key:
            target_key = attribute_key
        if target_key and "." not in target_key and entity_key:
            target_key = f"{entity_key}.{target_key}"
        if not target_key:
            return None
        if "." in target_key:
            entity_key = entity_key or target_key.split(".", 1)[0]
            attribute_key = attribute_key or target_key.split(".", 1)[1]
    elif target_type == "object":
        target_key = target_key or entity_key
    if not target_key:
        return None

    metadata = dict(raw)
    metadata.update({"target_type": target_type, "target_key": target_key})
    if entity_key:
        metadata.setdefault("className", entity_key)
        metadata.setdefault("class_name", entity_key)
    if attribute_key:
        metadata.setdefault("attributeName", attribute_key)
        metadata.setdefault("attribute_name", attribute_key)

    return {
        "target_type": target_type,
        "target_key": target_key,
        "role": _text(raw.get("role")) or "explains",
        "metadata": metadata,
    }


async def load_ontology_index(db: AsyncSession, *, project_id: int) -> dict[str, Any]:
    """读项目本体的对象/属性索引（只读，供引用解析与值域比对）。"""

    entity_rows = (
        await db.execute(
            select(
                OntologyEntity.id,
                OntologyEntity.entity_key,
                OntologyEntity.name_zh,
                OntologyEntity.name_en,
                OntologyEntity.description,
            ).where(OntologyEntity.project_id == int(project_id))
        )
    ).all()
    entities_by_key: dict[str, dict[str, Any]] = {}
    entity_key_by_id: dict[int, str] = {}
    for row in entity_rows:
        payload = {
            "id": row.id,
            "entity_key": _text(row.entity_key),
            "name_zh": _text(row.name_zh),
            "name_en": _text(row.name_en),
            "description": _text(row.description),
        }
        for key in (row.entity_key, row.name_en, row.name_zh):
            key = _text(key)
            if key:
                entities_by_key.setdefault(key.casefold(), payload)
        entity_key_by_id[int(row.id)] = payload["entity_key"]

    attribute_rows = (
        await db.execute(
            select(
                OntologyAttribute.entity_id,
                OntologyAttribute.attr_key,
                OntologyAttribute.name_zh,
                OntologyAttribute.name_en,
                OntologyAttribute.description,
            )
            .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
            .where(OntologyEntity.project_id == int(project_id))
        )
    ).all()
    attributes_by_target: dict[str, dict[str, Any]] = {}
    attributes_by_name: dict[str, dict[str, Any]] = {}
    for row in attribute_rows:
        entity_key = entity_key_by_id.get(int(row.entity_id), "")
        attr_key = _text(row.attr_key)
        payload = {
            "entity_key": entity_key,
            "attr_key": attr_key,
            "target_key": f"{entity_key}.{attr_key}".strip("."),
            "name_zh": _text(row.name_zh),
            "name_en": _text(row.name_en),
            "description": _text(row.description),
        }
        if payload["target_key"]:
            attributes_by_target.setdefault(payload["target_key"].casefold(), payload)
        for name in (row.name_zh, row.name_en):
            name = _text(name)
            if name:
                attributes_by_name.setdefault(name.casefold(), payload)

    return {
        "entities_by_key": entities_by_key,
        "attributes_by_target": attributes_by_target,
        "attributes_by_name": attributes_by_name,
    }


def resolve_ontology_ref(ref: Mapping[str, Any], index: Mapping[str, Any]) -> dict[str, Any] | None:
    """把一个已归一化的引用解析到本体条目；解析不到返回 None。"""

    target_type = _text(ref.get("target_type"))
    target_key = _text(ref.get("target_key"))
    if not target_type or not target_key:
        return None
    if target_type == "object":
        entity = (index.get("entities_by_key") or {}).get(target_key.casefold())
        return {"kind": "object", "key": target_key, "entry": entity} if entity else None
    if target_type == "attribute":
        attribute = (index.get("attributes_by_target") or {}).get(target_key.casefold())
        if attribute:
            return {"kind": "attribute", "key": attribute["target_key"], "entry": attribute}
        return None
    # 关系/域/流程的引用当前不做存在性校验（本体侧索引未覆盖），只回显
    return {"kind": target_type, "key": target_key, "entry": None, "unchecked": True}


def _asset_refs(asset: Mapping[str, Any]) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for raw in asset.get("ontology_refs") or []:
        normalized = normalize_ontology_ref(raw)
        if normalized:
            refs.append(normalized)
    return refs


def _asset_text(asset: Mapping[str, Any]) -> str:
    aliases = "、".join(_text(item) for item in (asset.get("aliases") or []) if _text(item))
    return "\n".join(part for part in (_text(asset.get("name")), aliases, _text(asset.get("description"))) if part)


def _is_bare_restatement(asset: Mapping[str, Any]) -> bool:
    """名称复述判据：没有别名，且说明短到不足以承载「与相邻概念的边界」。"""

    aliases = asset.get("aliases")
    if isinstance(aliases, str):
        if _text(aliases):
            return False
    else:
        for alias in aliases or []:
            if _text(alias):
                return False
    return len(_text(asset.get("description"))) < BARE_RESTATEMENT_MAX_DESCRIPTION


def _candidate(
    *,
    asset: Mapping[str, Any],
    reasons: Iterable[str],
    detail: str,
    similarity: float | None = None,
) -> dict[str, Any] | None:
    codes = list(dict.fromkeys(code for code in reasons if code))
    if not codes:
        return None
    return {
        "asset_id": asset.get("id"),
        "asset_type": _text(asset.get("asset_type")),
        "asset_name": _text(asset.get("name")),
        "reason_codes": codes,
        "reason_labels": [REASON_LABELS.get(code, code) for code in codes],
        "similarity": similarity,
        "detail": detail,
        "next_step": "；".join(
            dict.fromkeys(REASON_STEP for code in codes if (REASON_STEP := REASON_NEXT_STEP.get(code)))
        ),
    }


def compare_asset_with_ontology(
    asset: Mapping[str, Any],
    *,
    ontology_index: Mapping[str, Any],
) -> tuple[list[str], list[str], list[str]]:
    """返回 (原因码, 说明片段, 已解析到的本体目标)。

    只做确定性判断：值域是否被复述、名称是否等于本体条目中文名且无别名/边界说明。
    """

    reasons: list[str] = []
    details: list[str] = []
    resolved_targets: list[str] = []

    for ref in _asset_refs(asset):
        resolved = resolve_ontology_ref(ref, ontology_index)
        if not resolved:
            continue
        if resolved.get("entry"):
            resolved_targets.append(_text(resolved.get("key")))
        if resolved.get("kind") != "attribute":
            continue
        entry = resolved.get("entry") or {}
        matched = restated_domain_values(entry.get("description"), _asset_text(asset))
        if matched:
            reasons.append("ontology_value_domain_restated")
            details.append(
                f"属性 {resolved.get('key')} 的说明已列出值域，"
                f"本条又列了一遍：{'、'.join(matched[:MAX_DETAIL_VALUES])}"
            )

    name = _text(asset.get("name"))
    if name and _is_bare_restatement(asset):
        attribute = (ontology_index.get("attributes_by_name") or {}).get(name.casefold())
        if attribute:
            reasons.append("same_name_as_ontology_attribute")
            details.append(
                f"名称与本体属性「{attribute.get('name_zh') or attribute.get('attr_key')}」"
                f"（{attribute.get('target_key')}）相同，且没有别名或边界说明"
            )
        else:
            entity = (ontology_index.get("entities_by_key") or {}).get(name.casefold())
            if entity:
                reasons.append("same_name_as_ontology_object")
                details.append(
                    f"名称与本体对象「{entity.get('name_zh') or entity.get('entity_key')}」相同，"
                    "且没有别名或边界说明"
                )

    return reasons, details, resolved_targets


def compare_asset_with_existing(
    asset: Mapping[str, Any],
    *,
    existing_assets: Iterable[Mapping[str, Any]],
    ontology_index: Mapping[str, Any],
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
) -> tuple[list[str], list[str], float | None]:
    """与已有问数语义比对：跨通道引用同一本体要素、或名称高度相似。"""

    reasons: list[str] = []
    details: list[str] = []
    best: float | None = None

    own_type = _text(asset.get("asset_type"))
    own_name = _text(asset.get("name"))
    own_id = asset.get("id")
    own_targets = {
        _text(resolved.get("key"))
        for ref in _asset_refs(asset)
        if (resolved := resolve_ontology_ref(ref, ontology_index)) and resolved.get("entry")
    }
    for other in existing_assets:
        other_name = _text(other.get("name"))
        if not other_name:
            continue
        if own_id and other.get("id") and int(other["id"]) == int(own_id):
            continue
        other_type = _text(other.get("asset_type"))
        if own_targets and other_type and other_type != own_type:
            other_targets = {
                _text(resolved.get("key"))
                for ref in _asset_refs(other)
                if (resolved := resolve_ontology_ref(ref, ontology_index)) and resolved.get("entry")
            }
            shared = sorted(own_targets & other_targets)
            if shared:
                reasons.append("other_channel_same_target")
                details.append(
                    f"同一本体要素 {'、'.join(shared)} 已被「{other_type}:{other_name}」引用，本条是另一种通道"
                )
        similarity = name_similarity(own_name, other_name)
        if normalized_name(own_name) and normalized_name(own_name) == normalized_name(other_name):
            # 同名（多为 term 与 rule 各写一遍同一件事）：确定性信号，不靠相似度阈值
            similarity = 1.0
        if similarity >= similarity_threshold:
            best = similarity if best is None else max(best, similarity)
            reasons.append("existing_semantic_similar")
            details.append(f"与已有「{other_type}:{other_name}」名称相似度 {similarity}")

    return reasons, details, best


async def build_semantic_overlap_report(
    db: AsyncSession,
    *,
    project_id: int,
    assets: list[Mapping[str, Any]],
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    limit: int = MAX_ITEMS,
) -> dict[str, Any]:
    """对本次保存的问数语义产出「重复候选 + 未解析引用」报告（只读、不阻断）。"""

    saved = [item for item in (assets or []) if isinstance(item, Mapping)]
    if not saved:
        return {
            "unresolved_ontology_refs": [],
            "overlap_candidates": {"counts": {}, "items": [], "hint": "", "truncated": False},
        }

    ontology_index = await load_ontology_index(db, project_id=project_id)
    saved_ids = {int(item["id"]) for item in saved if item.get("id")}
    existing_rows = (
        await db.execute(
            select(AnalyticsSemanticAsset)
            .where(AnalyticsSemanticAsset.project_id == int(project_id))
            .order_by(AnalyticsSemanticAsset.id.desc())
            .limit(MAX_EXISTING_ASSETS)
        )
    ).scalars().all()
    existing: list[dict[str, Any]] = []
    for row in existing_rows:
        if row.id in saved_ids:
            continue
        existing.append(
            {
                "id": row.id,
                "asset_type": row.asset_type,
                "name": row.name,
                "description": row.description or "",
                "aliases": row.aliases or [],
                "ontology_refs": row.ontology_refs or [],
            }
        )
    # 本批次内部也互为比对对象（一次提交里的 term/rule 常写同一件事）
    existing.extend(item for item in saved if item.get("id"))

    unresolved: list[dict[str, Any]] = []
    for asset in saved:
        for ref in _asset_refs(asset):
            resolved = resolve_ontology_ref(ref, ontology_index)
            if resolved and (resolved.get("entry") or resolved.get("unchecked")):
                continue
            unresolved.append(
                {
                    "asset_id": asset.get("id"),
                    "asset_name": _text(asset.get("name")),
                    "target_type": ref.get("target_type"),
                    "target_key": ref.get("target_key"),
                    "reason": "本体里没有这个对象或属性，引用无法解析",
                }
            )

    knowledge_names: dict[str, dict[str, Any]] = {}
    term_rows = (
        await db.execute(
            select(KnowledgeTerm.id, KnowledgeTerm.term)
            .where(KnowledgeTerm.project_id == int(project_id))
            .limit(MAX_KNOWLEDGE_NAMES)
        )
    ).all()
    for row in term_rows:
        key = normalized_name(row.term)
        if key:
            knowledge_names.setdefault(key, {"kind": "term", "name": _text(row.term)})
    rule_rows = (
        await db.execute(
            select(KnowledgeRule.id, KnowledgeRule.name)
            .where(KnowledgeRule.project_id == int(project_id))
            .limit(MAX_KNOWLEDGE_NAMES)
        )
    ).all()
    for row in rule_rows:
        key = normalized_name(row.name)
        if key:
            knowledge_names.setdefault(key, {"kind": "rule", "name": _text(row.name)})

    counts: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for asset in saved:
        reasons, details, _targets = compare_asset_with_ontology(asset, ontology_index=ontology_index)
        pair_reasons, pair_details, similarity = compare_asset_with_existing(
            asset,
            existing_assets=existing,
            ontology_index=ontology_index,
            similarity_threshold=similarity_threshold,
        )
        reasons = [*reasons, *pair_reasons]
        details = [*details, *pair_details]
        knowledge_hit = knowledge_names.get(normalized_name(asset.get("name")))
        if knowledge_hit:
            reasons.append("knowledge_layer_same_name")
            details.append(f"建模依据里已有同名{knowledge_hit['kind']}「{knowledge_hit['name']}」")
        candidate = _candidate(asset=asset, reasons=reasons, detail="；".join(details), similarity=similarity)
        if not candidate:
            continue
        for code in candidate["reason_codes"]:
            counts[code] = counts.get(code, 0) + 1
        items.append(candidate)

    truncated = len(items) > max(1, int(limit or MAX_ITEMS))
    return {
        "unresolved_ontology_refs": unresolved,
        "overlap_candidates": {
            "counts": {"assets_checked": len(saved), "with_overlap": len(items), **counts},
            "items": items[: max(1, int(limit or MAX_ITEMS))],
            "truncated": truncated,
            "hint": (
                "重复候选只报不拦：是否同一件事、是改写还是删除由你裁决，平台不会自动改动已保存资产。"
                "值域清单与编码映射的落点是本体属性说明（必要时补本体）与映射层枚举映射。"
            ),
        },
    }


__all__ = [
    "REASON_LABELS",
    "REASON_NEXT_STEP",
    "build_semantic_overlap_report",
    "compare_asset_with_existing",
    "compare_asset_with_ontology",
    "extract_domain_values",
    "extract_loose_domain_values",
    "load_ontology_index",
    "name_similarity",
    "normalize_ontology_ref",
    "normalized_name",
    "resolve_ontology_ref",
    "restated_domain_values",
]
