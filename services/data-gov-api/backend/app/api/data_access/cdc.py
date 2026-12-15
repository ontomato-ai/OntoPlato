"""数据接入 - CDC 任务路由。"""
import uuid
from datetime import datetime
from typing import List, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import AsyncSessionLocal, get_db
from app.log_config import get_logger
from app.models import User, DataSource, CDCTask
from app.schemas_base import BaseResponse
from app.deps import get_current_user, require_permission
from app.exceptions import NotFoundException, BadRequestException
from app.services.data_sync_plugin_guard import ensure_data_sync_plugin_enabled
from services.cdc_service import cdc_service, CDCConfig
from app.services.project_policy_service import get_project_policy
from services.cdc_policy_adapter import resolve_cdc_runtime_options
from services.cdc_batch_persistence import persist_cdc_incremental_batch
from services.connector_manager import connector_manager
from services.connectors.base import normalize_table_schemas
from services.datasource_secret_service import hydrate_datasource_config
from services.source_capabilities import (
    CapabilityContractError,
    certify_relational_cursor_schema,
    certify_native_cdc,
)
from services.cdc_native.probe import probe_native_cdc
from services.source_schema_contract import canonical_schema_document, canonical_schema_fingerprint

from .helpers import (
    _build_cdc_task_summary, _is_relational_sync_source,
    _build_datasource_sync_readiness_payload,
    _update_datasource_observability,
)
from .helpers import verify_project_access

logger = get_logger(__name__)
router = APIRouter()


class SourceCDCTaskCreateRequest(BaseModel):
    task_name: Optional[str] = Field(default=None, max_length=200)
    tables: Optional[List[str]] = Field(default=None)
    mode: Optional[str] = Field(default=None, pattern="^(cursor|native)$")
    watermark_field: Optional[str] = Field(default=None, max_length=255)
    stable_key_fields: List[str] = Field(default_factory=list, max_length=8)
    polling_interval: Optional[int] = Field(default=None, ge=1, le=3600)
    batch_size: Optional[int] = Field(default=None, ge=1, le=100000)


class SourceCapabilityCertificationRequest(BaseModel):
    tables: List[str] = Field(min_length=1)
    watermark_field: Optional[str] = Field(default=None, max_length=255)
    stable_key_fields: List[str] = Field(default_factory=list, max_length=8)
    mode: str = Field(default="cursor", pattern="^(cursor|native)$")


@router.get("/sources/{datasource_id}/cdc-capabilities")
async def get_datasource_cdc_capabilities(
    datasource_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    datasource = await db.scalar(select(DataSource).where(
        DataSource.id == datasource_id,
        DataSource.project_id == project_id,
    ))
    if datasource is None:
        raise NotFoundException("DataSource", datasource_id)
    config = dict(datasource.config or {})
    return BaseResponse.ok(data={
        "datasource_id": int(datasource.id),
        "connector_type": str(datasource.type or ""),
        "capability_report": dict(config.get("cdc_capabilities") or {}),
    })


@router.post("/sources/{datasource_id}/cdc-capabilities/certify")
async def certify_datasource_cdc_capabilities(
    datasource_id: int,
    request: SourceCapabilityCertificationRequest,
    project_id: int,
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Probe the live relational source and persist an immutable capability report."""
    await verify_project_access(project_id, current_user, db)
    datasource = await db.scalar(select(DataSource).where(
        DataSource.id == datasource_id,
        DataSource.project_id == project_id,
    ).with_for_update())
    if datasource is None:
        raise NotFoundException("DataSource", datasource_id)
    if not _is_relational_sync_source(datasource) or datasource.status != "connected":
        raise BadRequestException("能力认证仅支持已连接的关系型数据库数据源")
    hydrated = await hydrate_datasource_config(
        db,
        project_id=project_id,
        connector_key=str(datasource.type or ""),
        config=datasource.config or {},
        datasource_id=datasource_id,
    )
    connector = connector_manager.get_connector(datasource.type, hydrated)
    schemas = []
    try:
        schemas = normalize_table_schemas(await connector.fetch_schemas())
        for table in request.tables:
            await connector.preview_data(str(table), limit=1, offset=0)
    except Exception as exc:
        raise BadRequestException(f"数据源能力探测失败: {exc}") from exc
    finally:
        try:
            await connector.close()
        except Exception:
            pass

    certified_mode = str(request.mode or "cursor").strip().lower()
    if certified_mode == "native":
        # 原生 CDC 认证：探测 binlog / 逻辑复制，不要求水位字段。
        probe = await probe_native_cdc(str(datasource.type or ""), hydrated, tables=list(request.tables or []))
        try:
            report = certify_native_cdc(str(datasource.type or ""), probe=probe)
        except CapabilityContractError as exc:
            raise BadRequestException(str(exc)) from exc
    else:
        # 游标轮询认证：水位字段 + 稳定身份字段必须显式提供。
        if not request.watermark_field:
            raise BadRequestException("游标认证必须配置 watermark_field")
        try:
            report = certify_relational_cursor_schema(
                str(datasource.type or ""),
                schemas=schemas,
                selected_tables=request.tables,
                watermark_field=request.watermark_field,
                stable_key_fields=request.stable_key_fields,
            )
        except CapabilityContractError as exc:
            raise BadRequestException(str(exc)) from exc
    now = datetime.now().isoformat()
    schema_document = canonical_schema_document(schemas, connector_type=str(datasource.type or ""))
    report.update({
        "certified": True,
        "certified_at": now,
        "certified_mode": certified_mode,
        "schema_fingerprint": canonical_schema_fingerprint(schema_document),
        "full_inventory": callable(getattr(connector, "preview_data", None)),
        "delete_reconciliation": callable(getattr(connector, "preview_data", None)),
    })
    config = dict(datasource.config or {})
    config.update({
        "cdc_capabilities": report,
        "cdc_mode": certified_mode,
        "cdc_tables": [str(value) for value in request.tables],
        "cdc_watermark_field": str(request.watermark_field) if request.watermark_field else None,
        "cdc_stable_key_fields": [str(value) for value in request.stable_key_fields],
    })
    datasource.config = config
    await db.commit()
    return BaseResponse.ok(message="数据源增量能力认证完成", data={
        "datasource_id": int(datasource.id),
        "capability_report": report,
    })


async def _converge_stale_source_cdc_tasks(db: AsyncSession, source_id: int) -> int:
    """把同一数据源的旧活跃（running/paused）CDC 任务收敛为 stopped。

    每个数据源同一时刻最多一个活跃任务；历史「启动」新建记录时未收敛旧任务，
    导致服务重启时同一数据源并发恢复多条 running。返回被收敛的记录数。
    """
    stale_rows = (await db.execute(
        select(CDCTask).where(
            CDCTask.source_id == source_id,
            CDCTask.status.in_(["running", "paused"]),
        )
    )).scalars().all()
    if not stale_rows:
        return 0
    now = datetime.now()
    for stale in stale_rows:
        stale.status = "stopped"
        if stale.stopped_at is None:
            stale.stopped_at = now
    return len(stale_rows)


@router.post("/sources/{datasource_id}/cdc")
async def create_datasource_cdc_task(
    datasource_id: int,
    request: SourceCDCTaskCreateRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """在数据接入模块创建并启动数据源级 CDC 任务。"""
    ensure_data_sync_plugin_enabled()
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id,
        )
    )
    datasource = result.scalar_one_or_none()
    if not datasource:
        raise NotFoundException("DataSource", datasource_id)
    if not _is_relational_sync_source(datasource):
        raise BadRequestException("当前仅支持关系型数据库数据源创建 CDC 任务")
    if datasource.status != "connected":
        raise BadRequestException("请先确保数据源连接成功后再启动 CDC")
    datasource_config = dict(datasource.config or {})
    # The source-change policy is the default for cursor identity and safety
    # settings. Explicit task parameters and connector-specific datasource
    # values still take precedence for a one-off task creation request.
    project_policy = await get_project_policy(db, project_id)
    runtime_options = resolve_cdc_runtime_options(project_policy, datasource_config)
    if not runtime_options["source_change_enabled"]:
        raise BadRequestException("当前数据源变更策略已停用监测，不能启动 CDC")
    legacy_cdc_enabled = bool(datasource_config.get("enable_cdc"))
    policy_cdc_enabled = runtime_options["data_mode"] in {"polling", "cdc", "hybrid"}
    if not legacy_cdc_enabled and not policy_cdc_enabled:
        raise BadRequestException(
            "当前数据源未启用数据变更监测，请在变更策略中将数据变更模式配置为游标轮询、CDC 或轮询 + CDC"
        )
    tables = list(request.tables if request.tables is not None else runtime_options["tables"] or [])
    mode = str(request.mode or datasource_config.get("cdc_mode") or "cursor").strip().lower()
    watermark_field = str(
        request.watermark_field or runtime_options["watermark_field"] or ""
    ).strip()
    stable_key_fields = [
        str(value).strip()
        for value in (request.stable_key_fields or runtime_options["stable_key_fields"])
        if str(value).strip()
    ]
    capability_report = dict(runtime_options.get("capabilities") or {})
    if mode == "cursor" and (not watermark_field or not stable_key_fields):
        raise BadRequestException("游标增量必须显式配置 watermark_field 和 stable_key_fields")
    if mode == "cursor" and not capability_report.get("cursor_incremental"):
        raise BadRequestException(
            "当前数据源尚未通过游标增量能力认证，请先完成 connector capability probe/certify"
        )
    if mode == "native":
        if not stable_key_fields:
            raise BadRequestException("原生 CDC 增量同步必须配置 stable_key_fields 用于行身份识别")
        if not capability_report.get("native_cdc") or not capability_report.get("transaction_position"):
            raise BadRequestException(
                "当前数据源尚未通过原生 CDC 能力认证，请在变更策略中完成 binlog/逻辑复制能力认证后重试"
            )

    # polling_interval：优先请求参数 → 数据源配置 cdc_polling_interval → 项目策略 schemaBufferWindow 映射 → 默认 10s
    if runtime_options["data_mode"] not in {"polling", "cdc", "hybrid"}:
        raise BadRequestException(
            "当前数据源变更策略未启用数据变更监测，请先将 sourceChange.data.mode 配置为游标轮询、CDC 或轮询 + CDC"
        )
    polling_interval = request.polling_interval or runtime_options["polling_interval_seconds"]
    batch_size = request.batch_size or int(datasource_config.get("cdc_batch_size") or 1000)
    # Keep the task snapshot bound to the normalized policy adapter. The
    # explicit request still wins for cadence and batch size above.
    source_policy_revision = runtime_options["source_policy_revision"]
    overlap_seconds = runtime_options["overlap_seconds"]
    safety_delay_seconds = runtime_options["safety_delay_seconds"]
    delete_mode = runtime_options["delete_mode"]
    delete_confirmations = runtime_options["delete_confirmations"]
    delete_max_count = runtime_options["delete_max_count"]
    delete_max_ratio = runtime_options["delete_max_ratio"]
    require_stable_identity = runtime_options["require_stable_identity"]
    cdc_capabilities = runtime_options["capabilities"]
    inventory_page_size = runtime_options["inventory_page_size"]
    inventory_max_rows = runtime_options["inventory_max_rows"]

    async def _on_incremental_sync(datasource_id: int, batch_size: int, tables: list, event_ids: list | None = None, source_positions: list | None = None):
        """Persist one source revision and hand the batch to the normal release scheduler."""
        table_names = [t["table_name"] for t in tables]
        total_inserts = sum(t.get("insert_count", 0) for t in tables)
        total_updates = sum(t.get("update_count", 0) for t in tables)
        total_deletes = sum(t.get("delete_count", 0) for t in tables)
        logger.info(
            f"CDC batch sync signal: datasource_id={datasource_id} batch_size={batch_size} "
            f"tables={table_names} inserts={total_inserts} updates={total_updates} deletes={total_deletes}"
        )
        await persist_cdc_incremental_batch(
            project_id=int(project_id),
            source_policy_revision=source_policy_revision,
            delete_mode=delete_mode,
            datasource_id=int(datasource_id),
            batch_size=int(batch_size),
            tables=tables,
            event_ids=event_ids,
            source_positions=source_positions,
        )

    task_id = str(uuid.uuid4())

    async def _on_checkpoint(snapshot: dict):
        """Persist only after the CDC service commits a complete batch."""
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

    config = CDCConfig(
        datasource_id=datasource.id,
        connector_type=datasource.type or "",
        tables=tables,
        mode=mode,
        watermark_field=watermark_field,
        stable_key_fields=stable_key_fields,
        polling_interval_seconds=polling_interval,
        batch_size=batch_size,
        overlap_seconds=overlap_seconds,
        safety_delay_seconds=safety_delay_seconds,
        delete_mode=delete_mode,
        delete_confirmations=delete_confirmations,
        delete_max_count=delete_max_count,
        delete_max_ratio=delete_max_ratio,
        require_stable_identity=require_stable_identity,
        capabilities=cdc_capabilities,
        inventory_page_size=inventory_page_size,
        inventory_max_rows=inventory_max_rows,
        native_position=dict(
            ((datasource_config.get("cdc_capabilities") or {}).get("certification_context") or {}).get("position") or {}
        ),
        native_server_id=datasource_config.get("cdc_native_server_id"),
        on_incremental_sync=_on_incremental_sync,
        on_checkpoint=_on_checkpoint,
    )
    await cdc_service.create_task(
        task_id=task_id,
        config=config,
        target_config={
            "project_id": project_id,
            "trigger_source": "data_access",
            "datasource_name": datasource.name,
        },
    )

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

    # 持久化 CDCTask 到数据库，支持重启恢复
    snapshot = cdc_service.build_db_snapshot(task_id)
    # 收敛同数据源的旧活跃任务：每个数据源同一时刻只允许一个 running/paused 任务，
    # 否则服务重启时会把历史 running 全部恢复、并发订阅 binlog/逻辑复制。
    await _converge_stale_source_cdc_tasks(db, datasource.id)
    cdc_task_record = CDCTask(
        task_id=task_id,
        source_id=datasource.id,
        project_id=project_id,
        status="running",
        config_snapshot=snapshot.get("config_snapshot") if snapshot else {},
        checkpoints=snapshot.get("checkpoints") if snapshot else {},
        progress_snapshot=snapshot.get("progress_snapshot") if snapshot else {},
        stream_stats=snapshot.get("stream_stats") if snapshot else {},
        started_at=datetime.now(),
    )
    db.add(cdc_task_record)
    await db.commit()

    # Persist the durable task row before scheduling the first poll. This
    # closes the race where a fast source observation invokes the checkpoint
    # callback before its CDCTask record exists.
    await cdc_service.start_task(task_id, on_event=_on_cdc_event)

    latest_summary = await cdc_service.build_task_summary(task_id)
    readiness = await _build_datasource_sync_readiness_payload(
        db,
        project_id=project_id,
        datasource=datasource,
    )
    return BaseResponse.ok(
        message="CDC 任务已启动",
        data={
            "task": _build_cdc_task_summary(latest_summary),
            "sync_readiness": readiness,
        },
    )


@router.get("/sources/{datasource_id}/cdc")
async def get_datasource_cdc_status(
    datasource_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ensure_data_sync_plugin_enabled()
    """获取数据源级 CDC 状态摘要。"""
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id,
        )
    )
    datasource = result.scalar_one_or_none()
    if not datasource:
        raise NotFoundException("DataSource", datasource_id)
    latest_summary = await cdc_service.get_latest_task_summary_for_datasource(datasource_id)

    # 若内存中无任务（服务重启），从数据库补充最近一条 CDCTask 记录
    if not latest_summary:
        db_task = await db.scalar(
            select(CDCTask)
            .where(CDCTask.source_id == datasource_id, CDCTask.project_id == project_id)
            .order_by(CDCTask.created_at.desc())
        )
        if db_task:
            latest_summary = {
                "task_id": db_task.task_id,
                "datasource_id": datasource_id,
                "tables": (db_task.config_snapshot or {}).get("tables", []),
                "mode": (db_task.config_snapshot or {}).get("mode"),
                "polling_interval_seconds": (db_task.config_snapshot or {}).get("polling_interval_seconds"),
                "batch_size": (db_task.config_snapshot or {}).get("batch_size"),
                # 服务重启后内存任务不在，状态以 DB 为准（如之前是 running，标记为 stopped）
                "status": "stopped" if db_task.status == "running" else db_task.status,
                "progress": db_task.progress_snapshot or {},
                "stream": db_task.stream_stats or {},
                "created_at": db_task.created_at.isoformat() if db_task.created_at else None,
            }

    readiness = await _build_datasource_sync_readiness_payload(
        db,
        project_id=project_id,
        datasource=datasource,
    )
    return BaseResponse.ok(
        data={
            "task": _build_cdc_task_summary(latest_summary),
            "sync_readiness": readiness,
        }
    )


@router.post("/sources/{datasource_id}/cdc/{action}")
async def operate_datasource_cdc_task(
    datasource_id: int,
    action: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ensure_data_sync_plugin_enabled()
    """对数据源最近的 CDC 任务执行 pause/resume/stop。"""
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id,
        )
    )
    datasource = result.scalar_one_or_none()
    if not datasource:
        raise NotFoundException("DataSource", datasource_id)
    latest_summary = await cdc_service.get_latest_task_summary_for_datasource(datasource_id)
    if not latest_summary:
        raise BadRequestException("当前数据源没有可操作的 CDC 任务")
    task_id = latest_summary["task_id"]

    if action == "resume":
        project_policy = await get_project_policy(db, project_id)
        runtime_options = resolve_cdc_runtime_options(project_policy, datasource.config or {})
        if not runtime_options["source_change_enabled"]:
            raise BadRequestException("当前数据源变更策略已停用监测，不能恢复 CDC")
        if runtime_options["data_mode"] not in {"cdc", "hybrid"}:
            raise BadRequestException("当前数据源变更策略未启用 CDC/混合数据监测，不能恢复 CDC")

    if action == "pause":
        success = await cdc_service.pause_task(task_id)
        message = "CDC 任务已暂停"
        new_status = "paused"
    elif action == "resume":
        success = await cdc_service.resume_task(task_id)
        message = "CDC 任务已恢复"
        new_status = "running"
    elif action == "stop":
        success = await cdc_service.stop_task(task_id)
        message = "CDC 任务已停止"
        new_status = "stopped"
    else:
        raise BadRequestException("不支持的 CDC 操作")

    if not success:
        raise BadRequestException("CDC 任务操作失败")

    # 更新 CDCTask 表状态
    db_task = await db.scalar(select(CDCTask).where(CDCTask.task_id == task_id))
    if db_task:
        db_task.status = new_status
        if new_status == "stopped":
            db_task.stopped_at = datetime.now()
        snapshot = cdc_service.build_db_snapshot(task_id)
        if snapshot:
            db_task.checkpoints = snapshot.get("checkpoints", db_task.checkpoints)
            db_task.progress_snapshot = snapshot.get("progress_snapshot", db_task.progress_snapshot)
            db_task.stream_stats = snapshot.get("stream_stats", db_task.stream_stats)
        await db.commit()

    latest_summary = await cdc_service.get_latest_task_summary_for_datasource(datasource_id)
    readiness = await _build_datasource_sync_readiness_payload(
        db,
        project_id=project_id,
        datasource=datasource,
    )
    return BaseResponse.ok(
        message=message,
        data={
            "task": _build_cdc_task_summary(latest_summary),
            "sync_readiness": readiness,
        },
    )


@router.post("/sources/{datasource_id}/scan-data-change")
async def scan_datasource_data_change(
    datasource_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动触发一次数据变更扫描：立即拉取当前数据变更并生成待确认批次。

    与「启动增量监测」（创建持续任务）不同，本接口是一次性扫描入口：游标轮询
    数据源会立即确保/触发一轮游标拉取；原生 CDC 数据源因事件实时推送，仅返回
    当前监测状态，避免与持续任务重复。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.scalar(select(DataSource).where(
        DataSource.id == datasource_id,
        DataSource.project_id == project_id,
    ))
    if datasource is None:
        raise NotFoundException("DataSource", datasource_id)
    if not _is_relational_sync_source(datasource) or datasource.status != "connected":
        raise BadRequestException("仅支持已连接的关系型数据库数据源扫描数据变更")

    project_policy = await get_project_policy(db, project_id)
    try:
        runtime_options = resolve_cdc_runtime_options(project_policy, dict(datasource.config or {}))
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    if not runtime_options["source_change_enabled"]:
        raise BadRequestException("当前数据源变更策略已停用监测，不能扫描数据变更")
    data_mode = str(runtime_options["data_mode"] or "disabled").strip().lower()
    if data_mode not in {"polling", "cdc", "hybrid"}:
        raise BadRequestException(
            "当前数据源未启用数据变更监测，请先在「变更策略 → 数据变更监测」中配置数据变更模式"
        )

    task_id = None
    if data_mode in {"polling", "hybrid"}:
        # 游标轮询（含 hybrid 的轮询兜底）：立即确保一轮游标拉取任务存在并触发第一轮。
        from services.source_cursor_poller import ensure_cursor_polling_task
        task_id = await ensure_cursor_polling_task(
            db,
            project_id=int(project_id),
            datasource=datasource,
        )
        message = (
            "数据变更扫描已触发，正在拉取最新数据变更并生成待确认批次"
            if task_id
            else "游标轮询任务已在运行，最新数据变更会持续拉取为待确认批次"
        )
    else:
        # 原生 CDC（cdc）：数据变更由 binlog/逻辑复制实时推送，扫描等价于确认监测在跑。
        latest = await cdc_service.get_latest_task_summary_for_datasource(datasource_id)
        if latest:
            task_id = latest.get("task_id")
            message = "原生 CDC 持续监测中，数据变更事件会实时推送为待确认批次"
        else:
            raise BadRequestException("原生 CDC 数据变更监测尚未启动，请先点击「启动增量监测」")

    readiness = await _build_datasource_sync_readiness_payload(
        db,
        project_id=project_id,
        datasource=datasource,
    )
    return BaseResponse.ok(
        message=message,
        data={
            "task_id": task_id,
            "data_mode": data_mode,
            "sync_readiness": readiness,
        },
    )
