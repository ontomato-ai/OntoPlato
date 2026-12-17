"""Current source-backed relationship evidence, shared by all release gates.

Older audits remain immutable history. A renderable foreign key did not prove
that the referenced row existed, so that audit cannot authorize a new release.
"""
from __future__ import annotations

from typing import Any, Mapping

from .published_release import PUBLISHED_RELEASE_BINDING_CONTRACT, published_release_is_legacy

from .sample_evidence import valid_observation, digest


def _bound_observation(latest, relationship):
    e = latest.get("sample_evidence")
    if (not valid_observation(e, "relationship") or e.get("origin") != "controlled_source"
            or not e.get("sources") or not all(isinstance(s, dict) and s.get('datasource_id') and s.get('schema_hash') for s in e['sources'])):
        return False
    subject = e["subject"]
    return (e["outcome"].get("status") == latest.get("status")
            and e["outcome"].get("relation_fetch_hash") == digest(latest.get("relation_fetch"))
            and e["outcome"].get("issues_hash") == digest(latest.get("issues") or [])
            and all(not _value(relationship, k) or _value(relationship, k) == subject.get(ek) for k, ek in
                    (("relationship_key", "relationship_key"), ("source_scope_hash", "source_scope_hash"), ("schema_fingerprint", "schema_hash"))))


RELATIONSHIP_SOURCE_VALIDATION_CONTRACT = "relationship_source_validation/v3"


class RelationshipEvidenceUpgradeRequired(ValueError):
    """An old plan must not resume with changed endpoint semantics."""
    code = "relationship_validation_upgrade_required"
    required_action = "revalidate_new_release"

    def __init__(self, relationship_key: str):
        super().__init__(f"{self.code}: 关系 {relationship_key} 的实际端点证据需要重验；请重新校验并创建新发布候选/同步批次，不能继续旧断点。")


def _value(relationship: Any, key: str, default: Any = None) -> Any:
    return relationship.get(key, default) if isinstance(relationship, Mapping) else getattr(relationship, key, default)


def relationship_source_evidence_state(relationship: Any, *, allow_legacy_published: bool = False) -> dict[str, Any]:
    mode = str(_value(relationship, "materialization_mode") or "source_backed").strip().lower()
    if mode != "source_backed":
        return {"current": True, "verification_status": "not_required", "reason": ""}
    refs = _value(relationship, "evidence_refs") or []
    if not isinstance(refs, (list, tuple)):
        refs = [refs]
    latest = next((item for item in reversed(refs) if isinstance(item, Mapping)
                   and item.get("evidence_type") == "relationship_source_validation"), None)
    reason = "source_validation_missing"
    if latest is not None:
        fetch = latest.get("relation_fetch")
        fetch = fetch if isinstance(fetch, Mapping) else {}
        if latest.get("contract") == "relationship_source_validation/v1" and allow_legacy_published:
            return {"current": True, "verification_status": "legacy_published", "reason": ""}
        if latest.get("contract") != RELATIONSHIP_SOURCE_VALIDATION_CONTRACT:
            reason = "source_validation_contract_stale"
        elif not _bound_observation(latest, relationship):
            reason = "source_validation_contract_stale"
        elif latest.get("status") != "validated":
            reason = "source_validation_not_validated"
        elif fetch.get("available") is not True or fetch.get("endpoint_presence_verified") is not True:
            reason = "endpoint_presence_not_verified"
        elif (not isinstance(fetch.get("stats"), Mapping)
              or type(fetch["stats"].get("edge_count")) is not int or fetch["stats"]["edge_count"] <= 0
              or not latest["sample_evidence"].get("sampled_rows")):
            reason = "no_observed_instances"
        else:
            return {"current": True, "verification_status": "verified", "reason": ""}
    return {"current": False, "verification_status": "stale_not_verified", "reason": reason}


def effective_relationship_materialization_status(relationship: Any, *, allow_legacy_published: bool = False) -> str:
    status = str(_value(relationship, "materialization_status") or "pending").strip().lower()
    if status == "validated" and not relationship_source_evidence_state(relationship, allow_legacy_published=allow_legacy_published)["current"]:
        return "stale"
    return status


def relationship_validation_is_nonblocking(relationship: Any) -> bool:
    """仅把当前 v3 明示的数据条件与验证通过分开；不豁免技术或契约错误。"""
    refs = _value(relationship, "evidence_refs") or []
    if not isinstance(refs, (list, tuple)):
        refs = [refs]
    latest = next((item for item in reversed(refs) if isinstance(item, Mapping)
                   and item.get("evidence_type") == "relationship_source_validation"), None)
    if latest is None or latest.get("contract") != RELATIONSHIP_SOURCE_VALIDATION_CONTRACT or not _bound_observation(latest, relationship):
        return False
    statuses = {"pending", "stale", "blocked"}
    if _value(relationship, "materialization_status") not in statuses or latest.get("status") not in statuses:
        return False
    fetch = latest.get("relation_fetch")
    fetch = fetch if isinstance(fetch, Mapping) else {}
    issues = [*(latest.get("issues") or []), *(fetch.get("issues") or [])]
    if latest.get("technical_issue") or fetch.get("technical_issue") or any(
        not isinstance(issue, Mapping) or issue.get("technical_issue")
        or str(issue.get("severity") or "").lower() in {"error", "critical", "fatal"}
        or issue.get("blocking") is True for issue in issues
    ):
        return False
    condition = fetch.get("data_condition")  # covered by relation_fetch_hash
    return (isinstance(condition, Mapping) and condition.get("blocking") is False
            and condition.get("status") in {"not_verified", "empty_driver", "no_matches", "partial_matches"})


__all__ = ["PUBLISHED_RELEASE_BINDING_CONTRACT", "published_release_is_legacy",
           "RELATIONSHIP_SOURCE_VALIDATION_CONTRACT", "RelationshipEvidenceUpgradeRequired",
           "relationship_source_evidence_state", "effective_relationship_materialization_status",
           "relationship_validation_is_nonblocking"]
