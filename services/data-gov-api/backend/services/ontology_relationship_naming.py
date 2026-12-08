"""Batch relationship predicate naming through the governed lightweight model."""

from __future__ import annotations

import json
import re
from typing import Any, Sequence

from services.ai_relationship_direction import review_relationship_direction
from services.ontology_relation_naming import normalize_edge_name
from services.relationship_predicate_contract import (
    RelationshipPredicateContractError,
    normalize_relationship_predicate as normalize_predicate_value,
)


def _compact(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


MAX_RELATIONSHIP_NAME_BATCH_SIZE = 100


class RelationshipNamingContractError(ValueError):
    """Raised when a naming request or model response violates the contract."""


def _json_object_from_text(text: Any) -> dict[str, Any]:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    candidates = [raw]
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        candidates.append(raw[start : end + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(value, dict):
            return value
    raise RelationshipNamingContractError("轻量模型未返回合法 JSON 对象")


def normalize_relationship_predicate(
    payload: dict[str, Any],
    *,
    endpoint_names: tuple[str | None, ...] = (),
    allow_insufficient_evidence: bool = False,
    allow_single_language: bool = False,
) -> dict[str, str]:
    """Validate and normalize one pure relationship predicate suggestion.

    ``allow_single_language`` 只给「手动关系弹框」这类单对命名入口用：用户就看着这个
    弹框，模型只给出中文（或只给英文）时保留这一侧、另一侧留空，比整条作废更有价值。
    批量/建模链路保持「中英文必须同时提供或同时留空」的严格判定。
    """

    predicate_zh = str(
        payload.get("predicate_zh") or payload.get("edge_alias") or ""
    ).strip()
    predicate_en = str(
        payload.get("predicate_en") or payload.get("edge_name") or ""
    ).strip()
    description = str(payload.get("description") or "").strip()[:300]

    if not predicate_zh and not predicate_en:
        if allow_insufficient_evidence and description:
            return {
                "predicate_zh": "",
                "predicate_en": "",
                "description": description,
            }
        raise RelationshipNamingContractError("中英文关系谓词不能为空")
    if (not predicate_zh or not predicate_en) and not allow_single_language:
        raise RelationshipNamingContractError("中英文关系谓词必须同时提供或同时留空")

    if predicate_zh:
        try:
            predicate_zh = normalize_predicate_value(
                predicate_zh,
                language="zh",
                endpoint_names=endpoint_names,
                field_name="predicate_zh",
            )
        except RelationshipPredicateContractError as exc:
            raise RelationshipNamingContractError(str(exc)) from exc
    if predicate_en:
        try:
            predicate_en = normalize_predicate_value(
                predicate_en,
                language="en",
                endpoint_names=endpoint_names,
                field_name="predicate_en",
            )
        except RelationshipPredicateContractError as exc:
            raise RelationshipNamingContractError(str(exc)) from exc

    return {
        "predicate_zh": predicate_zh,
        "predicate_en": predicate_en,
        "description": description,
    }


def _endpoint_names(candidate: dict[str, Any]) -> tuple[str | None, ...]:
    source = (
        candidate.get("source_entity")
        if isinstance(candidate.get("source_entity"), dict)
        else {}
    )
    target = (
        candidate.get("target_entity")
        if isinstance(candidate.get("target_entity"), dict)
        else {}
    )
    return (
        candidate.get("source_entity_key"),
        candidate.get("target_entity_key"),
        source.get("entity_key"),
        source.get("name_zh"),
        source.get("name_en"),
        target.get("entity_key"),
        target.get("name_zh"),
        target.get("name_en"),
    )


def _repair_endpoint_repetition(
    predicate_zh: str,
    predicate_en: str,
    endpoint_names: Sequence[Any],
) -> tuple[str, str]:
    """Best-effort strip endpoint names from a predicate to salvage it.

    The lightweight model frequently re-embeds an endpoint name into the
    predicate (e.g. 资产处置 / purchasesPurchaseOrder).  Removing the endpoint
    fragments is deterministic and safe here because the remaining text is
    re-validated by ``normalize_relationship_predicate`` afterwards; if the
    stripped result is still not a valid pure predicate it is deferred.
    """
    repaired_zh = predicate_zh
    repaired_en = predicate_en
    for raw in endpoint_names:
        name = _compact(raw)
        if len(name) < 2:
            continue
        if name.isascii() and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", name):
            # 英文端点只按前缀/后缀剥离（清晰的拼接形态），不碰谓词词干内部，
            # 避免把 purchases 里的 purchase 误剥成 s。
            pattern = re.escape(name)
            repaired_en = re.sub(
                pattern + r"$", "", repaired_en, flags=re.IGNORECASE
            )
            repaired_en = re.sub(
                r"^" + pattern, "", repaired_en, flags=re.IGNORECASE
            )
        else:
            # 中文端点按完整名 + 后缀剥离；结果仍会重校验，不合规再置空。
            repaired_zh = repaired_zh.replace(name, "")
            for start in range(1, len(name) - 1):
                repaired_zh = repaired_zh.replace(name[start:], "")
    return repaired_zh.strip(), repaired_en.strip()


def _bounded_direction_facts(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict) or not value:
        return None
    bounded: dict[str, Any] = {}
    for key in (
        "foreign_key_holder",
        "from_table",
        "from_field",
        "to_table",
        "to_field",
        "note",
    ):
        raw = value.get(key)
        if raw in (None, "", [], {}):
            continue
        text = str(raw).strip()
        bounded[key] = text[:200] if text else None
    return {key: item for key, item in bounded.items() if item}


def _model_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    evidence: list[str] = []
    for item in list(candidate.get("evidence") or [])[:8]:
        if isinstance(item, str):
            text = item.strip()
        else:
            text = json.dumps(item, ensure_ascii=False, default=str)
        if text:
            evidence.append(text[:500])
    direction_facts = _bounded_direction_facts(candidate.get("direction_facts"))
    cardinality = str(candidate.get("cardinality") or "").strip()[:64]
    # naming_mode=manual_entry：用户在关系弹框里点 AI 命名（单对、方向已由用户选定）。
    # 这个标记要让模型看见，提示词里的「固定端点无法主动成句时解释原因」分支才生效。
    naming_mode = str(candidate.get("naming_mode") or "").strip()[:32]
    return {
        "candidate_id": str(candidate.get("candidate_id") or "").strip(),
        "relationship_key": str(candidate.get("relationship_key") or "").strip(),
        "source_entity_key": str(candidate.get("source_entity_key") or "").strip(),
        "target_entity_key": str(candidate.get("target_entity_key") or "").strip(),
        "source_entity": dict(candidate.get("source_entity") or {}),
        "target_entity": dict(candidate.get("target_entity") or {}),
        "business_semantics": str(candidate.get("business_semantics") or "").strip()[:800],
        "evidence": evidence,
        **(
            {"direction_facts": direction_facts}
            if direction_facts
            else {}
        ),
        **({"cardinality": cardinality} if cardinality else {}),
        **({"naming_mode": naming_mode} if naming_mode else {}),
    }


MANUAL_ENTRY_NAMING_MODE = "manual_entry"

# 泛化词/机械方向词：手动入口下模型偶尔仍会给出这类词，弹框表单本身也会拒绝，
# 这种情况退回空串（让用户手填），不要把注定存不进去的名字填进去。
_MANUAL_ENTRY_REJECTED_ZH_FRAGMENTS = ("关联", "相关", "关系")


def _manual_entry_salvage(
    predicate_zh: str,
    predicate_en: str,
) -> tuple[str, str]:
    """手动命名入口：把模型给的谓词整理成「弹框里能直接用的名字」，尽量不返回空。

    严格纯谓词校验在这一层不再把结果置空（写入门禁仍然严格，见写入适配器）；
    只挡掉弹框表单自己也会拒绝的形态（中文缺中文/含泛化表达），并把英文谓词
    折成弹框要求的 lowerCamelCase（如 "refunds via" → refundsVia）。
    """
    salvaged_zh = _compact(predicate_zh)
    if any(fragment in salvaged_zh for fragment in _MANUAL_ENTRY_REJECTED_ZH_FRAGMENTS):
        salvaged_zh = ""
    salvaged_en = normalize_edge_name(predicate_en)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", salvaged_en):
        salvaged_en = ""
    return salvaged_zh, salvaged_en


def _manual_entry_result(
    normalized: dict[str, str],
    raw: dict[str, Any],
) -> dict[str, str]:
    """手动入口的最终形态：严格校验通过的谓词也过一遍弹框可用性整理。"""
    salvaged_zh, salvaged_en = _manual_entry_salvage(
        normalized.get("predicate_zh") or "",
        normalized.get("predicate_en") or "",
    )
    if salvaged_zh or salvaged_en:
        return {**normalized, "predicate_zh": salvaged_zh, "predicate_en": salvaged_en}
    return {
        "predicate_zh": "",
        "predicate_en": "",
        "description": str(raw.get("description") or "").strip()[:300],
    }


def _validate_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(candidates, list) or not candidates:
        raise RelationshipNamingContractError("candidates 必须包含至少 1 个关系候选")
    if len(candidates) > MAX_RELATIONSHIP_NAME_BATCH_SIZE:
        raise RelationshipNamingContractError(
            f"单次关系命名最多 {MAX_RELATIONSHIP_NAME_BATCH_SIZE} 个候选"
        )
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            raise RelationshipNamingContractError(f"候选 {index} 必须是 JSON 对象")
        item = _model_candidate(raw)
        candidate_id = item["candidate_id"]
        missing = [
            key
            for key in (
                "candidate_id",
                "relationship_key",
                "source_entity_key",
                "target_entity_key",
            )
            if not item[key]
        ]
        if missing:
            raise RelationshipNamingContractError(
                f"候选 {index} 缺少必要字段：{', '.join(missing)}"
            )
        if candidate_id in seen:
            raise RelationshipNamingContractError(
                f"输入 candidate_id 重复：{candidate_id}"
            )
        seen.add(candidate_id)
        normalized.append(item)
    return normalized


def _ai_direction_feedback(candidate, zh, en, description, *, manual_entry):
    review = review_relationship_direction({
        **candidate, "predicate_zh": zh, "predicate_en": en,
        "description": description or candidate.get("description"),
    })
    if not review:
        return None
    return {
        "candidate_id": candidate["candidate_id"], "predicate_zh": "", "predicate_en": "",
        "description": ("" if manual_entry else "defer_candidate：") + review["fix_hint"],
    }


def _normalize_batch_response(
    payload: dict[str, Any],
    *,
    candidates: list[dict[str, Any]],
) -> list[dict[str, str]]:
    raw_suggestions = payload.get("suggestions")
    if not isinstance(raw_suggestions, list):
        raise RelationshipNamingContractError("模型返回缺少 suggestions 数组")

    expected_order = [item["candidate_id"] for item in candidates]
    expected = set(expected_order)
    by_id: dict[str, dict[str, Any]] = {}
    duplicates: list[str] = []
    unknown: list[str] = []
    for index, raw in enumerate(raw_suggestions):
        if not isinstance(raw, dict):
            raise RelationshipNamingContractError(f"suggestions[{index}] 必须是 JSON 对象")
        candidate_id = str(raw.get("candidate_id") or "").strip()
        if not candidate_id:
            raise RelationshipNamingContractError(
                f"suggestions[{index}] 缺少 candidate_id"
            )
        if candidate_id not in expected:
            unknown.append(candidate_id)
            continue
        if candidate_id in by_id:
            duplicates.append(candidate_id)
            continue
        by_id[candidate_id] = raw
    if unknown:
        raise RelationshipNamingContractError(
            "模型返回未知 candidate_id：" + ", ".join(sorted(set(unknown)))
        )
    if duplicates:
        raise RelationshipNamingContractError(
            "模型返回重复 candidate_id：" + ", ".join(sorted(set(duplicates)))
        )
    missing = [candidate_id for candidate_id in expected_order if candidate_id not in by_id]
    if missing:
        raise RelationshipNamingContractError(
            "模型返回遗漏 candidate_id：" + ", ".join(missing)
        )

    candidate_by_id = {item["candidate_id"]: item for item in candidates}
    result: list[dict[str, str]] = []
    for candidate_id in expected_order:
        raw = by_id[candidate_id]
        candidate = candidate_by_id[candidate_id]
        endpoint_names = _endpoint_names(candidate)
        manual_entry = str(candidate.get("naming_mode") or "") == MANUAL_ENTRY_NAMING_MODE
        zh = str(raw.get("predicate_zh") or raw.get("edge_alias") or "").strip()
        en = str(raw.get("predicate_en") or raw.get("edge_name") or "").strip()
        model_description = str(raw.get("description") or "").strip()
        feedback = _ai_direction_feedback(candidate, zh, en, model_description, manual_entry=manual_entry)
        if feedback:
            result.append(feedback)
            continue
        try:
            normalized = normalize_relationship_predicate(
                raw,
                endpoint_names=endpoint_names,
                allow_insufficient_evidence=True,
                allow_single_language=manual_entry,
            )
            if manual_entry:
                normalized = _manual_entry_result(normalized, raw)
            result.append({"candidate_id": candidate_id, **normalized})
            continue
        except RelationshipNamingContractError as first_exc:
            first_exc_message = str(first_exc)

        # 单条谓词违规不再让整批失败：先确定性剥离端点重复，再重校验。
        # 能救回就用修复后的纯谓词，救不回则置空保留为 defer_candidate，
        # 由主 Agent 按「来源对象 + 谓词 + 目标对象」主动句修正端点/方向后重命名。
        repaired_zh, repaired_en = _repair_endpoint_repetition(zh, en, endpoint_names)
        if repaired_zh or repaired_en:
            feedback = _ai_direction_feedback(candidate, repaired_zh, repaired_en, model_description, manual_entry=manual_entry)
            if feedback:
                result.append(feedback)
                continue
            try:
                normalized = normalize_relationship_predicate(
                    {
                        "predicate_zh": repaired_zh,
                        "predicate_en": repaired_en,
                        "description": model_description,
                    },
                    endpoint_names=endpoint_names,
                    allow_insufficient_evidence=False,
                    allow_single_language=manual_entry,
                )
                if manual_entry:
                    normalized = _manual_entry_result(normalized, raw)
                result.append({"candidate_id": candidate_id, **normalized})
                continue
            except RelationshipNamingContractError:
                pass
        if manual_entry:
            # 手动命名入口不把名字丢成空串：用户就看着弹框，能改；空串等于没有这个功能。
            salvaged_zh, salvaged_en = _manual_entry_salvage(
                str(raw.get("predicate_zh") or raw.get("edge_alias") or ""),
                str(raw.get("predicate_en") or raw.get("edge_name") or ""),
            )
            if salvaged_zh or salvaged_en:
                result.append(
                    {
                        "candidate_id": candidate_id,
                        "predicate_zh": salvaged_zh,
                        "predicate_en": salvaged_en,
                        "description": model_description or first_exc_message,
                    }
                )
                continue
        prefix = f"{model_description}；" if model_description else ""
        result.append(
            {
                "candidate_id": candidate_id,
                "predicate_zh": "",
                "predicate_en": "",
                "description": (
                    f"{prefix}谓词未通过纯谓词校验（{first_exc_message}），已置空保留为 "
                    "defer_candidate；请按「来源对象 + 谓词 + 目标对象」主动句"
                    "修正端点或方向后重新命名，或交用户决策。"
                ),
            }
        )
    return result


async def suggest_relationship_names_batch(
    *,
    gateway: Any,
    system_prompt: str,
    candidates: list[dict[str, Any]],
    metadata: dict[str, Any] | None = None,
    model_scene: str = "lightweight",
) -> list[dict[str, str]]:
    """Name one batch of relationship candidates with exactly one model call."""

    normalized_candidates = _validate_candidates(candidates)
    if not str(system_prompt or "").strip():
        raise RelationshipNamingContractError("缺少受治理的关系命名 Prompt")
    response = await gateway.invoke_text(
        system_prompt=str(system_prompt).strip(),
        user_prompt=json.dumps(
            {"candidates": normalized_candidates},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        model_scene=model_scene,
        max_tokens=min(8000, max(800, len(normalized_candidates) * 70)),
        temperature=0.1,
        metadata={
            "task": "ontology_relationship_name_batch_suggestion",
            "candidate_count": len(normalized_candidates),
            **dict(metadata or {}),
        },
    )
    return _normalize_batch_response(
        _json_object_from_text(getattr(response, "content", response)),
        candidates=normalized_candidates,
    )
