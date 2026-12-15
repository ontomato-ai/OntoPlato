"""Governed batch translation for short business phrases.

This is intentionally separate from the Harness Agent. The agent decides
which source structures matter; this service translates a bounded set of
labels in one lightweight-model request and validates the complete response.
"""

from __future__ import annotations

import json
import re
from typing import Any


MAX_TRANSLATION_BATCH_SIZE = 100
_PHRASES_JSON_TEMPLATE = re.compile(r"\{\{\s*phrases_json\s*\}\}")


class PhraseTranslationContractError(ValueError):
    """Raised when a translation request or response violates its contract."""


def _json_object_from_text(value: Any) -> dict[str, Any]:
    raw = str(value or "").strip()
    candidates = [raw]
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        candidates.append(raw[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    raise PhraseTranslationContractError("轻量翻译模型未返回合法 JSON 对象")


def _unique_phrases(phrases: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for phrase in phrases:
        text = str(phrase or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _validate_batch_response(
    payload: dict[str, Any],
    *,
    expected: list[dict[str, str]],
) -> list[dict[str, str]]:
    raw_items = payload.get("translations")
    if not isinstance(raw_items, list):
        raise PhraseTranslationContractError("模型返回缺少 translations 数组")

    expected_ids = [item["phrase_id"] for item in expected]
    expected_set = set(expected_ids)
    by_id: dict[str, dict[str, str]] = {}
    duplicate_ids: set[str] = set()
    unknown_ids: set[str] = set()
    for index, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise PhraseTranslationContractError(
                f"translations[{index}] 必须是 JSON 对象"
            )
        phrase_id = str(item.get("phrase_id") or "").strip()
        if not phrase_id:
            raise PhraseTranslationContractError(
                f"translations[{index}] 缺少 phrase_id"
            )
        if phrase_id not in expected_set:
            unknown_ids.add(phrase_id)
            continue
        if phrase_id in by_id:
            duplicate_ids.add(phrase_id)
            continue
        translation = str(item.get("translation") or "").strip()
        if not translation:
            raise PhraseTranslationContractError(
                f"phrase_id={phrase_id} 的翻译为空"
            )
        by_id[phrase_id] = {
            "phrase_id": phrase_id,
            "translation": translation[:300],
        }

    if unknown_ids:
        raise PhraseTranslationContractError(
            "模型返回未知 phrase_id：" + ", ".join(sorted(unknown_ids))
        )
    if duplicate_ids:
        raise PhraseTranslationContractError(
            "模型返回重复 phrase_id：" + ", ".join(sorted(duplicate_ids))
        )
    missing_ids = [item for item in expected_ids if item not in by_id]
    if missing_ids:
        raise PhraseTranslationContractError(
            "模型返回遗漏 phrase_id：" + ", ".join(missing_ids)
        )

    source_by_id = {item["phrase_id"]: item["source_phrase"] for item in expected}
    return [
        {
            "phrase_id": phrase_id,
            "source_phrase": source_by_id[phrase_id],
            "translation": by_id[phrase_id]["translation"],
        }
        for phrase_id in expected_ids
    ]


async def translate_phrases(
    *,
    gateway: Any,
    phrases: list[Any],
    system_prompt: str,
    user_prompt_template: str,
    metadata: dict[str, Any] | None = None,
    batch_size: int = MAX_TRANSLATION_BATCH_SIZE,
) -> list[dict[str, str]]:
    """Translate unique short phrases with bounded, complete batch calls."""

    if not str(system_prompt or "").strip():
        raise PhraseTranslationContractError("缺少受治理的短语翻译 Prompt")
    normalized_user_prompt_template = str(user_prompt_template or "").strip()
    if not normalized_user_prompt_template or not _PHRASES_JSON_TEMPLATE.search(
        normalized_user_prompt_template
    ):
        raise PhraseTranslationContractError(
            "缺少包含 phrases_json 的受治理用户消息模板"
        )
    if not 1 <= int(batch_size) <= MAX_TRANSLATION_BATCH_SIZE:
        raise PhraseTranslationContractError(
            f"batch_size 必须在 1 到 {MAX_TRANSLATION_BATCH_SIZE} 之间"
        )

    unique = _unique_phrases(list(phrases or []))
    result: list[dict[str, str]] = []
    for start in range(0, len(unique), int(batch_size)):
        batch_phrases = unique[start : start + int(batch_size)]
        expected = [
            {"phrase_id": f"p_{start + index}", "source_phrase": phrase}
            for index, phrase in enumerate(batch_phrases)
        ]
        response = await gateway.invoke_text(
            system_prompt=str(system_prompt).strip(),
            user_prompt=_PHRASES_JSON_TEMPLATE.sub(
                lambda _: json.dumps(
                    expected,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                normalized_user_prompt_template,
            ),
            model_scene="default",
            max_tokens=min(12000, max(800, len(expected) * 35)),
            temperature=0.0,
            response_format={"type": "json_object"},
            metadata={
                "task": "short_phrase_translation",
                "phrase_count": len(expected),
                **dict(metadata or {}),
            },
        )
        response_payload = _json_object_from_text(
            getattr(response, "content", response)
        )
        result.extend(_validate_batch_response(response_payload, expected=expected))
    return result
