"""Target-agnostic release execution built on the single publication pipeline."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from app.config import settings
from app.database import PostgresRuntime
from app.manual_exports.pipeline import cleanup_mql_export, execute_mql_export
from app.pipeline.llm_structuring import build_llm_structuring_runner
from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.staging import PipelineStageRepository
from app.publication.contracts import publication_target_key
from app.publication.quality import require_target_ready
from app.sources.postgres import PostgresSourcePool, PostgresSourceReader
from app.target_scope_baselines import begin_scope_write, finish_scope_write, verify_source_window
from app.sources.reader_factory import build_source_reader_registry
from app.sources.lookup import build_lookup_resolver as _build_lookup_resolver
from app.target_sync_execution_policy import (
    normalize_target_sync_execution_policy,
    target_policy_override,
)
from app.targets.base import PipelineRunContext
from app.targets.m3.sink import M3Sink
from app.targets.registry import TARGET_PLUGIN_ROOT, build_target_plugin_registry, load_target_plugin_state
from app.targets.lease_guard import LeaseGuardedSink
from pathlib import Path


target_plugin_registry = build_target_plugin_registry(
    roots=[TARGET_PLUGIN_ROOT, Path(settings.TARGET_PLUGIN_EXTERNAL_ROOT)],
    state=load_target_plugin_state(settings.TARGET_PLUGIN_STATE_PATH),
)

# 平台内部目标批上限；不暴露给用户。
_DEFAULT_SINK_MAX_BATCH_ROWS = 50_000


def target_execution_policy(target: dict[str, Any]) -> dict[str, Any] | None:
    """Read the immutable effective policy pinned in a release target snapshot."""

    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    policy = target_policy_override(config)
    if policy is None:
        return None
    normalized, _revision = normalize_target_sync_execution_policy(policy)
    return normalized


def target_sync_disabled_for_auto_trigger(target: dict[str, Any]) -> bool:
    """Return whether an auto-triggered target must not execute.

    「变更后同步 / 定时同步」开关（enabled）只约束自动触发的发布批次：自动
    批次的目标快照会经 ``release_target_snapshot_with_sync_execution_policy``
    固化顶层 ``sync_execution_policy`` 字段（项目策略×目标策略的合并结果）。
    用户手动一键同步创建的批次没有这个顶层字段，不应被该开关拦截。
    """

    if not isinstance(target.get("sync_execution_policy"), dict):
        return False
    execution_policy = target_execution_policy(target)
    return execution_policy is not None and not execution_policy["enabled"]


def native_manual_skip_scope_supported(issue_skip_scope: dict[str, Any] | None) -> bool:
    """Return whether a skip scope can narrow an approved native manual run.

    Native writes are structurally pinned by ``GEWU_NATIVE_APPROVAL``. A
    relationship-only skip narrows instance rows while leaving every approved
    object, attribute and relationship definition intact. Skipping an object
    or attribute would violate the approved object write contract, and unknown
    skip dimensions fail closed.
    """

    if issue_skip_scope is None:
        return True
    if not isinstance(issue_skip_scope, dict):
        return False
    return (
        not issue_skip_scope.get("classes")
        and not issue_skip_scope.get("class_attributes")
        and set(issue_skip_scope) <= {"classes", "relationships", "class_attributes"}
    )


def publication_target_run_id(release_batch_id: int, target: dict[str, Any]) -> str:
    """Return the single deterministic pipeline run id for one target."""

    target_type = str(target.get("target_type") or "").strip().lower()
    normalized_type = "m3" if target_type == "onn" else target_type or "target"
    target_id = (
        target.get("id")
        or target.get("target_id")
        or target.get("target_key")
        or "primary"
    )
    # Every target must have an isolated staging/checkpoint namespace.  MQL is
    # a target too; using one shared ``release-{batch}-mql`` id caused two MQL
    # targets in the same batch to overwrite each other's files and checkpoints.
    target_key = f"{normalized_type}:{target_id}"
    return f"release-{int(release_batch_id)}-{target_key}"


def build_pipeline_sync_scope(
    *,
    selected_classes: list[str] | None,
    class_row_limits: dict[str, int] | None,
    write_data: bool | None = None,
    include_related_classes: bool = True,
) -> dict[str, Any]:
    """构造管线作用域（唯一的构造点，避免各处漏字段）。

    ``write_data=False`` 是「数据库目标的结构收敛专用批次：一行都不写」的开关，**必须显式透传**：
    管线只在 ``pipeline.orchestrator.resolve_pipeline_scope`` 里检查这个键，一旦丢失，空选择会被
    当成**全量**。真机缺陷（2026-09-20）：196 的纯删除批次 `scope_config.write_data=false`，但管线
    仍重写了全部 9 个类（写入计数 1686 = 全部 scan 处理行数）。
    """

    scope: dict[str, Any] = {
        "selected_classes": list(selected_classes or []),
        "class_row_limits": dict(class_row_limits or {}),
        "include_related_classes": include_related_classes,
    }
    if write_data is False:
        scope["write_data"] = False
    return scope


async def execute_publication_target(
    *,
    plan: dict[str, Any],
    target: dict[str, Any],
    project_id: int,
    release_batch_id: int,
    control_runtime: PostgresRuntime,
    progress_callback: Callable[[int], None] | None = None,
    class_progress_callback: Callable[[list[dict[str, Any]]], Any] | None = None,
    llm_progress_callback: Callable[[dict[str, Any]], Any] | None = None,
    stage_callback: Callable[[dict[str, Any]], Any] | None = None,
    force_llm_structuring_refresh: bool = False,
    identity_conflict_policy: str = "block",
    selected_classes: list[str] | None = None,
    class_row_limits: dict[str, int] | None = None,
    write_data: bool | None = None,
    include_related_classes: bool = True,
    plan_prevalidated: bool = False,
    issue_skip_scope: dict[str, Any] | None = None,
    native_session=None,
) -> dict[str, Any]:
    require_target_ready(plan, publication_target_key(target))
    target_type = str(target.get("target_type") or "").strip().lower()
    if target_sync_disabled_for_auto_trigger(target):
        raise ValueError("目标同步策略已禁用，不能执行该发布目标")
    execution_policy = target_execution_policy(target)
    # 部分对象同步作用域对所有目标一致：
    # M3 / MySQL / PostgreSQL 等对象目标走统一管道，MQL 文件导出同样遵守。
    resolved_sync_scope = build_pipeline_sync_scope(
        selected_classes=selected_classes,
        class_row_limits=class_row_limits,
        write_data=write_data,
        include_related_classes=include_related_classes,
    )
    from app.identity_rebuild import assess_destination, complete_scope, record_full, record_initialized_scope
    from app.targets.destination import digest, physical_location
    if target_type in {"mql", "mql_file", "file"}:
        from app.identity_rebuild import rebuild_destination, require_initial_full
        key = rebuild_destination(plan, target)
        require_initial_full(control_runtime.connection, project_id, key, complete_scope(plan, resolved_sync_scope, issue_skip_scope))
        return await execute_mql_export(
            plan=plan,
            run_id=publication_target_run_id(release_batch_id, target),
            release_batch_id=release_batch_id,
            control_runtime=control_runtime,
            project_id=project_id,
            record_id=release_batch_id,
            progress_callback=progress_callback,
            class_progress_callback=class_progress_callback,
            llm_progress_callback=llm_progress_callback,
            stage_callback=stage_callback,
            force_llm_structuring_refresh=force_llm_structuring_refresh,
            identity_conflict_policy=identity_conflict_policy,
            sync_scope=resolved_sync_scope,
            plan_prevalidated=plan_prevalidated,
            issue_skip_scope=issue_skip_scope,
        )

    if target_type == "m3":
        sink_factory = lambda: M3Sink(
            target,
            concurrency=(execution_policy or {}).get("max_parallelism"),
            batch_rows=(execution_policy or {}).get("batch_size"),
        )
    else:
        if not target_plugin_registry.publishable(target_type):
            raise ValueError(target_plugin_registry.unavailable_reason(target_type))
        if target_type == "platform":
            if (not native_session or write_data is False or execution_policy
                    or not native_manual_skip_scope_supported(issue_skip_scope)):
                raise ValueError("原生目标仅支持单独授权的手动实例写入，且不能跳过已授权对象或属性")
            sink_factory = lambda: target_plugin_registry.build_sink(target, native_session=native_session)
        else:
            sink_factory = lambda: target_plugin_registry.build_sink(target)

    # 源读连接池大小由主服务性能调度动态下发（每次执行新建池，即时生效）。
    from app.runtime_config import get_int as _runtime_get_int

    source_pool = PostgresSourcePool(
        settings.DATA_SYNC_SOURCE_DATABASE_URL,
        max_size=_runtime_get_int("data_sync_source_database_pool_size"),
    )
    repository = PipelineStageRepository(control_runtime.connection)
    reader = PostgresSourceReader(source_pool.connection)
    reader_registry = build_source_reader_registry(
        postgres_reader=reader,
        project_id=project_id,
        plan=plan,
        release_batch_id=release_batch_id,
    )
    sink = LeaseGuardedSink(sink_factory(), control_runtime.connection)
    configured_batch_size = (execution_policy or {}).get("batch_size")
    requested_sink_batch_size = (
        int(getattr(sink, "batch_rows", 500))
        * int(getattr(sink, "concurrency", 1))
        if target_type == "m3"
        else int(configured_batch_size)
        if configured_batch_size is not None
        else int(getattr(sink, "batch_rows", 500))
        * int(getattr(sink, "concurrency", 1))
    )
    sink_batch_size = min(
        max(1, requested_sink_batch_size),
        _DEFAULT_SINK_MAX_BATCH_ROWS,
    )
    source_batch_max_bytes = max(
        32 * 1024 * 1024,
        int(getattr(settings, "DATA_SYNC_RELEASE_SOURCE_BATCH_MAX_BYTES", 64 * 1024 * 1024)),
    )
    orchestrator = PipelineOrchestrator(
        repository=repository,
        source_reader_factory=reader_registry.create,
        # 源批次大小可配置（默认 1000）：多表关系 fan-out 大时调小，单批关系上下文
        # 体积随之下降（配合 data-sync 的自动拆批重试，避免被单批预算卡死）。
        source_batch_size=1_000,
        source_batch_max_bytes=source_batch_max_bytes,
        sink_batch_size=sink_batch_size,
        # Reuse the pinned plan for both single-scan microbatches and closed-scope writes.
        stream_objects=target_type != "platform" and bool(settings.DATA_SYNC_STREAMING_OBJECT_FLUSH),
        stream_sealed_scopes=target_type != "platform" and bool(settings.DATA_SYNC_STREAMING_OBJECT_FLUSH),
        verify_source_window=verify_source_window if settings.DATA_SYNC_CONTEXT_MODE == 'host' else None,
        reconcile_target_relations=target_type == 'postgresql',
        llm_runner=build_llm_structuring_runner(control_runtime.connection),
        lookup_resolver=_build_lookup_resolver(source_pool, project_id, reader_registry=reader_registry, source_scans=plan.get("sources") or []),
    )
    try:
        from app.reference_rechecks import recording_scope, wait_for_target
        target_id = int(target.get("id") or target.get("target_id") or 0)
        from app.release_execution import assert_current_release_lease
        from app.onn_jobs import assert_lease

        def check_waiting_owner():
            assert_lease(control_runtime.connection)
            assert_current_release_lease(control_runtime.connection)

        location = physical_location(target, (plan.get("ontology") or {}).get("publish_namespace")
                                     or (plan.get("ontology") or {}).get("namespace"))
        async with wait_for_target(
            control_runtime.connection, project_id, target_id,
            batch_id=release_batch_id, stage_callback=stage_callback,
            check_active=check_waiting_owner,
            physical_key=digest(location) if location else None,
        ):
            with recording_scope(control_runtime.connection, project_id, target_id, plan, target):
                rebuild_key, admission = await assess_destination(control_runtime.connection, project_id,
                    plan, target, resolved_sync_scope, skips=issue_skip_scope, reserve_batch=release_batch_id,
                    check_required_fields=True)
                is_full_rebuild = bool(rebuild_key) and complete_scope(plan, resolved_sync_scope, issue_skip_scope)
                reservation = None
                if write_data is not False and release_batch_id and target.get('id'):
                    with control_runtime.connection() as conn:
                        reservation = begin_scope_write(conn, project_id, release_batch_id, target, plan)
                result = await orchestrator.execute(
                    plan=plan,
                    run_id=publication_target_run_id(release_batch_id, target),
                    release_batch_id=release_batch_id,
                    sink=sink,
                    progress_callback=progress_callback,
                    class_progress_callback=class_progress_callback,
                    llm_progress_callback=llm_progress_callback,
                    stage_callback=stage_callback,
                    force_llm_structuring_refresh=force_llm_structuring_refresh,
                    identity_conflict_policy=identity_conflict_policy,
                    sync_scope=resolved_sync_scope,
                    plan_prevalidated=plan_prevalidated,
                    issue_skip_scope=issue_skip_scope,
                )
                record_initialized_scope(control_runtime.connection, release_batch_id, admission, result)
                record_full(control_runtime.connection, release_batch_id, rebuild_key, is_full_rebuild, result, plan=plan)
                if reservation:
                    with control_runtime.connection() as conn:
                        finish_scope_write(conn, reservation, plan, result, skip_scope=issue_skip_scope or {},
                                           class_limits=class_row_limits or {})
                return result
    finally:
        source_pool.close()


__all__ = [
    "cleanup_mql_export",
    "execute_publication_target",
    "publication_target_run_id",
    "target_execution_policy",
    "target_sync_disabled_for_auto_trigger",
]


class CollectingTargetSink:
    """只收集对象 id、不写任何目标的 no-op sink（行级影响预览专用）。

    复用整条 IR（读源 → 映射 → 渲染身份），所以收集到的 id 与真实写入目标的 id
    **完全同源**；因为不落地，也不会污染目标库或暂存表。只保留 id（不保留 values），
    内存约 40B/行，并带上限。
    """

    durable_across_process_restarts = False

    # 影响预览只收集 id、不写目标：不能走"边读边写"的流式对象直写。
    supports_incremental_objects = False

    def __init__(self, *, class_names: set[str] | None = None, object_limit: int = 200000) -> None:
        self.target_key = "preview:collect"
        self.capabilities = {
            "incremental": True,
            "upsert": True,
            "delete": True,
            "tombstone": True,
            "ddl": "review",
            "transactions": False,
            "idempotency": True,
            "checkpoint": False,
        }
        self.class_names = {str(name) for name in (class_names or set()) if str(name).strip()}
        self.object_limit = max(1, int(object_limit))
        self.object_ids: dict[str, list[str]] = {}
        self._seen: set[tuple[str, str]] = set()
        self.object_count = 0
        self.relation_count = 0
        self.truncated = False

    async def open(self, context: PipelineRunContext) -> None:
        self.context = context

    async def write_objects(self, records: Sequence[dict[str, Any]]) -> None:
        for record in records:
            if self.truncated:
                return
            name = str(record.get("class_name") or "").strip()
            object_id = str(record.get("object_id") or "").strip()
            if not name or not object_id:
                continue
            if self.class_names and name not in self.class_names:
                continue
            key = (name, object_id)
            if key in self._seen:
                continue
            if self.object_count >= self.object_limit:
                self.truncated = True
                return
            self._seen.add(key)
            self.object_ids.setdefault(name, []).append(object_id)
            self.object_count += 1

    async def write_relations(self, records: Sequence[dict[str, Any]]) -> None:
        self.relation_count += len(records)

    async def delete_objects(self, records: Sequence[dict[str, Any]]) -> None:
        return None

    async def tombstone_objects(self, records: Sequence[dict[str, Any]]) -> None:
        return None

    async def finish(self) -> dict[str, Any]:
        return {
            "status": "completed",
            "object_count": self.object_count,
            "relation_count": self.relation_count,
        }

    async def abort(self, error: BaseException) -> None:
        return None


async def collect_plan_object_ids(
    *,
    plan: dict[str, Any],
    project_id: int,
    control_runtime: PostgresRuntime,
    class_names: set[str] | None = None,
    selected_classes: list[str] | None = None,
    class_row_limits: dict[str, int] | None = None,
    write_data: bool | None = None,
    include_related_classes: bool = True,
    identity_conflict_policy: str = "exclude_conflicting_objects",
    object_limit: int = 200000,
) -> dict[str, Any]:
    """只读跑一遍 staging + 映射（**不写任何目标**），返回各对象类的对象 id。

    临时 ``pipeline_runs`` 行在 finally 里删掉（级联清掉分片/暂存行），不留痕。
    """
    from uuid import uuid4

    from app.runtime_config import get_int as _runtime_get_int

    source_pool = PostgresSourcePool(
        settings.DATA_SYNC_SOURCE_DATABASE_URL,
        max_size=_runtime_get_int("data_sync_source_database_pool_size"),
    )
    repository = PipelineStageRepository(control_runtime.connection)
    reader = PostgresSourceReader(source_pool.connection)
    reader_registry = build_source_reader_registry(
        postgres_reader=reader,
        project_id=project_id,
        plan=plan,
        release_batch_id=None,
    )
    sink = CollectingTargetSink(class_names=class_names, object_limit=object_limit)
    orchestrator = PipelineOrchestrator(
        repository=repository,
        source_reader_factory=reader_registry.create,
        sink_batch_size=_DEFAULT_SINK_MAX_BATCH_ROWS,
        llm_runner=build_llm_structuring_runner(control_runtime.connection),
        lookup_resolver=_build_lookup_resolver(source_pool, project_id, reader_registry=reader_registry, source_scans=plan.get("sources") or []),
    )
    run_id = f"preview-{uuid4().hex[:12]}"
    repository.create_run(
        run_id=run_id,
        project_id=int(project_id),
        release_batch_id=None,
        plan_id=str(plan.get("plan_id") or ""),
        plan_checksum=str(plan.get("plan_checksum") or ""),
    )
    try:
        await orchestrator.execute(
            plan=plan,
            run_id=run_id,
            release_batch_id=None,
            sink=sink,
            identity_conflict_policy=identity_conflict_policy,
            sync_scope=build_pipeline_sync_scope(
                selected_classes=selected_classes,
                class_row_limits=class_row_limits,
                write_data=write_data,
                include_related_classes=include_related_classes,
            ),
        )
    finally:
        try:
            repository.discard_staged_records(run_id=run_id)
        except Exception:
            pass
        try:
            with control_runtime.connection() as connection:
                connection.execute("delete from pipeline_runs where run_id=?", (run_id,))
        except Exception:
            pass
        source_pool.close()
    return {
        "object_ids": sink.object_ids,
        "object_count": sink.object_count,
        "relation_count": sink.relation_count,
        "truncated": sink.truncated,
    }
