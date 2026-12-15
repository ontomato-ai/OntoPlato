"""Workbench sync task summary.

This read model aggregates persisted release and sync execution facts. It does
not create jobs, publish data, or call AI.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AnalyticsSemanticAsset,
    ClassSyncProgress,
    DataSource,
    ReleaseBatch,
    ReleaseLog,
    ReleaseResult,
    ReleaseTask,
    RemoteOperation,
    SyncTask,
    TableSchema,
)
from services.ontology_repository import OntologyRepository


RUNNING_STATUSES = {"running", "processing", "in_progress", "queued", "pending"}
FAILED_STATUSES = {"failed", "error", "cancelled", "timeout"}
COMPLETED_STATUSES = {"completed", "success", "succeeded", "done", "published"}

STATUS_LABELS = {
    "draft": "草稿",
    "pending": "待执行",
    "queued": "排队中",
    "running": "同步中",
    "processing": "处理中",
    "in_progress": "执行中",
    "completed": "已完成",
    "success": "成功",
    "succeeded": "成功",
    "published": "已发布",
    "failed": "失败",
    "error": "异常",
    "cancelled": "已取消",
    "timeout": "超时",
    "not_started": "待配置",
    "partial": "部分完成",
}

ENGINE_LABELS = {
    "platform_native": "平台内置",
    "datax": "DataX",
    "flink": "Flink",
    "spark": "Spark",
}

TASK_TYPE_LABELS = {
    "data_sync": "数据同步",
    "schema_publish": "结构发布",
    "rule_publish": "规则发布",
    "full_publish": "完整发布",
    "incremental_publish": "增量发布",
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _label_status(status: str | None) -> str:
    value = str(status or "").strip()
    return STATUS_LABELS.get(value.lower(), value or "已记录")


def _normalize_status(status: str | None) -> str:
    return str(status or "").strip().lower()


def _is_running(status: str | None) -> bool:
    return _normalize_status(status) in RUNNING_STATUSES


def _is_failed(status: str | None) -> bool:
    return _normalize_status(status) in FAILED_STATUSES


def _is_completed(status: str | None) -> bool:
    return _normalize_status(status) in COMPLETED_STATUSES


def _latest_event_time(row: Any) -> datetime | None:
    for key in ("updated_at", "completed_at", "started_at", "created_at"):
        value = getattr(row, key, None)
        if value:
            return value
    return None


def _progress(done: int | float | None, total: int | float | None) -> int:
    total_value = float(total or 0)
    if total_value <= 0:
        return 0
    return int(round(min(100, max(0, float(done or 0) / total_value * 100))))


def _target_type_label(value: str | None) -> str:
    labels = {
        "database": "关系型数据库",
        "m3": "M3",
        "api": "API",
        "lakehouse": "湖仓",
        "file": "文件",
        "message_queue": "消息队列",
        "smartqa": "问数系统",
        "smart_qa": "问数系统",
    }
    text = str(value or "").strip()
    return labels.get(text.lower(), text or "目标系统")


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _analytics_semantic_external_ref(row: AnalyticsSemanticAsset) -> Dict[str, Any]:
    return _as_dict(_as_dict(row.metadata_json).get("smartqa"))


async def _analytics_semantics_sync_summary(db: AsyncSession, *, project_id: int) -> Dict[str, Any]:
    assets = (
        await db.execute(
            select(AnalyticsSemanticAsset)
            .where(AnalyticsSemanticAsset.project_id == project_id)
            .order_by(AnalyticsSemanticAsset.updated_at.desc(), AnalyticsSemanticAsset.id.desc())
            .limit(500)
        )
    ).scalars().all()
    type_counts: Dict[str, int] = {}
    status_counts: Dict[str, int] = {}
    latest_synced_values: List[str] = []
    external_id_count = 0
    for asset in assets:
        type_key = str(asset.asset_type or "unknown")
        status_key = str(asset.status or "draft")
        type_counts[type_key] = type_counts.get(type_key, 0) + 1
        status_counts[status_key] = status_counts.get(status_key, 0) + 1
        smartqa_ref = _analytics_semantic_external_ref(asset)
        if str(smartqa_ref.get("external_id") or "").strip():
            external_id_count += 1
        synced_at = str(smartqa_ref.get("last_synced_at") or "").strip()
        if synced_at:
            latest_synced_values.append(synced_at)

    published_count = sum(
        1
        for asset in assets
        if _is_completed(asset.status) or str(asset.status or "").lower() in {"active", "enabled", "synced"}
    )
    return {
        "asset_count": len(assets),
        "published_count": published_count,
        "draft_count": status_counts.get("draft", 0),
        "external_id_count": external_id_count,
        "type_counts": type_counts,
        "status_counts": status_counts,
        "latest_synced_at": max(latest_synced_values) if latest_synced_values else None,
    }


def _batch_payload(row: ReleaseBatch) -> Dict[str, Any]:
    return {
        "id": row.id,
        "batch_code": row.batch_code,
        "name": row.name,
        "trigger_type": row.trigger_type,
        "source_type": row.source_type,
        "scope_type": row.scope_type,
        "status": row.status,
        "status_label": _label_status(row.status),
        "current_stage_label": row.current_stage_label or "",
        "stage_index": row.stage_index or 0,
        "stage_total": row.stage_total or 0,
        "progress_percent": row.progress_percent or 0,
        "target_summary": row.target_summary or [],
        "statistics": row.statistics or {},
        "impact_summary": row.impact_summary or {},
        "namespace_name": row.namespace_name or "",
        "error_message": row.error_message or "",
        "started_at": _iso(row.started_at),
        "completed_at": _iso(row.completed_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _release_task_payload(row: ReleaseTask, result_map: Dict[int, ReleaseResult]) -> Dict[str, Any]:
    result = result_map.get(row.id)
    runtime_summary = _as_dict(row.runtime_summary)
    return {
        "id": row.id,
        "batch_id": row.batch_id,
        "target_id": row.target_id,
        "target_name": str(runtime_summary.get("target_name") or ""),
        "target_type_label": _target_type_label(runtime_summary.get("target_type")),
        "task_code": row.task_code,
        "task_type": row.task_type,
        "task_type_label": TASK_TYPE_LABELS.get(str(row.task_type or "").lower(), row.task_type or "发布任务"),
        "status": row.status,
        "status_label": _label_status(row.status),
        "progress_percent": row.progress_percent or _progress(row.processed_units, row.total_units),
        "step_index": row.step_index or 0,
        "step_total": row.step_total or 0,
        "total_units": row.total_units or 0,
        "processed_units": row.processed_units or 0,
        "failed_units": row.failed_units or 0,
        "runtime_summary": row.runtime_summary or {},
        "result_summary": result.summary if result else {},
        "warning_summary": result.warning_summary if result else {},
        "error_summary": result.error_summary if result else {},
        "verification_summary": result.verification_summary if result else {},
        "error_message": row.error_message or "",
        "started_at": _iso(row.started_at),
        "completed_at": _iso(row.completed_at),
        "updated_at": _iso(row.updated_at),
    }


def _sync_task_payload(row: SyncTask) -> Dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name or f"同步任务 #{row.id}",
        "trigger_type": row.trigger_type or "",
        "sync_scope": row.sync_scope or row.sync_mode or "",
        "sync_mode": row.sync_mode or row.sync_scope or "",
        "execution_engine": row.execution_engine,
        "engine_label": ENGINE_LABELS.get(str(row.execution_engine or "").lower(), row.execution_engine or "执行引擎"),
        "execution_job_id": row.execution_job_id or "",
        "execution_job_status": row.execution_job_status or "",
        "status": row.status,
        "status_label": _label_status(row.status),
        "current_step": row.current_step or 0,
        "progress": row.progress or 0,
        "total_records": row.total_records or 0,
        "pushed_records": row.pushed_records or 0,
        "failed_records": row.failed_records or 0,
        "duration": float(row.duration or 0),
        "error_message": row.error_message or "",
        "started_at": _iso(row.started_at),
        "completed_at": _iso(row.completed_at),
        "created_at": _iso(row.created_at),
    }


def _class_progress_payload(row: ClassSyncProgress) -> Dict[str, Any]:
    return {
        "id": row.id,
        "release_batch_id": row.release_batch_id,
        "release_task_id": row.release_task_id,
        "class_name": row.class_name,
        "class_label": row.class_label or row.class_name,
        "class_type": row.class_type,
        "class_type_label": "关系" if row.class_type == "relation" else "对象",
        "source_table": row.source_table or "",
        "total_rows": int(row.total_rows or 0),
        "processed_rows": int(row.processed_rows or 0),
        "failed_rows": int(row.failed_rows or 0),
        "progress_percent": _progress(row.processed_rows, row.total_rows),
        "status": row.status,
        "status_label": _label_status(row.status),
        "error_message": row.error_message or "",
        "mapping_rule_count": row.mapping_rule_count or 0,
        "throughput_rows_per_sec": row.throughput_rows_per_sec or 0,
        "affected_by_ddl": bool(row.affected_by_ddl),
        "started_at": _iso(row.started_at),
        "completed_at": _iso(row.completed_at),
        "updated_at": _iso(row.updated_at),
    }


def _remote_operation_payload(row: RemoteOperation) -> Dict[str, Any]:
    return {
        "id": row.id,
        "operation_code": row.operation_code,
        "operation_type": row.operation_type,
        "operation_name": row.operation_name,
        "target_id": row.target_id,
        "target_name": row.target_name or "",
        "target_kind": row.target_kind or "",
        "risk_level": row.risk_level,
        "status": row.status,
        "status_label": _label_status(row.status),
        "summary": row.summary or {},
        "result_payload": row.result_payload or {},
        "error_message": row.error_message or "",
        "created_at": _iso(row.created_at),
        "completed_at": _iso(row.completed_at),
        "updated_at": _iso(row.updated_at),
    }


async def _datasource_sync_overview(db: AsyncSession, *, project_id: int) -> Dict[str, Any]:
    datasources = (
        await db.execute(
            select(DataSource)
            .where(DataSource.project_id == project_id)
            .order_by(DataSource.id.asc())
            .limit(50)
        )
    ).scalars().all()
    if not datasources:
        return {"datasources": []}
    datasource_ids = [row.id for row in datasources]
    schema_rows = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id.in_(datasource_ids))
            .order_by(TableSchema.data_source_id.asc(), TableSchema.table_name.asc())
        )
    ).scalars().all()
    table_count_by_source: Dict[int, int] = {}
    row_count_by_source: Dict[int, int] = {}
    for schema in schema_rows:
        table_count_by_source[schema.data_source_id] = table_count_by_source.get(schema.data_source_id, 0) + 1
        row_count_by_source[schema.data_source_id] = row_count_by_source.get(schema.data_source_id, 0) + int(schema.row_count or 0)
    return {
        "datasources": [
            {
                "datasource_id": row.id,
                "datasource_name": row.name,
                "datasource_type": row.type,
                "status": row.status,
                "source_table_count": table_count_by_source.get(row.id, 0),
                "source_row_count": row_count_by_source.get(row.id, 0),
            }
            for row in datasources
        ]
    }


def _issue(*, category: str, title: str, severity: str = "warning", detail: str = "", target: str = "") -> Dict[str, Any]:
    return {
        "category": category,
        "severity": severity,
        "title": title,
        "detail": detail,
        "target": target,
        "status": "待处理" if severity != "info" else "已记录",
    }


def _build_issues(
    release_tasks: Iterable[ReleaseTask],
    sync_tasks: Iterable[SyncTask],
    class_progress: Iterable[ClassSyncProgress],
    logs: Iterable[ReleaseLog],
    remote_operations: Iterable[RemoteOperation],
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for row in release_tasks:
        if _is_failed(row.status) or row.error_message:
            issues.append(
                _issue(
                    category="发布任务",
                    severity="error",
                    title=f"{TASK_TYPE_LABELS.get(str(row.task_type or '').lower(), row.task_type or '发布任务')}执行失败",
                    detail=row.error_message or "发布任务返回失败状态。",
                    target=row.task_code,
                )
            )
    for row in sync_tasks:
        if _is_failed(row.status) or row.failed_records:
            issues.append(
                _issue(
                    category="同步任务",
                    severity="error" if _is_failed(row.status) else "warning",
                    title=f"{row.name or f'同步任务 #{row.id}'}存在失败记录",
                    detail=row.error_message or f"失败记录 {row.failed_records or 0} 条。",
                    target=row.execution_job_id or str(row.id),
                )
            )
    for row in class_progress:
        if _is_failed(row.status) or row.failed_rows or row.error_message:
            issues.append(
                _issue(
                    category="对象进度",
                    severity="error" if _is_failed(row.status) else "warning",
                    title=f"{row.class_label or row.class_name} 同步未完成",
                    detail=row.error_message or f"失败 {int(row.failed_rows or 0)} 行。",
                    target=row.class_name,
                )
            )
    for row in logs:
        level = str(row.level or "").upper()
        if level in {"ERROR", "WARN", "WARNING"}:
            issues.append(
                _issue(
                    category="执行日志",
                    severity="error" if level == "ERROR" else "warning",
                    title=row.message,
                    detail=row.stage_key or "",
                    target=str(row.task_id or row.batch_id),
                )
            )
    for row in remote_operations:
        if _is_failed(row.status) or row.error_message:
            issues.append(
                _issue(
                    category="远端操作",
                    severity="error",
                    title=f"{row.operation_name}失败",
                    detail=row.error_message or "远端操作返回失败状态。",
                    target=row.operation_code,
                )
            )
    return issues[:100]


def _latest_status(rows: Iterable[Any], issues: List[Dict[str, Any]]) -> str:
    row_list = list(rows)
    if any(_is_failed(getattr(row, "status", "")) for row in row_list) or any(item["severity"] == "error" for item in issues):
        return "failed"
    if any(_is_running(getattr(row, "status", "")) for row in row_list):
        return "running"
    if row_list and all(_is_completed(getattr(row, "status", "")) for row in row_list):
        return "completed"
    if row_list:
        return "partial"
    return "not_started"


async def build_workbench_sync_summary(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> Dict[str, Any]:
    """Aggregate persisted sync/release facts for the workbench drawer."""
    repo = OntologyRepository(db)
    model = await repo.get_model(project_id=project_id, ontology_id=ontology_id)
    model_id = model.id if model else int(ontology_id or 0)

    release_batches = (
        await db.execute(
            select(ReleaseBatch)
            .where(ReleaseBatch.project_id == project_id, ReleaseBatch.deleted_at.is_(None))
            .order_by(ReleaseBatch.created_at.desc(), ReleaseBatch.id.desc())
            .limit(30)
        )
    ).scalars().all()
    sync_tasks = (
        await db.execute(
            select(SyncTask)
            .where(SyncTask.project_id == project_id)
            .order_by(SyncTask.created_at.desc(), SyncTask.id.desc())
            .limit(50)
        )
    ).scalars().all()
    remote_operations = (
        await db.execute(
            select(RemoteOperation)
            .where(RemoteOperation.project_id == project_id)
            .order_by(RemoteOperation.created_at.desc(), RemoteOperation.id.desc())
            .limit(30)
        )
    ).scalars().all()

    batch_ids = [row.id for row in release_batches]
    release_tasks: List[ReleaseTask] = []
    release_results: List[ReleaseResult] = []
    class_progress: List[ClassSyncProgress] = []
    release_logs: List[ReleaseLog] = []
    if batch_ids:
        release_tasks = (
            await db.execute(
                select(ReleaseTask)
                .where(ReleaseTask.batch_id.in_(batch_ids))
                .order_by(ReleaseTask.updated_at.desc(), ReleaseTask.id.desc())
                .limit(100)
            )
        ).scalars().all()
        release_results = (
            await db.execute(
                select(ReleaseResult)
                .where(ReleaseResult.batch_id.in_(batch_ids))
                .order_by(ReleaseResult.created_at.desc(), ReleaseResult.id.desc())
                .limit(100)
            )
        ).scalars().all()
        class_progress = (
            await db.execute(
                select(ClassSyncProgress)
                .where(ClassSyncProgress.release_batch_id.in_(batch_ids))
                .order_by(ClassSyncProgress.updated_at.desc(), ClassSyncProgress.id.desc())
                .limit(200)
            )
        ).scalars().all()
        release_logs = (
            await db.execute(
                select(ReleaseLog)
                .where(
                    ReleaseLog.batch_id.in_(batch_ids),
                    ReleaseLog.level.in_(["ERROR", "WARN", "WARNING"]),
                )
                .order_by(ReleaseLog.created_at.desc(), ReleaseLog.id.desc())
                .limit(80)
            )
        ).scalars().all()

    result_map = {row.task_id: row for row in release_results}
    issues = _build_issues(release_tasks, sync_tasks, class_progress, release_logs, remote_operations)
    status_rows = [*release_batches[:5], *release_tasks[:20], *sync_tasks[:20], *remote_operations[:20]]
    latest_status = _latest_status(status_rows, issues)

    event_times = [_latest_event_time(row) for row in status_rows]
    event_times = [value for value in event_times if value]
    latest_event_at = max(event_times).isoformat() if event_times else None

    running_count = sum(1 for row in [*release_batches, *release_tasks, *sync_tasks, *remote_operations] if _is_running(getattr(row, "status", "")))
    failed_count = sum(1 for row in [*release_batches, *release_tasks, *sync_tasks, *remote_operations] if _is_failed(getattr(row, "status", "")))
    completed_count = sum(1 for row in [*release_batches, *release_tasks, *sync_tasks, *remote_operations] if _is_completed(getattr(row, "status", "")))
    analytics_semantics = await _analytics_semantics_sync_summary(db, project_id=project_id)

    return {
        "ontology_id": model_id,
        "generated_from": "persisted_sync_release_facts",
        "sync_support": {
            "release_batch_count": len(release_batches),
            "release_task_count": len(release_tasks),
            "sync_task_count": len(sync_tasks),
            "running_count": running_count,
            "failed_count": failed_count,
            "completed_count": completed_count,
            "target_count": 0,
            "issue_count": len(issues),
            "latest_status": latest_status,
            "latest_status_label": _label_status(latest_status),
            "latest_event_at": latest_event_at,
        },
        "latest_batch": _batch_payload(release_batches[0]) if release_batches else None,
        "targets": [],
        "release_batches": [_batch_payload(row) for row in release_batches],
        "release_tasks": [_release_task_payload(row, result_map) for row in release_tasks],
        "sync_tasks": [_sync_task_payload(row) for row in sync_tasks],
        "class_progress": [_class_progress_payload(row) for row in class_progress],
        "remote_operations": [_remote_operation_payload(row) for row in remote_operations],
        "datasource_sync_overview": await _datasource_sync_overview(db, project_id=project_id),
        "analytics_semantics": analytics_semantics,
        "issues": issues,
        "empty_state": {
            "title": "还没有同步任务",
            "description": "配置目标系统并发布本体后，发布批次、数据同步任务、对象进度和执行问题会显示在这里。",
            "action_label": "进入数据同步配置",
        },
        "actions": [
            {"key": "open_data_sync", "label": "进入数据同步"},
            {"key": "refresh_sync_status", "label": "刷新同步状态"},
        ],
    }
