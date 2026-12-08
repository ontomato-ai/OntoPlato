"""Timezone-aware schedule normalization and execution-window calculation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter


SCHEDULE_KINDS = frozenset({"once", "daily", "weekdays", "weekly", "monthly", "cron"})
MINIMUM_WINDOW = timedelta(minutes=15)
MAXIMUM_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class ScheduleSpec:
    kind: str
    timezone: str = "Asia/Shanghai"
    local_time: str | None = None
    run_at: str | datetime | None = None
    weekdays: tuple[int, ...] = ()
    month_day: int | None = None
    cron_expression: str | None = None
    window_end: str | None = None


@dataclass(frozen=True)
class ScheduleOccurrence:
    scheduled_for: datetime
    window_opens_at: datetime
    start_deadline_at: datetime


def _timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(str(name or "").strip())
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown timezone: {name}") from exc


def _parse_time(value: str | None, *, field: str) -> time:
    text = str(value or "").strip()
    try:
        parsed = time.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"invalid {field}: {value}") from exc
    if parsed.tzinfo is not None:
        raise ValueError(f"{field} must not include a timezone")
    return parsed.replace(second=0, microsecond=0)


def _parse_run_at(value: str | datetime | None, timezone: ZoneInfo) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value or ""))
        except ValueError as exc:
            raise ValueError(f"invalid run_at: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone)
    else:
        parsed = parsed.astimezone(timezone)
    return parsed.replace(microsecond=0)


def _cron_for_spec(spec: ScheduleSpec) -> str:
    kind = spec.kind
    if kind == "cron":
        expression = str(spec.cron_expression or "").strip()
        if not croniter.is_valid(expression):
            raise ValueError(f"invalid cron expression: {expression}")
        return expression

    local_time = _parse_time(spec.local_time, field="local_time")
    minute, hour = local_time.minute, local_time.hour
    if kind == "daily":
        return f"{minute} {hour} * * *"
    if kind == "weekdays":
        return f"{minute} {hour} * * 1-5"
    if kind == "weekly":
        weekdays = _normalize_weekdays(spec.weekdays)
        if not weekdays:
            raise ValueError("weekly schedule requires weekdays")
        cron_days = ",".join(str((value + 1) % 7) for value in weekdays)
        return f"{minute} {hour} * * {cron_days}"
    if kind == "monthly":
        day = int(spec.month_day or 0)
        if day < 1 or day > 28:
            raise ValueError("month_day must be between 1 and 28")
        return f"{minute} {hour} {day} * *"
    raise ValueError(f"unsupported recurring schedule kind: {kind}")


def _normalize_weekdays(values: Iterable[int]) -> tuple[int, ...]:
    normalized = tuple(sorted({int(value) for value in values or ()}))
    if any(value < 0 or value > 6 for value in normalized):
        raise ValueError("weekdays must use Monday=0 through Sunday=6")
    return normalized


def _default_window_end(spec: ScheduleSpec, start: time) -> str:
    if spec.window_end:
        return str(spec.window_end)
    anchor = datetime.combine(date(2000, 1, 1), start) + timedelta(hours=1)
    return anchor.time().replace(second=0, microsecond=0).isoformat(timespec="minutes")


def normalize_schedule(spec: ScheduleSpec) -> ScheduleSpec:
    kind = str(spec.kind or "").strip().lower()
    if kind not in SCHEDULE_KINDS:
        raise ValueError(f"unsupported schedule kind: {spec.kind}")
    timezone = _timezone(spec.timezone)

    if kind == "once":
        local_run = _parse_run_at(spec.run_at, timezone)
        local_time = local_run.timetz().replace(tzinfo=None)
        cron_expression = None
        run_at: str | datetime | None = local_run.isoformat()
    else:
        cron_expression = _cron_for_spec(replace(spec, kind=kind))
        if kind == "cron":
            iterator = croniter(cron_expression, datetime(2000, 1, 1, tzinfo=timezone))
            local_time = iterator.get_next(datetime).timetz().replace(tzinfo=None)
        else:
            local_time = _parse_time(spec.local_time, field="local_time")
        run_at = None

    window_end = _parse_time(
        _default_window_end(spec, local_time),
        field="window_end",
    )
    duration = _window_duration(local_time, window_end)
    if duration < MINIMUM_WINDOW:
        raise ValueError("execution window must be at least 15 minutes")
    if duration > MAXIMUM_WINDOW:
        raise ValueError("execution window must not exceed 24 hours")

    return ScheduleSpec(
        kind=kind,
        timezone=timezone.key,
        local_time=local_time.isoformat(timespec="minutes"),
        run_at=run_at,
        weekdays=_normalize_weekdays(spec.weekdays),
        month_day=int(spec.month_day) if spec.month_day is not None else None,
        cron_expression=cron_expression,
        window_end=window_end.isoformat(timespec="minutes"),
    )


def _window_duration(start: time, end: time) -> timedelta:
    anchor = date(2000, 1, 1)
    start_at = datetime.combine(anchor, start)
    end_at = datetime.combine(anchor, end)
    if end_at <= start_at:
        end_at += timedelta(days=1)
    return end_at - start_at


def _as_utc_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _utc_naive(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


def _occurrence_from_local(
    local_scheduled: datetime,
    *,
    window_end: time,
) -> ScheduleOccurrence:
    if local_scheduled.tzinfo is None:
        raise ValueError("local occurrence must include timezone")
    deadline_local = datetime.combine(
        local_scheduled.date(),
        window_end,
        tzinfo=local_scheduled.tzinfo,
    )
    if deadline_local <= local_scheduled:
        deadline_local += timedelta(days=1)
    scheduled_for = _utc_naive(local_scheduled)
    return ScheduleOccurrence(
        scheduled_for=scheduled_for,
        window_opens_at=scheduled_for,
        start_deadline_at=_utc_naive(deadline_local),
    )


def preview_occurrences(
    spec: ScheduleSpec,
    *,
    after_utc: datetime,
    count: int = 5,
) -> list[ScheduleOccurrence]:
    normalized = normalize_schedule(spec)
    bounded_count = max(0, min(int(count), 50))
    if bounded_count == 0:
        return []
    timezone = _timezone(normalized.timezone)
    after = _as_utc_aware(after_utc)
    local_after = after.astimezone(timezone)
    window_end = _parse_time(normalized.window_end, field="window_end")

    if normalized.kind == "once":
        local_run = _parse_run_at(normalized.run_at, timezone)
        if local_run.astimezone(UTC) <= after:
            return []
        return [_occurrence_from_local(local_run, window_end=window_end)]

    iterator = croniter(str(normalized.cron_expression), local_after)
    occurrences: list[ScheduleOccurrence] = []
    for _ in range(bounded_count):
        local_scheduled = iterator.get_next(datetime)
        if local_scheduled.tzinfo is None:
            local_scheduled = local_scheduled.replace(tzinfo=timezone)
        else:
            local_scheduled = local_scheduled.astimezone(timezone)
        occurrences.append(
            _occurrence_from_local(local_scheduled, window_end=window_end)
        )
    return occurrences


def next_occurrence(
    spec: ScheduleSpec,
    *,
    after_utc: datetime,
) -> ScheduleOccurrence | None:
    occurrences = preview_occurrences(spec, after_utc=after_utc, count=1)
    return occurrences[0] if occurrences else None


__all__ = [
    "ScheduleOccurrence",
    "ScheduleSpec",
    "next_occurrence",
    "normalize_schedule",
    "preview_occurrences",
]
