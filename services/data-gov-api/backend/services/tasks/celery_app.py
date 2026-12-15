"""Celery 应用初始化（Phase C / PC-02）"""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
from typing import Optional

from app.config import settings
from app.log_config import get_logger, setup_logging as configure_application_logging
from app.logging_context import bind_log_context
from app.runtime_bootstrap import ensure_windows_selector_event_loop_policy

try:
    from celery import Celery
    from celery.signals import setup_logging as celery_setup_logging
    from celery.signals import worker_init, worker_ready, worker_shutdown
except Exception:  # pragma: no cover - 仅在未安装 celery 时触发
    Celery = None  # type: ignore[assignment]
    celery_setup_logging = None  # type: ignore[assignment]
    worker_init = None  # type: ignore[assignment]
    worker_ready = None  # type: ignore[assignment]
    worker_shutdown = None  # type: ignore[assignment]


logger = get_logger(__name__)
WORKER_HEARTBEAT_PREFIX = "datagov:ai-worker:heartbeat"
# 数据管道常驻形态（2026-10-08 合并）：一个进程消费文件接入/行物化/质量画像
# 三个队列。历史的单队列角色继续受支持，便于现场按资源把某个队列拆回独立
# Worker，不需要改代码。
DATA_WORKER_ROLE = "data-worker"
FILE_ROW_WORKER_ROLE = "file-row-worker"
QUALITY_PROFILE_WORKER_ROLE = "quality-profile-worker"
FILE_ONBOARDING_WORKER_ROLE = "file-onboarding-worker"
_DATA_WORKER_ROLES = frozenset(
    {
        DATA_WORKER_ROLE,
        FILE_ROW_WORKER_ROLE,
        QUALITY_PROFILE_WORKER_ROLE,
        FILE_ONBOARDING_WORKER_ROLE,
    }
)
# {(worker_id, queue_name): (thread, stop_event)}；一个进程可服务多个队列。
_worker_heartbeat_states: dict[tuple[str, str], tuple[threading.Thread, threading.Event]] = {}
_runtime_state_schema_ready = False


def _worker_service_role() -> str:
    return str(os.getenv("SERVICE_ROLE") or "").strip().lower()


def _is_file_row_worker() -> bool:
    """Return whether this process only consumes the file-row queue.

    File-row materialization deliberately has no dependency on the AI runtime
    schema or managed-model encryption key.  Read the role at call time so
    health checks and tests observe the same deployment environment as the
    worker process.
    """
    return _worker_service_role() == FILE_ROW_WORKER_ROLE


def _is_file_onboarding_worker() -> bool:
    return _worker_service_role() == FILE_ONBOARDING_WORKER_ROLE


def _is_data_worker() -> bool:
    """Workers that run deterministic data pipelines (no AI runtime schema)."""
    return _worker_service_role() in _DATA_WORKER_ROLES


def _data_worker_queues() -> list[str]:
    """Return the queues this data-pipeline worker process consumes.

    `data-worker` 合并了文件接入、行物化、质量画像三个队列；显式的
    `DATA_WORKER_QUEUES` 优先，便于现场把某个队列拆回独立 Worker 或调整
    队列名。每个返回的队列都必须有心跳，否则 API 侧会判定该队列无人消费
    （文件行物化是硬失败，不做进程内回退）。
    """
    declared = str(getattr(settings, "DATA_WORKER_QUEUES", "") or "").strip()
    if declared:
        queues = [item.strip() for item in declared.split(",") if item.strip()]
        if queues:
            return list(dict.fromkeys(queues))
    role = _worker_service_role()
    if role == FILE_ROW_WORKER_ROLE:
        return [settings.FILE_ROW_MATERIALIZATION_QUEUE]
    if role == FILE_ONBOARDING_WORKER_ROLE:
        return [settings.FILE_ONBOARDING_QUEUE]
    if role == QUALITY_PROFILE_WORKER_ROLE:
        return [settings.QUALITY_PROFILE_QUEUE]
    if role == DATA_WORKER_ROLE:
        return [
            settings.FILE_ONBOARDING_QUEUE,
            settings.FILE_ROW_MATERIALIZATION_QUEUE,
            settings.QUALITY_PROFILE_QUEUE,
        ]
    return [settings.QUALITY_PROFILE_QUEUE]


def _resolve_broker_url() -> str:
    # 中文注释：优先使用显式 CELERY_BROKER_URL，没有则回退 REDIS_URL
    return settings.CELERY_BROKER_URL or settings.REDIS_URL


def _resolve_result_backend() -> str:
    # 中文注释：优先使用显式 CELERY_RESULT_BACKEND，没有则回退 REDIS_URL
    return settings.CELERY_RESULT_BACKEND or settings.REDIS_URL


def _get_redis_client():
    import redis

    return redis.Redis.from_url(_resolve_broker_url(), decode_responses=True)


def _worker_heartbeat_key(*, worker_id: str, queue_name: str) -> str:
    return f"{WORKER_HEARTBEAT_PREFIX}:{queue_name}:{worker_id}"


def write_worker_heartbeat(
    redis_client,
    *,
    worker_id: str,
    queue_name: str,
    ttl_seconds: int = 30,
    concurrency: int = 1,
) -> None:
    redis_client.set(
        _worker_heartbeat_key(worker_id=worker_id, queue_name=queue_name),
        json.dumps(
            {"concurrency": max(int(concurrency or 1), 1)},
            separators=(",", ":"),
        ),
        ex=max(int(ttl_seconds), 3),
    )


def get_active_worker_registrations(queue_name: Optional[str] = None) -> list[dict[str, object]]:
    """Return live worker identities and execution slots from TTL heartbeats."""
    target_queue = str(queue_name or settings.CELERY_TASK_DEFAULT_QUEUE).strip()
    client = _get_redis_client()
    client.ping()
    prefix = f"{WORKER_HEARTBEAT_PREFIX}:{target_queue}:"
    registrations: list[dict[str, object]] = []
    for raw_key in client.scan_iter(match=f"{prefix}*"):
        key = raw_key.decode("utf-8") if isinstance(raw_key, bytes) else str(raw_key)
        if not key.startswith(prefix):
            continue
        worker_id = key[len(prefix):]
        concurrency = 1
        try:
            raw_value = client.get(raw_key)
            if isinstance(raw_value, bytes):
                raw_value = raw_value.decode("utf-8")
            payload = json.loads(str(raw_value or ""))
            if isinstance(payload, dict):
                concurrency = max(int(payload.get("concurrency") or 1), 1)
        except (TypeError, ValueError, json.JSONDecodeError):
            # Heartbeats from an older worker stored the literal value "1".
            concurrency = 1
        registrations.append({"worker_id": worker_id, "concurrency": concurrency})
    return sorted(registrations, key=lambda item: str(item["worker_id"]))


def get_active_worker_ids(queue_name: Optional[str] = None) -> list[str]:
    """Return live workers for compatibility with existing readiness callers."""
    return [
        str(item["worker_id"])
        for item in get_active_worker_registrations(queue_name)
    ]


def get_all_worker_registrations() -> list[dict[str, object]]:
    """Observe every queue without changing the default readiness queue."""
    client = _get_redis_client()
    client.ping()
    prefix = f"{WORKER_HEARTBEAT_PREFIX}:"
    registrations = []
    for raw_key in client.scan_iter(match=f"{prefix}*"):
        key = raw_key.decode("utf-8") if isinstance(raw_key, bytes) else str(raw_key)
        if not key.startswith(prefix):
            continue
        queue, separator, worker_id = key[len(prefix):].partition(":")
        if not separator or not queue or not worker_id:
            continue
        raw_value = client.get(raw_key)
        if raw_value is None:  # The heartbeat may expire during SCAN.
            continue
        try:
            value = json.loads(raw_value)
            concurrency = max(int(value.get("concurrency") or 1), 1) if isinstance(value, dict) else 1
        except (TypeError, ValueError):
            concurrency = 1
        registrations.append({"worker_id": worker_id, "queue": queue, "concurrency": concurrency})
    return sorted(registrations, key=lambda item: (str(item["queue"]), str(item["worker_id"])))


def is_celery_runtime_available(queue_name: Optional[str] = None) -> bool:
    """Check package, broker and a live worker consuming the target queue."""
    if Celery is None:
        return False
    try:
        return bool(get_active_worker_ids(queue_name))
    except Exception:
        logger.warning("Unable to read AI worker heartbeat", exc_info=True)
        return False


def are_ai_runtime_dependencies_available() -> bool:
    """Verify dependencies required before a worker advertises AI readiness."""
    try:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver  # noqa: F401
    except (ImportError, ModuleNotFoundError):
        logger.error(
            "AI worker runtime dependency is unavailable: langgraph-checkpoint-postgres",
            exc_info=True,
        )
        return False
    return True


def is_ai_runtime_worker_configuration_available() -> bool:
    """Require the shared secret used to decrypt managed model credentials."""
    if not str(settings.ENCRYPTION_KEY or "").strip():
        logger.error("AI worker configuration is unavailable: ENCRYPTION_KEY is missing")
        return False
    return True


def is_celery_worker_ready(queue_name: Optional[str] = None) -> bool:
    """Check the prerequisites for the queue(s) served by this worker role."""
    if _is_data_worker():
        target_queues = [queue_name] if queue_name else _data_worker_queues()
        return all(is_celery_runtime_available(item) for item in target_queues)
    return (
        are_ai_runtime_dependencies_available()
        and is_ai_runtime_worker_configuration_available()
        and is_celery_runtime_available(queue_name)
    )


def _is_scheduled_control_worker() -> bool:
    return str(settings.CELERY_TASK_DEFAULT_QUEUE or "").strip() == str(
        settings.SCHEDULED_TASK_CONTROL_QUEUE or "datagov-control"
    ).strip()


def _heartbeat_loop(
    stop_event: threading.Event,
    *,
    worker_id: str,
    queue_name: str,
    interval_seconds: int,
    ttl_seconds: int,
    concurrency: int,
) -> None:
    client = _get_redis_client()
    while not stop_event.is_set():
        try:
            write_worker_heartbeat(
                client,
                worker_id=worker_id,
                queue_name=queue_name,
                ttl_seconds=ttl_seconds,
                concurrency=concurrency,
            )
        except Exception:
            logger.exception("Failed to renew AI worker heartbeat")
        stop_event.wait(max(interval_seconds, 1))


def start_worker_heartbeat(
    *,
    worker_id: Optional[str] = None,
    queue_name: Optional[str] = None,
    queue_names: Optional[list[str]] = None,
    interval_seconds: Optional[int] = None,
    ttl_seconds: Optional[int] = None,
    concurrency: Optional[int] = None,
) -> None:
    """Start one daemon heartbeat thread per served queue.

    `data-worker` 一个进程消费多个队列，每个队列必须有独立心跳键：调用方
    （例如 `enqueue_file_row_materialization`）用 `is_celery_runtime_available
    (queue)` 判断该队列有没有活跃消费者，缺心跳会直接拒绝投递。
    """
    targets = [str(item).strip() for item in (queue_names or []) if str(item).strip()]
    if not targets:
        targets = [str(queue_name or settings.CELERY_TASK_DEFAULT_QUEUE).strip()]
    identity = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    interval = int(interval_seconds or settings.AI_RUNTIME_WORKER_HEARTBEAT_INTERVAL_SECONDS)
    ttl = int(ttl_seconds or settings.AI_RUNTIME_WORKER_HEARTBEAT_TTL_SECONDS)
    worker_concurrency = max(
        int(concurrency or settings.CELERY_WORKER_CONCURRENCY or 1),
        1,
    )
    for target_queue in dict.fromkeys(targets):
        state_key = (identity, target_queue)
        existing = _worker_heartbeat_states.get(state_key)
        if existing is not None and existing[0].is_alive():
            continue
        stop_event = threading.Event()
        thread = threading.Thread(
            target=_heartbeat_loop,
            kwargs={
                "stop_event": stop_event,
                "worker_id": identity,
                "queue_name": target_queue,
                "interval_seconds": interval,
                "ttl_seconds": ttl,
                "concurrency": worker_concurrency,
            },
            name=f"ai-worker-heartbeat:{target_queue}",
            daemon=True,
        )
        _worker_heartbeat_states[state_key] = (thread, stop_event)
        thread.start()


def stop_worker_heartbeat() -> None:
    for (worker_id, queue_name), (thread, stop_event) in list(
        _worker_heartbeat_states.items()
    ):
        stop_event.set()
        thread.join(timeout=2)
        try:
            _get_redis_client().delete(
                _worker_heartbeat_key(worker_id=worker_id, queue_name=queue_name)
            )
        except Exception:
            logger.warning("Unable to remove AI worker heartbeat", exc_info=True)
    _worker_heartbeat_states.clear()


def _create_celery_app() -> Optional["Celery"]:
    if Celery is None:
        return None

    app = Celery(
        "datagov_tasks",
        broker=_resolve_broker_url(),
        backend=_resolve_result_backend(),
        include=[
            "services.tasks.tasks",
            "services.ontology_package.import_run_tasks",
            "services.tasks.relationship_validation_tasks",
            "services.tasks.source_row_export_tasks",
            "services.tasks.joint_preparation_tasks",
        ],
    )
    app.conf.update(
        task_default_queue=settings.CELERY_TASK_DEFAULT_QUEUE,
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        worker_hijack_root_logger=False,
        worker_prefetch_multiplier=1,
        worker_max_tasks_per_child=max(
            int(settings.CELERY_WORKER_MAX_TASKS_PER_CHILD),
            1,
        ),
        task_track_started=True,
        task_acks_late=False,
        task_reject_on_worker_lost=False,
        broker_connection_retry_on_startup=True,
        task_routes={
            "datagov.datasource.prepare_joint_extraction": {"queue": settings.FILE_ROW_MATERIALIZATION_QUEUE},
            "datagov.datasource.recover_joint_extractions": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            "datagov.ontology.relationship.validate_after_write": {
                "queue": settings.QUALITY_PROFILE_QUEUE,
            },
            "datagov.ontology.refresh_workbench_checks": {
                "queue": settings.QUALITY_PROFILE_QUEUE,
            },
            "datagov.scheduled_tasks.dispatch_due": {
                "queue": settings.SCHEDULED_TASK_CONTROL_QUEUE,
            },
            "datagov.api_source_sync.dispatch_due": {
                "queue": settings.SCHEDULED_TASK_CONTROL_QUEUE,
            },
            "datagov.source_change.sync_due": {
                "queue": settings.SCHEDULED_TASK_CONTROL_QUEUE,
            },
            "datagov.scheduled_tasks.execute_run": {
                "queue": settings.SCHEDULED_TASK_EXECUTION_QUEUE,
            },
            "datagov.ai_runtime.execute_harness": {
                "queue": settings.SCHEDULED_TASK_EXECUTION_QUEUE,
            },
            "datagov.quality.run_assessment": {
                "queue": settings.QUALITY_PROFILE_QUEUE,
            },
            "datagov.quality.summarize": {
                "queue": settings.QUALITY_PROFILE_QUEUE,
            },
            "datagov.file_onboarding.run_job": {
                "queue": settings.FILE_ONBOARDING_QUEUE,
            },
            # 发布校验失联收敛：轻量，跟调度类任务一起放控制队列
            "datagov.ontology.release_validation.reconcile": {
                "queue": settings.SCHEDULED_TASK_CONTROL_QUEUE,
            },
        },
        beat_schedule={
            "recover-joint-preparations": {
                "task": "datagov.datasource.recover_joint_extractions", "schedule": 60.0,
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE, "expires": 60},
            },
            "recover-relationship-validation-jobs": {
                "task": "datagov.ontology.relationship.recover_validation_jobs",
                "schedule": 30.0,
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE, "expires": 30},
            },
            "scan-project-compatibility": {
                "task": "datagov.project_compatibility.scan",
                "schedule": 15.0,
                "options": {"queue": settings.QUALITY_PROFILE_QUEUE, "expires": 30},
            },
            "reconcile-ontology-import-runs": {
                "task": "datagov.ontology.package.reconcile_import_runs",
                "schedule": 15.0,
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            },
            "dispatch-api-source-sync-policies": {
                "task": "datagov.api_source_sync.dispatch_due",
                "schedule": 60.0,
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            },
            "scan-scheduled-source-changes": {
                "task": "datagov.source_change.scan_due",
                "schedule": 60.0,
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            },
            "ensure-source-change-cursor-polling": {
                "task": "datagov.source_change.poll_due",
                "schedule": 60.0,
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            },
            "dispatch-scheduled-source-change-sync": {
                "task": "datagov.source_change.sync_due",
                "schedule": 60.0,
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            },
            "dispatch-project-scheduled-ai-tasks": {
                "task": "datagov.scheduled_tasks.dispatch_due",
                "schedule": float(settings.SCHEDULED_TASK_DISPATCH_INTERVAL_SECONDS),
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            },
            "reconcile-stale-release-validations": {
                "task": "datagov.ontology.release_validation.reconcile",
                "schedule": float(
                    settings.RELEASE_VALIDATION_RECOVERY_INTERVAL_SECONDS
                ),
                "options": {"queue": settings.SCHEDULED_TASK_CONTROL_QUEUE},
            },
        },
        task_soft_time_limit=(
            max(int(settings.AI_RUNTIME_RUN_TIMEOUT_SECONDS), 1)
            + max(int(settings.CELERY_TASK_TERMINATION_GRACE_SECONDS), 1)
        ),
        task_time_limit=(
            max(int(settings.AI_RUNTIME_RUN_TIMEOUT_SECONDS), 1)
            + 2 * max(int(settings.CELERY_TASK_TERMINATION_GRACE_SECONDS), 1)
        ),
    )
    return app


celery_app = _create_celery_app()


if celery_setup_logging is not None:
    @celery_setup_logging.connect
    def _configure_worker_logging(**_kwargs) -> None:
        configure_application_logging(force=True)


def _bootstrap_ai_runtime_schema_for_worker() -> None:
    ensure_windows_selector_event_loop_policy()
    from services.ai_runtime.runtime_store import bootstrap_langgraph_runtime_schema
    from services.tasks.worker_loop import (
        dispose_engine_pool_on_worker_loop,
        run_on_worker_loop,
    )

    # 走常驻循环而不是 asyncio.run：后者会留下绑定在已关闭循环上的 DB 连接，
    # 被 fork 出来的子进程继承后第一个任务就报 "attached to a different loop"。
    run_on_worker_loop(bootstrap_langgraph_runtime_schema())
    dispose_engine_pool_on_worker_loop()


def _reconcile_restarted_worker_runs(worker_id: str) -> int:
    from services.ai_runtime.trace_watchdog import reconcile_restarted_worker
    from services.tasks.worker_loop import (
        dispose_engine_pool_on_worker_loop,
        run_on_worker_loop,
    )

    try:
        closed = run_on_worker_loop(reconcile_restarted_worker(worker_id))
    finally:
        # 这一句是 2026-09-13 发布校验卡死事故的直接修复点：启动期在临时循环里
        # 查过库的连接必须释放，否则之后 fork 的子进程会继承这个跨循环连接池。
        dispose_engine_pool_on_worker_loop()
    return len(closed)


def _worker_execution_slots(sender: object) -> int:
    pool = getattr(sender, "pool", None)
    for candidate in (
        getattr(pool, "num_processes", None),
        getattr(sender, "concurrency", None),
        settings.CELERY_WORKER_CONCURRENCY,
    ):
        try:
            if int(candidate or 0) > 0:
                return int(candidate)
        except (TypeError, ValueError):
            continue
    return 1


if worker_init is not None:
    @worker_init.connect
    def _on_worker_init(**_kwargs) -> None:
        global _runtime_state_schema_ready
        if _is_scheduled_control_worker():
            _runtime_state_schema_ready = True
            return
        _runtime_state_schema_ready = False
        if _is_data_worker():
            # This worker imports persisted file rows only.  It must remain
            # startable when the optional LangGraph/AI dependencies are not
            # installed in an otherwise healthy offline deployment.
            _runtime_state_schema_ready = True
            return
        if not are_ai_runtime_dependencies_available():
            logger.error("AI worker startup aborted because runtime dependencies are missing")
            raise SystemExit(1)
        try:
            _bootstrap_ai_runtime_schema_for_worker()
        except Exception as exc:
            logger.exception("AI worker startup aborted because runtime schema bootstrap failed")
            raise SystemExit(1) from exc
        _runtime_state_schema_ready = True


if worker_ready is not None:
    @worker_ready.connect
    def _on_worker_ready(sender=None, **_kwargs) -> None:
        hostname = str(getattr(sender, "hostname", "") or "").strip()
        execution_slots = _worker_execution_slots(sender)
        if _is_scheduled_control_worker():
            start_worker_heartbeat(
                worker_id=hostname or None,
                queue_name=settings.SCHEDULED_TASK_CONTROL_QUEUE,
                concurrency=execution_slots,
            )
            logger.info(
                "scheduled_control_worker_ready queue=%s execution_slots=%s",
                settings.SCHEDULED_TASK_CONTROL_QUEUE,
                execution_slots,
            )
            return
        if _is_data_worker():
            queue_names = _data_worker_queues()
            start_worker_heartbeat(
                worker_id=hostname or None,
                queue_names=queue_names,
                concurrency=execution_slots,
            )
            # 合并成一个进程池后，重任务族的上限之和必须小于池子，否则快路径没有槽位。
            from services.tasks.queue_admission import data_worker_capacity_warning

            capacity_warning = data_worker_capacity_warning()
            if capacity_warning:
                logger.warning("data_worker_capacity_misconfigured %s", capacity_warning)
            logger.info(
                "data_worker_ready role=%s queues=%s execution_slots=%s",
                os.getenv("SERVICE_ROLE") or "data-worker",
                ",".join(queue_names),
                execution_slots,
            )
            return
        if (
            not _runtime_state_schema_ready
            or not are_ai_runtime_dependencies_available()
            or not is_ai_runtime_worker_configuration_available()
        ):
            logger.error("AI worker heartbeat was not started because runtime prerequisites are missing")
            return
        try:
            closed_runs = _reconcile_restarted_worker_runs(hostname)
            if closed_runs:
                logger.warning(
                    "ai_worker_restart_reconciled worker_id=%s abandoned_runs=%s",
                    hostname,
                    closed_runs,
                )
        except Exception:
            logger.exception(
                "Unable to reconcile runs abandoned by restarted Worker %s",
                hostname,
            )
        start_worker_heartbeat(
            worker_id=hostname or None,
            concurrency=execution_slots,
        )
        with bind_log_context(worker_id=hostname or None):
            logger.info(
                "ai_worker_ready queue=%s pool=%s execution_slots=%s "
                "heartbeat_interval_seconds=%s heartbeat_ttl_seconds=%s",
                settings.CELERY_TASK_DEFAULT_QUEUE,
                settings.CELERY_WORKER_POOL,
                execution_slots,
                settings.AI_RUNTIME_WORKER_HEARTBEAT_INTERVAL_SECONDS,
                settings.AI_RUNTIME_WORKER_HEARTBEAT_TTL_SECONDS,
            )


if worker_shutdown is not None:
    @worker_shutdown.connect
    def _on_worker_shutdown(sender=None, **_kwargs) -> None:
        hostname = str(getattr(sender, "hostname", "") or "").strip()
        with bind_log_context(worker_id=hostname or None):
            logger.info("ai_worker_shutdown queue=%s", settings.CELERY_TASK_DEFAULT_QUEUE)
        stop_worker_heartbeat()
