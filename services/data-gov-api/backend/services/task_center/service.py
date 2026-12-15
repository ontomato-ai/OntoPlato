"""任务中心聚合服务。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.exceptions import ForbiddenException, NotFoundException
from app.log_config import get_logger
from app.models import (
    Project,
    ProjectMember,
    ReleaseBatch,
    ReleaseLog,
    ReleaseTask,
    Notification,
    SyncTask,
    User,
    RemoteOperation,
)
from app.schemas.task_center import (
    TaskCenterItemDTO,
    TaskCenterItemDetailDTO,
    TaskCenterJumpTarget,
    TaskCenterPanelDTO,
    TaskCenterProjectOverviewDTO,
    TaskCenterStatsDTO,
)


ACTIVE_STATUSES = {"queued", "running"}
logger = get_logger(__name__)


def _safe_stage_label(value: Optional[str], fallback: str = "进行中") -> str:
    return value or fallback


def _safe_progress(value: Any) -> int:
    if value is None:
        return 0
    try:
        return max(0, min(int(float(value)), 100))
    except (TypeError, ValueError):
        return 0


def _safe_user_name(user: Optional[User], fallback: Optional[str] = None) -> Optional[str]:
    if user is None:
        return fallback
    return getattr(user, "full_name", None) or getattr(user, "username", None) or fallback


def _detail_base_dump(item: TaskCenterItemDTO) -> Dict[str, Any]:
    return item.model_dump(exclude={"available_actions"})


def _build_release_context_summary(
    scope_config: Optional[Dict[str, Any]],
    trigger_context: Optional[Dict[str, Any]] = None,
    *,
    batch_code: Optional[str] = None,
    source_type: Optional[str] = None,
    scope_type: Optional[str] = None,
    target_count: Optional[int] = None,
    current_stage_label: Optional[str] = None,
    target_name: Optional[str] = None,
    task_type: Optional[str] = None,
) -> Optional[str]:
    scope = dict(scope_config or {})
    trigger = dict(trigger_context or {})
    parts: List[str] = []
    if batch_code:
        parts.append(f"批次 {batch_code}")
    if source_type:
        parts.append(f"来源 {source_type}")
    if scope_type:
        parts.append(f"范围 {scope_type}")
    table_label = scope.get("table_ref") or scope.get("table_name")
    source_name = scope.get("source_name")
    change_type = trigger.get("change_type")
    if target_count:
        parts.append(f"{target_count} 个目标")
    if table_label:
        parts.append(f"目标表 {table_label}")
    if source_name:
        parts.append(f"来源 {source_name}")
    if change_type:
        parts.append(f"变更 {change_type}")
    if current_stage_label:
        parts.append(f"阶段 {current_stage_label}")
    if target_name:
        parts.append(f"目标 {target_name}")
    if task_type:
        parts.append(f"任务 {task_type}")
    return " | ".join(parts) if parts else None


def _execution_engine_label(engine: Optional[str]) -> str:
    value = (engine or "").strip().lower()
    if value in {"backend_lightweight", "platform_native", "worker"}:
        return "平台执行"
    if value == "harness_agent":
        return "AI Harness"
    return value or "平台执行"


def _release_execution_role_label(scope_config: Optional[Dict[str, Any]], source_type: Optional[str], scope_type: Optional[str]) -> str:
    scope = dict(scope_config or {})
    role = str(scope.get("execution_role") or "").strip()
    if role == "m3_materialized_publish":
        return "M3 数据发布"
    if source_type == "ontology_sync" or scope_type == "schema_only":
        return "本体结构发布"
    if source_type == "jsonrule_sync" or scope_type == "jsonrule_only":
        return "JSONRule 发布"
    if source_type == "data_sync":
        return "M3 数据发布"
    return "目标系统发布"


def _remote_operation_type_label(operation_type: Optional[str]) -> str:
    value = (operation_type or "").strip()
    mapping = {
        "m3_structure_publish": "本体结构发布",
        "jsonrule_publish": "JSONRule 发布",
        "smartqa_rule_clear": "JSONRule 操作",
        "m3_namespace_delete": "M3 远端操作",
        "m3_class_delete": "M3 远端操作",
        "m3_relation_delete": "M3 远端操作",
        "m3_object_data_delete": "M3 远端操作",
        "m3_relation_data_delete": "M3 远端操作",
    }
    return mapping.get(value, "远端操作")


def _format_related_notification(notification: Notification) -> Dict[str, Any]:
    """格式化任务中心关联通知。"""
    return {
        "id": notification.id,
        "type": notification.type,
        "title": notification.title,
        "message": notification.message,
        "is_read": notification.is_read,
        "created_at": notification.created_at.isoformat() if notification.created_at else None,
        "jump_target": (notification.context_data or {}).get("jump_target"),
    }


def _normalize_status(
    raw_status: Optional[str],
    *,
    attention_required: bool = False,
) -> str:
    status = (raw_status or "").strip().lower()
    if status in {"failed", "error"}:
        return "failed"
    if attention_required or status in {"review_required", "pending_review", "attention_required"}:
        return "running"
    if status in {"pending", "queued", "created", "draft"}:
        return "queued"
    if status in {"running", "in_progress", "processing", "executing"}:
        return "running"
    if status in {"completed", "complete", "success", "succeeded", "done", "merged"}:
        return "succeeded"
    if status in {"cancelled", "canceled", "stopped", "terminated"}:
        return "cancelled"
    return status or "queued"


def _build_summary(items: Sequence[TaskCenterItemDTO]) -> Dict[str, int]:
    summary = {
        "total_count": len(items),
        "in_progress_count": 0,
        "failed_count": 0,
        "attention_required_count": 0,
        "succeeded_count": 0,
    }
    for item in items:
        if item.status in ACTIVE_STATUSES:
            summary["in_progress_count"] += 1
        if item.status == "failed":
            summary["failed_count"] += 1
        if item.status == "succeeded":
            summary["succeeded_count"] += 1
    return summary


def _filter_focus_items(items: Iterable[TaskCenterItemDTO]) -> List[TaskCenterItemDTO]:
    """返回顶栏与项目概览共同展示的待关注任务。"""
    return [
        item
        for item in items
        if item.status in ACTIVE_STATUSES or item.status == "failed" or item.attention_required
    ]


def _sort_items(items: Iterable[TaskCenterItemDTO]) -> List[TaskCenterItemDTO]:
    return sorted(
        items,
        key=lambda item: (
            0 if item.status == "failed" else 1,
            -(item.updated_at.timestamp() if item.updated_at else 0),
        ),
    )


@dataclass
class TaskCenterQuery:
    """任务中心查询条件。"""

    project_ids: List[int]
    project_id: Optional[int] = None
    source_module: Optional[str] = None
    status: Optional[str] = None
    mine_only: bool = False
    limit: int = 20


class BaseTaskCenterMapper(ABC):
    """任务中心来源适配器。"""

    task_ref_prefix: str
    source_module: str
    source_type: str

    def supports(self, task_ref: str) -> bool:
        return task_ref.startswith(f"{self.task_ref_prefix}:")

    @abstractmethod
    async def list_items(
        self,
        db: AsyncSession,
        query: TaskCenterQuery,
        current_user: User,
    ) -> List[TaskCenterItemDTO]:
        """返回统一任务摘要。"""

    @abstractmethod
    async def get_detail(
        self,
        db: AsyncSession,
        task_ref: str,
        project_ids: List[int],
        current_user: User,
    ) -> Optional[TaskCenterItemDetailDTO]:
        """返回统一任务详情。"""


class ReleaseBatchTaskCenterMapper(BaseTaskCenterMapper):
    task_ref_prefix = "release-batch"
    source_module = "data-application"
    source_type = "release_batch"

    async def list_items(self, db: AsyncSession, query: TaskCenterQuery, current_user: User) -> List[TaskCenterItemDTO]:
        stmt = (
            select(ReleaseBatch)
            .options(
                selectinload(ReleaseBatch.project),
                selectinload(ReleaseBatch.creator),
            )
            .where(
                ReleaseBatch.project_id.in_(query.project_ids),
                ReleaseBatch.deleted_at.is_(None),
            )
            .order_by(ReleaseBatch.updated_at.desc())
            .limit(max(query.limit, 50))
        )
        result = await db.execute(stmt)
        batches = result.scalars().all()
        return [item for item in (self._to_item(batch) for batch in batches) if _match_item(item, query, current_user.id)]

    async def get_detail(
        self,
        db: AsyncSession,
        task_ref: str,
        project_ids: List[int],
        current_user: User,
    ) -> Optional[TaskCenterItemDetailDTO]:
        try:
            batch_id = int(task_ref.split(":", 1)[1])
        except (IndexError, ValueError):
            return None
        stmt = (
            select(ReleaseBatch)
            .options(
                selectinload(ReleaseBatch.project),
                selectinload(ReleaseBatch.creator),
            )
            .where(
                ReleaseBatch.id == batch_id,
                ReleaseBatch.project_id.in_(project_ids),
                ReleaseBatch.deleted_at.is_(None),
            )
        )
        result = await db.execute(stmt)
        batch = result.scalar_one_or_none()
        if batch is None:
            return None
        item = self._to_item(batch)
        logs_stmt = (
            select(ReleaseLog)
            .where(ReleaseLog.batch_id == batch.id)
            .order_by(ReleaseLog.created_at.desc())
            .limit(10)
        )
        notifications_stmt = (
            select(Notification)
            .where(
                Notification.user_id == current_user.id,
                Notification.related_type == "release_batch",
                Notification.related_id == batch.id,
            )
            .order_by(Notification.created_at.desc())
            .limit(5)
        )
        logs_result = await db.execute(logs_stmt)
        notifications_result = await db.execute(notifications_stmt)
        logs = logs_result.scalars().all()
        notifications = notifications_result.scalars().all()
        return TaskCenterItemDetailDTO(
            **_detail_base_dump(item),
            runtime_summary={
                **dict(batch.statistics or {}),
                "batch_code": batch.batch_code,
                "source_type": batch.source_type,
                "scope_type": batch.scope_type,
                "target_count": len(batch.target_summary or []),
                "progress_percent": batch.progress_percent,
            },
            recent_events=[
                {
                    "stage_key": log.stage_key,
                    "summary": log.message,
                    "level": log.level,
                    "created_at": log.created_at.isoformat() if log.created_at else None,
                }
                for log in logs
            ],
            latest_error=batch.error_message,
            related_notifications=[_format_related_notification(item) for item in notifications],
            available_actions=_build_release_batch_actions(item.status),
        )

    def _to_item(self, batch: ReleaseBatch) -> TaskCenterItemDTO:
        project = batch.project
        attention_required = batch.status in {"failed", "partially_completed"}
        scope_config = dict(batch.scope_config or {})
        execution_engine = scope_config.get("execution_engine") or "backend_lightweight"
        return TaskCenterItemDTO(
            task_ref=f"{self.task_ref_prefix}:{batch.id}",
            task_name=batch.name or f"发布批次 {batch.batch_code}",
            source_module=self.source_module,
            source_type=self.source_type,
            source_id=str(batch.id),
            execution_ref=f"release_batch:{batch.id}",
            execution_engine=execution_engine,
            execution_engine_label=_execution_engine_label(execution_engine),
            execution_object_label=_release_execution_role_label(batch.scope_config, batch.source_type, batch.scope_type),
            task_type_label="发布任务",
            project_id=batch.project_id,
            project_name=project.name if project else f"项目 {batch.project_id}",
            status=_normalize_status(batch.status, attention_required=attention_required),
            stage_key=batch.current_stage_key,
            stage_label=_safe_stage_label(batch.current_stage_label, "发布处理中"),
            progress_percent=_safe_progress(batch.progress_percent),
            starter_id=batch.created_by,
            starter_name=_safe_user_name(batch.creator),
            attention_required=attention_required,
            context_summary=_build_release_context_summary(
                batch.scope_config,
                batch.trigger_context,
                batch_code=batch.batch_code,
                source_type=batch.source_type,
                scope_type=batch.scope_type,
                target_count=len(batch.target_summary or []),
                current_stage_label=batch.current_stage_label,
            ),
            error_summary=batch.error_message,
            jump_target=TaskCenterJumpTarget(
                route_name="application-release-detail",
                route_params={"batchId": batch.id},
                route_query={"projectId": batch.project_id},
                display_text="进入发布详情",
            ),
            available_actions=_build_release_batch_actions(
                _normalize_status(batch.status, attention_required=attention_required)
            ) + (["delete"] if batch.status not in {"running", "queued"} else []),
            started_at=batch.started_at,
            updated_at=batch.updated_at or batch.created_at,
        )


class ReleaseTaskCenterMapper(BaseTaskCenterMapper):
    task_ref_prefix = "release-task"
    source_module = "data-application"
    source_type = "release_task"

    @staticmethod
    def _build_release_result_summary(task: ReleaseTask) -> tuple[Optional[str], Optional[str], Optional[str], int]:
        """构建发布任务轻量结果摘要。"""
        result = getattr(task, "result", None)
        if result is None:
            return None, None, None, 0
        task_type = str(task.task_type or "").strip()
        type_map = {
            "m3_namespace": "命名空间",
            "m3_schema": "结构",
            "m3_object_data": "对象",
            "m3_relation_data": "关系",
            "verification": "校验",
            "smartqa_jsonrule": "JSONRule",
        }
        result_type = {
            "m3_namespace": "namespace",
            "m3_schema": "schema",
            "m3_object_data": "object_data",
            "m3_relation_data": "relation_data",
            "verification": "verification",
            "smartqa_jsonrule": "jsonrule",
        }.get(task_type) or (task_type or None)
        result_status = "succeeded" if result.success else "failed"
        error_count = int((result.error_summary or {}).get("error_count", 0) or 0)
        summary = f"{type_map.get(task_type, '结果')} / {'已完成' if result.success else '失败'}"
        if error_count > 0:
            summary = f"{summary} / 错误 {error_count}"
        return summary, result_status, result_type, error_count

    async def list_items(self, db: AsyncSession, query: TaskCenterQuery, current_user: User) -> List[TaskCenterItemDTO]:
        stmt = (
            select(ReleaseTask)
            .join(ReleaseBatch, ReleaseTask.batch_id == ReleaseBatch.id)
            .options(
                selectinload(ReleaseTask.batch).selectinload(ReleaseBatch.project),
                selectinload(ReleaseTask.batch).selectinload(ReleaseBatch.creator),
                selectinload(ReleaseTask.result),
            )
            .where(
                ReleaseBatch.project_id.in_(query.project_ids),
                ReleaseBatch.deleted_at.is_(None),
            )
            .order_by(ReleaseTask.updated_at.desc())
            .limit(max(query.limit, 50))
        )
        result = await db.execute(stmt)
        tasks = result.scalars().all()
        return [item for item in (self._to_item(task) for task in tasks) if _match_item(item, query, current_user.id)]

    async def get_detail(
        self,
        db: AsyncSession,
        task_ref: str,
        project_ids: List[int],
        current_user: User,
    ) -> Optional[TaskCenterItemDetailDTO]:
        try:
            task_id = int(task_ref.split(":", 1)[1])
        except (IndexError, ValueError):
            return None
        stmt = (
            select(ReleaseTask)
            .join(ReleaseBatch, ReleaseTask.batch_id == ReleaseBatch.id)
            .options(
                selectinload(ReleaseTask.batch).selectinload(ReleaseBatch.project),
                selectinload(ReleaseTask.batch).selectinload(ReleaseBatch.creator),
                selectinload(ReleaseTask.result),
            )
            .where(
                ReleaseTask.id == task_id,
                ReleaseBatch.project_id.in_(project_ids),
                ReleaseBatch.deleted_at.is_(None),
            )
        )
        result = await db.execute(stmt)
        task = result.scalar_one_or_none()
        if task is None:
            return None
        item = self._to_item(task)
        batch = task.batch
        logs_stmt = (
            select(ReleaseLog)
            .where(ReleaseLog.task_id == task.id)
            .order_by(ReleaseLog.created_at.desc())
            .limit(10)
        )
        notifications_stmt = (
            select(Notification)
            .where(
                Notification.user_id == current_user.id,
                Notification.related_type == "release_batch",
                Notification.related_id == (batch.id if batch else -1),
            )
            .order_by(Notification.created_at.desc())
            .limit(5)
        )
        logs_result = await db.execute(logs_stmt)
        notifications_result = await db.execute(notifications_stmt)
        logs = logs_result.scalars().all()
        notifications = notifications_result.scalars().all()
        return TaskCenterItemDetailDTO(
            **_detail_base_dump(item),
            runtime_summary={
                **dict(task.runtime_summary or {}),
                "batch_code": batch.batch_code if batch else None,
                "task_type": task.task_type,
                "target_name": (task.runtime_summary or {}).get("target_name"),
                "table_ref": (batch.scope_config or {}).get("table_ref") if batch else None,
                "source_name": (batch.scope_config or {}).get("source_name") if batch else None,
                "change_type": (batch.trigger_context or {}).get("change_type") if batch else None,
            },
            recent_events=[
                {
                    "stage_key": log.stage_key,
                    "summary": log.message,
                    "level": log.level,
                    "created_at": log.created_at.isoformat() if log.created_at else None,
                }
                for log in logs
            ] or list((task.runtime_summary or {}).get("events") or [])[-10:],
            latest_error=task.error_message,
            related_notifications=[_format_related_notification(item) for item in notifications],
            available_actions=["open_target"] + (["retry"] if item.status == "failed" else []),
        )

    def _to_item(self, task: ReleaseTask) -> TaskCenterItemDTO:
        batch = task.batch
        project = batch.project if batch else None
        result_summary, result_status, result_type, result_error_count = self._build_release_result_summary(task)
        execution_engine = (batch.scope_config or {}).get("execution_engine") if batch else None
        execution_engine = execution_engine or "backend_lightweight"
        return TaskCenterItemDTO(
            task_ref=f"{self.task_ref_prefix}:{task.id}",
            task_name=(task.runtime_summary or {}).get("target_name") or f"发布任务 {task.task_code}",
            source_module=self.source_module,
            source_type=self.source_type,
            source_id=str(task.id),
            execution_ref=f"release_task:{task.id}",
            execution_engine=execution_engine,
            execution_engine_label=_execution_engine_label(execution_engine),
            execution_object_label=_release_execution_role_label(batch.scope_config if batch else None, batch.source_type if batch else None, batch.scope_type if batch else None),
            task_type_label="发布子任务",
            project_id=batch.project_id if batch else 0,
            project_name=project.name if project else f"项目 {batch.project_id if batch else ''}".strip(),
            status=_normalize_status(task.status),
            stage_key=f"step_{task.step_index}",
            stage_label=batch.current_stage_label if batch and batch.current_stage_label else "发布执行中",
            progress_percent=_safe_progress(task.progress_percent),
            starter_id=batch.created_by if batch else None,
            starter_name=_safe_user_name(batch.creator if batch else None),
            attention_required=False,
            context_summary=_build_release_context_summary(
                batch.scope_config if batch else None,
                batch.trigger_context if batch else None,
                batch_code=batch.batch_code if batch else None,
                source_type=batch.source_type if batch else None,
                scope_type=batch.scope_type if batch else None,
                target_count=len(batch.target_summary or []) if batch else None,
                current_stage_label=batch.current_stage_label if batch else None,
                target_name=(task.runtime_summary or {}).get("target_name"),
                task_type=task.task_type,
            ),
            error_summary=task.error_message or (batch.error_message if batch else None),
            result_summary=result_summary,
            result_status=result_status,
            result_type=result_type,
            result_error_count=result_error_count,
            jump_target=TaskCenterJumpTarget(
                route_name="application-release-detail",
                route_params={"batchId": batch.id if batch else None},
                route_query={
                    "projectId": batch.project_id if batch else None,
                    "taskId": task.id,
                },
                display_text="进入发布详情",
            ),
            available_actions=["open_target"]
            + (["retry"] if _normalize_status(task.status) == "failed" else [])
            + (["delete"] if task.status not in {"running", "queued"} else []),
            started_at=task.started_at or (batch.started_at if batch else None),
            updated_at=task.updated_at or task.created_at,
        )


class SyncTaskCenterMapper(BaseTaskCenterMapper):
    task_ref_prefix = "sync-task"
    source_module = "data-application"
    source_type = "sync_task"

    async def list_items(self, db: AsyncSession, query: TaskCenterQuery, current_user: User) -> List[TaskCenterItemDTO]:
        stmt = (
            select(SyncTask)
            .where(SyncTask.project_id.in_(query.project_ids))
            .order_by(SyncTask.created_at.desc())
            .limit(max(query.limit, 50))
        )
        result = await db.execute(stmt)
        tasks = result.scalars().all()
        return [item for item in (self._to_item(task) for task in tasks) if _match_item(item, query, current_user.id)]

    async def get_detail(
        self,
        db: AsyncSession,
        task_ref: str,
        project_ids: List[int],
        current_user: User,
    ) -> Optional[TaskCenterItemDetailDTO]:
        try:
            task_id = int(task_ref.split(":", 1)[1])
        except (IndexError, ValueError):
            return None
        stmt = select(SyncTask).where(SyncTask.id == task_id, SyncTask.project_id.in_(project_ids))
        result = await db.execute(stmt)
        task = result.scalar_one_or_none()
        if task is None:
            return None
        item = self._to_item(task)
        return TaskCenterItemDetailDTO(
            **_detail_base_dump(item),
            runtime_summary=dict(task.execution_metadata or {}),
            recent_events=list((task.execution_metadata or {}).get("events") or [])[-10:],
            latest_error=task.error_message,
            available_actions=["open_target"]
            + (["retry"] if item.status == "failed" else [])
            + (["delete"] if item.status not in {"running", "queued"} else []),
        )

    def _to_item(self, task: SyncTask) -> TaskCenterItemDTO:
        return TaskCenterItemDTO(
            task_ref=f"{self.task_ref_prefix}:{task.id}",
            task_name=task.name or f"同步任务 #{task.id}",
            source_module=self.source_module,
            source_type=self.source_type,
            source_id=str(task.id),
            execution_ref=f"sync_task:{task.id}",
            execution_engine=task.execution_engine,
            execution_engine_label=_execution_engine_label(task.execution_engine),
            execution_object_label="数据源同步",
            task_type_label="数据同步任务",
            project_id=task.project_id,
            project_name=f"项目 {task.project_id}",
            status=_normalize_status(task.status),
            stage_key=f"step_{task.current_step}",
            stage_label=f"同步步骤 {task.current_step}",
            progress_percent=_safe_progress(task.progress),
            starter_id=None,
            starter_name=None,
            attention_required=False,
            error_summary=task.error_message,
            jump_target=TaskCenterJumpTarget(
                route_name="data-application",
                route_query={"project_id": task.project_id, "taskId": task.id},
                display_text="进入数据应用",
            ),
            available_actions=["open_target"] + (["retry"] if _normalize_status(task.status) == "failed" else []),
            started_at=task.started_at,
            updated_at=task.completed_at or task.started_at or task.created_at,
        )


class RemoteOperationTaskCenterMapper(BaseTaskCenterMapper):
    task_ref_prefix = "remote-operation"
    source_module = "data-application"
    source_type = "remote_operation"

    async def list_items(self, db: AsyncSession, query: TaskCenterQuery, current_user: User) -> List[TaskCenterItemDTO]:
        stmt = (
            select(RemoteOperation)
            .options(
                selectinload(RemoteOperation.project),
                selectinload(RemoteOperation.creator),
            )
            .where(RemoteOperation.project_id.in_(query.project_ids))
            .order_by(RemoteOperation.created_at.desc())
            .limit(max(query.limit, 50))
        )
        result = await db.execute(stmt)
        operations = result.scalars().all()
        return [item for item in (self._to_item(operation) for operation in operations) if _match_item(item, query, current_user.id)]

    async def get_detail(
        self,
        db: AsyncSession,
        task_ref: str,
        project_ids: List[int],
        current_user: User,
    ) -> Optional[TaskCenterItemDetailDTO]:
        try:
            operation_id = int(task_ref.split(":", 1)[1])
        except (IndexError, ValueError):
            return None
        stmt = (
            select(RemoteOperation)
            .options(
                selectinload(RemoteOperation.project),
                selectinload(RemoteOperation.creator),
            )
            .where(
                RemoteOperation.id == operation_id,
                RemoteOperation.project_id.in_(project_ids),
            )
        )
        result = await db.execute(stmt)
        operation = result.scalar_one_or_none()
        if operation is None:
            return None
        item = self._to_item(operation)
        return TaskCenterItemDetailDTO(
            **_detail_base_dump(item),
            runtime_summary={
                "operation_code": operation.operation_code,
                "operation_type": operation.operation_type,
                "target_kind": operation.target_kind,
                "target_name": operation.target_name,
                "namespace": operation.namespace_name,
                "risk_level": operation.risk_level,
                "summary": dict(operation.summary or {}),
                "result": dict(operation.result_payload or {}),
            },
            recent_events=[
                {
                    "stage_key": operation.operation_type,
                    "summary": operation.operation_name,
                    "level": "ERROR" if operation.status == "failed" else "INFO",
                    "created_at": operation.updated_at.isoformat() if operation.updated_at else None,
                }
            ],
            latest_error=operation.error_message,
            available_actions=["open_target"] + (["delete"] if operation.status not in {"running", "queued"} else []),
        )

    def _to_item(self, operation: RemoteOperation) -> TaskCenterItemDTO:
        project = operation.project
        operation_label = _remote_operation_type_label(operation.operation_type)
        return TaskCenterItemDTO(
            task_ref=f"{self.task_ref_prefix}:{operation.id}",
            task_name=operation.operation_name or operation_label,
            source_module=self.source_module,
            source_type=self.source_type,
            source_id=str(operation.id),
            execution_ref=f"remote_operation:{operation.id}",
            execution_engine="backend_lightweight",
            execution_engine_label="平台执行",
            execution_object_label=operation_label,
            task_type_label="远端操作记录",
            project_id=operation.project_id,
            project_name=project.name if project else f"项目 {operation.project_id}",
            status=_normalize_status(operation.status),
            stage_key=operation.operation_type,
            stage_label=operation_label,
            progress_percent=100 if operation.status in {"completed", "failed", "cancelled"} else 0,
            starter_id=operation.created_by,
            starter_name=_safe_user_name(operation.creator),
            attention_required=operation.status == "failed",
            context_summary=_build_release_context_summary(
                None,
                None,
                target_name=operation.target_name,
                current_stage_label=operation_label,
            ),
            error_summary=operation.error_message,
            jump_target=TaskCenterJumpTarget(
                route_name="application-overview",
                route_query={
                    "project_id": operation.project_id,
                    "remoteOperationId": operation.id,
                },
                display_text="进入数据应用",
            ),
            available_actions=["open_target"] + (["delete"] if operation.status not in {"running", "queued"} else []),
            started_at=operation.started_at or operation.created_at,
            updated_at=operation.updated_at or operation.completed_at or operation.created_at,
        )


def _build_release_batch_actions(status: str) -> List[str]:
    actions = ["open_target"]
    if status == "failed":
        actions.append("retry")
    if status == "running":
        actions.append("cancel")
    return actions


def _match_item(item: TaskCenterItemDTO, query: TaskCenterQuery, current_user_id: int) -> bool:
    if query.project_id is not None and item.project_id != query.project_id:
        return False
    if query.source_module and item.source_module != query.source_module:
        return False
    if query.status and item.status != query.status:
        return False
    if query.mine_only and item.starter_id != current_user_id:
        return False
    return True


class TaskCenterMapperRegistry:
    """任务中心映射器注册表。"""

    def __init__(self, mappers: Sequence[BaseTaskCenterMapper]):
        self._mappers = list(mappers)

    @property
    def mappers(self) -> List[BaseTaskCenterMapper]:
        return self._mappers

    def resolve_by_task_ref(self, task_ref: str) -> Optional[BaseTaskCenterMapper]:
        return next((mapper for mapper in self._mappers if mapper.supports(task_ref)), None)


class TaskCenterService:
    """任务中心服务。"""

    def __init__(self, registry: TaskCenterMapperRegistry):
        self.registry = registry

    async def get_panel(
        self,
        db: AsyncSession,
        current_user: User,
        project_id: Optional[int] = None,
        limit: int = 8,
    ) -> TaskCenterPanelDTO:
        query = await self._build_query(db, current_user, project_id=project_id, limit=max(limit, 20))
        items = await self._collect_items(db, query, current_user)
        sorted_items = _sort_items(_filter_focus_items(items))[:limit]
        summary = _build_summary(items)
        return TaskCenterPanelDTO(items=sorted_items, **summary)

    async def get_project_overview(
        self,
        db: AsyncSession,
        current_user: User,
        project_id: int,
        limit: int = 10,
    ) -> TaskCenterProjectOverviewDTO:
        project = await self._verify_project_access(db, current_user, project_id)
        query = await self._build_query(db, current_user, project_id=project_id, limit=max(limit, 30))
        items = await self._collect_items(db, query, current_user)
        sorted_items = _sort_items(_filter_focus_items(items))[:limit]
        summary = _build_summary(items)
        return TaskCenterProjectOverviewDTO(
            project_id=project.id,
            project_name=project.name,
            items=sorted_items,
            summary=summary,
        )

    async def list_items(
        self,
        db: AsyncSession,
        current_user: User,
        *,
        project_id: Optional[int] = None,
        source_module: Optional[str] = None,
        status: Optional[str] = None,
        mine_only: bool = False,
        limit: int = 20,
    ) -> List[TaskCenterItemDTO]:
        result = await self.list_items_page(
            db,
            current_user,
            project_id=project_id,
            source_module=source_module,
            status=status,
            mine_only=mine_only,
            page=1,
            limit=max(limit, 20),
        )
        return result["items"]

    async def list_items_page(
        self,
        db: AsyncSession,
        current_user: User,
        *,
        project_id: Optional[int] = None,
        source_module: Optional[str] = None,
        status: Optional[str] = None,
        mine_only: bool = False,
        page: int = 1,
        limit: int = 20,
    ) -> Dict[str, Any]:
        query = await self._build_query(
            db,
            current_user,
            project_id=project_id,
            source_module=source_module,
            status=status,
            mine_only=mine_only,
            limit=max(limit, 20),
        )
        items = _sort_items(await self._collect_items(db, query, current_user))
        safe_limit = max(1, min(limit, 100))
        safe_page = max(1, page)
        offset = (safe_page - 1) * safe_limit
        return {
            "items": items[offset:offset + safe_limit],
            "total": len(items),
            "page": safe_page,
            "page_size": safe_limit,
        }

    async def get_item_detail(
        self,
        db: AsyncSession,
        current_user: User,
        task_ref: str,
        project_id: Optional[int] = None,
    ) -> TaskCenterItemDetailDTO:
        query = await self._build_query(db, current_user, project_id=project_id, limit=20)
        mapper = self.registry.resolve_by_task_ref(task_ref)
        if mapper is None:
            raise NotFoundException("TaskCenterItem", task_ref)
        detail = await mapper.get_detail(db, task_ref, query.project_ids, current_user)
        if detail is None:
            raise NotFoundException("TaskCenterItem", task_ref)
        return detail

    async def get_stats(
        self,
        db: AsyncSession,
        current_user: User,
        project_id: Optional[int] = None,
    ) -> TaskCenterStatsDTO:
        query = await self._build_query(db, current_user, project_id=project_id, limit=50)
        items = await self._collect_items(db, query, current_user)
        summary = _build_summary(items)
        return TaskCenterStatsDTO(**summary)

    async def retry_item(
        self,
        db: AsyncSession,
        current_user: User,
        task_ref: str,
        project_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """任务中心聚合重试入口。"""
        detail = await self.get_item_detail(db, current_user, task_ref=task_ref, project_id=project_id)
        if "retry" not in detail.available_actions:
            return {"available": False, "action": "retry", "reason": "来源模块暂不支持重试"}
        mapper = self.registry.resolve_by_task_ref(task_ref)
        source_id = detail.source_id
        if mapper is None or not source_id:
            return {"available": False, "action": "retry", "reason": "无法识别来源任务"}

        if mapper.task_ref_prefix == "release-batch":
            return {
                "available": False,
                "action": "retry",
                "executed": False,
                "reason": "数据同步批次已迁移到数据同步模块，请在同步记录详情中重试",
            }

        return {"available": False, "action": "retry", "reason": "该来源任务暂未接入聚合重试执行器"}

    async def cancel_item(
        self,
        db: AsyncSession,
        current_user: User,
        task_ref: str,
        project_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """任务中心聚合取消入口。"""
        detail = await self.get_item_detail(db, current_user, task_ref=task_ref, project_id=project_id)
        if "cancel" not in detail.available_actions:
            return {"available": False, "action": "cancel", "reason": "来源模块暂不支持取消"}
        mapper = self.registry.resolve_by_task_ref(task_ref)
        source_id = detail.source_id
        if mapper is None or not source_id:
            return {"available": False, "action": "cancel", "reason": "无法识别来源任务"}

        if mapper.task_ref_prefix == "release-batch":
            return {
                "available": False,
                "action": "cancel",
                "executed": False,
                "reason": "数据同步批次已迁移到数据同步模块，请在同步记录详情中取消",
            }

        return {"available": False, "action": "cancel", "reason": "该来源任务暂未接入聚合取消执行器"}

    async def delete_item(
        self,
        db: AsyncSession,
        current_user: User,
        task_ref: str,
        project_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """任务中心聚合删除入口。"""
        detail = await self.get_item_detail(db, current_user, task_ref=task_ref, project_id=project_id)
        if detail.status in {"running", "queued"}:
            from app.exceptions import BadRequestException
            raise BadRequestException("执行中或排队中的任务不允许删除")

        mapper = self.registry.resolve_by_task_ref(task_ref)
        source_id = detail.source_id
        if mapper is None or not source_id:
            from app.exceptions import BadRequestException
            raise BadRequestException("无法识别来源任务")

        if mapper.task_ref_prefix == "release-batch":
            batch_id = int(source_id)
            stmt = select(ReleaseBatch).where(ReleaseBatch.id == batch_id)
            result = await db.execute(stmt)
            batch = result.scalar_one_or_none()
            if batch:
                await db.delete(batch)
                await db.commit()
            return {"deleted": True, "task_ref": task_ref}

        if mapper.task_ref_prefix == "release-task":
            task_id = int(source_id)
            stmt = select(ReleaseTask).where(ReleaseTask.id == task_id)
            result = await db.execute(stmt)
            task = result.scalar_one_or_none()
            if task:
                await db.delete(task)
                await db.commit()
            return {"deleted": True, "task_ref": task_ref}

        if mapper.task_ref_prefix == "sync-task":
            task_id = int(source_id)
            stmt = select(SyncTask).where(SyncTask.id == task_id)
            result = await db.execute(stmt)
            task = result.scalar_one_or_none()
            if task:
                await db.delete(task)
                await db.commit()
            return {"deleted": True, "task_ref": task_ref}

        if mapper.task_ref_prefix == "remote-operation":
            operation_id = int(source_id)
            stmt = select(RemoteOperation).where(RemoteOperation.id == operation_id)
            result = await db.execute(stmt)
            operation = result.scalar_one_or_none()
            if operation:
                await db.delete(operation)
                await db.commit()
            return {"deleted": True, "task_ref": task_ref}

        from app.exceptions import BadRequestException
        raise BadRequestException("该来源任务暂未接入聚合删除")

    async def _collect_items(
        self,
        db: AsyncSession,
        query: TaskCenterQuery,
        current_user: User,
    ) -> List[TaskCenterItemDTO]:
        items: List[TaskCenterItemDTO] = []
        for mapper in self.registry.mappers:
            if query.source_module and mapper.source_module != query.source_module:
                continue
            try:
                items.extend(await mapper.list_items(db, query, current_user))
            except Exception as exc:
                logger.warning(
                    "task_center mapper skipped due to error: mapper=%s project_id=%s error=%s",
                    mapper.__class__.__name__,
                    query.project_id,
                    exc,
                )
        return items

    async def _build_query(
        self,
        db: AsyncSession,
        current_user: User,
        *,
        project_id: Optional[int],
        source_module: Optional[str] = None,
        status: Optional[str] = None,
        mine_only: bool = False,
        limit: int = 20,
    ) -> TaskCenterQuery:
        project_ids = await self._resolve_accessible_project_ids(db, current_user, project_id)
        return TaskCenterQuery(
            project_ids=project_ids,
            project_id=project_id,
            source_module=source_module,
            status=status,
            mine_only=mine_only,
            limit=limit,
        )

    async def _resolve_accessible_project_ids(
        self,
        db: AsyncSession,
        current_user: User,
        project_id: Optional[int],
    ) -> List[int]:
        if project_id is not None:
            project = await self._verify_project_access(db, current_user, project_id)
            return [project.id]

        if current_user.is_superuser:
            result = await db.execute(select(Project.id))
            return list(result.scalars().all())

        result = await db.execute(
            select(ProjectMember.project_id).where(ProjectMember.user_id == current_user.id)
        )
        return list(result.scalars().all())

    async def _verify_project_access(
        self,
        db: AsyncSession,
        current_user: User,
        project_id: int,
    ) -> Project:
        if current_user.is_superuser:
            project_result = await db.execute(select(Project).where(Project.id == project_id))
            project = project_result.scalar_one_or_none()
            if project is None:
                raise NotFoundException("Project", project_id)
            return project

        result = await db.execute(
            select(Project)
            .join(ProjectMember)
            .where(Project.id == project_id, ProjectMember.user_id == current_user.id)
        )
        project = result.scalar_one_or_none()
        if project is None:
            raise ForbiddenException("无权访问该项目任务")
        return project


task_center_service = TaskCenterService(
    TaskCenterMapperRegistry(
        [
            ReleaseBatchTaskCenterMapper(),
            ReleaseTaskCenterMapper(),
            SyncTaskCenterMapper(),
            RemoteOperationTaskCenterMapper(),
        ]
    )
)
