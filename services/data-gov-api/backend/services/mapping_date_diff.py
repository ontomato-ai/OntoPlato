"""有序双字段日期差。同步服务携带同一份确定性实现。"""
from datetime import date, datetime, time, timezone
from decimal import Decimal, localcontext
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_UNITS = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400}
_ISO_DATE_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}"
    r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?"
)


def normalize_date_diff_params(params):
    if set(params) != {"fields", "unit", "timezone", "on_null", "on_invalid"}:
        raise ValueError("date_diff 必须显式声明 fields、unit、timezone、on_null 和 on_invalid")
    fields = params["fields"]
    if (not isinstance(fields, list) or len(fields) != 2 or any(
        not isinstance(ref, dict) or set(ref) != {"table_name", "field_name"}
        or any(not isinstance(name, str) or not name.strip() for name in ref.values())
        for ref in fields
    ) or fields[0]["table_name"] != fields[1]["table_name"]
            or fields[0]["field_name"] == fields[1]["field_name"]):
        raise ValueError("date_diff.fields 必须按开始、结束顺序绑定同一行的两个不同字段")
    if not isinstance(params["unit"], str) or params["unit"] not in _UNITS:
        raise ValueError("date_diff.unit 必须是 seconds、minutes、hours 或 days")
    for key in ("on_null", "on_invalid"):
        if params[key] not in ("null", "fail"):
            raise ValueError(f"date_diff.{key} 必须是 null 或 fail")
    try:
        ZoneInfo(params["timezone"])
    except (TypeError, ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("date_diff.timezone 必须是有效的 IANA 时区（例如 UTC 或 Asia/Shanghai）") from error
    return params


def _utc_instant(value, zone):
    if isinstance(value, str) and _ISO_DATE_TIME.fullmatch(value.strip()):
        text = value.strip()
        value = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    if not isinstance(value, datetime):
        raise ValueError("需要 ISO 日期或日期时间")
    if value.utcoffset() is not None:
        return value.astimezone(timezone.utc)
    wall_time = value.replace(tzinfo=None)
    options = set()
    for fold in (0, 1):
        utc = wall_time.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None) == wall_time:
            options.add(utc)
    if len(options) != 1:
        raise ValueError("无偏移的本地时间不存在或有歧义，请提供显式 UTC 偏移")
    return options.pop()


def date_diff_value(start, end, params):
    if any(value is None or isinstance(value, str) and not value.strip() for value in (start, end)):
        if params["on_null"] == "null":
            return None
        raise ValueError("date_diff 开始或结束时间为空")
    zone = ZoneInfo(params["timezone"])
    try:
        elapsed = _utc_instant(end, zone) - _utc_instant(start, zone)
    except (ValueError, OverflowError) as error:
        if params["on_invalid"] == "null":
            return None
        raise ValueError(f"date_diff 日期时间无效：{error}") from error
    # 两端固定精度。先使用整数微秒再转换为 Decimal，避免边界被浮点舍入。
    microseconds = (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
    with localcontext(prec=28):
        return Decimal(microseconds) / (1_000_000 * _UNITS[params["unit"]])
