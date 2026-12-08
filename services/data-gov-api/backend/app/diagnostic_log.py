"""将运行错误投影到独立诊断日志。只写结构化元数据，不格式化原始消息。"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

# 仅允许已知运行角色写入，避免环境值被用作路径。
BACKEND_SOURCES = (
    'backend', 'ai-worker', 'data-worker', 'scheduled-control-worker', 'scheduler',
)
SOURCES = (*BACKEND_SOURCES, 'frontend')
MAX_FILE_BYTES = 512 * 1024
BACKUP_COUNT = 3
_SYMBOL = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]{0,119}\Z')


def diagnostic_root() -> Path:
    from app.config import settings

    return Path(settings.FILE_STORAGE_PATH).resolve() / '.runtime' / 'diagnostic-events'


def diagnostic_symbol(value: str, default: str = 'unknown') -> str:
    return value if isinstance(value, str) and _SYMBOL.fullmatch(value) else default


def event_time(timestamp: float | None = None) -> str:
    now = (datetime.now(timezone.utc) if timestamp is None
           else datetime.fromtimestamp(timestamp, timezone.utc))
    return now.isoformat(timespec='milliseconds')


class DiagnosticLogHandler(RotatingFileHandler):
    def __init__(self, root: Path, source: str):
        if source not in SOURCES:
            raise ValueError('unknown diagnostic log source')
        self.root = root
        self.source = source
        super().__init__(root / f'{source}.jsonl', maxBytes=MAX_FILE_BYTES,
                         backupCount=BACKUP_COUNT, encoding='utf-8', delay=True)

    def emit(self, record: logging.LogRecord) -> None:
        # 前端上报入口自身的诊断日志不投影，避免「上报错误」这件事本身变成错误记录。
        if record.name.startswith('app.api.system_log_analysis'):
            return
        frontend = getattr(record, 'diagnostic_frontend', None)
        if record.levelno < logging.ERROR and not getattr(record, 'diagnostic_startup', False):
            return
        if (self.source == 'frontend') != (frontend is not None):
            return
        try:
            # 不使用 getMessage、路径、异常内容或请求正文。
            event = {
                'time': event_time(record.created), 'source': self.source,
                'module': diagnostic_symbol(record.name), 'level': record.levelname,
            }
            if frontend is not None:
                event.update(frontend)
            elif record.exc_info and record.exc_info[0]:
                event['error_type'] = diagnostic_symbol(record.exc_info[0].__name__)
                frame = record.exc_info[2]
                while frame and frame.tb_next:
                    frame = frame.tb_next
                if frame:
                    event['function'] = diagnostic_symbol(frame.tb_frame.f_code.co_name)
                    event['origin'] = diagnostic_symbol(frame.tb_frame.f_globals.get('__name__', ''))
                    event['line'] = frame.tb_lineno
            else:
                event['function'] = diagnostic_symbol(record.funcName)
                event['line'] = record.lineno
            status = getattr(record, 'diagnostic_http_status', None)
            if type(status) is int and 500 <= status <= 599:
                event['http_status'] = status
            route = getattr(record, 'diagnostic_route', None)
            if route:
                event['module'] = diagnostic_symbol(route, event['module'])
            diagnostic_record = logging.makeLogRecord({'msg': json.dumps(event, ensure_ascii=True)})
            self._write_event(diagnostic_record)
        except Exception:
            # 诊断投影失败时保留现有日志。禁止 stderr 回显原始 LogRecord。
            self.handleError(logging.makeLogRecord({'msg': 'diagnostic log write failed'}))

    def _write_event(self, record: logging.LogRecord) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink():
            return
        # Compose 上 Celery 及多副本会并发写同一来源。锁内重新打开当前文件，
        # 避免各进程继续向已经轮转的 inode 写入。
        lock_path = self.baseFilename + '.lock'
        flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
        with os.fdopen(os.open(lock_path, flags, 0o600), 'r+b') as lock:
            if os.name == 'nt':
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                if self.shouldRollover(record):
                    self.doRollover()
                logging.FileHandler.emit(self, record)
            finally:
                if self.stream:
                    self.stream.close()
                    self.stream = None

    def _open(self):
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)

        def open_private(path, _flags):
            if Path(path).is_symlink():
                raise OSError('diagnostic log path is a symlink')
            fd = os.open(path, flags | getattr(os, 'O_NONBLOCK', 0), 0o600)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                raise OSError('diagnostic log is not a regular file')
            return fd

        return open(self.baseFilename, self.mode, encoding=self.encoding, opener=open_private)


def diagnostic_backend_handler() -> logging.Handler:
    role = os.getenv('SERVICE_ROLE') or 'backend'
    if role not in BACKEND_SOURCES:
        return logging.NullHandler()
    return DiagnosticLogHandler(diagnostic_root(), role)


def diagnostic_frontend_handler() -> logging.Handler:
    return DiagnosticLogHandler(diagnostic_root(), 'frontend')
