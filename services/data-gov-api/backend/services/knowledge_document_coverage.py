"""文档抽取覆盖：分片 → 知识 → 本体的确定性事实（不调用任何模型）。

**为什么要有这个模块**：把"漏没漏"从主观感觉变成可收敛的数字。此前只能回答"读完了没有"
（`evidence_coverage.truncated`），回答不了「这个分片产出了哪些知识」「哪些分片从未被任何
知识引用」——而后者才是遗漏的怀疑清单。数字必须由项目数据库权威计算，不能来自模型自述。

三层链接的口径：

```text
文档（KnowledgeSource / document_source 数据源）
  └─ 分片（DocumentChunk）        ← 匹配口径复用知识索引器的 _document_chunk_matches_source
       └─ 知识（KnowledgeEvidence → KnowledgeObject/Term/Rule/Relation/Flow）
            └─ 本体（OntologyKnowledgeReference：object / attribute / relation）
```

第二层（分片 → 知识）是 2026-09-19 才补齐的：新写入的依据把分片定位落在
`source_chunk_index` / `source_chunk_key` 两个真实列上（`link_source="explicit"`）。
历史档案这两列为空，读取时按可靠性逐级降级、**每一级都如实标注来源**：

1. 已存 locator / 引用字符串解析（`parsed_locator`）；
2. 依据原文逐字命中**唯一**分片（`snippet_match`，用平台既有的 quote 逐字校验口径反查；
   命中 0 个或多个都不定位）；
3. 都拿不到就是没有分片定位，计入 `knowledge_without_chunk_link` / `evidence_without_chunk_link`，
   如实展示而不是静默丢弃，也绝不挑一个"最像的"分片冒充定位。

**不回填数据库**：历史 locator 没有被规范化过，猜测回填会把推测固化成事实；这些派生定位
只服务展示与覆盖统计，等到同一条依据被重新保存时会自动补上规范化列。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Optional, Sequence

from sqlalchemy import Integer, String, case, cast, func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DocumentChunk
from app.models.knowledge_v2 import (
    KnowledgeEvidence,
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeSource,
    KnowledgeTerm,
    OntologyKnowledgeReference,
)
from services.knowledge_chunk_link import (
    canonical_chunk_key,
    match_chunks_by_snippets,
    resolve_stored_chunk_link,
)
from services.knowledge_semantic_indexer import KnowledgeSemanticIndexService

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_PAGE_SIZE = 50
MAX_CHUNK_PAGE_SIZE = 200
# Return chunk content in full; chunking already enforces length limits, so do not truncate definitions or rules to a fixed character count.
# content_preview is only a list summary; use content to read the original text.
MAX_CHUNK_CONTENT_PREVIEW_CHARS = 600
ONTOLOGY_TARGET_TYPES = ("object", "attribute", "relation")

_KNOWLEDGE_TYPE_LABELS = {
    "object": "业务对象",
    "term": "术语",
    "rule": "规则",
    "relation": "关系",
    "flow": "流程",
    "question": "业务问题",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _knowledge_identity(knowledge_type: Any, knowledge_id: Any) -> Optional[tuple[str, int]]:
    normalized_type = _text(knowledge_type).lower()
    normalized_id = _as_int(knowledge_id)
    if not normalized_type or normalized_id is None:
        return None
    return normalized_type, normalized_id


async def _load_knowledge_labels(
    db: AsyncSession,
    *,
    project_id: int,
    identities: Iterable[tuple[str, int]],
) -> dict[tuple[str, int], dict[str, Any]]:
    """批量解析知识素材的展示名（不改变任何状态，只读）。"""
    grouped: dict[str, set[int]] = {}
    for knowledge_type, knowledge_id in identities:
        grouped.setdefault(knowledge_type, set()).add(knowledge_id)
    labels: dict[tuple[str, int], dict[str, Any]] = {}

    def _collect(row_type: str, rows: Sequence[Any], *, name_key: str) -> None:
        for row in rows:
            labels[(row_type, int(getattr(row, "id")))] = {
                "name": _text(getattr(row, name_key, "")),
                "description": _text(
                    getattr(row, "definition", None)
                    or getattr(row, "description", None)
                ),
                "confidence": float(getattr(row, "confidence", 0.0) or 0.0),
            }

    if grouped.get("object"):
        rows = (
            await db.execute(
                select(KnowledgeObject).where(
                    KnowledgeObject.project_id == int(project_id),
                    KnowledgeObject.id.in_(sorted(grouped["object"])),
                )
            )
        ).scalars().all()
        _collect("object", rows, name_key="display_name")

    if grouped.get("term"):
        rows = (
            await db.execute(
                select(KnowledgeTerm).where(
                    KnowledgeTerm.project_id == int(project_id),
                    KnowledgeTerm.id.in_(sorted(grouped["term"])),
                )
            )
        ).scalars().all()
        _collect("term", rows, name_key="term")

    if grouped.get("rule"):
        rows = (
            await db.execute(
                select(KnowledgeRule).where(
                    KnowledgeRule.project_id == int(project_id),
                    KnowledgeRule.id.in_(sorted(grouped["rule"])),
                )
            )
        ).scalars().all()
        _collect("rule", rows, name_key="name")

    if grouped.get("flow"):
        rows = (
            await db.execute(
                select(KnowledgeFlow).where(
                    KnowledgeFlow.project_id == int(project_id),
                    KnowledgeFlow.id.in_(sorted(grouped["flow"])),
                )
            )
        ).scalars().all()
        _collect("flow", rows, name_key="name")

    if grouped.get("relation"):
        rows = (
            await db.execute(
                select(KnowledgeRelation).where(
                    KnowledgeRelation.project_id == int(project_id),
                    KnowledgeRelation.id.in_(sorted(grouped["relation"])),
                )
            )
        ).scalars().all()
        object_ids = {
            int(value)
            for row in rows
            for value in (row.subject_object_id, row.object_object_id)
            if value is not None
        }
        object_names: dict[int, str] = {}
        if object_ids:
            object_rows = (
                await db.execute(
                    select(KnowledgeObject).where(
                        KnowledgeObject.project_id == int(project_id),
                        KnowledgeObject.id.in_(sorted(object_ids)),
                    )
                )
            ).scalars().all()
            object_names = {
                int(row.id): _text(row.display_name or row.canonical_name)
                for row in object_rows
            }
        for row in rows:
            identity = ("relation", int(row.id))
            subject = object_names.get(_as_int(row.subject_object_id) or 0, "")
            target = object_names.get(_as_int(row.object_object_id) or 0, "")
            labels[identity] = {
                "name": _text(row.predicate) or f"关系 {row.id}",
                "description": _text(row.description),
                "confidence": float(row.confidence or 0.0),
                "endpoints": [value for value in (subject, target) if value],
            }

    return labels


async def _load_ontology_targets(
    db: AsyncSession,
    *,
    project_id: int,
    identities: Iterable[tuple[str, int]],
) -> dict[tuple[str, int], list[dict[str, Any]]]:
    """按知识素材取「本体引用」（知识 → 本体 的间接关联事实源）。"""
    grouped: dict[str, set[int]] = {}
    for knowledge_type, knowledge_id in identities:
        grouped.setdefault(knowledge_type, set()).add(knowledge_id)
    if not grouped:
        return {}
    targets: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for knowledge_type, knowledge_ids in grouped.items():
        rows = (
            await db.execute(
                select(OntologyKnowledgeReference).where(
                    OntologyKnowledgeReference.project_id == int(project_id),
                    OntologyKnowledgeReference.knowledge_type == knowledge_type,
                    OntologyKnowledgeReference.knowledge_id.in_(sorted(knowledge_ids)),
                )
            )
        ).scalars().all()
        for row in rows:
            identity = (knowledge_type, _as_int(row.knowledge_id))
            if identity[1] is None:
                continue
            targets.setdefault(identity, []).append(
                {
                    "ontology_id": _as_int(row.ontology_id),
                    "target_type": _text(row.target_type),
                    "target_key": _text(row.target_key),
                    "reference_role": _text(row.reference_role),
                    "confidence": float(row.confidence or 0.0),
                }
            )
    return targets


async def _load_source(db: AsyncSession, *, project_id: int, source_id: int) -> Optional[KnowledgeSource]:
    return (
        await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.id == int(source_id),
            )
        )
    ).scalar_one_or_none()


async def _load_chunks(
    db: AsyncSession,
    *,
    project_id: int,
    source: KnowledgeSource,
) -> list[DocumentChunk]:
    indexer = KnowledgeSemanticIndexService()
    rows = await indexer.fetch_document_chunks_for_source(
        db,
        project_id=int(project_id),
        source=source,
    )
    return sorted(rows, key=lambda row: int(getattr(row, "chunk_index", 0) or 0))


def _positions_from_rows(
    chunks: Sequence[Any],
    evidence_rows: Sequence[Any],
    *,
    chunk_contents: Optional[Mapping[int, str]] = None,
) -> tuple[list[dict[str, Any]], set[tuple[str, int]]]:
    """由**已加载**的分片与依据行计算位置表（纯函数；批量取数时复用同一口径）。

    ``chunk_contents``：可按需传入「分片正文」映射（收尾统计默认不读正文；只有依据缺 locator
    需要原文反查时才按需加载）。
    """
    if chunk_contents is None:
        chunk_contents = {
            int(getattr(chunk, "chunk_index", 0) or 0): _text(getattr(chunk, "content", None))
            for chunk in chunks
        }
    positions: list[dict[str, Any]] = []
    identities: set[tuple[str, int]] = set()
    # 原文反查统一在最后批量做：每条依据各建一次归一化索引，在 9.8 万片资料上是
    # 「依据数 × 资料总字符」的爆炸（29 条实测 187s），批量建一次索引后每条只付一次 find。
    pending: list[tuple[int, Optional[int], str]] = []
    for evidence in evidence_rows:
        identity = _knowledge_identity(
            getattr(evidence, "knowledge_type", None),
            getattr(evidence, "knowledge_id", None),
        )
        if identity is None:
            continue
        position = _evidence_chunk_position(evidence)
        positions.append(
            {
                "identity": identity,
                "chunk_index": position["chunk_index"],
                "chunk_key": position["chunk_key"],
                "link_source": position["link_source"],
                "snippet": _text(getattr(evidence, "snippet", None)),
                "evidence_type": _text(getattr(evidence, "evidence_type", None)),
                "confidence": float(getattr(evidence, "confidence", 0.0) or 0.0),
            }
        )
        identities.add(identity)
        if position["link_source"] == "none" and chunk_contents:
            snippet = _text(getattr(evidence, "snippet", None))
            if snippet:
                pending.append(
                    (len(positions) - 1, _as_int(getattr(evidence, "source_id", None)), snippet)
                )
    if pending:
        matched = match_chunks_by_snippets(
            [item[2] for item in pending], chunk_contents
        )
        for (position_index, source_id, _), chunk_index in zip(pending, matched):
            if chunk_index is None:
                continue
            positions[position_index]["chunk_index"] = chunk_index
            positions[position_index]["chunk_key"] = canonical_chunk_key(source_id, chunk_index)
            positions[position_index]["link_source"] = "snippet_match"
    return positions, identities


async def _load_positions(
    db: AsyncSession,
    *,
    project_id: int,
    source: KnowledgeSource,
) -> tuple[list[DocumentChunk], list[dict[str, Any]], set[tuple[str, int]]]:
    """分片 + 「依据落在哪个分片」的位置表（覆盖统计与明细展示共用同一份事实）。"""
    chunks = await _load_chunks(db, project_id=project_id, source=source)
    evidence_rows = (
        await db.execute(
            select(KnowledgeEvidence).where(
                KnowledgeEvidence.project_id == int(project_id),
                KnowledgeEvidence.source_id == int(source.id),
            )
        )
    ).scalars().all()
    positions, identities = _positions_from_rows(chunks, evidence_rows)
    return chunks, positions, identities


async def _count_cited_chunks(
    db: AsyncSession,
    *,
    project_id: int,
    cited_pairs: Iterable[tuple[int, int]],
    batch_size: int = 500,
) -> dict[int, int]:
    """按「(source_id, chunk_index) 是否真的存在」统计被引用分片数（SQL）。

    2026-10-28 修：覆盖总览默认路径不加载 `chunk_indexes`，此前用空列表做 Python 计数，
    导致 `cited_chunk_total` 恒为 0、文档列表把有引用的文档也报成"未引用全部分片"。
    这里把"引用落位"下推成 SQL 行值比较，和默认/下钻两条路径共用同一份事实。
    """
    pairs = sorted({(int(source_id), int(index)) for source_id, index in cited_pairs})
    if not pairs:
        return {}
    sid_expr = _chunk_source_id_expr()
    counts: dict[int, int] = {}
    for start in range(0, len(pairs), max(1, int(batch_size))):
        batch = pairs[start:start + max(1, int(batch_size))]
        stmt = (
            select(sid_expr.label("source_id"), func.count().label("cited_total"))
            .where(
                DocumentChunk.project_id == int(project_id),
                tuple_(sid_expr, DocumentChunk.chunk_index).in_(batch),
            )
            .group_by(sid_expr)
        )
        for row in (await db.execute(stmt)).all():
            source_id = _as_int(getattr(row, "source_id", None))
            if source_id is None:
                continue
            counts[source_id] = counts.get(source_id, 0) + int(getattr(row, "cited_total", 0) or 0)
    return counts


def _coverage_counts(
    *,
    chunks: Sequence[DocumentChunk] = (),
    positions: Sequence[dict[str, Any]],
    identities: set[tuple[str, int]],
    ontology_linked: int = 0,
    chunk_total: Optional[int] = None,
    cited_chunk_total: Optional[int] = None,
) -> dict[str, Any]:
    """覆盖数字。``chunk_total``/``cited_chunk_total`` 由调用方用 SQL 聚合直接给出时，
    不再逐行遍历分片（76MB 文档 9.8 万片走内存是收尾慢的根因）。"""
    cited_indexes = {
        int(position["chunk_index"])
        for position in positions
        if position["chunk_index"] is not None
    }
    if chunk_total is None:
        chunk_total = len(chunks)
        cited_chunk_total = sum(
            1
            for chunk in chunks
            if int(getattr(chunk, "chunk_index", 0) or 0) in cited_indexes
        )
    else:
        cited_chunk_total = int(cited_chunk_total or 0)
    # 「未落位知识」= 一条分片都定位不到的知识；只要有一条依据落到了分片，这条知识就是已落位。
    placed = {
        position["identity"]
        for position in positions
        if position["chunk_index"] is not None
    }
    unplaced = identities - placed
    unplaced_positions = sum(1 for position in positions if position["chunk_index"] is None)
    stored_positions = sum(
        1
        for position in positions
        if position["link_source"] == "parsed_locator"
    )
    snippet_positions = sum(
        1
        for position in positions
        if position["link_source"] == "snippet_match"
    )
    return {
        "chunk_total": chunk_total,
        "cited_chunk_total": cited_chunk_total,
        "uncited_chunk_total": chunk_total - cited_chunk_total,
        "cited_chunk_ratio": round(cited_chunk_total / chunk_total, 4) if chunk_total else 0.0,
        "knowledge_total": len(identities),
        "knowledge_linked_total": len(placed),
        "knowledge_without_chunk_link": len(unplaced),
        # 依据条与知识条是两个口径：一条知识可以有多条依据，其中一条定位不到分片
        # 不代表这条知识没落位。两个数字都报出来，避免用错口径下结论。
        "evidence_total": len(positions),
        "evidence_without_chunk_link": unplaced_positions,
        # 定位来源分层：权威写入 / 已存 locator 解析 / 依据原文逐字命中派生。
        "evidence_from_parsed_locator": stored_positions,
        "evidence_from_snippet_match": snippet_positions,
        "ontology_linked_knowledge_total": ontology_linked,
    }


#: 收尾前要求回原文抽检的候选条数（不足则全查）。数字只用于提示，不构成门禁。
CLOSURE_AUDIT_SAMPLE_SIZE = 6


def _closure_doc_counts(document: Mapping[str, Any]) -> dict[str, int]:
    """把两种覆盖行的形状归一成同一组计数。

    两种来源都喂给同一个收尾提示：
    - `list_document_coverage` 的行：计数在 `coverage` 子对象里；
    - 完成工具回显的语料行（`_knowledge_corpus_and_existing_context`）：计数在顶层。
    写成"顶层优先、子对象兜底"，避免两个调用点各写一份折算逻辑而漂移。
    """
    coverage = document.get("coverage")
    coverage = coverage if isinstance(coverage, Mapping) else {}

    def _pick(key: str) -> int:
        for container in (document, coverage):
            value = container.get(key)
            if value is None:
                continue
            try:
                return int(value)
            except (TypeError, ValueError):
                return 0
        return 0

    return {
        "chunk_total": _pick("chunk_total"),
        "uncited_chunk_total": _pick("uncited_chunk_total"),
        "knowledge_total": _pick("knowledge_total"),
        "knowledge_without_chunk_link": _pick("knowledge_without_chunk_link"),
    }


def build_closure_hint(
    documents: Sequence[Mapping[str, Any]],
    *,
    coverage_gap: Optional[Mapping[str, Any]] = None,
    ledger_exists: Optional[bool] = None,
    scope: str = "project",
    audit_sample_size: int = CLOSURE_AUDIT_SAMPLE_SIZE,
) -> dict[str, Any]:
    """把覆盖事实折算成「这一轮能不能说收尾」的确定性提示（不调模型、不改状态）。

    **这不是门禁**：2026-09-16 已退役事后完成门禁，这里只把事实与差集摆在工具结果里，
    判定权和解释权仍在 Agent。`ready_for_finalize` 的含义严格限定为
    "没有待解释的差集"，**不表示内容一定够**——未引用分片可能是目录/致谢/免责声明。

    口径说明：
    - `uncited_chunk_total`：没有被任何依据引用的分片数（怀疑清单，不是结论）；
    - `unexplained_chunk_total`：账本里也没给结论的那部分（`coverage_gap` 给出时才可能有）；
    - `knowledge_without_chunk_link`：依据里缺分片定位的知识条数（数据质量事实，不是"没抽取"）。
    """
    normalized = [
        {"document": document, "counts": _closure_doc_counts(document)}
        for document in documents or []
    ]
    uncited_total = sum(item["counts"]["uncited_chunk_total"] for item in normalized)
    without_link_total = sum(
        item["counts"]["knowledge_without_chunk_link"] for item in normalized
    )
    chunk_total = sum(item["counts"]["chunk_total"] for item in normalized)
    documents_with_uncited = sum(
        1 for item in normalized if item["counts"]["uncited_chunk_total"] > 0
    )

    gap = coverage_gap if isinstance(coverage_gap, Mapping) else {}
    unexplained = int(gap.get("unexplained_chunk_total") or 0)
    deferred = int(gap.get("deferred_chunk_total") or 0)
    explained = int(gap.get("explained_absent_chunk_total") or 0)

    open_items: list[str] = []
    for item in normalized:
        document = item["document"]
        counts = item["counts"]
        if counts["uncited_chunk_total"] <= 0:
            continue
        source_id = document.get("source_id")
        name = str(document.get("source_name") or f"资料 {source_id}").strip()
        # 总览行给的是索引清单，下钻行给的是 `uncited_chunks` 明细，两种都认。
        sample = list(document.get("uncited_chunk_indexes") or [])
        if not sample:
            sample = [
                item.get("chunk_index")
                for item in document.get("uncited_chunks") or []
                if isinstance(item, Mapping)
            ]
        sample = [index for index in sample if index is not None][:5]
        suffix = f"（例：分片 {', '.join('#' + str(index) for index in sample)}）" if sample else ""
        open_items.append(
            f"{name}（source_id={source_id}）：{counts['uncited_chunk_total']}/"
            f"{counts['chunk_total']} 个分片还没有被任何维度引用{suffix}"
        )
        if len(open_items) >= 5:
            break
    if without_link_total:
        open_items.append(
            f"{without_link_total} 条知识的依据没有分片定位（补真实 chunk_index，"
            "或把 snippet 换成该分片原文逐字片段后重发）"
        )
    if unexplained:
        open_items.append(
            f"账本口径下还有 {unexplained} 个分片既没被引用、也没在账本里给结论"
        )

    blocking_total = uncited_total + without_link_total + unexplained
    ready = blocking_total == 0 and bool(normalized)

    required_before_finalize = [
        "对上面每一条差集给出结论：信息不足 / 非明细 / 待用户确认 / "
        "无业务信息（写明理由）；「没读到」「下次再说」不算结论。",
        f"从本轮已保存候选里抽检 {audit_sample_size} 条（不足则全查）回原文核对："
        "分片定位能否命中、snippet 是否原文逐字、属性是否真的属于该对象、单位与口径是否一致。",
        "把本遍结论写回项目侧深挖账本（含「这一遍什么都没挖到」），"
        "未收敛或超预算就如实说明还差什么。",
    ]
    missing_ledger = ledger_exists is False
    if missing_ledger:
        required_before_finalize.append(
            "本项目还没有深挖账本：先建账本骨架（维度 + 收敛判据 + 预算），"
            "否则「漏了什么」没有可观测的载体。"
        )

    return {
        "scope": scope,
        "ready_for_finalize": ready,
        "open_item_total": len(open_items),
        "open_items": open_items,
        "chunk_total": chunk_total,
        "uncited_chunk_total": uncited_total,
        "documents_with_uncited": documents_with_uncited,
        "document_total": len(normalized),
        "knowledge_without_chunk_link": without_link_total,
        "explained_absent_chunk_total": explained,
        "deferred_chunk_total": deferred,
        "unexplained_chunk_total": unexplained,
        "ledger_exists": ledger_exists,
        "audit_sample_size": audit_sample_size,
        "required_before_finalize": required_before_finalize,
        "note": (
            "这是只暴露不设门禁的收尾提示：未引用分片可能是目录/致谢/免责声明，"
            "判定权在你；`ready_for_finalize=false` 只表示还有差集没解释，不表示本轮产出不合格。"
        ),
    }


def _parent_identity(source_id: int, chunk: DocumentChunk) -> tuple[str, str]:
    """一个分片归属的父块（章节）键与标题，单一事实源。

    新分片读 `source_ref` 里写入的 `parent_key/parent_title`；老分片没有这些键，
    按 `chapter_no` 兜底，再没有就归到整篇文档。逐分片明细与父块汇总必须用同一个键，
    否则「明细里属于第 3 章」和「第 3 章汇总少了一块」会互相矛盾。
    """
    ref = getattr(chunk, "source_ref", None)
    ref = ref if isinstance(ref, dict) else {}
    chapter_no = _as_int(getattr(chunk, "chapter_no", None))
    parent_key = _text(ref.get("parent_key")) or (
        f"knowledge-source-{int(source_id)}:chapter:{chapter_no}"
        if chapter_no is not None
        else f"knowledge-source-{int(source_id)}:document"
    )
    parent_title = _text(ref.get("parent_title")) or _text(getattr(chunk, "chapter_title", None))
    return parent_key, parent_title


def parent_coverage_rows(
    *,
    source_id: int,
    chunks: Sequence[DocumentChunk],
    positions: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按父块（章节）汇总覆盖：小块是检索/抽取单元，父块是账本与差集的记账单元。

    父块键口径见 `_parent_identity`，与逐分片明细完全一致。
    """
    cited = {
        int(position["chunk_index"])
        for position in positions
        if position["chunk_index"] is not None
    }
    rows: dict[str, dict[str, Any]] = {}
    for chunk in chunks:
        index = int(getattr(chunk, "chunk_index", 0) or 0)
        ref = getattr(chunk, "source_ref", None)
        ref = ref if isinstance(ref, dict) else {}
        parent_key, parent_title = _parent_identity(source_id, chunk)
        bucket = rows.setdefault(
            parent_key,
            {
                "parent_key": parent_key,
                "parent_title": parent_title,
                "chunk_total": 0,
                "cited_chunk_total": 0,
                "uncited_chunk_indexes": [],
                "page_start": None,
                "page_end": None,
            },
        )
        bucket["chunk_total"] += 1
        if index in cited:
            bucket["cited_chunk_total"] += 1
        else:
            bucket["uncited_chunk_indexes"].append(index)
        for field, pick in (("page_start", min), ("page_end", max)):
            value = _as_int(ref.get(field))
            if value is None:
                continue
            current = bucket[field]
            bucket[field] = value if current is None else pick(current, value)
    return list(rows.values())


def uncited_chunk_indexes(
    *,
    chunks: Sequence[DocumentChunk],
    positions: Sequence[dict[str, Any]],
) -> list[int]:
    """一条知识依据都没引用到的分片序号（升序）。

    与 `_coverage_counts` 里的 `uncited_chunk_total` 同源：都按"分片的 chunk_index 是否
    出现在任何一条已落位依据里"判定。深挖账本要拿这份清单与账本里已解释的分片相减。
    """
    cited = {
        int(position["chunk_index"])
        for position in positions
        if position["chunk_index"] is not None
    }
    return sorted(
        int(getattr(chunk, "chunk_index", 0) or 0)
        for chunk in chunks
        if int(getattr(chunk, "chunk_index", 0) or 0) not in cited
    )


def _evidence_chunk_position(evidence: KnowledgeEvidence) -> dict[str, Any]:
    """一条依据落在哪个分片，按可靠性从高到低：

    1. 规范化列（`explicit`，本次写入的权威定位）；
    2. 已存 locator / 引用字符串（`parsed_locator`，历史档案按已存信息解析）；
    3. 前两级都拿不到 → `none`，再由 `_positions_from_rows` 批量做原文逐字反查
       （`snippet_match`；批量建一次索引，避免每条依据各建一次）。

    都拿不到就返回 `none`，由覆盖统计如实计入"没有分片定位"，绝不挑一个最像的分片。
    """
    chunk_index = _as_int(getattr(evidence, "source_chunk_index", None))
    chunk_key = _text(getattr(evidence, "source_chunk_key", None))
    if chunk_index is not None or chunk_key:
        return {
            "chunk_index": chunk_index,
            "chunk_key": chunk_key or canonical_chunk_key(getattr(evidence, "source_id", None), chunk_index),
            "link_source": "explicit",
        }
    locator = getattr(evidence, "locator_json", None)
    payload = getattr(evidence, "structured_payload_json", None)
    resolved = resolve_stored_chunk_link(
        locator=locator if isinstance(locator, dict) else None,
        payload=payload if isinstance(payload, dict) else None,
        source_id=_as_int(getattr(evidence, "source_id", None)),
    )
    if resolved["link_source"] != "none":
        return resolved

    return resolved


async def build_document_chunk_coverage(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: int,
    chunk_offset: int = 0,
    chunk_limit: int = DEFAULT_CHUNK_PAGE_SIZE,
) -> dict[str, Any]:
    """单份资料的分片级抽取覆盖：逐分片产出 + 未引用分片清单 + 覆盖率数字。"""
    source = await _load_source(db, project_id=project_id, source_id=source_id)
    if source is None:
        return {"found": False, "project_id": int(project_id), "source_id": int(source_id)}

    chunks, positions, identities = await _load_positions(
        db, project_id=project_id, source=source
    )

    labels = await _load_knowledge_labels(db, project_id=project_id, identities=identities)
    ontology_targets = await _load_ontology_targets(db, project_id=project_id, identities=identities)

    by_chunk: dict[int, dict[tuple[str, int], dict[str, Any]]] = {}
    unplaced: dict[tuple[str, int], dict[str, Any]] = {}
    for position in positions:
        identity = position["identity"]
        entry = {
            "knowledge_type": identity[0],
            "knowledge_type_label": _KNOWLEDGE_TYPE_LABELS.get(identity[0], identity[0]),
            "knowledge_id": identity[1],
            "name": labels.get(identity, {}).get("name") or f"{identity[0]}#{identity[1]}",
            "description": labels.get(identity, {}).get("description", ""),
            "confidence": position["confidence"] or labels.get(identity, {}).get("confidence", 0.0),
            "endpoints": labels.get(identity, {}).get("endpoints", []),
            "snippet": position["snippet"],
            "evidence_type": position["evidence_type"],
            "link_source": position["link_source"],
            "ontology_targets": ontology_targets.get(identity, []),
        }
        chunk_index = position["chunk_index"]
        if chunk_index is None:
            unplaced.setdefault(identity, entry)
            continue
        bucket = by_chunk.setdefault(int(chunk_index), {})
        existing = bucket.get(identity)
        if existing is None or len(entry["snippet"]) > len(existing["snippet"]):
            bucket[identity] = entry

    offset = max(0, int(chunk_offset or 0))
    limit = max(1, min(int(chunk_limit or DEFAULT_CHUNK_PAGE_SIZE), MAX_CHUNK_PAGE_SIZE))
    page = chunks[offset:offset + limit]

    chunk_items: list[dict[str, Any]] = []
    for chunk in page:
        index = int(getattr(chunk, "chunk_index", 0) or 0)
        knowledge_items = sorted(
            by_chunk.get(index, {}).values(),
            key=lambda item: (item["knowledge_type"], -float(item["confidence"] or 0.0), item["name"]),
        )
        ontology_flat: list[dict[str, Any]] = []
        seen_targets: set[tuple[str, str, Optional[int]]] = set()
        for item in knowledge_items:
            for target in item["ontology_targets"]:
                key = (target["target_type"], target["target_key"], target["ontology_id"])
                if key in seen_targets:
                    continue
                seen_targets.add(key)
                ontology_flat.append(target)
        content = _text(getattr(chunk, "content", None))
        source_ref = getattr(chunk, "source_ref", None)
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        # 父子块（L1/L2）：父块=章节；老分片没有 parent_key（只对新增/重新解析的文档有）→ 按文档兜底
        parent_key, parent_title = _parent_identity(source_id, chunk)
        chunk_items.append(
            {
                "chunk_index": index,
                "chunk_key": _text(getattr(chunk, "chunk_key", None)) or canonical_chunk_key(source_id, index),
                "chapter_no": _as_int(getattr(chunk, "chapter_no", None)),
                "chapter_title": _text(getattr(chunk, "chapter_title", None)),
                "parent_key": parent_key,
                "parent_title": parent_title,
                "parent_start_line": _as_int(source_ref.get("parent_start_line")),
                "parent_end_line": _as_int(source_ref.get("parent_end_line")),
                "char_count": _as_int(getattr(chunk, "char_count", None)) or len(content),
                "token_count": _as_int(getattr(chunk, "token_count", None)),
                # 原文锚点：回读与人工核对用；老分片没有这些键（只对新增/重新解析的文档有）→ None
                "start_line": _as_int(source_ref.get("start_line")),
                "end_line": _as_int(source_ref.get("end_line")),
                "page_start": _as_int(source_ref.get("page_start")),
                "page_end": _as_int(source_ref.get("page_end")),
                "summary": _text(getattr(chunk, "summary", None)) or content[:160],
                # Original text: return it in full so dictionary definitions and rule text are not cut into short fragments.
                # content_preview is only a list summary and cannot replace content.
                "content": content,
                "content_truncated": False,
                "content_preview": content[:MAX_CHUNK_CONTENT_PREVIEW_CHARS],
                "cited": bool(knowledge_items),
                "knowledge": knowledge_items,
                "ontology_targets": ontology_flat,
            }
        )

    chunk_total = len(chunks)
    uncited_all = [
        {
            "chunk_index": int(getattr(chunk, "chunk_index", 0) or 0),
            "chapter_title": _text(getattr(chunk, "chapter_title", None)),
            "char_count": _as_int(getattr(chunk, "char_count", None))
            or len(_text(getattr(chunk, "content", None))),
            "summary": _text(getattr(chunk, "summary", None))
            or _text(getattr(chunk, "content", None))[:160],
        }
        for chunk in chunks
        if not by_chunk.get(int(getattr(chunk, "chunk_index", 0) or 0))
    ]
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    coverage = _coverage_counts(
        chunks=chunks,
        positions=positions,
        identities=identities,
        ontology_linked=sum(1 for identity in identities if ontology_targets.get(identity)),
    )

    # 父子块（L1/L2）：按父块（章节）汇总覆盖，供"按章节收敛"使用——小块是检索/抽取单元，
    # 父块才是账本与差集的记账单元（否则上百章的资料会变成上千行矩阵，无法收敛）。
    # 父块汇总是**整份资料**的口径，不受 `chunk_offset/chunk_limit` 分页影响：翻页看到的是
    # 分片清单的一页，而"这章挖到几成"必须是全量结论，否则翻到第 2 页会误判成章数只有一页那么多。
    parents = parent_coverage_rows(
        source_id=source_id,
        chunks=chunks,
        positions=positions,
    )

    return {
        "found": True,
        "project_id": int(project_id),
        "source_id": int(source_id),
        "source_name": _text(source.source_name),
        "source_kind": _text(source.source_kind),
        "datasource_id": _as_int(source.datasource_id),
        "file_id": _text(metadata.get("file_id")),
        "chunk_total": chunk_total,
        "chunk_returned": len(chunk_items),
        "chunk_offset": offset,
        "chunk_limit": limit,
        "truncated": offset + len(chunk_items) < chunk_total,
        "next_offset": (offset + len(chunk_items)) if offset + len(chunk_items) < chunk_total else None,
        "coverage": coverage,
        "chunks": chunk_items,
        "parents": parents,
        "parent_total": len(parents),
        "uncited_chunks": uncited_all[:200],
        "unplaced_knowledge": sorted(
            unplaced.values(),
            key=lambda item: (item["knowledge_type"], item["name"]),
        ),
    }


def _chunk_source_id_expr():
    """分片归属的知识来源 id（SQL 表达式），与 `_document_chunk_matches_source` 同口径：
    优先 `document_id=knowledge-source-<id>`，其次 `source_ref.knowledge_source_id`。"""
    document_id = DocumentChunk.document_id
    doc_sid = case(
        (
            document_id.op("~")(r"^knowledge-source-[0-9]+$"),
            cast(func.substring(document_id, 18), Integer),
        ),
        else_=None,
    )
    ref_sid_text = DocumentChunk.source_ref.op("->>")("knowledge_source_id")
    ref_sid = case(
        (ref_sid_text.op("~")(r"^[0-9]+$"), cast(ref_sid_text, Integer)),
        else_=None,
    )
    return func.coalesce(doc_sid, ref_sid)


def _chunk_parent_key_expr(sid_expr):
    """父块键（SQL 表达式），与 `_parent_identity` 逐字同口径。"""
    ref_parent_key = DocumentChunk.source_ref.op("->>")("parent_key")
    doc_prefix = literal("knowledge-source-") + cast(sid_expr, String)
    return case(
        (
            func.length(func.coalesce(ref_parent_key, literal(""))) > 0,
            ref_parent_key,
        ),
        (
            DocumentChunk.chapter_no.is_not(None),
            doc_prefix
            + literal(":chapter:")
            + cast(DocumentChunk.chapter_no, String),
        ),
        else_=doc_prefix + literal(":document"),
    )


def _chunk_parent_title_expr():
    """父块标题（SQL 表达式）：`source_ref.parent_title` 优先，其次 `chapter_title`。"""
    ref_title = DocumentChunk.source_ref.op("->>")("parent_title")
    return func.coalesce(
        func.nullif(ref_title, literal("")),
        DocumentChunk.chapter_title,
        literal(""),
    )


def _chunk_int_ref_expr(key: str):
    """`source_ref[key]` 的整数解析（非整数/缺失 → NULL，与 `_as_int` 同口径）。"""
    text = DocumentChunk.source_ref.op("->>")(key)
    return case(
        (text.op("~")(r"^-?[0-9]+$"), cast(text, Integer)),
        else_=None,
    )


async def _load_source_chunk_contents(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: int,
) -> dict[int, str]:
    """按需读取单篇资料的分片正文（只给"缺 locator 的历史依据"做原文反查用）。"""
    sid_expr = _chunk_source_id_expr()
    rows = (
        await db.execute(
            select(DocumentChunk.chunk_index, DocumentChunk.content).where(
                DocumentChunk.project_id == int(project_id),
                sid_expr == int(source_id),
            )
        )
    ).all()
    return {int(row.chunk_index or 0): _text(row.content) for row in rows}


async def list_document_coverage(
    db: AsyncSession,
    *,
    project_id: int,
    source_ids: Optional[Iterable[int]] = None,
    limit: int = 100,
    offset: int = 0,
    include_uncited_indexes: bool = False,
    include_parents: bool = False,
) -> list[dict[str, Any]]:
    """文档级覆盖总览（知识素材「文档资料」TAB 的列表徽标用）。

    只算数字，不解析知识展示名与本体引用——总览页要的是"这份文档挖到什么程度"，
    明细留给单份文档的下钻接口。

    `include_uncited_indexes=True` 时额外返回 `uncited_chunk_indexes`：深挖账本要拿它
    与账本里已解释的分片相减，才能算出"真正还差哪些分片"。默认关闭，避免总览接口
    无谓地把清单也带出去。

    `include_parents=True` 时额外返回父块（章节）级汇总 `parents`/`parent_total`：
    与 `build_document_chunk_coverage` 的父块口径完全一致，只是不再为每个父块付出
    一次"重新加载整份资料的分片与依据"的代价——总览这里已经把两者都加载过了。
    """
    stmt = select(KnowledgeSource).where(KnowledgeSource.project_id == int(project_id))
    if source_ids is not None:
        normalized = [int(value) for value in source_ids]
        if not normalized:
            return []
        stmt = stmt.where(KnowledgeSource.id.in_(normalized))
    sources = (await db.execute(stmt.order_by(KnowledgeSource.id.asc()))).scalars().all()
    results: list[dict[str, Any]] = []
    page_size = max(1, int(limit or 100))
    page_offset = max(0, int(offset or 0))
    selected = list(sources[page_offset:page_offset + page_size])
    selected_ids = [int(source.id) for source in selected]
    if not selected_ids:
        return results

    # 2026-10-27 真机（项目 445，单份 76MB 文档 9.8 万片）：把分片统计下推到 SQL 聚合，
    # 不再把 9.8 万行（哪怕列裁剪过）读进 Python 再逐行计数——收尾 corpus 阶段曾要 9s。
    # 只有"既没存 locator、也没存显式分片定位"的历史依据才按需读该篇正文做原文反查。
    need_indexes = bool(include_uncited_indexes or include_parents)
    sid_expr = _chunk_source_id_expr()
    chunk_stats: dict[int, dict[str, Any]] = {}
    count_stmt = (
        select(sid_expr.label("source_id"), func.count().label("chunk_total"))
        .where(DocumentChunk.project_id == int(project_id), sid_expr.is_not(None))
        .group_by(sid_expr)
    )
    if need_indexes:
        count_stmt = count_stmt.add_columns(
            func.array_agg(DocumentChunk.chunk_index).label("chunk_indexes")
        )
    for row in (await db.execute(count_stmt)).all():
        chunk_stats[int(row.source_id)] = {
            "chunk_total": int(row.chunk_total or 0),
            "chunk_indexes": list(row.chunk_indexes or []) if need_indexes else [],
        }

    parent_stats: dict[int, list[dict[str, Any]]] = {}
    if include_parents:
        parent_expr = _chunk_parent_key_expr(sid_expr)
        parent_stmt = (
            select(
                sid_expr.label("source_id"),
                parent_expr.label("parent_key"),
                func.count().label("chunk_total"),
                func.array_agg(DocumentChunk.chunk_index).label("chunk_indexes"),
                func.array_agg(_chunk_parent_title_expr()).label("parent_titles"),
                func.min(_chunk_int_ref_expr("page_start")).label("page_start"),
                func.max(_chunk_int_ref_expr("page_end")).label("page_end"),
                func.min(DocumentChunk.chunk_index).label("first_index"),
            )
            .where(DocumentChunk.project_id == int(project_id), sid_expr.is_not(None))
            .group_by(sid_expr, parent_expr)
            .order_by(func.min(DocumentChunk.chunk_index))
        )
        for row in (await db.execute(parent_stmt)).all():
            indexes = [int(value) for value in (row.chunk_indexes or [])]
            titles = list(row.parent_titles or [])
            parent_title = ""
            if titles:
                try:
                    parent_title = _text(titles[indexes.index(int(row.first_index))])
                except (ValueError, IndexError):
                    parent_title = _text(titles[0])
            parent_stats.setdefault(int(row.source_id), []).append(
                {
                    "parent_key": _text(row.parent_key),
                    "parent_title": parent_title,
                    "chunk_total": int(row.chunk_total or 0),
                    "chunk_indexes": indexes,
                    "page_start": _as_int(row.page_start),
                    "page_end": _as_int(row.page_end),
                }
            )

    evidence_by_source: dict[int, list[Any]] = {}
    evidence_rows = (await db.execute(
        select(KnowledgeEvidence).where(
            KnowledgeEvidence.project_id == int(project_id),
            KnowledgeEvidence.source_id.in_(selected_ids),
        )
    )).scalars().all()
    for evidence in evidence_rows:
        evidence_by_source.setdefault(int(evidence.source_id or 0), []).append(evidence)

    # document_id / source_ref 都认不出归属的分片（历史资料）：只取轻量列，按索引器同口径匹配。
    unassigned: list[Any] = []
    unassigned_rows = (await db.execute(
        select(
            DocumentChunk.id,
            DocumentChunk.chunk_index,
            DocumentChunk.document_id,
            DocumentChunk.source_ref,
            DocumentChunk.datasource_id,
            DocumentChunk.file_id,
            DocumentChunk.chapter_no,
            DocumentChunk.chapter_title,
        ).where(DocumentChunk.project_id == int(project_id), sid_expr.is_(None))
    )).all()
    if unassigned_rows:
        unassigned = [SimpleNamespace(**row._mapping) for row in unassigned_rows]
    matcher = KnowledgeSemanticIndexService()

    # 第一阶段：逐篇算「依据落在哪个分片」（显式列 / 历史 locator / 逐字反查），收集
    # (source_id, chunk_index) 行值对；暂不计数——计数统一走一条 SQL。默认路径
    # （need_indexes=False）不加载 chunk_indexes，因此不能再用 Python 列表求交，
    # 否则 cited_chunk_total 恒 0（2026-10-27 下推引入、2026-10-28 修）。
    prepared: list[dict[str, Any]] = []
    cited_pairs: set[tuple[int, int]] = set()
    for source in selected:
        source_id = int(source.id)
        stats = chunk_stats.get(source_id) or {}
        chunk_total = int(stats.get("chunk_total") or 0)
        indexes = list(stats.get("chunk_indexes") or [])
        parents = [dict(parent) for parent in parent_stats.get(source_id, [])]
        unassigned_indexes: list[int] = []
        for chunk in unassigned:
            if not matcher._document_chunk_matches_source(chunk, source):
                continue
            chunk_total += 1
            chunk_index = int(getattr(chunk, "chunk_index", 0) or 0)
            unassigned_indexes.append(chunk_index)
            if need_indexes:
                indexes.append(chunk_index)
                if include_parents:
                    parent_key, parent_title = _parent_identity(source_id, chunk)
                    ref = getattr(chunk, "source_ref", None)
                    ref = ref if isinstance(ref, dict) else {}
                    bucket = next(
                        (item for item in parents if item["parent_key"] == parent_key),
                        None,
                    )
                    if bucket is None:
                        bucket = {
                            "parent_key": parent_key,
                            "parent_title": parent_title,
                            "chunk_total": 0,
                            "chunk_indexes": [],
                            "page_start": None,
                            "page_end": None,
                        }
                        parents.append(bucket)
                    bucket["chunk_total"] += 1
                    bucket["chunk_indexes"].append(chunk_index)
                    for field, pick in (("page_start", min), ("page_end", max)):
                        value = _as_int(ref.get(field))
                        if value is None:
                            continue
                        current = bucket[field]
                        bucket[field] = value if current is None else pick(current, value)

        evidence_rows_for_source = evidence_by_source.get(source_id, [])
        positions, identities = _positions_from_rows(
            (), evidence_rows_for_source, chunk_contents={}
        )
        if any(position.get("link_source") == "none" for position in positions) and chunk_total:
            # 历史依据缺 locator：按需读取本篇分片正文做逐字反查（其余资料不受影响）。
            contents = await _load_source_chunk_contents(
                db, project_id=int(project_id), source_id=source_id
            )
            if contents:
                positions, identities = _positions_from_rows(
                    (), evidence_rows_for_source, chunk_contents=contents
                )
        cited_indexes = {
            int(position["chunk_index"])
            for position in positions
            if position["chunk_index"] is not None
        }
        cited_pairs.update((source_id, index) for index in cited_indexes)
        # 历史遗留分片（document_id/source_ref 都认不出归属）不在 sid_expr 里，
        # SQL 行值比较统计不到，按 Python 侧再补一次。
        legacy_cited = sum(1 for index in unassigned_indexes if index in cited_indexes)
        prepared.append({
            "source": source,
            "chunk_total": chunk_total,
            "indexes": indexes,
            "parents": parents,
            "positions": positions,
            "identities": identities,
            "cited_indexes": cited_indexes,
            "legacy_cited": legacy_cited,
        })

    cited_counts = await _count_cited_chunks(
        db,
        project_id=int(project_id),
        cited_pairs=cited_pairs,
    )

    # 第二阶段：用同一份 SQL 计数生成结果（默认路径与下钻的 cited 现在逐字一致）。
    for item in prepared:
        source = item["source"]
        source_id = int(source.id)
        cited_indexes = item["cited_indexes"]
        metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
        row = {
            "source_id": source_id,
            "source_name": _text(source.source_name),
            "source_kind": _text(source.source_kind),
            "datasource_id": _as_int(source.datasource_id),
            "file_id": _text(metadata.get("file_id")),
            "chunk_total": int(item["chunk_total"]),
            "coverage": _coverage_counts(
                positions=item["positions"],
                identities=item["identities"],
                chunk_total=int(item["chunk_total"]),
                cited_chunk_total=int(cited_counts.get(source_id, 0)) + int(item["legacy_cited"]),
            ),
        }
        if include_uncited_indexes:
            row["uncited_chunk_indexes"] = sorted(
                index for index in item["indexes"] if index not in cited_indexes
            )
        if include_parents:
            parent_rows: list[dict[str, Any]] = []
            for parent in item["parents"]:
                uncited = sorted(
                    index for index in parent["chunk_indexes"] if index not in cited_indexes
                )
                parent_rows.append(
                    {
                        "parent_key": parent["parent_key"],
                        "parent_title": parent["parent_title"],
                        "chunk_total": int(parent["chunk_total"]),
                        "cited_chunk_total": int(parent["chunk_total"]) - len(uncited),
                        "uncited_chunk_indexes": uncited,
                        "page_start": parent["page_start"],
                        "page_end": parent["page_end"],
                    }
                )
            row["parents"] = parent_rows
            row["parent_total"] = len(parent_rows)
        results.append(row)
    return results
