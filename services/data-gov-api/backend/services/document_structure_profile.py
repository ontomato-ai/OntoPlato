"""文档结构画像：一份资料"长什么样"的确定性事实（Pass 0/1 的共同输入）。

为什么要有它：深挖方法论的第 0 遍要求先把语料统计事实立起来（章节数、分片数、页数、
是否扫描件、编码、表格块、段落数），第 1 遍要靠章节树与分片分布决定"先看哪里"。
此前这些数字只能靠模型在对话里估，或者每个会话自己写脚本数一遍——都不稳定。
文档侧此前只有 Excel 的等价物（`inspect_workbook`），这里是它的对等物。

三条口径：

1. **只报事实，不给结论**：不判断"这份资料有没有价值""该抽哪些维度"，那是 Agent 与用户的事。
2. **已知 / 未记录 / 不适用 要分开**：`encoding`、`ocr_used` 这类只有解析当时知道的事实，
   历史档案里没有就如实列进 `unknown_fields`；`page_count` 对 md/txt/docx 是格式上不存在页概念，
   列进 `not_applicable_fields`——**两者都不是 0**（对齐"样本不在不代表数据源没有"）。
3. **能从库里回算的就回算**：章节树、分片分布、锚点覆盖率、页跨度都以 `document_chunks`
   为准，不依赖解析时那份快照（快照可能因为重新解析而落后）。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DocumentChunk
from app.models.knowledge_v2 import KnowledgeSource

logger = logging.getLogger(__name__)

DEFAULT_DOCUMENT_LIMIT = 200

# 只有 PDF 有"页"这个概念；别的格式报 null 时是"格式上没有"，不是"没记录"
_PAGE_AWARE_SUFFIXES = (".pdf",)
# 平台只在 docx 解析里识别表格块；其它格式报 null 时是"平台没有为它做这件事"
_TABLE_AWARE_SUFFIXES = (".docx",)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _file_name(source: KnowledgeSource) -> str:
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    nested = metadata.get("file") if isinstance(metadata.get("file"), dict) else {}
    return _text(nested.get("file_name")) or _text(metadata.get("file_name")) or _text(source.source_name)


def _suffix(file_name: str, content_type: str) -> str:
    name = file_name.lower()
    index = name.rfind(".")
    if index > 0:
        return name[index:]
    type_map = {
        "text/markdown": ".md",
        "text/plain": ".txt",
        "application/pdf": ".pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    }
    return type_map.get(_text(content_type).lower(), "")


def _cjk_ratio(text: str) -> float:
    visible = [char for char in text if not char.isspace()]
    if not visible:
        return 0.0
    cjk = sum(1 for char in visible if "\u4e00" <= char <= "\u9fff")
    return round(cjk / len(visible), 4)


def _language_hint(ratio: float, text: str) -> str:
    if ratio >= 0.15:
        return "zh"
    letters = sum(1 for char in text if char.isascii() and char.isalpha())
    if letters >= max(20, len(text) * 0.3):
        return "en"
    return "unknown"


def _chapter_rows(
    chunks: Sequence[DocumentChunk],
    declared: Any,
    *,
    document_id: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """章节树（以分片为准）+ 声明了却没有分片的章节（两份事实都要如实报出来）。

    每章同时给出**父块键**（`<document_id>:chapter:<no>`，无章节时为 `<document_id>:document`）：
    抽取与收敛按父块（章节）记账，检索与逐块抽取仍用小块。
    """
    prefix = str(document_id or "").strip() or "document"
    buckets: dict[Any, dict[str, Any]] = {}
    for chunk in chunks:
        key = getattr(chunk, "chapter_no", None)
        title = _text(getattr(chunk, "chapter_title", ""))
        if key is None and not title:
            key = ""
        bucket = buckets.setdefault(
            key,
            {
                "chapter_no": _as_int(key),
                "title": title,
                "parent_key": (
                    f"{prefix}:chapter:{_as_int(key)}"
                    if _as_int(key) is not None
                    else f"{prefix}:document"
                ),
                "parent_start_line": _as_int((getattr(chunk, "source_ref", None) or {}).get("parent_start_line"))
                if isinstance(getattr(chunk, "source_ref", None), dict)
                else None,
                "parent_end_line": _as_int((getattr(chunk, "source_ref", None) or {}).get("parent_end_line"))
                if isinstance(getattr(chunk, "source_ref", None), dict)
                else None,
                "chunk_total": 0,
                "char_total": 0,
                "page_start": None,
                "page_end": None,
                "line_start": None,
                "line_end": None,
            },
        )
        if title and not bucket["title"]:
            bucket["title"] = title
        bucket["chunk_total"] += 1
        bucket["char_total"] += int(getattr(chunk, "char_count", 0) or 0)
        ref = getattr(chunk, "source_ref", None)
        ref = ref if isinstance(ref, dict) else {}
        # 注意 ref 里的键名是 start_line/end_line，而画像里的字段是 line_start/line_end
        for field, ref_key, pick in (
            ("page_start", "page_start", min),
            ("page_end", "page_end", max),
            ("line_start", "start_line", min),
            ("line_end", "end_line", max),
        ):
            value = _as_int(ref.get(ref_key))
            if value is None:
                continue
            current = bucket[field]
            bucket[field] = value if current is None else pick(current, value)

    rows = sorted(
        buckets.values(),
        key=lambda item: (item["chapter_no"] is None, item["chapter_no"] or 0, item["title"]),
    )
    declared_rows = [item for item in (declared if isinstance(declared, list) else []) if isinstance(item, dict)]
    present = {(item["chapter_no"], item["title"]) for item in rows}
    missing = [
        {"chapter_no": _as_int(item.get("chapter_no")), "title": _text(item.get("title")), "line_no": _as_int(item.get("line_no"))}
        for item in declared_rows
        if (_as_int(item.get("chapter_no")), _text(item.get("title"))) not in present
    ]
    return rows, missing


async def load_source_chunks(
    db: AsyncSession, *, project_id: int, source: KnowledgeSource
) -> list[DocumentChunk]:
    """分片归属走与覆盖统计**同一套**解析规则（知识语义索引），不要自己按分片序号猜。"""
    from services.knowledge_semantic_indexer import KnowledgeSemanticIndexService

    rows = await KnowledgeSemanticIndexService().fetch_document_chunks_for_source(
        db,
        project_id=int(project_id),
        source=source,
    )
    return sorted(rows, key=lambda row: int(getattr(row, "chunk_index", 0) or 0))


def build_structure_profile(
    source: KnowledgeSource,
    *,
    chunks: Sequence[DocumentChunk],
) -> dict[str, Any]:
    """把一份资料的解析事实与分片事实合成结构画像（纯函数，便于单测）。"""
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    nested_file = metadata.get("file") if isinstance(metadata.get("file"), dict) else {}
    file_name = _file_name(source)
    content_type = _text(source.content_type) or _text(nested_file.get("file_type"))
    suffix = _suffix(file_name, content_type)
    content = _text(source.content) or "\n\n".join(_text(chunk.content) for chunk in chunks)

    char_total = _as_int(metadata.get("char_count"))
    if char_total is None:
        char_total = len(content) if content else sum(int(chunk.char_count or 0) for chunk in chunks)

    paragraph_count = _as_int(metadata.get("paragraph_count"))
    if paragraph_count is None and content:
        paragraph_count = sum(1 for line in content.splitlines() if line.strip())

    page_count = _as_int(metadata.get("page_count"))
    page_values = [
        value
        for chunk in chunks
        for value in (_as_int((chunk.source_ref or {}).get("page_start")) if isinstance(chunk.source_ref, dict) else None,)
        if value is not None
    ] + [
        value
        for chunk in chunks
        for value in (_as_int((chunk.source_ref or {}).get("page_end")) if isinstance(chunk.source_ref, dict) else None,)
        if value is not None
    ]
    if page_count is None and page_values:
        page_count = max(page_values)

    ocr_used = metadata.get("ocr_used")
    ocr_used = bool(ocr_used) if isinstance(ocr_used, bool) else None
    table_count = _as_int(metadata.get("table_count"))

    unknown_fields: list[str] = []
    not_applicable: dict[str, str] = {}
    if metadata.get("encoding") in (None, ""):
        unknown_fields.append("encoding")
    if ocr_used is None:
        unknown_fields.append("ocr_used")
    if suffix not in _PAGE_AWARE_SUFFIXES:
        not_applicable["page_count"] = "该格式没有页概念（只有 PDF 报页数）"
        page_count = None
    elif page_count is None:
        unknown_fields.append("page_count")
    if suffix not in _TABLE_AWARE_SUFFIXES:
        not_applicable["table_count"] = "平台只在 docx 解析里识别表格块，其它格式没有做"
        table_count = None

    document_id = f"knowledge-source-{source.id}" if source.id else "document"
    chapter_rows, chapters_without_chunks = _chapter_rows(
        chunks, metadata.get("chapters"), document_id=document_id
    )

    char_values = [int(chunk.char_count or 0) for chunk in chunks]
    token_total = sum(int(chunk.token_count or 0) for chunk in chunks)
    anchored_line = 0
    anchored_page = 0
    for chunk in chunks:
        ref = chunk.source_ref if isinstance(chunk.source_ref, dict) else {}
        if _as_int(ref.get("start_line")) is not None or _as_int(ref.get("end_line")) is not None:
            anchored_line += 1
        if _as_int(ref.get("page_start")) is not None or _as_int(ref.get("page_end")) is not None:
            anchored_page += 1

    ratio = _cjk_ratio(content)
    return {
        # 未落库的对象没有 id（纯函数路径），如实给 None 而不是编一个
        "source_id": _as_int(source.id),
        "source_name": _text(source.source_name),
        "source_kind": _text(source.source_kind),
        "file_id": _text(metadata.get("file_id")),
        "file_name": file_name,
        "file_type": _text(nested_file.get("file_type")) or content_type,
        "file_size": _as_int(nested_file.get("file_size")),
        "parse_kind": _text(metadata.get("parse_kind")),
        "content_type": content_type,
        "char_count": char_total,
        "chunk_total": len(chunks),
        "chapter_total": len(chapter_rows),
        # 父子块口径：parent_total=父块（章节）数，chunk_total=小块（检索/抽取单元）数
        "parent_total": len(chapter_rows) or 1,
        "parent_key": chapter_rows[0]["parent_key"] if len(chapter_rows) == 1 else None,
        "section_total": len(metadata.get("sections") or []) if isinstance(metadata.get("sections"), list) else 0,
        "paragraph_count": paragraph_count,
        "page_count": page_count,
        "encoding": _text(metadata.get("encoding")) or None,
        "ocr_used": ocr_used,
        # 扫描件信号：解析时确认走了 OCR 才算 True；没记录就是"不知道"，不当 False
        "is_probably_scanned": True if ocr_used else (None if ocr_used is None else False),
        "table_count": table_count,
        "cjk_ratio": ratio,
        "language_hint": _language_hint(ratio, content),
        "chapter_tree": chapter_rows,
        "chapters_without_chunks": chapters_without_chunks,
        "anchors": {
            "chunks_with_line_anchor": anchored_line,
            "chunks_with_page_anchor": anchored_page,
            "chunks_without_anchor": len(chunks) - anchored_line,
        },
        "chunk_stats": {
            "char_min": min(char_values) if char_values else None,
            "char_max": max(char_values) if char_values else None,
            "char_mean": round(sum(char_values) / len(char_values), 1) if char_values else None,
            "token_total": token_total,
        },
        "unknown_fields": unknown_fields,
        "not_applicable_fields": not_applicable,
    }


async def load_document_structure_profile(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: int,
) -> Optional[dict[str, Any]]:
    """单份资料的结构画像；项目内没有这份资料时返回 None。"""
    source = (
        await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.id == int(source_id),
            )
        )
    ).scalars().first()
    if source is None:
        return None
    chunks = await load_source_chunks(db, project_id=int(project_id), source=source)
    return build_structure_profile(source, chunks=chunks)


async def list_document_structure_profiles(
    db: AsyncSession,
    *,
    project_id: int,
    source_ids: Optional[Iterable[int]] = None,
    limit: int = DEFAULT_DOCUMENT_LIMIT,
) -> list[dict[str, Any]]:
    """项目内文档的语料结构总览（Pass 0 的语料清单）。"""
    stmt = select(KnowledgeSource).where(KnowledgeSource.project_id == int(project_id))
    if source_ids is not None:
        normalized = [int(value) for value in source_ids]
        if not normalized:
            return []
        stmt = stmt.where(KnowledgeSource.id.in_(normalized))
    sources = (await db.execute(stmt.order_by(KnowledgeSource.id.asc()))).scalars().all()
    profiles: list[dict[str, Any]] = []
    for source in sources[: max(1, int(limit or DEFAULT_DOCUMENT_LIMIT))]:
        chunks = await load_source_chunks(db, project_id=int(project_id), source=source)
        profiles.append(build_structure_profile(source, chunks=chunks))
    return profiles
