"""关系检查的共享队列、版本围栏与持久回执。"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import or_, select, update

from app.database import AsyncSessionLocal
from app.models import (
    DataSource, OntologyAttribute, OntologyEntity, OntologyFieldMapping, OntologyModel,
    OntologyRelationship, RelationshipBridgeDeclaration, RelationshipValidationJob, TableSchema,
)
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
from app.models.ontology_modeling_scope import OntologyModelingScopeState
from app.time_utils import utc_now
from services.sample_evidence import digest
from services.relationship_validation_evidence import cardinality_assessment

logger = logging.getLogger(__name__)
ACTIVE = frozenset({'queued', 'running'})
RUN_TIMEOUT = 100
# 超过任务硬时限后，仍标记运行的任务才可由调度器收敛。
RUN_LEASE = timedelta(seconds=180)
DISPATCH_GRACE = timedelta(seconds=30)
REVIEW_INTERVAL = timedelta(minutes=10)


def _relation_query(project_id, ontology_id):
    return select(OntologyRelationship).where(
        OntologyRelationship.project_id == project_id,
        OntologyRelationship.ontology_id == ontology_id,
    ).execution_options(populate_existing=True)


async def _current_job(db, row_id, check_scope="sample"):
    return await db.scalar(select(RelationshipValidationJob).where(
        RelationshipValidationJob.relationship_id == row_id,
        RelationshipValidationJob.check_scope == check_scope,
    ).order_by(RelationshipValidationJob.id.desc()).limit(1).execution_options(populate_existing=True))


def _retryable(status, result):
    return status in {'stale', 'failed'} or (
        status == 'completed' and (result or {}).get('materialization_status') not in {'validated', 'not_required', 'deferred'}
    )


def _iso(timestamp):
    return timestamp.isoformat(timespec='milliseconds') + 'Z' if timestamp is not None else None


def _projection(job, key, *, stale=False):
    status = 'stale' if stale else job.status
    reason = 'inputs_changed' if stale else job.reason
    result = None if stale else job.result
    return {
        'id': job.id, 'relationship_key': key, 'status': status, 'check_scope': getattr(job, 'check_scope', 'sample'),
        'result': result, 'reason': reason, 'error': reason if status == 'failed' else None,
        'cardinality_assessment': cardinality_assessment(result or {}, scope=getattr(job, "check_scope", "sample"), job_status=status),
        'retryable': _retryable(status, result), 'attempt': job.attempt,
        'created_at': _iso(job.created_at), 'updated_at': _iso(job.updated_at),
        'started_at': _iso(job.started_at), 'finished_at': _iso(job.finished_at),
    }


async def _fingerprints(db, row):
    """读取权威元数据和修订指针，避免把采样行、配置或凭据留在任务记录。"""
    ids = [row.source_entity_id, row.target_entity_id]
    entities = (await db.execute(select(
        OntologyEntity.id, OntologyEntity.entity_key, OntologyEntity.source_refs,
    ).where(OntologyEntity.project_id == row.project_id, OntologyEntity.ontology_id == row.ontology_id,
            OntologyEntity.id.in_(ids)).order_by(OntologyEntity.id))).all()
    attrs = (await db.execute(select(
        OntologyAttribute.id, OntologyAttribute.entity_id, OntologyAttribute.attr_key,
        OntologyAttribute.data_type, OntologyAttribute.enabled, OntologyAttribute.generation_spec,
    ).where(OntologyAttribute.ontology_id == row.ontology_id,
            OntologyAttribute.entity_id.in_(ids)).order_by(OntologyAttribute.id))).all()
    mapping_rows = (await db.execute(select(
        OntologyFieldMapping.id, OntologyFieldMapping.mapping_key, OntologyFieldMapping.datasource_id,
        OntologyFieldMapping.table_name, OntologyFieldMapping.field_name, OntologyFieldMapping.entity_id,
        OntologyFieldMapping.attribute_id, OntologyFieldMapping.mapping_type, OntologyFieldMapping.status,
        OntologyFieldMapping.scope_suppressed, OntologyFieldMapping.raw_payload,
    ).where(OntologyFieldMapping.project_id == row.project_id, OntologyFieldMapping.ontology_id == row.ontology_id,
            or_(OntologyFieldMapping.entity_id.in_(ids), OntologyFieldMapping.entity_id.is_(None)))
      .order_by(OntologyFieldMapping.id))).all()
    mapping_keys = {m.mapping_key for m in mapping_rows if m.mapping_key}
    versions = []
    if mapping_keys:
        versions = (await db.execute(select(
            OntologyMappingRuleVersion.mapping_definition_id, OntologyMappingRuleVersion.id,
            OntologyMappingRuleVersion.status, OntologyMappingRuleVersion.ir_snapshot,
        ).where(OntologyMappingRuleVersion.project_id == row.project_id,
                OntologyMappingRuleVersion.ontology_id == row.ontology_id,
                OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_keys))
          .distinct(OntologyMappingRuleVersion.mapping_definition_id)
          .order_by(OntologyMappingRuleVersion.mapping_definition_id,
                    OntologyMappingRuleVersion.version_no.desc(), OntologyMappingRuleVersion.id.desc()))).all()
    declaration = await db.scalar(select(RelationshipBridgeDeclaration.declaration).where(
        RelationshipBridgeDeclaration.project_id == row.project_id,
        RelationshipBridgeDeclaration.ontology_id == row.ontology_id,
        RelationshipBridgeDeclaration.relationship_id == row.id,
    ))
    namespace = await db.scalar(select(OntologyModel.namespace).where(
        OntologyModel.id == row.ontology_id, OntologyModel.project_id == row.project_id,
    ))
    # Include homonyms for unbound legacy roles, but avoid copying schemas of unrelated sources.
    from services.ontology_relationship_validation import _join_conditions, _required_fields
    from services.relationship_source_roles import relationship_table_sources
    from services.source_identity import canonical_source_token

    rule = row.relationship_rule or {}
    roles = relationship_table_sources(rule)
    refs = [ref for ref in (row.source_field_refs or []) if isinstance(ref, dict)]
    refs.extend([*roles.values(), rule.get("materialization_driver") or {}])
    projections = rule.get("join_projections")
    for projection in projections.values() if isinstance(projections, dict) else ():
        for step in (projection.get("execution_plan") or []) if isinstance(projection, dict) else ():
            if not isinstance(step, dict) or step.get("type") not in {"lookup_map", "lookup", "dictionary_lookup"}:
                continue
            params = step.get("params") or {}
            if not isinstance(params, dict):
                continue
            lookup = params.get("lookup") or params.get("lookup_map") or {}
            refs.append({**params, **lookup} if isinstance(lookup, dict) else params)
    refs.extend({"datasource_id": m.datasource_id, "table_name": m.table_name}
                for m in mapping_rows if m.entity_id in ids)
    names = set(_required_fields(rule, _join_conditions(rule)))
    names.update(canonical_source_token(ref.get("table_ref") or ref.get("table_name") or ref.get("table")) for ref in refs)
    declared = {}
    for ref in refs:
        token = canonical_source_token(ref.get("table_ref") or ref.get("table_name") or ref.get("table"))
        if token and ref.get("datasource_id"):
            declared.setdefault(token, set()).add(str(ref["datasource_id"]))
    directory = (await db.execute(select(TableSchema.id, DataSource.id, TableSchema.table_name, TableSchema.table_ref)
        .join(DataSource, TableSchema.data_source_id == DataSource.id).where(DataSource.project_id == row.project_id))).all()
    table_ids = [tid for tid, sid, name, ref in directory
                 if any(t and t in names and (t not in declared or str(sid) in declared[t])
                        for t in (canonical_source_token(name), canonical_source_token(ref)))]
    sources = (await db.execute(select(
        DataSource.id, DataSource.type, DataSource.status, DataSource.updated_at,
        DataSource.current_schema_snapshot_id, DataSource.accepted_schema_snapshot_id,
        DataSource.current_data_revision_id, TableSchema.id, TableSchema.schema_name,
        TableSchema.table_name, TableSchema.table_ref, TableSchema.columns, TableSchema.primary_key,
        TableSchema.foreign_keys, TableSchema.semantic_metadata, TableSchema.row_count,
    ).outerjoin(TableSchema, TableSchema.data_source_id == DataSource.id)
      .where(DataSource.project_id == row.project_id, TableSchema.id.in_(table_ids)).order_by(DataSource.id, TableSchema.id))).all()
    rel = digest([row.relationship_key, row.source_entity_id, row.target_entity_id, namespace,
                  row.cardinality, row.direction, row.relationship_definition or {}, row.relationship_mapping or {},
                  row.relationship_rule or {}, row.source_field_refs or [], row.materialization_mode, row.semantic_strength])
    scope_hash = await db.scalar(select(OntologyModelingScopeState.scope_hash).where(
        OntologyModelingScopeState.project_id == row.project_id,
    ))
    mapping = digest([declaration, scope_hash, [tuple(e) for e in entities], [tuple(a) for a in attrs],
                      [tuple(m[:-1]) + ({k: v for k, v in (m.raw_payload or {}).items() if k != 'audit'},)
                       if isinstance(m.raw_payload, dict) else tuple(m) for m in mapping_rows],
                      [tuple(v) for v in versions]])
    return rel, mapping, digest([tuple(s) for s in sources])


def _job_fingerprints(job):
    return job.relationship_fingerprint, job.mapping_fingerprint, job.source_fingerprint


async def get_relationship_validation_job(db, *, project_id: int, ontology_id: int, relationship_key: str, check_scope="sample"):
    row = await db.scalar(_relation_query(project_id, ontology_id).where(
        OntologyRelationship.relationship_key == relationship_key,
    ))
    if row is None:
        return None
    job = await _current_job(db, row.id, check_scope)
    if job is None:
        return None
    stale = job.status != 'stale' and (
        (job.status in ACTIVE and check_scope == "sample" and job.relationship_version != row.updated_at)
        or _job_fingerprints(job) != await _fingerprints(db, row)
    )
    return _projection(job, relationship_key, stale=stale)


async def enqueue_relationship_validation(db, *, project_id: int, ontology_id: int,
                                          relationship_key: str, retry: bool = False, check_scope="sample"):
    """按关系串行去重。由调用方提交，关系与任务记录在同一事务中落库。"""
    await db.flush()
    row = await db.scalar(_relation_query(project_id, ontology_id).where(
        OntologyRelationship.relationship_key == relationship_key,
    ).with_for_update())
    if row is None:
        return None
    binding_refreshed = False
    if row.relationship_definition and check_scope == "sample":
        # 显式检查也可修复已发生漂移的编译产物。后台证据任务只读编译结果。
        from services.object_relationship_service import apply_relationship_compilation, compile_object_relationship
        from services.ontology_repository import OntologyRepository

        compilation = await compile_object_relationship(db, project_id=project_id, ontology_id=ontology_id,
                                                          relationship=row, repository=OntologyRepository(db))
        binding_refreshed = (row.relationship_rule or {}) != (compilation.get('relationship_rule') or {})
        apply_relationship_compilation(row, compilation)
        await db.flush()
    job = await enqueue_saved_relationship_validation(db, row, retry=retry, check_scope=check_scope)
    return {**job, 'binding_refreshed': binding_refreshed}


async def enqueue_saved_relationship_validation(db, row, *, retry=False, check_scope="sample"):
    """写路径已持有关系行锁或刚创建该行。"""
    from services.tasks.relationship_validation_tasks import enqueue_relationship_validation_after_commit

    latest = await _current_job(db, row.id, check_scope)
    fingerprints = await _fingerprints(db, row)
    same_inputs = latest is not None and _job_fingerprints(latest) == fingerprints
    if same_inputs:
        if latest.status in ACTIVE and (check_scope == "source_audit" or latest.relationship_version == row.updated_at):
            return _projection(latest, row.relationship_key)
        if latest.status not in ACTIVE and latest.status != "stale" and not retry:
            return _projection(latest, row.relationship_key)
    if latest is not None:
        latest.review_after = None
    if latest is not None and latest.status in ACTIVE:
        latest.status = 'stale'
        latest.reason = 'inputs_changed'
        latest.finished_at = utc_now()
    job = RelationshipValidationJob(
        relationship_id=row.id, relationship_version=row.updated_at, check_scope=check_scope,
        relationship_fingerprint=fingerprints[0], mapping_fingerprint=fingerprints[1], source_fingerprint=fingerprints[2],
        status='queued', attempt=latest.attempt + 1 if same_inputs else 1,
        review_after=utc_now() + REVIEW_INTERVAL if check_scope == "sample" else None,
    )
    db.add(job)
    await db.flush()
    enqueue_relationship_validation_after_commit(db, project_id=row.project_id, ontology_id=row.ontology_id,
                                                  relationship_ids={job.id})
    return _projection(job, row.relationship_key)


async def _claim(job_id):
    async with AsyncSessionLocal() as db, db.begin():
        job = await db.scalar(select(RelationshipValidationJob).where(
            RelationshipValidationJob.id == job_id,
        ).with_for_update())
        if job is None or job.status != 'queued':
            return False
        job.status = 'running'
        job.started_at = utc_now()
        return job.check_scope or "sample"


async def _run(job_id):
    from services.ontology_repository import OntologyRepository

    async with AsyncSessionLocal() as db, db.begin():
        job = await db.get(RelationshipValidationJob, job_id)
        if job is None or job.status != 'running':
            return {'status': 'stale'}
        row = await db.get(OntologyRelationship, job.relationship_id)
        if row is None:
            return {'status': 'stale'}
        scope = dict(project_id=row.project_id, ontology_id=row.ontology_id)
        key = row.relationship_key
        version = job.relationship_version
        fingerprints = _job_fingerprints(job)

        async def current_for_write():
            # 关系保存与写回统一先锁关系再锁任务。采样期间不持行锁。
            current = await db.scalar(_relation_query(**scope).where(
                OntologyRelationship.id == job.relationship_id,
            ).with_for_update())
            if current is None:
                return False
            await db.refresh(job, with_for_update=True)
            return bool(job.status == 'running' and (job.check_scope == "source_audit" or current.updated_at == version)
                        and _job_fingerprints(job) == await _fingerprints(db, current))

        if (job.check_scope == "sample" and version != row.updated_at) or fingerprints != await _fingerprints(db, row):
            await current_for_write()
            result = {'skipped': 'changed'}
        else:
            result = await OntologyRepository(db).validate_relationship(
                **scope, relationship_id=row.id, evidence_only=True, validation_fence=current_for_write,
                **({"full_source_audit": True} if job.check_scope == "source_audit" else {}),
            )
            if job.check_scope == "source_audit" and not await current_for_write():
                result = {'skipped': 'changed'}
        if job.status != 'running':
            return _projection(job, key)
        job.finished_at = utc_now()
        if not result.get('found') or result.get('skipped') == 'changed':
            job.status = 'stale'
            job.reason = 'inputs_changed'
        else:
            job.status = 'completed'
            job.result = result
            job.reason = (result.get('validation_evidence') or {}).get('reason') or (
                (result.get('validation_evidence') or {}).get('data_condition') or {}).get('reason')
        await db.flush()
        return _projection(job, key)


async def _audit_heartbeat(job_id):
    while True:
        await asyncio.sleep(30)
        async with AsyncSessionLocal() as db, db.begin():
            await db.execute(update(RelationshipValidationJob).where(RelationshipValidationJob.id == job_id,
                RelationshipValidationJob.status == "running").values(updated_at=utc_now()))


async def run_relationship_validation_job(job_id: int):
    scope = await _claim(job_id)
    if not scope:
        return {'status': 'ignored'}
    heartbeat = asyncio.create_task(_audit_heartbeat(job_id)) if scope == "source_audit" else None
    try:
        async with asyncio.timeout(7200 if heartbeat is not None else RUN_TIMEOUT):
            return await _run(job_id)
    except Exception as exc:
        logger.warning('关系检查任务失败 job=%s', job_id, exc_info=True)
        reason = 'timeout' if isinstance(exc, TimeoutError) else 'validation_failed'
        async with AsyncSessionLocal() as db, db.begin():
            job = await db.scalar(select(RelationshipValidationJob).where(
                RelationshipValidationJob.id == job_id,
            ).with_for_update())
            if job is not None and job.status == 'running':
                job.status, job.reason, job.finished_at = 'failed', reason, utc_now()
        return {'status': 'failed', 'reason': reason}
    finally:
        if heartbeat is not None:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)


async def recover_relationship_validation_jobs():
    """找回提交后未投递的任务，收敛已失联的运行任务。"""
    now = utc_now()
    async with AsyncSessionLocal() as db, db.begin():
        abandoned = (await db.scalars(select(RelationshipValidationJob).where(
            RelationshipValidationJob.status == 'running', or_(
                (RelationshipValidationJob.check_scope == 'source_audit') & (RelationshipValidationJob.updated_at < now - RUN_LEASE),
                (RelationshipValidationJob.check_scope == 'sample') & (RelationshipValidationJob.started_at < now - RUN_LEASE)),
        ).order_by(RelationshipValidationJob.started_at).limit(200).with_for_update(skip_locked=True))).all()
        for job in abandoned:
            job.status, job.reason, job.finished_at = 'failed', 'worker_lost', now
        return list((await db.scalars(select(RelationshipValidationJob.id).where(
            RelationshipValidationJob.status == 'queued',
            RelationshipValidationJob.updated_at < now - DISPATCH_GRACE,
        ).order_by(RelationshipValidationJob.id).limit(200))).all())


async def review_relationship_inputs(db, *, now=None, limit=24):
    """Bounded metadata checks. Recompile and schedule only changed dependencies or expired live samples."""
    now = now or utc_now()
    due = (await db.execute(select(OntologyRelationship, RelationshipValidationJob)
        .join(RelationshipValidationJob, RelationshipValidationJob.relationship_id == OntologyRelationship.id)
        .where(RelationshipValidationJob.review_after <= now)
        .order_by(RelationshipValidationJob.review_after, RelationshipValidationJob.id)
        .limit(limit).with_for_update(of=OntologyRelationship, skip_locked=True))).all()
    for row, job in due:
        if row.materialization_mode != "source_backed":
            job.review_after = None
            continue
        latest = await _current_job(db, row.id)
        if latest is None or latest.id != job.id:
            job.review_after = None
            continue
        job.review_after = now + REVIEW_INTERVAL
        if latest.status in ACTIVE:
            continue
        observed = ((job.result or {}).get("validation_evidence") or {}).get("sample_evidence") or {}
        live_window_expired = (job.finished_at is not None and job.finished_at < now - timedelta(days=1)
            and any(source.get("source_revision") is None for source in observed.get("sources") or []))
        if (job.status == "stale" or live_window_expired
                or _job_fingerprints(job) != await _fingerprints(db, row)):
            await enqueue_relationship_validation(db, project_id=row.project_id, ontology_id=row.ontology_id,
                relationship_key=row.relationship_key, retry=live_window_expired)
    return len(due)


async def review_saved_relationships():
    async with AsyncSessionLocal() as db, db.begin():
        return await review_relationship_inputs(db)


async def current_source_audits(db, project_id, rows):
    """Only explicitly requested full audits have receipts. Do not read sources on a view or publish request."""
    by_id = {row.id: row for row in rows if getattr(row, 'id', None)}
    if not by_id:
        return {}
    jobs = (await db.scalars(select(RelationshipValidationJob)
        .join(OntologyRelationship, OntologyRelationship.id == RelationshipValidationJob.relationship_id)
        .where(OntologyRelationship.project_id == project_id, RelationshipValidationJob.relationship_id.in_(by_id),
               RelationshipValidationJob.check_scope == "source_audit")
        .distinct(RelationshipValidationJob.relationship_id)
        .order_by(RelationshipValidationJob.relationship_id, RelationshipValidationJob.id.desc()))).all()
    assessments = {}
    for job in jobs:
        if job.status != "completed":
            continue
        row = by_id[job.relationship_id]
        stale = _job_fingerprints(job) != await _fingerprints(db, row)
        view = _projection(job, row.relationship_key, stale=stale)
        assessments[row.id] = {**view["cardinality_assessment"], "observed_at": view["finished_at"]}
    return assessments
