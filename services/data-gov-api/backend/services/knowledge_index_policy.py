"""知识索引入口策略：按来源选择「全量 / 选择性 / 仅结构化 / 不索引」。

企业知识库的共性不是“所有分片都值得向量化”，而是按来源配置索引管线：
- full：保持现状，所有分片进向量索引；
- selective：只索引信息密度高、非模板/标记噪声的分片（其余仍可字面检索）；
- structured_only：结构化文件由解析器消费，原文分片不做向量索引；
- none：不索引（只保留事实/原文）。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Iterable, Optional

INDEX_POLICY_FULL = "full"
INDEX_POLICY_SELECTIVE = "selective"
INDEX_POLICY_STRUCTURED_ONLY = "structured_only"
INDEX_POLICY_NONE = "none"
VALID_INDEX_POLICIES = {
    INDEX_POLICY_FULL,
    INDEX_POLICY_SELECTIVE,
    INDEX_POLICY_STRUCTURED_ONLY,
    INDEX_POLICY_NONE,
}
DEFAULT_INDEX_POLICY = INDEX_POLICY_FULL

_TAG_PATTERN = re.compile(r"<[^>]{1,200}>")
_ATTR_PATTERN = re.compile(r"[A-Za-z_][\w.-]*\s*=\s*[\"']")
_WORD_PATTERN = re.compile(r"[A-Za-z\u4e00-\u9fff]+")
_SENTENCE_PUNCT = re.compile(r"[。！？；.!?;，,]")


@dataclass(frozen=True)
class ChunkIndexDecision:
    should_index: bool
    score: float
    reason: str
    policy: str


def normalize_index_policy(value: Any, *, default: str = DEFAULT_INDEX_POLICY) -> str:
    text = str(value or "").strip().lower().replace("-", "_")
    if text in VALID_INDEX_POLICIES:
        return text
    if default is None:
        return DEFAULT_INDEX_POLICY
    return default if (default in VALID_INDEX_POLICIES or default == "") else DEFAULT_INDEX_POLICY


def resolve_source_index_policy(source: Any, *, default: str = DEFAULT_INDEX_POLICY) -> str:
    """从 KnowledgeSource.metadata_json 读取 index_policy，非法值回落项目默认。"""
    metadata = getattr(source, "metadata_json", None)
    metadata = metadata if isinstance(metadata, dict) else {}
    return normalize_index_policy(metadata.get("index_policy"), default=default)


def score_chunk_information_density(content: str) -> tuple[float, str]:
    """给原文分片打 0~1 的信息密度分；纯标记/模板片显著低分。

    不是语义模型，只是确定性筛子：优先剔除 XML/HTML 标签、坐标/编码行、
    重复模板和极短片段；宁可漏掉少量有价值片段（仍可字面检索），也不让
    低价值片段消耗嵌入预算。
    """

    text = str(content or "").strip()
    if not text:
        return 0.0, "empty"
    length = len(text)
    if length < 30:
        return 0.05, "too_short"

    tags = _TAG_PATTERN.findall(text)
    tag_chars = sum(len(tag) for tag in tags)
    markup_ratio = min(1.0, tag_chars / max(1, length))
    # 去掉标签后再看“可读内容”的形态，避免把标签文字当成正文。
    plain = _TAG_PATTERN.sub(" ", text)
    plain = re.sub(r"\s+", " ", plain).strip()
    sentence_count = len(_SENTENCE_PUNCT.findall(plain))
    attribute_count = len(_ATTR_PATTERN.findall(text))
    # 机器结构化片段：大量 key="value" 属性、几乎没有句读；这不是“信息密度高”，
    # 而是解析器应该消费的结构。选择性索引直接跳过（原文仍保留、可字面检索）。
    if ("/>" in text or "</" in text) and sentence_count < 2:
        return 0.03, "markup_fragment"
    if attribute_count >= 8 and sentence_count < 6:
        return 0.03, "structured_attributes"
    if markup_ratio >= 0.2 and sentence_count < 4:
        return 0.04, "markup_dominant"
    if markup_ratio >= 0.5:
        return 0.02, "markup_dominant"
    if len(plain) < 40:
        return 0.05, "markup_only"

    words = _WORD_PATTERN.findall(plain)
    prose_ratio = min(1.0, len("".join(words)) / max(1, len(plain)))
    punct_ratio = min(1.0, len(_SENTENCE_PUNCT.findall(plain)) / max(1, len(plain) / 40))
    # 编码/坐标/连接符密集的片段：空格、引号、等号、斜线占比高。
    symbol_ratio = sum(plain.count(ch) for ch in '="\'/\\|{}[]()') / max(1, len(plain))
    length_factor = min(1.0, math.log10(max(10, length)) / 3.0)  # 60→0.59, 1000→1.0
    score = (
        0.45 * prose_ratio
        + 0.20 * punct_ratio
        + 0.20 * length_factor
        - 0.35 * markup_ratio
        - 0.30 * min(1.0, symbol_ratio)
    )
    score = max(0.0, min(1.0, score))
    if score < 0.35:
        return score, "low_density"
    return score, "prose_dense"


def decide_chunk_index(
    content: str,
    *,
    policy: Any,
    min_score: float = 0.35,
) -> ChunkIndexDecision:
    normalized = normalize_index_policy(policy)
    if normalized == INDEX_POLICY_FULL:
        return ChunkIndexDecision(True, 1.0, "policy_full", normalized)
    if normalized in {INDEX_POLICY_STRUCTURED_ONLY, INDEX_POLICY_NONE}:
        return ChunkIndexDecision(False, 0.0, f"policy_{normalized}", normalized)
    score, reason = score_chunk_information_density(content)
    should = score >= float(min_score)
    return ChunkIndexDecision(should, score, reason if should else f"selective_{reason}", normalized)


def summarize_policy_decisions(decisions: Iterable[ChunkIndexDecision]) -> dict[str, Any]:
    items = list(decisions)
    indexed = sum(1 for item in items if item.should_index)
    skipped = len(items) - indexed
    by_policy: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    for item in items:
        by_policy[item.policy] = by_policy.get(item.policy, 0) + 1
        by_reason[item.reason] = by_reason.get(item.reason, 0) + 1
    return {
        "total": len(items),
        "indexed": indexed,
        "skipped": skipped,
        "index_ratio": round(indexed / len(items), 4) if items else 0.0,
        "by_policy": by_policy,
        "by_reason": by_reason,
    }
