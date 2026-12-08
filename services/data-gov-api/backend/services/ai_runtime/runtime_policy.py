"""Persistent, user-visible timeout policy for the unified AI runtime.

Model request timeouts belong to each model slot.  The values in this module
describe the surrounding Harness execution lifecycle and are shared by the
API process, workers, watchdog, and diagnostics.  A single JSON setting keeps
the policy atomic while the environment remains a useful deployment default.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.roles import SystemSetting


RUNTIME_POLICY_KEY = "ai_runtime.timeout_policy"
RUNTIME_POLICY_CATEGORY = "ai_runtime"

POLICY_FIELDS = (
    "model_first_token_timeout_seconds",
    "model_idle_timeout_seconds",
    "tool_idle_timeout_seconds",
    "queue_timeout_seconds",
    "run_timeout_seconds",
    "model_max_retries",
    "model_retry_backoff_base_seconds",
    "model_retry_backoff_max_seconds",
)

# 可缺省的策略字段（None = 不覆盖，按场景默认）。**超时与模型档案解耦的落点**：
# 单次模型请求的超时属于"调用场景的耐受度"，默认由这里统一给（不再要求每个
# 模型档案都填一遍）；模型档案上的 `timeout_seconds` 只是可选覆盖。
OPTIONAL_POLICY_FIELDS = ("model_request_timeout_seconds",)

# Keep limits explicit so a setting cannot accidentally turn a worker into an
# unbounded process.  The upper bound is deliberately above the shipped
# defaults to support slow, private model gateways.
POLICY_LIMITS = {
    "model_first_token_timeout_seconds": (30, 86_400),
    "model_idle_timeout_seconds": (15, 86_400),
    "tool_idle_timeout_seconds": (30, 86_400),
    "queue_timeout_seconds": (30, 86_400),
    "run_timeout_seconds": (60, 86_400),
    # 模型请求自动重试：0 表示不重试；上限 10 防止无限重试放大下游压力。
    "model_max_retries": (0, 10),
    "model_retry_backoff_base_seconds": (0, 60),
    "model_retry_backoff_max_seconds": (0, 300),
    # 单次模型请求上限：与 llm_configs 的 timeout 覆盖同一区间（30..3600 秒）。
    "model_request_timeout_seconds": (30, 3_600),
}

POLICY_LABELS = {
    "model_first_token_timeout_seconds": "首段有效响应等待",
    "model_idle_timeout_seconds": "连续无输出",
    "tool_idle_timeout_seconds": "工具无进展超时",
    "queue_timeout_seconds": "最大排队等待时间",
    "run_timeout_seconds": "整轮任务最长运行时间",
    "model_max_retries": "模型请求最大重试次数",
    "model_retry_backoff_base_seconds": "重试退避基础间隔",
    "model_retry_backoff_max_seconds": "重试退避最大间隔",
    "model_request_timeout_seconds": "模型请求超时",
}


class RuntimePolicyValidationError(ValueError):
    """Raised when a runtime policy cannot be safely normalized."""


def environment_runtime_policy() -> dict[str, Any]:
    """Return the deployment defaults currently exposed by ``app.config``.

    `model_request_timeout_seconds` 默认是 **None**（不覆盖 → 用场景默认
    300/60/30，见 `services.llm_service.SCENE_TIMEOUT_SECONDS`）。
    """
    return {
        "model_first_token_timeout_seconds": _setting_int(
            "AI_RUNTIME_MODEL_FIRST_TOKEN_TIMEOUT_SECONDS", 300
        ),
        "model_idle_timeout_seconds": _setting_int(
            "AI_RUNTIME_MODEL_IDLE_TIMEOUT_SECONDS", 180
        ),
        "tool_idle_timeout_seconds": _setting_int(
            "AI_RUNTIME_TOOL_IDLE_TIMEOUT_SECONDS", 300
        ),
        "queue_timeout_seconds": _setting_int(
            "AI_RUNTIME_QUEUE_TIMEOUT_SECONDS", 1800
        ),
        "run_timeout_seconds": _setting_int(
            "AI_RUNTIME_RUN_TIMEOUT_SECONDS", 3600
        ),
        "model_max_retries": _setting_int(
            "AI_RUNTIME_MODEL_MAX_RETRIES", 3
        ),
        "model_retry_backoff_base_seconds": _setting_int(
            "AI_RUNTIME_MODEL_RETRY_BACKOFF_BASE_SECONDS", 2
        ),
        "model_retry_backoff_max_seconds": _setting_int(
            "AI_RUNTIME_MODEL_RETRY_BACKOFF_MAX_SECONDS", 30
        ),
        "model_request_timeout_seconds": _setting_optional_int(
            "AI_RUNTIME_MODEL_REQUEST_TIMEOUT_SECONDS"
        ),
    }


def normalize_runtime_policy(
    value: Optional[Mapping[str, Any]] = None,
    *,
    base: Optional[Mapping[str, Any]] = None,
    strict: bool = False,
) -> dict[str, int]:
    """Normalize a partial policy and enforce lifecycle invariants.

    ``strict`` is used by the write API and reports a useful validation error;
    reads use the forgiving path so a malformed historical setting cannot
    prevent the backend from starting.
    """
    defaults = dict(base or environment_runtime_policy())
    raw = value if isinstance(value, Mapping) else {}
    result: dict[str, int] = {}

    for field in POLICY_FIELDS:
        candidate = raw.get(field, defaults.get(field))
        minimum, maximum = POLICY_LIMITS[field]
        try:
            numeric = int(float(candidate))
        except (TypeError, ValueError, OverflowError):
            if strict and field in raw:
                raise RuntimePolicyValidationError(f"{POLICY_LABELS[field]}必须是有效整数")
            numeric = int(defaults.get(field, minimum))
        if numeric < minimum or numeric > maximum:
            if strict and field in raw:
                raise RuntimePolicyValidationError(
                    f"{POLICY_LABELS[field]}必须在 {minimum} 到 {maximum} 秒之间"
                )
            numeric = max(minimum, min(numeric, maximum))
        result[field] = numeric

    longest_stage = max(
        result["model_first_token_timeout_seconds"],
        result["model_idle_timeout_seconds"],
        result["tool_idle_timeout_seconds"],
    )
    if result["run_timeout_seconds"] < longest_stage:
        if strict:
            raise RuntimePolicyValidationError("整轮任务最长运行时间不能小于任一阶段超时")
        result["run_timeout_seconds"] = longest_stage
    result["model_request_timeout_seconds"] = _normalize_optional_timeout(
        raw.get("model_request_timeout_seconds", defaults.get("model_request_timeout_seconds")),
        strict=strict and "model_request_timeout_seconds" in raw,
    )
    # 不变量（2026-10-08）：单次请求超时不能小于"首段有效响应等待"，否则首 token
    # 看护永远不会触发、请求会被更短的 HTTP 超时先杀掉（历史上两处口径互不约束）。
    request_timeout = result["model_request_timeout_seconds"]
    if request_timeout is not None and request_timeout < longest_stage:
        if strict:
            raise RuntimePolicyValidationError(
                "模型请求超时必须不小于首段有效响应等待（"
                f"{POLICY_LABELS['model_first_token_timeout_seconds']}）"
            )
        result["model_request_timeout_seconds"] = None
    return result


def _normalize_optional_timeout(value: Any, *, strict: bool) -> int | None:
    """可缺省的超时（None/空 = 不覆盖，按场景默认）。"""
    if value in (None, ""):
        return None
    minimum, maximum = POLICY_LIMITS["model_request_timeout_seconds"]
    try:
        numeric = int(float(value))
    except (TypeError, ValueError, OverflowError):
        if strict:
            raise RuntimePolicyValidationError(
                f"{POLICY_LABELS['model_request_timeout_seconds']}必须是有效整数"
            )
        return None
    if numeric < minimum or numeric > maximum:
        if strict:
            raise RuntimePolicyValidationError(
                f"{POLICY_LABELS['model_request_timeout_seconds']}必须在 {minimum} 到 {maximum} 秒之间"
            )
        return max(minimum, min(numeric, maximum))
    return numeric


def runtime_policy_metadata(
    policy: Mapping[str, Any],
    *,
    source: str = "environment",
    updated_at: Any = None,
) -> dict[str, Any]:
    """Build the stable API payload used by settings and diagnostics views."""
    normalized = normalize_runtime_policy(policy)
    defaults = normalize_runtime_policy(environment_runtime_policy())
    return {
        "policy": normalized,
        "defaults": defaults,
        "source": source,
        "updated_at": updated_at.isoformat() if hasattr(updated_at, "isoformat") else updated_at,
        # 未设置模型请求超时时的"按场景默认"，让前端能显示"当前生效 X 秒"。
        "model_request_timeout_scene_defaults": _scene_request_timeout_defaults(),
    }


def _scene_request_timeout_defaults() -> dict[str, int]:
    """场景默认的模型请求超时（口径唯一事实源仍是 llm_service.SCENE_TIMEOUT_SECONDS）。"""
    from services.llm_service import SCENE_TIMEOUT_SECONDS

    return dict(SCENE_TIMEOUT_SECONDS)


async def get_runtime_policy(
    db: Optional[AsyncSession] = None,
) -> dict[str, Any]:
    """Read the effective policy, falling back safely to environment defaults."""
    defaults = environment_runtime_policy()
    if db is None:
        return normalize_runtime_policy(defaults)

    try:
        result = await db.execute(
            select(SystemSetting).where(
                SystemSetting.key == RUNTIME_POLICY_KEY,
            )
        )
        setting = result.scalar_one_or_none()
        if setting is None or not setting.value or not bool(setting.is_active):
            return normalize_runtime_policy(defaults)
        try:
            payload = json.loads(setting.value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return normalize_runtime_policy(defaults)
        return normalize_runtime_policy(payload, base=defaults)
    except Exception:
        # Policy reads must never take the runtime down if a replica has a
        # transient database problem; the next request will retry the read.
        return normalize_runtime_policy(defaults)


async def get_runtime_policy_metadata(db: AsyncSession) -> dict[str, Any]:
    """Read policy plus provenance for settings/diagnostics responses."""
    defaults = environment_runtime_policy()
    result = await db.execute(
        select(SystemSetting).where(
            SystemSetting.key == RUNTIME_POLICY_KEY,
        )
    )
    setting = result.scalar_one_or_none()
    if setting is None or not setting.value or not bool(setting.is_active):
        return runtime_policy_metadata(defaults, source="environment")
    try:
        payload = json.loads(setting.value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return runtime_policy_metadata(defaults, source="environment_invalid")
    return {
        **runtime_policy_metadata(
            normalize_runtime_policy(payload, base=defaults),
            source="database",
            updated_at=setting.updated_at,
        ),
        "setting_id": setting.id,
    }


async def save_runtime_policy(
    db: AsyncSession,
    value: Mapping[str, Any],
    *,
    updated_by: Optional[int] = None,
) -> dict[str, Any]:
    """Upsert the policy atomically in the existing ``system_settings`` table."""
    result = await db.execute(
        select(SystemSetting).where(SystemSetting.key == RUNTIME_POLICY_KEY)
    )
    setting = result.scalar_one_or_none()
    current = environment_runtime_policy()
    if setting is not None and setting.value:
        try:
            current = normalize_runtime_policy(
                json.loads(setting.value),
                base=current,
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    normalized = normalize_runtime_policy(value, base=current, strict=True)
    if setting is None:
        setting = SystemSetting(
            key=RUNTIME_POLICY_KEY,
            value=json.dumps(normalized, ensure_ascii=False, sort_keys=True),
            value_type="json",
            category=RUNTIME_POLICY_CATEGORY,
            label="AI 运行策略",
            description="统一 Harness Agent 的排队、模型阶段和整轮运行超时。",
            is_secret=False,
            is_active=True,
            updated_by=updated_by,
        )
        try:
            async with db.begin_nested():
                db.add(setting)
                await db.flush()
        except IntegrityError:
            result = await db.execute(
                select(SystemSetting).where(SystemSetting.key == RUNTIME_POLICY_KEY)
            )
            setting = result.scalar_one_or_none()
            if setting is None:
                raise
    if setting is not None and setting.value_type != "json":
        setting.value_type = "json"
    if setting is not None:
        setting.value = json.dumps(normalized, ensure_ascii=False, sort_keys=True)
        setting.category = RUNTIME_POLICY_CATEGORY
        setting.label = "AI 运行策略"
        setting.description = "统一 Harness Agent 的排队、模型阶段和整轮运行超时。"
        setting.is_active = True
        setting.updated_by = updated_by
    await db.commit()
    await db.refresh(setting)
    return {
        **runtime_policy_metadata(normalized, source="database", updated_at=setting.updated_at),
        "setting_id": setting.id,
    }


def runtime_lease_seconds(policy: Mapping[str, Any]) -> int:
    """Return an internal lease that outlives the configured stage windows."""
    configured = _setting_int("AI_RUNTIME_RUN_LEASE_SECONDS", 360)
    longest_stage = max(
        int(policy["model_first_token_timeout_seconds"]),
        int(policy["model_idle_timeout_seconds"]),
        int(policy["tool_idle_timeout_seconds"]),
    )
    # A lease is an ownership/fencing mechanism, not a user-facing timeout.
    # Keep a small margin so a slow watchdog scan cannot race a valid stage.
    return max(configured, longest_stage + 30)


def runtime_celery_task_options(policy: Mapping[str, Any]) -> dict[str, int]:
    """Return per-dispatch Celery limits derived from the effective policy."""
    run_timeout = max(int(policy["run_timeout_seconds"]), 1)
    queue_timeout = max(int(policy["queue_timeout_seconds"]), 1)
    termination_grace = max(
        _setting_int("CELERY_TASK_TERMINATION_GRACE_SECONDS", 60),
        1,
    )
    return {
        "expires": queue_timeout,
        "soft_time_limit": run_timeout + termination_grace,
        "time_limit": run_timeout + 2 * termination_grace,
    }


def _setting_int(name: str, fallback: int) -> int:
    try:
        return int(getattr(settings, name))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return fallback


def _setting_optional_int(name: str) -> int | None:
    """可缺省的环境覆盖：未配置/空值 → None（不覆盖，走场景默认）。"""
    value = getattr(settings, name, None)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None
