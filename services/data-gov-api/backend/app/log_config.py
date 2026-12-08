"""Application logging configuration."""

from __future__ import annotations

import logging
import logging.config
import os
import re
from datetime import datetime
from pathlib import Path

from app.config import settings
from app.logging_context import redact_log_text


_LOGGING_CONFIGURED = False
_FORMAT = (
    "%(asctime)s level=%(levelname)s service=%(service_name)s logger=%(name)s "
    "process=%(process)d request_id=%(request_id)s project_id=%(project_id)s "
    "conversation_id=%(conversation_id)s agent_run_id=%(agent_run_id)s "
    "source_message_id=%(source_message_id)s task_id=%(task_id)s "
    "worker_id=%(worker_id)s %(message)s"
)
# 诊断日志必须跨容器重建存活，因此写在 FILE_STORAGE_PATH 的共享卷内，
# 而不是容器工作目录下的 logs/（那份在部署中不挂卷，重建即丢）。
RUNTIME_LOG_MAX_BYTES = 8 * 1024 * 1024
RUNTIME_LOG_BACKUP_COUNT = 3
RUNTIME_LOG_RETENTION_DAYS = 30
# 只允许已知运行角色写自己的文件，避免环境值被当作路径片段。
# 注意 compose 里 celery-beat 的 SERVICE_ROLE 是 `scheduler`（与 diagnostic_log 的
# BACKEND_SOURCES 对齐），不是服务名 `celery-beat`；漏了它调度进程的日志永远不落盘。
RUNTIME_LOG_ROLES = frozenset(
    {
        "backend",
        "ai-worker",
        "data-worker",
        "scheduled-control-worker",
        "scheduler",
        "celery-beat",
        # 数据同步后端是独立服务（data-sync-service），日志格式与本服务一致，
        # 由它自己的 app/log_setup.py 写入同一目录。
        "data-sync-backend",
        # 前端 nginx 的 /api/ 访问日志，由本服务收 syslog 后落盘
        # （app/nginx_access_receiver.py）。
        "frontend-nginx",
    }
)


def runtime_log_dir() -> Path:
    """返回运行日志所在目录（共享卷内，Harness 诊断工具的唯一读取来源）。"""

    return Path(settings.FILE_STORAGE_PATH).resolve() / ".runtime" / "logs"


class RuntimeLogFormatter(logging.Formatter):
    """单行头保留相关性字段，堆栈另起一段并复用同一套凭据脱敏。

    默认 formatter 只在格式串里声明 `%(exc_info)s` 时才输出堆栈，而声明后
    无异常的行会多出一个 `None`。这里显式拼接，既不污染正常行，也不丢堆栈。
    """

    def format(self, record: logging.LogRecord) -> str:
        # 暂时摘掉 exc_info 与排在前面的 handler 缓存的 exc_text，否则基类会先
        # 追加一次未脱敏的堆栈；格式化结束后原样恢复，不影响其他 handler。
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
        return f"{head}\ntraceback:\n{redact_log_text(self.formatException(exc_info))}"


def _lock_stream(stream) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        return
    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_EX)


def _unlock_stream(stream) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class SharedVolumeLogHandler(logging.Handler):
    """同角色多进程共写一个日志文件。

    uvicorn 多进程与 Celery prefork 都会写同一角色文件。轮转必须在锁内完成，
    否则一个进程把文件改名的同时另一个进程仍在写旧 inode，日志会静默丢失。
    """

    def __init__(self, path: Path, *, max_bytes: int, backup_count: int) -> None:
        super().__init__()
        self.path = path
        self.base_path = str(path)
        self.max_bytes = max(int(max_bytes), 1)
        self.backup_count = max(int(backup_count), 0)
        self._ensure_dir()

    def _ensure_dir(self) -> None:
        # 运行日志要跨服务共写：主后端（appuser）、AI Worker、数据同步服务（各自镜像
        # 里的用户 uid 可能不同）都写同一个目录。目录建成 0777，否则先启动的那个
        # 会把目录锁成 0700，其他服务只能静默失败。
        directory = self.path.parent
        directory.mkdir(mode=0o777, parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o777)
        except OSError:
            pass

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            current = os.path.getsize(self.base_path)
        except OSError:
            return
        if current + incoming <= self.max_bytes:
            return
        for index in range(self.backup_count - 1, 0, -1):
            source = f"{self.base_path}.{index}"
            if os.path.exists(source):
                os.replace(source, f"{self.base_path}.{index + 1}")
        if self.backup_count:
            os.replace(self.base_path, f"{self.base_path}.1")
        else:
            try:
                os.remove(self.base_path)
            except OSError:
                pass

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self.format(record)
            self._ensure_dir()
            lock_path = f"{self.base_path}.lock"
            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(lock_path, flags, 0o600), "r+b") as lock:
                if os.name == "nt" and os.fstat(lock.fileno()).st_size == 0:
                    lock.write(b"0")
                    lock.flush()
                _lock_stream(lock)
                try:
                    self._rotate_if_needed(len(text.encode("utf-8")) + 1)
                    created = not os.path.exists(self.base_path)
                    with open(self.base_path, "a", encoding="utf-8") as stream:
                        stream.write(text + "\n")
                    if created:
                        # 同一文件会被其他服务的进程追加，创建者不能独占成 0644。
                        os.chmod(self.base_path, 0o666)
                finally:
                    _unlock_stream(lock)
        except Exception:
            # 诊断日志写失败不能影响业务日志与请求处理。
            self.handleError(record)


class DailyVolumeLogHandler(SharedVolumeLogHandler):
    """同角色多进程按天共写，每个自然日保留一个完整文件。

    文件名不使用 ``TimedRotatingFileHandler`` 的进程启动时间后缀；每个日志
    record 按自己的日期选择 ``<role>-YYYY-MM-DD.log``，因此跨午夜、多进程和
    Celery prefork 都落在同一个自然日文件里。
    """

    _DATE_FILE = re.compile(r"^(?P<role>.+)-(?P<date>\d{4}-\d{2}-\d{2})\.log(?:\.\d+)?$")

    def __init__(
        self,
        directory: Path,
        *,
        role: str,
        max_bytes: int,
        backup_count: int,
        retention_days: int,
    ) -> None:
        self.directory = Path(directory)
        self.role = str(role)
        self.retention_days = max(int(retention_days), 1)
        self._last_cleanup_date = ""
        initial = self._path_for_timestamp(datetime.now())
        super().__init__(initial, max_bytes=max_bytes, backup_count=backup_count)
        self._cleanup_old_files(datetime.now().date().isoformat())

    def _rotate_if_needed(self, incoming: int) -> None:
        # Daily retention owns rotation. Size-based truncation would discard today's logs.
        return

    def _path_for_timestamp(self, when: datetime) -> Path:
        return self.directory / f"{self.role}-{when.strftime('%Y-%m-%d')}.log"

    def _cleanup_old_files(self, today: str) -> None:
        if self._last_cleanup_date == today:
            return
        self._last_cleanup_date = today
        keep_dates: set[str] = set()
        try:
            from datetime import date, timedelta

            current = date.fromisoformat(today)
            keep_dates = {
                (current - timedelta(days=offset)).isoformat()
                for offset in range(self.retention_days)
            }
        except ValueError:
            return
        try:
            for item in self.directory.iterdir():
                if item.is_symlink() or not item.is_file():
                    continue
                match = self._DATE_FILE.match(item.name)
                if match and match.group("role") == self.role and match.group("date") not in keep_dates:
                    item.unlink(missing_ok=True)
        except OSError:
            # 清理失败不能阻塞业务日志写入；下一次自然日会继续尝试。
            pass

    def emit(self, record: logging.LogRecord) -> None:
        when = datetime.fromtimestamp(record.created)
        self.path = self._path_for_timestamp(when)
        self.base_path = str(self.path)
        self._cleanup_old_files(when.date().isoformat())
        super().emit(record)


def runtime_log_handler() -> logging.Handler:
    role = os.getenv("SERVICE_ROLE") or "backend"
    if role not in RUNTIME_LOG_ROLES:
        import sys

        sys.stderr.write(f"runtime_log_disabled role_not_allowed={role}\n")
        return logging.NullHandler()
    try:
        handler = DailyVolumeLogHandler(
            runtime_log_dir() / role,
            role=role,
            max_bytes=RUNTIME_LOG_MAX_BYTES,
            backup_count=RUNTIME_LOG_BACKUP_COUNT,
            retention_days=int(os.getenv("RUNTIME_LOG_RETENTION_DAYS", RUNTIME_LOG_RETENTION_DAYS)),
        )
    except OSError as exc:
        import sys

        sys.stderr.write(
            f"runtime_log_disabled dir={runtime_log_dir()} role={role} error={exc}\n"
        )
        return logging.NullHandler()
    handler.setFormatter(
        RuntimeLogFormatter(fmt=_FORMAT, datefmt="%Y-%m-%dT%H:%M:%S%z")
    )
    return handler


def _logging_config() -> dict:
    level = "DEBUG" if settings.DEBUG else "INFO"
    service_name = os.getenv("SERVICE_ROLE") or "backend"
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {
            "context_and_redaction": {
                "()": "app.logging_context.ContextAndRedactionFilter",
                "service_name": service_name,
            }
        },
        "formatters": {
            "structured_text": {
                "format": _FORMAT,
                "datefmt": "%Y-%m-%dT%H:%M:%S%z",
            }
        },
        "handlers": {
            "diagnostic": {"()": "app.diagnostic_log.diagnostic_backend_handler", "level": "INFO"},
            "diagnostic_frontend": {"()": "app.diagnostic_log.diagnostic_frontend_handler", "level": "INFO"},
            # 持久卷内的完整运行日志：Harness 诊断工具只读这一份。
            "runtime": {"()": "app.log_config.runtime_log_handler", "level": "INFO", "filters": ["context_and_redaction"]},
            "console": {
                "class": "logging.StreamHandler",
                "level": level,
                "formatter": "structured_text",
                "filters": ["context_and_redaction"],
                "stream": "ext://sys.stdout",
            },
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "level": "INFO",
                "formatter": "structured_text",
                "filters": ["context_and_redaction"],
                "filename": "logs/app.log",
                "maxBytes": 10 * 1024 * 1024,
                "backupCount": 5,
                "encoding": "utf-8",
                "delay": True,
            },
            "error_file": {
                "class": "logging.handlers.RotatingFileHandler",
                "level": "ERROR",
                "formatter": "structured_text",
                "filters": ["context_and_redaction"],
                "filename": "logs/error.log",
                "maxBytes": 10 * 1024 * 1024,
                "backupCount": 5,
                "encoding": "utf-8",
                "delay": True,
            },
        },
        "root": {
            "level": level,
            "handlers": ["console", "file", "error_file", "diagnostic", "runtime"],
        },
        "loggers": {
            "diagnostic.frontend": {"level": "INFO", "handlers": ["diagnostic_frontend", "runtime"], "propagate": False},
            "uvicorn": {"level": "INFO", "handlers": ["console", "diagnostic", "runtime"], "propagate": False},
            "uvicorn.error": {"level": "INFO", "handlers": ["console", "diagnostic", "runtime"], "propagate": False},
            "uvicorn.access": {"level": "WARNING", "handlers": ["console", "runtime"], "propagate": False},
            "celery": {"level": "INFO", "handlers": ["console", "diagnostic", "runtime"], "propagate": False},
            "kombu": {"level": "INFO", "handlers": ["console"], "propagate": False},
            "redis": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "httpcore": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "httpx": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "openai": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            # LiteLLM DEBUG records include the request body in some provider
            # paths. Keep SDK warnings visible without allowing payloads to
            # inherit the application DEBUG level during local development.
            "LiteLLM": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "litellm": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "langchain_litellm": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "celery.app.trace": {"level": "WARNING", "handlers": ["console", "diagnostic", "runtime"], "propagate": False},
            "sqlalchemy": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "sqlalchemy.engine": {"level": "WARNING", "handlers": ["console"], "propagate": False},
            "sqlalchemy.engine.Engine": {
                "level": "WARNING",
                "handlers": ["console"],
                "propagate": False,
            },
        },
    }


def setup_logging(*, force: bool = False) -> None:
    """Configure logging once per process."""
    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED and not force:
        return
    os.makedirs("logs", exist_ok=True)
    logging.config.dictConfig(_logging_config())
    _LOGGING_CONFIGURED = True
    logging.getLogger(__name__).info('diagnostic_capture_initialized', extra={'diagnostic_startup': True})


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


class LoggerContext:
    """Compatibility facade for existing call sites."""

    def __init__(self, logger: logging.Logger):
        self.logger = logger

    def log(self, level: int, msg: str, *args, **kwargs):
        self.logger.log(level, msg, *args, **kwargs)

    def info(self, msg: str, *args, **kwargs):
        self.log(logging.INFO, msg, *args, **kwargs)

    def debug(self, msg: str, *args, **kwargs):
        self.log(logging.DEBUG, msg, *args, **kwargs)

    def warning(self, msg: str, *args, **kwargs):
        self.log(logging.WARNING, msg, *args, **kwargs)

    def error(self, msg: str, *args, **kwargs):
        self.log(logging.ERROR, msg, *args, **kwargs)

    def exception(self, msg: str, *args, **kwargs):
        self.log(logging.ERROR, msg, *args, exc_info=True, **kwargs)
