"""清理项目删除时无法由项目外键直接覆盖的依赖。"""

import asyncio
import logging
import shutil

from sqlalchemy import delete, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ConversationSession, Domain, UserRole
from app.models.ai_runtime import ConversationTimelineEvent, ExecutionContextSnapshot
from app.models.api_platform import APIClient
from app.models.memory import EvolutionLog, FailureExperienceModel, FeedbackModel, MemoryLink, MemoryModel, SuccessCaseModel
from app.models.ontology_import_run import OntologyImportRun
from app.models.roles import UserGroup
from services.ai_runtime.workspace_paths import require_project_id, storage_root

logger = logging.getLogger(__name__)


async def purge_project_dependents(db: AsyncSession, project_id: int) -> None:
    """在删除项目的同一事务中处理软引用与非级联外键。"""
    domains = select(Domain.id).where(Domain.project_id == project_id)
    for model in (UserRole, UserGroup):
        await db.execute(delete(model).where(or_(
            (model.scope_type == 'project') & (model.scope_id == project_id),
            (model.scope_type == 'domain') & model.scope_id.in_(domains),
        )).execution_options(synchronize_session=False))

    conversations = select(ConversationSession.conversation_id).where(ConversationSession.project_id == project_id)
    for model in (ConversationTimelineEvent, ExecutionContextSnapshot):
        await db.execute(delete(model).where(model.conversation_id.in_(conversations)))

    memories = select(MemoryModel.id).where(MemoryModel.project_id == project_id)
    await db.execute(delete(MemoryLink).where(or_(
        MemoryLink.from_memory_id.in_(memories), MemoryLink.to_memory_id.in_(memories),
    )))
    # 其他作用域的记忆可以保留，只断开指向已删除记忆的父链接。
    await db.execute(update(MemoryModel).where(
        MemoryModel.parent_id.in_(memories),
        MemoryModel.project_id.is_distinct_from(project_id),
    ).values(parent_id=None))
    for model in (MemoryModel, FeedbackModel, SuccessCaseModel, FailureExperienceModel, EvolutionLog, APIClient):
        await db.execute(delete(model).where(model.project_id == project_id))
    await db.execute(delete(OntologyImportRun).where(or_(
        OntologyImportRun.project_id == project_id,
        OntologyImportRun.target_project_id == project_id,
    )))

    await _purge_runtime_storage(db, project_id)


async def _purge_runtime_storage(db: AsyncSession, project_id: int) -> None:
    # LangGraph 在运行时创建自己的表，未初始化的数据库可能还没有这些表。
    # 会话线程使用会话 ID 或会话 ID 加冒号与轮次 ID。
    for table in ('checkpoint_writes', 'checkpoint_blobs', 'checkpoints'):
        if await db.scalar(text('SELECT to_regclass(:table)'), {'table': table}) is not None:
            await db.execute(text(f'''
                DELETE FROM {table} AS state USING conversation_sessions AS session
                WHERE session.project_id = :project_id
                  AND (state.thread_id = session.conversation_id
                       OR starts_with(state.thread_id, session.conversation_id || ':'))
            '''), {'project_id': project_id})
    if await db.scalar(text("SELECT to_regclass('store')")) is not None:
        await db.execute(text('''
            DELETE FROM store AS state
            WHERE state.prefix IN (:project_memory, :project_cases)
               OR EXISTS (
                   SELECT 1 FROM conversation_sessions AS session
                   WHERE session.project_id = :project_id
                     AND state.prefix = 'session.' || session.conversation_id || '.memory'
               )
        '''), {
            'project_id': project_id,
            'project_memory': f'project.{project_id}.memory',
            'project_cases': f'case.{project_id}.memory',
        })


async def remove_project_storage(project_id: int) -> None:
    """事务提交后移除平台自有目录，避免数据库删除失败时丢失原件。"""
    root = storage_root()
    path = root / str(require_project_id(project_id))
    try:
        if path.is_symlink() or path.resolve() != path:
            logger.error('project_storage_cleanup_unsafe_path project_id=%s', project_id)
            return
        await asyncio.to_thread(shutil.rmtree, path)
    except FileNotFoundError:
        if path.exists():
            logger.exception('project_storage_cleanup_incomplete project_id=%s', project_id)
    except OSError:
        logger.exception('project_storage_cleanup_failed project_id=%s', project_id)
