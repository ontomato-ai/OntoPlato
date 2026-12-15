"""Current source-backed relationship evidence, shared by all release gates.

Older audits remain immutable history. A renderable foreign key did not prove
that the referenced row existed, so that audit cannot authorize a new release.
"""
from __future__ import annotations

from typing import Any, Mapping

from services.sample_evidence import valid_observation, digest


def relationship_observation_is_bound(latest, relationship):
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


def cardinality_assessment(result, *, scope="sample", job_status="completed"):
    """Source observations describe one read window. Only the execution plan knows writable endpoints."""
    evidence = result.get("validation_evidence") or {}
    fetch = evidence.get("relation_fetch") or {}
    audit = result.get("source_audit") or {}
    conflicts = []
    if job_status == "stale":
        state = "stale"
    elif job_status != "completed":
        state = job_status
    elif scope == "source_audit":
        state = {"checked": "range_checked"}.get(audit.get("status"), audit.get("status") or "unverified")
        conflicts = audit.get("conflicts") or []
    elif result.get("materialization_status") in ("not_required", "deferred"):
        state = result["materialization_status"]
    elif not evidence and ((result.get("relationship_compilation") or {}).get("status") == "pending"
                           or (result.get("relationship_compilation") or {}).get("dependencies")):
        state = "awaiting_binding"
    else:
        conflicts = [issue for issue in fetch.get("issues") or []
                     if issue.get("code") == "relationship_cardinality_conflict"]
        if conflicts and fetch.get("coverage_basis") == "controlled_sample_intersection":
            state = "possible_conflict"
        elif conflicts:
            state = "conflict"
        elif "declared_cardinality" in fetch and not fetch["declared_cardinality"]:
            state = "undeclared"
        elif fetch.get("declared_cardinality") == "many_to_many":
            state = "not_required"
        elif fetch.get("endpoint_presence_verified") and (fetch.get("stats") or {}).get("edge_count"):
            state = "sample_checked"
        else:
            state = "unverified"
    messages = {
        "conflict": "发现违反单值约束的端点。请核对关系方向、业务粒度和连接字段。本体可发布，同步时核验实际可写端点。",
        "possible_conflict": "独立样本提示可能有冲突，请核实这些端点是否在同一来源范围内相连。",
        "range_checked": "在本次读取范围内未发现基数冲突。",
        "sample_checked": "样本中未发现基数冲突。",
        "undeclared": "尚未声明关系基数。",
        "awaiting_binding": "等待来源绑定，补齐后自动检查。",
        "not_required": "无需核查单值端点。", "deferred": "已暂缓生成关系数据。",
        "stale": "关系或来源已更新，旧证据已过期。",
        "unverified": "当前证据不足以判断基数。",
    }
    return {"status": state, "scope": scope, "coverage": audit.get("coverage") or fetch.get("coverage_basis"),
            "message": audit.get("reason") or messages.get(state), "conflicts": conflicts,
            "driver_rows_read": audit.get("driver_rows_read", (evidence.get("sample_evidence") or {}).get("sampled_rows")),
            "blocks_ontology_publish": False}


def saved_cardinality_assessment(row):
    audit = _value(row, "source_cardinality_assessment")
    realization = (_value(row, "relationship_definition") or {}).get("realization")
    if realization in ("semantic_only", "deferred") or _value(row, "materialization_mode") == "semantic_only":
        return cardinality_assessment({"materialization_status": "deferred" if realization == "deferred" else "not_required"})
    evidence = next((r for r in reversed(_value(row, "evidence_refs") or [])
                     if isinstance(r, dict) and r.get("evidence_type") == "relationship_source_validation"), {})
    sample = cardinality_assessment({"validation_evidence": evidence,
                                     "relationship_compilation": _value(row, "relationship_compilation"),
                                     "materialization_status": _value(row, "materialization_status")})
    if (not evidence and not _value(row, "relationship_rule") and realization == "materialize"
            and sample["status"] == "unverified"):
        sample = cardinality_assessment({"relationship_compilation": {"status": "pending"}})
    if audit and (audit["status"] in ("range_checked", "conflict") or sample["status"] == "unverified"):
        if audit["status"] == "conflict" or sample["status"] != "conflict":
            return audit
    return sample


class RelationshipEvidenceUpgradeRequired(ValueError):
    """An old plan must not resume with changed endpoint semantics."""
    code = "relationship_validation_upgrade_required"
    required_action = "revalidate_new_release"

    def __init__(self, relationship_key: str):
        super().__init__(f"{self.code}: 关系 {relationship_key} 的实际端点证据需要重验；请重新校验并创建新发布候选/同步批次，不能继续旧断点。")


def _value(relationship: Any, key: str, default: Any = None) -> Any:
    return relationship.get(key, default) if isinstance(relationship, Mapping) else getattr(relationship, key, default)


def relationship_source_evidence_state(relationship: Any) -> dict[str, Any]:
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
        if latest.get("contract") != RELATIONSHIP_SOURCE_VALIDATION_CONTRACT:
            reason = "source_validation_contract_stale"
        elif not relationship_observation_is_bound(latest, relationship):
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


def effective_relationship_materialization_status(relationship: Any) -> str:
    status = str(_value(relationship, "materialization_status") or "pending").strip().lower()
    if status == "validated" and not relationship_source_evidence_state(relationship)["current"]:
        return "stale"
    return status


def relationship_validation_is_nonblocking(relationship: Any) -> bool:
    """仅把当前 v3 明示的数据条件与验证通过分开；不豁免技术或契约错误。"""
    refs = _value(relationship, "evidence_refs") or []
    if not isinstance(refs, (list, tuple)):
        refs = [refs]
    latest = next((item for item in reversed(refs) if isinstance(item, Mapping)
                   and item.get("evidence_type") == "relationship_source_validation"), None)
    if latest is None or latest.get("contract") != RELATIONSHIP_SOURCE_VALIDATION_CONTRACT or not relationship_observation_is_bound(latest, relationship):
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
