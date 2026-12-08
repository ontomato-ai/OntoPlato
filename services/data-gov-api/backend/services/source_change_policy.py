"""Deterministic source-change policy merging and decisions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
import hashlib
import json
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:  # The production image installs croniter; keep non-cron policy reads importable on slim tools.
    from croniter import croniter
except ModuleNotFoundError:  # pragma: no cover - exercised only by dependency-less host tooling
    croniter = None  # type: ignore[assignment]


DEFAULT_SOURCE_CHANGE_POLICY = {
    "enabled": False,
    "observation": {
        "mode": "manual",
        "interval_seconds": 3600,
        "cron": None,
        "timezone": "Asia/Shanghai",
        "include_tables": [],
        "exclude_tables": [],
        "include_columns": {},
        "exclude_columns": {},
        "max_changes_per_run": 100,
        "quiet_period_seconds": 0,
    },
    "schema": {
        "enabled": True,
        "change_types": [
            "table_added", "table_removed", "column_added", "column_removed",
            "column_type_changed", "column_nullable_changed", "column_default_changed",
            "column_renamed", "column_removed_from_key", "table_renamed",
            "pk_changed", "fk_added", "fk_removed", "index_added", "index_removed",
        ],
        "non_breaking": "review",
        "conditional": "review",
        "breaking": "block",
        "unknown": "block",
        "max_changes_per_run": 100,
        "rename_requires_identity": True,
    },
    "data": {
        "mode": "disabled",
        "watermark_field": None,
        "stable_key_fields": [],
        "poll_interval_seconds": 300,
        "overlap_seconds": 300,
        "safety_delay_seconds": 0,
        "delete_mode": "block",
        "auto_approve": False,
        "require_stable_identity": True,
        "delete_confirmations": 2,
        "delete_max_count": 1000,
        "delete_max_ratio": 20,
        "inventory_page_size": 1000,
        "inventory_max_rows": 100000,
        "capabilities": {},
    },
    "approval": {
        "required_for": ["conditional", "breaking"],
        "approval_scope": "single",
        "allow_waiver": False,
    },
    "notification": {
        "channels": ["in_app"],
        "only_high_risk": False,
    },
}


@dataclass(frozen=True)
class PolicyDecision:
    action: str
    reason_code: str
    policy_revision: str


# 结构探测（observation.mode）收敛为手工 / 定时两档：历史曾暴露的 polling/cdc 在
# normalize 里兼容迁移为 scheduled（见 normalize_source_change_policy）。数据行监测的
# 轮询 / CDC 语义由 DATA_MODES 承载，两者不再混用同名术语。
OBSERVATION_MODES = frozenset({"disabled", "manual", "scheduled"})
DATA_MODES = frozenset({"disabled", "manual", "polling", "cdc", "hybrid"})
POLICY_ACTIONS = frozenset({"auto_apply", "review", "block", "ignore"})


def _bool_value(value: Any, default: bool = False) -> bool:
    """Parse JSON/form values without treating the string ``\"false\"`` as true."""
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


def _text_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple, set)):
        return []
    return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def _text_map(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(key).strip(): _text_list(items)
        for key, items in value.items()
        if str(key).strip() and _text_list(items)
    }


def _configured_or_default(value: Any, default: Any) -> Any:
    """Use the default only when a scalar setting is absent, not when it is zero."""
    return default if value is None or value == "" else value


def normalize_source_change_policy(policy: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    """Normalize the user-facing source observation policy and return its revision."""
    raw = dict(policy or {})
    if isinstance(raw.get("policy"), Mapping):
        raw = dict(raw["policy"])
    if isinstance(raw.get("sourceChange"), Mapping):
        raw = dict(raw["sourceChange"])
    if isinstance(raw.get("source_change"), Mapping):
        raw = dict(raw["source_change"])
    normalized = merge_policy(DEFAULT_SOURCE_CHANGE_POLICY, raw)
    observation = dict(normalized.get("observation") or {})
    mode = str(observation.get("mode") or "manual").strip().lower()
    # 兼容迁移：历史策略可能把结构探测配成 polling/cdc，但它们与 scheduled 行为一致
    # （都靠定时任务按 interval/cron 扫 schema），统一归一到 scheduled 避免存量抛错。
    if mode in {"polling", "cdc"}:
        mode = "scheduled"
    if mode not in OBSERVATION_MODES:
        raise ValueError(f"observation.mode 不支持: {mode}")
    raw_interval = observation.get("interval_seconds")
    interval = 3600 if raw_interval is None or raw_interval == "" else int(raw_interval)
    if interval < 0:
        raise ValueError("observation.interval_seconds 不能小于 0")
    raw_cron = observation.get("cron")
    cron_expression = str(raw_cron or "").strip() or None
    if cron_expression is not None:
        if croniter is None:
            raise ValueError("observation.cron 需要安装 croniter 依赖")
        if not croniter.is_valid(cron_expression):
            raise ValueError(f"observation.cron 无效: {cron_expression}")
    timezone_name = str(observation.get("timezone") or "Asia/Shanghai").strip()
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"observation.timezone 无效: {timezone_name}") from exc
    observation.update({
        "mode": mode,
        "interval_seconds": interval,
        "cron": cron_expression,
        "include_tables": _text_list(observation.get("include_tables")),
        "exclude_tables": _text_list(observation.get("exclude_tables")),
        "include_columns": _text_map(observation.get("include_columns")),
        "exclude_columns": _text_map(observation.get("exclude_columns")),
        "max_changes_per_run": max(1, int(observation.get("max_changes_per_run") or 100)),
        "quiet_period_seconds": max(0, int(observation.get("quiet_period_seconds") or 0)),
        "timezone": timezone_name,
    })
    schema = dict(normalized.get("schema") or {})
    schema["enabled"] = _bool_value(schema.get("enabled"), True)
    schema["change_types"] = [
        item.lower() for item in _text_list(schema.get("change_types"))
    ]
    for key in ("non_breaking", "conditional", "breaking", "unknown"):
        action = str(schema.get(key) or "review").strip().lower()
        if action not in POLICY_ACTIONS:
            raise ValueError(f"schema.{key} 不支持: {action}")
        schema[key] = action
    schema["max_changes_per_run"] = observation["max_changes_per_run"]
    schema["rename_requires_identity"] = _bool_value(schema.get("rename_requires_identity"), True)
    data = dict(normalized.get("data") or {})
    data_mode = str(data.get("mode") or "disabled").strip().lower()
    if data_mode not in DATA_MODES:
        raise ValueError(f"data.mode 不支持: {data_mode}")
    data.update({
        "mode": data_mode,
        "watermark_field": str(data.get("watermark_field") or "").strip() or None,
        "stable_key_fields": _text_list(data.get("stable_key_fields")),
        "poll_interval_seconds": max(1, int(_configured_or_default(data.get("poll_interval_seconds"), 300))),
        "overlap_seconds": max(0, int(_configured_or_default(data.get("overlap_seconds"), 300))),
        "safety_delay_seconds": max(0, int(_configured_or_default(data.get("safety_delay_seconds"), 0))),
        "delete_mode": str(data.get("delete_mode") or "block").strip().lower(),
        "auto_approve": _bool_value(data.get("auto_approve"), False),
        "delete_confirmations": max(1, int(data.get("delete_confirmations") or 2)),
        "delete_max_count": max(0, int(_configured_or_default(data.get("delete_max_count"), 1000))),
        "delete_max_ratio": max(0, float(_configured_or_default(data.get("delete_max_ratio"), 20))),
        "require_stable_identity": _bool_value(data.get("require_stable_identity"), True),
        "inventory_page_size": max(1, min(100000, int(data.get("inventory_page_size") or 1000))),
        "inventory_max_rows": max(1, min(10000000, int(data.get("inventory_max_rows") or 100000))),
        "capabilities": dict(data.get("capabilities") or {}) if isinstance(data.get("capabilities"), Mapping) else {},
    })
    approval = dict(normalized.get("approval") or {})
    approval["required_for"] = _text_list(approval.get("required_for"))
    approval["approval_scope"] = str(approval.get("approval_scope") or "single").strip().lower()
    approval["allow_waiver"] = _bool_value(approval.get("allow_waiver"), False)
    notification = dict(normalized.get("notification") or {})
    channels = _text_list(notification.get("channels") or ["in_app"])
    unknown_channels = [channel for channel in channels if channel not in {"in_app", "wecom", "email"}]
    if unknown_channels:
        raise ValueError(f"notification.channels 不支持: {', '.join(unknown_channels)}")
    notification.update({
        "channels": channels,
        "only_high_risk": _bool_value(notification.get("only_high_risk"), False),
    })
    normalized.update({
        "enabled": _bool_value(normalized.get("enabled"), False),
        "observation": observation,
        "schema": schema,
        "data": data,
        "approval": approval,
        "notification": notification,
    })
    return normalized, policy_revision(normalized)


def merge_policy(base: Mapping[str, Any] | None, override: Mapping[str, Any] | None) -> dict[str, Any]:
    result = dict(base or {})
    for key, value in (override or {}).items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = merge_policy(result[key], value)
        else:
            result[key] = value
    return result


def policy_revision(policy: Mapping[str, Any]) -> str:
    payload = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def resolve_policy(*scopes: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    policy: dict[str, Any] = {}
    for scope in (DEFAULT_SOURCE_CHANGE_POLICY, *scopes):
        policy = merge_policy(policy, scope)
    return normalize_source_change_policy(policy)


def resolve_source_change_policy(
    project_policy: Mapping[str, Any] | None = None,
    datasource_config: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Resolve project policy plus a datasource override.

    Both camelCase and snake_case keys are accepted because project settings
    are persisted as user-facing JSON while connector configs use snake_case.
    The returned revision is content-addressed and is stored on every change
    proposal, making a later approval a compare-and-swap against policy too.
    """
    project = dict(project_policy or {})
    source_scope = project.get("sourceChange") or project.get("source_change") or {}
    config = dict(datasource_config or {})
    override = config.get("source_change_policy") or config.get("sourceChangePolicy") or {}
    return resolve_policy(source_scope, override)


def decide_policy(
    policy: Mapping[str, Any] | None,
    *,
    compatibility_class: str,
    impact_status: str,
    complete: bool = True,
) -> PolicyDecision:
    resolved, revision = resolve_policy(policy)
    compatibility = str(compatibility_class or "unknown").strip().lower()
    impact = str(impact_status or "unknown").strip().lower()
    if compatibility == "breaking":
        return PolicyDecision("block", "breaking_change", revision)
    if not complete or compatibility == "unknown" or impact in {"blocking", "unknown"}:
        reason = "incomplete_observation" if not complete else ("unknown_change" if compatibility == "unknown" else "blocking_impact")
        return PolicyDecision("block", reason, revision)
    action = str((resolved.get("schema") or {}).get(compatibility) or "review").strip().lower()
    if action not in {"auto_apply", "review", "block", "ignore"}:
        action = "review"
    return PolicyDecision(action, f"{compatibility}_policy", revision)


def decide_observation(
    policy: Mapping[str, Any] | None,
    *,
    trigger: str = "manual",
    force: bool = False,
    last_observed_at: datetime | str | int | float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    resolved, revision = normalize_source_change_policy(policy)
    mode = str(resolved["observation"]["mode"] or "manual")
    trigger = str(trigger or "manual").strip().lower()
    if not resolved["enabled"] and not (force and trigger == "manual"):
        return {"allowed": False, "reason_code": "observation_disabled", "policy_revision": revision, "mode": mode}
    if mode == "disabled" and not (force and trigger == "manual"):
        return {"allowed": False, "reason_code": "observation_mode_disabled", "policy_revision": revision, "mode": mode}
    if trigger != "manual" and mode not in {"scheduled", "polling", "cdc"}:
        return {"allowed": False, "reason_code": "trigger_not_enabled", "policy_revision": revision, "mode": mode}
    if trigger != "manual" and not is_observation_due(
        resolved,
        last_observed_at=last_observed_at,
        now=now,
    ):
        return {"allowed": False, "reason_code": "observation_not_due", "policy_revision": revision, "mode": mode}
    return {"allowed": True, "reason_code": "observation_allowed", "policy_revision": revision, "mode": mode}


def should_notify_source_change(
    policy: Mapping[str, Any] | None,
    *,
    risk_levels: list[str] | tuple[str, ...] | None = None,
) -> bool:
    """Return whether a detected source change should notify project members.

    The notification section mirrors the product contract: channels must
    include ``in_app`` (the only channel the runtime wires today) and, when
    ``only_high_risk`` is set, the batch must contain a high/critical entry.
    """
    resolved, _revision = normalize_source_change_policy(policy)
    notification = resolved.get("notification") or {}
    channels = _text_list(notification.get("channels"))
    if "in_app" not in channels:
        return False
    if _bool_value(notification.get("only_high_risk"), False):
        levels = {str(level or "").strip().lower() for level in (risk_levels or [])}
        return bool(levels & {"high", "critical"})
    return True


def _as_utc_datetime(
    value: datetime | str | int | float,
    *,
    timezone_name: str,
) -> datetime:
    """Convert persisted observation timestamps to aware UTC values."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        parsed = datetime.fromtimestamp(float(value), tz=UTC)
    else:
        text = str(value or "").strip()
        if not text:
            raise ValueError("empty observation timestamp")
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed.astimezone(UTC)


def is_observation_due(
    policy: Mapping[str, Any] | None,
    *,
    last_observed_at: datetime | str | int | float | None = None,
    now: datetime | str | int | float | None = None,
) -> bool:
    """Return whether a non-manual source observation should run now.

    A missing or malformed last-observation timestamp is treated as due so a
    stale observability record cannot suppress monitoring forever. When a cron
    expression is configured it is authoritative; otherwise the interval is
    measured from the last completed observation.
    """
    resolved, _revision = normalize_source_change_policy(policy)
    if not resolved["enabled"]:
        return False
    observation = resolved["observation"]
    mode = str(observation.get("mode") or "manual")
    if mode in {"disabled", "manual"}:
        return False

    if now is None:
        now_utc = datetime.now(UTC)
    else:
        try:
            now_utc = _as_utc_datetime(now, timezone_name=observation["timezone"])
        except (TypeError, ValueError, OverflowError):
            now_utc = datetime.now(UTC)
    if last_observed_at is None:
        return True
    try:
        last_utc = _as_utc_datetime(last_observed_at, timezone_name=observation["timezone"])
    except (TypeError, ValueError, OverflowError):
        return True

    cron_expression = observation.get("cron")
    if cron_expression:
        if croniter is None:
            # normalize_source_change_policy normally raises this earlier; keep
            # the guard explicit for callers that monkeypatch the normalizer.
            raise ValueError("observation.cron 需要安装 croniter 依赖")
        local_timezone = ZoneInfo(observation["timezone"])
        local_last = last_utc.astimezone(local_timezone)
        next_local = croniter(str(cron_expression), local_last).get_next(datetime)
        if next_local.tzinfo is None:
            next_local = next_local.replace(tzinfo=local_timezone)
        return now_utc >= next_local.astimezone(UTC)

    interval_seconds = max(0, int(observation.get("interval_seconds") or 0))
    return (now_utc - last_utc).total_seconds() >= interval_seconds


def filter_schema_drifts(
    policy: Mapping[str, Any] | None,
    drifts: list[Any] | tuple[Any, ...] | None,
) -> list[Any]:
    """Apply the schema monitoring switch and configured change-type allowlist."""
    resolved, _revision = normalize_source_change_policy(policy)
    schema = resolved.get("schema") or {}
    if not _bool_value(schema.get("enabled"), True):
        return []
    allowed_types = {
        str(item).strip().lower()
        for item in _text_list(schema.get("change_types"))
    }
    if not allowed_types:
        return []

    selected: list[Any] = []
    for drift in drifts or []:
        drift_type = getattr(drift, "drift_type", None)
        value = getattr(drift_type, "value", drift_type)
        if isinstance(drift, Mapping):
            raw_type = drift.get("change_type") or drift.get("drift_type")
            value = getattr(raw_type, "value", raw_type)
        if str(value or "").strip().lower() in allowed_types:
            selected.append(drift)
    return selected


def change_in_scope(
    policy: Mapping[str, Any] | None,
    table_name: str,
    column_name: str | None = None,
) -> bool:
    resolved, _ = normalize_source_change_policy(policy)
    observation = resolved["observation"]
    table = str(table_name or "").strip()
    column = str(column_name or "").strip()

    def matches(patterns: list[str], value: str) -> bool:
        return not patterns or any(fnmatchcase(value, pattern) for pattern in patterns)

    include_tables = observation["include_tables"]
    exclude_tables = observation["exclude_tables"]
    if include_tables and not matches(include_tables, table):
        return False
    if exclude_tables and matches(exclude_tables, table):
        return False
    if not column:
        return True
    include_columns = observation["include_columns"].get(table) or observation["include_columns"].get("*") or []
    exclude_columns = observation["exclude_columns"].get(table) or observation["exclude_columns"].get("*") or []
    if include_columns and not matches(include_columns, column):
        return False
    return not (exclude_columns and matches(exclude_columns, column))


__all__ = [
    "DEFAULT_SOURCE_CHANGE_POLICY",
    "PolicyDecision",
    "decide_policy",
    "decide_observation",
    "filter_schema_drifts",
    "change_in_scope",
    "is_observation_due",
    "merge_policy",
    "normalize_source_change_policy",
    "policy_revision",
    "resolve_policy",
    "resolve_source_change_policy",
]
