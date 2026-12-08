"""Checksum-bound proof for executing a published legacy release contract."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

PUBLISHED_RELEASE_BINDING_CONTRACT = "published_release_binding/v1"


def published_release_is_legacy(ontology: Any, project_id: Any = None) -> bool:
    """Validate the ontology-mirrored release proof; callers verify plan checksum first."""
    if not isinstance(ontology, Mapping):
        return False
    proof = ontology.get("published_release_binding")
    if not isinstance(proof, Mapping):
        return False
    try:
        candidate_id = int(ontology.get("release_candidate_id") or 0)
        proof_candidate_id = int(proof.get("candidate_id") or 0)
        proof_project_id = int(proof.get("project_id") or 0)
        snapshot_id = int(ontology.get("validation_snapshot_id") or 0)
        proof_snapshot_id = int(proof.get("snapshot_id") or 0)
    except (TypeError, ValueError):
        return False
    status = str(ontology.get("release_candidate_status") or "").strip().lower()
    return all((
        proof.get("contract") == PUBLISHED_RELEASE_BINDING_CONTRACT,
        proof.get("execution_contract") == "legacy-published/v1",
        status in {"published", "superseded"},
        candidate_id > 0 and proof_candidate_id == candidate_id,
        proof_project_id > 0,
        project_id is None or (str(project_id).isdigit() and proof_project_id == int(project_id)),
        snapshot_id > 0 and proof_snapshot_id == snapshot_id,
        bool(str(ontology.get("release_content_hash") or "").strip())
            and proof.get("content_hash") == ontology.get("release_content_hash"),
        bool(str(ontology.get("validation_snapshot_hash") or "").strip())
            and proof.get("snapshot_hash") == ontology.get("validation_snapshot_hash"),
        bool(str(ontology.get("published_at") or "").strip())
            and proof.get("published_at") == ontology.get("published_at"),
    ))


__all__ = ["PUBLISHED_RELEASE_BINDING_CONTRACT", "published_release_is_legacy"]
