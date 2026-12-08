"""Backward-compatible entry points for project knowledge semantic indexing."""

from __future__ import annotations

from typing import Any, Dict

from sqlalchemy.ext.asyncio import AsyncSession

from services.knowledge_semantic_indexer import index_project_knowledge


async def index_knowledge_objects(
    db: AsyncSession,
    project_id: int,
    batch_size: int = 20,
    force_reindex: bool = False,
) -> Dict[str, Any]:
    """Index all visible project knowledge into the semantic memory store.

    The historical function name is kept for compatibility. It now indexes
    objects, terms, relations, rules, and business questions rather than only
    objects and terms.
    """
    return await index_project_knowledge(
        db,
        project_id,
        batch_size=batch_size,
    )
