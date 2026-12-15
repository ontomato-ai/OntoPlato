"""运行日志取证适配器。

只读共享卷内固定角色的运行日志，供 Harness 在系统级故障排查中取证。
不接受路径参数，不跟随符号链接，单次返回有字符上限。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, User
from services.tools.tool_result import build_tool_result

logger = logging.getLogger(__name__)

AUDIT_ACTION = "runtime_logs.read"
MAX_WINDOW = timedelta(days=7)
# 运行日志的时间戳带偏移量，换算「今天 0 点」「今晚 21 点」要按服务所在时区算。
LOCAL_TZ = datetime.now().astimezone().tzinfo
MAX_SCAN_LINES = 120_000
MAX_COLLECTED = 20_000
MAX_ENTRIES_CHARS = 60_000
MAX_OVERVIEW_CHARS = 32_000
MAX_MESSAGE_CHARS = 4_000
MAX_TRACEBACK_CHARS = 8_000
MAX_PENDING_LINES = 400
_CHUNK_BYTES = 64 * 1024

_HEADER = re.compile(
    # 时区偏移两种写法都要认：主后端写 `+0800`，nginx 的 $time_iso8601 写 `+08:00`。
    r"^(?P<time>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:?\d{2}) "
    r"level=(?P<level>[A-Z]+) service=(?P<service>\S+) logger=(?P<logger>\S+) "
    r"process=(?P<process>\d+) request_id=(?P<request_id>\S+) project_id=(?P<project_id>\S+) "
    r"conversation_id=(?P<conversation_id>\S+) agent_run_id=(?P<agent_run_id>\S+) "
    r"source_message_id=(?P<source_message_id>\S+) task_id=(?P<task_id>\S+) "
    r"worker_id=(?P<worker_id>\S+) (?P<message>.*)$"
)
_STATUS_CODE = re.compile(r"status_code=(\d{3})")
_METHOD_PATH = re.compile(r"method=([A-Z]+) path=(\S+)")
# uvicorn 的 access 行是 `"GET /path?x=1 HTTP/1.1" 200`，与主后端 request_logging 的
# `method=... path=...` 不同；数据同步服务走前者，不兼容就会漏掉整张接口表。
_UVICORN_ACCESS = re.compile(r"\"(?P<method>[A-Z]+) (?P<path>\S+) HTTP/[\d.]+\"")


def _endpoint_of(message: str) -> tuple[str, str] | None:
    match = _METHOD_PATH.search(message)
    if match:
        return match.group(1), match.group(2)
    match = _UVICORN_ACCESS.search(message)
    if match:
        return match.group("method"), match.group("path")
    return None
_EXCEPTION_TYPE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Warning|Interrupt|Exit))\b", re.MULTILINE)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _dash(value: str) -> str | None:
    text = str(value or "").strip()
    return None if text in {"", "-"} else text


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _parse_moment(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment


def _window_from_since(value: str, now: datetime) -> tuple[datetime, datetime]:
    """把「最近 2 小时 / 今天 / 昨晚 21 点」这类说法换算成窗口。

    模型自己把自然语言换成带时区的 ISO 时间很容易错（尤其跨零点），所以让它直接
    传相对说法，换算放在这里做。
    """

    text = str(value or "").strip().lower()
    relative = re.fullmatch(r"(\d{1,3})\s*([hmd])", text)
    if relative:
        amount = int(relative.group(1))
        unit = relative.group(2)
        delta = {
            "h": timedelta(hours=amount),
            "m": timedelta(minutes=amount),
            "d": timedelta(days=amount),
        }[unit]
        if delta <= timedelta(0):
            raise ValueError("since 的时长必须大于 0")
        return now - delta, now

    local_now = now.astimezone(LOCAL_TZ)
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    if text in {"today", "今天", "今日"}:
        return midnight, now
    if text in {"yesterday", "昨天", "昨日"}:
        return midnight - timedelta(days=1), midnight

    clock = re.fullmatch(r"(\d{1,2})[:：](\d{2})", text)
    if clock:
        hour, minute = int(clock.group(1)), int(clock.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("since 的时钟不合法")
        moment = midnight.replace(hour=hour, minute=minute)
        # 凌晨问「今晚九点」指的是昨天；当天还没到点也按昨天算，避免得到未来时间。
        if moment > local_now:
            moment -= timedelta(days=1)
        return moment, now

    parsed = _parse_moment(value)
    if parsed is not None:
        return parsed, now
    raise ValueError(
        "since 无法识别；可用 2h / 45m / 3d / today / yesterday / 21:00 或 ISO 时间"
    )


def _resolve_window(payload: dict[str, Any]) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    since = str(payload.get("since") or "").strip()
    if since:
        # since 与 start/end 同时出现时以 since 为准，避免两套口径互相打架。
        start, end = _window_from_since(since, now)
    else:
        end = _parse_moment(payload.get("end")) or now
        start = _parse_moment(payload.get("start")) or (end - timedelta(hours=24))
    if start >= end:
        raise ValueError("时段起点必须早于终点")
    if end - start > MAX_WINDOW:
        raise ValueError("单次查询时段不得超过 7 天")
    if end > now + timedelta(minutes=5):
        raise ValueError("时段终点不能晚于当前时间")
    return start, end


def _role_files(role: str) -> list[Path]:
    from app.log_config import RUNTIME_LOG_BACKUP_COUNT, runtime_log_dir

    root = runtime_log_dir()
    candidates: list[Path] = []
    # 新版按日目录：<root>/<role>/<role>-YYYY-MM-DD.log[.N]
    role_dir = root / role
    if role_dir.is_dir() and not role_dir.is_symlink():
        candidates.extend(sorted(
            (item for item in role_dir.glob(f"{role}-*.log*") if item.is_file() and not item.is_symlink()),
            key=lambda item: item.name,
        ))
    # 兼容升级前的单文件与大小轮转文件。
    base = root / f"{role}.log"
    candidates.extend([base] + [Path(f"{base}.{index}") for index in range(1, RUNTIME_LOG_BACKUP_COUNT + 1)])
    return list(dict.fromkeys(candidates))


def _safe_open(path: Path):
    """拒绝符号链接与非普通文件，只读打开。"""

    from app.log_config import runtime_log_dir

    root = runtime_log_dir()
    try:
        root_resolved = root.resolve()
        path_resolved = path.resolve()
        if root.is_symlink() or path.is_symlink():
            return None
        if path_resolved != root_resolved and root_resolved not in path_resolved.parents:
            return None
        current = path.parent
        while current != root and current != current.parent:
            if current.is_symlink():
                return None
            current = current.parent
    except OSError:
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None
    try:
        if not os.path.isfile(path):
            os.close(descriptor)
            return None
        return os.fdopen(descriptor, "rb")
    except OSError:
        os.close(descriptor)
        return None


def _reverse_lines(path: Path) -> Iterator[str]:
    handle = _safe_open(path)
    if handle is None:
        return
    with handle as stream:
        stream.seek(0, os.SEEK_END)
        position = stream.tell()
        carry = b""
        while position > 0:
            size = min(_CHUNK_BYTES, position)
            position -= size
            stream.seek(position)
            buffer = stream.read(size) + carry
            parts = buffer.split(b"\n")
            carry = parts.pop(0)
            for raw in reversed(parts):
                yield raw.rstrip(b"\r").decode("utf-8", "replace")
        if carry:
            yield carry.rstrip(b"\r").decode("utf-8", "replace")


def _entry_from_header(match: re.Match[str]) -> dict[str, Any] | None:
    data = match.groupdict()
    try:
        moment = datetime.strptime(data["time"], "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None
    return {
        "time": moment,
        "level": data["level"],
        "source": data["service"],
        "logger": data["logger"],
        "request_id": _dash(data["request_id"]),
        "project_id": _dash(data["project_id"]),
        "conversation_id": _dash(data["conversation_id"]),
        "agent_run_id": _dash(data["agent_run_id"]),
        "task_id": _dash(data["task_id"]),
        "message": data["message"],
        "traceback": "",
    }


def _scan_role(role: str, start: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """从最新文件往前扫，遇到早于窗口起点的记录即停止。"""

    entries: list[dict[str, Any]] = []
    coverage: dict[str, Any] = {
        "source": role,
        "files": [],
        "exists": False,
        "readable": False,
        "earliest": None,
        "latest": None,
        "unparsed_lines": 0,
        "scan_exhausted": True,
    }
    scanned = 0
    for path in _role_files(role):
        if not path.exists():
            continue
        coverage["exists"] = True
        try:
            size = path.stat().st_size
        except OSError:
            size = None
        coverage["files"].append({"name": path.name, "bytes": size})
        probe = _safe_open(path)
        if probe is None:
            continue
        probe.close()
        coverage["readable"] = True
        pending: list[str] = []
        stop = False
        for line in _reverse_lines(path):
            scanned += 1
            if scanned > MAX_SCAN_LINES:
                coverage["scan_exhausted"] = False
                stop = True
                break
            if not line.strip():
                if pending:
                    pending.append(line)
                continue
            match = _HEADER.match(line)
            if match is None:
                if len(pending) < MAX_PENDING_LINES:
                    pending.append(line)
                else:
                    coverage["unparsed_lines"] += 1
                continue
            entry = _entry_from_header(match)
            if entry is None:
                coverage["unparsed_lines"] += 1
                pending = []
                continue
            if pending:
                entry["traceback"] = "\n".join(reversed(pending))
                pending = []
            if entry["time"] < start:
                stop = True
                break
            coverage["earliest"] = (
                entry["time"] if coverage["earliest"] is None else min(coverage["earliest"], entry["time"])
            )
            coverage["latest"] = (
                entry["time"] if coverage["latest"] is None else max(coverage["latest"], entry["time"])
            )
            entries.append(entry)
        if stop:
            break
    coverage["earliest"] = coverage["earliest"].isoformat() if coverage["earliest"] else None
    coverage["latest"] = coverage["latest"].isoformat() if coverage["latest"] else None
    coverage["earlier_history_uncertain"] = bool(coverage["earliest"]) and start < datetime.fromisoformat(coverage["earliest"])
    return entries, coverage


def _logger_matches(name: str, pattern: str) -> bool:
    """按模块过滤。传 `services.data_sync` 会匹配 `services.data_sync.publisher`。"""

    target = str(pattern or "").strip().rstrip("*")
    if not target:
        return True
    return str(name or "").startswith(target)


def _matches(
    entry: dict[str, Any],
    *,
    level: str,
    keyword: str,
    request_id: str,
    logger: str = "",
) -> bool:
    normalized = str(level or "all").strip().upper()
    if normalized != "ALL" and entry["level"] != normalized:
        return False
    if request_id and entry["request_id"] != request_id:
        return False
    if logger and not _logger_matches(entry.get("logger", ""), logger):
        return False
    if keyword:
        haystack = f"{entry['message']}\n{entry['traceback']}".lower()
        if keyword.lower() not in haystack:
            return False
    return True


def _signature(entry: dict[str, Any]) -> str:
    if entry["traceback"]:
        found = _EXCEPTION_TYPE.search(entry["traceback"])
        if found:
            return f"{found.group(1)}@{entry['logger']}"
    return f"{entry['level']}@{entry['logger']}:{_clip(entry['message'], 80)}"


def _collect(
    roles: list[str],
    start: datetime,
    end: datetime,
    *,
    level: str,
    keyword: str,
    request_id: str,
    logger_name: str = "",
) -> dict[str, Any]:
    collected: list[dict[str, Any]] = []
    coverage: list[dict[str, Any]] = []
    level_counts: Counter[str] = Counter()
    info_skipped = 0
    truncated = False
    for role in roles:
        entries, role_coverage = _scan_role(role, start)
        coverage.append(role_coverage)
        for entry in entries:
            if not (start <= entry["time"] < end):
                continue
            level_counts[entry["level"]] += 1
            if entry["level"] == "INFO" and level != "INFO" and not keyword:
                info_skipped += 1
                continue
            if not _matches(entry, level=level, keyword=keyword, request_id=request_id, logger=logger_name):
                continue
            if len(collected) >= MAX_COLLECTED:
                truncated = True
                break
            collected.append(entry)
        if truncated:
            break
    collected.sort(key=lambda item: item["time"], reverse=True)
    return {
        "entries": collected,
        "coverage": coverage,
        "level_counts": dict(level_counts),
        "info_skipped": info_skipped,
        "truncated": truncated,
    }


def _serialize_entry(entry: dict[str, Any], *, include_traceback: bool) -> dict[str, Any]:
    payload = {
        "time": entry["time"].isoformat(),
        "level": entry["level"],
        "source": entry["source"],
        "logger": entry["logger"],
        "message": _clip(entry["message"], MAX_MESSAGE_CHARS),
    }
    for key in ("request_id", "project_id", "conversation_id", "agent_run_id", "task_id"):
        if entry.get(key):
            payload[key] = entry[key]
    if include_traceback and entry["traceback"]:
        payload["traceback"] = _clip(entry["traceback"], MAX_TRACEBACK_CHARS)
    return payload


def _build_overview(result: dict[str, Any], start: datetime, end: datetime, role_label: str) -> dict[str, Any]:
    by_module: Counter[tuple[str, str]] = Counter()
    by_hour: Counter[tuple[str, str]] = Counter()
    by_path: Counter[tuple[str, str]] = Counter()
    by_status: Counter[str] = Counter()
    signatures: Counter[str] = Counter()
    signature_sample: dict[str, dict[str, Any]] = {}
    signature_window: dict[str, list[datetime]] = {}
    for entry in result["entries"]:
        by_module[(entry["logger"], entry["level"])] += 1
        hour = entry["time"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H")
        by_hour[(hour, entry["level"])] += 1
        status = _STATUS_CODE.search(entry["message"])
        if status:
            by_status[status.group(1)] += 1
        method_path = _endpoint_of(entry["message"])
        if method_path:
            by_path[(f"{method_path[0]} {method_path[1]}", entry["level"])] += 1
        signature = _signature(entry)
        signatures[signature] += 1
        if signature not in signature_sample:
            signature_sample[signature] = _serialize_entry(entry, include_traceback=False)
        span = signature_window.setdefault(signature, [entry["time"], entry["time"]])
        span[0] = min(span[0], entry["time"])
        span[1] = max(span[1], entry["time"])

    modules = [
        {"logger": logger_name, "level": level, "count": count}
        for (logger_name, level), count in by_module.most_common(25)
    ]
    hours = [
        {"hour_utc": hour, "level": level, "count": count}
        for (hour, level), count in sorted(by_hour.items())
    ]
    paths = [
        {"endpoint": endpoint, "level": level, "count": count}
        for (endpoint, level), count in by_path.most_common(20)
    ]
    top_signatures = [
        {
            "signature": signature,
            "count": count,
            "first_seen": signature_window[signature][0].isoformat(),
            "last_seen": signature_window[signature][1].isoformat(),
            "sample": signature_sample[signature],
        }
        for signature, count in signatures.most_common(15)
    ]
    return {
        "window": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "note": "条目时间保留写入进程原始时区偏移；by_hour_utc 已统一折算 UTC。",
        },
        "source": role_label,
        "level_counts": result["level_counts"],
        "info_skipped": result["info_skipped"],
        "coverage": result["coverage"],
        "truncated": result["truncated"],
        "by_module": modules,
        "by_hour_utc": hours,
        "http_status": [{"status": status, "count": count} for status, count in by_status.most_common(12)],
        "endpoints": paths,
        "top_signatures": top_signatures,
    }


async def _is_administrator(db: AsyncSession, user_id: Any) -> bool:
    try:
        identifier = int(user_id)
    except (TypeError, ValueError):
        return False
    user = await db.scalar(select(User).where(User.id == identifier))
    return bool(
        user
        and user.is_superuser
        and user.is_active
        and user.status == "active"
        and user.source_type != "ontology_integration"
    )


async def _write_audit(
    audit_db: AsyncSession | None,
    *,
    user_id: Any,
    payload: dict[str, Any],
    start: datetime,
    end: datetime,
    returned: int,
) -> None:
    if audit_db is None:
        return
    try:
        audit_db.add(
            AuditLog(
                action=AUDIT_ACTION,
                module="settings",
                user_id=int(user_id) if user_id else None,
                new_value={
                    "view": payload.get("view"),
                    "source": payload.get("source") or "all",
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "returned": returned,
                },
            )
        )
        await audit_db.flush()
        await audit_db.commit()
    except Exception:
        logger.warning("runtime_logs_audit_failed")


async def adapter_inspect_runtime_logs(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    audit_db: AsyncSession | None = None,
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """读取持久化运行日志，供系统级故障排查取证。"""

    from app.log_config import RUNTIME_LOG_ROLES

    user_id = payload.get("user_id") or payload.get("current_user_id")
    if not await _is_administrator(db, user_id):
        return build_tool_result(
            status="failed",
            success=False,
            summary="读取运行日志需要系统管理员身份",
            data={"error_code": "administrator_required"},
            error="administrator_required",
            display={"title": "读取运行日志", "summary": "需要系统管理员身份"},
        ), "failed", False

    view = str(payload.get("view") or "overview").strip().lower()
    if view not in {"overview", "entries"}:
        view = "overview"
    try:
        start, end = _resolve_window(payload)
    except ValueError as exc:
        return build_tool_result(
            status="failed",
            success=False,
            summary=str(exc),
            data={"error_code": "invalid_window"},
            error=str(exc),
            display={"title": "读取运行日志", "summary": str(exc)},
        ), "failed", False

    requested = str(payload.get("source") or "all").strip()
    roles = sorted(RUNTIME_LOG_ROLES) if requested == "all" else [requested]
    roles = [role for role in roles if role in RUNTIME_LOG_ROLES]
    if not roles:
        return build_tool_result(
            status="failed",
            success=False,
            summary="日志来源不在允许范围内",
            data={"error_code": "invalid_source"},
            error="invalid_source",
            display={"title": "读取运行日志", "summary": "日志来源不在允许范围内"},
        ), "failed", False

    level = str(payload.get("level") or "all").strip().upper()
    if level not in {"ALL", "ERROR", "WARNING", "INFO"}:
        level = "ALL"
    keyword = _clip(str(payload.get("keyword") or "").strip(), 200)
    logger_name = _clip(str(payload.get("logger") or "").strip(), 120)
    request_id = str(payload.get("request_id") or "").strip()
    if request_id and not _REQUEST_ID_PATTERN.fullmatch(request_id):
        request_id = ""

    result = await asyncio.to_thread(
        _collect,
        roles,
        start,
        end,
        level=level,
        keyword=keyword,
        request_id=request_id,
        logger_name=logger_name,
    )

    if view == "overview":
        data = _build_overview(result, start, end, requested)
        data["retention_note"] = (
            "运行日志按角色、自然日写入；每日文件超过约 8 MiB 时保留最多 4 个分片，"
            "整体默认保留 30 天。更早记录按保留策略清理。INFO 级正常请求默认不进入明细。"
        )
        matched = len(result["entries"])
        summary = (
            f"{start.astimezone(timezone.utc).isoformat()} ~ {end.astimezone(timezone.utc).isoformat()} "
            f"命中 {matched} 条非 INFO 记录"
        )
    else:
        limit = int(payload.get("limit") or 30)
        limit = max(1, min(limit, 100))
        offset = int(payload.get("offset") or 0)
        offset = max(0, min(offset, 5000))
        total = len(result["entries"])
        selected = result["entries"][offset : offset + limit]
        rendered: list[dict[str, Any]] = []
        used = 0
        for entry in selected:
            item = _serialize_entry(entry, include_traceback=True)
            size = len(str(item))
            if used + size > MAX_ENTRIES_CHARS:
                break
            used += size
            rendered.append(item)
        data = {
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "source": requested,
            "level": level,
            "keyword": keyword or None,
            "request_id": request_id or None,
            "matched": total,
            "offset": offset,
            "returned": len(rendered),
            "has_more": offset + len(rendered) < total,
            "entries": rendered,
            "coverage": result["coverage"],
            "truncated": bool(result["truncated"]) or len(rendered) < len(selected),
        }
        summary = f"{start.isoformat()} ~ {end.isoformat()} 命中 {total} 条，本次返回 {len(rendered)} 条"

    returned = len(result["entries"]) if view == "overview" else data["returned"]
    await _write_audit(
        audit_db,
        user_id=user_id,
        payload={"view": view, "source": requested},
        start=start,
        end=end,
        returned=returned,
    )
    return build_tool_result(
        status="completed",
        summary=summary,
        data=data,
        display={
            "title": "读取运行日志",
            "summary": summary,
            "capability_domain": "runtime",
        },
    ), "completed", True
