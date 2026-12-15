"""Target-scoped execution-policy validation and merge contract.

The main backend owns the project policy.  This module owns the target-side
override stored in ``publish_targets.config.sync_execution_policy`` and keeps
the contract executable by the data-sync service without creating a second
release path.
"""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping


TARGET_SYNC_EXECUTION_POLICY_CONTRACT = "data-sync-target-execution-policy/v1"

DEFAULT_SYNC_EXECUTION_POLICY: dict[str, Any] = {
    "enabled": False,
    "trigger": "manual",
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
}

_TRIGGERS = {"manual", "on_change_approved", "scheduled", "on_ontology_change"}
_MODES = {"full", "incremental", "full_incremental"}
_DELETE_MODES = {"block", "soft_delete", "tombstone"}
_DDL_MODES = {"block", "review", "auto", "ddl_only"}
_STALE_BEHAVIORS = {"block", "review"}
_WRITE_MODES = {"upsert", "append", "merge"}
_PARTIAL_FAILURES = {"pause_and_review", "retry"}
_IDEMPOTENCY_MODES = {"source_key_and_revision", "source_key", "target_native"}


def policy_revision(policy: Mapping[str, Any]) -> str:
    encoded = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def _deep_merge(base: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(base))
    for key, value in dict(patch).items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = _deep_merge(dict(result[key]), value)
        else:
            result[key] = deepcopy(value)
    return result


def _unwrap_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = dict(policy or {})
    for key in ("policy", "syncExecution", "sync_execution", "sync_execution_policy"):
        nested = raw.get(key)
        if isinstance(nested, Mapping):
            return dict(nested)
    return raw


def _bool(value: Any, *, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
    if value in {0, 1}:
        return bool(value)
    raise ValueError(f"{field} must be a boolean")


def _bounded_int(value: Any, *, field: str, default: int, minimum: int, maximum: int) -> int:
    if value in (None, ""):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer") from exc
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{field} must be between {minimum} and {maximum}")
    return parsed


def _enum(value: Any, *, field: str, allowed: set[str], default: str) -> str:
    normalized = str(value if value not in (None, "") else default).strip().lower()
    if normalized not in allowed:
        raise ValueError(f"{field} is not supported: {normalized}")
    return normalized


def normalize_target_sync_execution_policy(
    policy: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Normalize one target policy into the cross-service policy contract."""

    raw = _unwrap_policy(policy)
    normalized = _deep_merge(DEFAULT_SYNC_EXECUTION_POLICY, raw)
    legacy_ddl = str(normalized.get("ddl_mode") or "").strip().lower()
    if legacy_ddl == "existing_only":
        normalized["ddl_mode"] = "block"

    retry = normalized.get("retry")
    retry = dict(retry) if isinstance(retry, Mapping) else {}
    target_keys = normalized.get("target_keys")
    if isinstance(target_keys, str):
        target_keys = [target_keys]
    if not isinstance(target_keys, (list, tuple, set)):
        raise ValueError("target_keys must be a list")

    normalized.update(
        {
            "enabled": _bool(normalized.get("enabled"), field="enabled"),
            "trigger": _enum(
                normalized.get("trigger"),
                field="trigger",
                allowed=_TRIGGERS,
                default="manual",
            ),
            "mode": _enum(
                normalized.get("mode"),
                field="mode",
                allowed=_MODES,
                default="incremental",
            ),
            "target_keys": list(
                dict.fromkeys(
                    str(item).strip() for item in target_keys if str(item).strip()
                )
            ),
            "stale_source_behavior": _enum(
                normalized.get("stale_source_behavior"),
                field="stale_source_behavior",
                allowed=_STALE_BEHAVIORS,
                default="block",
            ),
            "stale_mapping_behavior": _enum(
                normalized.get("stale_mapping_behavior"),
                field="stale_mapping_behavior",
                allowed=_STALE_BEHAVIORS,
                default="block",
            ),
            "write_mode": _enum(
                normalized.get("write_mode"),
                field="write_mode",
                allowed=_WRITE_MODES,
                default="upsert",
            ),
            "delete_mode": _enum(
                normalized.get("delete_mode"),
                field="delete_mode",
                allowed=_DELETE_MODES,
                default="block",
            ),
            "ddl_mode": _enum(
                normalized.get("ddl_mode"),
                field="ddl_mode",
                allowed=_DDL_MODES,
                default="review",
            ),
            "batch_size": _bounded_int(
                normalized.get("batch_size"),
                field="batch_size",
                default=1000,
                minimum=1,
                maximum=100000,
            ),
            "max_parallelism": _bounded_int(
                normalized.get("max_parallelism"),
                field="max_parallelism",
                default=1,
                minimum=1,
                maximum=32,
            ),
            "idempotency": _enum(
                normalized.get("idempotency"),
                field="idempotency",
                allowed=_IDEMPOTENCY_MODES,
                default="source_key_and_revision",
            ),
            "partial_failure": _enum(
                normalized.get("partial_failure"),
                field="partial_failure",
                allowed=_PARTIAL_FAILURES,
                default="pause_and_review",
            ),
            "require_release_validation": _bool(
                normalized.get("require_release_validation"),
                field="require_release_validation",
            ),
            "retry": {
                "max_attempts": _bounded_int(
                    retry.get("max_attempts"),
                    field="retry.max_attempts",
                    default=3,
                    minimum=1,
                    maximum=10,
                ),
                "backoff_seconds": _bounded_int(
                    retry.get("backoff_seconds"),
                    field="retry.backoff_seconds",
                    default=10,
                    minimum=0,
                    maximum=3600,
                ),
            },
        }
    )
    return normalized, policy_revision(normalized)


def target_policy_override(config: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(config, Mapping):
        return None
    policy = config.get("sync_execution_policy")
    return dict(policy) if isinstance(policy, Mapping) else None


def validate_target_sync_execution_policy(
    policy: Mapping[str, Any] | None,
    capabilities: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Validate a target policy against its plugin's declared capabilities."""

    normalized, revision = normalize_target_sync_execution_policy(policy)
    caps = dict(capabilities or {})
    missing: list[str] = []
    if normalized["enabled"]:
        if normalized["mode"] in {"incremental", "full_incremental"} and not caps.get("incremental"):
            missing.append("incremental")
        if normalized["write_mode"] in {"upsert", "merge"} and not caps.get("upsert"):
            missing.append("upsert")
        if normalized["delete_mode"] == "soft_delete" and not caps.get("delete"):
            missing.append("delete")
        if normalized["delete_mode"] == "tombstone" and not caps.get("tombstone"):
            missing.append("delete")
        ddl = "auto" if caps.get("ddl") is True else str(caps.get("ddl") or "block").strip().lower()
        if normalized["ddl_mode"] in {"auto", "ddl_only"} and ddl != "auto":
            missing.append("ddl_auto")
        if normalized["idempotency"] != "none" and not caps.get("idempotency", False):
            missing.append("idempotency")
        max_parallelism = caps.get("max_parallelism")
        if max_parallelism not in (None, ""):
            try:
                supported_parallelism = max(1, int(max_parallelism))
            except (TypeError, ValueError):
                supported_parallelism = 1
            if normalized["max_parallelism"] > supported_parallelism:
                missing.append("max_parallelism")
        max_batch_size = caps.get("max_batch_size")
        if max_batch_size not in (None, ""):
            try:
                supported_batch_size = max(1, int(max_batch_size))
            except (TypeError, ValueError):
                supported_batch_size = 1
            if normalized["batch_size"] > supported_batch_size:
                missing.append("batch_size")
    return {
        "contract": TARGET_SYNC_EXECUTION_POLICY_CONTRACT,
        "allowed": not missing,
        "missing_capabilities": sorted(set(missing)),
        "policy": normalized,
        "policy_revision": revision,
    }


def _restrictive_value(
    project_value: str,
    target_value: str,
    *,
    ranks: Mapping[str, int],
    field: str,
    violations: list[str],
) -> str:
    project_rank = ranks[project_value]
    target_rank = ranks[target_value]
    if target_rank > project_rank:
        violations.append(field)
        return project_value
    if target_rank == project_rank and target_value != project_value:
        violations.append(field)
        return project_value
    return target_value


def resolve_target_sync_execution_policy(
    project_policy: Mapping[str, Any] | None,
    target_policy: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Intersect a target override with a project policy without broadening it.

    ``allowed`` remains false when the submitted target override attempts to
    loosen a project gate.  ``policy`` still contains the conservative effective
    policy so callers can display exactly what would be applied.
    """

    project, project_revision = normalize_target_sync_execution_policy(project_policy)
    target, target_revision = normalize_target_sync_execution_policy(target_policy)
    violations: list[str] = []
    effective = deepcopy(project)
    effective["enabled"] = bool(project["enabled"] and target["enabled"])

    if target["trigger"] == project["trigger"]:
        effective["trigger"] = project["trigger"]
    elif target["trigger"] == "manual":
        effective["trigger"] = "manual"
    else:
        violations.append("trigger")
        effective["trigger"] = project["trigger"]

    if target["mode"] == project["mode"]:
        effective["mode"] = project["mode"]
    elif project["mode"] == "full_incremental" and target["mode"] == "incremental":
        effective["mode"] = "incremental"
    else:
        violations.append("mode")
        effective["mode"] = project["mode"]

    effective["stale_source_behavior"] = _restrictive_value(
        project["stale_source_behavior"],
        target["stale_source_behavior"],
        ranks={"block": 0, "review": 1},
        field="stale_source_behavior",
        violations=violations,
    )
    effective["stale_mapping_behavior"] = _restrictive_value(
        project["stale_mapping_behavior"],
        target["stale_mapping_behavior"],
        ranks={"block": 0, "review": 1},
        field="stale_mapping_behavior",
        violations=violations,
    )
    effective["write_mode"] = _restrictive_value(
        project["write_mode"],
        target["write_mode"],
        ranks={"upsert": 0, "merge": 0, "append": 1},
        field="write_mode",
        violations=violations,
    )
    effective["delete_mode"] = _restrictive_value(
        project["delete_mode"],
        target["delete_mode"],
        ranks={"block": 0, "soft_delete": 1, "tombstone": 1},
        field="delete_mode",
        violations=violations,
    )
    effective["ddl_mode"] = _restrictive_value(
        project["ddl_mode"],
        target["ddl_mode"],
        ranks={"block": 0, "ddl_only": 0, "review": 1, "auto": 2},
        field="ddl_mode",
        violations=violations,
    )
    effective["partial_failure"] = _restrictive_value(
        project["partial_failure"],
        target["partial_failure"],
        ranks={"pause_and_review": 0, "retry": 1},
        field="partial_failure",
        violations=violations,
    )
    if target["idempotency"] != project["idempotency"]:
        violations.append("idempotency")
    effective["idempotency"] = project["idempotency"]
    if project["require_release_validation"] and not target["require_release_validation"]:
        violations.append("require_release_validation")
    effective["require_release_validation"] = bool(
        project["require_release_validation"] or target["require_release_validation"]
    )
    if target["batch_size"] > project["batch_size"]:
        violations.append("batch_size")
    effective["batch_size"] = min(project["batch_size"], target["batch_size"])
    if target["max_parallelism"] > project["max_parallelism"]:
        violations.append("max_parallelism")
    effective["max_parallelism"] = min(project["max_parallelism"], target["max_parallelism"])
    if target["retry"]["max_attempts"] > project["retry"]["max_attempts"]:
        violations.append("retry.max_attempts")
    if target["retry"]["backoff_seconds"] < project["retry"]["backoff_seconds"]:
        violations.append("retry.backoff_seconds")
    effective["retry"] = {
        "max_attempts": min(project["retry"]["max_attempts"], target["retry"]["max_attempts"]),
        "backoff_seconds": max(project["retry"]["backoff_seconds"], target["retry"]["backoff_seconds"]),
    }
    effective["target_keys"] = list(project.get("target_keys") or [])
    return {
        "contract": TARGET_SYNC_EXECUTION_POLICY_CONTRACT,
        "allowed": not violations,
        "violations": sorted(set(violations)),
        "policy": effective,
        "policy_revision": policy_revision(effective),
        "project_policy_revision": project_revision,
        "target_policy_revision": target_revision,
    }


def build_target_policy_read_model(
    config: Mapping[str, Any] | None,
    capabilities: Mapping[str, Any] | None,
) -> dict[str, Any]:
    override = target_policy_override(config)
    if override is None:
        policy, revision = normalize_target_sync_execution_policy()
        return {
            "contract": TARGET_SYNC_EXECUTION_POLICY_CONTRACT,
            "configured": False,
            "allowed": True,
            "missing_capabilities": [],
            "capabilities": dict(capabilities or {}),
            "policy": policy,
            "policy_revision": revision,
        }
    result = validate_target_sync_execution_policy(override, capabilities)
    return {
        **result,
        "configured": True,
        "capabilities": dict(capabilities or {}),
    }


__all__ = [
    "DEFAULT_SYNC_EXECUTION_POLICY",
    "TARGET_SYNC_EXECUTION_POLICY_CONTRACT",
    "build_target_policy_read_model",
    "normalize_target_sync_execution_policy",
    "policy_revision",
    "resolve_target_sync_execution_policy",
    "target_policy_override",
    "validate_target_sync_execution_policy",
]
