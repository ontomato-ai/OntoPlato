"""Durable persistence boundary for CDC incremental batches."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update

from app.database import AsyncSessionLocal
from app.models import CDCEventRecord, DataSource, SourceDataChangeBatch, SourceDataRevision
from services.source_change_impact_service import summarize_data_batch_impact


async def persist_cdc_incremental_batch(
    *,
    project_id: int,
    source_policy_revision: str | None,
    delete_mode: str,
    datasource_id: int,
    batch_size: int,
    tables: list[dict[str, Any]],
    event_ids: list[str] | None = None,
    source_positions: list[dict[str, Any]] | None = None,
) -> str | None:
    """Persist one idempotent CDC batch and bind its source revision.

    This function is intentionally independent of an HTTP request so startup
    recovery can restore the same downstream contract as a newly-created CDC
    task. The event ids form the idempotency key; retries therefore cannot
    create duplicate revisions or batches.
    """
    normalized_event_ids = [str(value) for value in (event_ids or []) if str(value).strip()]
    if not normalized_event_ids:
        return None
    normalized_positions = [dict(value or {}) for value in (source_positions or [])]
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "datasource_id": int(datasource_id),
                "event_ids": normalized_event_ids,
                "source_positions": normalized_positions,
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    batch_id = f"cdc:{fingerprint[:32]}"

    async with AsyncSessionLocal() as db:
        datasource = await db.scalar(
            select(DataSource)
            .where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
            .with_for_update()
        )
        if datasource is None:
            raise ValueError(f"数据源 {datasource_id} 不存在")
        existing = await db.scalar(
            select(SourceDataChangeBatch).where(
                SourceDataChangeBatch.idempotency_key == batch_id
            )
        )
        if existing is not None:
            return batch_id

        parent_revision = datasource.current_data_revision_id
        revision = SourceDataRevision(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            parent_revision_id=parent_revision,
            schema_snapshot_id=getattr(datasource, "current_schema_snapshot_id", None),
            content_fingerprint=fingerprint,
            row_count=0,
            origin="external_cdc",
            status="accepted",
        )
        db.add(revision)
        await db.flush()
        summary = {
            "row_count": int(batch_size),
            "tables": tables,
            "event_ids": normalized_event_ids,
            "source_positions": normalized_positions,
            "content_fingerprint": fingerprint,
            "source_policy_revision": source_policy_revision,
            "delete_mode": delete_mode,
            "completeness": "complete",
            "cursor": normalized_positions[-1] if normalized_positions else {},
            "schema_snapshot_id": getattr(datasource, "current_schema_snapshot_id", None),
            "delete_capability": bool(
                str(delete_mode or "block").lower()
                not in {"block", "ignore", "disabled", "none"}
            ),
        }
        batch = SourceDataChangeBatch(
            batch_id=batch_id,
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            revision_before_id=parent_revision,
            revision_after_id=revision.id,
            idempotency_key=batch_id,
            origin="external_cdc",
            summary=summary,
            impact_payload=summarize_data_batch_impact(summary),
            approval_status="pending",
            approval_payload={},
            status="committed",
        )
        db.add(batch)
        # 数据监测策略开启「自动应用数据变更批次」时，跳过人工确认，直接以系统身份批准，
        # 配合 trigger=scheduled 即可全自动同步；否则保持 pending 等待用户在变更中心确认。
        auto_approve = await _resolve_auto_approve(db, int(project_id), datasource)
        if auto_approve:
            batch.approval_status = "approved"
            batch.approved_by = None  # 自动批准无具体用户（approved_by 是 users 外键，不能填 0）
            batch.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
            batch.approval_payload = {
                "action": "auto_approve",
                "approved_by": "system",
                "approved_at": batch.approved_at.isoformat(),
            }
        datasource.current_data_revision_id = revision.id
        await db.execute(
            update(CDCEventRecord)
            .where(CDCEventRecord.event_id.in_(normalized_event_ids))
            .values(batch_id=batch_id)
        )
        # Notify project members about a new pending data batch so row-level
        # changes never silently wait for approval.
        try:
            from app.services.project_policy_service import get_project_policy
            from services.notifications.notification_service import notification_service
            from services.source_change_policy import resolve_source_change_policy, should_notify_source_change

            project_policy = await get_project_policy(db, int(project_id))
            source_policy, _revision = resolve_source_change_policy(project_policy, datasource.config or {})
            row_count = int(summary.get("row_count") or 0)
            risk_levels = ["medium"] if summary.get("delete_capability") else ["low"]
            if should_notify_source_change(source_policy, risk_levels=risk_levels):
                await notification_service.send_to_project(
                    project_id=int(project_id),
                    notification_type="source_data_batch_detected",
                    title=f"数据源「{datasource.name}」产生新的数据变更批次",
                    message=f"检测到约 {row_count} 行数据变化，已生成待确认的增量批次，请到变更中心查看。",
                    related_type="datasource",
                    related_id=int(datasource_id),
                    db=db,
                )
        except Exception:
            import logging
            logging.getLogger(__name__).warning(
                "Failed to send data-batch notifications for datasource %s",
                datasource_id,
                exc_info=True,
            )
        await db.commit()
    return batch_id


async def _resolve_auto_approve(db, project_id: int, datasource) -> bool:
    """读取数据监测策略的「自动应用数据变更批次」开关（开启则跳过人工确认）。"""
    try:
        from app.services.project_policy_service import get_project_policy
        from services.source_change_policy import resolve_source_change_policy

        project_policy = await get_project_policy(db, int(project_id))
        source_policy, _revision = resolve_source_change_policy(project_policy, datasource.config or {})
        return bool((source_policy.get("data") or {}).get("auto_approve"))
    except Exception:
        return False


__all__ = ["persist_cdc_incremental_batch"]
