"""Bounded, redacted failure reports for persisted sync results and the UI."""
from __future__ import annotations

import re
import traceback
from collections.abc import Mapping
from typing import Any

from app.config import settings
from app.targets.secrets import is_target_auth_secret_key

MAX_DIAGNOSTIC_CHARS = 24_000


def diagnostic_text(value: Any, *, secrets=(), limit: int = MAX_DIAGNOSTIC_CHARS) -> str:
    text = str(value or "")
    known = [settings.DATA_SYNC_INTERNAL_TOKEN, settings.SECRET_KEY, *secrets]
    for secret in sorted({str(item) for item in known if item}, key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)(\b[a-z][a-z0-9+.-]{0,30}://)[^\s/@]+(?::[^\s/@]*)?@", r"\1[REDACTED]@", text)
    text = re.sub(r"(?i)\b(Bearer|Basic)\s+[^\s,;\"']+", r"\1 [REDACTED]", text)
    # Quoted values may contain whitespace; unquoted DSN/query/header values end at a delimiter.
    text = re.sub(
        r"(?i)((?:\b[\w-]*(?:password|passwd|pwd|token|secret|api[_-]?key|authorization|cookie)[\w-]*)[\"']?\s*[:=]\s*)"
        r"(?:\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)",
        r"\1[REDACTED]", text,
    )
    # Driver/ORM exceptions can attach SQL parameters or whole source rows. Do not persist them.
    text = re.sub(r"(?is)\[(?:SQL|parameters)\s*:.*?\](?=\s*(?:\n|$))", "[数据载荷已省略]", text)
    text = re.sub(r"(?im)^\s*(?:\[?(?:SQL|parameters|driver_rows|row_data|request_body|response_body))\s*[:=].*$",
                  "[数据载荷已省略]", text)
    if len(text) > limit:
        marker = "\n…[错误信息过长，已截取首尾]…\n"
        if limit <= len(marker):
            return text[:max(0, limit)]
        budget = max(0, limit - len(marker))
        head = budget * 2 // 3
        text = text[:head] + marker + (text[-(budget - head):] if budget > head else "")
    return text


def _secret_values(value: Any):
    if isinstance(value, Mapping):
        for key, item in value.items():
            if is_target_auth_secret_key(key) and isinstance(item, (str, int)):
                yield str(item)
            else:
                yield from _secret_values(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _secret_values(item)


def format_sync_exception(exc: BaseException, *, context: Mapping | None = None, target=None) -> str:
    lines = [f"{type(exc).__name__}: {str(exc).strip() or '未提供错误文本'}"]
    for key, value in (context or {}).items():
        if value is not None and value != "":
            lines.append(f"{key}：{value}")
    seen = set()
    current = exc
    while current is not None and id(current) not in seen and len(seen) < 6:
        seen.add(id(current))
        if current is not exc:
            lines.append(f"\n原因 {type(current).__name__}: {str(current).strip() or '未提供错误文本'}")
        # Only frame locations: never include locals or source lines containing literal credentials.
        frames = traceback.extract_tb(current.__traceback__)[-16:]
        if frames:
            lines.append("调用栈（不含局部变量及源码）：")
            lines.extend(f'  {frame.filename}:{frame.lineno} in {frame.name}' for frame in frames)
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return diagnostic_text("\n".join(lines), secrets=list(_secret_values(target or {})))


class SourceReadFailure(RuntimeError):
    """One read failed after retries; retain the first error and the complete bounded attempt history."""


class SourceReadDiagnostics:
    def __init__(self, *, operation: str, endpoint: str, project_id: int, datasource_id: int,
                 table: str, secrets=(), **metadata):
        self.context = {"阶段": operation, "调用链路": "数据同步服务 → 主服务来源读取接口",
                        "请求地址": endpoint, "项目 ID": project_id, "数据源 ID": datasource_id,
                        "来源表": table, **metadata}
        self.secrets = secrets
        self.attempts: list[str] = []
        self.attempt_count = 0

    def record(self, exc: BaseException, *, attempt: int, elapsed: float, phase: str,
               received: int = 0, status: int | None = None) -> None:
        # Keep every attempt's category and timings; no request headers, source rows or SQL bodies.
        detail = diagnostic_text(f"{type(exc).__name__}: {str(exc).strip() or '未提供错误文本'}",
                                 secrets=self.secrets, limit=2_000)
        self.attempt_count += 1
        self.attempts.append(
            f"第 {attempt} 次：{phase}；耗时 {elapsed:.2f}s；HTTP {status or '未收到响应'}；"
            f"已收到关系事件 {received}；{detail}"
        )
        if len(self.attempts) > 12:
            del self.attempts[1]

    def failure(self, exc: BaseException, *, label: str, elapsed: float) -> SourceReadFailure:
        report = [f"{label}：{type(exc).__name__}: {str(exc).strip() or '未提供错误文本'}"]
        report.extend(f"{key}：{value}" for key, value in self.context.items())
        report.extend([f"总耗时：{elapsed:.2f}s；共尝试 {self.attempt_count} 次",
                       "重试记录（按时间顺序，过多时保留首次及最近 11 次）：",
                       *self.attempts, "说明：以上为来源读取诊断，不代表目标数据库写入失败。"])
        return SourceReadFailure(diagnostic_text("\n".join(report), secrets=self.secrets))
