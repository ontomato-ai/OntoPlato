"""源数据分析异步任务服务"""

import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from fastapi import BackgroundTasks

from app.models import SourceAnalysisTask, DataSource, User
from app.log_config import get_logger

logger = get_logger(__name__)


async def create_analysis_task(
    db: AsyncSession,
    project_id: int,
    datasource_id: int,
    sample_rows: int,
    user_id: int,
) -> SourceAnalysisTask:
    """创建源分析任务"""
    task_id = f"sa_{uuid.uuid4().hex[:12]}"
    
    task = SourceAnalysisTask(
        task_id=task_id,
        project_id=project_id,
        datasource_id=datasource_id,
        status="pending",
        progress=0,
        sample_rows=sample_rows,
        created_by=user_id,
    )
    
    db.add(task)
    await db.commit()
    await db.refresh(task)
    
    logger.info(f"Created source analysis task: {task_id} for datasource {datasource_id}")
    return task


async def get_task_status(
    db: AsyncSession,
    task_id: str,
) -> Optional[SourceAnalysisTask]:
    """查询任务状态"""
    result = await db.execute(
        select(SourceAnalysisTask).where(SourceAnalysisTask.task_id == task_id)
    )
    return result.scalar_one_or_none()


async def update_task_progress(
    db: AsyncSession,
    task_id: str,
    progress: int,
    current_step: str,
):
    """更新任务进度"""
    result = await db.execute(
        select(SourceAnalysisTask).where(SourceAnalysisTask.task_id == task_id)
    )
    task = result.scalar_one_or_none()
    
    if task:
        task.progress = progress
        task.current_step = current_step
        await db.commit()


async def mark_task_running(
    db: AsyncSession,
    task_id: str,
):
    """标记任务为运行中"""
    result = await db.execute(
        select(SourceAnalysisTask).where(SourceAnalysisTask.task_id == task_id)
    )
    task = result.scalar_one_or_none()
    
    if task:
        task.status = "running"
        task.started_at = datetime.now()
        await db.commit()


async def mark_task_completed(
    db: AsyncSession,
    task_id: str,
    bundle_id: str,
    result_summary: dict,
):
    """标记任务为完成"""
    result = await db.execute(
        select(SourceAnalysisTask).where(SourceAnalysisTask.task_id == task_id)
    )
    task = result.scalar_one_or_none()
    
    if task:
        task.status = "completed"
        task.progress = 100
        task.result_bundle_id = bundle_id
        task.result_summary = result_summary
        task.completed_at = datetime.now()
        await db.commit()


async def mark_task_failed(
    db: AsyncSession,
    task_id: str,
    error_message: str,
):
    """标记任务为失败"""
    result = await db.execute(
        select(SourceAnalysisTask).where(SourceAnalysisTask.task_id == task_id)
    )
    task = result.scalar_one_or_none()
    
    if task:
        task.status = "failed"
        task.error_message = error_message
        task.completed_at = datetime.now()
        await db.commit()
