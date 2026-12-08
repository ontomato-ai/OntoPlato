"""源数据分析产物包辅助函数。"""
import hashlib
import json
from datetime import datetime
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    ArtifactBundle, ArtifactItem, ConfirmedLogicalTable, DataSource,
    LogicalTableCandidate, Project, QualityReport,
    SchemaSnapshot, User,
)
from services.object_storage import object_storage_service

from .physical_assets import _persist_schema_snapshot_row, _sync_file_physical_assets
from .source_analysis_payloads import (
    FILE_SOURCE_TYPES, SOURCE_ANALYSIS_EVENT_NAME, SOURCE_ANALYSIS_EVENT_VERSION,
    SOURCE_ANALYSIS_SCENE, SOURCE_ANALYSIS_SKILL_ID,
    _generate_artifact_bundle_id, _generate_source_analysis_run_id,
)


def _build_review_workspace_path(project_id: int, datasource_id: int) -> str:
    return f"/projects/{project_id}/data-access/{datasource_id}/review"


def _artifact_storage_category(datasource_id: int, bundle_id: str) -> str:
    return f"source-analysis/{datasource_id}/{bundle_id}"


def _infer_artifact_source_kind(source_type: Optional[str]) -> str:
    return "file" if (source_type or "").lower() in FILE_SOURCE_TYPES else "database"


def _build_artifact_producer(
    *,
    llm_enabled: bool = False,
    llm_scene: Optional[str] = "default",
) -> Dict[str, Any]:
    return {
        "service": "harness_source_analysis",
        "service_version": "v1",
        "engine": "hard+soft",
        "llm_enabled": bool(llm_enabled),
        "llm_scene": llm_scene,
    }


def _build_artifact_common_fields(
    *,
    artifact_type: str,
    bundle_id: str,
    analysis_run_id: str,
    project_id: int,
    datasource: DataSource,
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    return {
        "artifact_type": artifact_type,
        "schema_version": "v1",
        "producer_version": "v1",
        "producer": producer,
        "bundle_id": bundle_id,
        "analysis_run_id": analysis_run_id,
        "project_id": project_id,
        "datasource_id": datasource.id,
        "source_kind": _infer_artifact_source_kind(datasource.type),
        "source_type": datasource.type,
        "created_at": created_at,
    }


def _normalize_manifest_status(
    raw_status: Optional[str],
    *,
    review_required: bool,
) -> str:
    status = (raw_status or "").lower()
    if status in {"failed", "error"}:
        return "failed"
    if status in {"partial_success"}:
        return "partial_success"
    return "completed_with_review" if review_required else "completed"


def _normalize_manifest_next_action(raw_action: Optional[str]) -> str:
    mapping = {
        "human_review": "human_review",
        "governance_pipeline": "launch_governance_pipeline",
        "governance": "launch_governance_pipeline",
        "refresh_schema": "refresh_schema_and_retry",
        "refresh_schema_only": "refresh_schema_and_retry",
        "fix_source": "stop_and_fix_source",
        "stop_and_fix_source": "stop_and_fix_source",
    }
    return mapping.get(raw_action or "", raw_action or "launch_governance_pipeline")


def _json_bytes(payload: Dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def _build_candidate_defs(
    datasource: DataSource,
    analysis_run_id: str,
    analysis_result: Dict[str, Any],
) -> List[Dict[str, Any]]:
    schema_list = analysis_result.get("schema") or []
    review_required = bool((analysis_result.get("review") or {}).get("required"))
    diagnosis = analysis_result.get("diagnosis") or {}
    layout_decision = analysis_result.get("layout_decision") or {}
    selected_block = layout_decision.get("selected_block") or diagnosis.get("selected_block") or {}
    selected_header_row = layout_decision.get("header_row")
    if selected_header_row is None:
        selected_header_row = diagnosis.get("header_row")
    candidates: List[Dict[str, Any]] = []

    for idx, table in enumerate(schema_list):
        columns = table.get("columns") or []
        primary_candidates = [col.get("name") for col in columns if col.get("primary_key")]
        if not primary_candidates:
            primary_candidates = [
                col.get("name")
                for col in columns
                if not col.get("nullable") and (col.get("unique_rate") or 0) >= 0.95
            ][:3]

        table_name = table.get("table_name") or datasource.name or f"table_{idx + 1}"
        candidates.append({
            "candidate_id": f"ltc_{uuid.uuid4().hex[:12]}",
            "display_name": table_name,
            "sheet_name": selected_block.get("sheet_name") or table_name if datasource.type == "excel" else None,
            "block_id": f"block_{idx + 1:02d}",
            "header_config": {
                "header_row_index": selected_header_row or 0,
                "header_row_span": 1,
                "has_multi_row_header": False,
            },
            "data_region": {
                "start_row": (
                    selected_block.get("start_row")
                    or ((selected_header_row or 0) + 2 if selected_header_row is not None else 1)
                ),
                "end_row": selected_block.get("end_row") or table.get("row_count"),
            },
            "column_candidates": columns,
            "key_candidates": {
                "primary_key_candidates": primary_candidates,
                "composite_key_candidates": [],
            },
            "diagnosis_summary": {
                "table_name": table_name,
                "diagnosis_confidence": table.get("diagnosis_confidence"),
                "semantic_confidence": table.get("semantic_confidence"),
            },
            "confidence": float(
                table.get("semantic_confidence")
                or table.get("diagnosis_confidence")
                or (analysis_result.get("review") or {}).get("diagnosis_confidence")
                or 0.0
            ),
            "review_required": review_required,
            "status": "promoted",
            "rank_order": idx,
            "analysis_run_id": analysis_run_id,
            "source_table_name": table_name,
            "layout_decision": {
                "decision_mode": layout_decision.get("decision_mode") or diagnosis.get("decision_mode"),
                "decision_reason": layout_decision.get("decision_reason") or diagnosis.get("decision_reason") or [],
                "selected_block_index": selected_block.get("index"),
                "selected_block": selected_block or None,
                "header_row": selected_header_row,
            },
        })

    return candidates


def _find_artifact_table_entry(
    tables: Optional[List[Dict[str, Any]]],
    table_id: Optional[str],
) -> Dict[str, Any]:
    """按 table_id 从 Artifact 表列表中提取对应条目。"""
    if not table_id:
        return {}
    for item in tables or []:
        if isinstance(item, dict) and item.get("table_id") == table_id:
            return item
    return {}


def _detect_implied_foreign_keys(columns: list) -> list:
    """从列名模式推断隐式外键。

    扫描 *_id、*_code、*_no、*_key、*_ref 字段，
    返回结构化的隐式 FK 候选列表，供本体建模关系推断使用。
    """
    if not columns:
        return []

    fk_like_suffixes = ("_id", "_code", "_no", "_key", "_ref")
    implied = []
    for col in columns:
        if not isinstance(col, dict):
            continue
        col_name = (col.get("name") or "").lower()
        if not col_name:
            continue
        # 排除主键
        if col.get("primary_key"):
            continue
        is_fk_like = any(col_name.endswith(suffix) for suffix in fk_like_suffixes)
        if is_fk_like:
            stem = col_name.rsplit("_", 1)[0]
            implied.append({
                "column": col.get("name"),
                "referenced_table_hint": stem,
                "referenced_column_hint": "id",
                "inference_method": "naming_pattern",
            })
    return implied


def _build_confirmed_table_row(
    *,
    project: Project,
    datasource: DataSource,
    current_user: User,
    bundle: ArtifactBundle,
    candidate_row: LogicalTableCandidate,
    candidate_def: Dict[str, Any],
    profiling_payload: Dict[str, Any],
    semantic_payload: Dict[str, Any],
    execution_payload: Dict[str, Any],
) -> ConfirmedLogicalTable:
    """根据自动布局与分析结果构造正式 ConfirmedLogicalTable。"""
    key_candidates = candidate_def.get("key_candidates") or {}
    primary_key_fields = key_candidates.get("primary_key_candidates") or []
    layout_decision = candidate_def.get("layout_decision") or {}
    profiling_table = _find_artifact_table_entry(
        profiling_payload.get("tables"),
        candidate_def.get("candidate_id"),
    )
    semantic_table = _find_artifact_table_entry(
        semantic_payload.get("tables"),
        candidate_def.get("candidate_id"),
    )
    execution_table = _find_artifact_table_entry(
        execution_payload.get("tables"),
        candidate_def.get("candidate_id"),
    )
    source_object_ref = {
        "datasource_id": datasource.id,
        "datasource_name": datasource.name,
        "datasource_type": datasource.type,
        "physical_asset_id": candidate_row.physical_asset_id,
        "sheet_name": candidate_def.get("sheet_name"),
        "block_id": candidate_def.get("block_id"),
        "layout_decision": layout_decision,
        "header_config": candidate_def.get("header_config") or {},
        "data_region": candidate_def.get("data_region") or {},
    }
    field_mappings = {
        column.get("name"): column.get("name")
        for column in (candidate_def.get("column_candidates") or [])
        if isinstance(column, dict) and column.get("name")
    } or None
    profiling_summary = {
        "structure": profiling_payload.get("structure") or {},
        "table_profile": profiling_table,
        "data_region": candidate_def.get("data_region") or {},
        "header_config": candidate_def.get("header_config") or {},
    }
    # 为文件类数据源推断隐式外键
    columns = candidate_def.get("column_candidates") or []
    implied_fks = _detect_implied_foreign_keys(columns)
    semantic_summary = {
        "semantics": semantic_payload.get("semantics") or {},
        "table_semantics": semantic_table,
        "layout_decision": layout_decision,
        "implied_foreign_keys": implied_fks,
    }
    incremental_hint = {
        "recommended_sync_mode": execution_table.get("recommended_sync_mode") or "full",
        "candidate_incremental_fields": execution_table.get("candidate_incremental_fields") or [],
        "candidate_primary_keys": execution_table.get("candidate_primary_keys") or primary_key_fields,
        "engine_recommendation": execution_table.get("engine_recommendation") or {},
        "layout_selection": execution_table.get("layout_selection") or layout_decision,
    }
    review_status = "auto_confirmed_with_risk" if candidate_def.get("review_required") else "auto_confirmed"

    return ConfirmedLogicalTable(
        confirmed_table_id=f"clt_{uuid.uuid4().hex[:12]}",
        project_id=project.id,
        data_source_id=datasource.id,
        bundle_id=bundle.id,
        candidate_id=candidate_row.id,
        name=candidate_def["source_table_name"],
        display_name=candidate_def["display_name"],
        source_object_ref=source_object_ref,
        columns=candidate_def.get("column_candidates") or [],
        field_mappings=field_mappings,
        primary_key_strategy="natural_single" if len(primary_key_fields) == 1 else ("natural_composite" if len(primary_key_fields) > 1 else "none_confirmed"),
        primary_key_fields=primary_key_fields,
        surrogate_key_enabled=not bool(primary_key_fields),
        incremental_hint=incremental_hint,
        profiling_summary=profiling_summary,
        semantic_summary=semantic_summary,
        review_status=review_status,
        status="confirmed",
        confirmed_by=current_user.id,
        confirmed_at=datetime.now(),
    )


def _build_schema_snapshot_payload(
    datasource: DataSource,
    project_id: int,
    bundle_id: str,
    analysis_run_id: str,
    analysis_result: Dict[str, Any],
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    return {
        **_build_artifact_common_fields(
            artifact_type="schema_snapshot",
            bundle_id=bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project_id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "tables": analysis_result.get("schema") or [],
        "structure": analysis_result.get("structure") or {},
        "snapshot_type": "source_analysis",
        "snapshot_version": "v1",
    }


def _normalize_primary_key_strategy(strategy: Optional[str], primary_key_fields: Optional[List[str]] = None) -> str:
    """将前端/旧口径的主键策略归一到正式枚举。"""
    normalized = (strategy or "").strip().lower()
    fields = primary_key_fields or []
    mapping = {
        "single": "natural_single",
        "natural_single": "natural_single",
        "composite": "natural_composite",
        "natural_composite": "natural_composite",
        "surrogate": "surrogate_generated",
        "surrogate_generated": "surrogate_generated",
        "none": "none_confirmed",
        "none_confirmed": "none_confirmed",
    }
    if normalized in mapping:
        return mapping[normalized]
    if len(fields) == 1:
        return "natural_single"
    if len(fields) > 1:
        return "natural_composite"
    return "none_confirmed"


def _build_logical_tables_payload(
    datasource: DataSource,
    project_id: int,
    bundle_id: str,
    analysis_run_id: str,
    candidate_defs: List[Dict[str, Any]],
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    analysis_layout = {}
    if candidate_defs:
        first_layout = candidate_defs[0].get("layout_decision") or {}
        analysis_layout = {
            "decision_mode": first_layout.get("decision_mode"),
            "decision_reason": first_layout.get("decision_reason") or [],
            "selected_block": first_layout.get("selected_block"),
            "selected_block_index": first_layout.get("selected_block_index"),
            "header_row": first_layout.get("header_row"),
        }
    logical_tables = []
    for item in candidate_defs:
        layout_decision = item.get("layout_decision") or {}
        sheet_name = item.get("sheet_name")
        block_id = item.get("block_id")
        header_config = item.get("header_config") or {}
        data_region = item.get("data_region") or {}
        key_candidates = item.get("key_candidates") or {}
        physical_asset_id = f"file_asset:{datasource.id}:{sheet_name or 'default'}:{block_id or item['candidate_id']}"
        logical_tables.append({
            "table_id": item["candidate_id"],
            "candidate_status": item.get("status") or "needs_review",
            "confirmed": item.get("status") in {"promoted", "confirmed"},
            "physical_asset": {
                "asset_id": physical_asset_id,
                "asset_type": "file_block",
                "datasource_id": datasource.id,
                "datasource_name": datasource.name,
                "datasource_type": datasource.type,
                "sheet_name": sheet_name,
                "block_id": block_id,
            },
            "physical_source": {
                "asset_id": item["candidate_id"],
                "sheet_name": sheet_name,
                "block_id": block_id,
            },
            "header": header_config,
            "data_region": data_region,
            "columns": item.get("column_candidates") or [],
            "keys": {
                "primary_key_candidates": key_candidates.get("primary_key_candidates", []),
                "composite_key_candidates": key_candidates.get("composite_key_candidates", []),
                "surrogate_key_required": not bool(key_candidates.get("primary_key_candidates")),
            },
            "confidence": item.get("confidence"),
            "review": {
                "required": bool(item.get("review_required")),
                "items": (item.get("diagnosis_summary") or {}).get("issues", []),
            },
            "layout_decision": layout_decision,
            "lineage": {
                "artifact_bundle_id": bundle_id,
                "analysis_run_id": analysis_run_id,
                "source_type": datasource.type,
                "source_locator": {
                    "datasource_id": datasource.id,
                    "sheet_name": sheet_name,
                    "block_id": block_id,
                    "header_config": header_config,
                    "data_region": data_region,
                },
                "decision_trace": {
                    "decision_mode": layout_decision.get("decision_mode"),
                    "decision_reason": layout_decision.get("decision_reason") or [],
                    "selected_block_index": layout_decision.get("selected_block_index"),
                },
                "upstream_artifacts": [
                    "source_analysis",
                    "schema_snapshot",
                    "profiling_report",
                    "semantic_hints",
                    "execution_hints",
                ],
            },
            "display_name": item.get("display_name"),
            "sheet_name": sheet_name,
            "block_id": block_id,
        })
    return {
        **_build_artifact_common_fields(
            artifact_type="logical_tables",
            bundle_id=bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project_id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "tables": candidate_defs,
        "logical_tables": logical_tables,
        "layout_decision": analysis_layout,
    }


def _build_profiling_report_payload(
    datasource: DataSource,
    project_id: int,
    bundle_id: str,
    analysis_run_id: str,
    analysis_result: Dict[str, Any],
    candidate_defs: List[Dict[str, Any]],
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    schema_tables = analysis_result.get("schema") or []
    profiling_tables = []
    for index, table in enumerate(schema_tables):
        candidate = candidate_defs[index] if index < len(candidate_defs) else {}
        profiling_tables.append({
            "table_id": candidate.get("candidate_id") or table.get("table_name") or f"lt_{index + 1}",
            "row_count": table.get("row_count"),
            "columns": [
                {
                    "name": column.get("name"),
                    "null_rate": column.get("null_rate"),
                    "unique_rate": column.get("unique_rate"),
                    "duplicate_count": column.get("duplicate_count"),
                    "sample_values": column.get("sample_values") or [],
                    "abnormal_patterns": column.get("abnormal_patterns") or [],
                }
                for column in (table.get("columns") or [])
            ],
            "quality_signals": (analysis_result.get("semantics") or {}).get("quality_issues", []),
        })
    return {
        **_build_artifact_common_fields(
            artifact_type="profiling_report",
            bundle_id=bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project_id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "structure": analysis_result.get("structure") or {},
        "quality_score": analysis_result.get("quality_score"),
        "overall_quality_score": analysis_result.get("quality_score"),
        "tables": profiling_tables,
    }


def _build_semantic_hints_payload(
    datasource: DataSource,
    project_id: int,
    bundle_id: str,
    analysis_run_id: str,
    analysis_result: Dict[str, Any],
    candidate_defs: List[Dict[str, Any]],
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    semantics = analysis_result.get("semantics") or {}
    hints: List[Dict[str, Any]] = []
    field_meanings = semantics.get("field_meanings") or {}
    enums = semantics.get("enums") or []
    quality_issues = semantics.get("quality_issues") or []
    candidate_field_names = {
        field.get("name")
        for item in candidate_defs
        for field in (item.get("fields") or [])
        if isinstance(field, dict) and field.get("name")
    }

    for field_name, business_name in field_meanings.items():
        if not field_name or not business_name:
            continue
        hints.append({
            "hint_type": "field_meaning",
            "subject_name": str(business_name).strip(),
            "table_key": None,
            "field": field_name,
            "column_name": field_name,
            "business_name": business_name,
            "confidence": 0.78 if field_name in candidate_field_names else 0.72,
        })

    for enum in enums:
        if not isinstance(enum, dict):
            continue
        field_name = enum.get("field")
        values = enum.get("values") or []
        if not field_name or not values:
            continue
        hints.append({
            "hint_type": "enum_constraint",
            "subject_name": field_meanings.get(field_name) or field_name,
            "table_key": None,
            "field": field_name,
            "column_name": field_name,
            "enum_values": values,
            "confidence": float(enum.get("confidence", 0.82) or 0.82),
        })

    for issue in quality_issues:
        if not isinstance(issue, dict):
            continue
        field_name = issue.get("field")
        issue_name = issue.get("issue")
        if not field_name or not issue_name:
            continue
        hints.append({
            "hint_type": "quality_issue",
            "subject_name": field_meanings.get(field_name) or field_name,
            "table_key": None,
            "field": field_name,
            "column_name": field_name,
            "issue": issue_name,
            "detail": issue.get("detail"),
            "severity": issue.get("severity") or "warning",
            "confidence": float(issue.get("confidence", 0.66) or 0.66),
        })

    semantic_tables = [
        {
            "table_id": item["candidate_id"],
            "entity_hypothesis": item.get("display_name"),
            "field_meanings": semantics.get("field_meanings") or {},
            "foreign_key_hints": semantics.get("foreign_keys") or [],
            "enum_hints": semantics.get("enums") or [],
            "domain_hints": [],
        }
        for item in candidate_defs
    ]
    return {
        **_build_artifact_common_fields(
            artifact_type="semantic_hints",
            bundle_id=bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project_id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "semantics": semantics,
        "hints": hints,
        "warnings": analysis_result.get("warnings") or [],
        "tables": semantic_tables,
    }


def _build_execution_hints_payload(
    datasource: DataSource,
    project_id: int,
    bundle_id: str,
    analysis_run_id: str,
    analysis_result: Dict[str, Any],
    candidate_defs: List[Dict[str, Any]],
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    semantics = analysis_result.get("semantics") or {}
    layout_decision = analysis_result.get("layout_decision") or {}
    table_hints = [
        {
            "table_id": item["candidate_id"],
            "recommended_sync_mode": "incremental" if semantics.get("time_fields") else "full",
            "candidate_incremental_fields": semantics.get("time_fields") or [],
            "candidate_primary_keys": (item.get("key_candidates") or {}).get("primary_key_candidates", []),
            "partitioning_hints": {
                "recommended": False,
                "field": None,
                "strategy": None,
            },
            "sampling_notes": ["当前执行建议基于 source_analysis 抽样结果"],
            "engine_recommendation": {
                "engine": "native+worker",
                "reason": "统一进入数据接入执行层",
            },
            "layout_selection": item.get("layout_decision") or {},
        }
        for item in candidate_defs
    ]
    return {
        **_build_artifact_common_fields(
            artifact_type="execution_hints",
            bundle_id=bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project_id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "recommended_engine": "native+worker",
        "review_required": bool((analysis_result.get("review") or {}).get("required")),
        "primary_key_candidates": [
            item.get("key_candidates", {}).get("primary_key_candidates", [])
            for item in candidate_defs
        ],
        "incremental_field_candidates": semantics.get("time_fields") or [],
        "engine_recommendation": {
            "engine": "native+worker",
            "reason": "统一进入数据接入执行层",
        },
        "layout_decision": layout_decision,
        "tables": table_hints,
    }


async def _upload_artifact_payload(
    project_id: int,
    category: str,
    filename: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    content = _json_bytes(payload)
    uploaded = await object_storage_service.upload_bytes(
        content=content,
        project_id=project_id,
        category=category,
        filename=filename,
        content_type="application/json",
    )
    uploaded["content_hash"] = hashlib.sha256(content).hexdigest()
    uploaded["content_size"] = len(content)
    return uploaded


async def _upsert_bundle_artifact(
    db: AsyncSession,
    bundle: ArtifactBundle,
    artifact_type: str,
    filename: str,
    payload: Dict[str, Any],
    inline_summary: Optional[Dict[str, Any]] = None,
) -> ArtifactItem:
    uploaded = await _upload_artifact_payload(
        project_id=bundle.project_id,
        category=_artifact_storage_category(bundle.data_source_id, bundle.bundle_id),
        filename=filename,
        payload=payload,
    )
    result = await db.execute(
        select(ArtifactItem).where(
            ArtifactItem.bundle_id == bundle.id,
            ArtifactItem.artifact_type == artifact_type,
        )
    )
    item = result.scalar_one_or_none()
    if item is None:
        item = ArtifactItem(
            bundle_id=bundle.id,
            artifact_type=artifact_type,
            artifact_version="v1",
        )
        db.add(item)

    item.storage_uri = uploaded["url"]
    item.content_hash = uploaded["content_hash"]
    item.content_size = uploaded["content_size"]
    item.mime_type = "application/json"
    item.inline_summary = inline_summary or {}
    return item


async def _load_latest_artifact_bundle_row(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> Optional[ArtifactBundle]:
    """读取数据源最新产物包，供知识提取流程复用。"""
    result = await db.execute(
        select(ArtifactBundle)
        .options(selectinload(ArtifactBundle.items))
        .where(
            ArtifactBundle.project_id == project_id,
            ArtifactBundle.data_source_id == datasource_id,
        )
        .order_by(ArtifactBundle.created_at.desc(), ArtifactBundle.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
