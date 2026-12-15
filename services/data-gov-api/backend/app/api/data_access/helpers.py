"""数据接入辅助函数兼容导出模块。

业务实现已拆分到 ``backend.app.api.data_access.support`` 包；本模块保留旧导入路径。
"""
from .support.artifacts import (
    _artifact_storage_category,
    _build_artifact_common_fields,
    _build_artifact_producer,
    _build_candidate_defs,
    _build_confirmed_table_row,
    _build_execution_hints_payload,
    _build_logical_tables_payload,
    _build_profiling_report_payload,
    _build_review_workspace_path,
    _build_schema_snapshot_payload,
    _build_semantic_hints_payload,
    _detect_implied_foreign_keys,
    _find_artifact_table_entry,
    _infer_artifact_source_kind,
    _json_bytes,
    _load_latest_artifact_bundle_row,
    _normalize_manifest_next_action,
    _normalize_manifest_status,
    _normalize_primary_key_strategy,
    _upload_artifact_payload,
    _upsert_bundle_artifact,
)
from .support.permissions import verify_project_access
from .support.physical_assets import (
    _persist_schema_snapshot_row,
    _sync_file_physical_assets,
    _sync_relational_physical_assets,
    _upsert_physical_asset,
)
from .support.schema_drift import (
    _bool_from_mixed,
    _build_datasource_sync_readiness_payload,
    _build_drift_table_from_columns,
    _build_schema_change_response,
    _build_sync_readiness,
    PENDING_SCHEMA_CHANGE_STATUSES,
    _connector_table_schema_to_drift_table,
    _is_cdc_active_status,
    _map_drift_severity_to_risk_level,
    _orm_table_schema_to_drift_table,
    _resolve_default_sync_mode,
    _schema_change_signature,
    _update_datasource_observability,
    normalize_risk_level,
)
from .support.serializers import (
    _apply_datasource_metadata,
    _build_cdc_task_summary,
    _build_connection_test_payload,
    _build_observability_summary,
    _build_sync_task_summary,
    _build_tables_response,
    _is_relational_sync_source,
    _schema_to_model_payload,
    _serialize_artifact_bundle_detail,
    _serialize_artifact_bundle_summary,
    _serialize_confirmed_tables,
    _serialize_logical_candidates,
    _serialize_table_schema_rows,
)
from .support.source_analysis_payloads import (
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    DOCUMENT_SOURCE_TYPES,
    FILE_SOURCE_TYPES,
    KNOWLEDGE_EXTRACTION_SUPPORTED_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES,
    RELATIONAL_SYNC_SOURCE_TYPES,
    SOURCE_ANALYSIS_EVENT_NAME,
    SOURCE_ANALYSIS_EVENT_VERSION,
    SOURCE_ANALYSIS_SCENE,
    SOURCE_ANALYSIS_SKILL_ID,
    SourceAnalysisRequest,
    _build_file_analysis_override,
    _default_datasource_capabilities,
    _detect_file_source_type,
    _generate_artifact_bundle_id,
    _generate_source_analysis_run_id,
    _load_source_analysis_protocol,
    _map_source_analysis_event_status,
    _normalize_text_encoding,
)

__all__ = [name for name in globals() if not name.startswith("__")]
