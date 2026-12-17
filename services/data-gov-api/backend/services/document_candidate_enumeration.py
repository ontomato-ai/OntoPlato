"""通用候选枚举：把"文档里有什么"变成带位置的候选清单（确定性，不调用模型）。

为什么要有它：深挖第 1 遍要求先枚举候选（章节与段落坐标、专名候选、术语定义句、
时间/数值/编号模式、表格块），**候选只带位置、不带结论**；第 2 遍按维度决定抽哪些。
此前每个会话都要自己写一遍解析与统计脚本——结果不可复现、口径各不相同、跨会话丢证据。

四条口径：

1. **只给候选，不给结论**：不判断"这是不是业务实体""该不该建对象"（那是 Agent 与用户的
   裁决，见方案 §9.3）；平台只保证"这些片段在哪、出现几次、长什么样"。
2. **一律带位置**：`line_no` / `char_offset` / `chunk_index`（分片锚点可用时）/ `chapter_title`，
   便于按引用回读原文核对。拿不到分片时如实给 `None` 并标注 `chunk_link_source`。
3. **参数化**：词典来自项目本体/术语（对象名 + 别名），可用性由调用方给（`kinds`、
   `pattern_groups`、`min_frequency`、`limit_per_kind`…），不写死业务词。
4. **数字可复核**：次数、截断、词典命中与"词表里有但这份资料没提到"都由这里算出来，
   不靠模型自述。
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_v2 import KnowledgeSource

logger = logging.getLogger(__name__)

CANDIDATE_KINDS = ("sections", "paragraphs", "terms", "definitions", "patterns", "tables")
DEFAULT_LIMIT_PER_KIND = 120
MAX_LIMIT_PER_KIND = 500
MAX_TERM_LENGTH = 8
MAX_OCCURRENCES_PER_CANDIDATE = 3
CONTEXT_CHARS = 40


# ── 章节识别：解析侧与枚举侧共用同一份事实源（改这里要同步 `_detect_document_chapters`） ──
_CHAPTER_PATTERNS = (
    re.compile(r"^\s*第[一二三四五六七八九十百千万〇零两\d]+[回章节卷部篇]\s*.*$"),
    re.compile(r"^\s*卷[一二三四五六七八九十百千万〇零两\d]+\s*.*$"),
)
_MARKDOWN_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*$")


def detect_document_sections(
    text: str,
    *,
    extra_patterns: Optional[Sequence[str]] = None,
    max_level: int = 6,
) -> list[dict[str, Any]]:
    """章节候选：markdown 标题 + 中文章节样式（"第三章 …"、"卷二 …"），带行号。

    与解析落库时的章节口径一致（同源），差异只在于这里额外允许调用方补模式、限层级。
    """
    patterns = list(_CHAPTER_PATTERNS)
    for raw in extra_patterns or ():
        try:
            patterns.append(re.compile(str(raw)))
        except re.error:
            logger.warning("忽略无法编译的章节模式：%r", raw)
    sections: list[dict[str, Any]] = []
    for line_no, line in enumerate(str(text or "").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        heading = _MARKDOWN_HEADING.match(stripped)
        if heading:
            level = len(heading.group(1))
            if level <= max(1, int(max_level or 6)):
                sections.append(
                    {"title": heading.group(2).strip(), "level": level, "line_no": line_no, "source": "markdown_heading"}
                )
            continue
        if any(pattern.match(stripped) for pattern in patterns):
            sections.append({"title": stripped[:160], "level": 1, "line_no": line_no, "source": "chapter_pattern"})
    for index, section in enumerate(sections, start=1):
        section["chapter_no"] = index
    return sections


# ── 模式包：调用方按需选组，也可以自带正则 ──
PATTERN_GROUPS: dict[str, tuple[tuple[str, str], ...]] = {
    "date": (
        ("iso_date", r"\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}\s*日?"),
        ("cn_month", r"\d{1,2}\s*月\s*\d{1,2}\s*日"),
    ),
    "duration": (
        ("within_n", r"(?:第\s*)?\d+(?:\.\d+)?\s*(?:个)?(?:工作日|自然日|小时|分钟|天|日|周|个月|月|年)\s*(?:内|以内|之内)?"),
        ("cn_within", r"[一二三四五六七八九十两]+\s*(?:个)?(?:工作日|小时|天|日|周|个月|月|年)\s*(?:内|以内|之内)"),
    ),
    "money": (
        ("amount", r"[¥￥$]\s*\d+(?:,\d{3})*(?:\.\d+)?|\d+(?:,\d{3})*(?:\.\d+)?\s*(?:元|万元|亿元|美元)"),
    ),
    "percent": (("percent", r"\d+(?:\.\d+)?\s*%"),),
    "quantity": (
        ("unit_count", r"\d+(?:\.\d+)?\s*(?:件|台|个|条|笔|次|人|户|单|箱|kg|千克|吨|米|平方米)"),
    ),
    "id_code": (
        ("alnum_code", r"(?<![A-Za-z0-9])[A-Za-z]{1,6}[-_]?\d{4,}(?![A-Za-z0-9])"),
        # 纯数字编号：不要咬进 alnum 编号里那段数字（"RET-20240913" 只算一个编号）
        ("long_digits", r"(?<![A-Za-z0-9_\-])\d{6,}(?!\d)"),
    ),
    "contact": (
        ("phone", r"(?<!\d)1[3-9]\d{9}(?!\d)"),
        ("email", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ),
}
DEFAULT_PATTERN_GROUPS: tuple[str, ...] = ("date", "duration", "money", "percent", "quantity", "id_code")

# 术语候选的停用词（只挡高频虚词与套话，不挡业务词；业务词由项目词表与 Agent 判断）
_TERM_STOPWORDS = frozenset(
    """
    我们 你们 他们 她们 它们 这个 那个 这些 那些 什么 怎么 可以 需要 进行 通过 因为 所以 但是 如果
    以及 或者 而且 已经 目前 同时 由于 对于 关于 一个 一些 就是 不是 没有 还有 可能 应该 必须 主要
    相关 情况 问题 时候 地方 东西 方面 内容 部分 一定 一样 这种 那种 这样 那样 比较 为了 然后 另外
    比较 进行 提供 使用 包括 例如 比如 一般 通常 基本 具体 不同 相同 相关 对应 相应 一定 直接 间接
    时候 之后 之前 以上 以下 其中 其他 其它 我们 他们 自己 大家 各位 后续 前期 目前 现在 当时
    """.split()
)
_LATIN_STOPWORDS = frozenset(
    """
    the and for with that this from are was were will shall not can may has have had its our your their
    you they them then than there here what when where which who whom whose how why all any both each
    into over under out off own same so some such only very just but nor too also been being does did
    """.split()
)

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_RUN = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{2,}")

_DEFINITION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("is_defined_as", r"(?P<term>[\u4e00-\u9fffA-Za-z0-9_\-]{2,20}?)\s*(?:是指|指的是|定义为|被定义为|系指)\s*(?P<body>[^。；;\n]{2,120})"),
    ("so_called", r"所谓\s*(?P<term>[\u4e00-\u9fffA-Za-z0-9_\-]{2,20}?)\s*[，,：:]\s*(?P<body>[^。；;\n]{2,120})"),
    ("includes", r"(?P<term>[\u4e00-\u9fffA-Za-z0-9_\-]{2,20}?)\s*(?:包括|包含|分为)\s*(?P<body>[^。；;\n]{2,120})"),
)


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _line_offsets(text: str) -> tuple[list[str], list[int]]:
    lines = text.splitlines()
    offsets: list[int] = []
    cursor = 0
    for line in lines:
        offsets.append(cursor)
        cursor += len(line) + 1
    return lines, offsets


def _line_of(offsets: Sequence[int], position: int) -> int:
    """字符偏移 → 行号（1 起）。"""
    low, high = 0, len(offsets) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if offsets[middle] <= position:
            low = middle
        else:
            high = middle - 1
    return low + 1


def _context(text: str, start: int, end: int) -> dict[str, Any]:
    return {
        "before": text[max(0, start - CONTEXT_CHARS):start],
        "match": text[start:end],
        "after": text[end:end + CONTEXT_CHARS],
    }


class _Locator:
    """行号 → 分片/章节/页码。分片映射用写入时的行锚点，没有锚点就如实给 None。"""

    def __init__(self, chunks: Sequence[Any], sections: Sequence[dict[str, Any]]) -> None:
        self.chunk_ranges: list[tuple[int, int, int]] = []
        for chunk in chunks:
            ref = getattr(chunk, "source_ref", None)
            ref = ref if isinstance(ref, dict) else {}
            start = _as_int(ref.get("start_line"))
            end = _as_int(ref.get("end_line"))
            index = _as_int(getattr(chunk, "chunk_index", None))
            if start is None or end is None or index is None:
                continue
            self.chunk_ranges.append((start, end, index))
        self.chunk_ranges.sort()
        self.sections = sorted(sections, key=lambda item: int(item.get("line_no") or 0))

    def chunk_index(self, line_no: int) -> tuple[Optional[int], str]:
        for start, end, index in self.chunk_ranges:
            if start <= line_no <= end:
                return index, "line_anchor"
        return None, "unknown" if not self.chunk_ranges else "outside_chunk_range"

    def chapter_title(self, line_no: int) -> Optional[str]:
        current: Optional[str] = None
        for section in self.sections:
            if int(section.get("line_no") or 0) <= line_no:
                current = str(section.get("title") or "")
            else:
                break
        return current

    def locate(self, line_no: int) -> dict[str, Any]:
        chunk_index, link_source = self.chunk_index(line_no)
        return {
            "line_no": line_no,
            "chunk_index": chunk_index,
            "chunk_link_source": link_source,
            "chapter_title": self.chapter_title(line_no),
        }


def extract_term_candidates(
    text: str,
    *,
    min_length: int = 2,
    max_length: int = MAX_TERM_LENGTH,
    min_frequency: int = 2,
    limit: int = DEFAULT_LIMIT_PER_KIND,
    stopwords: Optional[Iterable[str]] = None,
) -> tuple[list[dict[str, Any]], bool]:
    """专名/术语**候选**：中文 n-gram 频次 + 同频最长优先剪枝，英文按词。

    返回的每条都只有"词、次数、出现位置"，没有"这是不是术语"的判断。
    剪枝规则（确定性）：若某个更长的候选与它次数相同，则短的那个是长候选的子串碎片，丢掉。
    """
    content = str(text or "")
    stop = set(_TERM_STOPWORDS) | set(_LATIN_STOPWORDS) | {str(item) for item in (stopwords or ())}
    length_floor = max(2, int(min_length or 2))
    length_ceiling = max(length_floor, int(max_length or MAX_TERM_LENGTH))
    frequency_floor = max(1, int(min_frequency or 1))

    counts: Counter[str] = Counter()
    for line in content.splitlines():
        for match in _CJK_RUN.finditer(line):
            run = match.group(0)
            if len(run) < length_floor:
                continue
            for size in range(length_floor, min(length_ceiling, len(run)) + 1):
                for start in range(0, len(run) - size + 1):
                    counts[run[start:start + size]] += 1
        for match in _LATIN_RUN.finditer(line):
            token = match.group(0)
            if len(token) >= max(3, length_floor):
                counts[token.lower()] += 1

    kept = {
        token: count
        for token, count in counts.items()
        if count >= frequency_floor and token not in stop
    }
    # 同频最长优先：短碎片丢弃（"退货流" 与 "退货流程" 同频 → 只留后者）
    ordered = sorted(kept, key=lambda token: (-len(token), -kept[token], token))
    survivors: dict[str, int] = {}
    for token in ordered:
        if any(token in longer and kept.get(longer) == kept[token] for longer in survivors):
            continue
        survivors[token] = kept[token]

    ranked = sorted(survivors.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))
    truncated = len(ranked) > max(1, int(limit))
    lines, offsets = _line_offsets(content)
    del lines
    results: list[dict[str, Any]] = []
    for token, count in ranked[: max(1, int(limit))]:
        occurrences: list[dict[str, Any]] = []
        for match in re.finditer(re.escape(token), content):
            occurrences.append({"line_no": _line_of(offsets, match.start()), "char_offset": match.start()})
            if len(occurrences) >= MAX_OCCURRENCES_PER_CANDIDATE:
                break
        results.append({"term": token, "frequency": count, "occurrences": occurrences})
    return results, truncated


def extract_pattern_candidates(
    text: str,
    *,
    groups: Sequence[str] = DEFAULT_PATTERN_GROUPS,
    limit_per_group: int = DEFAULT_LIMIT_PER_KIND,
    extra_patterns: Optional[dict[str, Sequence[tuple[str, str]]]] = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int], bool]:
    """按模式包找时间/时长/金额/百分比/数量/编号等候选，带上下文与位置。"""
    content = str(text or "")
    lines, offsets = _line_offsets(content)
    del lines
    available = {**PATTERN_GROUPS, **(extra_patterns or {})}
    selected = [str(name) for name in (groups or DEFAULT_PATTERN_GROUPS)]
    unknown_groups = sorted({name for name in selected if name not in available})
    results: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    truncated = False
    for group in selected:
        entries = available.get(group)
        if not entries:
            continue
        group_items: list[dict[str, Any]] = []
        total = 0
        for name, raw_pattern in entries:
            try:
                pattern = re.compile(str(raw_pattern))
            except re.error:
                logger.warning("忽略无法编译的模式 %s.%s", group, name)
                continue
            for match in pattern.finditer(content):
                total += 1
                if len(group_items) >= max(1, int(limit_per_group)):
                    continue
                start, end = match.span()
                group_items.append(
                    {
                        "pattern": name,
                        "value": match.group(0),
                        "line_no": _line_of(offsets, start),
                        "char_offset": start,
                        "context": _context(content, start, end),
                    }
                )
        results[group] = group_items
        counts[group] = total
        truncated = truncated or total > len(group_items)
    if unknown_groups:
        counts["_unknown_groups"] = len(unknown_groups)
        results["_unknown_groups"] = unknown_groups
    return results, counts, truncated


def extract_definition_candidates(
    text: str,
    *,
    limit: int = DEFAULT_LIMIT_PER_KIND,
    patterns: Optional[Sequence[tuple[str, str]]] = None,
) -> tuple[list[dict[str, Any]], bool]:
    """术语定义句候选：「X 是指 …」「所谓 X：…」「X 包括 …」，带句与位置。"""
    content = str(text or "")
    lines, offsets = _line_offsets(content)
    del lines
    pack = patterns or _DEFINITION_PATTERNS
    seen: set[tuple[str, int]] = set()
    results: list[dict[str, Any]] = []
    truncated = False
    for name, raw_pattern in pack:
        try:
            pattern = re.compile(str(raw_pattern))
        except re.error:
            logger.warning("忽略无法编译的定义模式：%r", name)
            continue
        for match in pattern.finditer(content):
            term = str(match.groupdict().get("term") or "").strip()
            body = str(match.groupdict().get("body") or "").strip()
            if not term or not body:
                continue
            line_no = _line_of(offsets, match.start())
            key = (term, line_no)
            if key in seen:
                continue
            seen.add(key)
            if len(results) >= max(1, int(limit)):
                truncated = True
                continue
            results.append(
                {
                    "pattern": name,
                    "term_candidate": term,
                    "body": body,
                    "line_no": line_no,
                    "char_offset": match.start(),
                }
            )
    results.sort(key=lambda item: (item["line_no"], item["char_offset"]))
    return results, truncated


def extract_paragraph_candidates(
    text: str,
    *,
    limit: int = DEFAULT_LIMIT_PER_KIND,
    min_chars: int = 1,
) -> tuple[list[dict[str, Any]], bool]:
    """段落坐标候选（空行分块）：行范围、字数、外形标签、开头预览。**不判断有没有业务信息**。"""
    content = str(text or "")
    lines = content.splitlines()
    paragraphs: list[dict[str, Any]] = []
    current: list[tuple[int, str]] = []

    def _flush() -> None:
        if not current:
            return
        body = "\n".join(item[1] for item in current)
        if len(body.strip()) < max(1, int(min_chars or 1)):
            current.clear()
            return
        shape = "text"
        stripped_lines = [item[1].strip() for item in current if item[1].strip()]
        if stripped_lines and all(re.match(r"^(?:[-*+]|\d+[.、)])\s+", line) for line in stripped_lines):
            shape = "list"
        elif any("|" in line for line in stripped_lines):
            shape = "table_like"
        elif stripped_lines and stripped_lines[0].startswith("#"):
            shape = "heading"
        paragraphs.append(
            {
                "start_line": current[0][0],
                "end_line": current[-1][0],
                "line_total": len(current),
                "char_count": len(body.strip()),
                "shape": shape,
                "preview": body.strip().replace("\n", " ")[:120],
            }
        )
        current.clear()

    for line_no, line in enumerate(lines, start=1):
        if line.strip():
            current.append((line_no, line))
        else:
            _flush()
    _flush()
    truncated = len(paragraphs) > max(1, int(limit))
    return paragraphs[: max(1, int(limit))], truncated


def extract_table_candidates(
    text: str,
    *,
    metadata: Optional[dict[str, Any]] = None,
    limit: int = DEFAULT_LIMIT_PER_KIND,
) -> tuple[list[dict[str, Any]], bool]:
    """表格块候选：markdown 表格（带行范围）与解析时已识别的表格（无行号就如实给 None）。"""
    content = str(text or "")
    lines = content.splitlines()
    tables: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if "|" not in line:
            index += 1
            continue
        block: list[tuple[int, str]] = []
        while index < len(lines) and "|" in lines[index]:
            block.append((index + 1, lines[index]))
            index += 1
        if len(block) < 2 or not re.match(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", block[1][1]):
            continue
        header = [cell.strip() for cell in block[0][1].strip().strip("|").split("|")]
        tables.append(
            {
                "source": "markdown_table",
                "start_line": block[0][0],
                "end_line": block[-1][0],
                "row_total": len(block) - 2,
                "column_total": len(header),
                "header": header,
            }
        )
    parsed_tables = metadata.get("tables") if isinstance(metadata, dict) else None
    if isinstance(parsed_tables, list):
        for position, table in enumerate(parsed_tables):
            rows = table if isinstance(table, list) else []
            header = [str(cell) for cell in (rows[0] if rows else [])]
            tables.append(
                {
                    "source": "parsed_table",
                    "table_index": position,
                    "start_line": None,
                    "end_line": None,
                    "row_total": max(0, len(rows) - 1),
                    "column_total": len(header),
                    "header": header[:20],
                }
            )
    truncated = len(tables) > max(1, int(limit))
    return tables[: max(1, int(limit))], truncated


def _vocabulary_index(vocabulary: Optional[Iterable[Any]]) -> dict[str, str]:
    index: dict[str, str] = {}
    for entry in vocabulary or ():
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "term")
        for name in [entry.get("name"), *(entry.get("aliases") or [])]:
            text = str(name or "").strip()
            if text:
                index.setdefault(text.lower(), kind)
    return index


async def enumerate_document_candidates(
    session: AsyncSession,
    *,
    project_id: int,
    source_id: int,
    kinds: Optional[Sequence[str]] = None,
    pattern_groups: Optional[Sequence[str]] = None,
    limit_per_kind: int = DEFAULT_LIMIT_PER_KIND,
    min_term_frequency: int = 2,
    vocabulary: Optional[Iterable[Any]] = None,
    extra_patterns: Optional[dict[str, Sequence[tuple[str, str]]]] = None,
) -> dict[str, Any]:
    """枚举一份资料的候选（只带位置），供第 1/2 遍使用。

    词典默认取项目本体/术语（对象名 + 别名）用于**标注**候选是否已在词表中，并报出
    "词表里有、这份资料一次都没提到"的项——这是本体引导与空白格判断的输入，不是结论。
    """
    source = (
        await session.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.id == int(source_id),
            )
        )
    ).scalars().first()
    if source is None:
        return {
            "success": False,
            "found": False,
            "project_id": int(project_id),
            "source_id": int(source_id),
            "error": f"项目 {project_id} 内没有 id={source_id} 的资料",
        }

    requested = [str(kind) for kind in (kinds or CANDIDATE_KINDS)]
    unknown_kinds = sorted({kind for kind in requested if kind not in CANDIDATE_KINDS})
    selected = [kind for kind in CANDIDATE_KINDS if kind in requested]
    cap = min(max(1, int(limit_per_kind or DEFAULT_LIMIT_PER_KIND)), MAX_LIMIT_PER_KIND)

    from services.document_structure_profile import load_source_chunks

    chunks = await load_source_chunks(session, project_id=int(project_id), source=source)
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    content = str(source.content or "")
    text_source = "source_content"
    if not content.strip():
        content = "\n\n".join(str(getattr(chunk, "content", "") or "") for chunk in chunks)
        text_source = "chunks"

    sections = detect_document_sections(content)
    locator = _Locator(chunks, sections)
    lines = content.splitlines()
    _lines, line_offsets = _line_offsets(content)
    vocabulary_index = _vocabulary_index(vocabulary)

    candidates: dict[str, Any] = {}
    counts: dict[str, Any] = {}
    truncated: dict[str, bool] = {}

    if "sections" in selected:
        rows: list[dict[str, Any]] = []
        for position, section in enumerate(sections):
            next_line = (
                int(sections[position + 1]["line_no"])
                if position + 1 < len(sections)
                else len(lines) + 1
            )
            start = int(section["line_no"])
            rows.append(
                {
                    **section,
                    "end_line": max(start, next_line - 1),
                    "char_count": sum(len(line) for line in lines[start - 1:max(start, next_line - 1)]),
                    **{key: value for key, value in locator.locate(start).items() if key != "line_no"},
                }
            )
        candidates["sections"] = rows
        counts["sections"] = len(sections)
        truncated["sections"] = False

    if "paragraphs" in selected:
        rows, cut = extract_paragraph_candidates(content, limit=cap)
        for row in rows:
            row.update({key: value for key, value in locator.locate(row["start_line"]).items() if key != "line_no"})
        candidates["paragraphs"] = rows
        counts["paragraphs"] = len(rows)
        truncated["paragraphs"] = cut

    if "terms" in selected:
        rows, cut = extract_term_candidates(content, min_frequency=min_term_frequency, limit=cap)
        for row in rows:
            key = row["term"].lower()
            row["in_vocabulary"] = key in vocabulary_index
            if row["in_vocabulary"]:
                row["vocabulary_kind"] = vocabulary_index[key]
        candidates["terms"] = rows
        counts["terms"] = len(rows)
        truncated["terms"] = cut

    if vocabulary is not None:
        # 词表命中/缺席按**正文是否提到**判定，而不是"有没有成为候选"——
        # 只在正文里出现一次的专名不会过频次门槛，但它是提到过的；把它算成"缺席"
        # 会造出假的依据缺口（口径：样本不在不代表数据源没有）。
        matches: list[dict[str, Any]] = []
        absent: list[str] = []
        for name, kind in sorted(vocabulary_index.items()):
            pattern = re.compile(re.escape(name), re.IGNORECASE)
            hits = [match.start() for match in pattern.finditer(content)]
            if hits:
                matches.append(
                    {
                        "name": name,
                        "kind": kind,
                        "mentions": len(hits),
                        "first_line_no": _line_of(line_offsets, hits[0]),
                    }
                )
            else:
                absent.append(name)
        candidates["vocabulary_matches"] = matches[:cap]
        candidates["vocabulary_absent"] = absent[:cap]
        candidates["vocabulary_size"] = len(vocabulary_index)
        counts["vocabulary_matches"] = len(matches)
        counts["vocabulary_absent"] = len(absent)
        truncated["vocabulary_matches"] = len(matches) > len(matches[:cap])
        truncated["vocabulary_absent"] = len(absent) > len(absent[:cap])

    if "definitions" in selected:
        rows, cut = extract_definition_candidates(content, limit=cap)
        for row in rows:
            row.update({key: value for key, value in locator.locate(row["line_no"]).items() if key != "line_no"})
        candidates["definitions"] = rows
        counts["definitions"] = len(rows)
        truncated["definitions"] = cut

    if "patterns" in selected:
        groups = list(pattern_groups or DEFAULT_PATTERN_GROUPS)
        rows, group_counts, cut = extract_pattern_candidates(
            content, groups=groups, limit_per_group=cap, extra_patterns=extra_patterns
        )
        for group, items in rows.items():
            if not isinstance(items, list):
                continue
            for item in items:
                item.update(
                    {key: value for key, value in locator.locate(item["line_no"]).items() if key != "line_no"}
                )
        candidates["patterns"] = rows
        counts["patterns"] = group_counts
        truncated["patterns"] = cut

    if "tables" in selected:
        rows, cut = extract_table_candidates(content, metadata=metadata, limit=cap)
        for row in rows:
            if row.get("start_line"):
                row.update(
                    {key: value for key, value in locator.locate(row["start_line"]).items() if key != "line_no"}
                )
        candidates["tables"] = rows
        counts["tables"] = len(rows)
        truncated["tables"] = cut

    return {
        "success": True,
        "found": True,
        "project_id": int(project_id),
        "source_id": int(source_id),
        "source_name": str(source.source_name or ""),
        "file_name": str((metadata.get("file") or {}).get("file_name") or source.source_name or ""),
        "kinds": selected,
        "unknown_kinds": unknown_kinds,
        "pattern_groups": list(pattern_groups or DEFAULT_PATTERN_GROUPS) if "patterns" in selected else [],
        "line_total": len(lines),
        "char_total": len(content),
        "text_source": text_source,
        "anchors_available": bool(locator.chunk_ranges),
        "candidates": candidates,
        "counts": counts,
        "truncated": truncated,
        "hints": [
            "候选只带位置与次数，不含任何结论；是不是业务实体、该不该建对象由你裁决。",
            "分片定位来自写入时的行锚点；`chunk_link_source=unknown` 表示这份资料的分片没有行锚点，"
            "请按行号回读原文核对。",
        ],
    }
