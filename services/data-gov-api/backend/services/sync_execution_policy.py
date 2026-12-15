"""Common project/target sync execution policy and capability gates."""

from __future__ import annotations

from typing import Any, Mapping

from services.source_change_policy import merge_policy, policy_revision


DEFAULT_SYNC_EXECUTION_POLICY = {
    "enabled": False,
    "trigger": "manual",
    "schedule_interval_seconds": 300,
    "max_batches_per_run": 20,
    "mode": "incremental",
    "target_keys": [],
    "stale_source_behavior": "block",
    "stale_mapping_behavior": "block",
    "write_mode": "upsert",
    "delete_mode": "block",
    "ddl_mode": "review",
    "batch_size": 1000,
    "max_parallelism": 1,
    "retry": {"max_attempts": 3, "backoff_seconds": 10},
    "idempotency": "source_key_and_revision",
    "partial_failure": "pause_and_review",
    "require_release_validation": True,
    "ontology_change": {
        "auto_sync": False,
        "auto_scope": "additive_only",  # additive_only | all_reviewed
    },
}

_TRIGGERS = {"manual", "on_change_approved", "scheduled", "on_ontology_change"}
_MODES = {"full", "incremental", "full_incremental"}
_DELETE_MODES = {"block", "soft_delete", "tombstone"}
_DDL_MODES = {"block", "review", "auto", "ddl_only"}
_WRITE_MODES = {"append", "upsert", "merge"}
_STALE_BEHAVIORS = {"block", "review"}
_PARTIAL_FAILURE_POLICIES = {"pause_and_review", "retry"}
_IDEMPOTENCY_MODES = {"source_key_and_revision", "source_key", "target_native"}


def _bool_value(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"", "null"}:
            return default
        if normalized in {"0", "false", "no", "off", "n"}:
            return False
        if normalized in {"1", "true", "yes", "on", "y"}:
            return True
    return bool(value)


def _policy_payload(value: Mapping[str, Any] | None) -> dict[str, Any]:
    """Unwrap project and target policy envelopes without adding defaults."""

    raw = dict(value or {})
    for key in ("policy", "syncExecution", "sync_execution", "sync_execution_policy"):
        if isinstance(raw.get(key), Mapping):
            raw = dict(raw[key])
            break
    return raw


def normalize_sync_execution_policy(policy: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    raw = _policy_payload(policy)
    normalized = merge_policy(DEFAULT_SYNC_EXECUTION_POLICY, raw)
    trigger = str(normalized.get("trigger") or "manual").strip().lower()
    mode = str(normalized.get("mode") or "incremental").strip().lower()
    delete_mode = str(normalized.get("delete_mode") or "block").strip().lower()
    ddl_mode = str(normalized.get("ddl_mode") or "review").strip().lower()
    if ddl_mode == "existing_only":
        # The target-config UI historically called this safe setting
        # ``existing_only``.  At the governance boundary it means no DDL.
        ddl_mode = "block"
    write_mode = str(normalized.get("write_mode") or "upsert").strip().lower()
    stale_source_behavior = str(normalized.get("stale_source_behavior") or "block").strip().lower()
    stale_mapping_behavior = str(normalized.get("stale_mapping_behavior") or "block").strip().lower()
    partial_failure = str(normalized.get("partial_failure") or "pause_and_review").strip().lower()
    idempotency = str(normalized.get("idempotency") or "source_key_and_revision").strip().lower()
    if trigger not in _TRIGGERS:
        raise ValueError(f"trigger 不支持: {trigger}")
    if mode not in _MODES:
        raise ValueError(f"mode 不支持: {mode}")
    if delete_mode not in _DELETE_MODES:
        raise ValueError(f"delete_mode 不支持: {delete_mode}")
    if ddl_mode not in _DDL_MODES:
        raise ValueError(f"ddl_mode 不支持: {ddl_mode}")
    if write_mode not in _WRITE_MODES:
        raise ValueError(f"write_mode 不支持: {write_mode}")
    if stale_source_behavior not in _STALE_BEHAVIORS:
        raise ValueError(f"stale_source_behavior 不支持: {stale_source_behavior}")
    if stale_mapping_behavior not in _STALE_BEHAVIORS:
        raise ValueError(f"stale_mapping_behavior 不支持: {stale_mapping_behavior}")
    if partial_failure not in _PARTIAL_FAILURE_POLICIES:
        raise ValueError(f"partial_failure 不支持: {partial_failure}")
    if idempotency not in _IDEMPOTENCY_MODES:
        raise ValueError(f"idempotency 不支持: {idempotency}")
    batch_value = normalized.get("batch_size")
    parallel_value = normalized.get("max_parallelism")
    schedule_value = normalized.get("schedule_interval_seconds")
    max_batches_value = normalized.get("max_batches_per_run")
    batch_size = 1000 if batch_value in (None, "") else int(batch_value)
    max_parallelism = 1 if parallel_value in (None, "") else int(parallel_value)
    schedule_interval_seconds = 300 if schedule_value in (None, "") else int(schedule_value)
    max_batches_per_run = 20 if max_batches_value in (None, "") else int(max_batches_value)
    if batch_size < 1 or batch_size > 100000:
        raise ValueError("batch_size 必须在 1 到 100000 之间")
    if max_parallelism < 1 or max_parallelism > 32:
        raise ValueError("max_parallelism 必须在 1 到 32 之间")
    if schedule_interval_seconds < 1 or schedule_interval_seconds > 86400:
        raise ValueError("schedule_interval_seconds 必须在 1 到 86400 之间")
    if max_batches_per_run < 1 or max_batches_per_run > 1000:
        raise ValueError("max_batches_per_run 必须在 1 到 1000 之间")
    retry = dict(normalized.get("retry") or {})
    retry["max_attempts"] = max(1, min(10, int(retry.get("max_attempts") or 3)))
    retry["backoff_seconds"] = max(0, min(3600, int(retry.get("backoff_seconds") or 10)))
    targets = normalized.get("target_keys")
    if isinstance(targets, str):
        targets = [targets]
    ontology_change = dict(normalized.get("ontology_change") or {})
    ontology_change_auto_sync = _bool_value(ontology_change.get("auto_sync"), False)
    ontology_change_auto_scope = str(ontology_change.get("auto_scope") or "additive_only").strip().lower()
    if ontology_change_auto_scope not in {"additive_only", "all_reviewed"}:
        ontology_change_auto_scope = "additive_only"
    normalized.update({
        "enabled": _bool_value(normalized.get("enabled"), False),
        "trigger": trigger,
        "schedule_interval_seconds": schedule_interval_seconds,
        "max_batches_per_run": max_batches_per_run,
        "mode": mode,
        "target_keys": list(dict.fromkeys(str(item).strip() for item in (targets or []) if str(item).strip())),
        "stale_source_behavior": stale_source_behavior,
        "stale_mapping_behavior": stale_mapping_behavior,
        "write_mode": write_mode,
        "delete_mode": delete_mode,
        "ddl_mode": ddl_mode,
        "batch_size": batch_size,
        "max_parallelism": max_parallelism,
        "retry": retry,
        "idempotency": idempotency,
        "partial_failure": partial_failure,
        "require_release_validation": _bool_value(normalized.get("require_release_validation"), True),
        "ontology_change": {
            "auto_sync": ontology_change_auto_sync,
            "auto_scope": ontology_change_auto_scope,
        },
    })
    return normalized, policy_revision(normalized)


def _target_trigger_is_restrictive(base_trigger: str, target_trigger: str) -> bool:
    """Manual execution is always narrower; other automatic modes must match."""

    return target_trigger == base_trigger or target_trigger == "manual"


def _target_mode_is_restrictive(base_mode: str, target_mode: str) -> bool:
    if target_mode == base_mode:
        return True
    return base_mode == "full_incremental" and target_mode == "incremental"


def _target_delete_is_restrictive(base_mode: str, target_mode: str) -> bool:
    if target_mode == base_mode:
        return True
    # Blocking a delete path is the only portable tightening across sinks.
    return target_mode == "block"


def _target_ddl_is_restrictive(base_mode: str, target_mode: str) -> bool:
    if target_mode == base_mode:
        return True
    return target_mode == "block"


def _target_stale_behavior_is_restrictive(base_mode: str, target_mode: str) -> bool:
    if target_mode == base_mode:
        return True
    return target_mode == "block"


def resolve_target_sync_execution_policy(
    project_policy: Mapping[str, Any] | None,
    target_policy: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Resolve a target override without allowing it to relax project gates.

    Target configuration is a lower-level execution contract.  It may opt a
    target out, reduce batch/concurrency, add validation, or block dangerous
    writes.  It must never turn a project-manual policy into auto execution,
    enable deletes that the project blocked, or loosen freshness gates.
    """

    base, project_revision = normalize_sync_execution_policy(project_policy)
    override = _policy_payload(target_policy)
    candidate, target_revision = normalize_sync_execution_policy(
        merge_policy(base, override)
    )
    # A target cannot enable change sync when its project disabled it.
    target_enabled = _bool_value(override.get("enabled"), base["enabled"])
    candidate["enabled"] = bool(base["enabled"] and target_enabled)

    violations: list[str] = []
    # An explicitly disabled target is an opt-out, so its other fields do not
    # participate in an execution decision until it is enabled again.
    if candidate["enabled"]:
        if "trigger" in override and not _target_trigger_is_restrictive(base["trigger"], candidate["trigger"]):
            violations.append("trigger")
        if "mode" in override and not _target_mode_is_restrictive(base["mode"], candidate["mode"]):
            violations.append("mode")
        if "delete_mode" in override and not _target_delete_is_restrictive(base["delete_mode"], candidate["delete_mode"]):
            violations.append("delete_mode")
        if "ddl_mode" in override and not _target_ddl_is_restrictive(base["ddl_mode"], candidate["ddl_mode"]):
            violations.append("ddl_mode")
        for key in ("stale_source_behavior", "stale_mapping_behavior"):
            if key in override and not _target_stale_behavior_is_restrictive(base[key], candidate[key]):
                violations.append(key)
        if "batch_size" in override and candidate["batch_size"] > base["batch_size"]:
            violations.append("batch_size")
        if "max_parallelism" in override and candidate["max_parallelism"] > base["max_parallelism"]:
            violations.append("max_parallelism")
        target_retry = dict(candidate.get("retry") or {})
        base_retry = dict(base.get("retry") or {})
        if isinstance(override.get("retry"), Mapping) and int(target_retry["max_attempts"]) > int(base_retry["max_attempts"]):
            violations.append("retry.max_attempts")
        if "require_release_validation" in override and not candidate["require_release_validation"] and base["require_release_validation"]:
            violations.append("require_release_validation")
        if "partial_failure" in override and base["partial_failure"] == "pause_and_review" and candidate["partial_failure"] != "pause_and_review":
            violations.append("partial_failure")
        if "idempotency" in override and candidate["idempotency"] != base["idempotency"]:
            violations.append("idempotency")

    effective_revision = policy_revision(candidate)
    return {
        "allowed": not violations,
        "policy": candidate,
        "policy_revision": effective_revision,
        "project_policy_revision": project_revision,
        "target_policy_revision": target_revision,
        "violations": sorted(set(violations)),
    }


def validate_target_policy(policy: Mapping[str, Any] | None, capabilities: Mapping[str, Any] | None) -> dict[str, Any]:
    normalized, revision = normalize_sync_execution_policy(policy)
    caps = dict(capabilities or {})
    missing: list[str] = []
    if normalized["mode"] in {"incremental", "full_incremental"} and not caps.get("incremental"):
        missing.append("incremental")
    if normalized["write_mode"] in {"upsert", "merge"} and not caps.get("upsert"):
        missing.append("upsert")
    if normalized["delete_mode"] in {"soft_delete", "tombstone"} and not (caps.get("delete") or caps.get("tombstone")):
        missing.append("delete")
    ddl = "auto" if caps.get("ddl") is True else str(caps.get("ddl") or "block").lower()
    if normalized["ddl_mode"] == "auto" and ddl != "auto":
        missing.append("ddl_auto")
    if normalized["idempotency"] and not caps.get("idempotency", False):
        missing.append("idempotency")
    return {
        "allowed": not missing,
        "missing_capabilities": sorted(set(missing)),
        "policy": normalized,
        "policy_revision": revision,
    }


__all__ = [
    "DEFAULT_SYNC_EXECUTION_POLICY",
    "normalize_sync_execution_policy",
    "resolve_target_sync_execution_policy",
    "validate_target_policy",
]
