"""Bind observations to project-owned source metadata without re-sampling on release."""

from sqlalchemy import or_, select

from app.models import DataSource, TableSchema
from services.sample_evidence import digest


def descriptor(ds, table):
    def stamp(obj):
        return str(
            getattr(obj, "updated_at", None) or getattr(obj, "created_at", None) or ""
        )

    return {
        "datasource_id": int(ds.id),
        "table_name": table.table_name,
        "table_ref": getattr(table, "table_ref", None),
        "schema_name": getattr(table, "schema_name", None),
        "schema_hash": digest(
            {"columns": table.columns, "pk": getattr(table, "primary_key", None)}
        ),
        "source_revision": getattr(ds, "current_data_revision_id", None),
        "source_rows": getattr(table, "row_count", None),
        "metadata_revision": stamp(ds),
        "schema_revision": stamp(table),
    }


async def descriptors(db, project_id, refs):
    ids = {
        r.get("datasource_id")
        for r in refs
        if isinstance(r, dict) and r.get("datasource_id")
    }
    names = {
        r.get("table_ref") or r.get("table_name") for r in refs if isinstance(r, dict)
    }
    if not ids or not names or None in names or not all(isinstance(r, dict) and r.get("datasource_id") for r in refs):
        return []
    rows = (
        await db.execute(
            select(DataSource, TableSchema)
            .join(TableSchema, TableSchema.data_source_id == DataSource.id)
            .where(
                DataSource.project_id == project_id,
                DataSource.id.in_(ids),
                or_(
                    TableSchema.table_name.in_(names), TableSchema.table_ref.in_(names)
                ),
            )
        )
    ).all()
    found = {}
    for ref in refs:
        matches = [
            (ds, t)
            for ds, t in rows
            if str(ds.id) == str(ref.get("datasource_id"))
            and (ref.get("table_ref") or ref.get("table_name"))
            in (t.table_name, t.table_ref)
            and (not ref.get("schema_name") or t.schema_name == ref["schema_name"])
        ]
        if len(matches) != 1:
            return []  # unresolved bindings must not acquire a revision by guessing
        ds, table = matches[0]
        found[(ds.id, table.id)] = descriptor(ds, table)
    return [found[key] for key in sorted(found)]


async def scope_is_current(db, project_id, sources, cache):
    if not sources:
        return False
    key = digest(sources)
    if key not in cache:
        current = await descriptors(db, project_id, sources)
        # 多个关系角色可以引用同一个物理表。角色归属由关系规则校验，
        # 此处只比较物理来源快照，忽略完全相同的重复描述。
        cache[key] = bool(current) and {digest(item) for item in current} == {
            digest(item) for item in sources
        }
    return cache[key]


async def freeze_mapping_observation(db, project_id, version_id, summary, cache):
    """Do not execute a rule or sample again while assembling a release."""
    from services.sample_evidence import mapping_evidence_current

    observed = summary.get("sample_evidence") if isinstance(summary, dict) else None
    if not observed:
        return summary  # legacy passes are rejected by the wire verifier
    if not mapping_evidence_current(summary, version_id):
        if summary.get("status") in {"failed", "error"} or summary.get("reason") in {
            "source_binding_broken",
            "sample_read_failed",
        }:
            return summary  # keep a genuine execution/binding failure visible
        return {**summary, "status": "stale", "reason": "source_evidence_unbound"}
    if await scope_is_current(db, project_id, observed["sources"], cache):
        return summary
    return {**summary, "status": "stale", "reason": "source_revision_changed"}


class _ReadProjection:
    """Override current-view status without dirtying an immutable ORM record."""

    def __init__(self, row, **changes):
        self.row = row
        self.__dict__.update(changes)

    def __getattr__(self, name):
        return getattr(self.row, name)


async def current_validation_runs(db, project_id, runs):
    cache, latest = {}, {}
    for run in runs:  # callers order newest first
        if run.rule_version_id in latest or run.run_type != "dry_run":
            continue
        summary = await freeze_mapping_observation(
            db, project_id, run.rule_version_id, run.summary or {}, cache
        )
        latest[run.rule_version_id] = (
            _ReadProjection(run, summary=summary, status=summary["status"])
            if summary.get("status") == "stale"
            else run
        )
    return list(latest.values())


async def current_relationships(db, project_id, rows):
    from services.sample_evidence import valid_observation
    from services.relationship_validation_jobs import current_source_audits

    rows = list(rows)
    full_audits = await current_source_audits(db, project_id, rows)
    cache, result = {}, []
    for row in rows:
        refs = getattr(row, "evidence_refs", None) or []
        audit = next(
            (
                r
                for r in reversed(refs)
                if isinstance(r, dict)
                and r.get("evidence_type") == "relationship_source_validation"
            ),
            None,
        )
        if audit:
            e = audit.get("sample_evidence")
            if not valid_observation(e, "relationship") or not await scope_is_current(
                db, project_id, e["sources"], cache
            ):
                row = _ReadProjection(
                    row,
                    materialization_status="stale",
                    evidence_refs=[
                        r
                        for r in refs
                        if not (
                            isinstance(r, dict)
                            and r.get("evidence_type")
                            == "relationship_source_validation"
                        )
                    ],
                )
        if getattr(row, 'id', None) in full_audits:
            row = _ReadProjection(row, source_cardinality_assessment=full_audits[row.id])
        result.append(row)
    return result
