"""Derive modeling facts from a bound API resource, never from a live credential."""
from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace

from services.table_identity import resolve_table_identity


def binding_keys(snapshot, columns):
    """Older connector records use primary_key (string or list), not identity_field."""
    declared = snapshot.get("primary_key") or snapshot.get("identity_field")
    if isinstance(declared, str):
        declared = [declared]
    if not isinstance(declared, (list, tuple)):
        return []
    names = {c.get("name") or c.get("field_name") for c in columns if isinstance(c, Mapping)}
    keys = [str(k).strip() for k in declared]
    # A partial composite key is not an identity. Never invent a field called id.
    return keys if len(set(keys)) == len(keys) and all(k and k in names for k in keys) else []


def api_identity(schema, snapshot, config):
    keys = binding_keys(snapshot, schema.columns or [])
    # A transient view: do not dirty a historical TableSchema while reading it.
    view = SimpleNamespace(table_name=schema.table_name, columns=schema.columns,
                           primary_key=keys if snapshot else schema.primary_key)
    return resolve_table_identity(view, config=config)


async def ready_bindings(db, project_id, source_ids, *, samples_for=None):
    """One project-scoped query. Prescan does not load any row samples."""
    if not source_ids:
        return {}
    from sqlalchemy import select
    from app.models.api_source_sync import ApiSourceResourceBinding as Binding

    snap = Binding.schema_snapshot
    parts = [Binding.datasource_id, Binding.remote_resource_id, snap["primary_key"], snap["identity_field"]]
    if samples_for is not None:
        parts.extend([snap["sample_rows"], snap["sample_metadata"]])
    query = select(*parts).where(Binding.project_id == project_id, Binding.status == "ready",
                                 Binding.datasource_id.in_(source_ids))
    if samples_for is not None:
        query = query.where(Binding.remote_resource_id == samples_for)
    return {(ds, ref): dict(zip(("primary_key", "identity_field", "sample_rows", "sample_metadata"), values))
            for ds, ref, *values in (await db.execute(query)).all()}


def sample_evidence(snapshot, columns, resources):
    """A compact, value-free projection. Absent, null and empty array differ."""
    rows = [r for r in (snapshot.get("sample_rows") or [])[:30] if isinstance(r, Mapping)]
    meta = snapshot.get("sample_metadata") or {}
    fields, links = [], []
    for col in columns:
        key = col.get("name") or col.get("field_name")
        if not key:
            continue
        metadata = col.get("metadata")
        raw = metadata.get("raw") if isinstance(metadata, Mapping) else None
        target = raw.get("dataSource") if isinstance(raw, Mapping) else None
        if col.get("source_type") == "Relation" and isinstance(target, str) and target in resources:
            links.append({"field": key, "targetResource": target})
        alias = col.get("source_key") if isinstance(col.get("source_key"), str) else None
        values = [r[key] if key in r else r[alias] for r in rows if key in r or (alias and alias in r)]
        if not values:
            continue
        populated = [v for v in values if v is not None and v != "" and v != [] and v != {}]
        fact = {"field": key, "present": len(values), "populated": len(populated),
                "nulls": sum(v is None for v in values), "emptyArrays": values.count([])}
        if all(isinstance(v, (str, int, float, bool)) for v in populated):
            fact["distinct"] = len({(type(v), v) for v in populated})
        binding = col.get("value_binding")
        if isinstance(binding, Mapping) and binding.get("key_path"):
            fact["keyPath"] = binding["key_path"]
            from services.source_value_binding import resolve_values

            keys = [resolve_values(v, binding) for v in populated]
            fact["rowsWithKeys"] = sum(bool(k) for k in keys)
            fact["maxKeysPerRow"] = max(map(len, keys), default=0)
        arrays = [v for v in values if isinstance(v, list)]
        if arrays:
            fact["arrayRows"] = len(arrays)
            fact["maxItems"] = max(map(len, arrays))
        fields.append(fact)
    return {"scope": "controlled_sample", "sampleRows": len(rows), "hasMore": meta.get("has_more"),
            "reportedTotal": meta.get("total_count"), "capturedAt": meta.get("captured_at"),
            "observedFields": fields, "declaredLinks": links}
