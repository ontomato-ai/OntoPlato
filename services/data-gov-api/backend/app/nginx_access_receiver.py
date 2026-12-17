"""接收 Nginx 通过 syslog 转发过来的 API 访问日志。

前端容器的 nginx 不能直接往共享卷写文件：命名卷初始属主是 root，官方 entrypoint 会
`chown -R` 整个挂载点，连带改掉其他服务的文件属主；而且前端可能先于后端启动，目录
不存在会让 nginx 起不来。改成 nginx 用 syslog(UDP) 发、后端落盘，只覆盖 `/api/` 路径。

写出的文件与主后端同一套单行格式，排查工具按 `frontend-nginx` 这个来源读。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
from pathlib import Path

logger = logging.getLogger("nginx.access.receiver")

ROLE = "frontend-nginx"
DEFAULT_PORT = 5514
MAX_LINE = 4000

# nginx syslog 帧：<PRI>Mmm dd HH:MM:SS tag: body（配置 nohostname 时没有主机名）
_FRAME = re.compile(r"^<\d{1,3}>\s*\w{3}\s+\d{1,2}\s+[\d:]{8}\s+(?P<tag>[^:]+):\s*(?P<body>.*)$")
_DIGITS = re.compile(r"[^\d.-]")


def _log_directory() -> Path | None:
    root = os.getenv("FILE_STORAGE_PATH", "").strip()
    if not root:
        return None
    return Path(root) / ".runtime" / "logs" / ROLE


def _level_for(status: str) -> str:
    try:
        code = int(status)
    except (TypeError, ValueError):
        return "INFO"
    if code >= 500:
        return "ERROR"
    if code >= 400:
        return "WARNING"
    return "INFO"


def _number(value: str) -> str:
    """$upstream_status 可能是 `502, 502` 或空，只留第一段。"""

    text = str(value or "").strip()
    if not text or text == "-":
        return "-"
    return text.split(",")[0].strip()


def build_line(body: str) -> str | None:
    """把 log_format 里以 `|` 分隔的字段拼成统一单行。字段不足时丢弃。"""

    parts = body.split("|")
    if len(parts) < 8:
        return None
    ts, status, request_time, method, uri, request_id, upstream_status, upstream_time = parts[:8]
    ts = ts.strip()
    request_id = request_id.strip() or "-"
    upstream_status = _number(upstream_status)
    upstream_time = _number(upstream_time)
    detail = (
        f"method={method.strip() or '-'} path={uri.strip() or '-'} status={status.strip() or '-'}"
        f" request_time={_number(request_time)}"
    )
    if upstream_status != "-":
        detail += f" upstream_status={upstream_status} upstream_time={upstream_time}"
    return (
        f"{ts} level={_level_for(status)} service={ROLE} logger=nginx.access process=0"
        f" request_id={request_id} project_id=- conversation_id=- agent_run_id=-"
        f" source_message_id=- task_id=- worker_id=- {detail}"
    )


class NginxAccessProtocol(asyncio.DatagramProtocol):
    def __init__(self, directory: Path | None) -> None:
        from app.log_config import DailyVolumeLogHandler, RUNTIME_LOG_RETENTION_DAYS

        self.handler = None if directory is None else DailyVolumeLogHandler(
            directory, role=ROLE, max_bytes=0, backup_count=0,
            retention_days=int(os.getenv("RUNTIME_LOG_RETENTION_DAYS", RUNTIME_LOG_RETENTION_DAYS)),
        )

    def connection_made(self, transport) -> None:  # noqa: ANN001
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:  # noqa: ANN001
        try:
            frame = data.decode("utf-8", "replace").strip()[:MAX_LINE]
            match = _FRAME.match(frame)
            if not match:
                logger.debug("nginx_access_unparsed bytes=%s", len(frame))
                return
            line = build_line(match.group("body"))
            if line:
                self._append(line)
        except Exception:
            # 日志接收不能影响任何业务路径。
            logger.debug("nginx_access_dropped", exc_info=True)

    def _append(self, line: str) -> None:
        if self.handler is not None:
            record = logging.LogRecord("nginx.access", logging.INFO, __file__, 0, line, (), None)
            self.handler.handle(record)


async def start_receiver(port: int | None = None) -> asyncio.DatagramTransport | None:
    """绑定 UDP 端口。绑定失败（多进程或端口被占）只记一条 warning。"""

    listen_port = int(port or os.getenv("NGINX_ACCESS_SYSLOG_PORT", DEFAULT_PORT))
    loop = asyncio.get_running_loop()
    try:
        # 后端跑多 worker，每个进程都要能绑同一端口：syslog 会按流分散到各进程，
        # 每个进程都能独立落盘，丢一条也只是少一条访问记录。
        transport, _ = await loop.create_datagram_endpoint(
            lambda: NginxAccessProtocol(_log_directory()),
            local_addr=("0.0.0.0", listen_port),
            reuse_port=True,
        )
    except (OSError, TypeError) as exc:
        logger.warning("nginx_access_receiver_unavailable port=%s reason=%s", listen_port, exc)
        return None
    logger.info(
        "nginx_access_receiver_ready port=%s path=%s",
        listen_port,
        _log_directory() or "<stdout-only>",
    )
    return transport


def _smoke_test() -> None:  # pragma: no cover - 手工验证用
    sample = (
        "<190>Nov 25 16:30:00 datagov_api: "
        "2026-11-25T16:30:00+08:00|502|0.021|GET|/api/v1/projects|req_abc|502|0.020"
    )
    match = _FRAME.match(sample)
    sys.stdout.write(build_line(match.group("body")) + "\n")


__all__ = ["build_line", "start_receiver", "ROLE"]
