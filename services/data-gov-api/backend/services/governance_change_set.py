"""Immutable source-change handoff contract for incremental publication."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any, Mapping


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def build_governance_change_set(
    *,
    project_id: int,
    datasource_id: int,
    change_refs: list[str],
    source_schema_snapshot_id: int | None = None,
    source_schema_fingerprint: str | None = None,
    source_data_revision_id: int | None = None,
    source_data_fingerprint: str | None = None,
    ontology_id: int | None = None,
    ontology_version: str | None = None,
    semantic_revision_id: int | None = None,
    mapping_version: str | None = None,
    mapping_bundle_id: int | None = None,
    release_candidate_id: int | None = None,
    release_candidate_status: str | None = None,
    release_quality_status: str | None = None,
    source_policy_revision: str | None = None,
    sync_policy_revision: str | None = None,
    target_keys: list[str] | None = None,
    source_tables: list[str] | None = None,
) -> dict[str, Any]:
    payload = {
        "contract": "governance-change-set/v1",
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "change_refs": sorted({str(value).strip() for value in change_refs or [] if str(value).strip()}),
        "source_revision": {
            "schema_snapshot_id": int(source_schema_snapshot_id) if source_schema_snapshot_id else None,
            "schema_fingerprint": str(source_schema_fingerprint or "").strip() or None,
            "data_revision_id": int(source_data_revision_id) if source_data_revision_id else None,
            "data_fingerprint": str(source_data_fingerprint or "").strip() or None,
        },
        "version_binding": {
            "ontology_id": int(ontology_id) if ontology_id is not None else None,
            "ontology_version": str(ontology_version or "").strip() or None,
            "semantic_revision_id": int(semantic_revision_id) if semantic_revision_id is not None else None,
            "mapping_version": str(mapping_version or "").strip() or None,
            "mapping_bundle_id": int(mapping_bundle_id) if mapping_bundle_id is not None else None,
            "release_candidate_id": int(release_candidate_id) if release_candidate_id is not None else None,
            "release_candidate_status": str(release_candidate_status or "").strip() or None,
            "release_quality_status": str(release_quality_status or "").strip() or None,
            "source_policy_revision": str(source_policy_revision or "").strip() or None,
            "sync_policy_revision": str(sync_policy_revision or "").strip() or None,
        },
        "target_keys": sorted({str(value).strip() for value in target_keys or [] if str(value).strip()}),
        "source_tables": sorted({str(value).strip() for value in source_tables or [] if str(value).strip()}),
    }
    digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    return {
        **payload,
        "change_set_id": f"cs-{digest[:32]}",
        "checksum": digest,
    }


def build_incremental_release_scope(change_set: Mapping[str, Any]) -> dict[str, Any]:
    """Build metadata-only ReleaseBatch scope; never copy runtime rows into it."""
    binding = deepcopy(dict(change_set.get("version_binding") or {}))
    source_revision = deepcopy(dict(change_set.get("source_revision") or {}))
    config = {
        "change_set_id": str(change_set.get("change_set_id") or "").strip(),
        "change_set_checksum": str(change_set.get("checksum") or "").strip(),
        "change_refs": list(change_set.get("change_refs") or []),
        "source_revision": source_revision,
        "version_binding": binding,
        "target_keys": list(change_set.get("target_keys") or []),
        "source_tables": list(change_set.get("source_tables") or []),
    }
    return {"scope_type": "incremental", "scope_config": config}


def candidate_source_revision_matches(
    refs: list[Mapping[str, Any]] | None,
    *,
    datasource_id: int,
    table_name: str | None = None,
    schema_snapshot_id: int | None = None,
    schema_fingerprint: str | None = None,
    data_revision_id: int | None = None,
    data_fingerprint: str | None = None,
) -> bool:
    """Check that a published candidate explicitly contains this source fact.

    Schema snapshots must match exactly (immutable).  Data revisions are a
    monotonic chain, so a candidate bound at a *newer* revision already
    incorporates older batches — requiring exact equality here would strand
    every batch except the single one published at the tip.
    """
    normalized_refs = [item for item in (refs or []) if isinstance(item, Mapping)]
    if not normalized_refs:
        return False
    for ref in normalized_refs:
        raw_ds = ref.get("datasource_id", ref.get("data_source_id"))
        if raw_ds in (None, "", 0, "0"):
            continue
        try:
            if int(raw_ds) != int(datasource_id):
                continue
        except (TypeError, ValueError):
            continue
        if table_name:
            ref_table = str(ref.get("table_name") or ref.get("table_ref") or "").strip()
            if not ref_table or ref_table != str(table_name).strip():
                continue
        if schema_snapshot_id is not None:
            ref_snapshot = ref.get("schema_snapshot_id", ref.get("snapshot_id"))
            if ref_snapshot in (None, ""):
                continue
            try:
                if int(ref_snapshot) != int(schema_snapshot_id):
                    continue
            except (TypeError, ValueError):
                continue
        if schema_fingerprint:
            ref_fingerprint = str(ref.get("schema_fingerprint") or ref.get("fingerprint") or "").strip()
            if not ref_fingerprint or ref_fingerprint != str(schema_fingerprint).strip():
                continue
        revisions_equal = True
        if data_revision_id is not None:
            ref_revision = ref.get("data_revision_id")
            if ref_revision in (None, ""):
                continue
            try:
                bound_revision = int(ref_revision)
            except (TypeError, ValueError):
                continue
            requested_revision = int(data_revision_id)
            # A published candidate whose source-revision is not older than the
            # batch's after-revision already covers that batch.  Revisions are
            # monotonic, so requiring exact equality would strand intermediate
            # batches (e.g. candidate binds 32, batch revised to 30).
            if bound_revision < requested_revision:
                continue
            revisions_equal = bound_revision == requested_revision
        if data_fingerprint:
            # Fingerprints identify one immutable revision, so they are only
            # comparable when the candidate binds the exact requested revision.
            if revisions_equal:
                ref_data_fingerprint = str(ref.get("data_fingerprint") or "").strip()
                if not ref_data_fingerprint or ref_data_fingerprint != str(data_fingerprint).strip():
                    continue
        return True
    return False


__all__ = [
    "build_governance_change_set",
    "build_incremental_release_scope",
    "candidate_source_revision_matches",
]
