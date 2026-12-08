"""知识依据的分片链接解析（确定性；写入与读取共用同一口径）。

`KnowledgeEvidence` 记录「这条知识来自哪份资料的哪个分片」有三种可能形态：

1. **规范化列**（`source_chunk_index` / `source_chunk_key`）——2026-09-19 起的新写入会带上，
   可直接索引查询；
2. **自由字典 locator**（`locator_json.chunk_index` / `chunk_id` / `source_chunk_ref`）——是否
   带取决于调用方当时传了什么；
3. **平台既有引用字符串**（`knowledge_source:{source_id}:chunk:{index}`、
   `document_chunk:{id}`、`{document_id}:chunk:{index}`）。

本模块把三种形态归一成 `(chunk_index, chunk_key, link_source)`。**写入与读取必须共用它**：
否则「分片 → 产出了哪些知识」在不同入口会得出不同结论。

旧档案的规范化列为空，读取侧调用本模块做**显式标注的降级解析**
（`link_source="parsed_locator"`）：只用于展示与覆盖统计，**不回填数据库**——历史 locator
没有被规范化过，猜测回填会把错误数据固化成事实。
"""

from __future__ import annotations

import bisect
import re
import unicodedata
from typing import Any, Mapping, Optional, Sequence

LINK_SOURCE_EXPLICIT = "explicit"
LINK_SOURCE_EVIDENCE_REF = "evidence_ref"
LINK_SOURCE_PARSED_LOCATOR = "parsed_locator"
LINK_SOURCE_SNIPPET_MATCH = "snippet_match"
# 写入侧按逐字引文纠正了模型给的错锚点（引文唯一命中另一个分片）
LINK_SOURCE_SNIPPET_REPAIRED = "snippet_repaired"
# 模型给了锚点、但引文太短无法校验：保留锚点并标注"未校验"，不当成权威定位
LINK_SOURCE_EXPLICIT_UNVERIFIED = "explicit_unverified"
LINK_SOURCE_NONE = "none"

# 逐字命中定位的最小依据长度：太短的片段（如"7 日"）会在多个分片里撞上，不构成定位依据。
MIN_SNIPPET_MATCH_CHARS = 12
# 只用引文的前 N 个字符做匹配：长引文没必要全量比较，取前段已足够唯一定位，
# 也让超长文本（几十万字、上千分片）下的每条依据匹配成本有上界。
MATCH_QUOTE_MAX_CHARS = 240

_INDEX_KEYS = ("source_chunk_index", "chunk_index")
_KEY_KEYS = ("source_chunk_key", "chunk_key", "chunk_id")
_REF_KEYS = (
    "evidence_ref",
    "read_ref",
    "source_chunk_ref",
    "chunk_ref",
    "ref",
    "evidence_reference",
    "source_ref",
)
_CHUNK_INDEX_PATTERN = re.compile(r":chunk:(\d+)\s*$")
_DOCUMENT_CHUNK_PATTERN = re.compile(r"^document_chunk:(\d+)\s*$")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
# 读取工具给模型的分片正文可能带行号前缀（"  12  xxx"）；引用时常常把它一起抄下来，
# 逐字比对必须先剥掉，否则真实逐字引文也会被判成"命不中"。
_LINE_PREFIX_RE = re.compile(r"^\s*(?:\d{1,6}[.、)）]?|[-*•·])\s+")
# 读取工具给的分片正文是「  12  正文」这种行号+双空格格式；模型有时会把整段粘成一行，
# 行号就落在句中。只吃"数字 + 两个以上空格"，避免误伤正文里的普通数字（"7 日内"）。
_INLINE_LINE_MARKER_RE = re.compile(r"(?<=\s)\d{1,6}[ \t]{2,}")
_WHITESPACE_RE = re.compile(r"\s+")


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    match = re.search(r"(\d+)", text)
    return int(match.group(1)) if match else None


def _as_text(value: Any) -> str:
    return str(value or "").strip()


def _candidate_mappings(
    locator: Optional[Mapping[str, Any]],
    payload: Optional[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    candidates: list[Mapping[str, Any]] = []
    if isinstance(locator, Mapping) and locator:
        candidates.append(locator)
    if isinstance(payload, Mapping) and payload:
        nested = payload.get("locator")
        if isinstance(nested, Mapping) and nested:
            candidates.append(nested)
        candidates.append(payload)
    return candidates


def _index_from_ref(value: str) -> Optional[int]:
    match = _CHUNK_INDEX_PATTERN.search(value)
    if match:
        return int(match.group(1))
    return None


def canonical_chunk_key(source_id: Optional[int], chunk_index: Optional[int]) -> Optional[str]:
    """平台对「知识来源分片」的规范引用形式。"""
    if source_id is None or chunk_index is None:
        return None
    return f"knowledge_source:{int(source_id)}:chunk:{int(chunk_index)}"


def resolve_chunk_link(
    *,
    locator: Optional[Mapping[str, Any]] = None,
    payload: Optional[Mapping[str, Any]] = None,
    source_id: Optional[int] = None,
) -> dict[str, Any]:
    """归一化一条知识依据的分片链接。

    返回 `{"chunk_index": int|None, "chunk_key": str|None, "link_source": str}`；
    `link_source` 取 `explicit` / `evidence_ref` / `parsed_locator` / `none`，
    调用方据此判断这条链接是权威写入还是历史降级解析。
    """
    candidates = _candidate_mappings(locator, payload)

    chunk_index: Optional[int] = None
    chunk_key: str = ""
    for mapping in candidates:
        if chunk_index is None:
            for key in _INDEX_KEYS:
                chunk_index = _as_int(mapping.get(key))
                if chunk_index is not None:
                    break
        if not chunk_key:
            for key in _KEY_KEYS:
                value = _as_text(mapping.get(key))
                if value:
                    chunk_key = value
                    break
        if chunk_index is not None and chunk_key:
            break

    explicit = chunk_index is not None or bool(chunk_key)
    if explicit:
        if chunk_index is None and chunk_key:
            chunk_index = _index_from_ref(chunk_key) or _as_int(chunk_key)
        if not chunk_key:
            chunk_key = canonical_chunk_key(source_id, chunk_index) or ""
        return {
            "chunk_index": chunk_index,
            "chunk_key": chunk_key or None,
            "link_source": LINK_SOURCE_EXPLICIT,
        }

    for mapping in candidates:
        for key in _REF_KEYS:
            raw = mapping.get(key)
            values = raw if isinstance(raw, (list, tuple)) else [raw]
            for value in values:
                text = _as_text(value)
                if not text:
                    continue
                index = _index_from_ref(text)
                if index is None:
                    # document_chunk:{id} 指向 DocumentChunk 主键，索引由调用方解析；
                    # 这里只保留原样 key，避免猜成错误的 chunk 序号。
                    if _DOCUMENT_CHUNK_PATTERN.match(text):
                        return {
                            "chunk_index": None,
                            "chunk_key": text,
                            "link_source": LINK_SOURCE_EVIDENCE_REF,
                        }
                    continue
                return {
                    "chunk_index": index,
                    "chunk_key": text,
                    "link_source": LINK_SOURCE_EVIDENCE_REF,
                }

    return {"chunk_index": None, "chunk_key": None, "link_source": LINK_SOURCE_NONE}


def resolve_stored_chunk_link(
    *,
    locator: Optional[Mapping[str, Any]] = None,
    payload: Optional[Mapping[str, Any]] = None,
    source_id: Optional[int] = None,
) -> dict[str, Any]:
    """读取历史档案时的降级解析：解析成功即标注为 `parsed_locator`。"""
    resolved = resolve_chunk_link(locator=locator, payload=payload, source_id=source_id)
    if resolved["link_source"] == LINK_SOURCE_NONE:
        return resolved
    if resolved["link_source"] == LINK_SOURCE_EXPLICIT:
        resolved["link_source"] = LINK_SOURCE_PARSED_LOCATOR
    return resolved


def normalize_quote_text(value: Any) -> str:
    """把「依据引文 / 分片正文」归一成可逐字比对的形态（两边必须用同一函数）。

    只做**不改变语义**的归一：NFKC、去零宽字符、剥行号/列表前缀、空白折叠。
    不做同义替换、不做分句重排——那不是"逐字引文"，会引入假命中。
    """

    text = unicodedata.normalize("NFKC", _as_text(value))
    if not text:
        return ""
    text = _ZERO_WIDTH_RE.sub("", text)
    text = _INLINE_LINE_MARKER_RE.sub(" ", text)
    lines = [_LINE_PREFIX_RE.sub("", line).strip() for line in text.splitlines()]
    return _WHITESPACE_RE.sub(" ", " ".join(line for line in lines if line)).strip()


class SourceChunkIndex:
    """一份资料内「引文 → 分片」的确定性索引（写入侧用来锚定，读取侧用来反查）。

    为什么要有索引（2026-09-20 真机教训 `conv_fc09fe7e0604`）：原来按分片逐个 `in`
    比对，一篇几十万字、上千分片的资料要跑上千次子串搜索；而模型又不可能自己记住
    每条依据的分片号，于是出现"全部填 chunk 0"的绕路。这里把分片正文一次性拼成
    一根归一化 haystack：

    - 建索引 O(资料总字符)，之后每条引文一次 C 级 `str.find`，与分片数无关；
    - 引文只取前 `MATCH_QUOTE_MAX_CHARS` 个字符比较，成本有上界；
    - 命中落在哪个分片用偏移量二分查找，天然支持"引文跨多个分片"的边界情况；
    - 仍然坚持**唯一命中**才算定位，命不中就如实返回，绝不挑"最像的"分片。
    """

    _SEPARATOR = "\u0000"

    def __init__(self, chunk_contents: Mapping[Any, Any]) -> None:
        normalized: list[tuple[int, str]] = []
        for index, content in (chunk_contents or {}).items():
            chunk_index = _as_int(index)
            text = normalize_quote_text(content)
            if chunk_index is None or not text:
                continue
            normalized.append((chunk_index, text))
        normalized.sort(key=lambda item: item[0])
        self.chunk_indexes: list[int] = [item[0] for item in normalized]
        self._starts: list[int] = []
        parts: list[str] = []
        offset = 0
        for chunk_index, text in normalized:
            self._starts.append(offset)
            parts.append(text)
            offset += len(text) + len(self._SEPARATOR)
        self._haystack = self._SEPARATOR.join(parts) if parts else ""
        self._ordered_indexes = self.chunk_indexes

    def __bool__(self) -> bool:
        return bool(self.chunk_indexes)

    def find_chunks(self, quote: Any) -> list[int]:
        """引文命中的分片（去重、按出现顺序）。命不中或太短返回空列表。"""

        text = normalize_quote_text(quote)[:MATCH_QUOTE_MAX_CHARS]
        if len(text) < MIN_SNIPPET_MATCH_CHARS or not self._haystack:
            return []
        hits: list[int] = []
        seen: set[int] = set()
        position = self._haystack.find(text)
        while position >= 0:
            slot = bisect.bisect_right(self._starts, position) - 1
            if 0 <= slot < len(self._ordered_indexes):
                chunk_index = self._ordered_indexes[slot]
                if chunk_index not in seen:
                    seen.add(chunk_index)
                    hits.append(chunk_index)
            position = self._haystack.find(text, position + 1)
        return hits

    def locate(self, quote: Any, *, claimed_index: Optional[int] = None) -> dict[str, Any]:
        """给出「这条引文应该锚在哪个分片」以及**为什么**（verdict 供写入侧计数与回报）。

        verdict 取值：

        - `snippet_unique`：引文唯一命中一个分片 → 以它为准（与模型给的锚点不同即为纠正）；
        - `snippet_ambiguous_claimed`：引文命中多个分片，模型给的那个在其中 → 尊重模型；
        - `snippet_ambiguous`：命中多个且模型给的不在其中 → 不定位（不猜）；
        - `explicit_unverified`：引文太短无法校验，但模型给了锚点 → 保留并标注未校验；
        - `quote_conflict`：引文够长却在自己声称的分片里找不到 → 声称与引文矛盾；
        - `unanchored`：没有可用锚点也没有可校验引文。
        """

        normalized = normalize_quote_text(quote)[:MATCH_QUOTE_MAX_CHARS]
        hits = self.find_chunks(quote)
        if len(hits) == 1:
            return {
                "chunk_index": hits[0],
                "verdict": "snippet_unique",
                "matched_chunk_indexes": hits,
            }
        if len(hits) > 1:
            if claimed_index is not None and claimed_index in hits:
                return {
                    "chunk_index": claimed_index,
                    "verdict": "snippet_ambiguous_claimed",
                    "matched_chunk_indexes": hits,
                }
            return {"chunk_index": None, "verdict": "snippet_ambiguous", "matched_chunk_indexes": hits}
        if claimed_index is not None:
            if len(normalized) < MIN_SNIPPET_MATCH_CHARS:
                return {
                    "chunk_index": claimed_index,
                    "verdict": "explicit_unverified",
                    "matched_chunk_indexes": [],
                }
            return {"chunk_index": None, "verdict": "quote_conflict", "matched_chunk_indexes": []}
        return {"chunk_index": None, "verdict": "unanchored", "matched_chunk_indexes": []}


def match_chunk_by_snippet(
    snippet: Any,
    chunk_contents: Mapping[int, str],
) -> Optional[int]:
    """按「依据原文逐字命中」定位分片（确定性，只用文本包含关系）。

    历史档案可能既没有规范化列、locator 也是空的（项目 199 实测就是 `{}`），但它的
    `snippet` 是从文档里逐字摘出来的——那就用平台已有的同一套「quote 逐字校验」口径
    反查它落在哪个分片。规则从严：

    - 依据正文短于 `MIN_SNIPPET_MATCH_CHARS` 不定位（短片段会在多处分片撞上）；
    - **必须唯一命中**：命中 0 个或多个分片都返回 None，绝不挑一个"最像的"。

    命中结果是**派生事实**（`link_source="snippet_match"`），不是权威写入，展示时要标出来。
    实现在 `SourceChunkIndex` 上（归一化 + 索引，长文本下也是每条一次 `str.find`）。
    """

    index = SourceChunkIndex(chunk_contents or {})
    hits = index.find_chunks(snippet)
    return hits[0] if len(hits) == 1 else None


def match_chunks_by_snippets(
    snippets: Sequence[Any],
    chunk_contents: Mapping[int, str],
) -> list[Optional[int]]:
    """批量版 `match_chunk_by_snippet`：索引只建一次，多条依据共用。

    单条各自建索引是 O(依据数 × 资料总字符)：项目 445 的 76MB 文档（9.8 万片）
    29 条历史依据实测 187s，批量后只付一次建索引成本（~6.5s），每条引文仍是一次
    C 级 `str.find`。相似引文走缓存，结果口径与单条版本完全一致。
    """
    if not chunk_contents:
        return [None for _ in snippets]
    index = SourceChunkIndex(chunk_contents)
    cache: dict[str, Optional[int]] = {}
    results: list[Optional[int]] = []
    for snippet in snippets:
        key = str(snippet or "")
        if key not in cache:
            hits = index.find_chunks(key)
            cache[key] = hits[0] if len(hits) == 1 else None
        results.append(cache[key])
    return results
