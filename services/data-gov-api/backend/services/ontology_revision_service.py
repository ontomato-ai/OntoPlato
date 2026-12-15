"""Immutable semantic ontology revisions and stable content hashes."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any

from sqlalchemy import select

from app.models import OntologyMappingBundle, OntologyRevision


_SEMANTIC_KEYS = ("namespace", "domains", "classes", "relationships")


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def build_semantic_snapshot(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    source = snapshot if isinstance(snapshot, dict) else {}
    result = {key: _json_safe(source.get(key)) for key in _SEMANTIC_KEYS if key in source}
    classes = []
    for item in result.get("classes") or []:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row.pop("layout", None)
        row.pop("runtime_metadata", None)
        row.pop("metadata", None)
        classes.append(row)
    result["classes"] = classes
    result["relationships"] = [item for item in result.get("relationships") or [] if isinstance(item, dict)]
    result["domains"] = [item for item in result.get("domains") or [] if isinstance(item, dict)]
    return result


def content_hash(snapshot: dict[str, Any]) -> str:
    payload = json.dumps(build_semantic_snapshot(snapshot), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def ensure_base_revision(*, expected_revision_id: int | None, current_revision_id: int | None) -> None:
    if expected_revision_id is not None and expected_revision_id != current_revision_id:
        raise ValueError(
            f"基线修订冲突：请求基线 {expected_revision_id}，当前修订 {current_revision_id}"
        )


async def commit_revision(
    db,
    *,
    project_id: int,
    ontology_id: int,
    snapshot: dict[str, Any],
    base_revision_id: int | None = None,
    change_set_id: int | None = None,
    created_by: int | None = None,
) -> OntologyRevision:
    """Persist one immutable semantic revision with an optimistic baseline."""

    current = await db.scalar(
        select(OntologyRevision)
        .where(OntologyRevision.project_id == project_id, OntologyRevision.ontology_id == ontology_id)
        .order_by(OntologyRevision.revision_no.desc())
        .limit(1)
    )
    ensure_base_revision(
        expected_revision_id=base_revision_id,
        current_revision_id=current.id if current else None,
    )
    semantic_snapshot = build_semantic_snapshot(snapshot)
    digest = content_hash(semantic_snapshot)
    existing = await db.scalar(
        select(OntologyRevision).where(
            OntologyRevision.project_id == project_id,
            OntologyRevision.ontology_id == ontology_id,
            OntologyRevision.content_hash == digest,
        ).limit(1)
    )
    if existing is not None:
        existing._revision_reused = True
        return existing
    revision = OntologyRevision(
        project_id=project_id,
        ontology_id=ontology_id,
        revision_no=(current.revision_no + 1) if current else 1,
        parent_revision_id=current.id if current else None,
        snapshot=semantic_snapshot,
        content_hash=digest,
        change_set_id=change_set_id,
        created_by=created_by,
    )
    db.add(revision)
    await db.flush()
    revision._revision_reused = False
    return revision


async def ensure_revision_for_snapshot(
    db,
    *,
    project_id: int,
    ontology_id: int,
    snapshot: dict[str, Any],
    created_by: int | None = None,
) -> OntologyRevision:
    """Return the existing equivalent revision or create one for publication."""
    digest = content_hash(snapshot)
    existing = await db.scalar(
        select(OntologyRevision)
        .where(
            OntologyRevision.project_id == project_id,
            OntologyRevision.ontology_id == ontology_id,
            OntologyRevision.content_hash == digest,
        )
        .limit(1)
    )
    if existing is not None:
        return existing
    return await commit_revision(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        snapshot=snapshot,
        created_by=created_by,
    )


async def build_mapping_bundle(
    db,
    *,
    project_id: int,
    ontology_id: int,
    semantic_revision_id: int,
    manifest: dict[str, Any],
    source_schema_refs: list[dict[str, Any]] | None = None,
    created_by: int | None = None,
) -> OntologyMappingBundle:
    """Persist an explicit immutable mapping bundle for a semantic revision."""

    revision = await db.scalar(
        select(OntologyRevision).where(
            OntologyRevision.id == semantic_revision_id,
            OntologyRevision.project_id == project_id,
            OntologyRevision.ontology_id == ontology_id,
        )
    )
    if revision is None:
        raise ValueError("本体语义修订不存在或不属于当前项目本体")

    latest = await db.scalar(
        select(OntologyMappingBundle)
        .where(OntologyMappingBundle.ontology_id == ontology_id)
        .order_by(OntologyMappingBundle.bundle_no.desc())
        .limit(1)
    )
    refs = source_schema_refs or []
    payload = {"semantic_revision_id": semantic_revision_id, "manifest": manifest or {}, "source_schema_refs": refs}
    bundle_hash = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    existing = await db.scalar(
        select(OntologyMappingBundle)
        .where(
            OntologyMappingBundle.ontology_id == ontology_id,
            OntologyMappingBundle.content_hash == bundle_hash,
        )
        .limit(1)
    )
    if existing is not None:
        return existing
    bundle = OntologyMappingBundle(
        project_id=project_id,
        ontology_id=ontology_id,
        semantic_revision_id=semantic_revision_id,
        bundle_no=(latest.bundle_no + 1) if latest else 1,
        manifest=manifest or {},
        source_schema_refs=refs,
        content_hash=bundle_hash,
        created_by=created_by,
    )
    db.add(bundle)
    await db.flush()
    return bundle
