"""Initialize editable project ontology drafts from model-library templates."""

from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ModelIndustry,
    ModelObject,
    ModelProperty,
    ModelRelationship,
    OntologyModel,
    Project,
    User,
)
from services.ontology_repository import OntologyRepository
from services.ontology_snapshot_service import OntologySnapshotService


def _contains_cjk(value: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(value or ""))


def _route_template_relation_type(relation_type: str) -> tuple[str, str]:
    """按语言把模板关系名路由到 (predicate_zh, predicate_en)。

    只做格式路由，不枚举动词、不做纯谓词契约校验——模板关系名只有中文业务短语
    （常混入端点名词）或英文技术名，属于待用户/AI 后续细化的草稿，导入时不拦。
    """
    raw = (relation_type or "").strip()
    if not raw:
        return "关联", ""
    if _contains_cjk(raw):
        return raw, ""
    return "", re.sub(r"\s+", " ", raw.replace("_", " ")).strip()


async def _materialize_template_ontology(
    db: AsyncSession,
    *,
    project: Project,
    industry: ModelIndustry,
    current_user: User,
) -> OntologyModel:
    object_result = await db.execute(
        select(ModelObject)
        .where(ModelObject.industry_id == industry.id)
        .order_by(ModelObject.domain_name, ModelObject.sort_order, ModelObject.class_name)
    )
    objects = object_result.scalars().all()

    relationship_result = await db.execute(
        select(ModelRelationship)
        .where(ModelRelationship.industry_id == industry.id)
        .order_by(ModelRelationship.id)
    )
    relationships = relationship_result.scalars().all()

    property_result = await db.execute(
        select(ModelProperty)
        .join(ModelObject, ModelProperty.model_object_id == ModelObject.id)
        .where(ModelObject.industry_id == industry.id)
        .order_by(ModelProperty.model_object_id, ModelProperty.sort_order, ModelProperty.id)
    )
    properties = property_result.scalars().all()

    properties_by_object: dict[int, list[ModelProperty]] = {}
    for prop in properties:
        properties_by_object.setdefault(prop.model_object_id, []).append(prop)

    domains_map: dict[str, dict] = {}
    classes_payload = []
    for obj in objects:
        domain_name = (obj.domain_name or "").strip()
        domain_id = None
        if domain_name:
            domain_id = domains_map.setdefault(
                domain_name,
                {
                    "id": f"domain_{uuid.uuid4().hex[:12]}",
                    "name": domain_name,
                    "color": industry.color or "#6366f1",
                },
            )["id"]

        attrs = []
        for index, prop in enumerate(properties_by_object.get(obj.id, [])):
            attrs.append(
                {
                    "property_id": f"prop_{obj.class_name}_{index + 1}",
                    "name": prop.name or prop.alias or f"{obj.class_name}_attr_{index + 1}",
                    "alias": prop.alias,
                    "type": prop.type or "varchar",
                    "description": prop.description or "",
                    "nullable": not bool(prop.required),
                    "required": bool(prop.required),
                    "is_primary_key": bool(prop.primary_key),
                    "is_foreign_key": False,
                    "sort_order": prop.sort_order or index,
                }
            )

        classes_payload.append(
            {
                "class_id": obj.class_name,
                "class_name": obj.class_name,
                "class_alias": obj.class_alias,
                "nickname": obj.nickname or "",
                "description": obj.description or "",
                "domain": domain_id,
                "source_template": obj.source_template or "",
                "sort_order": obj.sort_order or 0,
                "attributes": attrs,
                "properties": attrs,
            }
        )

    relationships_payload = []
    for rel in relationships:
        predicate_zh, predicate_en = _route_template_relation_type(rel.relation_type)
        relationships_payload.append(
            {
                "relation_id": f"rel_{rel.id}",
                "id": f"rel_{rel.id}",
                "relationship_key": f"rel_{rel.id}",
                "from_class": rel.from_class_name,
                "to_class": rel.to_class_name,
                "predicate_zh": predicate_zh,
                "predicate_en": predicate_en,
                "relation_type": rel.relation_type or "has_many",
                "cardinality": "1:N",
                "description": rel.description or "",
            }
        )

    ontology = OntologyModel(
        project_id=project.id,
        namespace=f"project_{project.id}_{industry.id}",
        version="v1.0",
        status="draft",
        confidence=100,
        created_by=current_user.id,
        model_json={
            "name": f"{industry.name}本体模型",
            "description": industry.description or "",
            "domains": list(domains_map.values()),
            "classes": classes_payload,
            "relationships": relationships_payload,
            "constraints": [],
            "metadata": {
                "industry_template_id": industry.id,
                "industry_template_name": industry.name,
                "template_source": "model_library",
                "initialized_from_model_library": True,
                "editable_template_draft": True,
            },
        },
    )
    db.add(ontology)
    await db.flush()
    await OntologySnapshotService(OntologyRepository(db)).import_snapshot(
        project_id=project.id,
        ontology_id=ontology.id,
        snapshot=ontology.model_json or {},
        validate_predicates=False,
    )

    config = dict(project.config or {})
    config.update(
        {
            "industry_template_id": industry.id,
            "industry_template_name": industry.name,
            "industry_template_usage": "initialized_editable_draft",
        }
    )
    project.config = config
    return ontology


async def ensure_project_template_ontology(
    db: AsyncSession,
    *,
    project: Project,
    current_user: User,
    industry: ModelIndustry | None = None,
) -> tuple[OntologyModel | None, bool]:
    """Create one editable template draft when the project has no ontology."""
    if project is None:
        return None, False

    locked_project = await db.scalar(
        select(Project).where(Project.id == project.id).with_for_update()
    )
    if locked_project is None:
        return None, False

    existing = await db.scalar(
        select(OntologyModel)
        .where(OntologyModel.project_id == locked_project.id)
        .order_by(OntologyModel.updated_at.desc(), OntologyModel.id.desc())
        .limit(1)
    )
    if existing is not None:
        return existing, False

    active_industry = industry
    if active_industry is None and locked_project.industry_template_id:
        active_industry = await db.scalar(
            select(ModelIndustry).where(ModelIndustry.id == locked_project.industry_template_id)
        )
    if active_industry is None:
        return None, False

    ontology = await _materialize_template_ontology(
        db,
        project=locked_project,
        industry=active_industry,
        current_user=current_user,
    )
    return ontology, True
