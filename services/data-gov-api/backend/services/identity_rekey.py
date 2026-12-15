"""Create and inspect a rekey plan against one repeatable-read source snapshot."""

from __future__ import annotations

import hashlib
import json
from sqlalchemy import delete, func, insert, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import AsyncSessionLocal
from app.exceptions import ConflictException
from app.models import (
    DataSource,
    DatasourceRow,
    IdentityMigration,
    IdentityMigrationRow,
    OntologyRevision,
    OntologyVersion,
)
from app.services.ontology_mapping.support import _render_identity_expression
from app.time_utils import utc_now
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.object_identity_stability import (
    identity_contract_changes,
    identity_contract_snapshot,
)
from services.typed_values import decode_persisted_row


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def changes(old, new):
    return [
        i for i in identity_contract_changes(old, new) if i["blocks_data_sync"]
    ]


async def transition_baseline(db, ontology_id, marker=None):
    """Resolve approved identity generations across model-only releases, including late approvals."""
    from types import SimpleNamespace
    from services.ontology_version_service import OntologyVersionService

    if marker:
        version = await db.get(OntologyVersion, marker["baseline_version_id"])
    else:
        version = await OntologyVersionService(db).get_latest_published_release(ontology_id=ontology_id)
        if version is None:
            return None
    path, visited = [], set()
    while True:
        if not version or version.ontology_id != ontology_id or version.release_kind != "published" or version.id in visited:
            raise ConflictException("身份变更的历史基线不可用，请核对版本记录。")
        visited.add(version.id)
        predecessor = (version.change_details or {}).get("identity_transition")
        if not predecessor:
            break
        path.append(version)
        version = await db.get(OntologyVersion, predecessor["baseline_version_id"])
    baseline = version
    for released in reversed(path):
        revision = await db.get(OntologyRevision, released.semantic_revision_id) if released.semantic_revision_id else None
        if revision and revision.ontology_id == ontology_id:
            jobs, pending, generation = await identity_release_binding(
                db, revision.project_id, ontology_id, baseline, revision.id, released.model_snapshot)
            if not pending:
                baseline = SimpleNamespace(id=released.id, ontology_id=ontology_id, version=released.version,
                                           model_snapshot=released.model_snapshot, change_details={
                                               "identity_alias_jobs": jobs, "identity_rebuild_namespace": generation})
    return baseline


async def frozen_transition_marker(db, ontology_id, frozen, version_id=None):
    marker = frozen.get("identity_transition")
    if not marker and version_id:
        version = await db.get(OntologyVersion, version_id)
        if version and version.ontology_id == ontology_id:
            marker = (version.change_details or {}).get("identity_transition")
    return marker


async def execution_identity_binding(db, project_id, ontology_id, revision_id, snapshot, frozen, version_id=None):
    """Resolve an explicitly authorized transition only when a consumer activates a version."""
    marker = await frozen_transition_marker(db, ontology_id, frozen, version_id)
    if not marker:
        return frozen.get("identity_alias_jobs") or [], frozen.get("identity_rebuild_namespace")
    baseline = await transition_baseline(db, ontology_id, marker)
    jobs, pending, generation = await identity_release_binding(db, project_id, ontology_id, baseline, revision_id, snapshot)
    if pending:
        raise ConflictException({
            "code": "identity_transition_required", "baseline_version": baseline.version,
            "message": "本体版本已保存。使用新身份写入目标或导出实例前，请先确认保留历史 ID 或全量重建。",
            "entities": [item["target"] for item in pending],
        })
    return jobs, generation


async def source_refs(db, project_id, issues):
    ids = {
        int(spec["datasource_id"])
        for i in issues
        for spec in i["details"].values()
        if spec and str(spec.get("datasource_id") or "").isdigit()
    }
    rows = (
        await db.execute(
            select(
                DataSource.id,
                DataSource.type,
                DataSource.current_data_revision_id,
                DataSource.current_schema_snapshot_id,
                DataSource.accepted_schema_snapshot_id,
                DataSource.updated_at,
            ).where(DataSource.project_id == project_id, DataSource.id.in_(ids))
        )
    ).all()
    return {
        str(r.id): [
            r.type,
            r.current_data_revision_id,
            r.current_schema_snapshot_id,
            r.accepted_schema_snapshot_id,
            str(r.updated_at),
        ]
        for r in rows
    }


def fingerprint(project_id, ontology_id, base_id, revision_id, sources):
    return digest(
        json.dumps(
            [project_id, ontology_id, base_id, revision_id, sources], sort_keys=True
        )
    )


async def reserve(db, candidate, actor_id):
    marker = await frozen_transition_marker(db, candidate.ontology_id, getattr(candidate, "publication_plan", None) or {},
                                          getattr(candidate, "ontology_version_id", None))
    previous = await transition_baseline(db, candidate.ontology_id, marker)
    revision = await db.get(OntologyRevision, candidate.semantic_revision_id)
    if (
        not previous
        or not revision
        or revision.project_id != candidate.project_id
        or revision.ontology_id != candidate.ontology_id
    ):
        raise ConflictException("缺少可比较的已发布版本与候选修订。")
    issues = changes(previous.model_snapshot, revision.snapshot)
    if not issues:
        raise ConflictException("该修订没有需要迁移的既有对象身份变更。")
    sources = await source_refs(db, candidate.project_id, issues)
    key = fingerprint(
        candidate.project_id, candidate.ontology_id, previous.id, revision.id, sources
    )
    await db.execute(
        pg_insert(IdentityMigration)
        .values(
            project_id=candidate.project_id,
            ontology_id=candidate.ontology_id,
            baseline_id=previous.id,
            revision_id=revision.id,
            fingerprint=key,
            requested_by=actor_id,
            sources=sources,
            status="queued",
            report={},
            updated_at=utc_now(),
        )
        .on_conflict_do_nothing(index_elements=["fingerprint"])
    )
    return await db.scalar(
        select(IdentityMigration).where(IdentityMigration.fingerprint == key)
    )


def relationship_scope(snapshot, entity_keys):
    found = set()
    for rel in (
        snapshot.get("relationship_types")
        or snapshot.get("relationships")
        or snapshot.get("relations")
        or snapshot.get("edges")
        or []
    ):
        if not isinstance(rel, dict):
            continue
        ends = {
            str(rel.get(k) or "")
            for k in (
                "source_entity",
                "target_entity",
                "from",
                "to",
                "source_entity_key",
                "target_entity_key",
                "from_class",
                "to_class",
                "domain",
                "range",
                "source_class",
                "target_class",
                "source",
                "target",
            )
        }
        if ends & entity_keys:
            found.add(
                str(
                    rel.get("relationship_key")
                    or rel.get("edge_name")
                    or rel.get("name")
                    or ""
                )
            )
    return sorted(found - {""})


async def collect_rows(db, sink, job, issue, before, after, page_size=1000):
    old, new = issue["details"]["old"], issue["details"]["new"]
    if not old or not new:
        return "object_boundary_changed"
    # Unknown normalization versions cannot be certified by the current renderer.
    for contract in (old, new):
        custom = set(contract["value_contract"]) - {
            "object_id_algorithm",
            "identity_value_contract",
        }
        if custom or contract["value_contract"].get("object_id_algorithm") not in (
            None,
            "object_id_v2",
        ):
            return "unsupported_identity_semantics"
        if contract["value_contract"].get("identity_value_contract") not in (None, "typed-numeric/v2"):
            return "unsupported_identity_semantics"
        if not contract["id_expression"] or not contract["source_key_fields"]:
            return "source_snapshot_required"
    ds, table = old["datasource_id"], old["primary_source_table"]
    if (
        not ds
        or not table
        or ds != new["datasource_id"]
        or table != new["primary_source_table"]
    ):
        return "source_row_correspondence_required"
    if any(
        len(c["source_key_mappings"]) > 1
        or c["row_policy"] != "per_row"
        or c["value_bindings"]
        for c in (old, new)
    ):
        return "materialized_identity_inputs_required"
    from services.identity_source_scan import SNAPSHOT_SOURCES

    kind = (job.sources.get(ds) or [None])[0]
    if kind not in LOCAL_STRUCTURED_SOURCE_TYPES and kind not in SNAPSHOT_SOURCES:
        return "source_snapshot_required"
    old_keys = identity_contract_snapshot(before)
    old_key = next(
        (
            k
            for k, v in old_keys.items()
            if v["object_type_uid"] == old["object_type_uid"]
        ),
        issue["target"],
    )
    if old_key != issue["target"]:
        return "entity_rename_requires_target_mapping"

    async def pages():
        source = await db.scalar(
            select(DataSource).where(
                DataSource.project_id == job.project_id, DataSource.id == int(ds)
            )
        )
        if kind in SNAPSHOT_SOURCES:
            from services.identity_source_scan import open_identity_scan

            fields = list(
                dict.fromkeys(old["source_key_fields"] + new["source_key_fields"])
            )
            position = 0
            async with open_identity_scan(db, source, table, fields) as scan:
                while scan.has_more:
                    rows = await scan.fetch(page_size)
                    yield [(position + idx + 1, row) for idx, row in enumerate(rows)]
                    position += len(rows)
            return
        from services.source_row_scope import resolve_row_scope_from_config

        scope = resolve_row_scope_from_config(source.config)
        async for rows in persisted_pages(db, ds, table, page_size, scope):
            yield rows

    observed = False
    async for rows in pages():
        batch = []
        for row_id, row_data in rows:
            try:
                values = {table: row_data}
                ids = [
                    _render_identity_expression(
                        c["id_expression"],
                        namespace=str(
                            s.get("namespace") or s.get("publish_namespace") or ""
                        ),
                        entity_key=k,
                        row_by_table=values,
                    )
                    for c, s, k in (
                        (old, before, old_key),
                        (new, after, issue["target"]),
                    )
                ]
            except (TypeError, ValueError):
                ids = [None, None]
            old_id, new_id = ids
            batch.append(
                dict(
                    migration_id=job.id,
                    entity=issue["target"],
                    source_row_id=row_id,
                    old_id=old_id,
                    new_id=new_id,
                    old_hash=digest(old_id) if old_id else None,
                    new_hash=digest(new_id) if new_id else None,
                )
            )
        if batch:
            observed = True
            await sink.execute(insert(IdentityMigrationRow), batch)
            await sink.commit()
    return None if observed else "empty_source_requires_target_reconciliation"


async def persisted_pages(db, ds, table, page_size, scope=None):
    from services.source_row_scope import row_is_kept

    cursor = None
    while True:
        query = select(
            DatasourceRow.id,
            DatasourceRow.row_index,
            DatasourceRow.row_data,
            DatasourceRow.source_row_ref,
        ).where(
            DatasourceRow.datasource_id == int(ds),
            DatasourceRow.table_name == table,
            DatasourceRow.row_state == "active",
        )
        if cursor is not None:
            query = query.where(
                tuple_(DatasourceRow.row_index, DatasourceRow.id) > tuple_(*cursor)
            )
        rows = (
            await db.execute(
                query.order_by(DatasourceRow.row_index, DatasourceRow.id).limit(
                    page_size
                )
            )
        ).all()
        if not rows:
            return
        page = []
        for row in rows:
            try:
                data = decode_persisted_row(row.row_data, row.source_row_ref)
            except (TypeError, ValueError):
                data = {}
            if not scope or row_is_kept(
                data, scope["exclusions"], match_mode=scope["match_mode"]
            ):
                page.append((row.id, data))
        yield page
        cursor = (rows[-1].row_index, rows[-1].id)


async def summarize(db, job_id):
    row = IdentityMigrationRow
    args = (row.migration_id == job_id,)
    counts = (
        (
            await db.execute(
                select(
                    func.count().label("rows"),
                    func.count()
                    .filter((row.old_id == None) | (row.new_id == None))
                    .label("missing"),
                    func.count().filter(row.old_id != row.new_id).label("changed"),
                ).where(*args)
            )
        )
        .mappings()
        .one()
    )
    result = dict(counts)
    for name, left, right in (
        ("splits", row.old_hash, row.new_hash),
        ("merges", row.new_hash, row.old_hash),
    ):
        groups = (
            select(row.entity, left)
            .where(*args, left.is_not(None), right.is_not(None))
            .group_by(row.entity, left)
            .having(func.count(func.distinct(right)) > 1)
        )
        result[name] = await db.scalar(
            select(func.count()).select_from(groups.subquery())
        )
    pairs = (
        select(row.entity, row.old_hash, row.new_hash)
        .where(*args)
        .group_by(row.entity, row.old_hash, row.new_hash)
        .having(func.count() > 1)
    )
    result["duplicate_pairs"] = await db.scalar(
        select(func.count()).select_from(pairs.subquery())
    )
    # Cycles and overlapping images need a reviewed intermediate key, never apply sequentially.
    result["overlaps"] = await db.scalar(
        text("""select count(*) from ontology_identity_migration_rows a where a.migration_id=:id
        and a.old_hash<>a.new_hash and exists(select 1 from ontology_identity_migration_rows b where
        b.migration_id=a.migration_id and b.entity=a.entity and b.old_hash=a.new_hash)"""),
        {"id": job_id},
    )
    return result


async def analyze(job_id):
    async with AsyncSessionLocal() as source, AsyncSessionLocal() as writer:
        await source.connection(
            execution_options={"isolation_level": "REPEATABLE READ"}
        )
        locked = await source.scalar(
            text("select pg_try_advisory_xact_lock(612731,:job)"), {"job": job_id}
        )
        job = await writer.get(IdentityMigration, job_id)
        if not job or not locked or job.status in ("ready", "blocked", "approved", "rebuild_approved"):
            return
        try:
            job.status = "scanning"
            await writer.execute(
                delete(IdentityMigrationRow).where(
                    IdentityMigrationRow.migration_id == job_id
                )
            )
            await writer.commit()
            before = (await source.get(OntologyVersion, job.baseline_id)).model_snapshot
            after = (await source.get(OntologyRevision, job.revision_id)).snapshot
            issues = changes(before, after)
            problems = {}
            if (
                not issues
                or await source_refs(source, job.project_id, issues) != job.sources
            ):
                problems["revision"] = "source_revision_changed"
            else:
                for issue in issues:
                    reason = await collect_rows(
                        source, writer, job, issue, before, after
                    )
                    if reason:
                        problems[issue["target"]] = reason
            totals = await summarize(writer, job.id)
            keys = {i["target"] for i in issues}
            job.report = {
                **totals,
                "unsupported": problems,
                "entities": sorted(keys),
                "relationships": sorted(
                    set(
                        relationship_scope(before, keys)
                        + relationship_scope(after, keys)
                    )
                ),
            }
            job.status = (
                "blocked"
                if problems
                or any(
                    totals[k]
                    for k in (
                        "missing",
                        "splits",
                        "merges",
                        "overlaps",
                        "duplicate_pairs",
                    )
                )
                else "ready"
            )
            await writer.commit()
        except Exception as exc:
            await writer.rollback()
            job = await writer.get(IdentityMigration, job_id)
            job.status = "failed"
            job.report = {"error": type(exc).__name__}
            await writer.commit()
            raise


async def identity_release_binding(
    db, project_id, ontology_id, previous, revision_id, snapshot
):
    """Include only the server's approved plan for this baseline, revision and source epoch."""
    inherited = (
        list((previous.change_details or {}).get("identity_alias_jobs") or [])
        if previous
        else []
    )
    generation = (previous.change_details or {}).get("identity_rebuild_namespace") if previous else None
    blockers = changes(previous.model_snapshot, snapshot) if previous else []
    if not blockers or not revision_id:
        return inherited, blockers, generation
    revision = await db.get(OntologyRevision, revision_id)
    if (
        not revision
        or revision.project_id != project_id
        or revision.ontology_id != ontology_id
        or identity_contract_snapshot(revision.snapshot)
        != identity_contract_snapshot(snapshot)
        or (
            revision.snapshot.get("namespace")
            or revision.snapshot.get("publish_namespace")
        )
        != (snapshot.get("namespace") or snapshot.get("publish_namespace"))
    ):
        return inherited, blockers, generation
    # A rebuild accepts a new physical destination, not a row correspondence. Source-row
    # epochs and the availability of the historic source are deliberately irrelevant.
    from services.ontology_revision_service import content_hash
    rebuild = await db.scalar(select(IdentityMigration).where(
        IdentityMigration.project_id == project_id, IdentityMigration.ontology_id == ontology_id,
        IdentityMigration.baseline_id == previous.id, IdentityMigration.revision_id == revision_id,
        IdentityMigration.status == "rebuild_approved"))
    if rebuild and content_hash(snapshot) == revision.content_hash:
        return [], [], rebuild.report["namespace"]
    refs = await source_refs(db, project_id, blockers)
    key = fingerprint(project_id, ontology_id, previous.id, revision_id, refs)
    approved = await db.scalar(
        select(IdentityMigration.id).where(
            IdentityMigration.fingerprint == key,
            IdentityMigration.status == "approved",
            IdentityMigration.project_id == project_id,
            IdentityMigration.ontology_id == ontology_id,
        )
    )
    return (inherited + [approved], [], generation) if approved else (inherited, blockers, generation)


async def approved_binding(db, project_id, ontology_id, previous, revision_id, snapshot):
    aliases, blockers, _ = await identity_release_binding(db, project_id, ontology_id, previous, revision_id, snapshot)
    return aliases, blockers


async def working_copy_identity_blockers(db, repo, model, entities):
    """Use the publication baseline and the same revision-scoped migration approval as a candidate."""
    from services.ontology_revision_service import content_hash

    previous = await transition_baseline(db, model.id)
    if not previous:
        return None, []
    # Use the same effective rule as candidate serialization, without compiling the graph.
    from services.ontology_identity_compatibility import working_identity_projection

    classes = [{'entity_key': entity.entity_key, 'identity_rule': working_identity_projection(entity)}
               for entity in entities]
    snapshot = {'namespace': model.namespace, 'classes': classes}
    if not entities:
        snapshot = await repo.export_snapshot(project_id=model.project_id, ontology_id=model.id, prepare_legacy=False)
    blockers = changes(previous.model_snapshot, snapshot)
    if blockers:
        scope = (IdentityMigration.project_id == model.project_id, IdentityMigration.ontology_id == model.id,
                 IdentityMigration.baseline_id == previous.id, IdentityMigration.status.in_(("approved", "rebuild_approved")))
        if await db.scalar(select(IdentityMigration.id).where(*scope).limit(1)):
            # An approval for a different semantic revision, even with the same keys, is not reusable.
            full = await repo.export_snapshot(project_id=model.project_id, ontology_id=model.id, prepare_legacy=False)
            revision_id = await db.scalar(select(OntologyRevision.id).where(
                OntologyRevision.project_id == model.project_id, OntologyRevision.ontology_id == model.id,
                OntologyRevision.content_hash == content_hash(full)))
            _, blockers = await approved_binding(db, model.project_id, model.id, previous, revision_id, full)
    return previous.version, blockers


async def resolve_aliases(db, project_id, ontology_id, jobs, pairs):
    """Translate current computed IDs back to the canonical IDs already present in sinks."""
    current = {p: p[1] for p in pairs}
    for job_id in reversed(jobs):
        job = await db.scalar(
            select(IdentityMigration.id).where(
                IdentityMigration.id == job_id,
                IdentityMigration.status == "approved",
                IdentityMigration.project_id == project_id,
                IdentityMigration.ontology_id == ontology_id,
            )
        )
        if not job:
            raise ConflictException("身份迁移绑定失效，请重新核查发布版本。")
        hashes = {digest(v) for v in current.values()}
        Row = IdentityMigrationRow
        where = (
            Row.migration_id == job_id,
            Row.entity.in_({k for k, _ in current}),
            Row.old_hash != Row.new_hash,
        )
        rows = (
            await db.execute(
                select(Row.entity, Row.new_id, Row.old_id).where(
                    *where, Row.new_hash.in_(hashes)
                )
            )
        ).all()
        mapping = {(k, n): o for k, n, o in rows}
        reserved = set(
            (
                await db.execute(
                    select(Row.entity, Row.old_id).where(
                        *where, Row.old_hash.in_(hashes)
                    )
                )
            ).all()
        )
        for pair, value in current.items():
            if (pair[0], value) in reserved and (pair[0], value) not in mapping:
                raise ConflictException("新身份值与历史保留 ID 冲突，请核查来源身份。")
            current[pair] = mapping.get((pair[0], value), value)
    return current
