"""目标项目活动本体显式指针，新增导入模型不隐式抢占已有模型。"""
from sqlalchemy import select
from app.models import Project, OntologyModel


async def resolve_active_ontology(db, project_id: int):
    project = await db.get(Project, int(project_id))
    active = (project.config or {}).get('active_ontology_id') if project else None
    if active:
        model = await db.scalar(select(OntologyModel).where(OntologyModel.project_id == int(project_id), OntologyModel.id == int(active)))
        if model is not None:
            return model
    result = await db.execute(select(OntologyModel).where(OntologyModel.project_id == int(project_id))
                              .order_by(OntologyModel.updated_at.desc(), OntologyModel.id.desc()).limit(1))
    return result.scalar_one_or_none()


async def preserve_active_before_import(db, project):
    model = await resolve_active_ontology(db, int(project.id))
    if model is not None:
        project.config = {**dict(project.config or {}), 'active_ontology_id': int(model.id)}
    return model
