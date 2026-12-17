"""CDC 增量同步服务"""
from typing import Dict, List, Optional, Any, Callable, Mapping, Tuple
from dataclasses import dataclass, field
from enum import Enum
from datetime import date, datetime, timedelta
from decimal import Decimal
import asyncio
import copy
import json
import hashlib
import time

from app.log_config import get_logger
from services.events.redis_streams import redis_stream_service

logger = get_logger(__name__)


class CDCStatus(str, Enum):
    """CDC 状态"""
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"


class CDCEventType(str, Enum):
    """CDC 事件类型"""
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"


@dataclass
class CDCEvent:
    """CDC 事件"""
    event_id: str
    table_name: str
    event_type: CDCEventType
    timestamp: datetime
    
    # 数据
    before: Optional[Dict[str, Any]] = None
    after: Optional[Dict[str, Any]] = None
    
    # 元数据
    source: str = ""
    transaction_id: Optional[str] = None
    source_position: Dict[str, Any] = field(default_factory=dict)
    
    # 处理状态
    processed: bool = False
    processed_at: Optional[datetime] = None
    error: Optional[str] = None


@dataclass
class CDCConfig:
    """CDC 配置"""
    datasource_id: int

    # 数据源类型（mysql/postgresql/oracle/sqlserver 等），用于 SQL 方言
    connector_type: str = ""

    # 监控配置
    tables: List[str] = field(default_factory=list)  # 空表示所有表
    include_columns: Optional[List[str]] = None
    exclude_columns: List[str] = field(default_factory=lambda: ["_last_modified", "_version"])

    # 增量配置
    mode: str = "cursor"
    watermark_field: Optional[str] = None
    stable_key_fields: List[str] = field(default_factory=list)
    polling_interval_seconds: int = 10
    batch_size: int = 1000

    # 原生 CDC（mode=native）配置：位置型检查点 + 读取器专用连接参数。
    native_position: Dict[str, Any] = field(default_factory=dict)
    native_slot_name: Optional[str] = None
    native_publication_name: Optional[str] = None
    native_server_id: Optional[int] = None
    native_max_batch_events: int = 1000
    native_flush_seconds: float = 1.0
    # DDL 结构变更触发 schema 重拉的防抖窗口（秒）。一次迁移可能连发多条
    # ALTER，把它们合并成一次 schema 重拉，避免对同一数据源并发/重复扫描。
    native_ddl_debounce_seconds: float = 5.0

    # Cursor replay/deletion safety.  ``overlap_seconds`` deliberately
    # re-reads a small window because a source may commit rows with the same
    # watermark or a clock that lags the checkpoint.  Row hashes make the
    # replay idempotent.
    overlap_seconds: int = 300
    safety_delay_seconds: int = 0
    delete_mode: str = "block"  # block|ignore|review|tombstone|auto_apply
    delete_confirmations: int = 2
    delete_max_count: int = 1000
    delete_max_ratio: float = 20
    require_stable_identity: bool = True
    # Optional connector capability report.  Missing fields are inferred from
    # the explicit stable-key configuration; an explicit false always blocks.
    capabilities: Dict[str, Any] = field(default_factory=dict)
    # A full identity inventory is bounded for operational safety.  A scan
    # that reaches this limit is incomplete and therefore cannot delete.
    inventory_page_size: int = 1000
    inventory_max_rows: int = 100000

    # 过滤配置
    filter_conditions: Dict[str, str] = field(default_factory=dict)

    # 回调
    event_callback: Optional[Callable] = None
    on_incremental_sync: Optional[Callable] = None  # 触发增量同步的回调，由外部注入
    on_checkpoint: Optional[Callable] = None  # 检查点提交后的持久化回调


@dataclass
class CDCProgress:
    """CDC 进度"""
    status: CDCStatus
    last_sync_time: Optional[datetime]
    last_event_time: Optional[datetime]
    events_processed: int
    events_pending: int
    errors_count: int
    current_lsn: Optional[str] = None


def should_advance_checkpoint(events: List[CDCEvent]) -> bool:
    """A source checkpoint advances only after every event is acknowledged."""
    return bool(events) and all(bool(event.processed) and not event.error for event in events)


def _canonical_row_hash(row: Mapping[str, Any]) -> str:
    """Return a deterministic hash that is stable across connector drivers."""
    return hashlib.sha256(
        json.dumps(dict(row or {}), ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _json_safe_value(value: Any) -> Any:
    """Convert connector-native values into PostgreSQL/Redis JSON values."""
    if isinstance(value, Mapping):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe_value(item) for item in value]
    if isinstance(value, Decimal):
        # Preserve decimal scale and avoid silently changing monetary values.
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return value


def _json_safe_row(row: Mapping[str, Any] | None) -> Dict[str, Any]:
    """Normalize one source row before hashing, persistence, or publication."""
    normalized = _json_safe_value(dict(row or {}))
    return normalized if isinstance(normalized, dict) else {}


def _coerce_event_datetime(value: Any) -> datetime:
    """Normalize connector timestamps before event processing/publication."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value))
        except (OverflowError, OSError, ValueError):
            pass
    text = str(value or "").strip()
    if text:
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now()


def _canonical_inventory_key(row: Mapping[str, Any], stable_key_fields: List[str]) -> str | None:
    """Build a serialized composite identity, rejecting null identities."""
    if not stable_key_fields:
        return None
    payload = {field: row.get(field) for field in stable_key_fields}
    if any(value is None for value in payload.values()):
        return None
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _increment_bind_placeholders(connector_type: str, count: int) -> List[str]:
    """按方言返回位置绑定占位符。

    Oracle 的 SQL 不支持 ``%s``（那是 libpq/MySQL 驱动风格），必须用 ``:1`` 这类
    位置绑定，否则增量轮询在 Oracle 上必然语法错误。
    """
    if (connector_type or "").strip().lower() == "oracle":
        return [f":{index}" for index in range(1, int(count) + 1)]
    return ["%s"] * int(count)


def _rewind_watermark(value: Any, overlap_seconds: int) -> Any:
    """Rewind datetime watermarks for an overlap window.

    Numeric watermarks (for example auto-increment IDs) cannot safely be
    treated as seconds.  They are left unchanged and remain deduplicated by
    the composite identity plus row hash.
    """
    if value is None or not int(overlap_seconds or 0):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    parsed: datetime | None = None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return value
    return parsed - timedelta(seconds=max(0, int(overlap_seconds)))


def _is_temporal_watermark_column(increment_field: str, columns: List[Dict[str, Any]]) -> bool:
    """Return whether a schema column can safely use a time safety bound."""
    target = str(increment_field or "").strip().lower()
    temporal_tokens = ("date", "time", "timestamp", "datetime")
    for column in columns or []:
        if not isinstance(column, Mapping):
            continue
        name = str(column.get("name") or column.get("column_name") or "").strip().lower()
        if name != target:
            continue
        raw_type = str(
            column.get("type")
            or column.get("data_type")
            or column.get("column_type")
            or ""
        ).lower()
        return any(token in raw_type for token in temporal_tokens)
    return False


def _schema_columns(schema: Any) -> List[Dict[str, Any]]:
    """Read columns from either a connector mapping or ``TableSchema``.

    Connector implementations historically returned plain dictionaries while
    newer callers use the normalized ``TableSchema`` dataclass. CDC is a
    shared runtime boundary, so it must accept both shapes without relying on
    a connector-specific adapter.
    """
    if isinstance(schema, Mapping):
        columns = schema.get("columns") or []
    else:
        columns = getattr(schema, "columns", []) or []
    return [dict(column) for column in columns if isinstance(column, Mapping)]


def _schema_primary_key(schema: Any) -> Optional[str]:
    """Return the first declared primary-key field from either schema shape."""
    raw_key = schema.get("primary_key") if isinstance(schema, Mapping) else getattr(schema, "primary_key", None)
    if isinstance(raw_key, (list, tuple)):
        raw_key = raw_key[0] if raw_key else None
    if raw_key:
        return str(raw_key)
    for column in _schema_columns(schema):
        if column.get("primary_key") or column.get("is_primary_key"):
            name = column.get("name") or column.get("column_name")
            if name:
                return str(name)
    return None


def _watermark_at_or_before(value: Any, upper_bound: datetime | None) -> bool:
    """Check a temporal source value against the fixed observation bound."""
    if upper_bound is None:
        return True
    if value is None:
        return False
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return False
    if parsed.tzinfo is None and upper_bound.tzinfo is not None:
        parsed = parsed.replace(tzinfo=upper_bound.tzinfo)
    elif parsed.tzinfo is not None and upper_bound.tzinfo is None:
        upper_bound = upper_bound.replace(tzinfo=parsed.tzinfo)
    return parsed <= upper_bound


def _delete_reconciliation_mode(config: CDCConfig) -> str:
    return str(getattr(config, "delete_mode", "block") or "block").strip().lower()


def _delete_reconciliation_requested(config: CDCConfig) -> bool:
    """Whether policy opted into a full identity inventory pass.

    ``block`` and ``ignore`` intentionally avoid a potentially expensive full
    table scan.  A caller that wants deletion proposals must choose review,
    tombstone, or auto_apply explicitly.
    """
    return _delete_reconciliation_mode(config) not in {"", "disabled", "none", "block", "ignore"}


def _delete_capability_reason(config: CDCConfig, stable_key_fields: List[str]) -> str | None:
    """Return a stable machine-readable reason when delete polling is unsafe."""
    if bool(getattr(config, "require_stable_identity", True)) and not stable_key_fields:
        return "stable_identity_required"
    capabilities = dict(getattr(config, "capabilities", {}) or {})
    # An explicit negative certification must never be inferred away.  Older
    # task snapshots do not contain these keys and remain compatible.
    for key in ("stable_identity", "full_inventory", "delete_reconciliation"):
        if key in capabilities and capabilities[key] is False:
            return f"capability_{key}_not_certified"
    return None


def _rows_from_preview(value: Any) -> list[dict[str, Any]]:
    """Normalize connector preview results without importing connector code."""
    if value is None:
        return []
    rows = getattr(value, "rows", None)
    if rows is not None:
        value = rows
    if isinstance(value, (list, tuple)):
        return [dict(row) for row in value if isinstance(row, Mapping)]
    return []


def reconcile_cdc_inventory(
    *,
    previous_inventory: Mapping[str, Mapping[str, Any]],
    previous_missing_counts: Mapping[str, int],
    observed: Mapping[str, Mapping[str, Any]],
    snapshot_rows: Mapping[str, Mapping[str, Any]] | None = None,
    inventory_initialized: bool,
    config: CDCConfig,
) -> dict[str, Any]:
    """Apply the deletion guards to one complete source inventory.

    This pure boundary keeps the connector loop concerned with I/O while
    making the safety contract explicit and directly unit-testable.  The
    first complete inventory is always a baseline: it can add identities but
    never emit deletes.  Subsequent inventories require consecutive absence
    confirmations and count/ratio limits from the source-change policy.
    """
    from services.api_source_reconciliation import (
        InventoryIncomplete,
        ReconciliationGuardTriggered,
        reconcile_inventory,
    )

    observed_keys = {str(key) for key in observed.keys()}
    try:
        result = reconcile_inventory(
            previous={str(key): int(value or 0) for key, value in previous_missing_counts.items()},
            observed=observed_keys,
            complete=True,
            confirmations_required=config.delete_confirmations,
            max_delete_count=config.delete_max_count,
            max_delete_ratio=config.delete_max_ratio,
        )
    except InventoryIncomplete:
        return {"status": "blocked", "reason": "inventory_incomplete", "confirmed_deleted": set()}
    except ReconciliationGuardTriggered as exc:
        return {
            "status": "blocked",
            "reason": "delete_guard_triggered",
            "detail": str(exc),
            "confirmed_deleted": set(),
        }

    baseline = not bool(inventory_initialized)
    confirmed = set() if baseline else set(result.confirmed_deleted)
    next_missing = (
        {key: 0 for key in observed_keys}
        if baseline
        else dict(result.next_missing_counts)
    )
    # ``observed`` is the complete identity inventory used for presence and
    # deletion reconciliation. ``snapshot_rows`` is the subset that is safe
    # to materialize into the row snapshot for this cursor window. With a
    # safety delay, a recently-written row can be present in the source while
    # its payload is intentionally deferred; preserving the prior snapshot
    # prevents the inventory pass from bypassing the cursor upper bound.
    materialized = snapshot_rows if snapshot_rows is not None else observed
    next_inventory = {
        str(key): {"hash": _canonical_row_hash(row), "row": dict(row)}
        for key, row in materialized.items()
        if str(key) in observed_keys
    }
    for key in observed_keys:
        if key not in next_inventory and key in previous_inventory:
            record = previous_inventory[key]
            if isinstance(record, Mapping):
                next_inventory[key] = dict(record)
    # Keep a missing identity until its confirmation threshold is reached;
    # once a delete is emitted, removing it makes the event idempotent.
    if not baseline:
        for key, record in previous_inventory.items():
            normalized_key = str(key)
            if normalized_key not in observed_keys and normalized_key not in confirmed:
                if isinstance(record, Mapping):
                    next_inventory[normalized_key] = dict(record)

    return {
        "status": "baseline" if baseline else ("proposed" if confirmed else "ok"),
        "reason": "first_complete_inventory" if baseline else None,
        "confirmed_deleted": confirmed,
        "next_missing_counts": next_missing,
        "next_inventory": next_inventory,
        "observed_count": len(observed_keys),
        "complete": True,
    }


class CDCService:
    """CDC 增量同步服务

    功能：
    1. 监控数据库变更
    2. 支持多种 CDC 模式（BinLog/Poll-based）
    3. 事件过滤和转换
    4. 增量同步到目标
    5. 断点续传
    """

    def __init__(self):
        self._tasks: Dict[str, Dict[str, Any]] = {}
        # Keep a strong reference to every polling task. asyncio only keeps
        # weak references internally; without this registry a task suspended
        # on I/O/sleep can be garbage-collected while the CDC record still
        # says it is running.
        self._loop_tasks: Dict[str, asyncio.Task] = {}
        self._running = False
        self._connector_manager = None

    def _schedule_loop(self, task_id: str) -> asyncio.Task:
        """Start one retained polling task and clean it up on completion."""
        existing = self._loop_tasks.get(task_id)
        if existing is not None and not existing.done():
            return existing

        task = self._tasks.get(task_id)
        mode = str(getattr(task.get("config"), "mode", "cursor") or "cursor").strip().lower() if task else "cursor"
        loop_fn = self._run_native_cdc_loop if mode == "native" else self._run_cdc_loop
        loop_task = asyncio.create_task(loop_fn(task_id))
        self._loop_tasks[task_id] = loop_task

        def _on_done(completed: asyncio.Task) -> None:
            current = self._loop_tasks.get(task_id)
            if current is completed:
                self._loop_tasks.pop(task_id, None)
            if completed.cancelled():
                return
            try:
                error = completed.exception()
            except asyncio.CancelledError:
                return
            if error is not None:
                logger.error("CDC loop task failed: task=%s error=%s", task_id, error)

        loop_task.add_done_callback(_on_done)
        return loop_task

    def _cancel_loop(self, task_id: str) -> None:
        """Cancel and forget a polling task without deleting its checkpoint."""
        loop_task = self._loop_tasks.pop(task_id, None)
        if loop_task is not None and not loop_task.done():
            loop_task.cancel()

    def set_connector_manager(self, connector_manager):
        """设置连接器管理器"""
        self._connector_manager = connector_manager

    async def create_task(
        self,
        task_id: str,
        config: CDCConfig,
        target_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """创建 CDC 任务"""
        task = {
            "task_id": task_id,
            "config": config,
            "target_config": target_config,
            "status": CDCStatus.IDLE,
            "progress": CDCProgress(
                status=CDCStatus.IDLE,
                last_sync_time=None,
                last_event_time=None,
                events_processed=0,
                events_pending=0,
                errors_count=0
            ),
            "checkpoints": {},  # 表名 -> 最后同步位置
            # Inventory updates are staged until the complete CDC batch and
            # its downstream callback are acknowledged.  This prevents a
            # failed sink from losing a deletion candidate or advancing the
            # source checkpoint.
            "pending_checkpoint_states": {},
            "pending_delete_keys": {},
            "checkpoint_dirty": False,
            "checkpoint_committed": False,
            "delete_reconciliation": {},
            "stream": {"published": 0, "publish_errors": 0},
            "created_at": datetime.now()
        }

        self._tasks[task_id] = task
        logger.info(f"CDC task created: {task_id}")

        return task

    async def start_task(
        self,
        task_id: str,
        on_event: Optional[Callable[[CDCEvent], None]] = None
    ) -> bool:
        """启动 CDC 任务"""
        task = self._tasks.get(task_id)
        if not task:
            raise ValueError(f"CDC task not found: {task_id}")

        if task["status"] == CDCStatus.RUNNING:
            logger.warning(f"CDC task already running: {task_id}")
            return False

        task["status"] = CDCStatus.RUNNING
        task["on_event"] = on_event

        # 启动并持有后台任务
        self._schedule_loop(task_id)

        logger.info(f"CDC task started: {task_id}")
        return True

    async def pause_task(self, task_id: str) -> bool:
        """暂停 CDC 任务"""
        task = self._tasks.get(task_id)
        if not task:
            return False

        task["status"] = CDCStatus.PAUSED
        self._cancel_loop(task_id)
        logger.info(f"CDC task paused: {task_id}")
        return True

    async def resume_task(self, task_id: str) -> bool:
        """恢复 CDC 任务"""
        task = self._tasks.get(task_id)
        if not task:
            return False

        if task["status"] != CDCStatus.PAUSED:
            return False

        task["status"] = CDCStatus.RUNNING
        self._schedule_loop(task_id)

        logger.info(f"CDC task resumed: {task_id}")
        return True

    async def stop_task(self, task_id: str) -> bool:
        """停止 CDC 任务"""
        task = self._tasks.get(task_id)
        if not task:
            return False

        task["status"] = CDCStatus.STOPPED
        self._cancel_loop(task_id)
        logger.info(f"CDC task stopped: {task_id}")
        return True

    async def _run_cdc_loop(self, task_id: str):
        """CDC 主循环 — 每轮轮询拉取一批变更，逐条持久化后集中触发一次批量增量同步"""
        task = self._tasks.get(task_id)
        if not task:
            return

        config = task["config"]
        polling_interval = config.polling_interval_seconds

        while task["status"] == CDCStatus.RUNNING:
            try:
                # 拉取变更
                events = await self._fetch_changes(task)

                # 处理事件（持久化 + 流发布，不再逐条触发同步回调）
                for event in events:
                    try:
                        await self._process_event(task, event)
                    except Exception as e:
                        logger.error(f"Failed to process event: {e}")
                        event.error = str(e)
                        task["progress"].errors_count += 1

                # 更新进度
                task["progress"].last_sync_time = datetime.now()
                if events:
                    task["progress"].last_event_time = events[-1].timestamp

                # A failed event remains replayable; never signal downstream or
                # advance the cursor for a partially acknowledged batch.
                if events and not should_advance_checkpoint(events):
                    logger.warning("CDC batch quarantined without checkpoint advance: task=%s", task_id)

                # Persist/dispatch the batch before advancing the source
                # checkpoint. A downstream failure must leave the cursor
                # replayable instead of acknowledging data that was never
                # represented in the control plane.
                if events and should_advance_checkpoint(events) and task["config"].on_incremental_sync:
                    try:
                        batch_summary = _build_batch_summary(events, task)
                        await task["config"].on_incremental_sync(**batch_summary)
                    except Exception as exc:
                        logger.error(f"CDC batch incremental sync callback failed for task={task_id}: {exc}")
                        for event in events:
                            event.error = str(exc)
                if events and should_advance_checkpoint(events):
                    await _refresh_table_row_counts_from_summary(_build_batch_summary(events, task))

                # Save only after the whole batch and its control-plane batch
                # record have been durably acknowledged.  A complete identity
                # scan can also change deletion confirmation counters without
                # producing an event; persist that inventory-only checkpoint
                # so the next poll does not lose the first confirmation.
                checkpoint_saved = False
                if events and should_advance_checkpoint(events):
                    checkpoint_saved = await self._save_checkpoint(task, events)
                elif not events and task.get("checkpoint_dirty"):
                    checkpoint_saved = await self._save_checkpoint(task, [])
                if checkpoint_saved:
                    await self._notify_checkpoint(task, checkpoint_saved=True)

            except Exception as e:
                logger.error(f"CDC loop error: {e}")
                task["status"] = CDCStatus.ERROR
                break

            # 等待下次轮询
            await asyncio.sleep(polling_interval)

    async def _run_native_cdc_loop(self, task_id: str):
        """原生 CDC 主循环 — 订阅 binlog/逻辑复制流，批量持久化后推进位置检查点。"""
        task = self._tasks.get(task_id)
        if not task:
            return
        config = task["config"]
        bridge = None
        # DDL 防抖状态：记录「待触发 schema 重拉」的调度，避免一次迁移连发多条
        # ALTER 时对同一数据源并发/重复扫描。重拉在独立协程里执行，不阻塞 DML 批处理。
        ddl_refresh_task: Optional[asyncio.Task] = None
        try:
            bridge = await self._build_native_bridge(task)
            bridge.start()
            while task["status"] == CDCStatus.RUNNING:
                batch = []
                batch_started = time.monotonic()
                # 按「事件数」或「短时间窗口」攒批：避免单条一刷，也避免空转占用 CPU。
                while len(batch) < int(config.native_max_batch_events or 1000):
                    native_event = await bridge.get()
                    if native_event is None:
                        break
                    if native_event.event_type == "ddl":
                        # DDL 事件不进入 DML 批处理，改为防抖触发 schema 重拉。
                        ddl_refresh_task = self._schedule_ddl_schema_refresh(
                            task,
                            ddl_refresh_task,
                        )
                        continue
                    cdc_event = self._native_event_to_cdc_event(task, native_event)
                    batch.append(cdc_event)
                    if time.monotonic() - batch_started >= float(config.native_flush_seconds or 1.0):
                        break
                if not batch:
                    continue

                for event in batch:
                    try:
                        await self._process_event(task, event)
                    except Exception as exc:
                        logger.error("Native CDC event processing failed: %s", exc)
                        event.error = str(exc)
                        task["progress"].errors_count += 1

                task["progress"].last_sync_time = datetime.now()
                task["progress"].last_event_time = batch[-1].timestamp
                task["progress"].events_pending = 0

                if not should_advance_checkpoint(batch):
                    logger.warning("Native CDC batch quarantined without checkpoint advance: task=%s", task_id)
                    continue

                if task["config"].on_incremental_sync:
                    try:
                        batch_summary = _build_batch_summary(batch, task)
                        await task["config"].on_incremental_sync(**batch_summary)
                    except Exception as exc:
                        logger.error("Native CDC batch sync callback failed task=%s: %s", task_id, exc)
                        for event in batch:
                            event.error = str(exc)

                await _refresh_table_row_counts_from_summary(_build_batch_summary(batch, task))

                if should_advance_checkpoint(batch):
                    await self._save_native_checkpoint(task, batch, bridge)

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Native CDC loop error task=%s: %s", task_id, exc)
            task["status"] = CDCStatus.ERROR
        finally:
            if ddl_refresh_task is not None and not ddl_refresh_task.done():
                ddl_refresh_task.cancel()
            if bridge is not None:
                try:
                    bridge.stop()
                except Exception:  # pragma: no cover
                    pass

    def _schedule_ddl_schema_refresh(self, task: Dict[str, Any], previous: Optional[asyncio.Task]) -> Optional[asyncio.Task]:
        """防抖调度一次 DDL 触发的 schema 重拉。

        - 取消上一个尚未触发的调度，重置防抖窗口；
        - 重拉在独立协程里执行，失败只记日志，不影响原生 CDC 主循环。
        """
        if previous is not None and not previous.done():
            previous.cancel()
        config: CDCConfig = task["config"]
        debounce = max(0.5, float(config.native_ddl_debounce_seconds or 5.0))

        async def _refresh_later() -> None:
            try:
                await asyncio.sleep(debounce)
                if task.get("status") != CDCStatus.RUNNING:
                    return
                await self._refresh_schema_after_ddl(task)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - 运行时诊断路径
                logger.error("DDL-triggered schema refresh failed: %s", exc)

        return asyncio.create_task(_refresh_later())

    async def _refresh_schema_after_ddl(self, task: Dict[str, Any]) -> None:
        """DDL 触发后重拉 schema 并对比基线，产出结构变更提案。

        复用 ``observe_datasource_schema``（含 advisory lock、快照、幂等去重），
        在独立 DB session 里执行，避免与原生 CDC 的事件持久化 session 冲突。
        """
        from app.database import async_session
        from app.models import DataSource
        from app.services.project_policy_service import get_project_policy
        from services.source_observation_service import observe_datasource_schema
        from sqlalchemy import select

        config: CDCConfig = task["config"]
        project_id = int((task.get("target_config") or {}).get("project_id") or 0)
        if not project_id:
            logger.warning("DDL schema refresh skipped: missing project_id for task=%s", task["task_id"])
            return
        async with async_session() as db:
            datasource = await db.scalar(
                select(DataSource).where(DataSource.id == int(config.datasource_id))
            )
            if datasource is None:
                return
            policy = await get_project_policy(db, project_id)
            await observe_datasource_schema(
                db,
                project_id=project_id,
                datasource=datasource,
                policy=policy,
                source_position={
                    "observation_mode": "native",
                    "trigger": "ddl",
                    "connector": str(config.connector_type or ""),
                },
                observation_run_id=f"native-ddl:{int(config.datasource_id)}:{datetime.now().strftime('%Y%m%d%H%M%S%f')}",
            )
            await db.commit()

    async def _build_native_bridge(self, task: Dict[str, Any]):
        """根据任务配置构建原生 CDC 读取器桥（水合凭据 + 恢复位置）。"""
        from services.cdc_native import NativeCdcStreamBridge
        from services.cdc_native.mysql_binlog import MysqlBinlogReader
        from services.cdc_native.postgres_logical import PostgresLogicalReader
        from services.datasource_secret_service import hydrate_datasource_config
        from app.database import async_session
        from app.models import DataSource
        from sqlalchemy import select

        config: CDCConfig = task["config"]
        datasource_id = int(config.datasource_id)

        async with async_session() as db:
            ds = await db.scalar(select(DataSource).where(DataSource.id == datasource_id))
            if ds is None:
                raise ValueError(f"DataSource {datasource_id} not found")
            connection = await hydrate_datasource_config(
                db,
                project_id=int(ds.project_id),
                connector_key=str(ds.type or ""),
                config=ds.config or {},
                datasource_id=datasource_id,
            )

        connector_type = str(config.connector_type or ds.type or "").strip().lower()
        database = str(connection.get("database") or "")
        tables = [str(t) for t in (config.tables or []) if str(t).strip()]
        position = dict(config.native_position or {})

        if connector_type in {"mysql", "polardb"}:
            reader = MysqlBinlogReader(
                connection=connection,
                database=database,
                tables=tables,
                position=position,
                server_id=config.native_server_id,
            )
        elif connector_type == "postgresql":
            reader = PostgresLogicalReader(
                connection=connection,
                database=database,
                tables=tables,
                position=position,
                slot_name=config.native_slot_name,
                publication_name=config.native_publication_name,
            )
        else:
            raise ValueError(f"原生 CDC 不支持连接器类型: {connector_type}")

        return NativeCdcStreamBridge(reader)

    def _native_event_to_cdc_event(self, task: Dict[str, Any], native_event) -> CDCEvent:
        """把原生 CDC 事件转换为统一的 CDCEvent（含稳定身份 + 幂等 event_id）。"""
        config: CDCConfig = task["config"]
        table_name = native_event.table_name
        event_type = self._parse_event_type(native_event.event_type)
        before = _json_safe_row(native_event.before)
        after = _json_safe_row(native_event.after)
        stable_keys = [str(v).strip() for v in (config.stable_key_fields or []) if str(v).strip()]
        source_position = dict(native_event.source_position or {})

        row = after if after is not None else before
        if stable_keys and row:
            identity = {key: row.get(key) for key in stable_keys}
            source_position["stable_key"] = identity
            source_position["record_hash"] = _canonical_row_hash(row)
            source_position["inventory_key"] = _canonical_inventory_key(row, stable_keys)
        else:
            source_position["record_hash"] = _canonical_row_hash(row) if row else ""

        event_id = hashlib.sha256(json.dumps({
            "datasource_id": int(config.datasource_id),
            "table_name": table_name,
            "event_type": event_type.value,
            "position": source_position,
        }, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()

        return CDCEvent(
            event_id=event_id,
            table_name=table_name,
            event_type=event_type,
            timestamp=native_event.timestamp or datetime.now(),
            before=before,
            after=after,
            source="native_cdc",
            transaction_id=native_event.transaction_id,
            source_position=source_position,
        )

    async def _save_native_checkpoint(self, task: Dict[str, Any], events: List[CDCEvent], bridge) -> None:
        """把读取器当前安全位置写入任务检查点，并触发持久化回调。"""
        position = bridge.reader.snapshot_position() if bridge is not None else {}
        if not position:
            last = events[-1]
            position = dict(last.source_position or {})
        # 位置检查点存放在全局键下，与游标模式的逐表 last_sync_time 解耦。
        task["checkpoints"]["__native__"] = {
            "mode": "native",
            "position": position,
            "last_event_id": events[-1].event_id,
        }
        task["checkpoint_dirty"] = False
        task["checkpoint_committed"] = True
        await self._notify_checkpoint(task, checkpoint_saved=True)

    async def _fetch_changes(self, task: Dict[str, Any]) -> List[CDCEvent]:
        """拉取变更"""
        config = task["config"]
        checkpoints = task["checkpoints"]

        # A failed batch must be replayable from the last committed state.  Any
        # staged inventory from the previous attempt is therefore discarded at
        # the beginning of a new observation round.
        task["pending_checkpoint_states"] = {}
        task["pending_delete_keys"] = {}
        task["checkpoint_dirty"] = False

        events = []

        # 获取需要监控的表
        tables = config.tables if config.tables else ["*"]

        for table in tables:
            # 获取上次同步位置
            last_sync = checkpoints.get(table, {}).get("last_sync_time")

            # 从连接器拉取变更（模拟实现）
            changes = await self._fetch_table_changes(
                config.datasource_id,
                table,
                last_sync,
                task_config=config,
                task_context=task,
            )

            for change in changes:
                position = dict(change.get("source_position") or {})
                event_id = str(change.get("id") or "").strip()
                if not event_id:
                    event_id = hashlib.sha256(json.dumps({
                        "datasource_id": config.datasource_id,
                        "table_name": table,
                        "position": position,
                        "after": change.get("after"),
                        "before": change.get("before"),
                    }, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()
                event = CDCEvent(
                    event_id=event_id,
                    table_name=table,
                    event_type=self._parse_event_type(change.get("type")),
                    timestamp=_coerce_event_datetime(change.get("timestamp", datetime.now())),
                    before=change.get("before"),
                    after=change.get("after"),
                    source=change.get("source", ""),
                    transaction_id=change.get("transaction_id"),
                    source_position=position,
                )
                events.append(event)

        # 按时间排序
        events.sort(key=lambda e: e.timestamp)

        task["progress"].events_pending = len(events)

        return events

    async def _fetch_table_changes(
        self,
        datasource_id: int,
        table: str,
        last_sync: Optional[datetime],
        *,
        task_config: CDCConfig | None = None,
        task_context: Dict[str, Any] | None = None,
    ) -> List[Dict[str, Any]]:
        """从表拉取变更（轮询模式）"""
        connector = None
        config = task_config or CDCConfig(datasource_id=int(datasource_id))
        try:
            from services.connector_manager import connector_manager
            from services.connectors.base import BaseConnector, ConnectorConfig

            # 从数据库获取数据源配置
            from app.database import async_session
            from sqlalchemy import select
            from app.models import DataSource
            from services.datasource_secret_service import hydrate_datasource_config

            async with async_session() as db:
                result = await db.execute(
                    select(DataSource).where(DataSource.id == datasource_id)
                )
                ds = result.scalar_one_or_none()
                if ds is not None:
                    config_data = await hydrate_datasource_config(
                        db,
                        project_id=int(ds.project_id),
                        connector_key=str(ds.type or ""),
                        config=ds.config or {},
                        datasource_id=int(datasource_id),
                    )

            if not ds:
                logger.warning(f"DataSource {datasource_id} not found")
                return []

            # 构建连接器配置
            config_data = config_data if ds is not None else {}
            connector_type = ds.type

            # 获取连接器
            connector = connector_manager.get_connector(connector_type, ConnectorConfig(
                connector_type=connector_type,
                name=ds.name,
                host=config_data.get("host"),
                port=config_data.get("port"),
                database=config_data.get("database"),
                username=config_data.get("username"),
                password=config_data.get("password"),
                extra_params=config_data.get("extra_params", {})
            ))

            await connector.connect()

            # 检测增量字段（时间戳或自增ID）
            changes = []
            schema = await connector.fetch_schema(table)

            if not schema:
                if _delete_reconciliation_requested(config):
                    context = task_context or {}
                    context.setdefault("delete_reconciliation", {})[table] = {
                        "status": "blocked",
                        "reason": "schema_unavailable",
                        "confirmed_count": 0,
                    }
                await connector.close()
                return []

            context = task_context or {}
            checkpoints = context.setdefault("checkpoints", {})
            mode = str(config.mode or "cursor").strip().lower()
            if mode == "native":
                if _delete_reconciliation_requested(config):
                    context.setdefault("delete_reconciliation", {})[table] = {
                        "status": "blocked",
                        "reason": "native_cdc_not_certified",
                        "confirmed_count": 0,
                    }
                raise ValueError("当前 CDC 服务尚未认证原生日志能力")
            increment_field = str(config.watermark_field or "").strip()
            stable_keys = [str(value).strip() for value in config.stable_key_fields if str(value).strip()]
            if not increment_field or not stable_keys:
                logger.warning(
                    "CDC cursor capability is not certified for datasource=%s table=%s; "
                    "watermark_field and stable_key_fields are required",
                    datasource_id,
                    table,
                )
                if _delete_reconciliation_requested(config):
                    context.setdefault("delete_reconciliation", {})[table] = {
                        "status": "blocked",
                        "reason": "cursor_capability_not_certified",
                        "confirmed_count": 0,
                    }
                await connector.close()
                return []

            # 从数据源类型确定 SQL 方言（优先用 config 中显式设置，否则用 ds.type）
            connector_type = (config.connector_type or ds.type or "").lower()

            table_checkpoint = checkpoints.setdefault(table, {})
            committed_inventory = table_checkpoint.get("record_inventory")
            if not isinstance(committed_inventory, dict):
                committed_inventory = {}
            staged_inventory = copy.deepcopy(committed_inventory)
            staged_missing_counts = {
                str(key): int(value or 0)
                for key, value in dict(table_checkpoint.get("delete_missing_counts") or {}).items()
            }
            pending_states = context.setdefault("pending_checkpoint_states", {})
            pending_states[table] = {
                "record_inventory": staged_inventory,
                "delete_missing_counts": staged_missing_counts,
                "inventory_initialized": bool(table_checkpoint.get("inventory_initialized", False)),
                "inventory_complete": bool(table_checkpoint.get("inventory_complete", False)),
            }
            emitted_keys: set[str] = set()
            observed_cursor_keys: set[str] = set()

            def _stage_row(row: Mapping[str, Any], *, allow_event: bool = True) -> None:
                """Compare one row against committed inventory and stage it."""
                row = _json_safe_row(row)
                inventory_key = _canonical_inventory_key(row, stable_keys)
                if not inventory_key:
                    # A null/missing key cannot be reconciled safely.  Keep the
                    # row out of the inventory and mark the pass incomplete;
                    # insert/update observation remains available via native
                    # CDC, but cursor polling never guesses an identity.
                    pending_states[table]["inventory_complete"] = False
                    return
                observed_cursor_keys.add(inventory_key)
                row_hash = _canonical_row_hash(row)
                previous_record = committed_inventory.get(inventory_key)
                staged_inventory[inventory_key] = {"hash": row_hash, "row": dict(row)}
                if not allow_event:
                    return
                if previous_record and str(previous_record.get("hash") or "") == row_hash:
                    return
                event_type = "insert" if not previous_record else "update"
                position = {
                    "watermark_field": increment_field,
                    "watermark_value": row.get(increment_field),
                    "stable_key": {key: row.get(key) for key in stable_keys},
                    "record_hash": row_hash,
                    "inventory_key": inventory_key,
                    "observation_mode": "cursor",
                }
                event_id = hashlib.sha256(json.dumps({
                    "datasource_id": int(datasource_id),
                    "table_name": str(table),
                    "position": position,
                }, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()
                if inventory_key in emitted_keys:
                    return
                emitted_keys.add(inventory_key)
                changes.append({
                    "id": event_id,
                    "type": event_type,
                    "timestamp": row.get(increment_field, datetime.now()),
                    "before": previous_record.get("row") if previous_record else None,
                    "after": dict(row),
                    "source_position": position,
                })

            if increment_field:
                # 有增量字段，使用增量查询
                safety_upper_bound = None
                if int(config.safety_delay_seconds or 0) > 0 and _is_temporal_watermark_column(
                    increment_field,
                    _schema_columns(schema),
                ):
                    # Do not read rows that are still inside the configured
                    # source-side safety window. The bound is intentionally
                    # computed once per table observation for a consistent
                    # snapshot and is only applied to temporal watermarks.
                    safety_upper_bound = datetime.now() - timedelta(
                        seconds=max(0, int(config.safety_delay_seconds))
                    )
                query, query_params = self._build_increment_query(
                    table,
                    increment_field,
                    _rewind_watermark(last_sync, config.overlap_seconds),
                    _schema_columns(schema),
                    connector_type=connector_type,
                    stable_key_fields=stable_keys,
                    safety_upper_bound=safety_upper_bound,
                )
                rows = await connector.execute_query(query, query_params)
                if safety_upper_bound is not None:
                    # Defend against connectors that ignore or partially
                    # implement the SQL upper-bound predicate.
                    rows = [
                        row for row in rows
                        if _watermark_at_or_before(row.get(increment_field), safety_upper_bound)
                    ]

                for row in rows:
                    _stage_row(row)

                # A cursor window is not sufficient to infer deletes.  When a
                # policy explicitly enables deletion reconciliation, perform a
                # bounded complete identity inventory and apply the shared
                # confirmation/threshold guards.
                if _delete_reconciliation_requested(config):
                    reason = _delete_capability_reason(config, stable_keys)
                    if reason:
                        context.setdefault("delete_reconciliation", {})[table] = {
                            "status": "blocked",
                            "reason": reason,
                            "confirmed_count": 0,
                        }
                    else:
                        observed, complete, inventory_error = await self._fetch_full_inventory(
                            connector,
                            table,
                            stable_keys,
                            config,
                        )
                        if inventory_error:
                            context.setdefault("delete_reconciliation", {})[table] = {
                                "status": "blocked",
                                "reason": inventory_error,
                                "confirmed_count": 0,
                            }
                        elif not complete:
                            context.setdefault("delete_reconciliation", {})[table] = {
                                "status": "blocked",
                                "reason": "inventory_incomplete",
                                "confirmed_count": 0,
                            }
                        else:
                            # Full inventory is the source of truth for the
                            # committed snapshot.  Generate insert/update
                            # events only for rows absent from the cursor page
                            # to avoid duplicate events in the same batch.
                            inventory_snapshot_rows: dict[str, dict[str, Any]] = {}
                            for inventory_key, row in observed.items():
                                if safety_upper_bound is not None and not _watermark_at_or_before(
                                    row.get(increment_field),
                                    safety_upper_bound,
                                ):
                                    # The identity remains present for delete
                                    # reconciliation, but its future payload
                                    # must wait for the cursor safety window.
                                    continue
                                inventory_snapshot_rows[inventory_key] = row
                                if inventory_key in observed_cursor_keys:
                                    continue
                                _stage_row(row)
                            reconciliation = reconcile_cdc_inventory(
                                previous_inventory=committed_inventory,
                                previous_missing_counts=staged_missing_counts,
                                observed=observed,
                                snapshot_rows=inventory_snapshot_rows,
                                inventory_initialized=bool(table_checkpoint.get("inventory_initialized")),
                                config=config,
                            )
                            if reconciliation.get("status") == "blocked":
                                context.setdefault("delete_reconciliation", {})[table] = {
                                    "status": "blocked",
                                    "reason": reconciliation.get("reason"),
                                    "detail": reconciliation.get("detail"),
                                    "confirmed_count": 0,
                                }
                            else:
                                pending_states[table]["inventory_complete"] = True
                                pending_states[table]["inventory_initialized"] = True
                                staged_inventory.clear()
                                staged_inventory.update(reconciliation.get("next_inventory") or {})
                                staged_missing_counts.clear()
                                staged_missing_counts.update(reconciliation.get("next_missing_counts") or {})
                                confirmed = set(reconciliation.get("confirmed_deleted") or set())
                                for missing_key in confirmed:
                                    previous = committed_inventory.get(missing_key)
                                    if not previous:
                                        continue
                                    stable_payload = json.loads(missing_key)
                                    position = {
                                        "stable_key": stable_payload,
                                        "inventory_key": missing_key,
                                        "delete_confirmation": int(config.delete_confirmations),
                                        "observation_mode": "identity_reconciliation",
                                        "delete_policy": _delete_reconciliation_mode(config),
                                    }
                                    event_id = hashlib.sha256(json.dumps({
                                        "datasource_id": int(datasource_id),
                                        "table_name": str(table),
                                        "position": position,
                                    }, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()
                                    if missing_key not in emitted_keys:
                                        emitted_keys.add(missing_key)
                                        changes.append({
                                            "id": event_id,
                                            "type": "delete",
                                            "timestamp": datetime.now(),
                                            "before": previous.get("row"),
                                            "after": None,
                                            "source_position": position,
                                        })
                                context.setdefault("delete_reconciliation", {})[table] = {
                                    "status": reconciliation.get("status"),
                                    "reason": reconciliation.get("reason"),
                                    "confirmed_count": len(confirmed),
                                    "observed_count": reconciliation.get("observed_count", len(observed)),
                                    "complete": True,
                                }

            # A watermark can advance even when all rows were replayed with an
            # unchanged hash.  It is committed only after the batch callback.
            watermarks = [row.get(increment_field) for row in rows if row.get(increment_field) is not None]
            if watermarks:
                pending_states[table]["last_sync_time"] = max(watermarks, key=lambda value: str(value))
            context["checkpoint_dirty"] = True
            await connector.close()
            return changes

        except Exception as e:
            if task_context is not None and _delete_reconciliation_requested(config):
                task_context.setdefault("delete_reconciliation", {})[table] = {
                    "status": "blocked",
                    "reason": "observation_failed",
                    "detail": str(e)[:500],
                    "confirmed_count": 0,
                }
            if connector is not None:
                try:
                    await connector.close()
                except Exception:
                    pass
            logger.error(f"Failed to fetch table changes for {table}: {e}")
            return []

    async def _fetch_full_inventory(
        self,
        connector: Any,
        table: str,
        stable_key_fields: List[str],
        config: CDCConfig,
    ) -> Tuple[Dict[str, Dict[str, Any]], bool, str | None]:
        """Read a bounded, complete identity inventory for delete polling.

        The connector preview contract is deliberately used here instead of
        composing dialect-specific pagination SQL.  Every supported
        relational connector exposes ``preview_data(table, limit, offset)``;
        a short final page proves completeness, while hitting the configured
        bound is treated as incomplete and therefore cannot produce deletes.
        """
        if not callable(getattr(connector, "preview_data", None)):
            return {}, False, "full_inventory_unsupported"
        page_size = max(1, int(getattr(config, "inventory_page_size", 1000) or 1000))
        max_rows = max(page_size, int(getattr(config, "inventory_max_rows", 100000) or 100000))
        observed: Dict[str, Dict[str, Any]] = {}
        offset = 0
        try:
            while offset < max_rows:
                page = await connector.preview_data(table, limit=min(page_size, max_rows - offset), offset=offset)
                rows = _rows_from_preview(page)
                if not rows:
                    return observed, True, None
                for row in rows:
                    row = _json_safe_row(row)
                    key = _canonical_inventory_key(row, stable_key_fields)
                    if not key:
                        return observed, False, "stable_identity_missing"
                    if key in observed:
                        return observed, False, "stable_identity_duplicate"
                    observed[key] = dict(row)
                offset += len(rows)
                if len(rows) < page_size:
                    return observed, True, None
            return observed, False, "inventory_max_rows_exceeded"
        except Exception as exc:
            logger.warning("CDC full inventory failed for table=%s: %s", table, exc)
            return observed, False, "inventory_read_failed"

    def _detect_increment_field(self, schema) -> Optional[str]:
        """检测增量字段"""
        common_fields = ["updated_at", "modified_at", "create_time", "created_at",
                         "last_modified", "sync_time", "version", "id"]

        for col in _schema_columns(schema):
            col_name = col.get("name", "").lower()
            if col_name in common_fields:
                return col.get("name")

        # 检查主键用于去重
        primary_key = _schema_primary_key(schema)
        if primary_key:
            return primary_key

        # 返回第一个数值类型的列
        for col in _schema_columns(schema):
            col_type = col.get("type", "").lower()
            if any(t in col_type for t in ["int", "bigint", "serial"]):
                return col.get("name")

        return None

    def _build_increment_query(
        self,
        table: str,
        increment_field: str,
        last_sync: Optional[datetime],
        columns: List[Dict],
        *,
        connector_type: str,
        stable_key_fields: Optional[List[str]] = None,
        safety_upper_bound: Any = None,
    ) -> tuple[str, tuple]:
        """按数据库方言构建增量查询 SQL。"""
        col_list = ", ".join(
            self._quote_identifier(col.get("name"), connector_type=connector_type)
            for col in columns
        )
        table_ref = self._qualify_table_name(table, connector_type=connector_type)
        increment_ref = self._quote_identifier(increment_field, connector_type=connector_type)

        order_fields = [increment_ref]
        for key in stable_key_fields or []:
            order_fields.append(self._quote_identifier(key, connector_type=connector_type))
        order_sql = ", ".join(order_fields)
        binds = _increment_bind_placeholders(connector_type, 2)
        if last_sync is not None and safety_upper_bound is not None:
            return (
                f"SELECT {col_list} FROM {table_ref} WHERE {increment_ref} > {binds[0]} AND {increment_ref} <= {binds[1]} ORDER BY {order_sql}",
                (last_sync, safety_upper_bound),
            )
        if last_sync is not None:
            return (
                f"SELECT {col_list} FROM {table_ref} WHERE {increment_ref} > {binds[0]} ORDER BY {order_sql}",
                (last_sync,),
            )
        if safety_upper_bound is not None:
            return (
                f"SELECT {col_list} FROM {table_ref} WHERE {increment_ref} <= {binds[0]} ORDER BY {order_sql}",
                (safety_upper_bound,),
            )
        return (
            f"SELECT {col_list} FROM {table_ref} ORDER BY {order_sql}",
            (),
        )

    def _quote_identifier(self, name: str, *, connector_type: str) -> str:
        """按数据库类型包装标识符。"""
        connector_type = (connector_type or "").lower()
        if connector_type in {"mysql", "polardb"}:
            escaped = name.replace("`", "``")
            return f"`{escaped}`"
        if connector_type == "sqlserver":
            escaped = name.replace("]", "]]")
            return f"[{escaped}]"
        escaped = name.replace('"', '""')
        return f'"{escaped}"'

    def _qualify_table_name(self, table: str, *, connector_type: str) -> str:
        """为表名补数据库方言引用，兼容 schema.table。"""
        parts = [part for part in str(table or "").split(".") if part]
        if not parts:
            return table
        return ".".join(
            self._quote_identifier(part, connector_type=connector_type)
            for part in parts
        )

    def _parse_event_type(self, event_type: str) -> CDCEventType:
        """解析事件类型"""
        type_map = {
            "insert": CDCEventType.INSERT,
            "update": CDCEventType.UPDATE,
            "delete": CDCEventType.DELETE,
            "I": CDCEventType.INSERT,
            "U": CDCEventType.UPDATE,
            "D": CDCEventType.DELETE
        }
        return type_map.get(event_type, CDCEventType.INSERT)

    async def _process_event(self, task: Dict[str, Any], event: CDCEvent):
        """处理事件"""
        target_config = task["target_config"]
        on_event = task.get("on_event")

        # 过滤不需要的列
        filtered_after = self._filter_columns(event.after, task["config"])
        filtered_before = self._filter_columns(event.before, task["config"])

        # 转换事件格式
        transformed = self._transform_event(filtered_before, filtered_after, event.event_type)

        # 持久化到数据库，防止重启丢失
        await self._persist_event(task, event)

        # 发布到 Redis Streams，供后续消费者异步处理
        await self._publish_event_to_stream(task, event, transformed)

        # 调用回调
        if on_event:
            await on_event(event)

        # 如果配置了事件回调，也调用它
        if task["config"].event_callback:
            await task["config"].event_callback(event)

        # 标记为已处理
        event.processed = True
        event.processed_at = datetime.now()
        await self._mark_persisted_event_processed(event)

        # 增量同步回调已移到 _run_cdc_loop 批次结束后统一触发

        task["progress"].events_processed += 1

    async def _publish_event_to_stream(
        self,
        task: Dict[str, Any],
        event: CDCEvent,
        transformed_payload: Dict[str, Any],
    ) -> None:
        """将 CDC 事件发布到 Redis Streams，内置最小重试。"""
        task_id = task["task_id"]
        stream_event = {
            "task_id": task_id,
            "event_id": event.event_id,
            "event_type": event.event_type.value,
            "table_name": event.table_name,
            "timestamp": event.timestamp.isoformat(),
            "source": event.source,
            "transaction_id": event.transaction_id,
            "source_position": event.source_position,
            "before": event.before,
            "after": event.after,
            "transformed": transformed_payload,
        }
        retries = 2
        for attempt in range(retries + 1):
            try:
                await redis_stream_service.publish_event(task_id=task_id, event=stream_event)
                task["stream"]["published"] += 1
                return
            except Exception as exc:
                if attempt >= retries:
                    task["stream"]["publish_errors"] += 1
                    raise
                logger.warning(f"CDC stream publish retry {attempt + 1} for task={task_id}: {exc}")

    async def _persist_event(self, task: Dict[str, Any], event: CDCEvent) -> None:
        """将 CDC 事件持久化到数据库，确保服务重启后不丢失。"""
        try:
            from app.database import async_session
            from app.models import CDCEventRecord
            from sqlalchemy import select

            async with async_session() as db:
                record = await db.scalar(select(CDCEventRecord).where(CDCEventRecord.event_id == event.event_id))
                if record is None:
                    record = CDCEventRecord(
                        event_id=event.event_id,
                        project_id=(task.get("target_config") or {}).get("project_id", 0),
                        data_source_id=task["config"].datasource_id,
                        task_id=task["task_id"],
                        table_name=event.table_name,
                        event_type=event.event_type.value,
                        before_data=event.before,
                        after_data=event.after,
                        source=event.source,
                        transaction_id=event.transaction_id,
                        source_position=event.source_position,
                        dedupe_key=event.event_id,
                        processed=event.processed,
                        processed_at=event.processed_at,
                        error=event.error,
                        processing_status="pending",
                    )
                    db.add(record)
                else:
                    record.before_data = event.before
                    record.after_data = event.after
                    record.source_position = event.source_position
                    record.error = event.error
                    record.processing_status = "pending"
                await db.commit()
        except Exception as exc:
            logger.warning(f"Failed to persist CDC event {event.event_id}: {exc}")
            raise

    async def _mark_persisted_event_processed(self, event: CDCEvent) -> None:
        """Update the durable event after stream/consumer acknowledgement."""
        try:
            from app.database import async_session
            from app.models import CDCEventRecord
            from sqlalchemy import update

            async with async_session() as db:
                await db.execute(
                    update(CDCEventRecord)
                    .where(CDCEventRecord.event_id == event.event_id)
                    .values(
                        processed=True,
                        processed_at=event.processed_at,
                        processing_status="processed",
                    )
                )
                await db.commit()
        except Exception as exc:
            logger.warning("Failed to mark CDC event processed %s: %s", event.event_id, exc)
            raise

    def _filter_columns(
        self,
        data: Optional[Dict[str, Any]],
        config: CDCConfig
    ) -> Optional[Dict[str, Any]]:
        """过滤列"""
        if not data:
            return data

        filtered = {}
        for key, value in data.items():
            # 排除不需要的列
            if key in config.exclude_columns:
                continue

            # 只包含需要的列
            if config.include_columns and key not in config.include_columns:
                continue

            filtered[key] = value

        return filtered

    def _transform_event(
        self,
        before: Optional[Dict[str, Any]],
        after: Optional[Dict[str, Any]],
        event_type: CDCEventType
    ) -> Dict[str, Any]:
        """转换事件格式"""
        if event_type == CDCEventType.INSERT:
            return {"operation": "INSERT", "data": after}
        elif event_type == CDCEventType.UPDATE:
            return {"operation": "UPDATE", "before": before, "after": after}
        elif event_type == CDCEventType.DELETE:
            return {"operation": "DELETE", "data": before}
        return {}

    async def _save_checkpoint(self, task: Dict[str, Any], events: List[CDCEvent]) -> bool:
        """保存检查点"""
        if not events and not task.get("checkpoint_dirty"):
            return False

        checkpoints = task["checkpoints"]

        # Commit the staged complete inventory first.  This is intentionally a
        # copy rather than an in-place mutation so failed event processing can
        # safely discard the entire observation round.
        pending_states = task.get("pending_checkpoint_states") or {}
        for table, state in pending_states.items():
            checkpoint = checkpoints.setdefault(table, {})
            if isinstance(state.get("record_inventory"), dict):
                checkpoint["record_inventory"] = copy.deepcopy(state["record_inventory"])
            if isinstance(state.get("delete_missing_counts"), dict):
                checkpoint["delete_missing_counts"] = dict(state["delete_missing_counts"])
            checkpoint["inventory_initialized"] = bool(state.get("inventory_initialized", False))
            checkpoint["inventory_complete"] = bool(state.get("inventory_complete", False))
            if state.get("last_sync_time") is not None:
                checkpoint["last_sync_time"] = state["last_sync_time"]

        for event in events:
            table = event.table_name
            if table not in checkpoints:
                checkpoints[table] = {}

            # 保存最后同步时间
            # Identity reconciliation emits delete events with an observation
            # timestamp, not a cursor watermark. They must never advance the
            # source cursor beyond the staged safe watermark.
            if (
                event.event_type != CDCEventType.DELETE
                and str((event.source_position or {}).get("observation_mode") or "")
                != "identity_reconciliation"
                and checkpoints[table].get("last_sync_time") is None
            ):
                # The staged state above is authoritative whenever a cursor
                # query produced rows. Only legacy/manual events without a
                # staged watermark may initialize the checkpoint here.
                watermark = (event.source_position or {}).get("watermark_value")
                checkpoints[table]["last_sync_time"] = (
                    watermark.isoformat() if isinstance(watermark, datetime) else str(watermark or event.timestamp.isoformat())
                )

            # 保存最后处理的 ID
            checkpoints[table]["last_event_id"] = event.event_id
            position = event.source_position or {}
            inventory_key = position.get("inventory_key") or position.get("stable_key")
            row_hash = position.get("record_hash")
            if isinstance(inventory_key, dict):
                inventory_key = json.dumps(inventory_key, ensure_ascii=False, sort_keys=True, default=str)
            if inventory_key and row_hash and event.after is not None:
                inventory = checkpoints[table].setdefault("record_inventory", {})
                inventory[str(inventory_key)] = {"hash": str(row_hash), "row": dict(event.after)}
            elif inventory_key and event.event_type == CDCEventType.DELETE:
                inventory = checkpoints[table].setdefault("record_inventory", {})
                inventory.pop(str(inventory_key), None)
                missing_counts = checkpoints[table].setdefault("delete_missing_counts", {})
                missing_counts.pop(str(inventory_key), None)

        task["pending_checkpoint_states"] = {}
        task["pending_delete_keys"] = {}
        task["checkpoint_dirty"] = False
        # Keep a one-shot marker for direct callers; the polling loop passes
        # an explicit flag when it has actually committed a checkpoint.
        task["checkpoint_committed"] = True
        logger.debug(f"Checkpoint saved: {len(checkpoints)} tables")
        return True

    async def _notify_checkpoint(
        self,
        task: Dict[str, Any],
        *,
        checkpoint_saved: Optional[bool] = None,
    ) -> None:
        """Persist the committed in-memory task snapshot when configured."""
        if checkpoint_saved is None:
            checkpoint_saved = bool(task.pop("checkpoint_committed", False))
        else:
            task["checkpoint_committed"] = False
        if not checkpoint_saved:
            return
        callback = getattr(task["config"], "on_checkpoint", None)
        if not callback:
            return
        snapshot = self.build_db_snapshot(task["task_id"])
        if snapshot is None:
            return
        result = callback(snapshot)
        if hasattr(result, "__await__"):
            await result

    async def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """获取任务状态"""
        task = self._tasks.get(task_id)
        if not task:
            return None

        return {
            "task_id": task_id,
            "status": task["status"].value,
            "progress": {
                "last_sync_time": task["progress"].last_sync_time.isoformat() if task["progress"].last_sync_time else None,
                "last_event_time": task["progress"].last_event_time.isoformat() if task["progress"].last_event_time else None,
                "events_processed": task["progress"].events_processed,
                "events_pending": task["progress"].events_pending,
                "errors_count": task["progress"].errors_count
            },
            "checkpoints": task["checkpoints"],
            "stream": task.get("stream", {"published": 0, "publish_errors": 0}),
            "delete_reconciliation": copy.deepcopy(task.get("delete_reconciliation") or {}),
        }

    async def build_task_summary(self, task_id: str) -> Optional[Dict[str, Any]]:
        """构建适合页面轻量展示的任务摘要。"""
        task = self._tasks.get(task_id)
        if not task:
            return None
        status = await self.get_task_status(task_id)
        if not status:
            return None
        config = task.get("config")
        return {
            "task_id": task_id,
            "datasource_id": getattr(config, "datasource_id", None),
            "tables": list(getattr(config, "tables", []) or []),
            "mode": getattr(config, "mode", None),
            "polling_interval_seconds": getattr(config, "polling_interval_seconds", None),
            "batch_size": getattr(config, "batch_size", None),
            "status": status["status"],
            "progress": status["progress"],
            "stream": status.get("stream", {"published": 0, "publish_errors": 0}),
            "delete_reconciliation": status.get("delete_reconciliation", {}),
            "created_at": task["created_at"].isoformat() if task.get("created_at") else None,
        }

    async def list_task_summaries(self) -> List[Dict[str, Any]]:
        """列出所有 CDC 任务摘要。"""
        summaries: List[Dict[str, Any]] = []
        for task_id in self._tasks.keys():
            summary = await self.build_task_summary(task_id)
            if summary:
                summaries.append(summary)
        summaries.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return summaries

    async def list_task_summaries_for_datasource(self, datasource_id: int) -> List[Dict[str, Any]]:
        """按数据源列出 CDC 任务摘要。"""
        summaries = await self.list_task_summaries()
        return [item for item in summaries if item.get("datasource_id") == datasource_id]

    async def get_latest_task_summary_for_datasource(self, datasource_id: int) -> Optional[Dict[str, Any]]:
        """获取指定数据源最近的 CDC 任务摘要。"""
        summaries = await self.list_task_summaries_for_datasource(datasource_id)
        return summaries[0] if summaries else None

    async def get_recent_stream_events(self, task_id: str, count: int = 50) -> List[Dict[str, Any]]:
        """获取指定任务最近推送的 stream 事件。"""
        return await redis_stream_service.fetch_recent_events(count=count, task_id=task_id)

    async def get_observability_snapshot(self) -> Dict[str, Any]:
        """聚合 CDC 侧最小观测指标。"""
        status_counts: Dict[str, int] = {}
        stream_published = 0
        stream_publish_errors = 0

        for task in self._tasks.values():
            status_name = task["status"].value
            status_counts[status_name] = status_counts.get(status_name, 0) + 1
            stream_stats = task.get("stream", {})
            stream_published += int(stream_stats.get("published", 0))
            stream_publish_errors += int(stream_stats.get("publish_errors", 0))

        return {
            "task_count": len(self._tasks),
            "status_counts": status_counts,
            "stream_published": stream_published,
            "stream_publish_errors": stream_publish_errors,
        }

    def list_tasks(self) -> List[Dict[str, Any]]:
        """列出所有任务"""
        return [
            {
                "task_id": task_id,
                "status": task["status"].value,
                "created_at": task["created_at"].isoformat()
            }
            for task_id, task in self._tasks.items()
        ]

    def delete_task(self, task_id: str) -> bool:
        """删除任务"""
        self._cancel_loop(task_id)
        if task_id in self._tasks:
            del self._tasks[task_id]
            return True
        return False

    def build_db_snapshot(self, task_id: str) -> Optional[Dict[str, Any]]:
        """将内存任务状态打包为可持久化的快照，供 API 层写入 CDCTask 表。"""
        task = self._tasks.get(task_id)
        if not task:
            return None
        config: CDCConfig = task["config"]
        progress: CDCProgress = task["progress"]
        return {
            "status": task["status"].value,
            "config_snapshot": {
                "datasource_id": config.datasource_id,
                "connector_type": config.connector_type,
                "tables": list(config.tables or []),
                "mode": config.mode,
                "watermark_field": config.watermark_field,
                "stable_key_fields": list(config.stable_key_fields or []),
                "polling_interval_seconds": config.polling_interval_seconds,
                "batch_size": config.batch_size,
                "overlap_seconds": config.overlap_seconds,
                "safety_delay_seconds": config.safety_delay_seconds,
                "delete_mode": config.delete_mode,
                "delete_confirmations": config.delete_confirmations,
                "delete_max_count": config.delete_max_count,
                "delete_max_ratio": config.delete_max_ratio,
                "require_stable_identity": config.require_stable_identity,
                "capabilities": dict(config.capabilities or {}),
                "inventory_page_size": config.inventory_page_size,
                "inventory_max_rows": config.inventory_max_rows,
                "native_position": dict(config.native_position or {}),
                "native_slot_name": config.native_slot_name,
                "native_publication_name": config.native_publication_name,
                "native_server_id": config.native_server_id,
                "native_max_batch_events": config.native_max_batch_events,
                "native_flush_seconds": config.native_flush_seconds,
                "native_ddl_debounce_seconds": config.native_ddl_debounce_seconds,
            },
            # ``checkpoints`` 里嵌着源行的原值（``record_inventory[*].row``），关系型源
            # （PostgreSQL / DM 等）会带回 datetime / Decimal / bytes；任务快照要写进
            # ``cdc_tasks`` 的 JSON 列，必须先归一成 JSON 可序列化形态，否则每个轮询周期
            # 都报 ``Object of type datetime is not JSON serializable``，检查点与心跳
            # 永远落不了库（真机 2026-09-21，项目 217 / PostgreSQL 数据源 273）。
            "checkpoints": _json_safe_value(dict(task.get("checkpoints") or {})),
            "progress_snapshot": {
                "events_processed": progress.events_processed,
                "events_pending": progress.events_pending,
                "errors_count": progress.errors_count,
                "last_sync_time": progress.last_sync_time.isoformat() if progress.last_sync_time else None,
                "last_event_time": progress.last_event_time.isoformat() if progress.last_event_time else None,
            },
            "stream_stats": _json_safe_value(dict(task.get("stream") or {})),
        }

    async def restore_from_db(
        self,
        task_id: str,
        source_id: int,
        project_id: int,
        config_snapshot: Dict[str, Any],
        checkpoints: Optional[Dict[str, Any]],
        on_event: Optional[Callable] = None,
        on_checkpoint: Optional[Callable] = None,
        on_incremental_sync: Optional[Callable] = None,
    ) -> bool:
        """从数据库快照恢复一个 CDC 任务并重新启动轮询（用于服务重启恢复）。"""
        checkpoints = dict(checkpoints or {})
        native_position = dict(config_snapshot.get("native_position") or {})
        # 位置检查点在每批提交后写入 checkpoints["__native__"]，恢复时以它为准。
        native_checkpoint = checkpoints.get("__native__") or {}
        if isinstance(native_checkpoint, dict) and native_checkpoint.get("position"):
            native_position = dict(native_checkpoint["position"])
        config = CDCConfig(
            datasource_id=source_id,
            connector_type=config_snapshot.get("connector_type", ""),
            tables=list(config_snapshot.get("tables") or []),
            mode=str(config_snapshot.get("mode") or "cursor"),
            watermark_field=config_snapshot.get("watermark_field"),
            stable_key_fields=list(config_snapshot.get("stable_key_fields") or []),
            polling_interval_seconds=int(config_snapshot.get("polling_interval_seconds") or 10),
            batch_size=int(config_snapshot.get("batch_size") or 1000),
            overlap_seconds=int(config_snapshot.get("overlap_seconds") or 300),
            safety_delay_seconds=int(config_snapshot.get("safety_delay_seconds") or 0),
            delete_mode=str(config_snapshot.get("delete_mode") or "block"),
            delete_confirmations=max(1, int(config_snapshot.get("delete_confirmations") or 2)),
            delete_max_count=max(0, int(config_snapshot.get("delete_max_count") or 1000)),
            delete_max_ratio=max(0, float(config_snapshot.get("delete_max_ratio") or 20)),
            require_stable_identity=bool(config_snapshot.get("require_stable_identity", True)),
            capabilities=dict(config_snapshot.get("capabilities") or {}),
            inventory_page_size=max(1, int(config_snapshot.get("inventory_page_size") or 1000)),
            inventory_max_rows=max(1, int(config_snapshot.get("inventory_max_rows") or 100000)),
            native_position=native_position,
            native_slot_name=config_snapshot.get("native_slot_name"),
            native_publication_name=config_snapshot.get("native_publication_name"),
            native_server_id=config_snapshot.get("native_server_id"),
            native_max_batch_events=int(config_snapshot.get("native_max_batch_events") or 1000),
            native_flush_seconds=float(config_snapshot.get("native_flush_seconds") or 1.0),
            native_ddl_debounce_seconds=float(config_snapshot.get("native_ddl_debounce_seconds") or 5.0),
            on_checkpoint=on_checkpoint,
            on_incremental_sync=on_incremental_sync,
        )
        task = {
            "task_id": task_id,
            "config": config,
            "target_config": {"project_id": project_id, "trigger_source": "restart_recovery"},
            "status": CDCStatus.RUNNING,
            "on_event": on_event,
            "progress": CDCProgress(
                status=CDCStatus.RUNNING,
                last_sync_time=None,
                last_event_time=None,
                events_processed=0,
                events_pending=0,
                errors_count=0,
            ),
            "checkpoints": checkpoints,
            "pending_checkpoint_states": {},
            "pending_delete_keys": {},
            "checkpoint_dirty": False,
            "checkpoint_committed": False,
            "delete_reconciliation": {},
            "stream": {"published": 0, "publish_errors": 0},
            "created_at": datetime.now(),
        }
        self._tasks[task_id] = task
        self._schedule_loop(task_id)
        logger.info("CDC task restored from DB and restarted: %s (source=%s)", task_id, source_id)
        return True


# 全局实例
cdc_service = CDCService()


def select_recoverable_cdc_tasks(rows: List[Any]) -> tuple[List[Any], List[Any]]:
    """从 status=running 的 CDC 任务行中，每个数据源只保留最新一条用于恢复。

    ``rows`` 需已按 (source_id asc, created_at desc) 排序（每组第一条即最新）。
    返回 (to_recover, to_stop)：to_stop 是同一数据源的历史 running 记录，应在恢复
    前收敛为 stopped，避免同一数据源在服务重启后并发订阅 binlog/逻辑复制。
    """
    latest_by_source: Dict[int, Any] = {}
    stale: List[Any] = []
    for row in rows:
        source_id = getattr(row, "source_id", None)
        if source_id not in latest_by_source:
            latest_by_source[source_id] = row
        else:
            stale.append(row)
    return list(latest_by_source.values()), stale


async def _refresh_table_row_counts_from_summary(batch_summary: Dict[str, Any]) -> None:
    """按 CDC 批次摘要增量刷新 table_schemas.row_count（insert +1 / delete -1）。

    关系型数据源行数只在此处随 CDC 事件增量维护；此前 CDC 捕获 insert/delete
    后从不回写 row_count，导致「声明行数 vs 实际行数」漂移（达梦 CUSTOMER 5 vs 7）。
    失败只记日志，不影响 CDC 事件本身的处理与 checkpoint 推进。
    """
    tables = batch_summary.get("tables") if isinstance(batch_summary, dict) else None
    datasource_id = batch_summary.get("datasource_id") if isinstance(batch_summary, dict) else None
    if not datasource_id or not isinstance(tables, list) or not tables:
        return
    try:
        from sqlalchemy import text

        from app.database import async_session

        async with async_session() as db:
            for table in tables:
                if not isinstance(table, dict):
                    continue
                table_name = str(table.get("table_name") or "").strip()
                insert_count = int(table.get("insert_count") or 0)
                delete_count = int(table.get("delete_count") or 0)
                delta = insert_count - delete_count
                if not table_name or delta == 0:
                    continue
                await db.execute(
                    text(
                        "UPDATE table_schemas SET row_count = "
                        "COALESCE(row_count, 0) + :delta, updated_at = now() "
                        "WHERE data_source_id = :ds_id AND table_name = :table_name"
                    ),
                    {"delta": delta, "ds_id": int(datasource_id), "table_name": table_name},
                )
            await db.commit()
    except Exception as exc:
        logger.warning("CDC row_count refresh failed: %s", exc)


def _build_batch_summary(events: list, task: Dict[str, Any]) -> Dict[str, Any]:
    """根据一批 CDCEvent 构建批次摘要，供 on_incremental_sync 回调使用。"""
    tables: Dict[str, Dict[str, int]] = {}
    for e in events:
        table = e.table_name
        if table not in tables:
            tables[table] = {"insert": 0, "update": 0, "delete": 0}
        tables[table][e.event_type.value] += 1

    return {
        "datasource_id": task["config"].datasource_id,
        "batch_size": len(events),
        "event_ids": [str(event.event_id) for event in events],
        "source_positions": [dict(event.source_position or {}) for event in events],
        "tables": [
            {
                "table_name": table,
                "insert_count": counts["insert"],
                "update_count": counts["update"],
                "delete_count": counts["delete"],
            }
            for table, counts in tables.items()
        ],
    }
