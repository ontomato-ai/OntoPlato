"""数据同步服务的运行日志。

与主后端同一套单行格式，写进共享卷，供管理员在 AI 对话框里用统一工具排查。
容器没注入 `DIAGNOSTIC_LOG_DIR` 时退化为只写 stdout，不影响服务启动。
"""
from __future__ import annotations

import logging
import logging.config
import os
import re
import sys
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path

SERVICE_NAME = "data-sync-backend"
ROLE = "data-sync-backend"
MAX_BYTES = 8 * 1024 * 1024
BACKUP_COUNT = 3
RETENTION_DAYS = 30

# 与 backend/app/log_config.py 的 _FORMAT 保持一致，工具按同一正则解析。
_FORMAT = (
    "%(asctime)s level=%(levelname)s service=%(service_name)s logger=%(name)s "
    "process=%(process)d request_id=%(request_id)s project_id=%(project_id)s "
    "conversation_id=%(conversation_id)s agent_run_id=%(agent_run_id)s "
    "source_message_id=%(source_message_id)s task_id=%(task_id)s "
    "worker_id=%(worker_id)s %(message)s"
)
_CONTEXT_FIELDS = (
    "request_id",
    "project_id",
    "conversation_id",
    "agent_run_id",
    "source_message_id",
    "task_id",
    "worker_id",
)
_REQUEST_ID: ContextVar[str] = ContextVar("data_sync_request_id", default="-")

_REDACTIONS = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?)[^\s,;]+"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|password|token|secret|cookie)\b(\s*[:=]\s*)"
            r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"\bsk-[A-Za-z0-9._-]+\b"), "[REDACTED]"),
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^:/\s]+:)[^@\s]+(@)"), r"\1[REDACTED]\2"),
)


def redact(value: object) -> str:
    text = str(value or "")
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def bind_request_id(value: str) -> None:
    _REQUEST_ID.set(value or "-")


def clear_request_id() -> None:
    _REQUEST_ID.set("-")


class DefaultsFilter(logging.Filter):
    """补齐主后端格式要求的上下文字段，并做一次凭据脱敏。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.service_name = SERVICE_NAME
        for field in _CONTEXT_FIELDS:
            if not getattr(record, field, None):
                setattr(record, field, _REQUEST_ID.get() if field == "request_id" else "-")
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


class ServiceLogFormatter(logging.Formatter):
    """单行头 + 独立堆栈段；堆栈同样脱敏，且只输出一次。"""

    def format(self, record: logging.LogRecord) -> str:
        exc_info = record.exc_info
        exc_text = record.exc_text
        record.exc_info = None
        record.exc_text = None
        try:
            head = super().format(record)
        finally:
            record.exc_info = exc_info
            record.exc_text = exc_text
        if not exc_info:
            return head
        return f"{head}\ntraceback:\n{redact(self.formatException(exc_info))}"


class DailyFileHandler(logging.FileHandler):
    """单进程数据同步服务按自然日写文件，并在日切时自动切换路径。"""

    _DATE_FILE = re.compile(r"^(?P<prefix>.+)-(?P<date>\d{4}-\d{2}-\d{2})\.log(?:\.\d+)?$")

    def __init__(self, directory: Path, *, prefix: str, encoding: str = "utf-8", retention_days: int = RETENTION_DAYS):
        self.directory = Path(directory)
        self.prefix = str(prefix)
        self.retention_days = max(int(retention_days), 1)
        self._last_cleanup_date = ""
        self.directory.mkdir(mode=0o777, parents=True, exist_ok=True)
        try:
            os.chmod(self.directory, 0o777)
        except OSError:
            pass
        self._cleanup_old_files(datetime.now().date().isoformat())
        super().__init__(self._path_for(datetime.now()), mode="a", encoding=encoding, delay=False)

    def _path_for(self, when: datetime) -> str:
        return str(self.directory / f"{self.prefix}-{when.strftime('%Y-%m-%d')}.log")

    def _cleanup_old_files(self, today: str) -> None:
        if self._last_cleanup_date == today:
            return
        self._last_cleanup_date = today
        try:
            current = date.fromisoformat(today)
        except ValueError:
            return
        keep_dates = {(current - timedelta(days=offset)).isoformat() for offset in range(self.retention_days)}
        try:
            for item in self.directory.iterdir():
                if item.is_symlink() or not item.is_file():
                    continue
                match = self._DATE_FILE.match(item.name)
                if match and match.group("prefix") == self.prefix and match.group("date") not in keep_dates:
                    item.unlink(missing_ok=True)
        except OSError:
            pass

    def emit(self, record: logging.LogRecord) -> None:
        when = datetime.fromtimestamp(record.created)
        desired = self._path_for(when)
        if desired != self.baseFilename:
            if self.stream:
                self.stream.close()
                self.stream = None
            self.baseFilename = desired
        self._cleanup_old_files(when.date().isoformat())
        super().emit(record)


def setup_service_logging() -> None:
    """配置一次。没有 DIAGNOSTIC_LOG_DIR 时只保留 stdout。

    文件写入按自然日切换路径，默认保留 30 天。data-sync 是单进程 uvicorn，
    不存在多进程共写同一文件的竞争；跨服务统一目录由主后端诊断工具读取。
    """

    level = "DEBUG" if os.getenv("DATA_SYNC_DEBUG") else "INFO"
    targets = ["console"]
    handlers: dict[str, object] = {
        "console": {
            "class": "logging.StreamHandler",
            "level": level,
            "formatter": "service",
            "filters": ["service_defaults"],
            "stream": "ext://sys.stdout",
        }
    }
    log_dir = os.getenv("DIAGNOSTIC_LOG_DIR", "").strip()
    if log_dir:
        try:
            directory = Path(log_dir) / ROLE
            directory.mkdir(mode=0o777, parents=True, exist_ok=True)
            try:
                os.chmod(directory, 0o777)
            except OSError:
                pass
        except OSError:
            directory = None
        if directory is not None:
            handlers["runtime"] = {
                "()": "app.log_setup.DailyFileHandler",
                "level": level,
                "formatter": "service",
                "filters": ["service_defaults"],
                "directory": str(directory),
                "prefix": ROLE,
                "encoding": "utf-8",
                "retention_days": int(os.getenv("RUNTIME_LOG_RETENTION_DAYS", RETENTION_DAYS)),
            }
            targets.append("runtime")

    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "filters": {"service_defaults": {"()": DefaultsFilter}},
            "formatters": {
                "service": {"format": _FORMAT, "datefmt": "%Y-%m-%dT%H:%M:%S%z"},
            },
            "handlers": handlers,
            "root": {"level": level, "handlers": targets},
            "loggers": {
                "uvicorn": {"level": "INFO", "handlers": targets, "propagate": False},
                "uvicorn.error": {"level": "INFO", "handlers": targets, "propagate": False},
                "uvicorn.access": {"level": "INFO", "handlers": targets, "propagate": False},
                "httpx": {"level": "WARNING", "handlers": targets, "propagate": False},
                "httpcore": {"level": "WARNING", "handlers": targets, "propagate": False},
            },
        }
    )
    if "runtime" not in targets:
        logging.getLogger(__name__).warning(
            "diagnostic_log_dir_missing service=%s 运行日志只写 stdout", SERVICE_NAME
        )
