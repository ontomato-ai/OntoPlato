"""Read-only container and runtime log catalog used by System Settings.

The deployment sidecar (`deploy/container-log-collector.py`) writes Docker
stdout/stderr into a stable host directory. This module only exposes a fixed
catalog of those files; callers cannot provide arbitrary paths.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.logging_context import redact_log_text


LOCAL_TZ = datetime.now().astimezone().tzinfo or timezone(timedelta(hours=8))
MAX_WINDOW = timedelta(days=7)
MAX_SCAN_LINES_PER_SOURCE = 80_000
DEFAULT_LIMIT = 300
MAX_MESSAGE_CHARS = 6_000
MAX_TRACEBACK_CHARS = 12_000
_CHUNK_BYTES = 128 * 1024

_SERVICE_META: dict[str, dict[str, Any]] = {
    "backend": {"label": "主后端", "category": "platform", "order": 10},
    "ai-worker": {"label": "AI 执行器", "category": "platform", "order": 20},
    "data-worker": {"label": "数据处理执行器", "category": "platform", "order": 30},
    "scheduled-control-worker": {"label": "定时任务控制", "category": "platform", "order": 40},
    "execution-worker": {"label": "统一执行器", "category": "platform", "order": 35},
    "celery-beat": {"label": "定时调度", "category": "platform", "order": 50},
    "scheduler": {"label": "定时调度", "category": "platform", "order": 50},
    "frontend": {"label": "主前端网关", "category": "gateway", "order": 60},
    "frontend-nginx": {"label": "主前端访问", "category": "gateway", "order": 61},
    "data-sync-frontend": {"label": "数据同步前端", "category": "sync", "order": 70},
    "data-sync-backend": {"label": "数据同步服务", "category": "sync", "order": 80},
    "license-adapter": {"label": "产品授权", "category": "security", "order": 90},
    "postgres": {"label": "PostgreSQL", "category": "infra", "order": 100},
    "redis": {"label": "Redis", "category": "infra", "order": 110},
    "mlflow": {"label": "MLflow", "category": "infra", "order": 120},
}

_CATEGORY_LABELS = {
    "platform": "平台服务",
    "gateway": "前端与网关",
    "sync": "数据同步",
    "security": "授权与安全",
    "infra": "基础设施",
    "other": "其他服务",
}

_ROLE_META: dict[str, dict[str, Any]] = {
    "backend": {"label": "主后端", "order": 10},
    "ai-worker": {"label": "AI 执行", "order": 20},
    "data-worker": {"label": "数据处理", "order": 30},
    "execution-worker": {"label": "统一执行器", "order": 35},
    "scheduled-control-worker": {"label": "定时任务控制", "order": 40},
    "scheduler": {"label": "定时调度", "order": 50},
    "celery-beat": {"label": "定时调度", "order": 50},
    "frontend": {"label": "前端网关", "order": 60},
    "frontend-nginx": {"label": "前端访问", "order": 61},
    "data-sync-frontend": {"label": "数据同步前端", "order": 70},
    "data-sync-backend": {"label": "数据同步", "order": 80},
    "license-adapter": {"label": "产品授权", "order": 90},
    "postgres": {"label": "PostgreSQL", "order": 100},
    "redis": {"label": "Redis", "order": 110},
    "mlflow": {"label": "MLflow", "order": 120},
}

_MODULE_RULES: tuple[tuple[str, str], ...] = (
    ("app.fact_snapshots", "血缘快照"),
    ("app.target_index_queue", "目标索引队列"),
    ("app.target_index_worker", "目标索引维护"),
    ("app.manual_exports", "手工导出"),
    ("app.mql_import", "MQL 导入"),
    ("app.reference_rechecks", "引用复核"),
    ("app.pipeline.orchestrator", "同步流水线"),
    ("app.publication_activity", "发布活动"),
    ("app.runtime_config", "运行时配置"),
    ("app.main", "数据同步主服务"),
    ("db.diagnostics", "数据库诊断"),
    ("psycopg.pool", "数据库连接池"),
    ("uvicorn.access", "HTTP 访问"),
    ("uvicorn.error", "服务运行时"),
    ("nginx.access.receiver", "前端访问采集"),
    ("diagnostic.frontend", "前端诊断"),
    ("services.tools.adapters.ontology", "本体工具"),
    ("services.tools.adapters.runtime_diagnostics", "日志诊断工具"),
    ("services.ai_runtime", "AI 运行时"),
    ("celery.beat", "定时调度"),
    ("celery.app.trace", "任务执行"),
)

_DOCKER_PREFIX = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2}))\s+(?P<body>.*)$"
)
_APP_HEADER = re.compile(
    r"^(?P<time>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:?\d{2})\s+"
    r"level=(?P<level>[A-Z]+)\s+service=(?P<service>\S+)\s+logger=(?P<logger>\S+)\s+"
    r"process=(?P<process>\d+)\s+request_id=(?P<request_id>\S+)\s+"
    r"project_id=(?P<project_id>\S+)\s+conversation_id=(?P<conversation_id>\S+)\s+"
    r"agent_run_id=(?P<agent_run_id>\S+)\s+source_message_id=(?P<source_message_id>\S+)\s+"
    r"task_id=(?P<task_id>\S+)\s+worker_id=(?P<worker_id>\S+)\s+(?P<message>.*)$"
)
_HTTP_REQUEST = re.compile(
    r"(?:method=(?P<method>[A-Z]+)\s+path=(?P<path>\S+))|"
    r"(?:\"(?P<uv_method>[A-Z]+)\s+(?P<uv_path>\S+)\s+HTTP/[\d.]+\")"
)
_EVENT = re.compile(r"^(?P<event>[A-Za-z_][A-Za-z0-9_.:-]{2,100})(?:\s|$|:)")
_STATUS_CODE = re.compile(r"(?:status_code=|HTTP/[\d.]+\"\s+|HTTP\s+)(?P<status>[1-5]\d{2})\b", re.IGNORECASE)
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_FILE_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})\.log(?:\.\d+)?$")
_SUBPROCESS_PREFIX = re.compile(r"^\[(?P<role>ai|data|control|scheduler|sync|dag)\]\s*", re.IGNORECASE)
_LOOSE_SERVICE = re.compile(r"(?:^|\s)service=(?P<service>[A-Za-z0-9_.:-]+)")


def _clip(text: Any, limit: int) -> str:
    value = str(text or "")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _parse_timestamp(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=LOCAL_TZ)
    return moment


def _dash(value: Any) -> str | None:
    text = str(value or "").strip()
    return None if not text or text == "-" else text


def _request_summary(message: str) -> tuple[str | None, str | None]:
    match = _HTTP_REQUEST.search(message)
    if not match:
        return None, None
    method = match.group("method") or match.group("uv_method")
    path = match.group("path") or match.group("uv_path")
    path = str(path or "").split("?", 1)[0][:500]
    return (str(method or "").upper() or None), (path or None)


def _event_name(message: str) -> str | None:
    method, path = _request_summary(message)
    if method and path:
        return f"{method} {path}"
    match = _EVENT.match(str(message or "").strip())
    if match:
        event = match.group("event")
        if event.upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE", "INFO", "WARN", "ERROR"}:
            return event[:160]
    return None


def _infer_level(text: str) -> str:
    upper = str(text or "").upper()
    if re.search(r"(?:^|\s)(?:CRITICAL|FATAL|ERROR)\b", upper) or "TRACEBACK (MOST RECENT CALL LAST)" in upper:
        return "ERROR"
    if re.search(r"(?:^|\s)(?:WARN|WARNING)\b", upper):
        return "WARNING"
    status = _STATUS_CODE.search(text)
    if status:
        code = int(status.group("status"))
        if code >= 500:
            return "ERROR"
        if code >= 400:
            return "WARNING"
    if upper.startswith("ERROR:") or upper.startswith("CRITICAL:"):
        return "ERROR"
    if upper.startswith("WARNING:") or upper.startswith("WARN:"):
        return "WARNING"
    if re.match(r"^[A-Z_][A-Z0-9_.]*(?:ERROR|EXCEPTION):", upper):
        return "ERROR"
    if upper.startswith(("RAISE ", 'FILE "', "TRACEBACK (MOST RECENT CALL LAST)")):
        return "ERROR"
    return "INFO"


def _normalise_level(value: Any, fallback_text: str) -> str:
    text = str(value or "").strip().upper()
    if text in {"CRITICAL", "FATAL", "ERROR"}:
        return "ERROR"
    if text in {"WARN", "WARNING"}:
        return "WARNING"
    if text in {"INFO", "NOTICE", "DEBUG"}:
        return "INFO"
    return _infer_level(fallback_text)


def _path_is_noise(path: str | None, message: str) -> bool:
    candidate = str(path or message or "").lower()
    if any(token in candidate for token in (
        "/health", "/ready", "/readiness", "/liveness", "/live", "/metrics",
        "/favicon.ico", "/robots.txt", "/swagger", "/openapi.json",
    )):
        return True
    if re.search(r"\.(?:css|js|map|png|jpg|jpeg|gif|svg|ico|woff2?|ttf)(?:[?#\s\"]|$)", candidate):
        return True
    if re.search(r"\bOPTIONS\s+/", candidate):
        return True
    return False


def _entry_is_noise(entry: dict[str, Any]) -> bool:
    """Drop startup/config chatter while keeping business requests and failures."""
    message = str(entry.get("message") or "").strip()
    logger_name = str(entry.get("logger") or "")
    lowered = message.lower()
    if logger_name == "casbin.policy":
        return True
    if lowered == "diagnostic_capture_initialized":
        return True
    if lowered.startswith(("registered connector:", "registered quality gate validator:", "model:")):
        return True
    if "upstream sent duplicate header line" in lowered:
        return True
    if lowered in {"r.r: sub, dom, obj, act", "p.p: sub, dom, obj, act", "e.e: some(where (p_eft == allow))", "m.m: g(r_sub, p_sub, r_dom) && r_obj == p_obj && r_act == p_act", "g.g: _, _, _"}:
        return True
    return _path_is_noise(entry.get("path"), message)


def _is_traceback_start(message: str) -> bool:
    text = str(message or "").strip().lower()
    return text.startswith(("traceback (most recent call last)", "during handling of the above exception"))


def _is_traceback_line(message: str) -> bool:
    text = str(message or "").rstrip()
    stripped = text.lstrip()
    if _is_traceback_start(text):
        return True
    if stripped.startswith(('File "', "raise ", "The above exception")):
        return True
    if text.startswith(("  ", "\t")):
        return True
    return bool(re.match(r"^[A-Za-z_][\w.]*(?:Error|Exception|Warning):", stripped))


def _merge_traceback_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    target: dict[str, Any] | None = None
    for entry in entries:
        structured = bool(entry.pop("_structured", True))
        message = str(entry.get("message") or "")
        if not structured and _is_traceback_start(message):
            if merged:
                target = merged[-1]
                target["traceback"] = ((target.get("traceback") or "") + "\n" + message).strip()
            continue
        if not structured and target is not None and _is_traceback_line(message):
            target["traceback"] = ((target.get("traceback") or "") + "\n" + message).strip()
            continue
        target = None
        merged.append(entry)
    return merged


def _role_from_prefix(value: str) -> str | None:
    return {
        "ai": "ai-worker",
        "data": "data-worker",
        "control": "scheduled-control-worker",
        "scheduler": "scheduler",
        "sync": "data-sync-backend",
        "dag": "data-worker",
    }.get(str(value or "").lower())


def _module_label(logger_name: str) -> str | None:
    text = str(logger_name or "").strip()
    if not text:
        return None
    for prefix, label in _MODULE_RULES:
        if text == prefix or text.startswith(prefix + "."):
            return label
    parts = [part for part in text.split(".") if part]
    return ".".join(parts[-2:]) if parts else text


def _role_label(role: str) -> str:
    return (_ROLE_META.get(role) or {}).get("label") or role


def _parse_log_line(line: str, *, service_key: str, container: str | None = None) -> dict[str, Any] | None:
    raw = _ANSI.sub("", str(line or "")).rstrip("\r\n")
    if not raw.strip():
        return None

    docker_match = _DOCKER_PREFIX.match(raw)
    timestamp = None
    body = raw
    if docker_match:
        timestamp = _parse_timestamp(docker_match.group("ts"))
        body = docker_match.group("body")

    prefix_role = None
    prefix_match = _SUBPROCESS_PREFIX.match(body)
    if prefix_match:
        prefix_role = _role_from_prefix(prefix_match.group("role"))
        body = body[prefix_match.end():]

    level = _infer_level(body)
    logger_name = ""
    message = body
    request_id = None
    project_id = None
    task_id = None
    inner_service = None
    inner_time = None
    match = _APP_HEADER.match(body)
    if match:
        data = match.groupdict()
        inner_time = _parse_timestamp(data.get("time"))
        level = _normalise_level(data.get("level"), body)
        logger_name = str(data.get("logger") or "")
        message = str(data.get("message") or "")
        request_id = _dash(data.get("request_id"))
        project_id = _dash(data.get("project_id"))
        task_id = _dash(data.get("task_id"))
        inner_service = _dash(data.get("service"))
    else:
        loose_service = _LOOSE_SERVICE.search(body)
        if loose_service:
            inner_service = loose_service.group("service")

    timestamp = inner_time or timestamp
    if timestamp is None:
        timestamp = datetime.now(timezone.utc)

    message = redact_log_text(message)
    traceback = ""
    if "\nTraceback" in message or "\ntraceback:" in message:
        split_at = message.find("\ntraceback:")
        if split_at < 0:
            split_at = message.find("\nTraceback")
        if split_at >= 0:
            traceback = _clip(message[split_at + 1:], MAX_TRACEBACK_CHARS)
            message = message[:split_at]

    method, path = _request_summary(message)
    event = _event_name(message)
    meta = _SERVICE_META.get(service_key, {})
    role = inner_service or prefix_role or service_key
    return {
        "time": timestamp.isoformat(),
        "level": level,
        "service": service_key,
        "service_label": meta.get("label") or service_key,
        "role": role,
        "role_label": _role_label(role),
        "container": container,
        "logger": logger_name or None,
        "module_label": _module_label(logger_name),
        "event": event,
        "method": method,
        "path": path,
        "message": _clip(message, MAX_MESSAGE_CHARS),
        "traceback": _clip(traceback, MAX_TRACEBACK_CHARS) or None,
        "request_id": request_id,
        "project_id": project_id,
        "task_id": task_id,
        "_structured": bool(match),
    }


def _iter_reverse_lines(path: Path) -> Iterator[str]:
    try:
        with path.open("rb") as stream:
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
    except OSError:
        return


def _file_date(path: Path) -> str | None:
    match = _FILE_DATE.search(path.name)
    if match:
        return match.group(1)
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, LOCAL_TZ).date().isoformat()
    except OSError:
        return None


def _safe_log_files(directory: Path, pattern: str) -> list[Path]:
    try:
        if directory.is_symlink() or not directory.is_dir():
            return []
        return sorted(
            (
                item for item in directory.glob(pattern)
                if item.is_file() and not item.is_symlink()
            ),
            key=lambda item: (_file_date(item) or "", item.name),
            reverse=True,
        )
    except OSError:
        return []


def _container_log_root() -> tuple[Path, str | None]:
    root = Path(os.getenv("CONTAINER_LOG_ROOT", "/app/container-logs")).expanduser()
    project = _dash(os.getenv("CONTAINER_LOG_PROJECT"))
    if not root.is_absolute():
        root = (Path.cwd() / root).resolve()
    else:
        try:
            root = root.resolve()
        except OSError:
            pass
    if project:
        project_root = root / project
        if project_root.is_dir():
            return project_root, project
    try:
        if root.is_dir() and any(child.is_dir() for child in root.iterdir()):
            return root, project
    except OSError:
        pass
    return (root / project) if project else root, project


def _discover_container_sources() -> dict[str, dict[str, Any]]:
    root, project = _container_log_root()
    sources: dict[str, dict[str, Any]] = {}
    try:
        if root.is_symlink() or not root.is_dir():
            return sources
        files = list(root.glob("*/*/*/*"))
    except OSError:
        return sources
    for path in files:
        if not path.is_file() or path.is_symlink() or ".log" not in path.name:
            continue
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        parts = relative.parts
        if len(parts) != 4:
            continue
        category, service, container, _filename = parts
        if not service or service.startswith("."):
            continue
        source = sources.setdefault(service, {
            "key": service,
            "kind": "container",
            "category": category,
            "containers": set(),
            "files": [],
            "project": project,
        })
        source["containers"].add(container)
        source["files"].append(path)
    for source in sources.values():
        source["files"].sort(key=lambda item: (_file_date(item) or "", item.name), reverse=True)
    return sources


def _discover_runtime_sources(existing: set[str]) -> dict[str, dict[str, Any]]:
    runtime_root = Path(os.getenv("FILE_STORAGE_PATH", "/app/storage")).expanduser().resolve() / ".runtime" / "logs"
    sources: dict[str, dict[str, Any]] = {}
    roles = (
        "backend", "ai-worker", "data-worker", "scheduled-control-worker",
        "scheduler", "celery-beat", "data-sync-backend", "frontend-nginx",
    )
    for role in roles:
        if role in existing:
            continue
        if role == "frontend-nginx" and "frontend" in existing:
            continue
        files = _safe_log_files(runtime_root / role, f"{role}-*.log*")
        if not files:
            continue
        meta = _SERVICE_META.get(role, {})
        sources[role] = {
            "key": role,
            "kind": "runtime",
            "category": meta.get("category", "other"),
            "containers": set(),
            "files": files,
        }
    return sources


def _all_sources() -> dict[str, dict[str, Any]]:
    # The service selector must mirror the actual Compose containers. When the
    # host collector is available it already covers every current container,
    # while the shared runtime volume can retain stale files from retired
    # workers (ai-worker/data-worker/etc. after consolidation). Only fall back
    # to runtime roles when no container log source exists at all.
    container_sources = _discover_container_sources()
    if container_sources:
        return container_sources
    return _discover_runtime_sources(set())


MAX_ROLE_SCAN_LINES = 20_000


def _source_roles(source: dict[str, Any]) -> list[dict[str, Any]]:
    role_counts: Counter[str] = Counter()
    lines_scanned = 0
    containers = sorted(source.get("containers") or [])
    container = containers[0] if len(containers) == 1 else None
    for path in source.get("files", []):
        for line in _iter_reverse_lines(path):
            lines_scanned += 1
            entry = _parse_log_line(line, service_key=str(source["key"]), container=container)
            if entry and entry.get("role"):
                role_counts[str(entry["role"])] += 1
            if lines_scanned >= MAX_ROLE_SCAN_LINES:
                break
        if lines_scanned >= MAX_ROLE_SCAN_LINES:
            break
    if not role_counts:
        role_counts[str(source["key"])] = 1
    roles = [
        {"key": role, "label": _role_label(role), "count": count}
        for role, count in role_counts.items()
    ]
    roles.sort(key=lambda item: (_ROLE_META.get(item["key"], {}).get("order", 999), -item["count"], item["label"]))
    return roles


def _service_row(source: dict[str, Any]) -> dict[str, Any]:
    key = str(source["key"])
    meta = _SERVICE_META.get(key, {})
    dates = sorted({date for path in source.get("files", []) if (date := _file_date(path))}, reverse=True)
    latest = None
    if source.get("files"):
        try:
            latest = datetime.fromtimestamp(source["files"][0].stat().st_mtime, LOCAL_TZ).isoformat()
        except OSError:
            latest = None
    return {
        "key": key,
        "label": meta.get("label") or key,
        "category": meta.get("category") or source.get("category") or "other",
        "category_label": _CATEGORY_LABELS.get(meta.get("category") or source.get("category") or "other", "其他服务"),
        "kind": source.get("kind") or "container",
        "containers": sorted(source.get("containers") or []),
        "roles": _source_roles(source),
        "dates": dates[:31],
        "latest_at": latest,
        "available": bool(source.get("files")),
    }


def _source_status(sources: dict[str, dict[str, Any]]) -> dict[str, Any]:
    root, project = _container_log_root()
    container_available = any(
        source.get("kind") == "container" and source.get("files")
        for source in sources.values()
    )
    runtime_available = any(
        source.get("kind") == "runtime" and source.get("files")
        for source in sources.values()
    )
    note = "日志目录可用，默认隐藏健康检查和静态资源请求。"
    if not container_available and runtime_available:
        note = "当前读取共享运行日志；宿主机容器日志采集尚未挂载到后端。"
    elif not container_available and not runtime_available:
        note = "暂未发现日志文件，请确认容器日志采集服务已启动并挂载到后端。"
    return {
        "container_root": str(root),
        "project": project,
        "container_logs_available": container_available,
        "runtime_logs_available": runtime_available,
        "note": note,
    }


def build_log_catalog() -> dict[str, Any]:
    sources = _all_sources()
    rows = [_service_row(source) for source in sources.values() if source.get("files")]
    rows.sort(key=lambda row: (_SERVICE_META.get(row["key"], {}).get("order", 999), row["label"]))
    return {
        "services": rows,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": _source_status(sources),
    }


def _parse_range(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    resolved_end = end or now
    resolved_start = start or (resolved_end - timedelta(minutes=30))
    if resolved_start.tzinfo is None:
        resolved_start = resolved_start.replace(tzinfo=LOCAL_TZ)
    if resolved_end.tzinfo is None:
        resolved_end = resolved_end.replace(tzinfo=LOCAL_TZ)
    if resolved_start >= resolved_end:
        raise ValueError("时间范围起点必须早于终点")
    if resolved_end - resolved_start > MAX_WINDOW:
        raise ValueError("单次查询时间范围不能超过 7 天")
    if resolved_end > now + timedelta(minutes=5):
        raise ValueError("时间范围终点不能晚于当前时间")
    return resolved_start, resolved_end


def _entry_matches(entry: dict[str, Any], level: str, keyword: str, role: str) -> bool:
    if level != "all" and entry.get("level") != level.upper():
        return False
    if role and entry.get("role") != role:
        return False
    if keyword:
        haystack = " ".join(str(entry.get(key) or "") for key in (
            "service_label", "role_label", "role", "logger", "module_label", "event", "method", "path",
            "message", "request_id", "project_id",
        )).casefold()
        if keyword.casefold() not in haystack:
            return False
    return True


def _read_source(
    source: dict[str, Any],
    *,
    start: datetime,
    end: datetime,
    level: str,
    keyword: str,
    role: str,
    hide_noise: bool,
    limit: int,
) -> dict[str, Any]:
    selected: list[dict[str, Any]] = []
    level_counts: Counter[str] = Counter()
    matched = 0
    hidden_noise = 0
    lines_scanned = 0
    files_scanned = 0
    truncated = False
    containers = sorted(source.get("containers") or [])
    container = containers[0] if len(containers) == 1 else None
    # Collector files are named by Asia/Shanghai calendar day while API filters
    # arrive as UTC instants. Compare local days, not UTC days, around midnight.
    start_day = start.astimezone(LOCAL_TZ).date()
    end_day = end.astimezone(LOCAL_TZ).date()

    for path in source.get("files", []):
        date = _file_date(path)
        if date:
            try:
                day = datetime.fromisoformat(date).date()
                if day < start_day or day > end_day:
                    continue
            except ValueError:
                pass
        files_scanned += 1
        for line in _iter_reverse_lines(path):
            lines_scanned += 1
            entry = _parse_log_line(line, service_key=str(source["key"]), container=container)
            if entry is None:
                continue
            try:
                moment = datetime.fromisoformat(str(entry["time"]))
            except (ValueError, TypeError):
                continue
            if moment < start or moment > end:
                continue
            if not _entry_matches(entry, level, keyword, role):
                continue
            if hide_noise and _entry_is_noise(entry):
                hidden_noise += 1
                continue
            matched += 1
            level_counts[str(entry.get("level") or "INFO")] += 1
            if len(selected) < limit:
                selected.append(entry)
            else:
                truncated = True
            if lines_scanned >= MAX_SCAN_LINES_PER_SOURCE:
                truncated = True
                break
        if lines_scanned >= MAX_SCAN_LINES_PER_SOURCE:
            break
    selected.reverse()
    before_merge = len(selected)
    levels_before = Counter(str(item.get("level") or "INFO") for item in selected)
    selected = _merge_traceback_entries(selected)
    if len(selected) < before_merge:
        merged_levels = Counter(str(item.get("level") or "INFO") for item in selected)
        for level_name, count in (levels_before - merged_levels).items():
            level_counts[level_name] -= count
        matched = max(0, matched - (before_merge - len(selected)))
    return {
        "entries": selected,
        "matched": matched,
        "level_counts": level_counts,
        "hidden_noise": hidden_noise,
        "lines_scanned": lines_scanned,
        "files_scanned": files_scanned,
        "truncated": truncated,
    }


def read_logs(
    *,
    service: str = "all",
    start: datetime | None = None,
    end: datetime | None = None,
    level: str = "all",
    keyword: str = "",
    role: str = "",
    hide_noise: bool = True,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    resolved_start, resolved_end = _parse_range(start, end)
    requested_level = str(level or "all").lower()
    if requested_level not in {"all", "info", "warning", "error"}:
        requested_level = "all"
    requested_limit = max(50, min(int(limit or DEFAULT_LIMIT), 1000))
    source_map = _all_sources()
    if service != "all" and service not in source_map:
        raise ValueError("日志服务不在允许范围内")
    selected_sources = list(source_map.values()) if service == "all" else [source_map[service]]
    batches: list[dict[str, Any]] = []
    level_counts: Counter[str] = Counter()
    hidden_noise = 0
    lines_scanned = 0
    files_scanned = 0
    matched = 0
    truncated = False
    for source in selected_sources:
        batch = _read_source(
            source,
            start=resolved_start,
            end=resolved_end,
            level=requested_level,
            keyword=str(keyword or "").strip()[:200],
            role=str(role or "").strip(),
            hide_noise=bool(hide_noise),
            limit=requested_limit,
        )
        batches.append({"source": source, "batch": batch})
        level_counts.update(batch["level_counts"])
        hidden_noise += batch["hidden_noise"]
        lines_scanned += batch["lines_scanned"]
        files_scanned += batch["files_scanned"]
        matched += batch["matched"]
        truncated = truncated or batch["truncated"]

    entries = [entry for batch in batches for entry in batch["batch"]["entries"]]
    entries.sort(key=lambda item: (item.get("time") or "", item.get("service") or "", item.get("message") or ""))
    if len(entries) > requested_limit:
        entries = entries[-requested_limit:]
        truncated = True
    return {
        "entries": entries,
        "total": matched,
        "returned": len(entries),
        "level_counts": {"info": level_counts.get("INFO", 0), "warning": level_counts.get("WARNING", 0), "error": level_counts.get("ERROR", 0)},
        "hidden_noise": hidden_noise,
        "files_scanned": files_scanned,
        "lines_scanned": lines_scanned,
        "truncated": truncated,
        "window": {"start": resolved_start.isoformat(), "end": resolved_end.isoformat()},
        "service": service,
        "level": requested_level,
        "keyword": str(keyword or "").strip()[:200] or None,
        "hide_noise": bool(hide_noise),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_note": _source_status(source_map)["note"],
    }
