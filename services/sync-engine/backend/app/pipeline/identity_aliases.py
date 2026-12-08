"""Resolve approved aliases in bounded batches for objects and both relationship ends."""

from dataclasses import replace

import httpx
from app.config import settings
from .identity_attribute_contract import is_generated_identity_attribute


def apply_aliases(plan, rows, lookup=None):
    ontology = plan.get("ontology") or {}
    jobs = ontology.get("identity_alias_jobs") or []
    if not jobs:
        return rows
    rows = list(rows)
    fields = {
        str(c.get("entity_key") or c.get("class_name")): {
            str(a.get("attr_key") or a.get("field_name") or a.get("name") or a.get("attribute_name"))
            for a in c.get("attributes") or []
            if is_generated_identity_attribute(a)
        }
        for c in ontology.get("classes") or []
    }
    requested = set()
    for _, out in rows:
        requested.update((o.class_name, o.object_id) for o in out.objects)
        for r in out.relations:
            requested.update(((r.from_class, r.from_id), (r.to_class, r.to_id)))
    pairs = sorted(requested)
    canonical = {}
    if not pairs:
        return rows

    def fetch(batch):
        response = httpx.post(
            settings.MAIN_BACKEND_API_BASE.rstrip("/")
            + "/data-access/internal/source-rows/identity-aliases/resolve",
            json={
                "project_id": plan["project_id"],
                "ontology_id": ontology["ontology_id"],
                "candidate_id": ontology["release_candidate_id"],
                "pairs": batch,
            },
            headers={"X-Data-Sync-Token": settings.DATA_SYNC_INTERNAL_TOKEN},
            timeout=15,
        )
        response.raise_for_status()
        return response.json()["data"]

    for start in range(0, len(pairs), 1000):
        batch = pairs[start : start + 1000]
        reply = (lookup or fetch)(batch)
        ids = reply["ids"]
        if (
            reply["jobs"] != jobs
            or len(ids) != len(batch)
            or not all(isinstance(v, str) and v for v in ids)
        ):
            raise ValueError("identity_alias_binding_invalid")
        canonical.update(zip(batch, ids))

    def translate(obj):
        canonical_id = canonical[(obj.class_name, obj.object_id)]
        return replace(
            obj,
            object_id=canonical_id,
            values={
                k: (canonical_id if k in fields.get(obj.class_name, ()) else v)
                for k, v in obj.values.items()
            },
        )

    # New outputs preserve the original row-rule result for relation-context construction.
    return [
        (
            index,
            replace(
                out,
                objects=[translate(obj) for obj in out.objects],
                relations=[
                    replace(
                        r,
                        from_id=canonical[(r.from_class, r.from_id)],
                        to_id=canonical[(r.to_class, r.to_id)],
                    )
                    for r in out.relations
                ],
            ),
        )
        for index, out in rows
    ]
