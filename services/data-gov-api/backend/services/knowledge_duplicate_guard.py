"""写入前的重复候选：把"疑似同一个东西"变成可复核的清单（确定性，不调用模型）。

背景（2026-09-19 澄清）：知识写入的**键级去重**由代码保证（规范名、英文标识、关系三元组、
依据身份键；命中即幂等合并），而**语义去重**（近义谓词、上下位、同名异义、异名同实体）
是模型在保存前结合回读自行判断的。问题在于：平台此前**不产出任何"疑似重复"候选**——
模型自觉不到位，就会留下"异名同实体"的重复；反过来，同名的两个不同实体又会被键级合并
**错误合并**（"不重复"≠"合得对"）。

本模块补的就是那张清单：**只给候选、不给结论**（是不是同一个业务实体由模型裁决），
和我们做覆盖/差集是同一套路——把"靠自觉"变成"有清单要逐条解释"。

三条口径：

1. **同键会自动合并的，不进清单**：规范名/英文标识/关系三元组完全一致时，写入本来就会幂等
   合并，无需判断；这类只报一个计数（`auto_merged`），避免把每次重跑都变成一堆"疑似重复"。
2. **进清单的都要能复核**：每条给 `reason_codes` + 中文说明 + 相似度 + 双方名称与 ID/顺序号，
   模型据此回读原文判断；相似度只用字符二元组 Dice（可复算），不用模型。
3. **不自动改数据**：本模块只读；裁决要么由模型的后续写入体现（合并/改名/换英文标识），
   要么在回复与账本里写明"确为两个实体"的依据。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_v2 import (
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeTerm,
)

logger = logging.getLogger(__name__)

DEFAULT_SIMILARITY_THRESHOLD = 0.75
DEFAULT_LIMIT_PER_KIND = 60
# 名称互相包含的最小长度：两个字的词根（"订单" ⊂ "订单商品快照"）太泛，只说明共享词根
MIN_CONTAINS_LENGTH = 3

# 与 `services/tools/adapters/knowledge.py` 的取值口径保持一致（改字段名要同步两处，
# `tests/unit/test_knowledge_duplicate_guard.py` 有测试锁住"清单里的名字=写库后的名字"）
DRAFT_OBJECT_NAME_KEYS = (
    "object_name",
    "entity_name",
    "business_object_name",
    "name",
    "display_name",
    "canonical_name",
)
DRAFT_OBJECT_ENGLISH_KEYS = ("object_name_en", "entity_name_en", "english_name", "name_en")
DRAFT_TERM_NAME_KEYS = ("term", "term_name", "business_term", "name", "display_name")
DRAFT_TERM_ENGLISH_KEYS = ("term_en", "english_name")
DRAFT_RULE_NAME_KEYS = ("name", "rule_name", "business_rule_name", "title")
DRAFT_RELATION_SUBJECT_KEYS = (
    "subject",
    "subject_name",
    "subject_entity_ref",
    "source",
    "source_name",
    "source_ref",
    "source_object",
    "source_object_name",
    "source_entity",
    "source_entity_name",
    "subject_entity",
    "subject_entity_name",
    "from",
    "from_name",
    "from_object",
    "from_object_name",
    "from_entity",
    "from_entity_name",
)
DRAFT_RELATION_OBJECT_KEYS = (
    "object",
    "object_name",
    "object_entity_ref",
    "target",
    "target_name",
    "target_ref",
    "target_object",
    "target_object_name",
    "target_entity",
    "target_entity_name",
    "object_entity",
    "object_entity_name",
    "to",
    "to_name",
    "to_object",
    "to_object_name",
    "to_entity",
    "to_entity_name",
)
DRAFT_RELATION_PREDICATE_KEYS = (
    "predicate",
    "predicate_zh",
    "relation",
    "relation_name",
    "name_zh",
    "name",
    "predicate_en",
    "name_en",
)

CANDIDATE_KINDS = ("objects", "relations", "terms", "rules")

REASON_LABELS = {
    "same_canonical_name": "规范名完全相同",
    "same_english_identifier": "英文标识归一化后相同（已去掉 af_/dim_ 等仓库前缀）",
    "alias_overlap": "一方的名称或别名出现在另一方的别名里",
    "name_contains": "名称互相包含（可能是同一实体的不同叫法，也可能是上下位对象）",
    "high_name_similarity": "名称高度相似",
    "same_relation_triple": "关系三元组完全相同（起点 + 谓词 + 终点）",
    "mirror_relation": "同一对端点上方向相反（双向关系）",
    "near_synonym_predicate": "同一对端点上谓词近义",
}

_REASON_NEXT_STEP = {
    "same_canonical_name": "同一项目内不应存在两条同规范名的条目：确认是不是同一个业务实体；确为两个实体时改用不同名称或不同英文标识。",
    "same_english_identifier": "英文标识指向同一张源表：确认按同一条目合并，或说明为什么是两个对象。",
    "alias_overlap": "别名互相冲突：确认哪一方是规范名，另一方改记为别名或术语。",
    "name_contains": "确认是同一实体的不同叫法（合并），还是上下位两个对象（保留两条并写清边界）。",
    "high_name_similarity": "名称高度相似：回读依据确认是不是同一个业务实体。",
    "same_relation_triple": "同一条关系重复登记：保留一条，说明重复来源。",
    "mirror_relation": "同一对端点上方向相反：只保留主业务方向（建模阶段也禁止双向关系）。",
    "near_synonym_predicate": "同一对端点上的近义谓词：确认为同一个业务动作就合并，确为不同动作用更准确的谓词区分。",
}

# 谓词里的名词尾巴与虚词：比较近义谓词时先剥掉（与 save_knowledge_candidates 的谓词契约同向）
_PREDICATE_NOISE = ("关系", "信息", "记录", "明细", "数据", "的", "了", "着")
_PREDICATE_TAIL = re.compile(r"(关系|信息|记录|明细|数据)+$")


def canonical_knowledge_name(value: Any) -> str:
    """规范名归一口径（与写入漏斗完全一致）。"""
    text = str(value or "").strip().lower()
    return "_".join(part for part in text.replace("-", "_").split() if part) or text


def normalize_english_identifier(value: Any) -> str:
    """英文标识归一化：去掉 `af_`/`dim_`/`fact_` 等仓库前缀并小写。

    结构化来源的表名常带仓库前缀（`af_service_order` vs `service_order`），
    去掉前缀后两者指向同一业务对象——写入漏斗的回查也用这套口径。
    """
    text = str(value or "").strip().lower()
    stripped = re.sub(r"^[a-z]{1,4}_", "", text, count=1)
    return stripped or text


def _text(value: Any) -> str:
    return str(value or "").strip()


def _first_text(item: dict[str, Any], keys: Sequence[str]) -> str:
    for key in keys:
        text = _text(item.get(key))
        if text:
            return text
    return ""


def _string_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        return [_text(entry) for entry in value if _text(entry)]
    text = _text(value)
    return [text] if text else []


def _bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[\s_\-（）()【】\[\]：:，,。.、/]+", "", str(text or "").casefold())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[index:index + 2] for index in range(len(cleaned) - 1)}


def name_similarity(left: Any, right: Any) -> float:
    """字符二元组 Dice 相似度（0~1，可复算）。

    **只用于中文名**：中文的"换个说法"通常共享字面片段，二元组够用。
    英文标识不用它——`customer_service_session` 与 `customer_service_conversation`
    字面很像却是两个对象，拉丁标识的同源判断交给"英文标识归一化后完全相同"这条精确规则。
    """
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return 0.0
    return round(2 * len(a & b) / (len(a) + len(b)), 4)


def identifier_similarity(left: Any, right: Any) -> float:
    """英文标识的 token Jaccard（0~1）：按 `_` 切词比较，不用字符二元组。"""
    a = {token for token in re.split(r"[^0-9a-z]+", str(left or "").casefold()) if token}
    b = {token for token in re.split(r"[^0-9a-z]+", str(right or "").casefold()) if token}
    if not a or not b:
        return 0.0
    return round(len(a & b) / len(a | b), 4)


def _is_cjk_text(value: Any) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", str(value or "")))


def _identifier_tokens(value: Any) -> set[str]:
    return {token for token in re.split(r"[^0-9a-z]+", str(value or "").casefold()) if token}


def _contains_relation(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """一方名称包含另一方（两边都要够长，避免"共享词根"被当成候选）。

    - 中文名：按字符包含，两边至少 `MIN_CONTAINS_LENGTH` 个字；
    - 英文标识：按 `_` 切词后的**集合包含**，且短的一侧至少两个词——
      否则 `customer` ⊂ `customer_service` 这类"共享前缀词"会刷出一堆噪声。
    """
    left_text, right_text = left.get("canonical") or "", right.get("canonical") or ""
    if not left_text or not right_text:
        return False
    if _is_cjk_text(left_text) != _is_cjk_text(right_text):
        return False
    if _is_cjk_text(left_text):
        if min(len(left_text), len(right_text)) < MIN_CONTAINS_LENGTH:
            return False
        return left_text in right_text or right_text in left_text
    left_tokens, right_tokens = _identifier_tokens(left_text), _identifier_tokens(right_text)
    if min(len(left_tokens), len(right_tokens)) < 2:
        return False
    return left_tokens < right_tokens or right_tokens < left_tokens


def _predicate_similarity(left: str, right: str) -> float:
    a = _PREDICATE_TAIL.sub("", _text(left).casefold())
    b = _PREDICATE_TAIL.sub("", _text(right).casefold())
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return name_similarity(a, b)


def _alias_index(record: dict[str, Any]) -> set[str]:
    values = set(record.get("aliases") or [])
    for key in ("name", "canonical"):
        text = _text(record.get(key))
        if text:
            values.add(text)
    return {value.casefold() for value in values if _text(value)}


def _relation_endpoints(record: dict[str, Any]) -> tuple[str, str]:
    return _text(record.get("subject_id")), _text(record.get("object_id"))


def _record_stub(record: dict[str, Any]) -> dict[str, Any]:
    stub = {
        "source": record.get("source") or "existing",
        "knowledge_id": record.get("knowledge_id"),
        "index": record.get("index"),
        "name": record.get("name") or "",
    }
    if record.get("english_name"):
        stub["english_name"] = record["english_name"]
    if record.get("aliases"):
        stub["aliases"] = list(record["aliases"])[:8]
    if record.get("kind") == "relations":
        stub["subject"] = record.get("subject_name") or ""
        stub["predicate"] = record.get("predicate") or ""
        stub["object"] = record.get("object_name") or ""
    return stub


def _alias_values(record: dict[str, Any]) -> set[str]:
    return {value.casefold() for value in (record.get("aliases") or []) if _text(value)}


def _object_pair_reasons(left: dict[str, Any], right: dict[str, Any], threshold: float) -> tuple[list[str], Optional[float]]:
    reasons: list[str] = []
    similarity: Optional[float] = None
    left_canonical, right_canonical = left.get("canonical") or "", right.get("canonical") or ""
    left_english, right_english = left.get("english") or "", right.get("english") or ""

    if left_canonical and left_canonical == right_canonical:
        reasons.append("same_canonical_name")
    if left_english and right_english and left_english == right_english and left_canonical != right_canonical:
        reasons.append("same_english_identifier")
    # 别名冲突：一方的别名落在另一方的名称/别名里（只有名称相同不算，那是同规范名）
    if (_alias_values(left) & _alias_index(right)) or (_alias_values(right) & _alias_index(left)):
        reasons.append("alias_overlap")
    if _contains_relation(left, right):
        reasons.append("name_contains")
    if not reasons and _is_cjk_text(left.get("name")) and _is_cjk_text(right.get("name")):
        similarity = name_similarity(left.get("name"), right.get("name"))
        if similarity >= threshold:
            reasons.append("high_name_similarity")
    return reasons, similarity


def _relation_pair_reasons(left: dict[str, Any], right: dict[str, Any]) -> tuple[list[str], Optional[float]]:
    reasons: list[str] = []
    left_pair, right_pair = _relation_endpoints(left), _relation_endpoints(right)
    if not all(left_pair) or not all(right_pair):
        return reasons, None
    same_direction = left_pair == right_pair
    mirror = left_pair == (right_pair[1], right_pair[0])
    if not same_direction and not mirror:
        return reasons, None
    left_predicate = _text(left.get("predicate"))
    right_predicate = _text(right.get("predicate"))
    similarity = _predicate_similarity(left_predicate, right_predicate)
    if same_direction and left_predicate.casefold() == right_predicate.casefold():
        reasons.append("same_relation_triple")
    elif mirror and similarity >= 0.6:
        reasons.append("mirror_relation")
    elif similarity >= 0.6:
        reasons.append("near_synonym_predicate")
    return reasons, (similarity if reasons else None)


def _pair_reasons(kind: str, left: dict[str, Any], right: dict[str, Any], threshold: float):
    if kind == "relations":
        return _relation_pair_reasons(left, right)
    return _object_pair_reasons(left, right, threshold)


def _auto_keys(record: dict[str, Any]) -> set[tuple[str, ...]]:
    """写入漏斗会**自动合并**的键（命中即幂等，不需要模型判断）。"""
    if record.get("kind") == "relations":
        subject, target = _relation_endpoints(record)
        predicate = _text(record.get("predicate")).casefold()
        if subject and target and predicate:
            return {("relation", subject, predicate, target)}
        return set()
    keys: set[tuple[str, ...]] = set()
    canonical = record.get("canonical") or ""
    if canonical:
        keys.add(("canonical", canonical))
    english = record.get("english") or ""
    if english:
        keys.add(("english", english))
    return keys


def _ordered(left: dict[str, Any], right: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    left_key = (str(left.get("source")), int(left.get("index") or 0), int(left.get("knowledge_id") or 0), str(left.get("name")))
    right_key = (str(right.get("source")), int(right.get("index") or 0), int(right.get("knowledge_id") or 0), str(right.get("name")))
    return (left, right) if left_key <= right_key else (right, left)


def detect_duplicate_pairs(
    records_by_kind: dict[str, list[dict[str, Any]]],
    *,
    only_touching: Optional[str] = None,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    limit_per_kind: int = DEFAULT_LIMIT_PER_KIND,
) -> dict[str, Any]:
    """对每个类型两两比对，产出疑似重复候选（纯函数，便于单测与复算）。

    `only_touching="incoming"` 时只保留至少一端是本次提交候选的配对（写前检查用）；
    不传则连存量内部配对一起报（项目体检用）。
    """
    threshold = min(max(float(similarity_threshold or DEFAULT_SIMILARITY_THRESHOLD), 0.3), 0.99)
    cap = max(1, int(limit_per_kind or DEFAULT_LIMIT_PER_KIND))
    duplicates: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    truncated: dict[str, bool] = {}
    auto_merged: dict[str, int] = {}

    for kind, records in (records_by_kind or {}).items():
        entries = [item for item in (records or []) if isinstance(item, dict)]
        merged_incoming: set[Any] = set()

        pairs: list[dict[str, Any]] = []
        seen: set[tuple[Any, Any, tuple[str, ...]]] = set()
        for index, left in enumerate(entries):
            for right in entries[index + 1:]:
                if only_touching == "incoming" and left.get("source") != "incoming" and right.get("source") != "incoming":
                    continue
                # 同键：写入漏斗本来就会幂等合并（本次候选侧只计数），存量内部重复则如实报出来
                if _auto_keys(left) & _auto_keys(right) and (
                    left.get("source") == "incoming" or right.get("source") == "incoming"
                ):
                    for candidate in (left, right):
                        if candidate.get("source") == "incoming":
                            merged_incoming.add(candidate.get("index"))
                    continue
                reasons, similarity = _pair_reasons(kind, left, right, threshold)
                if not reasons:
                    continue
                ordered_left, ordered_right = _ordered(left, right)
                signature = (
                    ordered_left.get("knowledge_id") if ordered_left.get("source") == "existing" else ordered_left.get("index"),
                    ordered_right.get("knowledge_id") if ordered_right.get("source") == "existing" else ordered_right.get("index"),
                    tuple(reasons),
                )
                if signature in seen:
                    continue
                seen.add(signature)
                pairs.append(
                    {
                        "kind": kind,
                        "reason_codes": reasons,
                        "reason_labels": [REASON_LABELS.get(code, code) for code in reasons],
                        "similarity": similarity,
                        "similarity_method": "char_bigram_dice" if similarity is not None else None,
                        "left": _record_stub(ordered_left),
                        "right": _record_stub(ordered_right),
                        "next_step": "；".join(
                            dict.fromkeys(_REASON_NEXT_STEP.get(code, "") for code in reasons if _REASON_NEXT_STEP.get(code))
                        ),
                    }
                )
        pairs.sort(key=lambda item: (-float(item.get("similarity") or 0.0), str(item["left"].get("name")), str(item["right"].get("name"))))
        duplicates[kind] = pairs[:cap]
        counts[kind] = len(pairs)
        truncated[kind] = len(pairs) > len(duplicates[kind])
        auto_merged[kind] = len(merged_incoming)
    return {
        "duplicates": duplicates,
        "counts": counts,
        "truncated": truncated,
        "auto_merged": auto_merged,
    }


def build_incoming_records(draft: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """把本次提交的知识草案转成判重记录（字段口径与写入漏斗一致）。"""
    records: dict[str, list[dict[str, Any]]] = {kind: [] for kind in CANDIDATE_KINDS}

    def _is_mutation(item: dict[str, Any]) -> bool:
        return str(item.get("operation") or "").strip().casefold() in {"update", "delete"}

    for index, item in enumerate(draft.get("objects") or []):
        if not isinstance(item, dict) or _is_mutation(item):
            continue
        name = _first_text(item, DRAFT_OBJECT_NAME_KEYS)
        if not name:
            continue
        english = _first_text(item, DRAFT_OBJECT_ENGLISH_KEYS)
        records["objects"].append(
            {
                "kind": "objects",
                "source": "incoming",
                "index": index,
                "knowledge_id": None,
                "name": name,
                "canonical": canonical_knowledge_name(name),
                "english": normalize_english_identifier(english) if english else "",
                "aliases": _string_list(item.get("aliases")),
            }
        )
    for index, item in enumerate(draft.get("terms") or []):
        if not isinstance(item, dict) or _is_mutation(item):
            continue
        name = _first_text(item, DRAFT_TERM_NAME_KEYS)
        if not name:
            continue
        english = _first_text(item, DRAFT_TERM_ENGLISH_KEYS)
        records["terms"].append(
            {
                "kind": "terms",
                "source": "incoming",
                "index": index,
                "knowledge_id": None,
                "name": name,
                "canonical": canonical_knowledge_name(name),
                "english": normalize_english_identifier(english) if english else "",
                "aliases": _string_list(item.get("aliases")),
            }
        )
    for index, item in enumerate(draft.get("rules") or []):
        if not isinstance(item, dict) or _is_mutation(item):
            continue
        name = _first_text(item, DRAFT_RULE_NAME_KEYS)
        if not name:
            continue
        records["rules"].append(
            {
                "kind": "rules",
                "source": "incoming",
                "index": index,
                "knowledge_id": None,
                "name": name,
                "canonical": canonical_knowledge_name(name),
                "english": "",
                "aliases": [],
            }
        )
    for index, item in enumerate(draft.get("relations") or []):
        if not isinstance(item, dict) or _is_mutation(item):
            continue
        subject = _first_text(item, DRAFT_RELATION_SUBJECT_KEYS)
        target = _first_text(item, DRAFT_RELATION_OBJECT_KEYS)
        predicate = _first_text(item, DRAFT_RELATION_PREDICATE_KEYS)
        if not subject or not target or not predicate:
            continue
        records["relations"].append(
            {
                "kind": "relations",
                "source": "incoming",
                "index": index,
                "knowledge_id": None,
                "name": f"{subject}-{predicate}-{target}",
                "canonical": "",
                "english": "",
                "aliases": [],
                "subject_name": subject,
                "object_name": target,
                "predicate": predicate,
                # 端点用名称参与比对（本次候选的对象 ID 由写入漏斗解析）
                "subject_id": f"name:{canonical_knowledge_name(subject)}",
                "object_id": f"name:{canonical_knowledge_name(target)}",
            }
        )
    return records


async def load_existing_records(session: AsyncSession, *, project_id: int) -> dict[str, list[dict[str, Any]]]:
    """轻量加载项目已有知识（只取判重需要的字段，不拉属性与依据）。"""
    project = int(project_id)
    objects = (
        await session.execute(
            select(
                KnowledgeObject.id,
                KnowledgeObject.canonical_name,
                KnowledgeObject.display_name,
                KnowledgeObject.english_name,
            ).where(KnowledgeObject.project_id == project)
        )
    ).all()
    terms = (
        await session.execute(
            select(
                KnowledgeTerm.id,
                KnowledgeTerm.term,
                KnowledgeTerm.english_name,
                KnowledgeTerm.aliases_json,
                KnowledgeTerm.related_object_id,
            ).where(KnowledgeTerm.project_id == project)
        )
    ).all()
    rules = (
        await session.execute(
            select(KnowledgeRule.id, KnowledgeRule.name).where(KnowledgeRule.project_id == project)
        )
    ).all()
    relations = (
        await session.execute(
            select(
                KnowledgeRelation.id,
                KnowledgeRelation.subject_object_id,
                KnowledgeRelation.predicate,
                KnowledgeRelation.object_object_id,
            ).where(KnowledgeRelation.project_id == project)
        )
    ).all()

    name_by_object_id = {int(row[0]): _text(row[2]) or _text(row[1]) for row in objects}
    # 对象本身没有别名字段：别名来自挂在它身上的术语（术语表是别名的登记处）
    aliases_by_object_id: dict[int, list[str]] = {}
    for row in terms:
        related = row[4]
        if related is None:
            continue
        bucket = aliases_by_object_id.setdefault(int(related), [])
        bucket.extend([_text(row[1])])
        bucket.extend(_string_list(row[3]))

    records: dict[str, list[dict[str, Any]]] = {kind: [] for kind in CANDIDATE_KINDS}
    for row in objects:
        name = _text(row[2]) or _text(row[1])
        records["objects"].append(
            {
                "kind": "objects",
                "source": "existing",
                "index": None,
                "knowledge_id": int(row[0]),
                "name": name,
                "canonical": canonical_knowledge_name(row[1] or name),
                "english": normalize_english_identifier(row[3]) if _text(row[3]) else "",
                "aliases": aliases_by_object_id.get(int(row[0]), []),
            }
        )
    for row in terms:
        records["terms"].append(
            {
                "kind": "terms",
                "source": "existing",
                "index": None,
                "knowledge_id": int(row[0]),
                "name": _text(row[1]),
                "canonical": canonical_knowledge_name(row[1]),
                "english": normalize_english_identifier(row[2]) if _text(row[2]) else "",
                "aliases": _string_list(row[3]),
            }
        )
    for row in rules:
        records["rules"].append(
            {
                "kind": "rules",
                "source": "existing",
                "index": None,
                "knowledge_id": int(row[0]),
                "name": _text(row[1]),
                "canonical": canonical_knowledge_name(row[1]),
                "english": "",
                "aliases": [],
            }
        )
    for row in relations:
        subject_id, target_id = int(row[1]), int(row[3])
        records["relations"].append(
            {
                "kind": "relations",
                "source": "existing",
                "index": None,
                "knowledge_id": int(row[0]),
                "name": f"{name_by_object_id.get(subject_id, subject_id)}-{_text(row[2])}-{name_by_object_id.get(target_id, target_id)}",
                "canonical": "",
                "english": "",
                "aliases": [],
                "subject_name": name_by_object_id.get(subject_id, str(subject_id)),
                "object_name": name_by_object_id.get(target_id, str(target_id)),
                "predicate": _text(row[2]),
                "subject_id": f"obj:{subject_id}",
                "object_id": f"obj:{target_id}",
            }
        )
    return records


def _duplicate_hints() -> list[str]:
    return [
        "疑似重复只是候选：是不是同一个业务实体由你裁决，平台不会自动合并（同键写入本来就幂等合并，已单列在 auto_merged）。",
        "相似度只对**中文名**算（字符二元组 Dice，`similarity_method=char_bigram_dice`），用来排序线索，不是「是不是同一个东西」的判据；英文标识不做模糊相似——它同源与否由「英文标识归一化后完全相同」这条精确规则判断。",
        "确认为两个实体时，请在回复与账本里写明依据（边界、职责、生命周期差异）；确认为同一实体时，按同一条目提交（同名或同英文标识）即可幂等合并。",
    ]


async def inspect_knowledge_duplicates(
    session: AsyncSession,
    *,
    project_id: int,
    kinds: Optional[Iterable[str]] = None,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    limit_per_kind: int = DEFAULT_LIMIT_PER_KIND,
) -> dict[str, Any]:
    """项目级疑似重复体检（只读）：存量知识里有哪些"疑似同一个东西"。"""
    selected = [kind for kind in CANDIDATE_KINDS if kind in set(kinds or CANDIDATE_KINDS)]
    records = await load_existing_records(session, project_id=int(project_id))
    result = detect_duplicate_pairs(
        {kind: records.get(kind) or [] for kind in selected},
        similarity_threshold=similarity_threshold,
        limit_per_kind=limit_per_kind,
    )
    return {
        "success": True,
        "project_id": int(project_id),
        "kinds": selected,
        "similarity_threshold": similarity_threshold,
        "scanned": {kind: len(records.get(kind) or []) for kind in selected},
        **result,
        "hints": _duplicate_hints(),
    }


def _resolve_incoming_relation_endpoints(
    incoming: dict[str, list[dict[str, Any]]],
    existing: dict[str, list[dict[str, Any]]],
) -> None:
    """把本次候选关系的端点名称换成已有对象的 ID，才能和库里的关系对齐比较。

    端点在本轮是**名称**（对象 ID 由写入漏斗解析），已有关系是对象 ID；不换算的话
    "写前检查"只能发现本次批量内部的重复，发现不了"与库里已有关系重复"。
    换算不了的（新对象）保留名称键，至少还能比出候选彼此之间的重复。
    """
    by_name: dict[str, str] = {}
    for record in existing.get("objects") or []:
        keys = {record.get("canonical") or ""}
        keys.update(canonical_knowledge_name(alias) for alias in record.get("aliases") or [])
        for key in keys:
            if key:
                by_name.setdefault(key, f"obj:{record.get('knowledge_id')}")
    for record in incoming.get("relations") or []:
        for side in ("subject_id", "object_id"):
            value = _text(record.get(side))
            if not value.startswith("name:"):
                continue
            resolved = by_name.get(value[len("name:"):])
            if resolved:
                record[side] = resolved


async def find_write_time_duplicates(
    session: AsyncSession,
    *,
    project_id: int,
    draft: dict[str, Any],
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    limit_per_kind: int = DEFAULT_LIMIT_PER_KIND,
) -> dict[str, Any]:
    """写前检查：本次提交的候选 × 已有知识，以及候选彼此之间。

    返回体进工具结果（不阻断写入）：`duplicates` 是需要模型逐条裁决的候选，
    `auto_merged` 是同键会被幂等合并的条数（无需判断）。
    """
    incoming = build_incoming_records(draft)
    selected = [kind for kind in CANDIDATE_KINDS if incoming.get(kind)]
    if not selected:
        return {"duplicates": {}, "counts": {}, "truncated": {}, "auto_merged": {}, "kinds": []}
    existing = await load_existing_records(session, project_id=int(project_id))
    _resolve_incoming_relation_endpoints(incoming, existing)
    merged_records = {
        kind: [*(existing.get(kind) or []), *(incoming.get(kind) or [])] for kind in selected
    }
    result = detect_duplicate_pairs(
        merged_records,
        only_touching="incoming",
        similarity_threshold=similarity_threshold,
        limit_per_kind=limit_per_kind,
    )
    return {
        **result,
        "kinds": selected,
        "similarity_threshold": similarity_threshold,
        "submitted": {kind: len(incoming.get(kind) or []) for kind in selected},
        "hints": _duplicate_hints(),
    }
