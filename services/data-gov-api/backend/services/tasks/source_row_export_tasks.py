"""使用现有 Celery 工作队列执行和查询工作区导出。"""
from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select

from services.source_row_export import SourceRowExportError, _fingerprint, _read_resume, _resume_cipher
from services.tasks.celery_app import celery_app, is_celery_runtime_available
from services.tasks.worker_loop import run_on_worker_loop

TASK_NAME = 'datagov.datasource.export_rows'


def _job_scope(project_id: int, conversation_id: str, user_id: int) -> str:
    return _fingerprint(['export-job', project_id, conversation_id, user_id])


async def submit_source_row_export(*, params: dict[str, Any], user_id: int) -> dict[str, Any]:
    scope = _job_scope(params['project_id'], params['conversation_id'], user_id)
    job_id = uuid4().hex

    def publish() -> None:
        if celery_app is None or not is_celery_runtime_available(celery_app.conf.task_default_queue):
            raise SourceRowExportError('导出工作队列暂不可用')
        celery_app.send_task(TASK_NAME, kwargs={'params': params, 'user_id': user_id}, task_id=job_id,
                             queue=celery_app.conf.task_default_queue, expires=3600,
                             retry_policy={'max_retries': 1})

    await asyncio.to_thread(publish)
    token = _resume_cipher().encrypt(json.dumps({'scope': scope, 'job_id': job_id}).encode()).decode()
    return {'status': 'queued', 'job_token': token, 'complete': False}


async def get_source_row_export(*, token: str, project_id: int, conversation_id: str, user_id: int) -> dict[str, Any]:
    job_id = _read_resume(token, _job_scope(project_id, conversation_id, user_id)).get('job_id')
    if not job_id or celery_app is None:
        raise SourceRowExportError('导出任务无效或任务队列暂不可用')

    def read() -> dict[str, Any]:
        result = celery_app.AsyncResult(job_id)
        state = str(result.state)
        if state == 'SUCCESS':
            return {**result.result, 'job_token': token}
        if state in {'FAILURE', 'REVOKED'}:
            return {'status': 'failed', 'job_token': token, 'complete': False, 'error': '后台导出中止或执行失败'}
        return {'status': 'running' if state == 'STARTED' else 'queued', 'job_token': token, 'complete': False}

    return await asyncio.to_thread(read)


async def _run_export(params: dict[str, Any], user_id: int) -> dict[str, Any]:
    from app.database import AsyncSessionLocal
    from app.models import ProjectMember, User
    from app.models.ai_runtime import ConversationSession
    from services.source_row_export import export_source_rows

    async with AsyncSessionLocal() as db:
        membership = select(ProjectMember.id).where(ProjectMember.project_id == params['project_id'],
                                                      ProjectMember.user_id == user_id).exists()
        owner = await db.scalar(
            select(ConversationSession.id).join(User, ConversationSession.owner_user_id == User.id)
            .where(ConversationSession.conversation_id == params['conversation_id'],
                   ConversationSession.project_id == params['project_id'], User.id == user_id,
                   User.status == 'active', or_(User.is_superuser.is_(True), membership))
        )
        if owner is None:
            return {'status': 'failed', 'complete': False, 'error': '当前用户已无此会话或项目的导出权限'}
        try:
            return await export_source_rows(db, **params)
        except SourceRowExportError as exc:
            return {'status': 'failed', 'complete': False, 'error': str(exc)}


if celery_app is not None:
    @celery_app.task(name=TASK_NAME, soft_time_limit=3610, time_limit=3630)
    def source_row_export_task(params: dict[str, Any], user_id: int) -> dict[str, Any]:
        return run_on_worker_loop(_run_export(params, user_id))
