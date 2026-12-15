"""Trusted scope metadata for knowledge extraction mutations.

Scope is used for audit and explicit governance entry points. It is not a
substitute for deterministic project, ID, and evidence checks: a confirmed
correction may target an older knowledge row even when the current source is
different.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

KnowledgeScope = Literal["source_incremental", "project_curation"]

SOURCE_INCREMENTAL: KnowledgeScope = "source_incremental"
PROJECT_CURATION: KnowledgeScope = "project_curation"

_CURATION_ACTIONS = {
    "project_knowledge_curation",
    "knowledge_curation",
    "curate_project_knowledge",
}
_CURATION_TERMS = (
    "历史知识",
    "历史关系",
    "历史对象",
    "历史属性",
    "清理历史",
    "修复历史",
    "治理历史",
    "项目知识治理",
    "删除历史知识",
    "删除历史关系",
    "清理错误知识",
    "修复历史知识",
    "删除项目已有",
    "清理项目已有",
    "修复项目已有",
)


def normalize_knowledge_scope(value: Any) -> KnowledgeScope:
    normalized = str(value or "").strip().lower()
    if normalized == PROJECT_CURATION:
        return PROJECT_CURATION
    return SOURCE_INCREMENTAL


def scope_allows_historical_mutation(scope: KnowledgeScope | str) -> bool:
    return normalize_knowledge_scope(scope) == PROJECT_CURATION


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _explicit_curation_intent(
    *,
    runtime_options: Mapping[str, Any],
    structured_input: Mapping[str, Any],
    user_input: str,
) -> bool:
    action = str(
        structured_input.get("action")
        or runtime_options.get("action")
        or ""
    ).strip().lower()
    if action in _CURATION_ACTIONS:
        return True
    text = str(user_input or "").strip()
    return any(term in text for term in _CURATION_TERMS)


def resolve_knowledge_scope(
    *,
    runtime_options: Mapping[str, Any] | None,
    structured_input: Mapping[str, Any] | None,
    user_input: str,
) -> KnowledgeScope:
    """Resolve a run scope from trusted entry metadata.

    Raw tool arguments are intentionally ignored. Explicit user governance
    wording is promoted to the auditable project-curation scope; all other
    turns remain incremental by default.
    """

    options = _mapping(runtime_options)
    structured = _mapping(structured_input)
    if _explicit_curation_intent(
        runtime_options=options,
        structured_input=structured,
        user_input=user_input,
    ):
        return PROJECT_CURATION
    requested = normalize_knowledge_scope(options.get("knowledge_scope"))
    if requested == PROJECT_CURATION and options.get("knowledge_scope_authorized") is True:
        return PROJECT_CURATION
    return SOURCE_INCREMENTAL


def curation_reason_from_user_input(user_input: str) -> str:
    """Return a bounded, non-model audit reason for an explicit curation turn."""

    text = " ".join(str(user_input or "").split()).strip()
    return text[:500] or "用户通过项目知识治理入口发起本轮修复"


def scope_authorized(scope: KnowledgeScope | str) -> bool:
    return scope_allows_historical_mutation(scope)
