"""数据接入响应序列化辅助函数。"""
from typing import Any, Dict, List, Optional

from app.exceptions import BadRequestException
from app.models import (
    ArtifactBundle, ArtifactItem, ConfirmedLogicalTable, DataSource,
    LogicalTableCandidate, SyncTask, TableSchema,
)
from app.schemas import ConnectionTestMetadataResponse, ConnectionTestResponse
from app.schemas_base import (
    ArtifactBundleSummaryResponse, ArtifactItemResponse,
    ConfirmedLogicalTableResponse,
    LogicalTableCandidateResponse, TableSchemaResponse, TableSchemasResponse,
)
from services.api_sources.identity import is_api_source_type
from services.connectors.base import normalize_table_schema

from .source_analysis_payloads import (
    API_SOURCE_TYPES, DATABASE_SOURCE_TYPES, FILE_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES, RELATIONAL_SYNC_SOURCE_TYPES,
    _default_datasource_capabilities,
)


# ============ 每表「数据量」取得口径 ============
# 2026-11-06：数据源树要显示每个表的数据量，但不同来源的 `row_count` 语义并不同：
# - 文件/本地结构化源在解析或物化时逐行计数，落库值就是精确行数；
# - 在线关系型优先取数据字典统计（pg_class / TABLE_ROWS / NUM_ROWS / sys.partitions），
#   统计为 0 或缺失时才回退一次精确 COUNT（连接器内已做，这里不再额外 COUNT）；
# - API 源写 provider 上报的 total_count；
# - 视图没有统计信息、连接器不跑 COUNT(*)，行数未知，历史缓存里还可能残留 0。
# 光给数值会让前端把「估算」和「未知」当精确值展示，所以额外下发 `row_count_kind`。
# 未知一律 unknown，绝不把「不知道」表达成 0（未知 ≠ 空表）。
ROW_COUNT_KIND_EXACT = "exact"
ROW_COUNT_KIND_ESTIMATED = "estimated"
ROW_COUNT_KIND_REPORTED = "reported"
ROW_COUNT_KIND_UNKNOWN = "unknown"
ROW_COUNT_KINDS = frozenset({
    ROW_COUNT_KIND_EXACT,
    ROW_COUNT_KIND_ESTIMATED,
    ROW_COUNT_KIND_REPORTED,
    ROW_COUNT_KIND_UNKNOWN,
})
# 精确计数来源：文件/托管结构化源（含 staging）在解析或行物化时逐行计数；
# Redis 的 LLEN/SCARD/ZCARD/HLEN 也是精确值（不是估算）。
_EXACT_ROW_COUNT_SOURCE_TYPES = frozenset(LOCAL_STRUCTURED_SOURCE_TYPES) | {"redis"}
# 平台自己物化成行的逻辑数据集：行数来自物化结果，同样是精确值。
_EXACT_ROW_COUNT_OBJECT_KINDS = frozenset({"sql_dataset", "document_dataset"})
# 视图没有统计信息，连接器不跑 COUNT(*)：数值未知。缓存里残留的历史 0 也不能当空表。
_UNKNOWN_ROW_COUNT_OBJECT_KINDS = frozenset({"view"})
# 内置在线数据库类型兜底：`DATABASE_SOURCE_TYPES` 由「已注册连接器」动态推导，可选驱动
# （motor/dmPython 等）没装时对应连接器不会注册，同一份数据源的 kind 就会随部署环境漂移。
# 这里对内置库类型写死，保证口径确定；插件新增的库类型仍由 DATABASE_SOURCE_TYPES 覆盖。
_BUILTIN_DATABASE_SOURCE_TYPES = frozenset({
    "mysql", "polardb", "postgresql", "oracle", "sqlserver", "dm", "mongodb",
})


def resolve_row_count_kind(
    *,
    source_type: Optional[str],
    row_count: Optional[int],
    source_object_kind: Optional[str] = None,
    declared_kind: Optional[str] = None,
) -> str:
    """计算单表 `row_count` 的取得口径（纯函数，不查库、不计数）。

    取值：
    - ``exact``：精确行数（文件/托管源逐行计数、SQL 数据集物化结果、关系型回退 COUNT 得到的 0）；
    - ``estimated``：来源统计估算（在线关系型字典统计）；
    - ``reported``：来源方上报的总数（API 源 total_count）；
    - ``unknown``：未知（视图、无缓存值、documents、无法分类的来源）。

    规则优先级：连接器显式声明的口径（``semantic_metadata.row_count_kind``）>
    视图/逻辑对象种类 > 「没有数值就是 unknown」> 来源类型。
    """
    declared = str(declared_kind or "").strip().lower()
    if declared in ROW_COUNT_KINDS:
        return declared

    object_kind = str(source_object_kind or "").strip().lower()
    normalized_source = str(source_type or "").strip().lower()

    # 视图分支先于数值判断：历史缓存里视图可能是 0（旧连接器给 0），必须按未知处理。
    if object_kind in _UNKNOWN_ROW_COUNT_OBJECT_KINDS:
        return ROW_COUNT_KIND_UNKNOWN
    # 没有数值就没有口径：None 不能被解释成 0。
    if row_count is None:
        return ROW_COUNT_KIND_UNKNOWN
    if object_kind in _EXACT_ROW_COUNT_OBJECT_KINDS or normalized_source in _EXACT_ROW_COUNT_SOURCE_TYPES:
        return ROW_COUNT_KIND_EXACT
    # API 源：含 `http_api` 与历史 provider 别名（api_source / mingdao_hap_v3）。
    if normalized_source in API_SOURCE_TYPES or is_api_source_type(normalized_source):
        return ROW_COUNT_KIND_REPORTED
    if normalized_source in DATABASE_SOURCE_TYPES or normalized_source in _BUILTIN_DATABASE_SOURCE_TYPES:
        # 在线关系型：连接器只在统计估算 > 0 时用估算，0 是回退精确 COUNT 的结果。
        try:
            numeric = int(row_count)
        except (TypeError, ValueError):
            return ROW_COUNT_KIND_UNKNOWN
        return ROW_COUNT_KIND_EXACT if numeric <= 0 else ROW_COUNT_KIND_ESTIMATED
    return ROW_COUNT_KIND_UNKNOWN


def _schema_to_model_payload(schema: Any) -> Dict[str, Any]:
    """统一把连接器 schema 转成 TableSchema ORM 可写入字段。"""
    normalized = normalize_table_schema(schema)
    if normalized is None:
        raise BadRequestException("连接器返回了无效的表结构数据")

    return {
        "schema_name": getattr(normalized, "schema_name", None),
        "table_name": normalized.table_name,
        "table_ref": getattr(normalized, "table_ref", None) or (
            f"{getattr(normalized, 'schema_name', None)}.{normalized.table_name}"
            if getattr(normalized, "schema_name", None)
            else normalized.table_name
        ),
        "table_comment": normalized.comment,
        "columns": normalized.columns,
        "primary_key": (
            list(normalized.primary_key)
            if isinstance(normalized.primary_key, (list, tuple))
            else ([normalized.primary_key] if normalized.primary_key else [])
        ),
        "foreign_keys": normalized.foreign_keys,
        "indexes": normalized.indexes,
        "row_count": normalized.row_count,
    }


def _serialize_table_schema_rows(
    schemas: List[TableSchema],
    *,
    source_type: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """统一序列化表结构列表。

    来源对象种类（table/view/sql_dataset/document_dataset）来自
    ``TableSchema.semantic_metadata['source_object_kind']``，由各连接器在拉取结构时写入；
    这里显式回填到响应顶层，前端来源树/来源下拉才不会把视图与逻辑数据集当成物理表。
    口径与 ``services/connectors/base.py`` / ``services/sql_dataset_service.py`` 一致，
    缺失时不猜（保持 None，由前端按物理表展示）。

    同时按「数据源类型 + 来源对象种类 + 数值」补 ``row_count_kind``（取得口径），
    见 ``resolve_row_count_kind``；``source_type`` 缺省时只能按 unknown 处理。
    """
    rows: List[Dict[str, Any]] = []
    for schema in schemas:
        payload = TableSchemaResponse.model_validate(schema).model_dump()
        metadata = schema.semantic_metadata if isinstance(schema.semantic_metadata, dict) else {}
        kind = metadata.get("source_object_kind")
        payload["source_object_kind"] = str(kind).strip() or None if kind else None
        payload["row_count_kind"] = resolve_row_count_kind(
            source_type=source_type,
            row_count=payload.get("row_count"),
            source_object_kind=payload["source_object_kind"],
            # 连接器若在 semantic_metadata 里显式声明口径（精确/估算），优先采用。
            declared_kind=metadata.get("row_count_kind"),
        )
        rows.append(payload)
    return rows


def _build_tables_response(
    schemas: List[TableSchema],
    loaded_from: str,
    source_relationship_facts: Optional[List[dict]] = None,
    *,
    source_type: Optional[str] = None,
) -> Dict[str, Any]:
    """构建统一的表结构接口响应（可选附带项目级来源关系事实）。

    ``source_type`` 是数据源类型（mysql/excel/http_api…），用于计算每表
    ``row_count_kind``；不传时保持既有行为（kind 一律 unknown）。
    """
    table_rows = _serialize_table_schema_rows(schemas, source_type=source_type)
    column_count = sum(len(table.columns or []) for table in schemas)
    payload = TableSchemasResponse(
        tables=table_rows,
        table_count=len(table_rows),
        column_count=column_count,
        loaded_from=loaded_from,
    ).model_dump()
    # 关系事实不在响应模型中：序列化后附加，供画布回读渲染可编辑关系边
    payload["source_relationship_facts"] = list(source_relationship_facts or [])
    return payload


def _build_connection_test_payload(
    connected: bool,
    message: str,
    table_count: int = 0,
    total_rows: int = 0,
    response_time_ms: int = 0,
) -> Dict[str, Any]:
    """构建统一的连接测试业务载荷。"""
    metadata = ConnectionTestMetadataResponse(
        table_count=table_count,
        total_rows=total_rows,
        response_time_ms=response_time_ms,
        tableCount=table_count,
        totalRows=total_rows,
        responseTime=response_time_ms,
    )
    return ConnectionTestResponse(
        connected=connected,
        status="success" if connected else "failed",
        message=message,
        metadata=metadata,
    ).model_dump()


def _is_relational_sync_source(datasource: DataSource) -> bool:
    return (datasource.type or "").lower() in RELATIONAL_SYNC_SOURCE_TYPES


def _build_sync_task_summary(task: SyncTask) -> Dict[str, Any]:
    runtime_summary = dict((task.execution_metadata or {}).get("runtime_summary") or {})
    checkpoint_state = dict((task.execution_metadata or {}).get("checkpoint_state") or {})
    recovery_summary = dict((task.execution_metadata or {}).get("recovery_summary") or {})
    failure_summary = dict((task.execution_metadata or {}).get("failure_summary") or {})
    audit_summary = dict((task.execution_metadata or {}).get("audit_summary") or {})
    execution_config = dict(task.execution_config or {})
    return {
        "id": task.id,
        "name": task.name,
        "trigger_source": task.trigger_source,
        "sync_scope": task.sync_scope,
        "sync_mode": task.sync_mode,
        "execution_engine": task.execution_engine,
        "execution_job_id": task.execution_job_id,
        "execution_job_status": task.execution_job_status,
        "status": task.status,
        "progress": task.progress,
        "error_message": task.error_message,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "duration": task.duration,
        "execution_metadata": task.execution_metadata or {},
        "runtime_summary": runtime_summary,
        "checkpoint_state": checkpoint_state,
        "recovery_summary": recovery_summary,
        "failure_summary": failure_summary,
        "audit_summary": audit_summary,
        "records": runtime_summary.get("records") or {
            "total": task.total_records,
            "processed": None,
            "written": task.pushed_records,
            "failed": task.failed_records,
        },
        "records_source": runtime_summary.get("records_source"),
        "records_confidence": runtime_summary.get("records_confidence"),
        "batch_progress": runtime_summary.get("batch_progress"),
        "estimated_remaining_percent": runtime_summary.get("estimated_remaining_percent"),
        "checkpoint": runtime_summary.get("checkpoint"),
        "heartbeat_at": runtime_summary.get("heartbeat_at"),
        "stage": runtime_summary.get("stage"),
        "target_table_ref": execution_config.get("table_ref") or execution_config.get("table"),
        "target_schema_name": execution_config.get("schema_name"),
        "can_resume": bool(runtime_summary.get("can_resume")),
        "can_pause": bool(runtime_summary.get("can_pause")) if "can_pause" in runtime_summary else task.status in {"running", "pending"},
        "can_cancel": bool(runtime_summary.get("can_cancel")) if "can_cancel" in runtime_summary else task.status not in {"completed", "cancelled"},
    }


def _build_observability_summary(
    datasource: DataSource,
    *,
    latest_sync_task: Optional[SyncTask] = None,
    latest_cdc_task: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    config = dict(datasource.config or {})
    observability = dict(config.get("observability") or {})
    latest_schema_refresh = dict(observability.get("latest_schema_refresh") or {})
    latest_drift_scan = dict(observability.get("latest_drift_scan") or {})
    latest_cdc_invalidation = dict(observability.get("latest_cdc_invalidation") or {})
    return {
        "latest_schema_refresh": latest_schema_refresh or None,
        "latest_drift_scan": latest_drift_scan or None,
        "latest_cdc_invalidation": latest_cdc_invalidation or None,
        "latest_sync_task": _build_sync_task_summary(latest_sync_task) if latest_sync_task else None,
        "latest_cdc_task": _build_cdc_task_summary(latest_cdc_task),
    }


def _apply_datasource_metadata(payload: Dict[str, Any], datasource: DataSource) -> Dict[str, Any]:
    """将 description/tags 从 config 规范化回顶层，统一前后端消费口径。"""
    config = dict(datasource.config or {})
    from services.datasource_secrets import redact_datasource_config
    payload["config"] = redact_datasource_config(datasource.type, config)
    payload["description"] = config.get("description") or payload.get("description")
    payload["tags"] = list(config.get("tags") or [])
    payload["capabilities"] = _default_datasource_capabilities(datasource)
    datasource_type = (datasource.type or "").lower()
    from services.connector_manager import connector_manager
    payload["storage_mode"] = config.get("storage_mode") or ("document" if (datasource.type or "").lower() == "document_source" else None)
    if (datasource.type or "").lower() in FILE_SOURCE_TYPES:
        payload["file_id"] = config.get("file_id")
        payload["file_path"] = config.get("file_path") or config.get("file")
        payload["original_filename"] = config.get("original_filename") or config.get("file_name")
    if (datasource.type or "").lower() in LOCAL_STRUCTURED_SOURCE_TYPES:
        payload["storage_mode"] = config.get("storage_mode") or "local_postgres"
    if config.get("document_metadata") is not None:
        document_metadata = dict(config.get("document_metadata") or {})
        payload["document_metadata"] = document_metadata
        payload["file_id"] = config.get("file_id") or document_metadata.get("file_id")
        payload["file_path"] = config.get("file_path") or config.get("file")
        payload["document_parse_status"] = document_metadata.get("parse_status") or config.get("document_parse_status")
        payload["knowledge_status"] = document_metadata.get("knowledge_status") or config.get("knowledge_status")
        payload["section_count"] = (
            document_metadata.get("chapter_count")
            or document_metadata.get("section_count")
            or len((config.get("document_parse_result") or {}).get("chapters") or [])
            or len((config.get("document_parse_result") or {}).get("sections") or [])
        )
        payload["chunk_count"] = (
            document_metadata.get("chunk_count")
            or len((config.get("document_parse_result") or {}).get("chunks") or [])
        )
        payload["document_char_count"] = document_metadata.get("char_count")
    return payload


def _build_cdc_task_summary(summary: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not summary:
        return None
    progress = dict(summary.get("progress") or {})
    stream = dict(summary.get("stream") or {})
    return {
        "task_id": summary.get("task_id"),
        "status": summary.get("status"),
        "tables": list(summary.get("tables") or []),
        "mode": summary.get("mode"),
        "polling_interval_seconds": summary.get("polling_interval_seconds"),
        "batch_size": summary.get("batch_size"),
        "last_sync_time": progress.get("last_sync_time"),
        "last_event_time": progress.get("last_event_time"),
        "events_processed": progress.get("events_processed", 0),
        "events_pending": progress.get("events_pending", 0),
        "errors_count": progress.get("errors_count", 0),
        "stream_published": stream.get("published", 0),
        "stream_publish_errors": stream.get("publish_errors", 0),
        "created_at": summary.get("created_at"),
    }


def _serialize_artifact_bundle_summary(bundle: ArtifactBundle) -> Dict[str, Any]:
    return ArtifactBundleSummaryResponse.model_validate(bundle).model_dump()


def _serialize_artifact_bundle_detail(bundle: ArtifactBundle) -> Dict[str, Any]:
    payload = ArtifactBundleSummaryResponse.model_validate(bundle).model_dump()
    payload["items"] = [
        ArtifactItemResponse.model_validate(item).model_dump()
        for item in sorted(bundle.items, key=lambda x: (x.artifact_type, x.id))
    ]
    return payload


def _serialize_logical_candidates(rows: List[LogicalTableCandidate]) -> List[Dict[str, Any]]:
    return [
        LogicalTableCandidateResponse.model_validate(row).model_dump()
        for row in rows
    ]


def _serialize_confirmed_tables(rows: List[ConfirmedLogicalTable]) -> List[Dict[str, Any]]:
    return [
        ConfirmedLogicalTableResponse.model_validate(row).model_dump()
        for row in rows
    ]
