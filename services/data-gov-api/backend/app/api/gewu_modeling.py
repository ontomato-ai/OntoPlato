"""Narrow platform integration: reuse DataGov permissions and modeling services."""
import logging
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.platform_bridge import PROVIDER, _assert_platform_member, _secret
from app.gewu_operations import operation_key
from app.database import get_db
from app.models import DataSource, ExternalIdentity, OntologyModel, Project, ProjectMember, User
from app.services.authz.project_access import verify_project_access
from app.gewu_operations import Context, Generate, ReadComposition, ReadLayout, ReadMappings, ReadOntologyModel, Save, Source, execute_draft, isolation_for, verify_operation
from app.gewu_session import execute_session

router = APIRouter()
logger = logging.getLogger(__name__)


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assertion: str = Field(min_length=1, max_length=710000)


async def read_context(db, project, user):
    from app.api.auth import get_permission_snapshot
    from app.api.data_access.core_routes.modeling_scope import get_modeling_scope
    from app.api.data_access.schema import fetch_table_schemas
    from services.datasource_catalog import filter_catalog_datasources

    pid = project.id
    models = select(OntologyModel).where(OntologyModel.project_id == pid)
    pointer = (project.config or {}).get("active_ontology_id")
    if pointer is not None:
        if not str(pointer).isdigit():
            raise HTTPException(409, "Invalid active ontology")
        models = models.where(OntologyModel.id == int(pointer))
    choices = (await db.scalars(models.limit(2))).all()
    model = choices[0] if len(choices) == 1 else None
    if not model or model.project_id != pid:
        raise HTTPException(409, "No active ontology")
    rows = (await db.scalars(select(DataSource).where(DataSource.project_id == pid).order_by(DataSource.id))).all()
    sources = []
    for source in filter_catalog_datasources(rows, include_hidden=False):
        schema = (await fetch_table_schemas(pid, source.id, user, db)).data
        # Do not return connector configuration, user credentials or sample records.
        sources.append(dict(id=source.id, name=source.name, type=source.type,
                            tables=schema.get("tables", []),
                            relationshipFacts=schema.get("source_relationship_facts", [])))
    scope = (await get_modeling_scope(pid, None, user, db)).data
    permission = (await get_permission_snapshot(user, db)).model_dump()
    codes = permission.get("project_permissions") or {}
    return {
        "projectId": pid, "projectName": project.name, "ontologyId": model.id,
        "sources": sources, "modelingScope": dict(scope, loaded=True),
        "permissions": {"current_user": {"is_superuser": user.is_superuser},
                        "project_permissions": {str(pid): codes.get(str(pid), codes.get(pid, []))}},
    }


@router.post("/modeling")
async def modeling(envelope: Envelope, db: AsyncSession = Depends(get_db)):
    claims = verify_operation(envelope.assertion, operation_key(_secret()))
    op = claims.input
    policy = isolation_for(claims, os.getenv("GEWU_ISOLATED_SCOPE", ""))
    await _assert_platform_member(claims.domain, claims.user, exact_id=True)
    if not isinstance(op, (Save, Generate)):
        await db.execute(text("SET TRANSACTION READ ONLY"))
    query = (
        select(User, Project).select_from(User).join(ExternalIdentity, ExternalIdentity.local_user_id == User.id)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .join(Project, ProjectMember.project_id == Project.id)
        .where(ExternalIdentity.provider == PROVIDER,
               ExternalIdentity.external_user_id == f"{claims.domain}:{claims.user}",
               User.is_active.is_(True), User.status == "active", Project.status == "active",
               Project.config.op("->>")("platform_domain_id") == claims.domain)
    )
    if policy:
        query = query.where(Project.id == policy.project_id)
    elif not isinstance(op, Context):
        query = query.where(Project.id == op.project_id)
    members = (await db.execute(query)).all()
    if not members:
        raise HTTPException(403, "Project membership required")
    if len(members) > 1:
        members = [(u, p) for u, p in members if (p.config or {}).get("platform_primary") is True]
    if len(members) != 1:
        raise HTTPException(409, "Ambiguous project")
    user, project = members[0]
    await verify_project_access(project.id, user, db)
    if policy:
        from app.api.ontology._common import _ensure_global_ontology_edit
        from services.modeling_operation_feedback import lock_modeling_write
        if isinstance(op, (Save, Generate)):
            await _ensure_global_ontology_edit(db, user, project.id)
            await lock_modeling_write(db, project.id, policy.ontology_id)
            await db.refresh(project)
        inventory = set((await db.scalars(select(DataSource.id).where(DataSource.project_id == project.id))).all())
        models = (await db.execute(select(OntologyModel.id, OntologyModel.status).where(
            OntologyModel.project_id == project.id))).all()
        config = project.config or {}
        if (config.get("platform_primary") is not False or config.get("platform_domain_id") != claims.domain
                or project.status != "active" or config.get("active_ontology_id") != policy.ontology_id
                or models != [(policy.ontology_id, "draft")] or inventory != set(policy.datasource_ids)):
            raise HTTPException(409, "Isolated project inventory mismatch")
        if claims.execution:
            data = await execute_session(db, claims, policy, user.id)
            logger.info("Session operation=%s request=%s run=%s actor=%s project=%s ontology=%s revision=%s",
                        op.operation, claims.request_id, claims.execution.run_id, user.id, policy.project_id,
                        policy.ontology_id, data.get("revision"))
            return {"operation": op.operation, "data": data}
    if isinstance(op, Context):
        data = await read_context(db, project, user)
        return {"operation": op.operation, "data": dict(data, sessionDrafts=bool(policy))}
    if isinstance(op, (ReadOntologyModel, ReadMappings)):
        from services.ontology_repository import OntologyRepository

        repo = OntologyRepository(db)
        if isinstance(op, ReadOntologyModel):
            from services.ontology_snapshot_service import OntologySnapshotService
            model = await db.scalar(select(OntologyModel).where(
                OntologyModel.project_id == op.project_id, OntologyModel.id == op.ontology_id
            ))
            if not model:
                raise HTTPException(403, "Ontology access denied")
            snapshot = await OntologySnapshotService(repo).export_snapshot(
                project_id=op.project_id, ontology_id=op.ontology_id,
                prepare_legacy=False, validate_relationships=False,
            )
            result = dict(project_id=op.project_id, id=model.id, model_json=snapshot,
                          version=model.version, status=model.status, updated_at=model.updated_at)
        else:
            if not await db.scalar(select(OntologyModel.id).where(
                OntologyModel.project_id == op.project_id, OntologyModel.id == op.ontology_id
            )):
                raise HTTPException(403, "Ontology access denied")
            result = await repo.list_field_mappings(
                project_id=op.project_id, ontology_id=op.ontology_id, prepare_legacy=False,
            )
        return {"operation": op.operation, "data": result}
    if not await db.scalar(select(OntologyModel.id).where(
        OntologyModel.project_id == op.project_id, OntologyModel.id == op.ontology_id
    )):
        raise HTTPException(403, "Ontology access denied")
    if isinstance(op, (ReadLayout, ReadComposition)):
        from app.api.ontology.core import get_ontology_layout, list_composition_drafts
        handler = get_ontology_layout if isinstance(op, ReadLayout) else list_composition_drafts
        result = (await handler(**op.model_dump(exclude={"operation"}), current_user=user, db=db)).data
    elif isinstance(op, Source):
        from services.direct_mapping_proposal import generate_direct_mapping_proposal
        from services.manual_modeling_draft import build_manual_modeling_draft

        if not await db.scalar(select(DataSource.id).where(
            DataSource.project_id == op.project_id, DataSource.id == op.datasource_id
        )):
            raise HTTPException(403, "Data source access denied")
        args = op.model_dump(exclude={"operation"})
        if op.operation == "manual_modeling_draft":
            result = await build_manual_modeling_draft(db, **args)
        else:
            result = await generate_direct_mapping_proposal(db, **args, include_expected_match=False)
    else:
        from services import ontology_modeling_draft
        from services.modeling_operation_feedback import lock_modeling_write

        actor = user.id
        result = await execute_draft(db, op, actor, service=ontology_modeling_draft, lock=lock_modeling_write)
        if isinstance(op, Save):
            logger.info("Draft saved request=%s actor=%s project=%s ontology=%s revision=%s",
                        claims.request_id, actor, op.project_id, op.ontology_id, result["draft"]["revision"])
    return {"operation": op.operation, "data": result}
