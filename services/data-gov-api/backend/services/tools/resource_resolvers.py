"""Governed internal resource URI resolvers for Harness runtime tools."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ArtifactBundle, DataSource, File, OntologyModel
from app.models.ai_runtime import ConversationSession

ResourceResolver = Callable[[AsyncSession, str, Any], Awaitable[dict[str, Any] | None]]


@dataclass(frozen=True)
class ParsedResourceUri:
    uri: str
    resource_type: str
    identifier: str


class ResourceResolverRegistry:
    """Registry for platform and business resource URI resolvers."""

    def __init__(self) -> None:
        self._aliases: dict[str, str] = {}
        self._resolvers: dict[str, ResourceResolver] = {}

    @classmethod
    def default(cls) -> "ResourceResolverRegistry":
        registry = cls()
        registry.register("datasource", _resolve_datasource_resource, aliases=["data-source"])
        registry.register("artifact", _resolve_artifact_resource)
        registry.register("model", _resolve_model_resource, aliases=["ontology"])
        registry.register("knowledge", _resolve_knowledge_resource)
        registry.register("file", _resolve_file_resource)
        registry.register("conversation", _resolve_conversation_resource)
        return registry

    def register(
        self,
        resource_type: str,
        resolver: ResourceResolver,
        *,
        aliases: list[str] | None = None,
    ) -> None:
        key = str(resource_type or "").strip().lower()
        if not key:
            raise ValueError("resource_type is required")
        self._resolvers[key] = resolver
        self._aliases[key] = key
        for alias in aliases or []:
            alias_key = str(alias or "").strip().lower()
            if alias_key:
                self._aliases[alias_key] = key

    def resource_types(self) -> list[str]:
        return sorted(self._resolvers)

    def parse(self, uri: str) -> ParsedResourceUri:
        parsed = urlparse(str(uri or "").strip())
        if not parsed.scheme:
            raise ValueError("missing_resource_scheme")
        resource_type = self._aliases.get(parsed.scheme.lower())
        if resource_type is None:
            raise ValueError("unsupported_resource_scheme")
        identifier = (parsed.netloc + parsed.path).strip("/")
        if not identifier:
            raise ValueError("missing_resource_identifier")
        return ParsedResourceUri(uri=str(uri), resource_type=resource_type, identifier=identifier)

    async def resolve(
        self,
        db: AsyncSession,
        *,
        uri: str,
        project_id: Any = None,
    ) -> tuple[ParsedResourceUri, dict[str, Any] | None]:
        parsed = self.parse(uri)
        resolver = self._resolvers.get(parsed.resource_type)
        if resolver is None:
            raise ValueError("unsupported_resource_type")
        resource = await resolver(db, parsed.identifier, project_id)
        return parsed, resource


async def _resolve_datasource_resource(db: AsyncSession, identifier: str, project_id: Any) -> dict[str, Any] | None:
    try:
        datasource_id = int(identifier)
    except ValueError:
        return None
    conditions = [DataSource.id == datasource_id]
    if project_id is not None:
        conditions.append(DataSource.project_id == int(project_id))
    result = await db.execute(select(DataSource).where(*conditions))
    item = result.scalar_one_or_none()
    if item is None:
        return None
    return {
        "id": item.id,
        "project_id": item.project_id,
        "name": item.name,
        "type": item.type,
        "status": item.status,
        "connected_at": item.connected_at.isoformat() if item.connected_at else None,
    }


async def _resolve_artifact_resource(db: AsyncSession, identifier: str, project_id: Any) -> dict[str, Any] | None:
    conditions = [ArtifactBundle.bundle_id == identifier]
    if project_id is not None:
        conditions.append(ArtifactBundle.project_id == int(project_id))
    result = await db.execute(select(ArtifactBundle).where(*conditions))
    item = result.scalar_one_or_none()
    if item is None:
        return None
    return {
        "id": item.id,
        "bundle_id": item.bundle_id,
        "project_id": item.project_id,
        "data_source_id": item.data_source_id,
        "bundle_type": item.bundle_type,
        "status": item.status,
        "risk_level": item.risk_level,
        "summary": item.summary or {},
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }


async def _resolve_model_resource(db: AsyncSession, identifier: str, project_id: Any) -> dict[str, Any] | None:
    try:
        model_id = int(identifier)
    except ValueError:
        return None
    conditions = [OntologyModel.id == model_id]
    if project_id is not None:
        conditions.append(OntologyModel.project_id == int(project_id))
    result = await db.execute(select(OntologyModel).where(*conditions))
    item = result.scalar_one_or_none()
    if item is None:
        return None
    from services.ontology_repository import OntologyRepository
    summary = await OntologyRepository(db).get_model_summary(project_id=item.project_id, ontology_id=item.id)
    return {
        "id": item.id,
        "project_id": item.project_id,
        "namespace": item.namespace,
        "version": item.version,
        "status": item.status,
        "confidence": item.confidence,
        "class_count": summary.get("entity_count", 0),
        "relationship_count": summary.get("relationship_count", 0),
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


async def _resolve_knowledge_resource(db: AsyncSession, identifier: str, project_id: Any) -> dict[str, Any] | None:
    from app.models.knowledge_v2 import (
        KnowledgeExtractionJob,
        KnowledgeFlow,
        KnowledgeObject,
        KnowledgeRelation,
        KnowledgeRule,
        KnowledgeSource,
        KnowledgeTerm,
    )

    parts = identifier.split("/", 1)
    kind = parts[0].lower()
    raw_id = parts[1] if len(parts) > 1 else parts[0]
    if kind == raw_id:
        kind = "object"
    model_map: dict[str, tuple[Any, str]] = {
        "source": (KnowledgeSource, "source_name"),
        "job": (KnowledgeExtractionJob, "job_type"),
        "object": (KnowledgeObject, "display_name"),
        "term": (KnowledgeTerm, "term"),
        "rule": (KnowledgeRule, "name"),
        "relation": (KnowledgeRelation, "predicate"),
        "flow": (KnowledgeFlow, "name"),
    }
    model_info = model_map.get(kind)
    if model_info is None:
        return None
    model, name_attr = model_info
    try:
        item_id = int(raw_id)
    except ValueError:
        return None
    conditions = [model.id == item_id]
    if project_id is not None and hasattr(model, "project_id"):
        conditions.append(model.project_id == int(project_id))
    result = await db.execute(select(model).where(*conditions))
    item = result.scalar_one_or_none()
    if item is None:
        return None
    return {
        "id": item.id,
        "kind": kind,
        "project_id": getattr(item, "project_id", None),
        "name": getattr(item, name_attr, None),
        "status": getattr(item, "status", None),
        "created_at": item.created_at.isoformat() if getattr(item, "created_at", None) else None,
    }


async def _resolve_file_resource(db: AsyncSession, identifier: str, project_id: Any) -> dict[str, Any] | None:
    conditions = [File.file_id == identifier]
    if project_id is not None:
        conditions.append(File.project_id == int(project_id))
    result = await db.execute(select(File).where(*conditions))
    item = result.scalar_one_or_none()
    if item is None:
        return None
    return {
        "file_id": item.file_id,
        "project_id": item.project_id,
        "file_name": item.file_name,
        "file_type": item.file_type,
        "file_size": item.file_size,
        "module": item.module,
        "entity_type": item.entity_type,
        "entity_id": item.entity_id,
        "is_active": item.is_active,
        "uploaded_at": item.uploaded_at.isoformat() if item.uploaded_at else None,
    }


async def _resolve_conversation_resource(db: AsyncSession, identifier: str, project_id: Any) -> dict[str, Any] | None:
    conditions = [ConversationSession.conversation_id == identifier]
    if project_id is not None:
        conditions.append(ConversationSession.project_id == int(project_id))
    result = await db.execute(select(ConversationSession).where(*conditions))
    item = result.scalar_one_or_none()
    if item is None:
        return None
    return {
        "conversation_id": item.conversation_id,
        "project_id": item.project_id,
        "module": item.module,
        "stage": item.stage,
        "title": item.title,
        "status": item.status,
        "last_execution_status": item.last_execution_status,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }
