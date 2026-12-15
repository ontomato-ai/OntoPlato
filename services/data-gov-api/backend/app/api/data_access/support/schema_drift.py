"""Schema Drift 与同步就绪辅助函数。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import BadRequestException
from app.models import DataSource, SchemaChange, SyncTask, TableSchema
from app.schemas_base import SchemaChangeResponse
from app.services.project_policy_service import get_project_policy
from services.cdc_service import cdc_service
from app.services.ontology_mapping_service import ontology_mapping_service
from services.connector_manager import connector_manager
from services.connectors.base import TableSchema as ConnectorTableSchema, normalize_table_schemas
from services.schema_drift_detector import (
    SchemaColumn as DriftSchemaColumn,
    SchemaTable as DriftSchemaTable,
    Severity as DriftSeverity,
    schema_drift_detector,
)

from .serializers import _build_cdc_task_summary, _build_sync_task_summary, _is_relational_sync_source
from .source_analysis_payloads import RELATIONAL_SYNC_SOURCE_TYPES


PENDING_SCHEMA_CHANGE_STATUSES = (
    "detected",
    "classified",
    "waiting_approval",
    "auto_approved",
    "applying",
    "blocked",
    "failed",
)

async def _build_schema_change_response(
    db: AsyncSession,
    change: SchemaChange,
) -> Dict[str, Any]:
    payload = SchemaChangeResponse.model_validate(change).model_dump()
    payload.update({
        "kind": "schema_change",
        "detail_ref": f"schema_change:{int(change.id)}",
        "action_state": "review" if str(change.status or "").lower() in {
            "detected", "classified", "waiting_approval", "auto_approved", "blocked", "failed"
        } else "read_only",
    })
    return payload


def _update_datasource_observability(
    datasource: DataSource,
    *,
    schema_refresh: Optional[Dict[str, Any]] = None,
    drift_scan: Optional[Dict[str, Any]] = None,
    cdc_invalidation: Optional[Dict[str, Any]] = None,
    cdc_event: Optional[Dict[str, Any]] = None,
) -> None:
    config = dict(datasource.config or {})
    observability = dict(config.get("observability") or {})
    if schema_refresh is not None:
        observability["latest_schema_refresh"] = schema_refresh
    if drift_scan is not None:
        observability["latest_drift_scan"] = drift_scan
    if cdc_invalidation is not None:
        observability["latest_cdc_invalidation"] = cdc_invalidation
    if cdc_event is not None:
        observability["latest_cdc_event"] = cdc_event
    config["observability"] = observability
    datasource.config = config


def _is_cdc_active_status(status: Optional[str]) -> bool:
    return status in {"running", "paused"}


def _bool_from_mixed(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def _build_drift_table_from_columns(
    *,
    table_name: str,
    comment: str,
    columns: List[Dict[str, Any]],
    foreign_keys: List[Dict[str, Any]],
    primary_key: Optional[str] = None,
    primary_keys: Optional[List[str]] = None,
    indexes: Optional[List[Dict[str, Any]]] = None,
    physical_id: Optional[str] = None,
) -> DriftSchemaTable:
    resolved_primary_keys: List[str] = list(primary_keys or [])
    if primary_key and primary_key not in resolved_primary_keys:
        resolved_primary_keys.append(primary_key)
    drift_columns: List[DriftSchemaColumn] = []
    for raw_column in columns or []:
        column_name = raw_column.get("name") or raw_column.get("column_name")
        if not column_name:
            continue
        is_primary_key = _bool_from_mixed(raw_column.get("is_primary_key") or raw_column.get("primary_key"), False)
        if is_primary_key and column_name not in resolved_primary_keys:
            resolved_primary_keys.append(column_name)
        drift_columns.append(
            DriftSchemaColumn(
                name=column_name,
                data_type=str(raw_column.get("type") or raw_column.get("data_type") or "unknown"),
                nullable=_bool_from_mixed(raw_column.get("nullable"), True),
                is_primary_key=is_primary_key,
                is_foreign_key=_bool_from_mixed(raw_column.get("is_foreign_key"), False),
                default_value=raw_column.get("default") or raw_column.get("default_value"),
                comment=str(raw_column.get("comment") or ""),
                physical_id=str(raw_column.get("physical_id") or raw_column.get("field_id") or "") or None,
                length=raw_column.get("length") or raw_column.get("max_length"),
                precision=raw_column.get("precision"),
                scale=raw_column.get("scale"),
            )
        )
    return DriftSchemaTable(
        table_name=table_name,
        comment=comment or "",
        columns=drift_columns,
        primary_keys=resolved_primary_keys,
        foreign_keys=foreign_keys or [],
        indexes=indexes or [],
        physical_id=physical_id,
    )


def _orm_table_schema_to_drift_table(schema: TableSchema) -> DriftSchemaTable:
    return _build_drift_table_from_columns(
        table_name=schema.table_ref or (f"{schema.schema_name}.{schema.table_name}" if schema.schema_name else schema.table_name),
        comment=schema.table_comment or "",
        columns=list(schema.columns or []),
        foreign_keys=list(schema.foreign_keys or []),
        primary_keys=list(schema.primary_key or []),
        indexes=list(schema.indexes or []),
        physical_id=str(getattr(schema, "semantic_metadata", {}).get("physical_id") or "") or None,
    )


def _connector_table_schema_to_drift_table(schema: ConnectorTableSchema) -> DriftSchemaTable:
    # 表的稳定物理身份可能落在 dataclass 字段（``physical_id``）或
    # ``semantic_metadata['physical_id']``（PostgreSQL 连接器的约定，落库侧也只保留
    # semantic_metadata）。两处都读，保证"当前结构"与"基线快照"两侧拿到同一身份。
    metadata = getattr(schema, "semantic_metadata", {}) or {}
    return _build_drift_table_from_columns(
        table_name=schema.table_ref or (f"{schema.schema_name}.{schema.table_name}" if schema.schema_name else schema.table_name),
        comment=schema.comment or "",
        columns=list(schema.columns or []),
        foreign_keys=list(schema.foreign_keys or []),
        primary_key=schema.primary_key,
        indexes=list(schema.indexes or []),
        physical_id=str(
            getattr(schema, "physical_id", "") or metadata.get("physical_id") or ""
        ) or None,
    )


def _map_drift_severity_to_risk_level(severity: DriftSeverity) -> str:
    if severity == DriftSeverity.CRITICAL:
        return "high"
    if severity == DriftSeverity.WARNING:
        return "medium"
    return "low"


def normalize_risk_level(risk_level: Optional[str]) -> str:
    """将各种风险等级表示归一化为 high/medium/low。

    支持的输入格式：
    - high/medium/low（标准格式，来自 SchemaDriftDetector）
    - L1/L2 → high, L3 → medium, L4/L5 → low（RemoteOperation 格式）
    - critical → high（聚合风险格式）
    - None/空字符串/未知值 → low（安全默认值）
    """
    if not risk_level:
        return "low"
    v = risk_level.strip().lower()
    if v in {"high", "critical", "l1", "l2"}:
        return "high"
    if v in {"medium", "l3"}:
        return "medium"
    if v in {"low", "l4", "l5"}:
        return "low"
    return "low"


def _schema_change_signature(change_type: str, table_name: Optional[str], column_name: Optional[str]) -> str:
    return f"{change_type}::{table_name or ''}::{column_name or ''}"


def _resolve_default_sync_mode(datasource: DataSource, project_policy: Dict[str, Any]) -> str:
    """根据项目策略与数据源能力推导默认同步模式。"""
    config = dict(datasource.config or {})
    defaults = dict((project_policy or {}).get("dataAccessDefaults") or {})
    source_type = (datasource.type or "").lower()
    cdc_enabled = bool(config.get("enable_cdc"))
    if not cdc_enabled:
        return "full"
    if source_type == "polardb" and defaults.get("polarDefaultMode") == "仅结构快照":
        return "full"
    if bool((project_policy or {}).get("autoIncremental")):
        return "incremental"
    return "full"


def _build_sync_readiness(
    datasource: DataSource,
    *,
    table_count: int,
    pending_changes: List[SchemaChange],
    project_policy: Dict[str, Any],
    latest_cdc_task: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构建数据源同步可执行性摘要。"""
    blockers: List[str] = []
    warnings: List[str] = []
    defaults = dict((project_policy or {}).get("dataAccessDefaults") or {})
    supported = _is_relational_sync_source(datasource)
    datasource_config = dict(datasource.config or {})
    legacy_cdc_enabled = bool(datasource_config.get("enable_cdc"))
    try:
        from services.source_change_policy import resolve_source_change_policy

        resolved_source_policy, _source_policy_revision = resolve_source_change_policy(
            project_policy,
            datasource_config,
        )
        policy_data_mode = str(
            (resolved_source_policy.get("data") or {}).get("mode") or "disabled"
        ).strip().lower()
    except (TypeError, ValueError):
        policy_data_mode = "disabled"
    cdc_enabled = legacy_cdc_enabled or policy_data_mode in {"cdc", "hybrid"}
    cdc_active = _is_cdc_active_status((latest_cdc_task or {}).get("status"))

    if not supported:
        blockers.append("当前仅支持关系型数据库数据源执行同步任务")
    if datasource.status != "connected":
        blockers.append("请先确保数据源连接成功")
    if table_count <= 0:
        blockers.append("请先执行元数据同步，生成最新 Schema 镜像")
    if pending_changes:
        warnings.append("当前数据源存在待处理结构变更，系统将按现有可用元数据继续执行，并把变更影响推送给 Harness Agent 处理")
    elif defaults.get("schemaBufferWindow") not in {None, "", "即时"}:
        warnings.append(f"项目已启用变更缓冲窗口：{defaults.get('schemaBufferWindow')}（结构变更 + 数据变更轮询间隔）")
    if cdc_enabled and not cdc_active and bool((project_policy or {}).get("autoIncremental")):
        warnings.append("项目默认启用自动增量，但当前增量监听尚未运行")

    pending_high_risk = sum(1 for change in pending_changes if (change.risk_level or "").lower() == "high")
    default_sync_mode = _resolve_default_sync_mode(datasource, project_policy)
    return {
        "supported": supported,
        "ready": len(blockers) == 0,
        "default_sync_mode": default_sync_mode,
        "blockers": blockers,
        "warnings": warnings,
        "pending_schema_change_count": len(pending_changes),
        "pending_high_risk_change_count": pending_high_risk,
        "cdc_enabled": cdc_enabled,
        "cdc_active": cdc_active,
        "cdc_task": _build_cdc_task_summary(latest_cdc_task),
        "sync_policy_summary": {
            "auto_incremental": bool((project_policy or {}).get("autoIncremental")),
            "schema_buffer_window": defaults.get("schemaBufferWindow"),
            "polar_default_mode": defaults.get("polarDefaultMode"),
        },
    }


async def _build_datasource_sync_readiness_payload(
    db: AsyncSession,
    *,
    project_id: int,
    datasource: DataSource,
) -> Dict[str, Any]:
    """按当前数据库状态计算数据源同步可执行性摘要。"""
    schema_result = await db.execute(
        select(TableSchema).where(TableSchema.data_source_id == datasource.id)
    )
    tables = schema_result.scalars().all()
    changes_result = await db.execute(
        select(SchemaChange).where(
            SchemaChange.data_source_id == datasource.id,
            SchemaChange.status.in_(PENDING_SCHEMA_CHANGE_STATUSES),
        )
    )
    pending_changes = changes_result.scalars().all()
    project_policy = await get_project_policy(db, project_id)
    latest_cdc_task = await cdc_service.get_latest_task_summary_for_datasource(datasource.id)
    return _build_sync_readiness(
        datasource,
        table_count=len(tables),
        pending_changes=pending_changes,
        project_policy=project_policy,
        latest_cdc_task=latest_cdc_task,
    )


async def _retired_scan_datasource_schema_drift(  # 已退役（2026-09-21）：勿再修改本函数
    db: AsyncSession,
    *,
    project_id: int,
    datasource: DataSource,
    requester_id: Optional[int] = None,
) -> Dict[str, Any]:
    """【已退役】基于 `table_schemas` 缓存的旧版结构变更扫描，保留仅为历史对照。

    **生产实现在 `app/api/data_access/schema.py::_scan_datasource_schema_drift()`**
    （观测服务 + 不可变快照 + 提案分类/apply 链路），由 `/schema-drift/scan` 端点与
    beat 任务调用；同名定义在 `schema.py` 里把本函数的 re-export 遮蔽了，所以这份代码
    从来没有生效过。真机 2026-09-21 排查 PostgreSQL rename 误报时先改到了这里、
    白改一轮——已从 `helpers.py` 的再导出中移除，函数改名以杜绝同名混淆。
    """
    baseline_result = await db.execute(
        select(TableSchema).where(TableSchema.data_source_id == datasource.id)
    )
    baseline_schemas = baseline_result.scalars().all()
    baseline_map = {
        (schema.table_ref or (f"{schema.schema_name}.{schema.table_name}" if schema.schema_name else schema.table_name)): schema
        for schema in baseline_schemas
    }

    connector = connector_manager.get_connector(datasource.type, datasource.config)
    try:
        fetched_schemas = normalize_table_schemas(await connector.fetch_schemas())
    except Exception as exc:
        await connector.close()
        raise BadRequestException(f"无法连接数据源执行结构变更扫描: {exc}") from exc
    await connector.close()

    comparison = schema_drift_detector.compare_schemas(
        datasource.name,
        [_connector_table_schema_to_drift_table(schema) for schema in fetched_schemas],
        [_orm_table_schema_to_drift_table(schema) for schema in baseline_schemas],
    )

    existing_changes_result = await db.execute(
        select(SchemaChange).where(
            SchemaChange.project_id == project_id,
            SchemaChange.data_source_id == datasource.id,
            SchemaChange.status == "detected",
        )
    )
    existing_signatures = {
        _schema_change_signature(change.change_type, change.table_name, change.column_name)
        for change in existing_changes_result.scalars().all()
    }

    new_changes = 0
    for drift in comparison.drifts:
        signature = _schema_change_signature(
            drift.drift_type.value,
            drift.table_name,
            drift.column_name,
        )
        if signature in existing_signatures:
            continue
        change = SchemaChange(
            project_id=project_id,
            data_source_id=datasource.id,
            source_name=datasource.name,
            change_type=drift.drift_type.value,
            table_name=drift.table_name,
            column_name=drift.column_name,
            description=drift.description,
            risk_level=_map_drift_severity_to_risk_level(drift.severity),
            status="detected",
            ai_suggestion=drift.recommendation,
        )
        db.add(change)
        existing_signatures.add(signature)
        new_changes += 1

    _update_datasource_observability(
        datasource,
        drift_scan={
            "executed_at": datetime.now().isoformat(),
            "status": "success",
            "scanned_tables": len(fetched_schemas),
            "baseline_tables": len(baseline_schemas),
            "detected_changes": len(comparison.drifts),
            "new_changes": new_changes,
            "risk_level": comparison.risk_level,
            "compatibility_issue_count": len(comparison.compatibility_issues or []),
        },
    )

    invalidation_summary = {"impacted_mappings": 0, "invalidated_rule_versions": 0, "mapping_definition_ids": []}
    ontology_affected = 0
    sync_tasks_stale = 0
    if comparison.drifts:
        invalidation_summary = await ontology_mapping_service.invalidate_mapping_rules_for_schema_changes(
            db,
            project_id=project_id,
            datasource_id=datasource.id,
            changes=[
                {
                    "type": drift.drift_type.value,
                    "table": drift.table_name,
                    "field": drift.column_name,
                }
                for drift in comparison.drifts
            ],
        )
        from services.change_execution_service import change_execution_service
        for drift in comparison.drifts:
            dt = drift.drift_type.value
            if dt in ("table_removed", "table_renamed", "pk_changed"):
                ontology_affected += await change_execution_service._mark_ontology_nodes_affected(
                    project_id, drift.table_name
                )
            elif dt in ("column_removed", "column_renamed", "column_type_changed"):
                ontology_affected += await change_execution_service._mark_ontology_nodes_affected(
                    project_id, drift.table_name, drift.column_name
                )
            if dt in ("table_removed", "table_renamed", "pk_changed"):
                sync_tasks_stale += await change_execution_service._mark_sync_tasks_stale(
                    project_id, datasource.id
                )

    await db.commit()
    readiness = await _build_datasource_sync_readiness_payload(
        db,
        project_id=project_id,
        datasource=datasource,
    )

    return {
        "datasource_id": datasource.id,
        "datasource_name": datasource.name,
        "scanned_tables": len(fetched_schemas),
        "baseline_tables": len(baseline_schemas),
        "new_changes": new_changes,
        "detected_changes": len(comparison.drifts),
        "risk_level": comparison.risk_level,
        "compatibility_issues": comparison.compatibility_issues,
        "sync_readiness": readiness,
        "baseline_missing": len(baseline_map) == 0,
        "mapping_invalidation": invalidation_summary,
        "ontology_nodes_marked_review": ontology_affected,
        "sync_tasks_marked_stale": sync_tasks_stale,
    }
