"""Capability context retrieval for the unified Harness runtime."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

from services.ai_runtime.contracts import EntryEvent
from services.ai_runtime.prompt_composer import default_harness_prompt_composer
from services.ai_runtime.skill_packages import SkillPackage, SkillPackageResolver

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SkillGuidanceCandidate:
    skill_key: str
    score: float
    matched_reasons: list[str] = field(default_factory=list)
    context_role: str = "skill_guidance"


class SkillGuidanceRetriever:
    """Retrieve Skill guidance as model context, not as an execution route.

    The retrieval unit is the portable Skill Card (`SKILL.md` frontmatter +
    body). Deterministic signals are limited to context facts such as module,
    stage, entry action evidence, attachments, and structured identifiers. They
    are not business intent branches.
    """

    def __init__(
        self,
        *,
        resolver: SkillPackageResolver | None = None,
        embedder: Any = None,
        llm_reranker: Any = None,
    ) -> None:
        self.resolver = resolver or SkillPackageResolver()
        self.embedder = embedder
        self.llm_reranker = llm_reranker

    def retrieve(
        self, entry: EntryEvent, *, limit: int = 5, min_score: float = 5.0
    ) -> list[SkillGuidanceCandidate]:
        candidates = self._retrieve_by_skill_card_text(
            entry, limit=max(limit, 8), min_score=min_score
        )
        return candidates[: max(1, int(limit or 1))]

    async def aretrieve(
        self,
        entry: EntryEvent,
        *,
        limit: int = 5,
        min_score: float = 5.0,
        allow_llm_rerank: bool = True,
    ) -> list[SkillGuidanceCandidate]:
        started_at = time.perf_counter()
        result_limit = max(1, int(limit or 1))
        discovery_limit = max(result_limit * 2, 8)
        lexical = self._retrieve_by_skill_card_text(
            entry, limit=discovery_limit, min_score=0.0
        )
        lexical = [
            candidate
            for candidate in lexical
            if self._has_activation_evidence(candidate, min_score=min_score)
        ]
        lexical_finished_at = time.perf_counter()
        embedded = await self._retrieve_by_embedding(
            entry, lexical, limit=discovery_limit
        )
        embedding_finished_at = time.perf_counter()
        candidates = embedded or lexical
        if allow_llm_rerank:
            candidates = await self._rerank_with_llm(
                entry, candidates, limit=discovery_limit
            )
        rerank_finished_at = time.perf_counter()
        candidates = self._prefer_explicit_entry_action(candidates)
        filtered = [
            candidate for candidate in candidates if candidate.score >= min_score
        ]
        result = filtered[:result_limit]
        logger.info(
            "[HarnessPerf] skill_retrieval conversation=%s lexical_count=%s embedded_count=%s result_count=%s lexical_ms=%.1f embedding_ms=%.1f rerank_ms=%.1f total_ms=%.1f",
            entry.conversation_id,
            len(lexical),
            len(embedded),
            len(result),
            (lexical_finished_at - started_at) * 1000,
            (embedding_finished_at - lexical_finished_at) * 1000,
            (rerank_finished_at - embedding_finished_at) * 1000,
            (time.perf_counter() - started_at) * 1000,
        )
        return result

    @staticmethod
    def _prefer_explicit_entry_action(
        candidates: list[SkillGuidanceCandidate],
    ) -> list[SkillGuidanceCandidate]:
        explicit = [
            candidate
            for candidate in candidates
            if any(
                reason.startswith("context:entry_action_evidence:")
                for reason in candidate.matched_reasons
            )
        ]
        return explicit or candidates

    @staticmethod
    def _has_activation_evidence(
        candidate: SkillGuidanceCandidate, *, min_score: float
    ) -> bool:
        """Return whether deterministic Skill-card evidence is strong enough.

        Embedding and LLM rerank are ranking aids, not activation signals. This
        prevents generic words such as "数据源", "项目", or "文件" from loading a
        business Skill into a read-only Harness turn solely because vector search
        considers the Skill semantically nearby.
        """
        reasons = candidate.matched_reasons or []
        has_explicit_action = any(
            reason.startswith("context:entry_action_evidence:") for reason in reasons
        )
        has_positive_skill_boundary = any(
            reason.startswith("skill_card:when_to_use:") for reason in reasons
        )
        if (
            any(reason.startswith("skill_card:not_when_to_use:") for reason in reasons)
            and not has_explicit_action
            and not has_positive_skill_boundary
        ):
            return False
        if candidate.score >= min_score:
            return True
        if has_explicit_action:
            return True
        strong_reason_prefixes = ("skill_card:phrase_overlap:",)
        return candidate.score >= min_score * 0.75 and any(
            reason.startswith(strong_reason_prefixes) for reason in reasons
        )

    def _retrieve_by_skill_card_text(
        self,
        entry: EntryEvent,
        *,
        limit: int,
        min_score: float,
    ) -> list[SkillGuidanceCandidate]:
        query = self._entry_text(entry)
        query_tokens = _tokens(query)
        candidates: list[SkillGuidanceCandidate] = []
        for package in self.resolver.list_packages():
            score, reasons = self._score_skill_card(entry, package, query, query_tokens)
            if score < min_score:
                continue
            candidates.append(SkillGuidanceCandidate(package.skill_key, score, reasons))
        candidates.sort(key=lambda item: (-item.score, item.skill_key))
        return candidates[: max(1, int(limit or 1))]

    def _score_skill_card(
        self,
        entry: EntryEvent,
        package: SkillPackage,
        query: str,
        query_tokens: set[str],
    ) -> tuple[float, list[str]]:
        score = 0.0
        reasons: list[str] = []
        search_text = str(
            package.search_text
            or f"{package.name}\n{package.description}\n{package.body_excerpt}"
        ).lower()
        card_tokens = _tokens(search_text)
        metadata_tokens = _tokens(
            "\n".join(
                [
                    package.skill_key,
                    package.name,
                    package.description,
                    "\n".join(package.when_to_use),
                    package.module,
                    package.stage or "",
                ]
            ),
            keep_resource_tokens=False,
        )

        overlap = query_tokens & card_tokens
        if overlap:
            overlap_score = min(8.0, len(overlap) * 0.55)
            score += overlap_score
            sample = ",".join(sorted(overlap, key=len, reverse=True)[:5])
            reasons.append(f"skill_card:token_overlap:{sample}")

        metadata_overlap = query_tokens & metadata_tokens
        if metadata_overlap:
            score += min(5.0, len(metadata_overlap) * 1.0)
            sample = ",".join(sorted(metadata_overlap, key=len, reverse=True)[:4])
            reasons.append(f"skill_card:metadata_overlap:{sample}")

        when_tokens = _tokens(
            "\n".join(package.when_to_use), keep_resource_tokens=False
        )
        when_overlap = query_tokens & when_tokens
        if when_overlap:
            score += min(4.0, len(when_overlap) * 1.0)
            sample = ",".join(sorted(when_overlap, key=len, reverse=True)[:4])
            reasons.append(f"skill_card:when_to_use:{sample}")

        negative_tokens = _tokens("\n".join(package.not_when_to_use))
        negative_overlap = query_tokens & negative_tokens
        if negative_overlap:
            negative_penalty = min(12.0, len(negative_overlap) * 2.0)
            # Compound requests can legitimately mention both a Skill's
            # boundary and its neighbouring phase (for example, extract
            # evidence, then model it).  A positive use-case match should
            # narrow, rather than suppress, that candidate.
            if when_overlap:
                negative_penalty *= 0.25
            score -= negative_penalty
            sample = ",".join(sorted(negative_overlap, key=len, reverse=True)[:4])
            reasons.append(f"skill_card:not_when_to_use:{sample}")

        phrase_hits = [
            phrase
            for phrase in _phrases(query)
            if len(phrase) >= 4 and phrase in search_text
        ]
        if phrase_hits:
            score += min(6.0, len(phrase_hits) * 1.2)
            reasons.append(f"skill_card:phrase_overlap:{','.join(phrase_hits[:3])}")

        deterministic_score, deterministic_reasons = self._context_fact_score(
            entry, package
        )
        score += deterministic_score
        reasons.extend(deterministic_reasons)
        return score, reasons

    @staticmethod
    def _context_fact_score(
        entry: EntryEvent, package: SkillPackage
    ) -> tuple[float, list[str]]:
        score = 0.0
        reasons: list[str] = []
        structured = entry.structured_input or {}
        page_context = entry.page_context or {}

        module_values = {
            str(entry.module or ""),
            str(page_context.get("module") or ""),
            str(structured.get("module") or ""),
        }
        # global_ai_workbench 是通用工作台（自然语言自路由）的兜底 module，
        # 不是具体页面上下文。若给它 +8 确定性加分，会让 module=global_ai_workbench
        # 的 system skill（如 project_fact_query）对任意自然语言请求都占据优势，
        # 抢走本该路由到业务 Skill 的请求。
        specific_module_values = module_values - _GENERIC_CONTEXT_MODULES
        if package.module and package.module in specific_module_values:
            score += 8.0
            reasons.append(f"context:module:{package.module}")

        if package.stage and package.stage == entry.stage:
            score += 1.5
            reasons.append(f"context:stage:{package.stage}")

        action = str(entry.action or structured.get("action") or "").strip()
        if action and action in set(package.entry_actions or []):
            score += 1.0
            reasons.append(f"context:entry_action_evidence:{action}")

        package_text = f"{package.module} {package.skill_key}".lower()
        entity_type = str(
            page_context.get("entity_type") or structured.get("entity_type") or ""
        ).lower()
        if entity_type and entity_type in package_text:
            score += 0.8
            reasons.append(f"context:entity:{entity_type}")

        if _has_file_context(entry) and _package_mentions_files(package):
            score += 0.8
            reasons.append("context:file")

        if (
            package.skill_key == "knowledge_extraction"
            and _has_business_document_context(entry)
        ):
            score += 12.0
            reasons.append("context:business_document_evidence")

        if (
            package.skill_key == "knowledge_extraction"
            and _has_project_knowledge_evidence_context(entry)
        ):
            score += 10.0
            reasons.append("context:project_knowledge_evidence")

        if structured.get("datasource_id") and _package_mentions_datasources(package):
            score += 0.7
            reasons.append("context:datasource")

        return score, reasons

    async def _retrieve_by_embedding(
        self,
        entry: EntryEvent,
        candidates: list[SkillGuidanceCandidate],
        *,
        limit: int,
    ) -> list[SkillGuidanceCandidate]:
        if self.embedder is None or not candidates:
            return []
        try:
            packages = [
                self.resolver.resolve(candidate.skill_key) for candidate in candidates
            ]
            packages = [package for package in packages if package is not None]
            texts = [
                self._entry_text(entry),
                *[package.search_text for package in packages],
            ]
            vectors = await self.embedder.embed(texts)
            if not vectors or len(vectors) != len(texts):
                return []
            query_vector = vectors[0]
            ranked: list[SkillGuidanceCandidate] = []
            base_by_key = {candidate.skill_key: candidate for candidate in candidates}
            for package, vector in zip(packages, vectors[1:]):
                similarity = _cosine_similarity(query_vector, vector)
                base = base_by_key[package.skill_key]
                ranked.append(
                    SkillGuidanceCandidate(
                        skill_key=package.skill_key,
                        score=base.score + max(0.0, similarity) * 10.0,
                        matched_reasons=[
                            *base.matched_reasons,
                            f"embedding:{similarity:.3f}",
                        ],
                    )
                )
            ranked.sort(key=lambda item: (-item.score, item.skill_key))
            return ranked[: max(1, int(limit or 1))]
        except Exception:
            return []

    async def _rerank_with_llm(
        self,
        entry: EntryEvent,
        candidates: list[SkillGuidanceCandidate],
        *,
        limit: int,
    ) -> list[SkillGuidanceCandidate]:
        if self.llm_reranker is None or len(candidates) <= 1:
            return candidates
        try:
            packages = [
                self.resolver.resolve(candidate.skill_key)
                for candidate in candidates[:limit]
            ]
            payload = [
                {
                    "skill_key": package.skill_key,
                    "name": package.name,
                    "description": package.description,
                    "module": package.module,
                }
                for package in packages
                if package is not None
            ]
            response = await self.llm_reranker.rerank(self._entry_text(entry), payload)
            order = _parse_rerank_order(response)
            if not order:
                return candidates
            candidate_by_key = {
                candidate.skill_key: candidate for candidate in candidates
            }
            ranked: list[SkillGuidanceCandidate] = []
            for index, key in enumerate(order):
                candidate = candidate_by_key.get(key)
                if candidate is None:
                    continue
                ranked.append(
                    SkillGuidanceCandidate(
                        skill_key=candidate.skill_key,
                        score=candidate.score + max(0, len(order) - index),
                        matched_reasons=[
                            *candidate.matched_reasons,
                            "llm_rerank:selected",
                        ],
                    )
                )
            ranked_keys = {candidate.skill_key for candidate in ranked}
            ranked.extend(
                candidate
                for candidate in candidates
                if candidate.skill_key not in ranked_keys
            )
            return ranked[:limit]
        except Exception:
            return candidates

    @staticmethod
    def _entry_text(entry: EntryEvent) -> str:
        # module/stage 是页面上下文信号，已经由 _context_fact_score 确定性计分；
        # 把它们塞进查询文本会造成词法污染（例如 generic 的 global_ai_workbench
        # module 会让 project_fact_query 对任意自然语言请求都命中 metadata_overlap），
        # 从而抢走本该属于业务 Skill 的请求。
        parts = [
            entry.content,
            entry.user_input,
            _json_values_text(entry.structured_input or {}),
            _json_values_text(_retrieval_page_context(entry.page_context or {})),
            _json_values_text(entry.attachments or []),
        ]
        return "\n".join(str(part) for part in parts if part).lower()


class ConfiguredLLMSkillReranker:
    """LLM reranker backed by the system default model configuration."""

    def __init__(
        self,
        *,
        db: Any = None,
        project_id: int | None = None,
        system_prompt: str | None = None,
    ) -> None:
        self.db = db
        self.project_id = project_id
        self.system_prompt = str(system_prompt or "").strip() or None

    def with_system_prompt(self, system_prompt: str) -> "ConfiguredLLMSkillReranker":
        """Return a request-scoped reranker pinned to one asset snapshot."""

        return type(self)(
            db=self.db,
            project_id=self.project_id,
            system_prompt=system_prompt,
        )

    async def rerank(self, query: str, candidates: list[dict[str, Any]]) -> Any:
        from services.llm_service import LLMService

        service = LLMService(db_session=self.db)
        messages = [
            {
                "role": "system",
                "content": self.system_prompt
                or default_harness_prompt_composer.skill_reranker_system_prompt(),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "query": query,
                        "candidates": candidates,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        return await service.invoke(
            "default",
            messages=messages,
            max_tokens=400,
            temperature=0.0,
            project_id=self.project_id,
        )


def _tokens(text: str, *, keep_resource_tokens: bool = True) -> set[str]:
    normalized = re.sub(
        r"[\s，。！？、；：:,.!?()\[\]{}<>《》\"'`]+", " ", text.lower()
    )
    latin = {item for item in re.findall(r"[a-zA-Z0-9_]{2,}", normalized)}
    chinese = re.findall(r"[\u4e00-\u9fff]{2,}", normalized)
    grams: set[str] = set(latin)
    for item in chinese:
        if len(item) <= 6:
            grams.add(item)
        for size in (2, 3, 4):
            grams.update(
                item[index : index + size]
                for index in range(0, max(0, len(item) - size + 1))
            )
    stopwords = (
        _RETRIEVAL_STOPWORDS
        if keep_resource_tokens
        else (_RETRIEVAL_STOPWORDS | _RESOURCE_ONLY_TOKENS)
    )
    return {token for token in grams if token.strip() and token not in stopwords}


_RETRIEVAL_STOPWORDS = {
    "数据",
    "项目",
    "当前",
    "上下",
    "下文",
    "上下文",
    "说明",
    "简单",
    "看看",
    "查看",
    "不要",
    "修改",
    "任何",
    "系统",
    "平台",
    "模块",
    "页面",
    "用户",
    "可以",
    "需要",
    "这个",
    "一个",
    "进行",
    "处理",
    "结果",
    "内容",
    "context",
    "project",
    "data",
    "system",
    "module",
    "current",
}

_RESOURCE_ONLY_TOKENS = {
    "数据源",
    "据源",
    "datasource",
    "source",
    "schema",
    "表结构",
    "结构",
}

# 通用工作台（自然语言自路由）的兜底 module：不算"具体页面上下文"，
# 因此不参与 _context_fact_score 的 +8 确定性 module 匹配。
_GENERIC_CONTEXT_MODULES = {
    "global_ai_workbench",
}


def _json_values_text(value: Any) -> str:
    values: list[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            for child in item.values():
                visit(child)
            return
        if isinstance(item, (list, tuple, set)):
            for child in item:
                visit(child)
            return
        if item is None or isinstance(item, bool):
            return
        text = str(item).strip()
        if text:
            values.append(text)

    visit(value)
    return "\n".join(values)


def _retrieval_page_context(page_context: dict[str, Any]) -> dict[str, Any]:
    """Keep page facts useful for Skill retrieval without treating UI affordances as intent."""

    if not isinstance(page_context, dict):
        return {}
    keys = (
        "module",
        "routeName",
        "route_name",
        "routePath",
        "route_path",
        "projectId",
        "project_id",
        "entityType",
        "entity_type",
        "entityId",
        "entity_id",
    )
    result = {
        key: page_context.get(key) for key in keys if page_context.get(key) is not None
    }
    selection = page_context.get("selection")
    if isinstance(selection, dict):
        result["selection"] = {
            key: selection.get(key)
            for key in (
                "selected_source_ids",
                "selected_datasource_ids",
                "visible_source_ids",
                "table_name",
                "selected_table_names",
            )
            if selection.get(key) is not None
        }
    elif page_context.get("summary") is not None:
        result["summary"] = page_context.get("summary")
    runtime_summary = page_context.get("runtimeSummary") or page_context.get(
        "runtime_summary"
    )
    if isinstance(runtime_summary, dict):
        result["runtime_summary"] = {
            key: runtime_summary.get(key)
            for key in (
                "total_count",
                "filtered_count",
                "visible_count",
                "connected_count",
                "pending_count",
                "failed_count",
            )
            if runtime_summary.get(key) is not None
        }
    return result


def _phrases(text: str) -> list[str]:
    normalized = re.sub(
        r"[\s，。！？、；：:,.!?()\[\]{}<>《》\"'`]+", " ", text.lower()
    )
    return [item.strip() for item in normalized.split(" ") if len(item.strip()) >= 4]


def _has_file_context(entry: EntryEvent) -> bool:
    structured = entry.structured_input or {}
    if bool(
        structured.get("file_id")
        or structured.get("file_ids")
        or structured.get("attachments")
        or entry.attachments
    ):
        return True
    for item in _context_reference_items(entry):
        resource_type = str(item.get("type") or item.get("kind") or "").strip().lower()
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        if resource_type in {
            "file",
            "attachment",
            "source_file",
            "source_material",
            "knowledge_source",
        }:
            return True
        if resource_type in {"datasource", "data_source"} and any(
            metadata.get(key)
            for key in ("file_id", "file_path", "object_key", "source_uri")
        ):
            return True
    return False


def _context_reference_items(entry: EntryEvent) -> list[dict[str, Any]]:
    structured = entry.structured_input or {}
    page_context = entry.page_context or {}
    items: list[dict[str, Any]] = []
    for value in (
        structured.get("context_refs"),
        structured.get("contextRefs"),
        page_context.get("context_refs"),
        page_context.get("contextRefs"),
    ):
        if isinstance(value, list):
            items.extend(item for item in value if isinstance(item, dict))
        elif isinstance(value, dict):
            items.append(value)
    return items


def _has_business_document_context(entry: EntryEvent) -> bool:
    structured = entry.structured_input or {}
    page_context = entry.page_context or {}
    for value in (
        entry.attachments,
        structured.get("attachments"),
        structured.get("files"),
        structured.get("selected_files"),
        structured.get("selected_datasources"),
        structured.get("datasources"),
        structured.get("context_refs"),
        structured.get("contextRefs"),
        page_context.get("attachments"),
        page_context.get("files"),
        page_context.get("selected_files"),
        page_context.get("selected_datasources"),
        page_context.get("datasources"),
        page_context.get("context_refs"),
        page_context.get("contextRefs"),
    ):
        items = value if isinstance(value, list) else [value]
        for item in items:
            if not isinstance(item, dict):
                continue
            name = (
                str(
                    item.get("file_name")
                    or item.get("name")
                    or item.get("filename")
                    or item.get("display_name")
                    or item.get("object_key")
                    or ""
                )
                .strip()
                .lower()
            )
            source_type = (
                str(
                    item.get("source_type")
                    or item.get("type")
                    or item.get("kind")
                    or ""
                )
                .strip()
                .lower()
            )
            if source_type in {
                "source_material",
                "knowledge_source",
                "knowledge_document",
                "document_source",
            }:
                return True
            if source_type in {
                "document_source",
                "document",
                "knowledge_document",
                "doc",
            }:
                return True
            if any(
                name.endswith(suffix)
                for suffix in (
                    ".doc",
                    ".docx",
                    ".pdf",
                    ".md",
                    ".markdown",
                    ".txt",
                    ".rtf",
                    ".html",
                    ".htm",
                )
            ):
                return True
    return False


def _has_project_knowledge_evidence_context(entry: EntryEvent) -> bool:
    structured = entry.structured_input or {}
    page_context = entry.page_context or {}
    containers = [
        structured,
        page_context,
        structured.get("modeling_evidence_counts"),
        page_context.get("modeling_evidence_counts"),
        structured.get("knowledge_context"),
        page_context.get("knowledge_context"),
        structured.get("runtime_summary"),
        page_context.get("runtime_summary"),
        page_context.get("runtimeSummary"),
    ]
    keys = {
        "knowledge_asset_count",
        "knowledge_assets",
        "candidate_knowledge_count",
        "business_knowledge_count",
        "business_question_count",
        "business_questions",
        "extracted_knowledge_count",
    }
    for container in containers:
        if not isinstance(container, dict):
            continue
        for key in keys:
            if _positive_count(container.get(key)):
                return True
    return False


def _positive_count(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        try:
            return float(value.strip()) > 0
        except ValueError:
            return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) > 0
    return False


def _package_mentions_files(package: SkillPackage) -> bool:
    text = package.search_text
    return any(
        token in text
        for token in ("file", "文档", "文件", "附件", "excel", "csv", "docx", "pdf")
    )


def _package_mentions_datasources(package: SkillPackage) -> bool:
    text = package.search_text
    return any(
        token in text
        for token in ("datasource", "data source", "数据源", "schema", "表结构")
    )


def _cosine_similarity(left: Iterable[float], right: Iterable[float]) -> float:
    left_values = [float(value) for value in left]
    right_values = [float(value) for value in right]
    if not left_values or not right_values or len(left_values) != len(right_values):
        return 0.0
    dot = sum(a * b for a, b in zip(left_values, right_values))
    left_norm = math.sqrt(sum(a * a for a in left_values))
    right_norm = math.sqrt(sum(b * b for b in right_values))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


def _parse_rerank_order(response: Any) -> list[str]:
    content = (
        getattr(response, "content", None)
        or getattr(response, "text", None)
        or response
    )
    if not isinstance(content, str):
        content = str(content)
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, flags=re.S)
        if not match:
            return []
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(data, dict):
        raw = (
            data.get("skill_keys")
            or data.get("candidates")
            or data.get("ordered_skill_keys")
        )
    else:
        raw = data
    if not isinstance(raw, list):
        return []
    return [
        str(item.get("skill_key") if isinstance(item, dict) else item)
        for item in raw
        if item
    ]
