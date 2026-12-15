"""本体发布候选的固定版本和状态机。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import update

from app.models import OntologyReleaseCandidate
from services.ontology_publish_policy import is_publish_advisory
from services.mapping_source_coherence import mapping_source_coherence_blockers
from services.mapping_operator_contract import normalize_operator_params


REVIEWABLE_PUBLISH_POLICIES = frozenset({"exclude_conflicting_objects"})


class ReleaseValidationConflict(ValueError):
    """Optimistic-concurrency conflict for a candidate validation artifact."""

    def __init__(self, detail: dict[str, Any]) -> None:
        self.detail = detail
        super().__init__(str(detail.get("message") or "发布校验依据已过期"))


def release_issue_is_publish_advisory(issue: Mapping[str, Any]) -> bool:
    """区分模型尚未完善和已声明的引用/契约错误。"""
    code = str(issue.get("code") or "").strip().lower()
    # 旧候选将生成标识映射冲突记为 fatal。它只影响该对象的实例写入。
    if str(issue.get("severity") or "").strip().lower() == "fatal" and code != "generated_identity_attribute_upgrade_required":
        return False
    if code == "mapping_ir_missing":
        for ref in (issue, issue.get("target"), issue.get("target_ref"), issue.get("details")):
            if isinstance(ref, Mapping) and (ref.get("rule_version_id") is not None or ref.get("explicit_rule_version") is True):
                return False
    if code == "mapping_source_scan_unresolved" and isinstance(issue.get("details"), Mapping):
        return issue["details"].get("source_import_pending") is True
    return is_publish_advisory(code) or code in {
        "mapping_rule_version_unbound", "source_import_not_admitted",
    }


def coherence_issue_depends_on_unimported_source(issue: Mapping[str, Any], collection_issues: list[Any]) -> bool:
    """扫描因暂未导入而缺失时，保留同步缺口，但不误判为无效引用。"""
    if issue.get("code") != "mapping_source_scan_unresolved":
        return False
    details = issue.get("details") or {}
    source = details.get("source_ref") or {}
    identity = details.get("identity_source_ref") or {}
    missing = []
    if not details.get("source_scan_ids"):
        missing.append((source.get("datasource_id"), source.get("table_name")))
    if not details.get("identity_scan_ids"):
        missing.append((identity.get("datasource_id") or identity.get("primary_source_datasource_id"),
                        details.get("identity_source_table")))
    unimported = {
        (str(item.get("datasource_id") or ""), str(item.get("table_name") or "").casefold())
        for item in collection_issues
        if isinstance(item, Mapping) and item.get("code") == "source_import_not_admitted"
    }
    return bool(missing) and all(
        datasource_id and table and (str(datasource_id), str(table).casefold()) in unimported
        for datasource_id, table in missing
    )


def _finding_value(finding: Any, key: str) -> Any:
    return finding.get(key) if isinstance(finding, Mapping) else getattr(finding, key, None)


def release_finding_blocks_version_publish(finding: Any) -> bool:
    """兼容旧快照中的提示级问题，保留不可变校验报告。"""
    if _finding_value(finding, "check_key") == "target_dialect_output":
        return False
    severity = str(_finding_value(finding, "severity") or "").strip().lower()
    if (str(_finding_value(finding, "status") or "").strip().lower() not in {"failed", "skipped"}
            or severity not in {"fatal", "error"}
            or _finding_value(finding, "blocks_version_publish") is False):
        return False
    actual = _finding_value(finding, "actual_result")
    issue = dict(actual) if isinstance(actual, Mapping) else {}
    return not release_issue_is_publish_advisory({
        **issue, "severity": severity, "target_ref": _finding_value(finding, "target_ref"),
    })


def frozen_relationship_contract_issues(relationship: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """已记录的结构/规则错误仍阻断，缺失或过期的行数据证明由同步检查。"""
    definition = relationship.get('relationship_definition') or {}
    realization = definition.get('realization') if isinstance(definition, Mapping) else None
    if realization in {'deferred', 'semantic_only'}:
        return []
    if realization == 'materialize':
        compilation = relationship.get('relationship_compilation') or {}
        rule = relationship.get('relationship_rule') or {}
        # A pending compilation need not have a driver yet. It must not mask a recorded contract error.
        if isinstance(compilation, Mapping) and compilation.get('status') == 'ready' and not compilation.get('dependencies'):
            driver = rule.get('materialization_driver') if isinstance(rule, Mapping) else None
            if not isinstance(driver, Mapping) or not str(driver.get('table') or '').strip():
                return [{'code': 'relationship_materialization_driver_missing', 'blocking': True}]
    refs = relationship.get("evidence_refs") or []
    if isinstance(refs, Mapping):
        refs = [refs]
    evidence = next((item for item in reversed(refs) if isinstance(item, Mapping)
                     and item.get("evidence_type") == "relationship_source_validation"), {})
    fetch = evidence.get("relation_fetch")
    fetch = fetch if isinstance(fetch, Mapping) else {}
    return [item for item in [*(evidence.get("issues") or []), *(fetch.get("issues") or [])]
            if isinstance(item, Mapping) and not item.get("technical_issue") and not item.get("data_condition")
            and (item.get("blocking") is True or str(item.get("severity") or "").lower() in {"error", "critical", "fatal"})]


def ensure_candidate_validation_binding(
    candidate: Any,
    snapshot: Any,
    *,
    validation_snapshot_id: int | None,
    validation_snapshot_hash: str | None,
    current_scope_hash: str | None = None,
    current_scope_revision: int | None = None,
) -> None:
    """Require the request to address the candidate's current immutable snapshot."""

    stale_reasons: list[str] = []
    active_id = getattr(candidate, "active_validation_snapshot_id", None)
    snapshot_id = getattr(snapshot, "id", None)
    if not active_id or int(validation_snapshot_id or 0) != int(active_id):
        stale_reasons.append("snapshot_id")
    if snapshot_id is None or int(validation_snapshot_id or 0) != int(snapshot_id):
        if "snapshot_id" not in stale_reasons:
            stale_reasons.append("snapshot_id")
    current_hash = str(getattr(snapshot, "snapshot_hash", "") or "").strip()
    if not current_hash or str(validation_snapshot_hash or "").strip() != current_hash:
        stale_reasons.append("snapshot_hash")
    candidate_hash = str(getattr(candidate, "release_content_hash", "") or "").strip()
    snapshot_content_hash = str(getattr(snapshot, "release_content_hash", "") or "").strip()
    if candidate_hash and snapshot_content_hash and candidate_hash != snapshot_content_hash:
        stale_reasons.append("release_content_hash")
    if str(getattr(snapshot, "status", "") or "").strip().lower() != "completed":
        stale_reasons.append("snapshot_status")
    if current_scope_hash is not None:
        summary = getattr(snapshot, "summary", None)
        summary = summary if isinstance(summary, dict) else {}
        scope_binding = summary.get("modeling_scope")
        scope_binding = scope_binding if isinstance(scope_binding, dict) else {}
        bound_scope_hash = str(scope_binding.get("scope_hash") or "").strip()
        if (
            (
                not bound_scope_hash
                and (
                    current_scope_revision is None
                    or int(current_scope_revision) != 0
                )
            )
            or (bound_scope_hash and bound_scope_hash != str(current_scope_hash or "").strip())
        ):
            stale_reasons.append("modeling_scope_hash")
    # 冻结的结构错误仍能拒绝旧报告；行数据证明的时效由数据同步检查。
    frozen_model = getattr(candidate, "model_snapshot", None)
    frozen_model = frozen_model if isinstance(frozen_model, Mapping) else {}
    stale_relationship_keys = sorted({
        str(item.get("relationship_key") or item.get("key") or item.get("name") or "<unknown>")
        for item in frozen_model.get("relationships") or []
        if isinstance(item, Mapping) and any(
            not release_issue_is_publish_advisory(issue) for issue in frozen_relationship_contract_issues(item)
        )
    })
    if stale_relationship_keys:
        stale_reasons.append("relationship_source_evidence")
    frozen_plan = getattr(candidate, "publication_plan", None)
    frozen_plan = frozen_plan if isinstance(frozen_plan, Mapping) else {}
    frozen_mapping = frozen_plan.get("mapping")
    frozen_mapping = frozen_mapping if isinstance(frozen_mapping, dict) else {}
    frozen_ontology = frozen_plan.get("ontology")
    frozen_ontology = frozen_ontology if isinstance(frozen_ontology, dict) else {}
    frozen_sources = frozen_plan.get("sources") or frozen_plan.get("source_scans") or []
    coherence_blockers = [
        item for item in mapping_source_coherence_blockers(
            frozen_ontology, frozen_mapping, frozen_sources, release_scope=frozen_plan.get("release_scope"),
        )
        if not release_issue_is_publish_advisory(item)
        and not coherence_issue_depends_on_unimported_source(item, frozen_plan.get("issues") or [])
    ]
    if coherence_blockers:
        stale_reasons.append("mapping_source_coherence")
    operator_blockers: list[dict[str, Any]] = []
    for rule in frozen_mapping.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        ir = rule.get("mapping_ir") if isinstance(rule.get("mapping_ir"), dict) else {}
        for index, step in enumerate(ir.get("execution_plan") or []):
            if not isinstance(step, dict):
                continue
            try:
                normalize_operator_params(str(step.get("type") or ""), step.get("params"))
            except ValueError as exc:
                operator_blockers.append({
                    "mapping_definition_id": str(rule.get("mapping_definition_id") or rule.get("id") or ""),
                    "step_index": index, "step_type": step.get("type"), "reason": str(exc),
                })
    if operator_blockers:
        stale_reasons.append("mapping_operator_contract")
    if not stale_reasons:
        return
    # Preserve deterministic ordering for UI and tests.
    ordered = [
        item
        for item in (
            "snapshot_id",
            "snapshot_hash",
            "release_content_hash",
            "snapshot_status",
            "modeling_scope_hash",
            "relationship_source_evidence",
            "mapping_source_coherence",
            "mapping_operator_contract",
        )
        if item in stale_reasons
    ]
    content_errors = {"relationship_source_evidence", "mapping_source_coherence", "mapping_operator_contract", "release_content_hash"}
    if content_errors.intersection(ordered):
        message = "该待提交版本的冻结内容不符合当前发布要求。请查看具体原因，修正草稿后创建新的待提交版本。"
        action = "recreate_candidate"
    elif "snapshot_status" in ordered:
        message = "该待提交版本的发布检查尚未完成，请先完成检查。"
        action = "refresh_validation"
    elif "modeling_scope_hash" in ordered:
        message = "建模范围已变化，请重新检查该待提交版本。"
        action = "refresh_validation"
    else:
        message = "当前检查结果已更新，请刷新报告后确认发布。"
        action = "refresh_validation"
    raise ReleaseValidationConflict({
        "code": "release_validation_stale",
        "message": message,
        "stale_reasons": ordered,
        "current_snapshot_id": snapshot_id,
        "current_scope_hash": current_scope_hash,
        "current_scope_revision": current_scope_revision,
        **({"stale_relationship_keys": stale_relationship_keys} if stale_relationship_keys else {}),
        **({"mapping_ids": sorted({item["mapping_definition_id"] for item in [*coherence_blockers, *operator_blockers]})}
           if coherence_blockers or operator_blockers else {}),
        **({"mapping_source_coherence": coherence_blockers} if coherence_blockers else {}),
        **({"mapping_operator_contract": operator_blockers} if operator_blockers else {}),
        "required_action": action,
    })


def release_finding_is_waivable(finding: Any) -> bool:
    """Use the same waiver contract for report status, API and Harness gates."""
    read = finding.get if isinstance(finding, Mapping) else lambda key: getattr(finding, key, None)
    return (
        str(read("status") or "").strip().lower() == "failed"
        and str(read("severity") or "").strip().lower() == "error"
        and bool(read("waivable"))
        and release_finding_blocks_version_publish(finding)
    )


def find_invalid_waiver_findings(findings: list[Any]) -> list[int]:
    """Return Finding ids that are not completed, waivable error results.

    ``skipped`` is deliberately excluded: it represents an unresolved
    prerequisite and cannot be converted into an accepted release risk.
    """

    invalid: set[int] = set()
    for item in findings or []:
        raw_id = getattr(item, "id", None)
        try:
            finding_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if not release_finding_is_waivable(item):
            invalid.add(finding_id)
    return sorted(invalid)


def ensure_waiver_covers_blocking_findings(
    findings: list[Any],
    waiver_items: list[Any],
) -> None:
    """Require one unchanged waiver item for every active error blocker."""

    blocking = {
        int(getattr(item, "id"))
        for item in findings
        if getattr(item, "id", None) is not None
        and release_finding_is_waivable(item)
    }
    covered = {
        int(getattr(item, "finding_id"))
        for item in waiver_items
        if getattr(item, "finding_id", None) is not None
    }
    missing = sorted(blocking - covered)
    if not missing:
        return
    raise ReleaseValidationConflict({
        "code": "release_waiver_incomplete",
        "message": "豁免决定尚未覆盖全部可豁免阻断项。",
        "stale_reasons": ["waiver_coverage"],
        "missing_finding_ids": missing,
        "required_action": "complete_waiver",
    })


def validation_completion_status(quality_status: str | None) -> str:
    """Expose a completed report before confirmation, including blocked reports."""

    return "pending_confirmation"


# 候选处于「校验中」时默认不允许撤回（要防止和正在写结果的校验任务抢写）；
# 但校验任务可能已经死了（worker 丢失、事件循环错误、容器重启），而 Celery
# 侧 `task_reject_on_worker_lost=False` 不会重投——此时候选既发布不了也撤回不了，
# 是个死角。因此超过阈值仍停在 validating/running 的候选按「校验失联」处理：
# 可以撤回，也可以重新检查（见 services/release_validation_recovery.py）。
STALE_RELEASE_VALIDATION_SECONDS = 600
_ROLLBACK_TERMINAL_STATUSES = frozenset({"published", "cancelled", "superseded"})


def release_validation_is_stale(
    candidate: Any,
    *,
    now: Any = None,
    stale_seconds: int = STALE_RELEASE_VALIDATION_SECONDS,
) -> bool:
    """候选是否停在「校验中」但校验任务已失联（可用作撤回/重跑判据）。

    时间口径：候选表 `updated_at` 是 UTC 无时区值（新表口径），比较必须用
    `app.time_utils.utc_now()`，不能用本地 `datetime.now()`（差 8 小时会把
    刚提交的校验误判成失联，实测踩到过）。
    """

    from datetime import timedelta

    from app.time_utils import utc_now

    status = str(getattr(candidate, "status", "") or "").strip().lower()
    validation_status = str(
        getattr(candidate, "validation_status", "") or ""
    ).strip().lower()
    if status != "validating" and validation_status != "running":
        return False
    if validation_status == "failed":
        # 校验已明确失败：不再是在跑的校验，可撤回/可重跑
        return True
    reference = getattr(candidate, "updated_at", None) or getattr(
        candidate, "created_at", None
    )
    if reference is None:
        return False
    current = now or utc_now()
    try:
        return current - reference >= timedelta(seconds=max(int(stale_seconds), 0))
    except TypeError:  # pragma: no cover - 时区不一致时按「不陈旧」处理
        return False


def can_cancel_release_candidate(
    candidate: Any,
    *,
    now: Any = None,
    stale_seconds: int = STALE_RELEASE_VALIDATION_SECONDS,
) -> tuple[bool, str]:
    """撤回判据：返回 (是否允许, 拒绝原因)。"""

    status = str(getattr(candidate, "status", "") or "").strip().lower()
    if status in _ROLLBACK_TERMINAL_STATUSES:
        return False, "当前候选已固化或已取消，不能撤回"
    if status == "validating" and not release_validation_is_stale(
        candidate, now=now, stale_seconds=stale_seconds
    ):
        return False, "候选正在检查中，请稍后再撤回"
    return True, ""


def build_working_copy_diff_summary(
    diff: dict[str, Any] | None,
    *,
    intents: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Flatten the version diff into counts suitable for lifecycle UI.

    2026-10-31：以前只统计 classes/relationships，把 attributes 整段丢掉 —— 于是
    「只改了属性类型/新增属性」时 total_change_count=0，lifecycle 说「草稿与已固化版本一致」，
    而治理待办（按 build_structure_change_intents 统计）显示「还有 1 项未发布的结构变更」，两处打架。
    传入 `intents` 时用同一份结构意图计数（与待办同源），既有 6 个键保持不变，只新增键。
    """

    changes = (diff or {}).get("changes") or {}
    class_changes = changes.get("classes") or {}
    relationship_changes = changes.get("relationships") or {}
    result = {
        "added_class_count": len(class_changes.get("added") or []),
        "removed_class_count": len(class_changes.get("removed") or []),
        "modified_class_count": len(class_changes.get("modified") or []),
        "added_relationship_count": len(relationship_changes.get("added") or []),
        "removed_relationship_count": len(relationship_changes.get("removed") or []),
        "modified_relationship_count": len(relationship_changes.get("modified") or []),
    }
    result["total_change_count"] = sum(result.values())
    if intents is not None:
        from services.ontology_version_service import structure_change_intent_count

        added = len(intents.get("attribute_added") or [])
        removed = len(intents.get("attribute_removed") or [])
        type_changed = len(intents.get("attribute_type_changed") or [])
        renamed = len(intents.get("attribute_renamed") or [])
        result.update({
            "added_attribute_count": added,
            "removed_attribute_count": removed,
            "attribute_type_changed_count": type_changed,
            "renamed_attribute_count": renamed,
        })
        result["total_change_count"] = structure_change_intent_count(intents)
    return result


def build_candidate_alignment(
    candidate: Any,
    *,
    current_semantic_hash: str,
    current_mapping_rule_version_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Compare an immutable candidate with the current editable facts."""

    from services.ontology_revision_service import content_hash

    values = candidate if isinstance(candidate, dict) else {
        "model_snapshot": getattr(candidate, "model_snapshot", None),
        "mapping_rule_version_ids": getattr(candidate, "mapping_rule_version_ids", None),
    }
    semantic_changed = content_hash(values.get("model_snapshot") or {}) != str(current_semantic_hash or "")
    candidate_rule_ids = sorted({int(item) for item in values.get("mapping_rule_version_ids") or [] if item is not None})
    current_rule_ids = sorted({int(item) for item in current_mapping_rule_version_ids or [] if item is not None})
    mapping_changed = candidate_rule_ids != current_rule_ids
    matches = not semantic_changed and not mapping_changed
    return {
        "matches_working_copy": matches,
        "semantic_changed": semantic_changed,
        "mapping_changed": mapping_changed,
        "message": "候选内容与当前工作稿一致" if matches else "当前工作稿在该候选之后已有新变更",
    }


def _candidate_values(candidate: Any) -> dict[str, Any]:
    if isinstance(candidate, dict):
        return candidate
    return {
        key: getattr(candidate, key, None)
        for key in (
            "status",
            "semantic_revision_id",
            "mapping_bundle_id",
            "candidate_hash",
            "release_quality_status",
            "active_validation_snapshot_id",
            "validation_status",
            "quality_summary",
            "risk_summary",
            "model_snapshot",
        )
    }


def _candidate_blocking_issues(candidate: Any) -> list[dict[str, Any]]:
    values = _candidate_values(candidate)
    risk_summary = values.get("risk_summary") if isinstance(values.get("risk_summary"), dict) else {}
    quality_summary = values.get("quality_summary") if isinstance(values.get("quality_summary"), dict) else {}
    raw_issues = risk_summary.get("blocking_issues") or quality_summary.get("blocking_issues") or []
    return [item for item in raw_issues if isinstance(item, dict)]


def ensure_candidate_quality_resolved(candidate: Any) -> None:
    hard_blockers = []
    for issue in _candidate_blocking_issues(candidate):
        if issue.get("blocks_version_publish") is False or release_issue_is_publish_advisory(issue):
            continue
        policies = {
            str(item or "").strip()
            for item in issue.get("allowed_publish_policies") or []
            if str(item or "").strip()
        }
        if not policies.intersection(REVIEWABLE_PUBLISH_POLICIES):
            hard_blockers.append(issue)
    if not hard_blockers:
        return
    first_message = str(hard_blockers[0].get("message") or "发布前质量门禁未通过").strip()
    raise ValueError(
        f"当前候选仍有 {len(hard_blockers)} 项确定性阻断，不能确认发布："
        f"{first_message}。请返回工作稿完成整改并重新创建发布候选。"
    )


def candidate_hash(payload: dict[str, Any]) -> str:
    """按候选固定内容计算稳定摘要。"""
    encoded = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def ensure_publishable_candidate(candidate: Any) -> None:
    values = _candidate_values(candidate)
    status = str(values.get("status") or "").strip().lower()
    if status not in {"approved", "pending_review", "published"}:
        raise ValueError("当前发布候选尚未确认，不能发布")
    quality_status = str(values.get("release_quality_status") or "").strip().lower()
    if quality_status not in {"passed", "released_with_waiver"}:
        ensure_candidate_quality_resolved(candidate)
    required = ("semantic_revision_id", "mapping_bundle_id", "candidate_hash")
    if any(values.get(key) in (None, "", [], {}) for key in required):
        raise ValueError("发布候选版本绑定不完整，不能发布")
    from services.ontology_capability_anchor import capability_anchor_release_issues

    anchor_issues = capability_anchor_release_issues(values.get("model_snapshot") or {})
    if anchor_issues:
        first = anchor_issues[0]
        raise ValueError(
            f"{first['kind']} {first['key']} 的能力锚点不完整，不能发布：{first['message']}"
        )


def extract_mapping_rule_version_ids(mapping_snapshot: dict[str, Any] | None) -> list[int]:
    ids: set[int] = set()
    snapshot = mapping_snapshot or {}
    items = snapshot.get("mapping_definitions") or snapshot.get("rules") or []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw = item.get("rule_version_id")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            ids.add(value)
    return sorted(ids)


async def mark_published_candidates_superseded(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    keep_candidate_id: int,
) -> int:
    result = await db.execute(
        update(OntologyReleaseCandidate)
        .where(
            OntologyReleaseCandidate.project_id == project_id,
            OntologyReleaseCandidate.ontology_id == ontology_id,
            OntologyReleaseCandidate.status == "published",
            OntologyReleaseCandidate.id != keep_candidate_id,
        )
        .values(status="superseded")
    )
    return int(getattr(result, "rowcount", 0) or 0)


def build_candidate_payload(*, publication_plan: dict[str, Any], version: str, description: str | None, hash_payload: bool = True) -> dict[str, Any]:
    ontology = publication_plan.get("ontology") if isinstance(publication_plan, dict) else {}
    ontology = ontology if isinstance(ontology, dict) else {}
    mapping = publication_plan.get("mapping") if isinstance(publication_plan, dict) else {}
    mapping = mapping if isinstance(mapping, dict) else {}
    quality_policy = publication_plan.get("quality_policy") if isinstance(publication_plan, dict) else {}
    quality_policy = quality_policy if isinstance(quality_policy, dict) else {}
    quality_summary = quality_policy.get("ontology_completion") if isinstance(quality_policy.get("ontology_completion"), dict) else {}
    blockers = list(quality_summary.get("blocking_issues") or [])
    risk_level = "high" if blockers or quality_policy.get("release_readiness") == "blocked" else "low"
    payload = {
        "ontology_id": ontology.get("ontology_id"),
        "version": version,
        "semantic_revision_id": ontology.get("semantic_revision_id"),
        "mapping_bundle_id": ontology.get("mapping_bundle_id"),
        "mapping_rule_version_ids": extract_mapping_rule_version_ids(mapping),
        "model_snapshot": ontology,
        "mapping_snapshot": mapping,
        "publication_plan": publication_plan,
        "quality_policy": quality_policy,
        "quality_summary": quality_summary,
        "risk_summary": {"risk_level": risk_level, "blocking_issues": blockers},
        "description": description or "",
    }
    if hash_payload:
        payload["candidate_hash"] = candidate_hash(payload)
    payload["risk_level"] = risk_level
    return payload


__all__ = [
    "ReleaseValidationConflict",
    "build_candidate_alignment",
    "build_working_copy_diff_summary",
    "build_candidate_payload",
    "candidate_hash",
    "ensure_candidate_validation_binding",
    "ensure_candidate_quality_resolved",
    "find_invalid_waiver_findings",
    "ensure_publishable_candidate",
    "ensure_waiver_covers_blocking_findings",
    "extract_mapping_rule_version_ids",
    "mark_published_candidates_superseded",
    "validation_completion_status",
]
