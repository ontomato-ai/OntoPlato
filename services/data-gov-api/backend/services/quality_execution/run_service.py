"""Durable QualityRun lifecycle and worker fencing."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.quality_execution import QualityRun
from app.time_utils import utc_now, utc_now_iso


TERMINAL_RUN_STATUSES = {"completed", "partial", "failed", "cancelled"}
CLAIMABLE_RUN_STATUSES = {"queued", "running"}
MAX_PROGRESS_EVENTS = 32


class QualityAssessmentDisabledError(RuntimeError):
    """Raised when new data-quality assessment work is temporarily disabled."""

    error_code = "data_quality_assessment_disabled"

    def __init__(self, message: str = "数据质量评估功能已临时关闭。") -> None:
        super().__init__(message)
        self.message = message


def data_quality_assessment_enabled() -> bool:
    """Return whether data-quality assessment creation is currently allowed."""

    from app.config import settings

    return bool(getattr(settings, "DATA_QUALITY_ASSESSMENT_ENABLED", True))


def ensure_data_quality_assessment_enabled() -> None:
    """Fail closed before a quality run can be created or resumed."""

    if not data_quality_assessment_enabled():
        raise QualityAssessmentDisabledError()


def _serialize_quality_event_timestamp(value: datetime | str | None) -> str:
    """Serialize QualityRun summary timestamps as explicit UTC."""

    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return utc_now_iso()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def append_quality_progress_event(
    summary: dict[str, Any] | None,
    *,
    stage: str,
    check_key: str = "",
    detail: str = "",
    progress: int | None = None,
    completed_partitions: int | None = None,
    total_partitions: int | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Append one bounded, user-readable progress event to a run summary.

    Quality scans can emit one event per table/check.  The durable run keeps
    only the latest bounded window so progress remains inspectable without
    turning ``QualityRun.summary`` into an unbounded event log.
    """

    result = dict(summary or {})
    events = [
        dict(item)
        for item in (result.get("progress_events") or [])
        if isinstance(item, dict)
    ]
    event = {
        "stage": str(stage or "").strip() or "unknown",
        "check_key": str(check_key or "").strip(),
        "detail": str(detail or "").strip()[:500],
        "timestamp": _serialize_quality_event_timestamp(timestamp),
    }
    if progress is not None:
        event["progress"] = max(0, min(100, int(progress)))
    if completed_partitions is not None:
        event["completed_partitions"] = max(0, int(completed_partitions))
    if total_partitions is not None:
        event["total_partitions"] = max(0, int(total_partitions))
    events.append(event)
    result["progress_events"] = events[-MAX_PROGRESS_EVENTS:]
    result["last_progress_event"] = event
    return result


def build_quality_run_error(graph_result: dict[str, Any]) -> dict[str, Any] | None:
    """Extract the failed worker stage into the durable QualityRun error contract."""

    quality_result = graph_result.get("quality_result")
    quality_result = quality_result if isinstance(quality_result, dict) else {}
    if graph_result.get("profile_success") is True and graph_result.get("profile_complete") is False:
        failures = quality_result.get("source_access_failures")
        failure_count = len(failures) if isinstance(failures, list) else 0
        message = (
            f"质量扫描存在 {failure_count} 项源数据访问失败，已保存可用的部分结果。"
            if failure_count
            else "本次运行未达到请求的全量扫描口径，已保存可用的部分结果。"
        )
        return {
            "error_code": "quality_profile_incomplete",
            "message": message,
            "retryable": True,
            "stage": "profile",
        }

    stages = (
        ("profile", "profile_success", "quality_result", "quality_profile_failed"),
        ("assemble", "assemble_success", "assembled_result", "quality_report_assembly_failed"),
        ("persist", "persist_success", "persisted_result", "quality_report_persistence_failed"),
    )
    for stage, success_key, payload_key, fallback_code in stages:
        if graph_result.get(success_key) is not False:
            continue
        raw = graph_result.get(payload_key)
        payload = raw if isinstance(raw, dict) else {}
        nested = payload.get("persist_error")
        nested = nested if isinstance(nested, dict) else {}
        error_code = str(
            payload.get("error_code")
            or payload.get("code")
            or nested.get("code")
            or fallback_code
        ).strip()
        message_value = (
            payload.get("message")
            or payload.get("error")
            or nested.get("message")
            or f"quality run {stage} stage failed"
        )
        if isinstance(message_value, dict):
            message_value = message_value.get("message") or message_value.get("code")
        return {
            "error_code": error_code,
            "message": str(message_value or fallback_code)[:500],
            "retryable": bool(payload.get("retryable", True)),
            "stage": stage,
        }
    return None


QUALITY_RUN_DIMENSIONS = (
    "completeness",
    "accuracy",
    "consistency",
    "uniqueness",
    "validity",
    "identifiability",
)


def build_check_plan_digest(
    check_keys: Iterable[str],
    *,
    scan_scope: str = "full",
    enable_ai_summary: bool = False,
) -> str:
    normalized = sorted({str(key).strip() for key in check_keys if str(key).strip()})
    return hashlib.sha256(
        json.dumps(
            {
                "check_keys": normalized,
                "scan_scope": str(scan_scope or "full").strip().lower(),
                "enable_ai_summary": bool(enable_ai_summary),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def resolve_quality_run_dimensions(check_keys: Iterable[str]) -> list[str]:
    """Resolve the currently executable dimension subset from a saved plan."""

    normalized = [str(key or "").strip().lower() for key in check_keys]
    if not any(normalized):
        return list(QUALITY_RUN_DIMENSIONS)
    resolved: list[str] = []
    for key in normalized:
        candidate = key.removeprefix("profile_")
        if candidate in QUALITY_RUN_DIMENSIONS and candidate not in resolved:
            resolved.append(candidate)
    return resolved or list(QUALITY_RUN_DIMENSIONS)


def _quality_ai_prompt_asset_snapshot() -> dict[str, Any]:
    """Pin the relationship-analysis Prompt revision at run creation time."""

    try:
        from services.ai_runtime.prompt_assets import load_builtin_prompt

        payload = load_builtin_prompt("data_access.source_relationship_semantics")
        asset_ref = payload.get("asset_ref") if isinstance(payload, dict) else {}
        return {
            "prompt_key": "data_access.source_relationship_semantics",
            "asset_ref": dict(asset_ref or {}),
            "status": "pinned" if asset_ref else "unavailable",
        }
    except Exception as exc:
        return {
            "prompt_key": "data_access.source_relationship_semantics",
            "status": "unavailable",
            "error": str(exc)[:240],
        }


async def resolve_quality_revisions(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> tuple[str, str]:
    """Resolve stable source/schema revision references for a run request."""

    from app.models import DataSource, SchemaSnapshot, SourceDataRevision

    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        raise ValueError("quality_datasource_not_found")
    config = datasource.config if isinstance(datasource.config, dict) else {}
    updated = datasource.updated_at or datasource.created_at
    updated_token = updated.isoformat() if updated is not None else "unknown"
    source_fingerprint = None
    if datasource.current_data_revision_id:
        source_fingerprint = await db.scalar(
            select(SourceDataRevision.content_fingerprint).where(
                SourceDataRevision.id == int(datasource.current_data_revision_id),
                SourceDataRevision.project_id == int(project_id),
                SourceDataRevision.datasource_id == int(datasource_id),
            )
        )
    schema_snapshot_id = (
        datasource.current_schema_snapshot_id
        or datasource.accepted_schema_snapshot_id
    )
    schema_fingerprint = None
    if schema_snapshot_id:
        schema_fingerprint = await db.scalar(
            select(SchemaSnapshot.fingerprint).where(
                SchemaSnapshot.id == int(schema_snapshot_id),
                SchemaSnapshot.data_source_id == int(datasource_id),
            )
        )
    source_revision = str(
        source_fingerprint
        or config.get("source_revision")
        or config.get("content_fingerprint")
        or (
            f"source-revision:{int(datasource.current_data_revision_id)}"
            if datasource.current_data_revision_id
            else None
        )
        or f"datasource:{int(datasource_id)}:updated:{updated_token}"
    )
    schema_revision = str(
        schema_fingerprint
        or config.get("schema_revision")
        or config.get("schema_fingerprint")
        or (f"schema-snapshot:{int(schema_snapshot_id)}" if schema_snapshot_id else None)
        or f"datasource-schema:{int(datasource_id)}:updated:{updated_token}"
    )
    return source_revision[:128], schema_revision[:128]


def worker_can_commit(
    *,
    current_worker_id: str | None,
    current_attempt: int,
    worker_id: str,
    attempt: int,
) -> bool:
    return bool(
        str(current_worker_id or "").strip()
        and str(current_worker_id).strip() == str(worker_id or "").strip()
        and int(current_attempt or 0) == int(attempt or 0)
    )


def can_claim_quality_run(status: str | None) -> bool:
    """Return whether a worker may claim or reclaim a run.

    Paused runs are deliberately excluded.  They must be explicitly resumed so
    a queued task left behind before a user pause cannot restart the scan.
    """

    return str(status or "").strip().lower() in CLAIMABLE_RUN_STATUSES


def quality_run_lease_expired(
    last_activity: datetime | None,
    *,
    now: datetime | None = None,
    lease_seconds: int = 180,
) -> bool:
    if last_activity is None:
        return True
    return (now or utc_now()) - last_activity >= timedelta(
        seconds=max(int(lease_seconds or 0), 30)
    )


def enqueue_quality_run(run_id: str) -> str | None:
    """Publish a run to the quality worker queue without executing it inline."""

    from app.config import settings
    from services.tasks.celery_app import celery_app

    if celery_app is None:
        return None
    result = celery_app.send_task(
        "datagov.quality.run_assessment",
        args=[str(run_id)],
        queue=settings.QUALITY_PROFILE_QUEUE,
    )
    return str(getattr(result, "id", "") or "") or None


class QualityRunService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_or_resume(
        self,
        *,
        project_id: int,
        datasource_id: int,
        source_revision: str,
        schema_revision: str,
        check_keys: Iterable[str] = (),
        scan_scope: str = "full",
        enable_ai_summary: bool = True,
    ) -> QualityRun:
        ensure_data_quality_assessment_enabled()
        normalized_keys = sorted({str(key).strip() for key in check_keys if str(key).strip()})
        digest = build_check_plan_digest(
            normalized_keys,
            scan_scope=scan_scope,
            enable_ai_summary=enable_ai_summary,
        )
        existing = (
            await self.db.execute(
                select(QualityRun)
                .where(
                    QualityRun.project_id == int(project_id),
                    QualityRun.datasource_id == int(datasource_id),
                    QualityRun.source_revision == str(source_revision),
                    QualityRun.schema_revision == str(schema_revision),
                    QualityRun.check_plan_digest == digest,
                    QualityRun.status.notin_(sorted(TERMINAL_RUN_STATUSES)),
                )
                .order_by(QualityRun.created_at.desc(), QualityRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        run = QualityRun(
            run_id=f"qr_{uuid.uuid4().hex[:24]}",
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            source_revision=str(source_revision),
            schema_revision=str(schema_revision),
            check_plan_digest=digest,
            scan_scope=str(scan_scope or "full"),
            status="queued",
            summary={
                "check_keys": normalized_keys,
                "enable_ai_summary": bool(enable_ai_summary),
                "quality_ai_prompt_asset": _quality_ai_prompt_asset_snapshot(),
            },
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        self.db.add(run)
        await self.db.flush()
        return run

    async def get(self, run_id: str) -> QualityRun | None:
        return (
            await self.db.execute(
                select(QualityRun).where(QualityRun.run_id == str(run_id))
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

    async def claim(self, run_id: str, *, worker_id: str) -> QualityRun | None:
        if not data_quality_assessment_enabled():
            return None
        result = await self.db.execute(
            select(QualityRun)
            .where(QualityRun.run_id == str(run_id))
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        run = result.scalar_one_or_none()
        if run is None or not can_claim_quality_run(run.status):
            return None
        if run.status == "running":
            from app.config import settings

            lease_seconds = max(
                int(getattr(settings, "SCHEDULED_TASK_LEASE_SECONDS", 180) or 180),
                30,
            )
            last_activity = run.updated_at or run.started_at or run.created_at
            if not quality_run_lease_expired(last_activity, lease_seconds=lease_seconds):
                return None
        run.worker_id = str(worker_id)
        run.attempt = int(run.attempt or 0) + 1
        run.status = "running"
        run.started_at = run.started_at or utc_now()
        run.updated_at = utc_now()
        await self.db.flush()
        return run

    async def update_progress(
        self,
        run_id: str,
        *,
        worker_id: str,
        attempt: int,
        completed_partitions: int | None = None,
        total_partitions: int | None = None,
        stage: str | None = None,
        check_key: str | None = None,
        issue_count: int | None = None,
        detail: str | None = None,
        progress_override: int | None = None,
    ) -> bool:
        """Persist bounded worker progress while preserving the run fence."""

        run = await self.get(run_id)
        if run is None or not worker_can_commit(
            current_worker_id=run.worker_id,
            current_attempt=run.attempt,
            worker_id=worker_id,
            attempt=attempt,
        ):
            return False
        if total_partitions is not None:
            run.total_partitions = max(0, int(total_partitions))
        if completed_partitions is not None:
            run.completed_partitions = max(0, int(completed_partitions))
        if progress_override is not None:
            run.progress = min(99, max(0, int(progress_override)))
        elif run.total_partitions:
            run.progress = min(
                99,
                int(round(run.completed_partitions * 100 / run.total_partitions)),
            )
        summary = dict(run.summary or {})
        if stage:
            summary["progress_stage"] = str(stage)
        if check_key:
            summary["progress_check_key"] = str(check_key)
        if issue_count is not None:
            summary["issue_count"] = max(0, int(issue_count))
        if detail:
            summary["progress_detail"] = str(detail)[:500]
        run.summary = append_quality_progress_event(
            summary,
            stage=str(stage or "unknown"),
            check_key=str(check_key or ""),
            detail=str(detail or ""),
            progress=run.progress,
            completed_partitions=run.completed_partitions,
            total_partitions=run.total_partitions,
        )
        run.updated_at = utc_now()
        await self.db.flush()
        return True

    async def pause(self, run_id: str) -> QualityRun | None:
        """Pause a run and invalidate the currently executing worker lease."""

        run = await self.get(run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return run
        if run.status != "paused":
            run.status = "paused"
            run.worker_id = None
            run.attempt = int(run.attempt or 0) + 1
            run.updated_at = utc_now()
            await self.db.flush()
        return run

    async def resume(self, run_id: str) -> QualityRun | None:
        """Queue a paused run for a new fenced worker attempt."""

        ensure_data_quality_assessment_enabled()
        run = await self.get(run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return run
        if run.status == "paused":
            run.status = "queued"
            run.worker_id = None
            run.error = None
            run.updated_at = utc_now()
            await self.db.flush()
        return run

    async def cancel(self, run_id: str) -> QualityRun | None:
        """Cancel a run and fence out any worker still in a scan callback."""

        run = await self.get(run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return run
        run.status = "cancelled"
        run.worker_id = None
        run.attempt = int(run.attempt or 0) + 1
        run.completed_at = utc_now()
        run.updated_at = utc_now()
        await self.db.flush()
        return run

    async def fail_submission(
        self,
        run_id: str,
        *,
        message: str,
    ) -> QualityRun | None:
        """Finish a queued run when it could not be published to a worker."""

        run = await self.get(run_id)
        if run is None or run.status != "queued":
            return run
        run.status = "failed"
        run.error = {
            "error_code": "quality_queue_submission_failed",
            "message": str(message or "质量任务未进入执行队列")[:500],
            "retryable": True,
            "stage": "queue",
        }
        run.summary = {
            **dict(run.summary or {}),
            "progress_stage": "failed",
            "error_code": run.error["error_code"],
            "message": run.error["message"],
        }
        run.completed_at = utc_now()
        run.updated_at = utc_now()
        await self.db.flush()
        return run

    async def record_submission(
        self,
        run_id: str,
        *,
        task_id: str,
    ) -> QualityRun | None:
        run = await self.get(run_id)
        if run is None or run.status != "queued":
            return run
        summary = dict(run.summary or {})
        task_ids = [str(value) for value in summary.get("queue_task_ids") or [] if value]
        if task_id not in task_ids:
            task_ids.append(str(task_id))
        summary["queue_task_ids"] = task_ids[-3:]
        summary["queue_submit_count"] = int(summary.get("queue_submit_count") or 0) + 1
        summary["queue_submitted_at"] = utc_now_iso()
        run.summary = summary
        run.updated_at = utc_now()
        await self.db.flush()
        return run

    async def reconcile_stale_submission(
        self,
        run_id: str,
        *,
        stale_seconds: int = 30,
        max_submissions: int = 3,
    ) -> tuple[QualityRun | None, str | None]:
        """Boundedly re-publish a queued run whose message was not claimed."""

        run = await self.get(run_id)
        if run is None or run.status != "queued":
            return run, None
        last_activity = run.updated_at or run.created_at
        if not quality_run_lease_expired(
            last_activity,
            lease_seconds=max(int(stale_seconds), 30),
        ):
            return run, None
        submit_count = int((run.summary or {}).get("queue_submit_count") or 0)
        if submit_count >= max(int(max_submissions), 1):
            return await self.fail_submission(
                run_id,
                message="质量任务多次提交后仍未被 worker 接收，请检查执行队列后重新评估。",
            ), None
        try:
            task_id = enqueue_quality_run(run_id)
        except Exception:
            task_id = None
        if not task_id:
            return await self.fail_submission(
                run_id,
                message="质量任务重新提交执行队列失败，请检查 quality worker 后重新评估。",
            ), None
        run = await self.record_submission(run_id, task_id=task_id)
        return run, task_id

    async def heartbeat(self, run_id: str, *, worker_id: str, attempt: int) -> bool:
        run = await self.get(run_id)
        if run is None or not worker_can_commit(
            current_worker_id=run.worker_id,
            current_attempt=run.attempt,
            worker_id=worker_id,
            attempt=attempt,
        ):
            return False
        run.updated_at = utc_now()
        await self.db.flush()
        return True

    async def verify_commit_fence(
        self,
        run_id: str,
        *,
        worker_id: str,
        attempt: int,
    ) -> bool:
        """Lock and recheck the active attempt immediately before a write commit.

        A heartbeat performed earlier in a long report/artifact operation is
        not sufficient: a user may cancel or pause the run while that work is
        still in progress. The row lock makes the final check and the worker's
        subsequent transaction commit one ordered boundary with the control
        request.
        """

        result = await self.db.execute(
            select(QualityRun)
            .where(QualityRun.run_id == str(run_id))
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        run = result.scalar_one_or_none()
        if run is None or str(run.status or "").strip().lower() != "running":
            return False
        if not worker_can_commit(
            current_worker_id=run.worker_id,
            current_attempt=run.attempt,
            worker_id=worker_id,
            attempt=attempt,
        ):
            return False
        run.updated_at = utc_now()
        await self.db.flush()
        return True

    async def complete(
        self,
        run_id: str,
        *,
        worker_id: str,
        attempt: int,
        status: str = "completed",
        summary: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> bool:
        run = await self.get(run_id)
        if run is None or not worker_can_commit(
            current_worker_id=run.worker_id,
            current_attempt=run.attempt,
            worker_id=worker_id,
            attempt=attempt,
        ):
            return False
        if status not in TERMINAL_RUN_STATUSES:
            raise ValueError(f"invalid terminal quality run status: {status}")
        run.status = status
        if status == "completed":
            run.progress = 100
        elif status == "partial":
            # Partial is an assessment conclusion, not a worker failure. The
            # deterministic execution itself is terminal and therefore reaches
            # 100%; the UI renders the separate evidence/assessment progress.
            run.progress = 100
        elif (
            status == "failed"
            and int(run.total_partitions or 0) > 0
            and int(run.completed_partitions or 0) >= int(run.total_partitions or 0)
        ):
            run.progress = 99
        run.completed_at = utc_now()
        run.updated_at = utc_now()
        if summary:
            run.summary = {**dict(run.summary or {}), **summary}
        run.summary = append_quality_progress_event(
            dict(run.summary or {}),
            stage="completed" if status in {"completed", "partial"} else "failed",
            check_key="",
            detail=(
                "确定性扫描与报告已完成，等待 AI 解读"
                if status in {"completed", "partial"}
                else str((error or {}).get("message") or "质量任务执行失败")
            ),
            progress=run.progress,
            completed_partitions=run.completed_partitions,
            total_partitions=run.total_partitions,
        )
        if status == "completed":
            run.error = None
        elif error is not None:
            run.error = dict(error)
        await self.db.flush()
        return True


__all__ = [
    "append_quality_progress_event",
    "data_quality_assessment_enabled",
    "ensure_data_quality_assessment_enabled",
    "QualityAssessmentDisabledError",
    "QualityRunService",
    "TERMINAL_RUN_STATUSES",
    "CLAIMABLE_RUN_STATUSES",
    "build_check_plan_digest",
    "build_quality_run_error",
    "resolve_quality_run_dimensions",
    "resolve_quality_revisions",
    "can_claim_quality_run",
    "quality_run_lease_expired",
    "enqueue_quality_run",
    "worker_can_commit",
]
