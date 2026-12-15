"""Read boundaries shared by current-model consumers. No source rows or release blobs."""
from sqlalchemy import func, select

from app.models import OntologyEntity, OntologyModel, OntologyModelingReport, OntologyVersion


def latest_rollback(project_id: int, ontology_id: int):
    return (select(func.max(OntologyVersion.published_at))
            .join(OntologyModel, OntologyModel.id == OntologyVersion.ontology_id)
            .where(OntologyModel.project_id == project_id,
                   OntologyVersion.ontology_id == ontology_id,
                   OntologyVersion.release_kind == "checkpoint",
                   OntologyVersion.change_details["snapshot_type"].as_string() == "rollback_checkpoint"))


def current_evidence_predicate(project_id: int, ontology_id: int):
    from app.models import OntologyModelingEvidenceAnalysis
    created = OntologyModelingEvidenceAnalysis.created_at
    cutoff = latest_rollback(project_id, ontology_id).scalar_subquery()
    return created >= func.coalesce(cutoff, created)


def current_report_predicate(project_id: int, ontology_id: int):
    # Retouching a historical section after restore must not make it current.
    cutoff = latest_rollback(project_id, ontology_id).scalar_subquery()
    return OntologyModelingReport.created_at >= func.coalesce(cutoff, OntologyModelingReport.created_at)


async def working_copy_context(db, project_id: int, ontology_id: int):
    """One bounded read. Window count is the total, not the preview length."""
    rows = (await db.execute(
        select(OntologyModel.version, OntologyModel.status, OntologyModel.updated_at,
               OntologyEntity.entity_key, OntologyEntity.name_zh,
               func.count(OntologyEntity.id).over().label("entity_count"))
        .select_from(OntologyModel)
        .outerjoin(OntologyEntity, (OntologyEntity.ontology_id == OntologyModel.id)
                   & (OntologyEntity.project_id == OntologyModel.project_id))
        .where(OntologyModel.project_id == project_id, OntologyModel.id == ontology_id)
        .order_by(OntologyEntity.entity_key).limit(8)
    )).all()
    if not rows:
        return None
    first = rows[0]
    facts = {"project_id": project_id, "ontology_id": ontology_id, "version": first.version,
             "status": first.status, "as_of_model_update": first.updated_at.isoformat() + "Z" if first.updated_at else None}
    if first.entity_count:
        facts.update(object_count=first.entity_count,
                     object_preview=[{"key": row.entity_key[:80], "name": row.name_zh[:80]} for row in rows])
    else:
        # An older JSON-only ontology has no structured rows. Zero rows alone
        # is not proof of an empty canvas; leave its count to the state reader.
        facts["object_count_unverified"] = True
    return facts
