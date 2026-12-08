"""受限浏览器错误上报。

运行日志诊断本身不设专用入口：管理员在 AI 对话框里直接提问，Agent 用
`inspect_runtime_logs` 工具取证、按 `system-log-triage` 技能出报告。
这里只负责把浏览器侧的故障线索写进同一份运行日志，供后续排查引用。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.deps import get_current_identity
from app.models import User
from services.observability_runtime import client

router = APIRouter(tags=['系统日志分析'])
frontend_log = logging.getLogger('diagnostic.frontend')


class BrowserError(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['vue_error', 'script_error', 'unhandled_rejection', 'api_failure']
    error_type: Literal['Error', 'TypeError', 'ReferenceError', 'SyntaxError', 'RangeError', 'URIError', 'Unknown'] = 'Unknown'
    module: Literal['workbench', 'settings', 'login', 'other']
    # 接口失败才带；路径已在前端模板化，不含实体 ID。
    method: Literal['GET', 'POST', 'PUT', 'PATCH', 'DELETE'] | None = None
    route: str | None = Field(default=None, max_length=200)
    status_code: int | None = Field(default=None, ge=100, le=599)
    request_id: str | None = Field(default=None, max_length=128)
    # 只保留调用栈前几帧（文件与行列号），不含业务数据。
    stack: str | None = Field(default=None, max_length=2000)


def _rate_limit(key: str, seconds: int) -> bool:
    with client() as conn:
        return bool(conn.set(f'datagov:system-log-analysis:{key}', '1', nx=True, ex=seconds))


@router.post('/system/browser-diagnostics', status_code=204)
async def record_browser_error(event: BrowserError, user: User = Depends(get_current_identity)):
    try:
        allowed = await asyncio.to_thread(_rate_limit, f'browser:{user.id}', 5)
    except Exception:
        return
    if not allowed:
        return
    # 运行日志里只留一行可读文本，诊断投影仍读 diagnostic_frontend 附加字段。
    detail = f'module=frontend.{event.module} kind={event.kind} error_type={event.error_type}'
    if event.method and event.route:
        detail += f' method={event.method} route={event.route}'
    if event.status_code is not None:
        detail += f' status_code={event.status_code}'
    if event.request_id:
        detail += f' request_id={event.request_id}'
    if event.stack:
        # 首行是异常摘要，第二行起是帧；只留第一帧的函数与位置，够定位到组件。
        frames = [line.strip() for line in event.stack.splitlines() if line.strip()]
        detail += f' stack_frames={max(len(frames) - 1, 0)}'
        if len(frames) > 1:
            detail += f' stack_top={frames[1][:120]}'
    frontend_log.error(
        'browser_runtime_error %s',
        detail,
        extra={'diagnostic_frontend': {
            'module': f'frontend.{event.module}',
            'error_type': event.error_type,
            'function': event.kind,
        }},
    )
