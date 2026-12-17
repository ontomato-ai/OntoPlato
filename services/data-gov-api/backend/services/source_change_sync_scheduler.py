"""Bounded scheduler for approved source-change incremental releases."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import and_, not_, select

from app.models import Project, SchemaChange, SourceDataChangeBatch
from app.services.project_policy_service import get_project_policy
from services.sync_execution_policy import normalize_sync_execution_policy


def _as_utc_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def is_sync_execution_due(
    policy: Mapping[str, Any] | None,
    *,
    last_dispatched_at: Any = None,
    now: datetime | None = None,
) -> bool:
    """Return whether a scheduled project policy may dispatch one new window."""

    normalized, _revision = normalize_sync_execution_policy(policy)
    if not normalized["enabled"] or normalized["trigger"] != "scheduled":
        return False
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    previous = _as_utc_datetime(last_dispatched_at)
    if previous is None:
        return True
    return (current - previous).total_seconds() >= int(normalized["schedule_interval_seconds"])


class SourceChangeSyncScheduler:
    """Dispatch approved source facts through the normal version-bound API path."""

    def __init__(self, db):
        self.db = db

    async def dispatch_due(self) -> dict[str, Any]:
        rows = list((await self.db.execute(select(Project.id).order_by(Project.id))).scalars().all())
        summary = {
            "projects_considered": len(rows),
            "projects_due": 0,
            "created": 0,
            "blocked": 0,
            "failed": 0,
            "skipped": 0,
        }
        for project_id in rows:
            policy = await self._claim_due_window(int(project_id))
            if policy is None:
                summary["skipped"] += 1
                continue
            summary["projects_due"] += 1
            refs = await self._pending_references(
                int(project_id),
                int(policy["max_batches_per_run"]),
            )
            for reference in refs:
                try:
                    # Lazy import prevents the router module from becoming a
                    # scheduler dependency during application import.
                    from app.api.data_access.preview import _create_change_sync

                    await _create_change_sync(
                        change_id=reference,
                        project_id=int(project_id),
                        current_user=None,
                        db=self.db,
                        run_now=True,
                    )
                    summary["created"] += 1
                except Exception as exc:  # Each fact is independently replayable.
                    detail = getattr(exc, "detail", None)
                    if detail is not None:
                        summary["blocked"] += 1
                    else:
                        summary["failed"] += 1
        return summary

    async def dispatch_project_now(self, project_id: int) -> dict[str, Any]:
        """立即派发单项目的已批准变更（忽略 due 检查，run_now=True）。

        供主前端「立即执行一次」使用：与 dispatch_due 不同的是不检查调度间隔，
        直接消费该项目的 approved 结构变更与数据批次。
        """
        project_id = int(project_id)
        project_policy = await get_project_policy(self.db, project_id)
        policy, _revision = normalize_sync_execution_policy(
            project_policy.get("syncExecution") or project_policy.get("sync_execution") or {}
        )
        summary = {
            "project_id": project_id,
            "enabled": bool(policy["enabled"]),
            "trigger": policy["trigger"],
            "pending": 0,
            "created": 0,
            "blocked": 0,
            "failed": 0,
        }
        if not policy["enabled"]:
            summary["skipped_reason"] = "sync_execution_disabled"
            return summary
        refs = await self._pending_references(project_id, int(policy["max_batches_per_run"]))
        summary["pending"] = len(refs)
        for reference in refs:
            try:
                from app.api.data_access.preview import _create_change_sync

                await _create_change_sync(
                    change_id=reference,
                    project_id=project_id,
                    current_user=None,
                    db=self.db,
                    run_now=True,
                )
                summary["created"] += 1
            except Exception as exc:
                detail = getattr(exc, "detail", None)
                if detail is not None:
                    summary["blocked"] += 1
                else:
                    summary["failed"] += 1
        return summary

    async def _claim_due_window(self, project_id: int) -> dict[str, Any] | None:
        project = await self.db.scalar(
            select(Project).where(Project.id == int(project_id)).with_for_update()
        )
        if project is None:
            return None
        project_policy = await get_project_policy(self.db, int(project_id))
        policy, revision = normalize_sync_execution_policy(
            project_policy.get("syncExecution") or project_policy.get("sync_execution") or {}
        )
        config = dict(project.config or {})
        stored_policy = dict(config.get("project_policy") or {})
        runtime = dict(stored_policy.get("syncExecutionRuntime") or {})
        if not is_sync_execution_due(
            policy,
            last_dispatched_at=runtime.get("last_scheduled_at"),
        ):
            return None
        runtime.update(
            {
                "last_scheduled_at": datetime.now(timezone.utc).isoformat(),
                "last_policy_revision": revision,
            }
        )
        stored_policy["syncExecutionRuntime"] = runtime
        config["project_policy"] = stored_policy
        project.config = config
        # Claim before network work so two beat ticks cannot dispatch the same
        # project window.  Individual changes remain idempotent downstream.
        await self.db.commit()
        return policy

    async def _pending_references(self, project_id: int, limit: int) -> list[str]:
        bounded = max(1, min(int(limit), 1000))
        references: list[str] = []
        schema_rows = list((await self.db.execute(
            select(SchemaChange)
            .where(
                SchemaChange.project_id == int(project_id),
                SchemaChange.status == "applied",
            )
            .order_by(SchemaChange.applied_at.asc(), SchemaChange.id.asc())
            .limit(bounded)
        )).scalars().all())
        for change in schema_rows:
            if (change.impact_payload or {}).get("release_batch_id") is None:
                references.append(f"schema_change:{int(change.id)}")
        remaining = max(0, bounded - len(references))
        if remaining <= 0:
            return references
        batch_rows = list((await self.db.execute(
            select(SourceDataChangeBatch)
            .where(
                SourceDataChangeBatch.project_id == int(project_id),
                SourceDataChangeBatch.approval_status == "approved",
                SourceDataChangeBatch.release_batch_id.is_(None),
                # 首次导入基线批次（file_import 且无“变更前”修订）不是增量变更，
                # 即使被误批也不应进入发布同步队列。
                not_(and_(
                    SourceDataChangeBatch.origin == "file_import",
                    SourceDataChangeBatch.revision_before_id.is_(None),
                )),
            )
            .order_by(SourceDataChangeBatch.approved_at.asc(), SourceDataChangeBatch.id.asc())
            .limit(remaining)
        )).scalars().all())
        references.extend(
            f"data_batch:{str(batch.batch_id)}"
            for batch in batch_rows
            if str(batch.batch_id or "").strip()
        )
        return references


__all__ = ["SourceChangeSyncScheduler", "is_sync_execution_due"]
