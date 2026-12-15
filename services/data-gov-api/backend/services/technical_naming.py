"""Deterministic technical identifiers and semantic-name normalization.

Source labels are evidence, not governance keys. A Chinese phrase is not
transliterated into pinyin here: transliteration is not translation and would
turn a user-facing business phrase into a misleading technical name. When a
semantic English phrase is available from the shared translation service,
technical_name_from_translation can normalize it to snake_case. Physical
source identity remains independent from both values.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any


TECHNICAL_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
GENERIC_NAME_RE = re.compile(
    r"^(?:sheet|table|block|col|column|unnamed)_?\d+$",
    re.IGNORECASE,
)
# 「不承载业务语义」的技术名：程序为无法翻译的源标签生成的稳定键（field_1a2b3c4d）
# 与序号兜底（field_3 / table_2）。它们合法、稳定，但当源标签本身有业务语义
# （中文表头、原始列名）时应当优先翻译成语义键，否则问数、映射与复用都读不懂。
OPAQUE_TECHNICAL_NAME_RE = re.compile(
    r"^(?:field|col|column|attr|attribute|property|table|sheet|block)_(?:[0-9a-f]{6,40}|\d+)$",
    re.IGNORECASE,
)


def is_technical_name(value: Any) -> bool:
    """Return whether value is a usable source/platform identifier."""

    text = str(value or "").strip()
    return bool(
        text
        and TECHNICAL_NAME_RE.fullmatch(text)
        and not GENERIC_NAME_RE.fullmatch(text)
    )


def is_opaque_technical_name(value: Any) -> bool:
    """Return whether value is a program-generated key with no business semantics.

    ``field_1a2b3c4d``（稳定哈希兜底）与 ``field_3``（序号兜底）都合法、稳定，
    但它们不表达业务含义。源标签有语义时（中文表头、原始列名）应优先翻译成
    语义键（``customer_code``），否则问数、字段映射和跨项目复用都读不懂。
    """

    text = str(value or "").strip()
    return bool(text and OPAQUE_TECHNICAL_NAME_RE.fullmatch(text))


def identity_key(value: Any) -> str:
    """Normalize a platform technical identifier for identity comparison.

    ``CustomerServiceSession``, ``customerServiceSession`` and
    ``customer_service_session`` are the same object/attribute identity: evidence
    written before the naming convention settled, M3 nicknames and the stored
    ``entity_key`` / ``attr_key`` all have to compare equal. Underscores are kept
    as separators (``order_id`` stays distinct from ``orderid``).

    Single source of truth for this comparison: keep
    ``services.tools.adapters.ontology._normalize_ref_key`` and
    ``_executors._validate_llm_structuring_profile`` delegating here, otherwise
    one side reports "attribute missing" while the other accepts it.
    """

    normalized = unicodedata.normalize("NFKC", str(value or "").strip())
    if not normalized:
        return ""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", normalized)
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return re.sub(r"_+", "_", text).lower()


def _short_hash(*parts: Any) -> str:
    payload = "\x1f".join(str(part or "") for part in parts)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:8]


def _ascii_stem(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip()
    if not normalized:
        return ""
    # Normalize an already translated ASCII phrase. Never transliterate CJK.
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", normalized)
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return re.sub(r"_+", "_", text)


def technical_name_from_source(
    value: Any,
    *,
    prefix: str,
    identity: Any = "",
    max_length: int = 120,
) -> tuple[str, str]:
    """Create a stable key without claiming that a source phrase was translated."""

    raw = unicodedata.normalize("NFKC", str(value or "").strip())
    if is_technical_name(raw):
        return raw, "source"

    safe_prefix = _ascii_stem(prefix) or "field"
    return (
        f"{safe_prefix}_{_short_hash(prefix, raw, identity)}"[:max_length],
        "generated_stable_key",
    )


def technical_name_from_translation(
    value: Any,
    *,
    prefix: str,
    identity: Any = "",
    max_length: int = 120,
) -> tuple[str, str]:
    """Normalize an already translated English phrase into snake_case."""

    raw = unicodedata.normalize("NFKC", str(value or "").strip())
    stem = _ascii_stem(raw)
    safe_prefix = _ascii_stem(prefix) or "field"
    if not stem:
        name, _ = technical_name_from_source(
            raw,
            prefix=prefix,
            identity=identity,
            max_length=max_length,
        )
        return name, "translation_unusable"
    if not stem[0].isalpha():
        stem = f"{safe_prefix}_{stem}"
    if len(stem) > max_length:
        suffix = _short_hash(prefix, raw, identity)
        stem = (
            f"{stem[: max(1, max_length - len(suffix) - 1)].rstrip('_')}_{suffix}"
        )
    return stem, "translated"


def unique_technical_name(
    base_name: str,
    *,
    used_names: set[str],
    identity: Any = "",
    max_length: int = 120,
) -> str:
    """Make a generated or explicit base name unique within one scope."""

    candidate = str(base_name or "").strip()
    if candidate not in used_names:
        used_names.add(candidate)
        return candidate

    suffix = _short_hash(candidate, identity)
    candidate = (
        f"{candidate[: max(1, max_length - len(suffix) - 1)].rstrip('_')}_{suffix}"
    )
    counter = 2
    while candidate in used_names:
        counter_suffix = f"{suffix}_{counter}"
        candidate = (
            f"{base_name[: max(1, max_length - len(counter_suffix) - 1)].rstrip('_')}"
            f"_{counter_suffix}"
        )
        counter += 1
    used_names.add(candidate)
    return candidate
