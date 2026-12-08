"""主服务时间语义边界。

旧表保存 Asia/Shanghai 的无时区墙上时间；新表保存 UTC 无时区值。
两类值在数据库层暂时并存，API 序列化时必须显式选择语义。
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo


APP_TIMEZONE = ZoneInfo("Asia/Shanghai")


def local_now() -> datetime:
    """返回应用本地时间，保持无时区形态以兼容现有 DateTime 字段。"""
    return datetime.now(APP_TIMEZONE).replace(tzinfo=None)


def local_now_iso() -> str:
    """返回带上海时区偏移的 ISO 时间字符串，供前端稳定解析。"""
    return datetime.now(APP_TIMEZONE).isoformat()


def utc_now() -> datetime:
    """返回当前 UTC 时间，保持无时区形态以兼容现有 DateTime 字段。"""
    # 这里先统一消除 utcnow 弃用告警，同时避免一次性改变全库时间字段语义。
    return datetime.now(UTC).replace(tzinfo=None)


def utc_now_iso() -> str:
    """返回带 Z 后缀的 UTC ISO 时间字符串。"""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def legacy_local_datetime_iso(value: datetime | None) -> str | None:
    """把旧表的无时区北京时间序列化为显式 ``+08:00``。"""
    if value is None:
        return None
    aware = value.replace(tzinfo=APP_TIMEZONE) if value.tzinfo is None else value.astimezone(APP_TIMEZONE)
    return aware.isoformat()


def utc_datetime_iso(value: datetime | None) -> str | None:
    """把新表的无时区 UTC 值序列化为显式 ``Z``。"""
    if value is None:
        return None
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.isoformat().replace("+00:00", "Z")
