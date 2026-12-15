"""Durable MQL export execution and persistence."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path, PurePosixPath
from zipfile import ZIP_STORED, ZipFile
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from app.config import settings
from app.manual_exports.pipeline import cleanup_mql_export, execute_mql_export
from app.persistence.records import row_to_dict
from app.persistence.runtime import postgres_db_conn, postgres_runtime
from app.pipeline.orchestrator import PipelineQualityBlocked
from app.targets.mql_file import (
    MQLExportResourceError,
    export_root_lock,
    export_run_lock,
    ensure_export_capacity,
)
from app.targets.secrets import redact_secret_values


logger = logging.getLogger(__name__)
_MANUAL_EXPORT_LEASE_SECONDS = 300


class ManualExportLeaseLost(RuntimeError):
    """The worker no longer owns the manual export record lease."""


class ManualExportArchiveError(RuntimeError):
    """The completed export cannot be assembled into a safe archive."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_export_path(root: Path, storage_path: str) -> Path:
    candidate = (root / storage_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ManualExportArchiveError("导出文件不在导出根目录内") from exc
    if not candidate.is_file():
        raise ManualExportArchiveError("导出文件不存在或尚未完成写入")
    return candidate


def _archive_member_name(filename: Any, source_path: Path) -> str:
    raw_name = str(filename or source_path.name).strip().replace("\\", "/")
    member = PurePosixPath(raw_name)
    if member.is_absolute() or ".." in member.parts:
        raise ManualExportArchiveError("导出文件名包含非法路径")
    name = member.name or source_path.name
    if name in {"", ".", ".."}:
        raise ManualExportArchiveError("导出文件名为空")
    return name


def build_manual_export_archive(
    *,
    project_id: int,
    record_id: int,
    artifacts: list[dict[str, Any]],
    export_root: str | Path | None = None,
) -> Path:
    """Create or reuse one ZIP archive without loading MQL files into memory."""

    root = Path(export_root or settings.DATA_SYNC_EXPORT_ROOT).resolve()
    archive_dir = (root / str(int(project_id)) / str(int(record_id))).resolve()
    try:
        archive_dir.relative_to(root)
    except ValueError as exc:
        raise ManualExportArchiveError("导出归档目录不在导出根目录内") from exc
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / f"manual-export-{int(record_id)}.zip"
    max_archive_bytes = max(0, int(settings.MQL_EXPORT_MAX_ARCHIVE_BYTES))
    if not artifacts:
        raise ManualExportArchiveError("没有可归档的导出文件")

    try:
        with export_run_lock(
            archive_dir,
            f"manual-export-{int(record_id)}",
            quota_root=root,
            timeout_seconds=float(settings.MQL_EXPORT_ARCHIVE_LOCK_TIMEOUT_SECONDS),
        ):
            with export_root_lock(
                root,
                timeout_seconds=float(settings.MQL_EXPORT_ARCHIVE_LOCK_TIMEOUT_SECONDS),
            ):
                # Re-check under the lock so concurrent download requests share
                # one completed archive instead of duplicating disk IO.
                if archive_path.is_file():
                    if max_archive_bytes and archive_path.stat().st_size > max_archive_bytes:
                        raise ManualExportArchiveError("导出归档超过配置的大小上限")
                    return archive_path
                ensure_export_capacity(
                    root,
                    incoming_bytes=0,
                    root_quota_bytes=int(settings.MQL_EXPORT_ROOT_QUOTA_BYTES),
                    min_free_bytes=int(settings.MQL_EXPORT_MIN_FREE_BYTES),
                )
                entries: list[tuple[Path, str]] = []
                used_names: set[str] = set()
                for index, artifact in enumerate(artifacts, start=1):
                    storage_path = str(artifact.get("storage_path") or "").strip()
                    if not storage_path:
                        raise ManualExportArchiveError("导出文件缺少存储路径")
                    source_path = _resolve_export_path(root, storage_path)
                    member_name = _archive_member_name(artifact.get("filename"), source_path)
                    if member_name in used_names:
                        stem = Path(member_name).stem
                        suffix = Path(member_name).suffix
                        member_name = f"{stem}-{index}{suffix}"
                        while member_name in used_names:
                            member_name = f"{stem}-{index + 1}{suffix}"
                            index += 1
                    used_names.add(member_name)
                    entries.append((source_path, member_name))
                # ZIP_STORED adds a second copy of the MQL bytes. Reserve a
                # conservative archive envelope after the source paths have
                # been validated under the per-record lock.
                incoming_bytes = sum(
                    int(path.stat().st_size) + 128 + (2 * len(member_name.encode("utf-8")))
                    for path, member_name in entries
                ) + 128
                ensure_export_capacity(
                    root,
                    incoming_bytes=incoming_bytes,
                    root_quota_bytes=int(settings.MQL_EXPORT_ROOT_QUOTA_BYTES),
                    min_free_bytes=int(settings.MQL_EXPORT_MIN_FREE_BYTES),
                )
                temporary_path = archive_dir / f".manual-export-{int(record_id)}.{uuid4().hex}.zip.tmp"
                try:
                    # ZIP_STORED avoids spending CPU recompressing already generated MQL text;
                    # ZipFile.write streams each source file from disk and supports >4GB files.
                    with ZipFile(temporary_path, mode="w", compression=ZIP_STORED, allowZip64=True) as archive:
                        for source_path, member_name in entries:
                            archive.write(source_path, arcname=member_name)
                            if max_archive_bytes and temporary_path.stat().st_size > max_archive_bytes:
                                raise ManualExportArchiveError("导出归档超过配置的大小上限")
                    ensure_export_capacity(
                        root,
                        incoming_bytes=0,
                        root_quota_bytes=int(settings.MQL_EXPORT_ROOT_QUOTA_BYTES),
                        min_free_bytes=int(settings.MQL_EXPORT_MIN_FREE_BYTES),
                    )
                    os.replace(temporary_path, archive_path)
                except Exception:
                    temporary_path.unlink(missing_ok=True)
                    raise
    except MQLExportResourceError as exc:
        raise ManualExportArchiveError(str(exc)) from exc
    return archive_path


def artifact_summaries(record_id: int) -> list[dict[str, Any]]:
    with postgres_db_conn() as conn:
        rows = conn.execute(
            """
            select artifact_key as key, artifact_type as type, label, filename,
                   storage_path, content_type, metadata, byte_size
            from manual_export_artifacts
            where record_id=?
            order by id
            """,
            (record_id,),
        ).fetchall()
    return [
        {key: value for key, value in row_to_dict(row).items() if key != "storage_path"}
        for row in rows
    ]


def public_record(row: Any) -> dict[str, Any]:
    data = row_to_dict(row)
    data["artifacts"] = artifact_summaries(int(data["id"]))
    data["quality_filter"] = next(
        (
            artifact.get("metadata", {}).get("quality_filter")
            for artifact in data["artifacts"]
            if isinstance(artifact.get("metadata"), dict)
            and isinstance(artifact["metadata"].get("quality_filter"), dict)
        ),
        {},
    )
    data.pop("request_payload", None)
    error_detail = data.get("error_detail") if isinstance(data.get("error_detail"), dict) else {}
    data["error_detail"] = redact_secret_values(error_detail)
    return data


def recover_interrupted_manual_exports() -> None:
    timestamp = _now_iso()
    with postgres_db_conn() as conn:
        conn.execute(
            """
            update manual_export_records
            set status='queued', progress_percent=0, started_at=null,
                error_message=null, lease_owner=null, lease_until=null, updated_at=?
            where status='running'
            """,
            (timestamp,),
        )


def reconcile_manual_export_storage(
    *,
    completed_ttl_seconds: int | None = None,
    failed_ttl_seconds: int | None = None,
    batch_size: int = 100,
) -> dict[str, int]:
    """Remove terminal export files after their retention window.

    The record, artifact metadata, pipeline staging state, and filesystem
    payloads expire as one lifecycle. A bounded batch keeps cleanup itself from
    creating a long transaction.
    """

    completed_ttl = max(
        0,
        int(
            settings.MQL_EXPORT_COMPLETED_TTL_SECONDS
            if completed_ttl_seconds is None
            else completed_ttl_seconds
        ),
    )
    failed_ttl = max(
        0,
        int(
            settings.MQL_EXPORT_FAILED_TTL_SECONDS
            if failed_ttl_seconds is None
            else failed_ttl_seconds
        ),
    )
    limit = max(1, min(1_000, int(batch_size)))
    with postgres_db_conn() as conn:
        rows = conn.execute(
            """
            select id,project_id,status
            from manual_export_records
            where (
                status='completed'
                and updated_at <= now() - (? * interval '1 second')
            ) or (
                status in ('failed','cancelled')
                and updated_at <= now() - (? * interval '1 second')
            )
            order by updated_at,id
            limit ?
            """,
            (completed_ttl, failed_ttl, limit),
        ).fetchall()
    if not rows:
        return {
            "record_count": 0,
            "artifact_count": 0,
            "pipeline_run_count": 0,
        }

    root = Path(settings.DATA_SYNC_EXPORT_ROOT).resolve()
    cleaned_records = 0
    cleaned_artifacts = 0
    cleaned_pipeline_runs = 0
    for row in rows:
        record_id = int(row["id"])
        project_id = int(row["project_id"])
        # Serialize deletion against archive construction and active sink writes.
        # cleanup_mql_export owns the same run/root locks as sink and archive
        # writers. Do not wrap it again here: the lock is deliberately
        # non-reentrant across threads/processes.
        cleanup_mql_export(
            project_id=project_id,
            record_id=record_id,
            run_id=f"manual-export-{record_id}",
        )
        with postgres_db_conn() as conn:
            # Re-check terminal state after filesystem cleanup. A task that was
            # requeued/claimed while cleanup waited must retain its metadata.
            terminal = conn.execute(
                "select status from manual_export_records where id=? for update",
                (record_id,),
            ).fetchone()
            if not terminal or str(terminal["status"] or "").lower() not in {
                "completed",
                "failed",
                "cancelled",
            }:
                continue
            deleted = conn.execute(
                """
                delete from manual_export_artifacts
                where record_id=?
                """,
                (record_id,),
            )
            cleaned_artifacts += max(0, int(deleted.rowcount or 0))
            deleted_runs = conn.execute(
                "delete from pipeline_runs where run_id=?",
                (f"manual-export-{record_id}",),
            )
            cleaned_pipeline_runs += max(0, int(deleted_runs.rowcount or 0))
            deleted_record = conn.execute(
                "delete from manual_export_records where id=?",
                (record_id,),
            )
            cleaned_records += max(0, int(deleted_record.rowcount or 0))
    return {
        "record_count": cleaned_records,
        "artifact_count": cleaned_artifacts,
        "pipeline_run_count": cleaned_pipeline_runs,
    }


def _claim_manual_export(
    worker_id: str,
    *,
    lease_seconds: int = _MANUAL_EXPORT_LEASE_SECONDS,
) -> dict[str, Any] | None:
    timestamp = _now_iso()
    lease_until = (
        datetime.now(timezone.utc)
        + timedelta(seconds=max(1, int(lease_seconds)))
    ).isoformat()
    with postgres_db_conn() as conn:
        row = conn.execute(
            """
            select * from manual_export_records
            where status='queued'
               or (status='running' and lease_until is not null and lease_until <= now())
            order by id
            for update skip locked
            limit 1
            """
        ).fetchone()
        if not row:
            return None
        conn.execute(
            """
            update manual_export_records
            set status='running', progress_percent=5,
                started_at=coalesce(started_at, ?), completed_at=null,
                error_detail='{}', error_message=null,
                lease_owner=?, lease_until=?, updated_at=?
            where id=?
            """,
            (timestamp, str(worker_id), lease_until, timestamp, row["id"]),
        )
        claimed = conn.execute(
            "select * from manual_export_records where id=?",
            (row["id"],),
        ).fetchone()
    if not claimed:
        return None
    claimed_record = row_to_dict(claimed)
    cleanup_mql_export(
        project_id=int(claimed_record["project_id"]),
        record_id=int(claimed_record["id"]),
        run_id=f"manual-export-{int(claimed_record['id'])}",
    )
    return claimed_record


def _renew_manual_export_lease(
    record_id: int,
    worker_id: str,
    *,
    lease_seconds: int = _MANUAL_EXPORT_LEASE_SECONDS,
) -> bool:
    timestamp = datetime.now(timezone.utc)
    lease_until = (
        timestamp + timedelta(seconds=max(1, int(lease_seconds)))
    ).isoformat()
    with postgres_db_conn() as conn:
        updated = conn.execute(
            """
            update manual_export_records
            set lease_until=?, updated_at=?
            where id=? and status='running' and lease_owner=? and lease_until > now()
            """,
            (lease_until, timestamp.isoformat(), int(record_id), str(worker_id)),
        )
    return updated.rowcount > 0


async def manual_export_lease_heartbeat(
    record_id: int,
    worker_id: str,
    *,
    lease_seconds: int = _MANUAL_EXPORT_LEASE_SECONDS,
    interval_seconds: float | None = None,
) -> None:
    interval = (
        max(0.01, float(interval_seconds))
        if interval_seconds is not None
        else max(1.0, float(lease_seconds) / 3.0)
    )
    while True:
        await asyncio.sleep(interval)
        try:
            renewed = await asyncio.to_thread(
                _renew_manual_export_lease,
                record_id,
                worker_id,
                lease_seconds=lease_seconds,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            # A transient database failure must not escape the heartbeat task
            # and cancel the whole manual-export worker gather.  The next tick
            # retries the lease; the execution thread still performs the
            # authoritative lease check before publishing artifacts.
            logger.exception(
                "manual export lease heartbeat failed: record_id=%s worker_id=%s",
                record_id,
                worker_id,
            )
            continue
        if not renewed:
            return


def _assert_manual_export_lease(record_id: int, worker_id: str) -> None:
    with postgres_db_conn() as conn:
        row = conn.execute(
            """
            select id
            from manual_export_records
            where id=? and status='running' and lease_owner=? and lease_until > now()
            """,
            (int(record_id), str(worker_id)),
        ).fetchone()
    if not row:
        raise ManualExportLeaseLost(
            f"MQL 导出 lease 已失效：record_id={int(record_id)}"
        )


def _store_artifacts(
    record_id: int,
    result: dict[str, Any],
    *,
    connection: Any | None = None,
) -> None:
    sink = result.get("sink") if isinstance(result.get("sink"), dict) else {}
    artifacts = sink.get("artifacts") or []
    labels = {
        "m3_schema_mql": "M3 Schema MQL",
        "m3_data_mql": "M3 Data MQL",
        "m3_object_data_mql": "对象数据 INSERT",
        "m3_relation_data_mql": "关系数据 INSERT",
    }
    if connection is None:
        with postgres_db_conn() as conn:
            _store_artifacts(record_id, result, connection=conn)
        return

    connection.execute(
        "delete from manual_export_artifacts where record_id=?", (record_id,)
    )
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        artifact_type = str(artifact.get("artifact_type") or "mql")
        artifact_key = str(artifact.get("artifact_key") or artifact_type)
        artifact_metadata = (
            dict(artifact["metadata"])
            if isinstance(artifact.get("metadata"), dict)
            else {}
        )
        connection.execute(
            """
            insert into manual_export_artifacts
            (record_id,artifact_key,artifact_type,label,filename,storage_path,content_type,metadata,byte_size)
            values (?,?,?,?,?,?,?,?::jsonb,?)
            """,
            (
                int(record_id),
                artifact_key,
                artifact_type,
                str(artifact.get("label") or labels.get(artifact_type, artifact_type)),
                str(artifact.get("filename") or f"{artifact_key}.mql"),
                str(artifact.get("storage_path") or ""),
                str(artifact.get("content_type") or "text/plain; charset=utf-8"),
                json.dumps(
                    {
                        **artifact_metadata,
                        "object_count": result.get("objects_written", 0),
                        "relation_count": result.get("relations_written", 0),
                        **(
                            {"llm_structuring": result["llm_structuring"]}
                            if isinstance(result.get("llm_structuring"), dict)
                            else {}
                        ),
                        **(
                            {"quality_filter": result["quality_filter"]}
                            if isinstance(result.get("quality_filter"), dict)
                            else {}
                        ),
                    },
                    ensure_ascii=False,
                ),
                int(artifact.get("byte_size") or 0),
            ),
        )


def _store_artifacts_and_complete(
    record_id: int,
    result: dict[str, Any],
    *,
    worker_id: str,
) -> bool:
    """Persist artifacts only while the export is still owned by this worker."""

    timestamp = _now_iso()
    with postgres_db_conn() as conn:
        row = conn.execute(
            """
            select status,lease_owner,lease_until
            from manual_export_records
            where id=?
            for update
            """,
            (int(record_id),),
        ).fetchone()
        if (
            not row
            or str(row["status"] or "").strip().lower() != "running"
            or str(row["lease_owner"] or "") != str(worker_id)
            or row["lease_until"] is None
        ):
            return False
        _store_artifacts(record_id, result, connection=conn)
        updated = conn.execute(
            """
            update manual_export_records
            set status='completed', progress_percent=100, completed_at=?, updated_at=?,
                error_detail='{}', error_message=null
            where id=? and status='running' and lease_owner=? and lease_until > now()
            """,
            (timestamp, timestamp, int(record_id), str(worker_id)),
        )
        if updated.rowcount == 0:
            conn.execute(
                "delete from manual_export_artifacts where record_id=?",
                (int(record_id),),
            )
            return False
    return updated.rowcount > 0


async def _execute(record: dict[str, Any], *, worker_id: str) -> None:
    record_id = int(record["id"])
    project_id = int(record["project_id"])
    payload = record.get("request_payload") if isinstance(record.get("request_payload"), dict) else {}
    publication_plan = payload.get("publication_plan")
    if not isinstance(publication_plan, dict):
        raise RuntimeError("手工导出记录缺少 publication_plan")
    _assert_manual_export_lease(record_id, worker_id)
    try:
        result = await execute_mql_export(
            plan=publication_plan,
            run_id=f"manual-export-{record_id}",
            release_batch_id=None,
            control_runtime=postgres_runtime(),
            project_id=project_id,
            record_id=record_id,
            progress_callback=lambda progress: _update_progress(
                record_id,
                worker_id,
                progress,
            ),
            identity_conflict_policy=str(
                payload.get("identity_conflict_policy") or "block"
            ),
            cancellation_check=lambda: _assert_manual_export_lease(
                record_id,
                worker_id,
            ),
        )
    except PipelineQualityBlocked as exc:
        detail = {
            "code": "pipeline_quality_blocked",
            "stage": "pipeline_quality_gate",
            "message": f"有 {exc.failure_count} 条源记录未能生成有效 MQL，请调整映射后重试。",
            "failure_count": exc.failure_count,
            "samples": exc.samples,
            "retryable": True,
        }
        with postgres_db_conn() as conn:
            conn.execute(
                """
                update manual_export_records
                set status='failed', progress_percent=100,
                    error_detail=?, error_message=?, completed_at=null,
                    lease_owner=null, lease_until=null, updated_at=?
                where id=? and status='running' and lease_owner=? and lease_until > now()
                """,
                (
                    json.dumps(detail, ensure_ascii=False),
                    detail["message"],
                    _now_iso(),
                    int(record_id),
                    str(worker_id),
                ),
            )
        return

    stored = _store_artifacts_and_complete(
        record_id,
        result,
        worker_id=worker_id,
    )
    if not stored:
        cleanup_mql_export(
            project_id=project_id,
            record_id=record_id,
            run_id=f"manual-export-{record_id}",
        )


def _update_progress(
    record_id: int,
    worker_id: str,
    progress_percent: int,
) -> None:
    """Publish monotonic progress without changing the task state."""

    progress = max(5, min(99, int(progress_percent)))
    with postgres_db_conn() as conn:
        updated = conn.execute(
            """
            update manual_export_records
            set progress_percent=greatest(progress_percent, ?), updated_at=?
            where id=? and status='running' and lease_owner=? and lease_until > now()
            """,
            (progress, _now_iso(), int(record_id), str(worker_id)),
        )
    if updated.rowcount == 0:
        raise ManualExportLeaseLost(
            f"MQL 导出 lease 已失效：record_id={int(record_id)}"
        )


def _requeue_manual_export(record_id: int, worker_id: str) -> None:
    """Release a claim when the worker itself fails outside normal execution."""

    with postgres_db_conn() as conn:
        conn.execute(
            """
            update manual_export_records
            set status='queued', progress_percent=0, started_at=null,
                lease_owner=null, lease_until=null, updated_at=?
            where id=? and status='running' and lease_owner=?
            """,
            (_now_iso(), int(record_id), str(worker_id)),
        )


async def _process_claimed(record: dict[str, Any], *, worker_id: str) -> None:
    try:
        await _execute(record, worker_id=worker_id)
    except asyncio.CancelledError:
        raise
    except ManualExportLeaseLost:
        # Another worker reclaimed the record. The stale thread must not
        # overwrite its status or publish its artifacts.
        return
    except Exception as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else {
            "code": "manual_export_failed",
            "stage": "manual_export_generation",
            "message": str(exc),
            "retryable": True,
        }
        if not isinstance(detail, dict):
            detail = {"message": str(detail), "code": "manual_export_failed"}
        timestamp = _now_iso()
        with postgres_db_conn() as conn:
            conn.execute(
                """
                update manual_export_records
                set status='failed', progress_percent=100, error_detail=?, error_message=?,
                    completed_at=?, lease_owner=null, lease_until=null, updated_at=?
                where id=? and status='running' and lease_owner=? and lease_until > now()
                """,
                (
                    json.dumps(redact_secret_values(detail), ensure_ascii=False),
                    str(detail.get("message") or exc)[:2000],
                    timestamp,
                    timestamp,
                    record["id"],
                    str(worker_id),
                ),
            )


def _run_claimed_sync(record: dict[str, Any], *, worker_id: str) -> None:
    """Run one async pipeline in a worker thread.

    The pipeline intentionally contains synchronous PostgreSQL cursors and file
    writes.  Giving each claimed export its own event loop keeps those calls
    from blocking the service loop or another project's export slot.
    """

    asyncio.run(_process_claimed(record, worker_id=worker_id))


async def _manual_export_slot_worker(slot_id: int, gate: Any) -> None:
    worker_id = f"manual-export-worker-{slot_id}-{uuid4().hex[:12]}"
    while True:
        # 动态并发闸门：性能调度调整上限后，多余槽位在此等待而不是退出。
        await gate.acquire()
        try:
            try:
                record = await asyncio.to_thread(_claim_manual_export, worker_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("manual export slot %s failed while claiming a task", slot_id)
                await gate.release()
                await asyncio.sleep(max(0.2, float(settings.RELEASE_WORKER_POLL_SECONDS or 0.5)))
                continue

            if not record:
                await gate.release()
                await asyncio.sleep(max(0.2, float(settings.RELEASE_WORKER_POLL_SECONDS or 0.5)))
                continue

            record_id = int(record["id"])
            heartbeat_task = asyncio.create_task(
                manual_export_lease_heartbeat(
                    record_id,
                    worker_id,
                    lease_seconds=_MANUAL_EXPORT_LEASE_SECONDS,
                )
            )
            try:
                await asyncio.to_thread(
                    _run_claimed_sync,
                    record,
                    worker_id=worker_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("manual export task %s escaped its failure handler", record_id)
                try:
                    await asyncio.to_thread(
                        _requeue_manual_export,
                        record_id,
                        worker_id,
                    )
                except Exception:
                    logger.exception("manual export task %s could not be requeued", record_id)
            finally:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass
        finally:
            await gate.release()


async def manual_export_worker() -> None:
    # 槽位池固定为物理上限，实际并发由动态闸门控制（性能调度无需重启）。
    from app.runtime_config import DynamicAsyncGate, get_int

    max_slots = max(
        1,
        int(settings.MQL_EXPORT_MAX_WORKER_CONCURRENCY or 8),
    )
    gate = DynamicAsyncGate(get_int("manual_export_concurrency"))
    slots = [
        asyncio.create_task(_manual_export_slot_worker(slot_id, gate))
        for slot_id in range(max_slots)
    ]

    async def refresh_limit() -> None:
        while True:
            await asyncio.sleep(10)
            gate.set_limit(get_int("manual_export_concurrency"))

    refresh_task = asyncio.create_task(refresh_limit())
    try:
        await asyncio.gather(*slots)
    finally:
        refresh_task.cancel()
        for task in slots:
            task.cancel()
        if slots:
            await asyncio.gather(*slots, return_exceptions=True)
        try:
            await refresh_task
        except asyncio.CancelledError:
            pass


__all__ = [
    "artifact_summaries",
    "build_manual_export_archive",
    "ManualExportArchiveError",
    "manual_export_worker",
    "public_record",
    "reconcile_manual_export_storage",
    "recover_interrupted_manual_exports",
]
