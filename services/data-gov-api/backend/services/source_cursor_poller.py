"""Policy-driven cursor polling for relational sources.

For every relational datasource whose resolved source-change policy sets
``data.mode`` to ``polling`` or ``hybrid`` and whose cursor capability is
certified, keep one cursor polling task alive without requiring a manual CDC
API call. Explicit pause/stop and startup recovery are respected: the
scheduler never creates a second task for a datasource that already has one.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.api.data_access.helpers import _update_datasource_observability
from app.database import AsyncSessionLocal
from app.models import CDCTask, DataSource
from app.services.project_policy_service import get_project_policy
from services.cdc_batch_persistence import persist_cdc_incremental_batch
from services.cdc_policy_adapter import resolve_cdc_runtime_options
from services.cdc_service import CDCConfig, cdc_service

logger = logging.getLogger(__name__)


async def persist_incremental_batch_for_task(
    *,
    project_id: int,
    source_policy_revision: str,
    delete_mode: str,
    datasource_id: int,
    batch_size: int,
    tables: list,
    event_ids: list | None = None,
    source_positions: list | None = None,
) -> None:
    """`on_incremental_sync` 回调的实现。

    **签名必须与 `cdc_service.build_cdc_batch_summary()` 产出的键完全一致**
    （`datasource_id` / `batch_size` / `tables` / `event_ids` / `source_positions`）——
    服务侧是用 `on_incremental_sync(**batch_summary)` 调的，少一个/多一个参数都会
    `TypeError` 让批次永远落不下来。真机缺陷（2026-09-21，项目 129 / ds199）：
    这里原先写成 `tables_batch`，于是水位轮询每次检测到变更都报
    `got an unexpected keyword argument 'tables'`，`source_data_change_batches` 恒为 0，
    连带着 `auto_approve` 与下游自动发布都无从触发。
    """

    await persist_cdc_incremental_batch(
        project_id=int(project_id),
        source_policy_revision=str(source_policy_revision),
        delete_mode=str(delete_mode),
        datasource_id=int(datasource_id),
        batch_size=int(batch_size),
        tables=list(tables or []),
        event_ids=event_ids,
        source_positions=source_positions,
    )


async def ensure_cursor_polling_task(
    db,
    *,
    project_id: int,
    datasource: DataSource,
) -> str | None:
    """Start a cursor polling task when the policy asks for it.

    Returns the new task id, or ``None`` when no task was started (policy
    disabled, capability missing, identity fields incomplete, an existing
    task owns the datasource, or the source is not connected).
    """
    from app.api.data_access.helpers import _is_relational_sync_source

    if not _is_relational_sync_source(datasource):
        return None
    if str(datasource.status or "").strip().lower() != "connected":
        return None
    try:
        project_policy = await get_project_policy(db, int(project_id))
        runtime_options = resolve_cdc_runtime_options(project_policy, dict(datasource.config or {}))
    except ValueError as exc:
        logger.warning("Invalid CDC runtime options for datasource %s: %s", datasource.id, exc)
        return None
    if not runtime_options["source_change_enabled"]:
        return None
    if runtime_options["data_mode"] not in {"polling", "hybrid"}:
        return None
    capabilities = dict(runtime_options.get("capabilities") or {})
    if not capabilities.get("cursor_incremental"):
        return None
    watermark_field = str(runtime_options.get("watermark_field") or "").strip()
    stable_key_fields = [
        str(value).strip()
        for value in (runtime_options.get("stable_key_fields") or [])
        if str(value).strip()
    ]
    tables = [
        str(value).strip()
        for value in (runtime_options.get("tables") or [])
        if str(value).strip()
    ]
    if not watermark_field or not stable_key_fields or not tables:
        return None

    latest = await cdc_service.get_latest_task_summary_for_datasource(int(datasource.id))
    if latest:
        return None
    persisted = (await db.execute(
        select(CDCTask)
        .where(
            CDCTask.source_id == int(datasource.id),
            CDCTask.project_id == int(project_id),
        )
        .order_by(CDCTask.created_at.desc())
        .limit(1)
    )).scalars().all()
    if persisted:
        # A persisted row is either recovered at startup or was paused/stopped
        # by the user. The scheduler never resurrects either case.
        return None

    task_id = str(uuid.uuid4())

    async def _on_incremental_sync(**batch_summary):
        # 服务侧用 `on_incremental_sync(**batch_summary)` 调用，键名以
        # `cdc_service.build_cdc_batch_summary()` 为准；这里只补项目绑定参数，
        # 契约本身由 `persist_incremental_batch_for_task` 的显式签名守住。
        await persist_incremental_batch_for_task(
            project_id=int(project_id),
            source_policy_revision=runtime_options["source_policy_revision"],
            delete_mode=runtime_options["delete_mode"],
            **batch_summary,
        )

    async def _on_checkpoint(snapshot: dict):
        async with AsyncSessionLocal() as checkpoint_db:
            cdc_task_row = await checkpoint_db.scalar(
                select(CDCTask).where(CDCTask.task_id == task_id)
            )
            if cdc_task_row is not None:
                cdc_task_row.status = str(snapshot.get("status") or cdc_task_row.status)
                cdc_task_row.checkpoints = snapshot.get("checkpoints") or {}
                cdc_task_row.progress_snapshot = snapshot.get("progress_snapshot") or {}
                cdc_task_row.stream_stats = snapshot.get("stream_stats") or {}
                await checkpoint_db.commit()

    async def _on_cdc_event(event):
        async with AsyncSessionLocal() as cdc_db:
            datasource_for_update = await cdc_db.scalar(
                select(DataSource).where(
                    DataSource.id == datasource.id,
                    DataSource.project_id == project_id,
                )
            )
            if datasource_for_update is not None:
                _update_datasource_observability(
                    datasource_for_update,
                    cdc_event={
                        "executed_at": datetime.now().isoformat(),
                        "status": "success",
                        "event_type": event.event_type.value,
                        "table_name": event.table_name,
                        "event_id": event.event_id,
                    },
                )
            await cdc_db.commit()

    config = CDCConfig(
        datasource_id=int(datasource.id),
        connector_type=str(datasource.type or ""),
        tables=tables,
        mode="cursor",
        watermark_field=watermark_field,
        stable_key_fields=stable_key_fields,
        polling_interval_seconds=int(runtime_options["polling_interval_seconds"]),
        batch_size=1000,
        overlap_seconds=int(runtime_options["overlap_seconds"]),
        safety_delay_seconds=int(runtime_options["safety_delay_seconds"]),
        delete_mode=str(runtime_options["delete_mode"]),
        delete_confirmations=int(runtime_options["delete_confirmations"]),
        delete_max_count=int(runtime_options["delete_max_count"]),
        delete_max_ratio=float(runtime_options["delete_max_ratio"]),
        require_stable_identity=bool(runtime_options["require_stable_identity"]),
        capabilities=capabilities,
        inventory_page_size=int(runtime_options["inventory_page_size"]),
        inventory_max_rows=int(runtime_options["inventory_max_rows"]),
        on_incremental_sync=_on_incremental_sync,
        on_checkpoint=_on_checkpoint,
    )
    await cdc_service.create_task(
        task_id=task_id,
        config=config,
        target_config={
            "project_id": int(project_id),
            "trigger_source": "policy_polling_scheduler",
            "datasource_name": datasource.name,
        },
    )

    snapshot = cdc_service.build_db_snapshot(task_id)
    db.add(CDCTask(
        task_id=task_id,
        source_id=int(datasource.id),
        project_id=int(project_id),
        status="running",
        config_snapshot=snapshot.get("config_snapshot") if snapshot else {},
        checkpoints=snapshot.get("checkpoints") if snapshot else {},
        progress_snapshot=snapshot.get("progress_snapshot") if snapshot else {},
        stream_stats=snapshot.get("stream_stats") if snapshot else {},
        started_at=datetime.now(),
    ))
    await db.commit()

    await cdc_service.start_task(task_id, on_event=_on_cdc_event)
    logger.info(
        "Policy polling task started: task=%s datasource=%s mode=%s",
        task_id,
        datasource.id,
        runtime_options["data_mode"],
    )
    return task_id


__all__ = ["ensure_cursor_polling_task"]
