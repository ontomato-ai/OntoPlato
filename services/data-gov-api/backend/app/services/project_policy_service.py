"""项目级数据接入策略服务。"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project
from app.log_config import get_logger
from services.source_change_policy import resolve_policy
from services.sync_execution_policy import (
    DEFAULT_SYNC_EXECUTION_POLICY,
    normalize_sync_execution_policy,
)

logger = get_logger(__name__)


DEFAULT_PROJECT_POLICY: Dict[str, Any] = {
    "dataAccessDefaults": {
        "previewRows": 100,
        "samplingStrategy": "spread",
        "excelFullMirrorThreshold": 20,
        "schemaBufferWindow": "2 小时",
        "notifyChannel": "站内信 + 企业微信",
        "polarDefaultMode": "增量监听 + 结构快照",
    },
    # Keep source-change policy in the existing project policy document. A
    # datasource-specific override is merged by the data-access API.
    "sourceChange": {
        "schema": {
            "non_breaking": "review",
            "conditional": "review",
            "breaking": "block",
            "unknown": "block",
            "max_changes_per_run": 100,
            "rename_requires_identity": True,
        },
        "data": {
            "mode": "disabled",
            "require_stable_identity": True,
            "delete_confirmations": 2,
            "delete_max_count": 1000,
            "delete_max_ratio": 20,
        },
        "approval": {
            "required_for": ["conditional", "breaking"],
            "approval_scope": "single",
            "allow_waiver": False,
        },
    },
    "syncExecution": deepcopy(DEFAULT_SYNC_EXECUTION_POLICY),
}


def _deep_merge(base: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """递归合并项目策略，保证缺省字段完整。"""
    merged: Dict[str, Any] = deepcopy(base)
    for key, value in (incoming or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _extract_policy_from_project(project: Project | None) -> Dict[str, Any]:
    """从项目配置中提取策略字段。"""
    if not project:
        return {}
    config = dict(project.config or {})
    return dict(config.get("project_policy") or {})


async def get_project_policy(db: AsyncSession, project_id: int) -> Dict[str, Any]:
    """获取项目数据接入策略；若未配置则返回标准默认值。"""
    project = await db.get(Project, project_id)
    stored = _extract_policy_from_project(project)
    return _deep_merge(DEFAULT_PROJECT_POLICY, stored)


# 预览/抽样默认值：项目策略 dataAccessDefaults 里的两个键过去只是「声明未消费」，
# 现在由 preview_data 工具与预览接口作为默认值使用（2026-09-29 生效）。
PREVIEW_ROWS_MIN = 1
PREVIEW_ROWS_MAX = 500
PREVIEW_SAMPLING_STRATEGIES = frozenset({"first_n", "spread", "random", "stratified", "reservoir"})


def resolve_data_access_defaults(policy: Dict[str, Any] | None) -> Dict[str, Any]:
    """把项目策略里的接入默认值收敛为可用值（非法值一律忽略，不静默改写用户配置）。

    - ``previewRows`` → ``preview_rows``：夹在 [1, 500]；
    - ``samplingStrategy`` → ``sampling_strategy``：只接受已知策略名，未知值返回 None。
    """
    defaults = dict((policy or {}).get("dataAccessDefaults") or {})
    preview_rows: int | None = None
    raw_rows = defaults.get("previewRows")
    if raw_rows not in (None, ""):
        try:
            preview_rows = max(PREVIEW_ROWS_MIN, min(int(raw_rows), PREVIEW_ROWS_MAX))
        except (TypeError, ValueError):
            preview_rows = None
    strategy = str(defaults.get("samplingStrategy") or "").strip().lower()
    return {
        "preview_rows": preview_rows,
        "sampling_strategy": strategy if strategy in PREVIEW_SAMPLING_STRATEGIES else None,
    }


async def save_project_policy(
    db: AsyncSession,
    project_id: int,
    policy_data: Dict[str, Any],
) -> Dict[str, Any]:
    """保存项目数据接入策略，并返回归一化后的结果。"""
    project = await db.get(Project, project_id)
    if not project:
        raise ValueError(f"project not found: {project_id}")

    incoming = policy_data or {}
    # Keep the legacy endpoint's dataAccessDefaults-only payload compatible,
    # while preserving sourceChange when a complete policy is submitted.
    if any(key in incoming for key in ("dataAccessDefaults", "sourceChange", "source_change", "autoIncremental")):
        policy_patch = dict(incoming)
    else:
        policy_patch = {"dataAccessDefaults": incoming}
    if "source_change" in policy_patch and "sourceChange" not in policy_patch:
        policy_patch["sourceChange"] = policy_patch.pop("source_change")
    if "sync_execution" in policy_patch and "syncExecution" not in policy_patch:
        policy_patch["syncExecution"] = policy_patch.pop("sync_execution")
    if "syncExecution" in policy_patch:
        normalized_sync, _revision = normalize_sync_execution_policy(
            policy_patch.get("syncExecution") if isinstance(policy_patch.get("syncExecution"), dict) else {}
        )
        policy_patch["syncExecution"] = normalized_sync
    normalized = _deep_merge(
        _deep_merge(DEFAULT_PROJECT_POLICY, _extract_policy_from_project(project)),
        policy_patch,
    )
    config = dict(project.config or {})
    config["project_policy"] = normalized
    project.config = config
    await db.commit()
    await db.refresh(project)
    return normalized


def _source_change_policy_payload(policy: Dict[str, Any]) -> Dict[str, Any]:
    """Return the effective source-change policy and immutable revision."""
    source_change = dict(policy.get("sourceChange") or policy.get("source_change") or {})
    resolved, revision = resolve_policy(source_change)
    return {
        "policy": resolved,
        "sourceChange": resolved,
        "policy_revision": revision,
        "revision": revision,
    }


def _compute_sync_next_run_at(policy: Dict[str, Any], runtime: Dict[str, Any]) -> str | None:
    """推算 trigger=scheduled 的下游同步策略「下次执行时间」，供主前端排期展示。"""
    if str((policy or {}).get("trigger") or "").strip().lower() != "scheduled":
        return None
    interval = max(1, int((policy or {}).get("schedule_interval_seconds") or 300))
    last_raw = (runtime or {}).get("last_scheduled_at")
    now = datetime.now(timezone.utc)
    last = None
    if last_raw:
        try:
            parsed = datetime.fromisoformat(str(last_raw).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            last = parsed.astimezone(timezone.utc)
        except (TypeError, ValueError):
            last = None
    next_run = (last + timedelta(seconds=interval)) if last is not None else (now + timedelta(seconds=interval))
    if next_run < now:
        next_run = now
    return next_run.isoformat()


def _sync_execution_policy_payload(policy: Dict[str, Any]) -> Dict[str, Any]:
    """Return the project-level downstream execution contract and revision."""

    sync_execution = dict(policy.get("syncExecution") or policy.get("sync_execution") or {})
    resolved, revision = normalize_sync_execution_policy(sync_execution)
    runtime = dict(policy.get("syncExecutionRuntime") or {})
    next_run_at = _compute_sync_next_run_at(resolved, runtime)
    return {
        "policy": resolved,
        "syncExecution": resolved,
        "policy_revision": revision,
        "revision": revision,
        "next_run_at": next_run_at,
        "schedule_status": (
            "scheduled" if (resolved["enabled"] and resolved["trigger"] == "scheduled")
            else ("paused" if not resolved["enabled"] else "inactive")
        ),
    }


async def get_source_change_policy(db: AsyncSession, project_id: int) -> Dict[str, Any]:
    """Read the effective project source-change policy with its revision."""
    return _source_change_policy_payload(await get_project_policy(db, project_id))


async def save_source_change_policy(
    db: AsyncSession,
    project_id: int,
    policy_data: Dict[str, Any],
    *,
    expected_revision: str | None = None,
) -> Dict[str, Any]:
    """Replace only ``sourceChange`` and return the new revision.

    The caller may submit the policy itself or the response envelope's
    ``policy``/``sourceChange`` field. Revision checks prevent silent writes
    from two browser tabs editing the same policy.
    """
    project = await db.get(Project, project_id)
    if not project:
        raise ValueError(f"project not found: {project_id}")

    current = await get_source_change_policy(db, project_id)
    if expected_revision and str(expected_revision) != str(current["policy_revision"]):
        raise ValueError("source-change policy revision is stale")

    incoming = policy_data or {}
    source_change = incoming.get("policy") if isinstance(incoming.get("policy"), dict) else None
    if source_change is None:
        source_change = incoming.get("sourceChange") if isinstance(incoming.get("sourceChange"), dict) else None
    if source_change is None:
        source_change = incoming.get("source_change") if isinstance(incoming.get("source_change"), dict) else None
    if source_change is None:
        source_change = incoming
    # Response metadata is not part of the policy document itself.
    source_change = {
        key: value
        for key, value in dict(source_change or {}).items()
        if key not in {"policy_revision", "revision", "expected_revision", "expected_policy_revision"}
    }
    resolved, _ = resolve_policy(source_change)

    config = dict(project.config or {})
    stored_policy = _deep_merge(DEFAULT_PROJECT_POLICY, dict(config.get("project_policy") or {}))
    stored_policy["sourceChange"] = resolved
    config["project_policy"] = stored_policy
    project.config = config
    await db.commit()
    await db.refresh(project)
    return _source_change_policy_payload(stored_policy)


async def get_sync_execution_policy(db: AsyncSession, project_id: int) -> Dict[str, Any]:
    """Read the effective project-level downstream sync policy."""

    return _sync_execution_policy_payload(await get_project_policy(db, project_id))


async def save_sync_execution_policy(
    db: AsyncSession,
    project_id: int,
    policy_data: Dict[str, Any],
    *,
    expected_revision: str | None = None,
) -> Dict[str, Any]:
    """Replace only ``syncExecution`` with a compare-and-swap guard."""

    project = await db.get(Project, project_id)
    if not project:
        raise ValueError(f"project not found: {project_id}")

    current = await get_sync_execution_policy(db, project_id)
    if expected_revision and str(expected_revision) != str(current["policy_revision"]):
        raise ValueError("sync-execution policy revision is stale")

    incoming = dict(policy_data or {})
    sync_execution = incoming.get("policy") if isinstance(incoming.get("policy"), dict) else None
    if sync_execution is None:
        sync_execution = incoming.get("syncExecution") if isinstance(incoming.get("syncExecution"), dict) else None
    if sync_execution is None:
        sync_execution = incoming.get("sync_execution") if isinstance(incoming.get("sync_execution"), dict) else None
    if sync_execution is None:
        sync_execution = incoming
    sync_execution = {
        key: value
        for key, value in dict(sync_execution or {}).items()
        if key not in {"policy_revision", "revision", "expected_revision", "expected_policy_revision"}
    }
    resolved, _revision = normalize_sync_execution_policy(sync_execution)

    config = dict(project.config or {})
    stored_policy = _deep_merge(DEFAULT_PROJECT_POLICY, dict(config.get("project_policy") or {}))
    stored_policy["syncExecution"] = resolved
    config["project_policy"] = stored_policy
    project.config = config
    await db.commit()
    await db.refresh(project)
    return _sync_execution_policy_payload(stored_policy)
