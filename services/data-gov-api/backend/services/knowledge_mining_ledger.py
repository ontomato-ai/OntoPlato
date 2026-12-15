"""文档深挖覆盖账本：项目级持有（工作区文件只作视图）。

为什么要服务端化：账本是「遗漏」唯一可观测的载体，必须跨会话、跨上下文压缩存活，
页面上还要能只读展示「挖到哪了」。只把它放在工作区文件或对话里，压缩后必丢、换会话
就得重来。见 `docs/ai-harness-redesign/2026-09-19-非结构化文档持续深挖与本体引导检索方案.md`。

三条口径（与方案 §9.4 一致）：

1. **数字来自数据库，解释来自模型**：分片/知识/依据覆盖由 `knowledge_document_coverage`
   从库里算；账本只承载模型给的解释（维度清单、逐分片判词、冲突裁决、预算）。
2. **不是业务实体**：没有审批、没有状态机、**不做完成门禁**。`converged` 是算出来的事实，
   不是"必须满足才能结束"的关卡。
3. **写入不静默丢弃**：未知段名、非法状态值、缺键字段、无理由的"无业务信息"判词都会
   明确报错——模型可以据此改，而不是以为写进去了。

JSON 列上的注意：`sections` 整份替换，段内条目在合并时**先拷贝再改**，绝不原地改已加载
对象（曾因此让 UPDATE 被 SQLAlchemy 静默跳过，见 `docs/lessons/bugs.md`）。
"""

from __future__ import annotations

import logging
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime
from typing import Any, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_v2 import KnowledgeMiningLedger

logger = logging.getLogger(__name__)

# 账本按段存放：段内结构属方法论范畴，平台只校验键与状态词表，不写死业务字段
LIST_SECTIONS = ("corpus", "dimensions", "matrix", "chunk_notes", "conflicts", "gaps")
DICT_SECTIONS = ("budget",)
LEDGER_SECTIONS = LIST_SECTIONS + DICT_SECTIONS

# 段内条目靠这些字段去重与增量更新（缺任何一个都拒绝写入，不做"猜一条"
# 这种静默兜底——猜错会把两条真实条目合成一条）
_SECTION_KEY_FIELDS: dict[str, tuple[str, ...]] = {
    "corpus": ("source_id",),
    "dimensions": ("dimension",),
    "matrix": ("source_id", "dimension"),
    "chunk_notes": ("source_id", "chunk_index"),
    "conflicts": ("conflict_type", "subject"),
    "gaps": ("gap",),
}

# 状态词表：只有封闭词表才能让"挖到哪了"可统计
DIMENSION_STATUSES = ("pending", "in_progress", "converged", "deferred")
CELL_STATUSES = ("produced", "explained_absent", "pending")
CHUNK_VERDICTS = ("mined", "no_business_info", "deferred")
CONFLICT_STATES = ("open", "resolved")
DEFAULT_STATUS = "pending"
DEFAULT_CONFLICT_STATE = "open"

_STATUS_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "dimensions": ("status", DIMENSION_STATUSES),
    "matrix": ("status", CELL_STATUSES),
    "chunk_notes": ("verdict", CHUNK_VERDICTS),
    "conflicts": ("state", CONFLICT_STATES),
}

# 分片判词口径：「无业务信息」= 已解释，不算缺口；「暂缓」= 已知缺口但还没做
EXPLAINED_ABSENT_VERDICT = "no_business_info"
DEFERRED_VERDICT = "deferred"

# 条目没写状态时的计数口径（"未表态"一律按还没做算，不能当成已完成）
_STATUS_DEFAULTS: dict[str, str] = {
    "dimensions": DEFAULT_STATUS,
    "matrix": DEFAULT_STATUS,
    "chunk_notes": DEFERRED_VERDICT,
    "conflicts": DEFAULT_CONFLICT_STATE,
}

MAX_LEDGER_ITEMS_PER_SECTION = 500
MAX_GAP_CHUNKS = 50
DEFAULT_DOCUMENT_LIMIT = 200


class LedgerValidationError(ValueError):
    """账本写入被拒的原因。消息要能直接讲给模型听，不要静默丢弃。"""


def empty_ledger_sections() -> dict[str, Any]:
    """空账本骨架（读不到账本时返回它，**不写库**——读操作不该产生副作用）。"""
    return {
        **{name: [] for name in LIST_SECTIONS},
        **{name: {} for name in DICT_SECTIONS},
    }


def _text(value: Any) -> str:
    return str(value or "").strip()


def _safe_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


async def _load_row(session: AsyncSession, *, project_id: int) -> Optional[KnowledgeMiningLedger]:
    return (
        await session.execute(
            select(KnowledgeMiningLedger).where(
                KnowledgeMiningLedger.project_id == int(project_id)
            )
        )
    ).scalars().first()


def _serialize(row: KnowledgeMiningLedger) -> dict[str, Any]:
    stored = row.sections if isinstance(row.sections, dict) else {}
    # 读宽容：保留库里已有的未知段（未来版本新增的段不能被这次读丢），已知段补默认空值
    sections = dict(stored)
    for name, value in empty_ledger_sections().items():
        sections.setdefault(name, value)
    return {
        "project_id": int(row.project_id),
        "exists": True,
        "revision": int(row.revision or 0),
        "sections": sections,
        "last_session_id": row.last_session_id,
        "created_at": row.created_at.isoformat() if isinstance(row.created_at, datetime) else None,
        "updated_at": row.updated_at.isoformat() if isinstance(row.updated_at, datetime) else None,
    }


async def load_ledger(session: AsyncSession, *, project_id: int) -> dict[str, Any]:
    """读项目账本；没有就返回空骨架（`exists=False`），**不写库**。"""
    row = await _load_row(session, project_id=project_id)
    if row is None:
        return {
            "project_id": int(project_id),
            "exists": False,
            "revision": 0,
            "sections": empty_ledger_sections(),
            "last_session_id": None,
            "created_at": None,
            "updated_at": None,
        }
    return _serialize(row)


def _item_key(section: str, item: dict[str, Any]) -> tuple[str, ...]:
    parts: list[str] = []
    for field in _SECTION_KEY_FIELDS[section]:
        value = item.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            raise LedgerValidationError(
                f"{section} 的第 {len(parts) + 1} 个键字段 `{field}` 不能为空"
                f"（账本靠 {list(_SECTION_KEY_FIELDS[section])} 去重与增量更新）"
            )
        parts.append(str(value).strip())
    return tuple(parts)


def _validate_item(section: str, item: dict[str, Any], position: int) -> None:
    status_field, allowed = _STATUS_FIELDS.get(section, (None, ()))
    if status_field:
        value = item.get(status_field)
        if value not in (None, ""):
            if str(value).strip() not in allowed:
                raise LedgerValidationError(
                    f"{section}[{position}].{status_field}={value!r} 不在允许的取值里：{list(allowed)}"
                )
    if section == "chunk_notes":
        verdict = _text(item.get("verdict"))
        if not verdict:
            raise LedgerValidationError(
                f"chunk_notes[{position}] 必须给 verdict（{list(CHUNK_VERDICTS)}）："
                "没有结论的分片不能记成「已看过」"
            )
        if verdict == EXPLAINED_ABSENT_VERDICT and not _text(item.get("reason")):
            raise LedgerValidationError(
                f"chunk_notes[{position}] 判为无业务信息时必须写明 reason"
                "（目录、致谢、免责声明、页眉页脚…），否则缺口会被糊过去"
            )
    if section == "conflicts":
        if _text(item.get("state")) == "resolved" and not _text(item.get("verdict")):
            raise LedgerValidationError(
                f"conflicts[{position}] 标为 resolved 时必须写明 verdict（怎么裁决的、依据是什么）"
            )


def _merge_section(
    section: str,
    before: Any,
    incoming: Any,
    *,
    replace: bool,
) -> tuple[Any, dict[str, Any]]:
    if section in DICT_SECTIONS:
        if not isinstance(incoming, dict):
            raise LedgerValidationError(f"{section} 必须是对象，收到 {type(incoming).__name__}")
        base: dict[str, Any] = {} if replace or not isinstance(before, dict) else dict(before)
        base.update(incoming)
        return base, {"mode": "replace" if replace else "merge", "keys": sorted(str(k) for k in incoming)}

    if not isinstance(incoming, list):
        raise LedgerValidationError(f"{section} 必须是数组，收到 {type(incoming).__name__}")
    items: list[dict[str, Any]] = []
    if not replace and isinstance(before, list):
        # 先拷贝再改：JSON 列上原地改已加载对象会让 UPDATE 被静默跳过
        items = [dict(entry) for entry in before if isinstance(entry, dict)]
    index: dict[tuple[str, ...], int] = {}
    for position, entry in enumerate(items):
        index.setdefault(_item_key(section, entry), position)

    added = 0
    updated = 0
    for position, entry in enumerate(incoming):
        if not isinstance(entry, dict):
            raise LedgerValidationError(f"{section}[{position}] 必须是对象")
        _validate_item(section, entry, position)
        key = _item_key(section, entry)
        if key in index and index[key] < len(items):
            items[index[key]] = {**items[index[key]], **entry}
            updated += 1
        else:
            index[key] = len(items)
            items.append(dict(entry))
            added += 1
    if len(items) > MAX_LEDGER_ITEMS_PER_SECTION:
        raise LedgerValidationError(
            f"{section} 条目数 {len(items)} 超过上限 {MAX_LEDGER_ITEMS_PER_SECTION}；"
            "账本是覆盖视图，不是数据仓库——超量明细应落在知识产物里"
        )
    return items, {
        "mode": "replace" if replace else "merge",
        "added": added,
        "updated": updated,
        "total": len(items),
    }


def _validate_write_payload(
    sections: Any,
    replace_sections: Iterable[str],
) -> tuple[dict[str, Any], set[str]]:
    if not isinstance(sections, dict) or not sections:
        raise LedgerValidationError(
            f"sections 必须是非空对象，键取自 {list(LEDGER_SECTIONS)}（不要整份重写账本）"
        )
    unknown = [name for name in sections if name not in LEDGER_SECTIONS]
    if unknown:
        raise LedgerValidationError(
            f"未知账本段：{sorted(unknown)}；允许的段是 {list(LEDGER_SECTIONS)}"
        )
    replace_set = {str(name) for name in (replace_sections or ())}
    unknown_replace = sorted(replace_set - set(LEDGER_SECTIONS))
    if unknown_replace:
        raise LedgerValidationError(f"未知的整段替换目标：{unknown_replace}")
    return sections, replace_set


async def update_ledger(
    session: AsyncSession,
    *,
    project_id: int,
    sections: dict[str, Any],
    replace_sections: Optional[Iterable[str]] = None,
    session_id: str = "",
) -> dict[str, Any]:
    """按段写入账本（默认合并，可指定整段替换），返回写后**从库里回读**的账本与本次变更摘要。

    合并口径：数组段按段内键字段去重，已存在的条目**只覆盖本次带来的字段**（增量更新），
    字典段（`budget`）做浅合并。调用方负责提交事务（本函数只 flush，不 commit）。
    """
    payload, replace_set = _validate_write_payload(sections, replace_sections or ())

    row = await _load_row(session, project_id=project_id)
    created = row is None
    if row is None:
        row = KnowledgeMiningLedger(
            project_id=int(project_id),
            revision=1,
            sections=empty_ledger_sections(),
            last_session_id=_text(session_id) or None,
        )
        session.add(row)
        current = empty_ledger_sections()
    else:
        current = dict(row.sections) if isinstance(row.sections, dict) else empty_ledger_sections()

    changes: dict[str, Any] = {}
    for name, incoming in payload.items():
        merged, detail = _merge_section(
            name,
            current.get(name),
            incoming,
            replace=name in replace_set,
        )
        current[name] = merged
        changes[name] = detail

    row.sections = current  # 整份替换，避免 JSON 列原地修改被跳过
    row.revision = 1 if created else int(row.revision or 1) + 1
    if _text(session_id):
        row.last_session_id = _text(session_id)

    await session.flush()
    # 回读数据库：写 JSON 字段后必须核对真正落库的内容，不能只看内存对象
    persisted = await _load_row(session, project_id=project_id)
    if persisted is None:
        raise LedgerValidationError("账本写入后回读失败（事务未落库）")
    ledger = _serialize(persisted)
    return {
        "ledger": ledger,
        "revision": ledger["revision"],
        "created": created,
        "changes": changes,
    }


async def record_read_range(
    session: AsyncSession,
    *,
    project_id: int,
    source_id: int,
    chunk_indexes: Iterable[Any],
    owner: str = "",
    max_ranges: int = 100,
) -> dict[str, Any]:
    """把一次 read_knowledge 实际返回的分片窗口记进账本 budget（只记事实，不解释）。

    目的：区分「读过但没结论」与「根本没读」。key 形如 ``read:<source>:<start>-<end>``，
    按区间合并（重叠区间只取并集的上界，不做复杂运算）；保留最近 max_ranges 个键。
    """
    indexes = sorted({
        int(value)
        for value in chunk_indexes
        if value is not None and str(value).strip().lstrip("-").isdigit()
    })
    if not indexes:
        return {"recorded": 0}
    ledger = await load_ledger(session, project_id=int(project_id))
    budget = dict((ledger.get("sections") or {}).get("budget") or {})
    key = f"read:{int(source_id)}:{indexes[0]}-{indexes[-1]}"
    budget[key] = {
        "source_id": int(source_id),
        "start_chunk_index": indexes[0],
        "end_chunk_index": indexes[-1],
        "chunk_count": len(indexes),
        "owner": str(owner or "")[:100],
        "at": datetime.now().isoformat(),
    }
    read_keys = sorted(key for key in budget if str(key).startswith("read:"))
    for stale in read_keys[:-max(1, int(max_ranges))]:
        budget.pop(stale, None)
    await update_ledger(
        session,
        project_id=int(project_id),
        sections={"budget": budget},
        session_id=str(owner or ""),
    )
    return {"recorded": len(indexes), "range_key": key}


def _status_of(section: str, item: dict[str, Any]) -> str:
    # 并发会话修复：函数体必须换行，否则 uvicorn 导入即 IndentationError（2026-10-28）。
    field = _STATUS_FIELDS.get(section, (None, ()))[0]
    if not field:
        return ""
    value = _text(item.get(field))
    if not value:
        # 没写状态时按"还没做"计：账本未表态 ≠ 已完成
        return _STATUS_DEFAULTS.get(section, "")
    return value


def ledger_counts(sections: Any) -> dict[str, Any]:
    """账本自身的计数（工作稿口径；与数据库权威覆盖数字分开报，别混为一谈）。"""
    data = sections if isinstance(sections, dict) else {}

    def _rows(name: str) -> list[dict[str, Any]]:
        raw = data.get(name)
        return [entry for entry in raw if isinstance(entry, dict)] if isinstance(raw, list) else []

    dimensions = _rows("dimensions")
    dimension_status = Counter(_status_of("dimensions", entry) for entry in dimensions)
    matrix = _rows("matrix")
    matrix_status = Counter(_status_of("matrix", entry) for entry in matrix)
    notes = _rows("chunk_notes")
    note_verdict = Counter(_status_of("chunk_notes", entry) for entry in notes)
    conflicts = _rows("conflicts")
    conflict_state = Counter(_status_of("conflicts", entry) for entry in conflicts)
    budget = data.get("budget") if isinstance(data.get("budget"), dict) else {}
    return {
        "dimensions": {
            "total": len(dimensions),
            "by_status": dict(sorted(dimension_status.items())),
        },
        "matrix_cells": {
            "total": len(matrix),
            "by_status": dict(sorted(matrix_status.items())),
        },
        "chunk_notes": {
            "total": len(notes),
            "by_verdict": dict(sorted(note_verdict.items())),
        },
        "conflicts": {
            "total": len(conflicts),
            "by_state": dict(sorted(conflict_state.items())),
            "resolved": int(conflict_state.get("resolved", 0)),
        },
        "budget": {
            "rounds_used": _safe_int(budget.get("rounds_used")),
            "rounds_limit": _safe_int(budget.get("rounds_limit")),
        },
        "gaps": {"total": len(_rows("gaps"))},
        "corpus": {"total": len(_rows("corpus"))},
    }


def _explained_chunk_verdicts(sections: Any) -> dict[tuple[int, int], str]:
    data = sections if isinstance(sections, dict) else {}
    raw = data.get("chunk_notes")
    verdicts: dict[tuple[int, int], str] = {}
    if not isinstance(raw, list):
        return verdicts
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        source_id = _safe_int(entry.get("source_id"))
        chunk_index = _safe_int(entry.get("chunk_index"))
        if source_id is None or chunk_index is None:
            continue
        verdicts[(source_id, chunk_index)] = _text(entry.get("verdict"))
    return verdicts


def _coverage_totals(documents: list[dict[str, Any]]) -> dict[str, Any]:
    totals: dict[str, int] = {}
    for document in documents:
        coverage = document.get("coverage") if isinstance(document.get("coverage"), dict) else {}
        for key, value in coverage.items():
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value
    totals["document_total"] = len(documents)
    return totals


async def mining_progress(
    session: AsyncSession,
    *,
    project_id: int,
    document_limit: int = DEFAULT_DOCUMENT_LIMIT,
    gap_chunk_limit: int = MAX_GAP_CHUNKS,
    include_corpus: bool = True,
) -> dict[str, Any]:
    """账本 + 数据库权威覆盖 + 两者相减得到的缺口（可直接给页面只读展示）。

    `gap.unexplained_chunk_total` 是真正"还差什么"：既没有被任何知识依据引用、
    也没有在账本里被判为无业务信息的分片数量。`gap.converged` 是**事实**，不是门禁。

    `include_corpus=True` 时额外带上语料结构画像（`authoritative.corpus`）——第 0 遍的
    语料清单必须由平台给（章节树、页数、是否扫描件、段落数），不能让模型估。
    """
    from services.knowledge_document_coverage import list_document_coverage

    ledger = await load_ledger(session, project_id=project_id)
    documents = await list_document_coverage(
        session,
        project_id=int(project_id),
        limit=max(1, int(document_limit or DEFAULT_DOCUMENT_LIMIT)),
        include_uncited_indexes=True,
    )
    explained = _explained_chunk_verdicts(ledger["sections"])
    budget = ledger["sections"].get("budget")
    budget = budget if isinstance(budget, dict) else {}
    raw_claims = budget.get("work_unit_claims")
    work_unit_claims = raw_claims if isinstance(raw_claims, dict) else {}
    read_by_source: dict[int, set[int]] = {}
    for key, value in budget.items():
        if not str(key).startswith("read:") or not isinstance(value, dict):
            continue
        read_source = _safe_int(value.get("source_id"))
        start = _safe_int(value.get("start_chunk_index"))
        end = _safe_int(value.get("end_chunk_index"))
        if read_source is None or start is None or end is None:
            continue
        read_by_source.setdefault(read_source, set()).update(range(start, end + 1))

    unexplained_rows: list[dict[str, Any]] = []
    unexplained_by_source: dict[int, list[int]] = {}
    explained_total = 0
    deferred_total = 0
    mined_without_citation_total = 0
    read_chunk_total = 0
    read_not_explained_total = 0
    read_not_explained_samples: list[dict[str, Any]] = []
    document_rows: list[dict[str, Any]] = []
    for document in documents:
        source_id = _safe_int(document.get("source_id"))
        uncited = [
            index for index in (_safe_int(value) for value in document.get("uncited_chunk_indexes") or [])
            if index is not None
        ]
        unexplained: list[int] = []
        doc_explained = 0
        doc_deferred = 0
        doc_mined_without_citation = 0
        for chunk_index in uncited:
            verdict = explained.get((source_id, chunk_index)) if source_id is not None else None
            if verdict == EXPLAINED_ABSENT_VERDICT:
                doc_explained += 1
            elif verdict == DEFERRED_VERDICT:
                doc_deferred += 1
            else:
                unexplained.append(chunk_index)
                # 账本说这个分片「挖到了知识」，但没有任何依据锚定它：
                # `mined` 既不算"已解释"也不该被当成"已引用"，单独报出来才可诊断
                # （2026-09-20 实测：23 条 mined 全部没有依据锚点，用户只看到"未解释 23"）。
                if verdict == "mined":
                    doc_mined_without_citation += 1
        explained_total += doc_explained
        deferred_total += doc_deferred
        mined_without_citation_total += doc_mined_without_citation
        read_indexes = read_by_source.get(source_id, set()) if source_id is not None else set()
        unexplained_set = set(unexplained)
        read_not_explained = read_indexes & unexplained_set
        read_chunk_total += len(read_indexes)
        read_not_explained_total += len(read_not_explained)
        for chunk_index in sorted(read_not_explained)[: max(1, int(gap_chunk_limit))]:
            if len(read_not_explained_samples) < max(1, int(gap_chunk_limit)):
                read_not_explained_samples.append({
                    "source_id": source_id,
                    "chunk_index": chunk_index,
                })
        if source_id is not None and unexplained:
            unexplained_by_source.setdefault(source_id, []).extend(unexplained)
        for chunk_index in unexplained:
            if len(unexplained_rows) < max(1, int(gap_chunk_limit)):
                unexplained_rows.append(
                    {
                        "source_id": source_id,
                        "source_name": _text(document.get("source_name")),
                        "chunk_index": chunk_index,
                    }
                )
        document_rows.append(
            {
                **{key: value for key, value in document.items() if key != "uncited_chunk_indexes"},
                "explained_absent_chunk_total": doc_explained,
                "deferred_chunk_total": doc_deferred,
                "ledger_mined_without_citation_total": doc_mined_without_citation,
                "unexplained_chunk_total": len(unexplained),
                "read_chunk_total": len(read_indexes),
                "read_not_explained_chunk_total": len(read_not_explained),
                "unexplained_chunk_indexes": unexplained[: max(1, int(gap_chunk_limit))],
            }
        )

    counts = ledger_counts(ledger["sections"])
    totals = _coverage_totals(documents)
    uncited_total = int(totals.get("uncited_chunk_total", 0))
    unexplained_total = uncited_total - explained_total - deferred_total
    non_converged = sorted(
        _text(entry.get("dimension"))
        for entry in (ledger["sections"].get("dimensions") or [])
        if isinstance(entry, dict)
        and _status_of("dimensions", entry) != "converged"
    )
    pending_cells = [
        {
            "source_id": _safe_int(entry.get("source_id")),
            "dimension": _text(entry.get("dimension")),
        }
        for entry in (ledger["sections"].get("matrix") or [])
        if isinstance(entry, dict)
        and _status_of("matrix", entry) == "pending"
    ]
    unresolved = int(counts["conflicts"]["by_state"].get("open", 0))
    # 确定性工作单元：按未解释分片的固定窗口切批，Agent 按 work_units 顺序读/结案，
    # 不再“自由翻文档”。窗口覆盖的是分片坐标，不改变任何业务结论。
    unit_size = 200
    max_units = 10
    source_names = {
        _safe_int(document.get("source_id")): _text(document.get("source_name"))
        for document in documents
    }
    work_units: list[dict[str, Any]] = []
    for source_id, indexes in unexplained_by_source.items():
        if len(work_units) >= max_units:
            break
        ordered = sorted(set(indexes))
        if not ordered:
            continue
        cursor = ordered[0]
        # 用户 2026-11-02（真机 + HEAD 基线复现）：原实现 `count <= 0 → cursor = end + 1; continue`
        # 在"未解释分片 < unit_size"或窗口跨过最后一个分片后会**越过末尾无限空转**
        # （count 恒 0、len(work_units) 不再增长）⇒ manage_mining_ledger(read) 挂死、CPU 打满。
        # 修法：① 循环上界加 `cursor <= ordered[-1]`；② 区间计数改 bisect（O(log n)，避免大来源 O(n²)）。
        last_index = ordered[-1]
        while len(work_units) < max_units and cursor <= last_index:
            end = cursor + unit_size - 1
            count = bisect_right(ordered, end) - bisect_left(ordered, cursor)
            if count <= 0:
                cursor = end + 1
                continue
            unit_key = f"source:{source_id}:chunks:{cursor}-{end}"
            claim = work_unit_claims.get(unit_key)
            work_units.append({
                "unit_key": unit_key,
                "source_id": source_id,
                "source_name": source_names.get(source_id, ""),
                "start_chunk_index": cursor,
                "end_chunk_index": end,
                "chunk_count": count,
                "cursor_hint": cursor,
                # 领取只是 advisory（防并行重复处理），不是完成门禁；
                # 是否真正完成仍看 chunk_notes/引用差集。
                "claim": claim if isinstance(claim, dict) else None,
                "claimed": bool(claim),
            })
            cursor = end + 1
    converged = (
        unexplained_total <= 0
        and not non_converged
        and not pending_cells
        and unresolved == 0
    )
    gap = {
        "uncited_chunk_total": uncited_total,
        "explained_absent_chunk_total": explained_total,
        "deferred_chunk_total": deferred_total,
        "ledger_mined_without_citation_total": mined_without_citation_total,
        "unexplained_chunk_total": max(0, unexplained_total),
        "read_chunk_total": int(read_chunk_total),
        "read_not_explained_chunk_total": int(read_not_explained_total),
        "read_not_explained_chunks": read_not_explained_samples,
        "unexplained_chunks": unexplained_rows,
        "unexplained_chunks_truncated": max(0, unexplained_total) > len(unexplained_rows),
        "work_unit_size": unit_size,
        "work_units": work_units,
        "claimed_work_unit_total": sum(1 for unit in work_units if unit.get("claimed")),
        # 下一批读取游标：Agent 按它用 read_knowledge(chunk_offset=...) 继续读，
        # 不要每次从文档头部重读（330kV 98k 片真机覆盖停在 0.01% 的直接原因之一）。
        "next_unexplained_cursor": (
            {
                "source_id": _safe_int(unexplained_rows[0].get("source_id")),
                "chunk_index": _safe_int(unexplained_rows[0].get("chunk_index")),
            }
            if unexplained_rows
            else None
        ),
        "dimensions_not_converged": non_converged,
        "dimensions_total": counts["dimensions"]["total"],
        "matrix_pending_cells": pending_cells,
        "unresolved_conflicts": unresolved,
        "converged": converged,
    }
    gap["summary"] = _gap_summary(gap)
    authoritative: dict[str, Any] = {"totals": totals, "documents": document_rows}
    if include_corpus:
        from services.document_structure_profile import list_document_structure_profiles

        authoritative["corpus"] = await list_document_structure_profiles(
            session,
            project_id=int(project_id),
            limit=max(1, int(document_limit or DEFAULT_DOCUMENT_LIMIT)),
        )
    return {
        "project_id": int(project_id),
        "ledger": ledger,
        "ledger_counts": counts,
        "authoritative": authoritative,
        "gap": gap,
    }


def _gap_summary(gap: dict[str, Any]) -> str:
    """把缺口说成一句人话（确定性拼装，不调用模型）。"""
    if gap.get("converged"):
        return "未引用的分片都已有结论，维度都已收敛，冲突已裁决。"
    parts: list[str] = []
    if gap.get("unexplained_chunk_total"):
        parts.append(
            f"{gap['unexplained_chunk_total']} 个分片既没有被任何知识引用、也没有在账本里给出结论"
        )
    if gap.get("deferred_chunk_total"):
        parts.append(f"{gap['deferred_chunk_total']} 个分片标为暂缓（已知缺口）")
    if gap.get("dimensions_not_converged"):
        parts.append(f"{len(gap['dimensions_not_converged'])} 个维度未收敛")
    if gap.get("matrix_pending_cells"):
        parts.append(f"{len(gap['matrix_pending_cells'])} 个文档×维度格子还没做")
    if gap.get("unresolved_conflicts"):
        parts.append(f"{gap['unresolved_conflicts']} 条冲突未裁决")
    return "；".join(parts) + "。" if parts else "账本还没有维度与结论，先建档。"


