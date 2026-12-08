"""Run MQL exports without materializing source rows in the control service."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Callable
from typing import Any

from app.config import settings
from app.database import PostgresRuntime
from app.pipeline.llm_structuring import build_llm_structuring_runner
from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.staging import PipelineStageRepository
from app.sources.postgres import PostgresSourcePool, PostgresSourceReader
from app.sources.reader_factory import build_source_reader_registry
from app.sources.lookup import build_lookup_resolver
from app.targets.mql_file import (
    MQLFileSink,
    cleanup_run_artifacts,
    export_root_lock,
    export_run_lock,
)


def cleanup_mql_export(*, project_id: int, record_id: int, run_id: str) -> None:
    export_root = Path(settings.DATA_SYNC_EXPORT_ROOT).resolve()
    record_root = export_root / str(int(project_id)) / str(int(record_id))
    with export_run_lock(
        record_root,
        run_id,
        quota_root=export_root,
        timeout_seconds=float(settings.MQL_EXPORT_ARCHIVE_LOCK_TIMEOUT_SECONDS),
    ):
        # Keep the lock order identical to sink/archive writes: run -> root.
        # This prevents quota accounting from racing a retry cleanup while
        # leaving unrelated projects free to use their own run lock.
        with export_root_lock(
            export_root,
            timeout_seconds=float(settings.MQL_EXPORT_ARCHIVE_LOCK_TIMEOUT_SECONDS),
        ):
            cleanup_run_artifacts(record_root, run_id)
            # A retry replaces the artifact metadata. Remove the old archive before
            # the new run so a completed archive can never expose stale MQL files.
            (record_root / f"manual-export-{int(record_id)}.zip").unlink(missing_ok=True)
            for temporary_archive in record_root.glob(
                f".manual-export-{int(record_id)}.*.zip.tmp"
            ):
                temporary_archive.unlink(missing_ok=True)


async def execute_mql_export(
    *,
    plan: dict[str, Any],
    run_id: str,
    release_batch_id: int | None,
    control_runtime: PostgresRuntime,
    project_id: int,
    record_id: int,
    progress_callback: Callable[[int], None] | None = None,
    class_progress_callback: Callable[[list[dict[str, Any]]], Any] | None = None,
    llm_progress_callback: Callable[[dict[str, Any]], Any] | None = None,
    stage_callback: Callable[[dict[str, Any]], Any] | None = None,
    force_llm_structuring_refresh: bool = False,
    identity_conflict_policy: str = "block",
    cancellation_check: Callable[[], None] | None = None,
    sync_scope: dict[str, Any] | None = None,
    plan_prevalidated: bool = False,
    issue_skip_scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # 源读连接池大小由主服务性能调度动态下发（每次执行新建池，即时生效）。
    from app.runtime_config import get_int as _runtime_get_int

    source_pool = PostgresSourcePool(
        settings.DATA_SYNC_SOURCE_DATABASE_URL,
        max_size=_runtime_get_int("data_sync_source_database_pool_size"),
    )
    export_root = Path(settings.DATA_SYNC_EXPORT_ROOT).resolve()
    sink_root = export_root / str(int(project_id)) / str(int(record_id))
    sink = MQLFileSink(
        sink_root,
        quota_root=export_root,
        max_mql_bytes=int(settings.MQL_EXPORT_MAX_MQL_BYTES),
        root_quota_bytes=int(settings.MQL_EXPORT_ROOT_QUOTA_BYTES),
        min_free_bytes=int(settings.MQL_EXPORT_MIN_FREE_BYTES),
        lock_timeout_seconds=float(settings.MQL_EXPORT_ARCHIVE_LOCK_TIMEOUT_SECONDS),
        cancellation_check=cancellation_check,
    )
    from app.targets.lease_guard import LeaseGuardedSink
    sink = LeaseGuardedSink(sink, control_runtime.connection)
    repository = PipelineStageRepository(control_runtime.connection)
    reader = PostgresSourceReader(source_pool.connection)
    reader_registry = build_source_reader_registry(
        postgres_reader=reader,
        project_id=project_id,
        plan=plan,
        release_batch_id=release_batch_id,
    )
    orchestrator = PipelineOrchestrator(
        repository=repository,
        source_reader_factory=reader_registry.create,
        sink_batch_size=500,
        llm_runner=build_llm_structuring_runner(control_runtime.connection),
        lookup_resolver=build_lookup_resolver(source_pool, project_id, reader_registry=reader_registry, source_scans=plan.get("sources") or []),
        # MQL 导出目标是本地文件，无需断点续导：直通流式跳过 staging 往返，
        # 超限自动回退 PostgreSQL staging 路径（当前默认关闭，见 config.py）。
        stream_direct=bool(settings.MQL_EXPORT_STREAM_DIRECT),
        stream_max_source_rows=int(settings.MQL_EXPORT_STREAM_MAX_SOURCE_ROWS),
        stream_max_objects=int(settings.MQL_EXPORT_STREAM_MAX_OBJECTS),
        stream_max_relations=int(settings.MQL_EXPORT_STREAM_MAX_RELATIONS),
    )
    completed = False
    try:
        result = await orchestrator.execute(
            plan=plan,
            run_id=run_id,
            release_batch_id=release_batch_id,
            sink=sink,
            progress_callback=progress_callback,
            class_progress_callback=class_progress_callback,
            llm_progress_callback=llm_progress_callback,
            stage_callback=stage_callback,
            force_llm_structuring_refresh=force_llm_structuring_refresh,
            identity_conflict_policy=identity_conflict_policy,
            sync_scope=sync_scope,
            plan_prevalidated=plan_prevalidated,
            issue_skip_scope=issue_skip_scope,
        )
        completed = True
        for artifact in result.get("sink", {}).get("artifacts") or []:
            path = Path(str(artifact.get("path") or "")).resolve()
            try:
                artifact["storage_path"] = path.relative_to(export_root).as_posix()
            except ValueError as exc:
                raise RuntimeError("MQL 导出文件不在 DATA_SYNC_EXPORT_ROOT 内") from exc
            artifact.pop("path", None)
        return result
    finally:
        if not completed:
            repository.delete_run(run_id=run_id)
        source_pool.close()


__all__ = ["cleanup_mql_export", "execute_mql_export"]
