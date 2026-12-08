"""Read the persisted QualityRun evidence for sources referenced by this ontology."""

from __future__ import annotations

from sqlalchemy import select
from app.models import DataSource, OntologyFieldMapping
from app.models.quality_execution import QualityMetric, QualityRun
from services.quality_execution.run_service import resolve_quality_revisions


async def source_profiles(db, project_id, ontology_id):
    ids = (
        await db.scalars(
            select(OntologyFieldMapping.datasource_id)
            .join(DataSource, DataSource.id == OntologyFieldMapping.datasource_id)
            .where(
                OntologyFieldMapping.ontology_id == ontology_id,
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.scope_suppressed.is_(False),
                DataSource.project_id == project_id,
            )
            .distinct()
            .order_by(OntologyFieldMapping.datasource_id)
        )
    ).all()
    profiles = []
    for datasource_id in ids:
        source, schema = await resolve_quality_revisions(
            db, project_id=project_id, datasource_id=datasource_id
        )
        run = (
            await db.execute(
                select(
                    QualityRun.run_id,
                    QualityRun.scan_scope,
                    QualityRun.status,
                    QualityRun.completed_at,
                )
                .where(
                    QualityRun.project_id == project_id,
                    QualityRun.datasource_id == datasource_id,
                    QualityRun.source_revision == source,
                    QualityRun.schema_revision == schema,
                    QualityRun.status.in_(["completed", "partial"]),
                )
                .order_by(QualityRun.completed_at.desc(), QualityRun.id.desc())
                .limit(1)
            )
        ).one_or_none()
        item = {
            "datasource_id": datasource_id,
            "source_revision": source,
            "schema_revision": schema,
            "status": "needs_assessment",
            "metrics": [],
        }
        if run:
            metrics = (
                (
                    await db.execute(
                        select(
                            QualityMetric.check_key,
                            QualityMetric.status,
                            QualityMetric.scan_scope,
                            QualityMetric.denominator,
                            QualityMetric.affected_count,
                        )
                        .where(QualityMetric.run_id == run.run_id)
                        .order_by(QualityMetric.id)
                    )
                )
                .mappings()
                .all()
            )
            item.update(
                run_id=run.run_id,
                status=run.status,
                requested_scope=run.scan_scope,
                measured_at=run.completed_at.isoformat() if run.completed_at else None,
                metrics=[dict(row) for row in metrics],
            )
        profiles.append(item)
    return profiles
