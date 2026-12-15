"""Data quality tool adapters."""
from __future__ import annotations

import asyncio
import json
import hashlib
import logging
import re
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import combinations
from typing import Any, AsyncIterator, Dict, Iterable, List, Mapping, MutableMapping, Optional, Set, Tuple

from sqlalchemy import and_, func, or_, select as sa_select, update as sa_update
from sqlalchemy import Text, cast
from sqlalchemy.ext.asyncio import AsyncSession

from app.time_utils import local_now, utc_now, utc_now_iso
from services.typed_values import decode_persisted_row

logger = logging.getLogger(__name__)

QUALITY_DIMENSIONS = (
    "completeness",
    "accuracy",
    "consistency",
    "uniqueness",
    "validity",
    "identifiability",
)
FILE_DATASOURCE_TYPES = {"file", "excel", "csv", "json", "parquet", "tsv", "sql"}
COMPLETENESS_PROFILE_BASIS = (
    "仅统计明确必填、主键或业务身份字段的空值；普通可选属性的空值不计入完整性分数。"
)
UNIQUENESS_PROFILE_BASIS = (
    "仅统计整行完全重复；主键和业务键唯一性必须通过可识别性画像或定向调查核验。"
)


def _pending_file_row_materialization_error(datasource: Any) -> Dict[str, Any] | None:
    """Reject a full quality scan while a file has only bounded sample rows."""
    processing = (getattr(datasource, "config", None) or {}).get("excel_processing")
    if not isinstance(processing, Mapping):
        return None
    rows_ready = processing.get("rows_ready")
    completion_pending = bool(processing.get("completion_pending"))
    if rows_ready is not False and not completion_pending:
        return None
    return {
        "success": False,
        "completed": False,
        "error_code": "quality_file_rows_not_ready",
        "error": "文件型数据源仍在后台物化全量业务行，不能把代表性样本作为全量质量评分依据。",
        "datasource_id": int(datasource.id),
        "schema_ready": bool(processing.get("schema_ready")),
        "rows_ready": False,
        "completion_pending": completion_pending,
        "processing_stage": str(processing.get("stage") or ""),
        "materialization_task_id": str(
            processing.get("materialization_task_id") or ""
        ) or None,
        "next_required_op": None,
        "retry_suggestion": (
            "请等待已提交的后台文件数据行入库完成后再执行全量质量画像；"
            "无需重复调用 materialize_file_rows。"
        ),
    }


async def _reconcile_file_rows_for_quality(
    db: AsyncSession,
    datasource: Any,
) -> Dict[str, Any]:
    """Use persisted row evidence to repair a stale file-processing marker."""
    from services.datasource_row_materialization import (
        reconcile_persisted_file_row_state,
    )

    reconciliation = await reconcile_persisted_file_row_state(
        db,
        datasource,
        repair=True,
    )
    # ``reconcile_persisted_file_row_state`` flushes the repair. The Harness
    # tool gateway owns the surrounding transaction and commits only after the
    # complete quality operation succeeds.
    return reconciliation


def _file_row_reconciliation_error(
    datasource: Any,
    reconciliation: Mapping[str, Any],
) -> Dict[str, Any]:
    """Build a deterministic readiness error when persisted rows are partial."""
    missing = list(reconciliation.get("missing_tables") or [])
    mismatches = list(reconciliation.get("count_mismatches") or [])
    unknown_counts = list(reconciliation.get("unknown_expected_counts") or [])
    detail_parts = []
    if missing:
        detail_parts.append(f"缺少表: {', '.join(missing[:10])}")
    if mismatches:
        detail_parts.append(f"行数不一致: {mismatches[:5]}")
    if unknown_counts:
        detail_parts.append(f"缺少可靠总行数: {', '.join(unknown_counts[:10])}")
    detail = "；".join(detail_parts) or "未覆盖全部已识别业务表"
    processing = (getattr(datasource, "config", None) or {}).get("excel_processing") or {}
    return {
        "success": False,
        "completed": False,
        "error_code": "quality_file_rows_not_ready",
        "error": f"文件型数据源的持久化业务行尚未覆盖全部已识别表，不能生成全量质量评分。{detail}",
        "datasource_id": int(datasource.id),
        "schema_ready": bool(processing.get("schema_ready")),
        "rows_ready": False,
        "completion_pending": bool(processing.get("completion_pending")),
        "materialization_task_id": str(processing.get("materialization_task_id") or "") or None,
        "next_required_op": None,
        "retry_suggestion": "请等待或重新检查后台物化任务；不要把代表性样本当作全量质量评分依据。",
        "reconciliation": {
            "missing_tables": missing,
            "unexpected_tables": list(reconciliation.get("unexpected_tables") or []),
            "count_mismatches": mismatches,
            "unknown_expected_counts": unknown_counts,
        },
    }


def _build_quality_report_documents(payload: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Expose deterministic report document generation at the adapter boundary."""
    from services.quality_report_artifacts import _build_quality_report_documents as build_documents

    return build_documents(payload)


async def adapter_start_quality_run(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Create a QualityRun; the Harness worker never performs the scan itself."""

    from app.models import DataSource
    from services.quality_execution.run_service import (
        QualityRunService,
        data_quality_assessment_enabled,
        enqueue_quality_run,
        resolve_quality_revisions,
    )

    if not data_quality_assessment_enabled():
        return {
            "success": False,
            "error_code": "data_quality_assessment_disabled",
            "error": "数据质量评估功能已临时关闭，当前不会创建新的评估运行。",
            "retryable": False,
        }, "disabled", False

    project_id = int(payload.get("project_id") or getattr(conversation, "project_id", 0) or 0)
    datasource_id = int(_resolve_datasource_id(payload) or 0)
    if project_id <= 0 or datasource_id <= 0:
        return {
            "success": False,
            "error_code": "quality_run_scope_required",
            "error": "启动质量评估需要明确的项目和数据源。",
            "retryable": False,
        }, "invalid_scope", False
    datasource = (
        await db.execute(
            sa_select(DataSource).where(
                DataSource.id == datasource_id,
                DataSource.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        return {
            "success": False,
            "error_code": "quality_datasource_not_found",
            "error": "数据源不存在或不属于当前项目。",
            "retryable": False,
        }, "not_found", False
    source_revision, schema_revision = await resolve_quality_revisions(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
    )
    service = QualityRunService(db)
    run = await service.create_or_resume(
        project_id=project_id,
        datasource_id=datasource_id,
        source_revision=source_revision,
        schema_revision=schema_revision,
        check_keys=payload.get("check_keys") or [],
        scan_scope=str(payload.get("scan_scope") or "full"),
        enable_ai_summary=bool(payload.get("enable_ai_summary", True)),
    )
    await db.commit()
    task_id = None
    if run.status == "queued":
        try:
            task_id = enqueue_quality_run(run.run_id)
        except Exception as exc:
            logger.warning("quality run queue submission failed run=%s: %s", run.run_id, exc)
        if task_id is None:
            run = await service.fail_submission(
                run.run_id,
                message="质量任务未进入执行队列，请确认 quality worker 可用后重新评估。",
            )
            await db.commit()
        else:
            run = await service.record_submission(run.run_id, task_id=task_id)
            await db.commit()
    return {
        "kind": "quality_run",
        "success": True,
        "run_id": run.run_id,
        "project_id": run.project_id,
        "datasource_id": run.datasource_id,
        "datasource_name": datasource.name,
        "source_revision": run.source_revision,
        "schema_revision": run.schema_revision,
        "scan_scope": run.scan_scope,
        "status": run.status,
        "progress": int(run.progress or 0),
        "total_partitions": int(run.total_partitions or 0),
        "completed_partitions": int(run.completed_partitions or 0),
        "summary": dict(run.summary or {}),
        "error": dict(run.error or {}) if isinstance(run.error, dict) else run.error,
        "task_id": task_id,
        "display": {
            "title": "质量评估已启动",
            "summary": "质量扫描已交给独立 worker，结果将在质量评估弹框中更新。",
            "presentation_kind": "task",
        },
    }, "queued" if run.status == "queued" else str(run.status), run.status != "failed"


async def adapter_profile_quality_completeness(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Profile null completeness without materializing a file source in memory."""
    try:
        datasource_id = _resolve_datasource_id(payload)
        schema_by_table, table_row_counts, scan_scope = await _quality_scan_metadata(
            db, datasource_id
        )
        total_fields = 0
        missing_fields = 0
        field_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
        observed_row_counts: Dict[str, int] = defaultdict(int)
        async for table_name, row_index, row in _iter_quality_rows(
            db, datasource_id
        ):
            if not isinstance(row, Mapping):
                continue
            observed_row_counts[str(table_name)] += 1
            table_row_count = table_row_counts.get(str(table_name), 0)
            for field_name, value in row.items():
                if not _quality_field_is_completeness_relevant(
                    table_name,
                    field_name,
                    schema_by_table,
                ):
                    continue
                total_fields += 1
                if value not in (None, ""):
                    continue
                missing_fields += 1
                stat = field_stats.setdefault(
                    (str(table_name), str(field_name)),
                    {
                        "table": str(table_name),
                        "column": str(field_name),
                        "missing_count": 0,
                        "total_rows": table_row_count,
                        "sample_size": table_row_count,
                        "scan_scope": scan_scope,
                        "sample_rows": [],
                    },
                )
                stat["missing_count"] += 1
                if len(stat["sample_rows"]) < 5:
                    stat["sample_rows"].append(row_index)
        score = None if total_fields == 0 else round(100 * (1 - missing_fields / total_fields), 1)
        null_fields = []
        for stat in field_stats.values():
            if scan_scope != "full":
                stat["total_rows"] = observed_row_counts.get(str(stat.get("table") or ""), 0)
                stat["sample_size"] = stat["total_rows"]
            total_rows = max(int(stat.get("total_rows") or 0), 1)
            stat["affected_percentage"] = round(stat["missing_count"] / total_rows * 100, 1)
            null_fields.append(stat)
        null_fields.sort(key=lambda item: (item["missing_count"], item["affected_percentage"]), reverse=True)
        return {
            "metric_key": "completeness",
            "score": score,
            **({"status": "not_checked", "evidence_gap": "没有明确必填、主键或业务身份字段可用于完整性评估。"} if score is None else {}),
            "basis": COMPLETENESS_PROFILE_BASIS,
            "total_fields": total_fields,
            "missing_fields": missing_fields,
            "scan_scope": scan_scope,
            "tables": sorted(table_row_counts),
            "null_fields": null_fields[:50],
        }, "completed", True
    except Exception as exc:
        logger.error("profile_quality_completeness failed: %s", exc, exc_info=True)
        return {"error": str(exc), "retryable": True}, "failed", False


async def adapter_profile_quality_uniqueness(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Profile row uniqueness with compact row digests instead of full row copies."""
    try:
        datasource_id = _resolve_datasource_id(payload)
        _schema_by_table, table_row_counts, scan_scope = await _quality_scan_metadata(
            db, datasource_id
        )
        total_rows = sum(table_row_counts.values()) if scan_scope == "full" else 0
        duplicate_rows = 0
        duplicate_groups: List[Dict[str, Any]] = []
        seen_by_table: Dict[str, Set[bytes]] = defaultdict(set)
        duplicate_samples: Dict[Tuple[str, bytes], List[int]] = defaultdict(list)
        duplicate_counts: Dict[Tuple[str, bytes], int] = defaultdict(int)
        observed_row_counts: Dict[str, int] = defaultdict(int)
        async for table_name, row_index, row in _iter_quality_rows(
            db, datasource_id
        ):
            if not isinstance(row, Mapping):
                continue
            if scan_scope != "full":
                total_rows += 1
            observed_row_counts[str(table_name)] += 1
            marker = json.dumps(row, sort_keys=True, ensure_ascii=False, default=str).encode(
                "utf-8"
            )
            digest = hashlib.blake2b(marker, digest_size=16).digest()
            table_key = str(table_name)
            if digest in seen_by_table[table_key]:
                duplicate_rows += 1
                group_key = (table_key, digest)
                duplicate_counts[group_key] += 1
                if len(duplicate_samples[group_key]) < 5:
                    duplicate_samples[group_key].append(row_index)
            else:
                seen_by_table[table_key].add(digest)
        for (table_name, _digest), sample_rows in duplicate_samples.items():
            duplicate_groups.append(
                {
                    "table": table_name,
                    "duplicate_count": duplicate_counts[(table_name, _digest)],
                    "sample_size": (
                        table_row_counts.get(table_name, 0)
                        if scan_scope == "full"
                        else observed_row_counts.get(table_name, 0)
                    ),
                    "scan_scope": scan_scope,
                    "sample_rows": sample_rows[:5],
                }
            )
        score = None if total_rows == 0 else round(100 * (1 - duplicate_rows / total_rows), 1)
        return {
            "metric_key": "uniqueness",
            "score": score,
            **({"status": "not_checked", "evidence_gap": "没有可读取业务行可用于整行重复检查。"} if score is None else {}),
            "basis": UNIQUENESS_PROFILE_BASIS,
            "total_rows": total_rows,
            "duplicate_rows": duplicate_rows,
            "scan_scope": scan_scope,
            "tables": sorted(table_row_counts),
            "duplicate_groups": duplicate_groups[:30],
        }, "completed", True
    except Exception as exc:
        logger.error("profile_quality_uniqueness failed: %s", exc, exc_info=True)
        return {"error": str(exc), "retryable": True}, "failed", False


async def adapter_profile_quality_validity(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Profile basic schema validity from a streamed file scan."""
    try:
        datasource_id = _resolve_datasource_id(payload)
        schema_by_table, table_row_counts, scan_scope = await _quality_scan_metadata(
            db, datasource_id
        )
        checked_values = 0
        invalid_values = 0
        invalid_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
        observed_row_counts: Dict[str, int] = defaultdict(int)
        columns_by_table = {
            table_name: {
                str(column.get("name")): str(column.get("type") or "").lower()
                for column in metadata.get("columns", [])
                if isinstance(column, Mapping) and column.get("name")
            }
            for table_name, metadata in schema_by_table.items()
        }
        async for table_name, row_index, row in _iter_quality_rows(
            db, datasource_id
        ):
            if not isinstance(row, Mapping):
                continue
            observed_row_counts[str(table_name)] += 1
            columns = columns_by_table.get(str(table_name), {})
            table_row_count = table_row_counts.get(str(table_name), 0)
            for field_name, value in row.items():
                if value is None or field_name not in columns:
                    continue
                checked_values += 1
                if not _looks_valid_for_type(value, columns[field_name]):
                    invalid_values += 1
                    stat = invalid_stats.setdefault(
                        (str(table_name), str(field_name)),
                        {
                            "table": str(table_name),
                            "column": str(field_name),
                            "expected_type": columns[field_name],
                            "invalid_count": 0,
                            "total_rows": table_row_count,
                            "sample_size": table_row_count,
                            "scan_scope": scan_scope,
                            "sample_rows": [],
                            "sample_values": [],
                        },
                    )
                    stat["invalid_count"] += 1
                    if len(stat["sample_rows"]) < 5:
                        stat["sample_rows"].append(row_index)
                    if len(stat["sample_values"]) < 5:
                        stat["sample_values"].append(str(value))
        score = None if checked_values == 0 else round(100 * (1 - invalid_values / checked_values), 1)
        invalid_fields = []
        for stat in invalid_stats.values():
            if scan_scope != "full":
                stat["total_rows"] = observed_row_counts.get(str(stat.get("table") or ""), 0)
                stat["sample_size"] = stat["total_rows"]
            total_rows = max(int(stat.get("total_rows") or 0), 1)
            stat["affected_percentage"] = round(stat["invalid_count"] / total_rows * 100, 1)
            invalid_fields.append(stat)
        invalid_fields.sort(key=lambda item: (item["invalid_count"], item["affected_percentage"]), reverse=True)
        return {
            "metric_key": "validity",
            "score": score,
            **({"status": "not_checked", "evidence_gap": "没有可按 Schema 类型校验的非空值。"} if score is None else {}),
            "checked_values": checked_values,
            "invalid_values": invalid_values,
            "scan_scope": scan_scope,
            "tables": sorted(table_row_counts),
            "invalid_fields": invalid_fields[:50],
        }, "completed", True
    except Exception as exc:
        logger.error("profile_quality_validity failed: %s", exc, exc_info=True)
        return {"error": str(exc), "retryable": True}, "failed", False


async def _load_identity_check_exclusions(
    db: AsyncSession,
    datasource_id: Any,
) -> Set[str]:
    """读取用户明确排除出身份/唯一性校验的表集合。"""
    if not datasource_id:
        return set()
    from app.models import DataSource

    datasource = await db.scalar(sa_select(DataSource).where(DataSource.id == int(datasource_id)))
    config = datasource.config if datasource is not None and isinstance(datasource.config, Mapping) else {}
    exclusions = config.get("quality_identity_check_exclusions")
    if not isinstance(exclusions, Mapping):
        return set()
    return {
        str(table).strip()
        for table, entry in exclusions.items()
        if str(table).strip() and isinstance(entry, Mapping) and entry.get("excluded")
    }


def _excluded_identity_profile(
    *,
    table_name: str,
    scan_scope: str,
    declared_row_count: int,
) -> Dict[str, Any]:
    """为已排除身份校验的表生成中性画像，不产生身份类发现。"""
    return {
        "table": table_name,
        "score": None,
        "status": "not_checked",
        "strategy": "excluded_from_identity_check",
        "identity_fields": [],
        "row_count": int(declared_row_count or 0),
        "scan_scope": scan_scope,
        "needs_attention": False,
        "sample_size": 0,
        "non_null_rate": 0.0,
        "unique_rate": 0.0,
        "unique_count": 0,
        "evidence": ["用户已明确该表不参与身份/唯一性校验"],
    }


async def adapter_profile_quality_identifiability(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Profile stable row identifiers while retaining only compact identity digests."""
    try:
        datasource_id = _resolve_datasource_id(payload)
        schema_by_table, table_row_counts, scan_scope = await _quality_scan_metadata(
            db, datasource_id
        )
        excluded_tables = await _load_identity_check_exclusions(db, datasource_id)
        table_names = sorted(table_row_counts)
        groups_by_table: Dict[str, List[Tuple[str, ...]]] = {}
        for table_name in table_names:
            if table_name in excluded_tables:
                continue
            metadata = schema_by_table.get(table_name, {})
            columns = [item for item in metadata.get("columns", []) if isinstance(item, Mapping)]
            column_names = [_quality_column_name(column) for column in columns if _quality_column_name(column)]
            declared_fields = [
                _quality_column_name(column)
                for column in columns
                if _quality_column_name(column) and _quality_column_is_primary_key(column)
            ]
            if declared_fields:
                groups_by_table[table_name] = [tuple(declared_fields)]
                continue
            candidate_names = _quality_identity_candidate_names(columns)
            groups_by_table[table_name] = [
                tuple(field_group)
                for size in (1, 2, 3)
                for field_group in combinations(candidate_names[:8], size)
            ]
        states: Dict[str, Dict[str, Any]] = {
            table_name: {
                "sample_size": 0,
                "complete_count": defaultdict(int),
                "unique_values": defaultdict(set),
                "sample_fields": [],
            }
            for table_name in table_names
        }
        async for table_name, _row_index, row in _iter_quality_rows(
            db, datasource_id
        ):
            if not isinstance(row, Mapping):
                continue
            table_key = str(table_name)
            state = states.setdefault(
                table_key,
                {
                    "sample_size": 0,
                    "complete_count": defaultdict(int),
                    "unique_values": defaultdict(set),
                    "sample_fields": [],
                },
            )
            state["sample_size"] += 1
            if not state["sample_fields"]:
                state["sample_fields"] = [str(field) for field in row]
            for fields in groups_by_table.get(table_key, []):
                values = tuple(str(row.get(field) if row.get(field) is not None else "").strip() for field in fields)
                if not all(values):
                    continue
                state["complete_count"][fields] += 1
                state["unique_values"][fields].add(
                    hashlib.blake2b(
                        json.dumps(values, ensure_ascii=False).encode("utf-8"),
                        digest_size=16,
                    ).digest()
                )
        table_profiles: List[Dict[str, Any]] = []
        identity_issues: List[Dict[str, Any]] = []

        for table_name in table_names:
            metadata = schema_by_table.get(table_name, {})
            if table_name in excluded_tables:
                table_profiles.append(
                    _excluded_identity_profile(
                        table_name=table_name,
                        scan_scope=scan_scope,
                        declared_row_count=int(metadata.get("row_count") or 0),
                    )
                )
                continue
            columns = [item for item in metadata.get("columns", []) if isinstance(item, Mapping)]
            if not columns and states.get(table_name, {}).get("sample_size"):
                columns = [
                    {"name": name, "primary_key": False}
                    for name in states.get(table_name, {}).get("sample_fields", [])
                ]
            state = states.get(table_name) or {}
            stats_by_fields = {
                tuple(fields): {
                    "sample_size": int(state.get("sample_size") or 0),
                    "complete_count": int((state.get("complete_count") or {}).get(fields, 0)),
                    "unique_count": len((state.get("unique_values") or {}).get(fields, set())),
                }
                for fields in groups_by_table.get(table_name, [])
            }
            profile = _profile_table_identifiability_from_stats(
                table_name=table_name,
                columns=columns,
                stats_by_fields=stats_by_fields,
                scan_scope=scan_scope,
                declared_row_count=int(metadata.get("row_count") or 0),
            )
            table_profiles.append(profile)
            # A source table is allowed to have no declared identity.  That is
            # an unassessed modeling choice, not a source-quality failure.  Only
            # a declared/selected candidate with measured rows can produce an
            # actionable identity finding.
            if (
                not profile["needs_attention"]
                or not profile.get("identity_fields")
                or not int(profile.get("sample_size") or 0)
            ):
                continue
            fields = list(profile.get("identity_fields") or [])
            field_text = "、".join(fields)
            if fields:
                description = (
                    f"表「{table_name}」的候选标识字段「{field_text}」在当前检查范围内"
                    f"非空率为 {profile['non_null_rate'] * 100:.1f}%、唯一率为 {profile['unique_rate'] * 100:.1f}%，"
                    "尚不能稳定标识每条记录。"
                )
            else:
                description = f"表「{table_name}」未声明主键，也未找到可验证的编号、编码或业务标识字段。"
            identity_issues.append(
                {
                    "title": f"{table_name} 缺少稳定记录标识",
                    "dimension": "identifiability",
                    "severity": "high" if profile["score"] < 50 else "medium",
                    "table": table_name,
                    "column": ", ".join(fields),
                    "table_name": table_name,
                    "field_name": ", ".join(fields),
                    "issue_scope": "field" if fields else "table",
                    "scan_scope": scan_scope,
                    "sample_size": profile["sample_size"],
                    "affected_count": (
                        profile["sample_size"] if scan_scope == "sample" else profile["row_count"]
                    ),
                    "affected_percentage": 100.0,
                    "description": description,
                    "cause": "源结构未声明主键，或现有业务键存在空值、重复值，无法形成稳定记录身份。",
                    "impact": "缺少稳定标识会影响对象去重、字段映射、增量合并和目标端幂等写入。",
                    "recommendation": (
                        f"请确认「{table_name}」的主键或业务键，并保证组成字段非空且唯一；"
                        "必要时增加受治理的组合键或代理键。"
                    ),
                }
            )

        rollup = _build_identifiability_rollup(table_profiles)
        # No declared/selected identity or no readable rows means this
        # dimension has no evidence. It must remain unassessed instead of
        # becoming a synthetic perfect score.
        score = rollup["score"]
        declared_count = sum(item["strategy"] == "declared_primary_key" for item in table_profiles)
        candidate_count = sum(
            item["strategy"] == "verified_business_key"
            and _identity_profile_is_stable(item)
            for item in table_profiles
        )
        return {
            "metric_key": "identifiability",
            "score": score,
            "partial_score": rollup["partial_score"],
            "identity_score_total": rollup["identity_score_total"],
            "evaluated_table_count": rollup["evaluated_table_count"],
            "unassessed_table_count": rollup["unassessed_table_count"],
            "verified_table_count": rollup["verified_table_count"],
            **({
                "status": "not_checked",
                "evidence_gap": "没有已声明或已验证的身份字段和可读取数据行可用于可识别性评估。",
            } if score is None else {}),
            "table_count": len(table_profiles),
            "tables_with_declared_key": declared_count,
            "tables_with_candidate_key": candidate_count,
            "tables_without_stable_key": rollup["tables_without_stable_key"],
            "healthy_table_count": rollup["healthy_table_count"],
            "scan_scope": scan_scope,
            "tables": table_names,
            "table_profiles": rollup["unverified_table_profiles"],
            "table_profile_scope": "unverified_only",
            "stable_key_candidates": _compact_stable_identity_candidates(table_profiles),
            "identity_issues": identity_issues,
            "basis": "自动检查 Schema 显式主键和明确标注的业务键；其他身份候选由 Agent 语义判断后通过 key_candidate 调查验证。",
        }, "completed", True
    except Exception as exc:
        logger.error("profile_quality_identifiability failed: %s", exc, exc_info=True)
        return {"error": str(exc), "retryable": True}, "failed", False


def _quality_column_name(column: Mapping[str, Any]) -> str:
    return str(column.get("name") or column.get("column_name") or column.get("field") or "").strip()


def _quality_column_is_primary_key(column: Mapping[str, Any]) -> bool:
    """已声明的身份键：显式主键，或数据接入阶段确认后回填的业务键。

    ``_apply_confirmed_identity_keys`` 会把数据接入阶段确认的业务键以
    ``identity_key=True`` 回填到 Schema 列上；这里必须一并视为已声明身份，
    否则质量评估会无视接入阶段已确认的身份键，误报“尚无稳定键”。
    """
    return bool(
        column.get("primary_key")
        or column.get("is_primary_key")
        or column.get("isPK")
        or column.get("pk")
        or column.get("identity_key")
        or column.get("is_identity_key")
    )


def _looks_like_identity_column(
    column_name: str,
    column: Mapping[str, Any] | None = None,
) -> bool:
    """Return only an explicitly governed identity declaration.

    Names and descriptions are model evidence, not deterministic identity
    facts. The Harness can send a lightweight-model decision to a
    ``key_candidate`` investigation; this helper must not recreate that
    semantic decision from suffixes such as ``ID`` or ``code``.
    """

    if not str(column_name or "").strip() or not isinstance(column, Mapping):
        return False
    return bool(
        _quality_column_is_primary_key(column)
        or _quality_column_is_explicit_business_key(column)
    )


def _quality_identity_candidate_names(columns: Iterable[Mapping[str, Any]]) -> list[str]:
    """Return only source fields with an explicit identity declaration."""

    names: list[str] = []
    for column in columns:
        if not isinstance(column, Mapping):
            continue
        name = _quality_column_name(column)
        if name and _looks_like_identity_column(name, column):
            names.append(name)
    return names


def _quality_schema_column(
    schema_by_table: Mapping[str, Any] | None,
    table_name: Any,
    field_name: Any,
) -> Mapping[str, Any] | None:
    """Return schema metadata for a field without assuming source name casing."""

    if not isinstance(schema_by_table, Mapping):
        return None
    table_text = str(table_name or "").strip()
    field_text = str(field_name or "").strip()
    if not table_text or not field_text:
        return None
    table_payload = schema_by_table.get(table_text)
    if not isinstance(table_payload, Mapping):
        folded_table = table_text.casefold()
        table_payload = next(
            (
                value
                for key, value in schema_by_table.items()
                if str(key).strip().casefold() == folded_table
            ),
            None,
        )
    if not isinstance(table_payload, Mapping):
        return None
    folded_field = field_text.casefold()
    for column in table_payload.get("columns") or []:
        if not isinstance(column, Mapping):
            continue
        name = str(column.get("name") or column.get("column_name") or "").strip()
        if name and name.casefold() == folded_field:
            return column
    return None


def _quality_column_is_required(column: Mapping[str, Any] | None) -> bool:
    if not isinstance(column, Mapping):
        return False
    return bool(
        column.get("required") is True
        or column.get("is_required") is True
        or column.get("nullable") is False
        or column.get("primary_key") is True
        or column.get("is_primary_key") is True
        or column.get("isPK") is True
        or column.get("pk") is True
    )


def _quality_column_semantic_family(column: Mapping[str, Any] | None) -> str:
    if not isinstance(column, Mapping):
        return ""
    candidates = [column.get("semantic_family")]
    type_semantics = column.get("type_semantics")
    type_evidence = column.get("type_evidence")
    if isinstance(type_semantics, Mapping):
        candidates.append(type_semantics.get("family"))
    if isinstance(type_evidence, Mapping):
        candidates.append(type_evidence.get("semantic_family"))
    for candidate in candidates:
        value = str(candidate or "").strip().casefold()
        if value:
            return value
    return ""


def _quality_column_is_explicit_business_key(column: Mapping[str, Any] | None) -> bool:
    if not isinstance(column, Mapping):
        return False
    return any(
        column.get(key) is True
        for key in ("business_key", "is_business_key", "identity_key", "is_identity_key")
    )


def _quality_schema_is_rich(column: Mapping[str, Any] | None) -> bool:
    if not isinstance(column, Mapping):
        return False
    return any(
        key in column
        for key in (
            "nullable",
            "required",
            "is_required",
            "primary_key",
            "is_primary_key",
            "type_semantics",
            "type_evidence",
            "semantic_family",
        )
    )


def _quality_field_is_completeness_relevant(
    table_name: Any,
    field_name: Any,
    schema_by_table: Mapping[str, Any] | None,
) -> bool:
    """Measure fields that can affect governance, not conditional attributes."""

    column = _quality_schema_column(schema_by_table, table_name, field_name)
    if column is None or not _quality_schema_is_rich(column):
        # Keep historical behavior for sparse/mock schemas with no semantic
        # evidence or nullability contract.
        return True
    return bool(
        _quality_column_is_required(column)
        or _quality_column_is_explicit_business_key(column)
    )


def _quality_null_field_is_actionable(
    item: Mapping[str, Any],
    schema_by_table: Mapping[str, Any] | None = None,
    identity_field_refs: Set[Tuple[str, str]] | None = None,
) -> bool:
    """Keep nulls that can change identity, relation, or required fields."""

    if item.get("actionable") is False or item.get("is_issue") is False:
        return False
    if any(
        item.get(key) is True
        for key in (
            "required",
            "is_required",
            "primary_key",
            "is_primary_key",
            "business_key",
            "foreign_key",
        )
    ):
        return True
    table_name = item.get("table_name") or item.get("table")
    field_name = item.get("field_name") or item.get("column")
    identity_ref = (
        str(table_name or "").strip().casefold(),
        str(field_name or "").strip().casefold(),
    )
    if identity_field_refs and identity_ref in identity_field_refs:
        return True
    column = _quality_schema_column(schema_by_table, table_name, field_name)
    if column is not None:
        if _quality_column_is_required(column):
            return True
        if _quality_column_is_explicit_business_key(column):
            return True
        if _quality_schema_is_rich(column):
            return False
    return _looks_like_identity_column(str(field_name or ""))


def _identity_value_profile(rows: Iterable[Mapping[str, Any]], fields: List[str]) -> Dict[str, Any]:
    materialized_rows = [row for row in rows if isinstance(row, Mapping)]
    complete_values: List[Tuple[str, ...]] = []
    for row in materialized_rows:
        parts = tuple(str(row.get(field) if row.get(field) is not None else "").strip() for field in fields)
        if all(parts):
            complete_values.append(parts)
    sample_size = len(materialized_rows)
    complete_count = len(complete_values)
    unique_count = len(set(complete_values))
    return {
        "sample_size": sample_size,
        "non_null_rate": round(complete_count / sample_size, 4) if sample_size else 0.0,
        "unique_rate": round(unique_count / complete_count, 4) if complete_count else 0.0,
        "unique_count": unique_count,
    }


def _identity_stats_from_counts(
    *,
    sample_size: int,
    complete_count: int,
    unique_count: int,
) -> Dict[str, Any]:
    return {
        "sample_size": int(sample_size),
        "non_null_rate": round(complete_count / sample_size, 4) if sample_size else 0.0,
        "unique_rate": round(unique_count / complete_count, 4) if complete_count else 0.0,
        "unique_count": int(unique_count),
    }


def _identity_profile_is_evaluable(profile: Mapping[str, Any]) -> bool:
    """Return whether a table has measured identity evidence, not just a name."""

    return bool(
        str(profile.get("strategy") or "").strip()
        in {
            "declared_primary_key",
            "verified_business_key",
            "unstable_candidate_key",
        }
        and int(profile.get("sample_size") or profile.get("row_count") or 0) > 0
        and profile.get("score") is not None
    )


def _identity_profile_is_stable(profile: Mapping[str, Any]) -> bool:
    """Return whether full evidence proves a stable record identity."""

    return bool(
        _identity_profile_is_evaluable(profile)
        and not bool(profile.get("needs_attention"))
        and str(profile.get("strategy") or "").strip()
        in {"declared_primary_key", "verified_business_key"}
    )


def _build_identifiability_rollup(
    table_profiles: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Aggregate identity evidence without treating an unassessed table as healthy.

    A table without a declared or verified key is a governance evidence gap,
    not a source-data defect by itself.  It must nevertheless remain outside
    the healthy count and prevent an authoritative dimension score.
    """

    normalized = [dict(item) for item in table_profiles if isinstance(item, Mapping)]
    evaluable = [item for item in normalized if _identity_profile_is_evaluable(item)]
    stable = [item for item in normalized if _identity_profile_is_stable(item)]
    unverified = [item for item in normalized if not _identity_profile_is_stable(item)]
    score_total = sum(float(item.get("score") or 0.0) for item in evaluable)
    evaluated_count = len(evaluable)
    table_count = len(normalized)
    partial_score = round(score_total / evaluated_count, 1) if evaluated_count else None
    return {
        "score": partial_score if table_count and evaluated_count == table_count else None,
        "partial_score": partial_score,
        "identity_score_total": score_total,
        "evaluated_table_count": evaluated_count,
        "unassessed_table_count": max(0, table_count - evaluated_count),
        "verified_table_count": len(stable),
        "tables_without_stable_key": len(unverified),
        "healthy_table_count": len(stable),
        "unverified_table_profiles": unverified,
    }


def _compact_stable_identity_candidates(
    table_profiles: Iterable[Mapping[str, Any]],
) -> list[Dict[str, Any]]:
    """Keep the inferred identity evidence needed by downstream modeling."""

    candidates: list[Dict[str, Any]] = []
    for raw_profile in table_profiles:
        if not isinstance(raw_profile, Mapping):
            continue
        strategy = str(raw_profile.get("strategy") or "").strip()
        scan_scope = str(raw_profile.get("scan_scope") or "").strip().casefold()
        non_null_rate = float(raw_profile.get("non_null_rate") or 0.0)
        unique_rate = float(raw_profile.get("unique_rate") or 0.0)
        fields = [
            str(field).strip()
            for field in raw_profile.get("identity_fields") or []
            if str(field).strip()
        ]
        if (
            strategy != "verified_business_key"
            or scan_scope != "full"
            or non_null_rate < 1.0
            or unique_rate < 1.0
            or not fields
        ):
            continue
        candidates.append(
            {
                "table": str(
                    raw_profile.get("table") or raw_profile.get("table_name") or ""
                ).strip(),
                "identity_fields": fields,
                "strategy": strategy,
                "scan_scope": "full",
                "sample_size": int(raw_profile.get("sample_size") or 0),
                "non_null_rate": non_null_rate,
                "unique_rate": unique_rate,
                "row_count": int(raw_profile.get("row_count") or 0),
            }
        )
    return candidates


def _profile_table_identifiability_from_stats(
    *,
    table_name: str,
    columns: List[Mapping[str, Any]],
    stats_by_fields: Mapping[Tuple[str, ...], Mapping[str, Any]],
    scan_scope: str,
    declared_row_count: int,
) -> Dict[str, Any]:
    """Build the existing identity profile contract from streaming counters."""
    column_names = [_quality_column_name(column) for column in columns if _quality_column_name(column)]
    declared_fields = [
        _quality_column_name(column)
        for column in columns
        if _quality_column_name(column) and _quality_column_is_primary_key(column)
    ]
    observed_row_count = max(
        (int(next(iter(stats_by_fields.values())).get("sample_size") or 0)
         if stats_by_fields else 0),
        int(declared_row_count or 0),
    )

    def stats_for(fields: Iterable[str]) -> Dict[str, Any]:
        key = tuple(fields)
        raw = stats_by_fields.get(key) or {}
        return _identity_stats_from_counts(
            sample_size=int(raw.get("sample_size") or observed_row_count or 0),
            complete_count=int(raw.get("complete_count") or 0),
            unique_count=int(raw.get("unique_count") or 0),
        )

    if declared_fields:
        stats = stats_for(declared_fields)
        score = (
            round((stats["unique_rate"] * 0.55 + stats["non_null_rate"] * 0.45) * 100, 1)
            if stats["sample_size"]
            else None
        )
        return {
            "table": table_name,
            "score": score,
            **({
                "status": "not_checked",
                "evidence_gap": "已声明主键但没有可读取数据行可用于非空率和唯一率评估。",
            } if score is None else {}),
            "strategy": "declared_primary_key",
            "identity_fields": declared_fields,
            "row_count": max(int(declared_row_count or 0), stats["sample_size"]),
            "scan_scope": scan_scope,
            "needs_attention": bool(
                stats["sample_size"]
                and (stats["unique_rate"] < 1.0 or stats["non_null_rate"] < 1.0)
            ),
            **stats,
            "evidence": ["已确认主键或业务键"],
        }

    candidate_names = _quality_identity_candidate_names(columns)
    candidates: List[Dict[str, Any]] = []
    for size in (1, 2, 3):
        for field_group in combinations(candidate_names[:8], size):
            fields = list(field_group)
            stats = stats_for(fields)
            if not stats["sample_size"]:
                continue
            raw_score = round((stats["unique_rate"] * 0.55 + stats["non_null_rate"] * 0.45) * 100, 1)
            candidates.append({"fields": fields, "raw_score": raw_score, **stats})

    stable_candidates = [
        item for item in candidates
        if scan_scope == "full"
        and item["unique_rate"] >= 1.0
        and item["non_null_rate"] >= 1.0
    ]
    if stable_candidates:
        best = sorted(
            stable_candidates,
            key=lambda item: (item["raw_score"], -len(item["fields"])),
            reverse=True,
        )[0]
        return {
            "table": table_name,
            "score": best["raw_score"],
            "strategy": "verified_business_key",
            "identity_fields": best["fields"],
            "row_count": max(int(declared_row_count or 0), best["sample_size"]),
            "scan_scope": scan_scope,
            "needs_attention": False,
            "sample_size": best["sample_size"],
            "non_null_rate": best["non_null_rate"],
            "unique_rate": best["unique_rate"],
            "unique_count": best["unique_count"],
            "evidence": ["Schema 明确标注的业务键在当前检查范围内非空且唯一"],
        }

    if candidates:
        best = sorted(candidates, key=lambda item: (item["raw_score"], -len(item["fields"])), reverse=True)[0]
        return {
            "table": table_name,
            "score": min(60.0, best["raw_score"]),
            "strategy": "unstable_candidate_key",
            "identity_fields": best["fields"],
            "row_count": max(int(declared_row_count or 0), best["sample_size"]),
            "scan_scope": scan_scope,
            "needs_attention": True,
            "sample_size": best["sample_size"],
            "non_null_rate": best["non_null_rate"],
            "unique_rate": best["unique_rate"],
            "unique_count": best["unique_count"],
            "evidence": ["存在标识类字段，但当前检查范围不能证明其稳定唯一"],
        }

    if candidate_names:
        return {
            "table": table_name,
            "score": None if not observed_row_count else 40.0,
            **({
                "status": "not_checked",
                "evidence_gap": "存在候选身份字段，但没有可读取数据行可用于非空率和唯一率评估。",
            } if not observed_row_count else {}),
            "strategy": "unverified_candidate_key",
            "identity_fields": [candidate_names[0]],
            "row_count": max(int(declared_row_count or 0), observed_row_count),
            "scan_scope": scan_scope,
            "needs_attention": True,
            "sample_size": observed_row_count,
            "non_null_rate": 0.0,
            "unique_rate": 0.0,
            "unique_count": 0,
            "evidence": ["Schema 中存在标识类字段，但缺少可验证的数据行"],
        }

    return {
        "table": table_name,
        "score": None,
        "status": "not_checked",
        "evidence_gap": "未声明主键或业务键；本次不将身份缺失伪装成满分。",
        "strategy": "identity_missing" if column_names else "schema_missing",
        "identity_fields": [],
        "row_count": max(int(declared_row_count or 0), observed_row_count),
        "scan_scope": scan_scope,
        "needs_attention": False,
        "sample_size": observed_row_count,
        "non_null_rate": 0.0,
        "unique_rate": 0.0,
        "unique_count": 0,
        "evidence": ["未声明身份字段；本次不将其作为数据质量问题"],
    }


def _profile_table_identifiability(
    *,
    table_name: str,
    columns: List[Mapping[str, Any]],
    rows: List[Mapping[str, Any]],
    scan_scope: str,
    declared_row_count: int,
) -> Dict[str, Any]:
    column_names = [_quality_column_name(column) for column in columns if _quality_column_name(column)]
    declared_fields = [
        _quality_column_name(column)
        for column in columns
        if _quality_column_name(column) and _quality_column_is_primary_key(column)
    ]
    row_count = max(int(declared_row_count or 0), len(rows))

    if declared_fields:
        stats = _identity_value_profile(rows, declared_fields)
        score = (
            round((stats["unique_rate"] * 0.55 + stats["non_null_rate"] * 0.45) * 100, 1)
            if stats["sample_size"]
            else None
        )
        return {
            "table": table_name,
            "score": score,
            **({
                "status": "not_checked",
                "evidence_gap": "已声明主键但没有可读取数据行可用于非空率和唯一率评估。",
            } if score is None else {}),
            "strategy": "declared_primary_key",
            "identity_fields": declared_fields,
            "row_count": row_count,
            "scan_scope": scan_scope,
            "needs_attention": bool(
                stats["sample_size"]
                and (stats["unique_rate"] < 1.0 or stats["non_null_rate"] < 1.0)
            ),
            **stats,
            "evidence": ["已确认主键或业务键"],
        }

    candidate_names = _quality_identity_candidate_names(columns)
    candidates: List[Dict[str, Any]] = []
    for size in (1, 2, 3):
        for field_group in combinations(candidate_names[:8], size):
            fields = list(field_group)
            stats = _identity_value_profile(rows, fields)
            if not stats["sample_size"]:
                continue
            raw_score = round((stats["unique_rate"] * 0.55 + stats["non_null_rate"] * 0.45) * 100, 1)
            candidates.append({"fields": fields, "raw_score": raw_score, **stats})

    stable_candidates = [
        item for item in candidates
        if scan_scope == "full"
        and item["unique_rate"] >= 1.0
        and item["non_null_rate"] >= 1.0
    ]
    if stable_candidates:
        best = sorted(
            stable_candidates,
            key=lambda item: (item["raw_score"], -len(item["fields"])),
            reverse=True,
        )[0]
        return {
            "table": table_name,
            "score": best["raw_score"],
            "strategy": "verified_business_key",
            "identity_fields": best["fields"],
            "row_count": row_count,
            "scan_scope": scan_scope,
            "needs_attention": False,
            "sample_size": best["sample_size"],
            "non_null_rate": best["non_null_rate"],
            "unique_rate": best["unique_rate"],
            "unique_count": best["unique_count"],
            "evidence": ["Schema 明确标注的业务键在当前检查范围内非空且唯一"],
        }

    if candidates:
        best = sorted(candidates, key=lambda item: (item["raw_score"], -len(item["fields"])), reverse=True)[0]
        return {
            "table": table_name,
            "score": min(60.0, best["raw_score"]),
            "strategy": "unstable_candidate_key",
            "identity_fields": best["fields"],
            "row_count": row_count,
            "scan_scope": scan_scope,
            "needs_attention": True,
            "sample_size": best["sample_size"],
            "non_null_rate": best["non_null_rate"],
            "unique_rate": best["unique_rate"],
            "unique_count": best["unique_count"],
            "evidence": ["存在标识类字段，但当前检查范围不能证明其稳定唯一"],
        }

    if candidate_names:
        return {
            "table": table_name,
            "score": None if not row_count else 40.0,
            **({
                "status": "not_checked",
                "evidence_gap": "存在候选身份字段，但没有可读取数据行可用于非空率和唯一率评估。",
            } if not row_count else {}),
            "strategy": "unverified_candidate_key",
            "identity_fields": [candidate_names[0]],
            "row_count": row_count,
            "scan_scope": scan_scope,
            "needs_attention": True,
            "sample_size": 0,
            "non_null_rate": 0.0,
            "unique_rate": 0.0,
            "unique_count": 0,
            "evidence": ["Schema 中存在标识类字段，但缺少可验证的数据行"],
        }

    return {
        "table": table_name,
        "score": None,
        "status": "not_checked",
        "evidence_gap": "未声明主键或业务键；本次不将身份缺失伪装成满分。",
        "strategy": "identity_missing" if column_names else "schema_missing",
        "identity_fields": [],
        "row_count": row_count,
        "scan_scope": scan_scope,
        "needs_attention": False,
        "sample_size": len(rows),
        "non_null_rate": 0.0,
        "unique_rate": 0.0,
        "unique_count": 0,
        "evidence": ["未声明身份字段；本次不将其作为数据质量问题"],
    }


async def _full_scan_uniqueness_stats(
    db: AsyncSession,
    datasource_id: Any,
    table_names: Iterable[str],
) -> tuple[int, int]:
    """Aggregate exact row duplicates in PostgreSQL without loading rows."""
    from app.models import DatasourceRow

    total_rows = 0
    duplicate_rows = 0
    row_hash = func.md5(cast(DatasourceRow.row_data, Text))
    for table_name in table_names:
        scope = and_(
            DatasourceRow.datasource_id == int(datasource_id),
            DatasourceRow.table_name == str(table_name),
            or_(DatasourceRow.row_state.is_(None), DatasourceRow.row_state != "deleted"),
        )
        total = int(await db.scalar(sa_select(func.count(DatasourceRow.id)).where(scope)) or 0)
        distinct = int(
            await db.scalar(sa_select(func.count(func.distinct(row_hash))).where(scope)) or 0
        )
        total_rows += total
        duplicate_rows += max(total - distinct, 0)
    return total_rows, duplicate_rows


async def _full_scan_identity_stats(
    db: AsyncSession,
    datasource_id: Any,
    identity_groups_by_table: Mapping[str, list[tuple[str, ...]]],
    identity_states: MutableMapping[str, Dict[str, Any]],
    table_row_counts: Mapping[str, Any],
) -> None:
    """Populate identity counters with source-side JSONB aggregates."""
    from app.models import DatasourceRow

    for table_name, groups in identity_groups_by_table.items():
        scope = and_(
            DatasourceRow.datasource_id == int(datasource_id),
            DatasourceRow.table_name == str(table_name),
            or_(DatasourceRow.row_state.is_(None), DatasourceRow.row_state != "deleted"),
        )
        row_count = int(
            await db.scalar(sa_select(func.count(DatasourceRow.id)).where(scope))
            or table_row_counts.get(table_name)
            or 0
        )
        state = identity_states.setdefault(
            str(table_name),
            {
                "sample_size": 0,
                "complete_count": defaultdict(int),
                "unique_values": defaultdict(set),
                "unique_counts": defaultdict(int),
                "sample_fields": [],
            },
        )
        state["sample_size"] = row_count
        for fields in groups:
            expressions = [DatasourceRow.row_data[field].astext for field in fields]
            complete = and_(*[
                expression.is_not(None)
                for expression in expressions
            ], *[
                expression != ""
                for expression in expressions
            ])
            composite = func.concat_ws("\x1f", *[
                func.coalesce(expression, "") for expression in expressions
            ])
            complete_count = int(
                await db.scalar(
                    sa_select(func.count(DatasourceRow.id)).where(scope, complete)
                )
                or 0
            )
            unique_count = int(
                await db.scalar(
                    sa_select(func.count(func.distinct(composite))).where(scope, complete)
                )
                or 0
            )
            state["complete_count"][fields] = complete_count
            state["unique_counts"][fields] = unique_count


def _quality_table_name(value: Any) -> str:
    """把一个 profile 的 `tables` 元素归一成表名。

    六维画像写字符串（`"orders"`），而辅助事实 `volume_freshness` 写结构
    （`{"table": "orders", ...}`）。直接 `str(value)` 会把结构体变成一个"幽灵表名"，
    让 `total_tables` 把同一张表数成两张（2026-09-17 修）。
    """

    if isinstance(value, Mapping):
        for key in ("table", "table_name", "name", "table_label"):
            name = str(value.get(key) or "").strip()
            if name:
                return name
        return ""
    return str(value or "").strip()


def _quality_report_scope_summary(payload: Mapping[str, Any]) -> Dict[str, Any]:
    profiles = payload.get("profiles")
    profiles = profiles if isinstance(profiles, Mapping) else {}
    scan_scope = str(payload.get("scan_scope") or "").strip().lower()
    table_names: Set[str] = set()
    total_rows = 0

    for profile in profiles.values():
        if not isinstance(profile, Mapping):
            continue
        if not scan_scope:
            scan_scope = str(profile.get("scan_scope") or "").strip().lower()
        for raw_table in profile.get("tables") or []:
            table_name = _quality_table_name(raw_table)
            if table_name:
                table_names.add(table_name)

    uniqueness = profiles.get("uniqueness")
    if isinstance(uniqueness, Mapping):
        total_rows = _coerce_positive_int(uniqueness.get("total_rows"))

    identifiability = profiles.get("identifiability")
    if isinstance(identifiability, Mapping):
        for table_profile in identifiability.get("table_profiles") or []:
            if not isinstance(table_profile, Mapping):
                continue
            table_name = str(table_profile.get("table") or "").strip()
            if table_name:
                table_names.add(table_name)
        if not total_rows:
            total_rows = sum(
                _coerce_positive_int(table_profile.get("row_count"))
                for table_profile in identifiability.get("table_profiles") or []
                if isinstance(table_profile, Mapping)
            )

    summary: Dict[str, Any] = {}
    if scan_scope in {"full", "sample"}:
        summary["scan_scope"] = scan_scope
    if table_names:
        summary["total_tables"] = len(table_names)
    elif isinstance(identifiability, Mapping) and identifiability.get("table_count") is not None:
        summary["total_tables"] = _coerce_positive_int(identifiability.get("table_count"))
    if total_rows:
        summary["total_rows"] = total_rows
    return summary


async def adapter_assemble_quality_report(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Assemble deterministic quality report payload from metric tool outputs."""
    try:
        payload = _normalize_nested_payload(payload)
        datasource_hint = _resolve_datasource_id(payload)
        current_profile = await _recover_quality_payload_from_timeline(
            db,
            conversation=conversation,
            session_id=session_id,
            preferred_tools=("profile_data_quality",),
            message_id=str(payload.get("source_message_id") or "").strip(),
            require_message_id=True,
            datasource_id=datasource_hint,
        )
        if current_profile:
            current_profiles = (
                dict(current_profile.get("profiles") or {})
                if isinstance(current_profile.get("profiles"), Mapping)
                else {}
            )
            deterministic_scores = {
                str(dimension): _coerce_score(profile.get("score"))
                for dimension, profile in current_profiles.items()
                if isinstance(profile, Mapping) and profile.get("score") is not None
            }
            payload = {
                **current_profile,
                **{key: value for key, value in payload.items() if value not in (None, "")},
                "profiles": current_profiles,
                "dimension_scores": {
                    **(
                        dict(payload.get("dimension_scores") or {})
                        if isinstance(payload.get("dimension_scores"), Mapping)
                        else {}
                    ),
                    **deterministic_scores,
                },
            }
        if not _has_quality_evidence(payload):
            recovered_payload = await _recover_quality_payload_from_timeline(
                db,
                conversation=conversation,
                session_id=session_id,
                preferred_tools=("assemble_quality_report",),
                message_id=str(payload.get("source_message_id") or "").strip(),
                datasource_id=datasource_hint,
            )
            if recovered_payload:
                payload = {**recovered_payload, **{k: v for k, v in payload.items() if v not in (None, "")}}
        project_id = int(payload.get("project_id") or getattr(conversation, "project_id", 0))
        datasource_id = _resolve_datasource_id(payload)
        if project_id <= 0 or not datasource_id:
            return {
                "error": "quality_project_scope_required",
                "message": "质量报告必须明确 project_id 和 datasource_id，不能跨项目读取或写入。",
                "retryable": False,
            }, "failed", False
        from app.models import DataSource

        scoped_datasource = await db.scalar(
            sa_select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == project_id,
            )
        )
        if scoped_datasource is None:
            return {
                "error": "quality_datasource_scope_conflict",
                "message": "数据源不存在或不属于当前项目。",
                "retryable": False,
            }, "failed", False
        schema_by_table = await _load_schema_metadata(db, datasource_id)
        profiles = (
            dict(payload.get("profiles") or {})
            if isinstance(payload.get("profiles"), Mapping)
            else {}
        )
        metrics = _extract_quality_metrics(payload)
        raw_dimension_scores = payload.get("dimension_scores")
        if isinstance(raw_dimension_scores, Mapping) and raw_dimension_scores:
            dimension_scores, _ = _normalize_quality_dimension_scores(raw_dimension_scores)
        else:
            dimension_scores = {
                dimension: value
                for dimension, value in metrics.items()
                if dimension in QUALITY_DIMENSIONS and value is not None
            }
        has_profile_evidence = any(
            dimension in profiles
            and isinstance(profiles.get(dimension), Mapping)
            for dimension in QUALITY_DIMENSIONS
        )
        if not dimension_scores and not has_profile_evidence and not payload.get("issues") and payload.get("overall_score") is None:
            return {
                "error": "quality_report_evidence_missing",
                "message": "质量报告组装缺少质量画像或评分依据，无法生成报告。",
                "retryable": True,
            }, "failed", False
        from services.quality_execution.scoring import (
            aggregate_quality_scores,
            metrics_from_dimension_scores,
        )

        profile_scores = {
            str(dimension): profile.get("score")
            for dimension, profile in profiles.items()
            if isinstance(profile, Mapping) and profile.get("score") is not None
        }
        score_inputs = profile_scores or {
            str(dimension): value
            for dimension, value in dimension_scores.items()
        }
        score_metrics = metrics_from_dimension_scores(score_inputs, profiles)
        score_result = aggregate_quality_scores(score_metrics)
        source_access_failures = payload.get("source_access_failures")
        source_access_failures = (
            [item for item in source_access_failures if isinstance(item, Mapping)]
            if isinstance(source_access_failures, list)
            else []
        )
        coverage_incomplete = (
            payload.get("coverage_complete") is False
            or bool(source_access_failures)
        )
        overall_score = None if coverage_incomplete else score_result.overall_score
        semantic_diagnosis = _extract_semantic_diagnosis(payload)
        issues = _build_metric_issues(
            payload,
            dimension_scores,
            schema_by_table=schema_by_table,
        )
        if semantic_diagnosis:
            issue_context = await _load_quality_issue_context(db, datasource_id)
            issues = _merge_semantic_issues_with_profile_facts(
                issues,
                _extract_semantic_issues(
                    semantic_diagnosis,
                    issue_context=issue_context,
                ),
            )
        issues = _normalize_quality_issues(issues)
        if datasource_id and issues:
            from services.quality_execution.finding_service import normalize_quality_finding

            enriched_issues = []
            for issue in issues:
                issue_with_run = {
                    **issue,
                    "quality_run_id": payload.get("quality_run_id"),
                }
                normalized_finding = normalize_quality_finding(
                    issue_with_run,
                    project_id=project_id,
                    datasource_id=int(datasource_id),
                    source_revision=str(
                        payload.get("source_revision")
                        or payload.get("execution_id")
                        or "quality_profile"
                    ),
                )
                enriched_issues.append(
                    {
                        **issue_with_run,
                        "finding_id": normalized_finding["finding_id"],
                        "responsibility": normalized_finding["responsibility"],
                        "blocking": normalized_finding["blocking"],
                        "status": normalized_finding["status"],
                        "source_ref": normalized_finding["source_ref"],
                        "affected_row_count": normalized_finding["affected_row_count"],
                        "resolution_options": normalized_finding["resolution_options"],
                    }
                )
            issues = enriched_issues
        recommendations = _build_metric_recommendations(issues)
        if semantic_diagnosis and issues:
            _append_semantic_recommendations(recommendations, semantic_diagnosis)
        user_summary = _build_user_quality_summary(issues)
        user_impact = _build_user_quality_impact(issues)
        source_blocking_issue_count = sum(
            1
            for issue in issues
            if isinstance(issue, Mapping) and bool(issue.get("blocking"))
        )
        chain_summary: Mapping[str, Any] = {}
        score_result = aggregate_quality_scores(
            score_metrics,
            blocking_issue_count=source_blocking_issue_count,
        )
        evidence_gap_recommendations = _build_evidence_gap_recommendations(
            unassessed_dimensions=score_result.unassessed_dimensions,
            profiles=profiles,
        )
        for recommendation in evidence_gap_recommendations:
            _append_unique_text(recommendations, recommendation)
        user_summary = _with_evidence_gap_summary(
            user_summary,
            unassessed_dimensions=score_result.unassessed_dimensions,
        )
        summary = {
            "metric_source": "harness_quality_profiles",
            "issue_count": len(issues),
            "source_issue_count": len(issues),
            "user_summary": user_summary,
            "user_impact": user_impact,
            "quality_status": score_result.quality_status,
            "governance_status": score_result.governance_status,
            "computed_overall_score": score_result.overall_score,
            "evaluated_score": score_result.evaluated_score,
            "dimension_evidence": score_result.dimension_evidence,
            "dimension_confidence": score_result.dimension_confidence,
            "unassessed_dimensions": score_result.unassessed_dimensions,
            "proxy_dimensions": score_result.proxy_dimensions,
            "unknown_dimensions": score_result.unknown_dimensions,
            "sampled_dimensions": score_result.sampled_dimensions,
            "authoritative_dimension_count": score_result.authoritative_dimension_count,
            "sampled_dimension_count": score_result.sampled_dimension_count,
            "evidence_coverage": score_result.evidence_coverage,
            "score_basis": "仅权威确定性或业务规则依据参与综合分；样本画像按 sampled 等级单独计分并标注；代理维度仅作参考。",
            "blocking_issue_count": score_result.blocking_issue_count,
            "evaluated_metric_count": score_result.evaluated_metric_count,
            "coverage_complete": not coverage_incomplete,
            "source_access_failure_count": len(source_access_failures),
            "source_access_failures": source_access_failures[:50],
            "evidence_gap_recommendations": evidence_gap_recommendations,
            **_quality_report_scope_summary(payload),
        }
        ai_investigation_plan = payload.get("ai_investigation_plan")
        if isinstance(ai_investigation_plan, Mapping):
            # Candidate planning is advisory provenance, never a score input.
            summary["ai_investigation_plan"] = {
                key: value
                for key, value in ai_investigation_plan.items()
                if key in {
                    "status",
                    "source",
                    "candidate_count",
                    "validated_count",
                    "prompt_asset",
                    "observability",
                    "error",
                    "model_input_scope",
                    "checked_count",
                    "issue_count",
                    "validation_summary",
                    "model_call",
                }
            }
        if coverage_incomplete:
            summary.update({
                "quality_status": "partial",
                "governance_status": "needs_review",
                "computed_overall_score": None,
                "score_basis": "源数据访问范围不完整，本次不生成综合评分。",
            })
        if semantic_diagnosis:
            summary["semantic_diagnosis"] = semantic_diagnosis
        governance_chain: Dict[str, Any] = {}
        if project_id and datasource_id:
            from services.quality_governance_chain import build_quality_governance_chain

            governance_chain = await build_quality_governance_chain(
                db,
                project_id=project_id,
                datasource_id=int(datasource_id),
                assessment_issue_count=len(issues),
            )
            chain_summary = governance_chain.get("summary") if isinstance(governance_chain.get("summary"), Mapping) else {}
            summary["governance_issue_count"] = int(chain_summary.get("issue_count") or 0)
            summary["governance_blocking_issue_count"] = int(chain_summary.get("blocking_issue_count") or 0)
            summary["governance_unattributed_issue_count"] = int(chain_summary.get("unattributed_issue_count") or 0)
            downstream_blocking_count = int(
                chain_summary.get("blocking_issue_count") or 0
            )
            downstream_issue_count = int(chain_summary.get("issue_count") or 0)
            summary.update(
                {
                    "source_blocking_issue_count": source_blocking_issue_count,
                    "governance_status": (
                        "blocked"
                        if downstream_blocking_count
                        else "needs_review"
                        if downstream_issue_count
                        else "ready"
                    ),
                }
            )
        failures = (
            dict(payload.get("failures") or {})
            if isinstance(payload.get("failures"), Mapping)
            else {}
        )
        scan_scope = str(
            payload.get("scan_scope") or summary.get("scan_scope") or ""
        ).strip() or None
        investigation_profile = (
            profiles.get("investigations")
            if isinstance(profiles.get("investigations"), Mapping)
            else {}
        )
        investigation_items = (
            investigation_profile.get("items")
            if isinstance(investigation_profile, Mapping)
            and isinstance(investigation_profile.get("items"), list)
            else []
        )
        investigation_count = _coerce_positive_int(
            payload.get("investigation_count")
            if payload.get("investigation_count") is not None
            else (
                investigation_profile.get("requested_count")
                if isinstance(investigation_profile, Mapping)
                else len(investigation_items)
            )
        )
        if not investigation_count:
            investigation_count = len(investigation_items)
        generated_relationship_investigation_count = _coerce_positive_int(
            payload.get("generated_relationship_investigation_count")
        )
        checked_investigation_count = _coerce_positive_int(
            payload.get("checked_investigation_count")
            if payload.get("checked_investigation_count") is not None
            else (
                investigation_profile.get("checked_count")
                if isinstance(investigation_profile, Mapping)
                else 0
            )
        )
        not_checked_investigation_count = _coerce_positive_int(
            payload.get("not_checked_investigation_count")
            if payload.get("not_checked_investigation_count") is not None
            else (
                investigation_profile.get("not_checked_count")
                if isinstance(investigation_profile, Mapping)
                else 0
            )
        )
        invalid_investigation_count = _coerce_positive_int(
            payload.get("invalid_investigation_count")
            if payload.get("invalid_investigation_count") is not None
            else (
                investigation_profile.get("invalid_count")
                if isinstance(investigation_profile, Mapping)
                else 0
            )
        )
        report_payload = {
            "project_id": project_id,
            "datasource_id": datasource_id,
            "quality_run_id": payload.get("quality_run_id"),
            "source_revision": payload.get("source_revision"),
            "schema_revision": payload.get("schema_revision"),
            "overall_score": overall_score,
            "quality_level": _quality_level_from_score(overall_score),
            "dimension_scores": dimension_scores,
            "summary": summary,
            "issues": issues,
            "profiles": profiles,
            "failures": failures,
            "scan_scope": scan_scope,
            "investigation_count": investigation_count,
            "generated_relationship_investigation_count": generated_relationship_investigation_count,
            "checked_investigation_count": checked_investigation_count,
            "not_checked_investigation_count": not_checked_investigation_count,
            "invalid_investigation_count": invalid_investigation_count,
            "recommendations": recommendations,
            "governance_chain": governance_chain,
            "trigger_source": payload.get("trigger_source") or (
                "quality_run" if payload.get("quality_run_id") else "harness_agent"
            ),
            "ai_investigation_plan": ai_investigation_plan
            if isinstance(ai_investigation_plan, Mapping)
            else {},
        }
        return report_payload, "completed", True
    except Exception as exc:
        logger.error("assemble_quality_report failed: %s", exc, exc_info=True)
        return {"error": str(exc), "retryable": True}, "failed", False

DIMENSION_ALIASES = {
    "completeness": "completeness",
    "complete": "completeness",
    "完整性": "completeness",
    "accuracy": "accuracy",
    "准确性": "accuracy",
    "consistency": "consistency",
    "一致性": "consistency",
    "uniqueness": "uniqueness",
    "唯一性": "uniqueness",
    "validity": "validity",
    "有效性": "validity",
    "identifiability": "identifiability",
    "可识别性": "identifiability",
    # 当前 service 面向建模就绪度，adapter 对外归一为六维质量模型。
    "relationship": "uniqueness",
    "semantic_clarity": "consistency",
}


async def adapter_persist_quality_report(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    try:
        persist_payload = _extract_persist_payload(payload)
        if not _is_complete_quality_report_payload(persist_payload):
            recovered_payload = await _recover_quality_payload_from_timeline(
                db,
                conversation=conversation,
                session_id=session_id,
                preferred_tools=("persist_quality_report", "assemble_quality_report"),
                message_id=str(persist_payload.get("source_message_id") or "").strip(),
                datasource_id=_resolve_datasource_id(persist_payload),
            )
            if recovered_payload:
                persist_payload = _extract_persist_payload(
                    {**recovered_payload, **{k: v for k, v in persist_payload.items() if v not in (None, "")}}
                )
        if not _is_complete_quality_report_payload(persist_payload):
            assembled_payload, assemble_status, assemble_success = await adapter_assemble_quality_report(
                db,
                payload=persist_payload,
                conversation=conversation,
                session_id=session_id,
            )
            if assemble_success and _is_complete_quality_report_payload(assembled_payload):
                persist_payload = assembled_payload
            else:
                return {
                    "persist_error": {
                        "code": "quality_report_payload_incomplete",
                        "message": "质量报告提交缺少完整评分、维度分数或数据源信息，已拒绝写入。",
                    },
                    "assemble_status": assemble_status,
                    "assemble_payload": assembled_payload,
                    "retryable": True,
                }, "failed", False
        readiness_error = await _quality_source_readiness_error(
            db,
            project_id=int(
                persist_payload.get("project_id")
                or getattr(conversation, "project_id", 0)
                or 0
            ),
            datasource_id=_resolve_datasource_id(persist_payload),
        )
        if readiness_error is not None:
            return readiness_error, "quality_evidence_not_ready", False
        persisted = await _persist_quality_report(
            db,
            payload=persist_payload,
            conversation=conversation,
            session_id=session_id,
        )
        if persisted.get("persist_error"):
            return persisted, "failed", False
        return persisted, "completed", True
    except Exception as exc:
        logger.error("persist_quality_report failed: %s", exc, exc_info=True)
        return {
            "persist_error": {
                "code": "quality_report_persist_failed",
                "message": str(exc),
            },
            "retryable": True,
        }, "failed", False


async def adapter_read_quality_report(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Read persisted quality evidence without recomputing source profiles."""
    del session_id
    from app.models import QualityReport

    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return {
            "success": False,
            "error": "缺少 project_id，无法回读质量报告。",
        }, "missing_params", False

    query = sa_select(QualityReport).where(QualityReport.project_id == int(project_id))
    report_id = str(payload.get("report_id") or "").strip()
    quality_run_id = str(payload.get("quality_run_id") or "").strip()
    datasource_id = _resolve_datasource_id(payload)
    if datasource_id:
        from app.models import DataSource

        scoped_datasource = await db.scalar(
            sa_select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
        if scoped_datasource is None:
            return {
                "success": False,
                "error": "数据源不存在或不属于当前项目。",
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
            }, "not_found", False
    if report_id:
        query = query.where(QualityReport.report_id == report_id)
    if quality_run_id:
        query = query.where(
            QualityReport.report_data["quality_run_id"].as_string()
            == quality_run_id
        )
    if datasource_id:
        query = query.where(QualityReport.datasource_id == int(datasource_id))
    query = query.order_by(QualityReport.created_at.desc(), QualityReport.id.desc()).limit(1)
    report = (await db.execute(query)).scalar_one_or_none()
    if report is None:
        return {
            "success": False,
            "report": None,
            "project_id": int(project_id),
            "datasource_id": int(datasource_id) if datasource_id else None,
            "report_id": report_id or None,
            "quality_run_id": quality_run_id or None,
            "error": "当前范围没有已保存的数据质量报告。",
        }, "not_found", False

    summary = dict(report.summary or {})
    report_data = dict(report.report_data or {})
    profiles = report_data.get("profiles") if isinstance(report_data.get("profiles"), Mapping) else {}
    profile_scopes = {
        str(profile.get("scan_scope") or "").strip()
        for profile in profiles.values()
        if isinstance(profile, Mapping) and str(profile.get("scan_scope") or "").strip()
    }
    scan_scope = str(
        summary.get("scan_scope")
        or report_data.get("scan_scope")
        or ("sample" if "sample" in profile_scopes else "full" if "full" in profile_scopes else "unknown")
    )
    return {
        "success": True,
        "project_id": int(report.project_id),
        "datasource_id": int(report.datasource_id) if report.datasource_id is not None else None,
        "report_id": report.report_id,
        "quality_run_id": report_data.get("quality_run_id"),
        "overall_score": float(report.overall_score) if report.overall_score is not None else None,
        "quality_level": report.quality_level or "unknown",
        "dimension_scores": dict(report.dimension_scores or {}),
        "summary": summary,
        "issues": list(report.issues or []),
        "recommendations": list(report_data.get("recommendations") or []),
        "profiles": dict(profiles),
        "governance_chain": report_data.get("governance_chain") or summary.get("governance_chain"),
        # read_quality_report 是只读回读工具，回读的是此前已持久化的报告，而非本会话新生成的交付物。
        # 不再返回顶层 artifacts：否则前端会把它渲染成"质量评估报告"交付气泡，误把"读取历史报告"
        # 当成"本会话生成报告"。报告的完整内容与 artifact 元数据仍随 report_data 一并返回供模型使用。
        "report_data": report_data,
        "scan_scope": scan_scope,
        "total_tables": int(summary.get("total_tables") or 0),
        "total_rows": int(summary.get("total_rows") or 0),
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "completed_at": report.completed_at.isoformat() if report.completed_at else None,
        "display": {
            "title": "已保存的数据质量报告",
            "summary": (
                f"已回读综合评分 {float(report.overall_score):.1f} 的质量报告。"
                if report.overall_score is not None
                else "已回读质量报告，但当前权威依据不足以生成综合评分。"
            ),
            "metrics": {
                "issue_count": len(report.issues or []),
                "scan_scope": scan_scope,
                "total_tables": int(summary.get("total_tables") or 0),
                "total_rows": int(summary.get("total_rows") or 0),
            },
            "action_links": [],
        },
    }, "completed", True


def _extract_persist_payload(payload: Mapping[str, Any]) -> Dict[str, Any]:
    payload = _normalize_nested_payload(payload)
    quality_payload = payload.get("quality_payload")
    if not isinstance(quality_payload, Mapping):
        for candidate in _iter_tool_result_candidates(payload):
            if _looks_like_quality_report_payload(candidate):
                quality_payload = candidate
                break
    if not isinstance(quality_payload, Mapping):
        return payload

    merged = dict(quality_payload)
    for key in (
        "project_id",
        "datasource_id",
        "datasource_ids",
        "trigger_source",
        "conversation_id",
        "source_message_id",
        "execution_id",
        "user_id",
        "workspace_root",
        "_quality_run_fence",
    ):
        if key in payload and not merged.get(key):
            merged[key] = payload[key]
    return merged


def _normalize_nested_payload(payload: Mapping[str, Any] | str | None) -> Dict[str, Any]:
    """Merge DeepAgents/LangChain nested payload strings into adapter arguments."""
    if isinstance(payload, str):
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            parsed = {}
        normalized = dict(parsed) if isinstance(parsed, Mapping) else {}
    else:
        normalized = dict(payload or {})
    nested = normalized.get("payload")
    if isinstance(nested, str):
        try:
            nested = json.loads(nested)
        except json.JSONDecodeError:
            nested = None
    if isinstance(nested, Mapping):
        merged = dict(nested)
        for key, value in normalized.items():
            if key == "payload":
                continue
            if value is not None and value != "":
                merged[key] = value
        normalized = merged

    evidence = normalized.get("evidence")
    if isinstance(evidence, Mapping):
        for metric_key, metric_payload in evidence.items():
            if isinstance(metric_payload, Mapping):
                normalized.setdefault(str(metric_key), dict(metric_payload))
        normalized.setdefault("prior_results", {})
        if isinstance(normalized["prior_results"], Mapping):
            prior_results = dict(normalized["prior_results"])
            for metric_key, metric_payload in evidence.items():
                if isinstance(metric_payload, Mapping):
                    prior_results.setdefault(
                        f"profile_quality_{metric_key}",
                        {"data": {"metric_key": str(metric_key), **dict(metric_payload)}},
                    )
            normalized["prior_results"] = prior_results

    return normalized


async def _quality_source_readiness_error(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: Any,
) -> Dict[str, Any] | None:
    from app.models import DataSource

    if int(project_id or 0) <= 0 or int(datasource_id or 0) <= 0:
        return {
            "success": False,
            "completed": False,
            "error_code": "quality_project_scope_required",
            "error": "质量报告必须明确项目和数据源归属。",
            "retry_suggestion": "请从当前项目工作台重新发起质量评估。",
        }
    datasource_query = sa_select(DataSource).where(
        DataSource.id == int(datasource_id or 0)
    )
    if project_id:
        datasource_query = datasource_query.where(DataSource.project_id == project_id)
    datasource = (await db.execute(datasource_query)).scalar_one_or_none()
    if datasource is None:
        return {
            "success": False,
            "completed": False,
            "error_code": "quality_datasource_not_found",
            "error": "数据源不存在或不属于当前项目，无法保存质量报告。",
            "datasource_id": datasource_id,
            "retry_suggestion": "请先确认数据源仍存在并完成结构识别。",
        }
    if str(datasource.type or "").lower() not in FILE_DATASOURCE_TYPES:
        return None

    from services.file_import_admission import file_import_formal_data_block_reason

    admission_reason = file_import_formal_data_block_reason(
        datasource.config if isinstance(datasource.config, Mapping) else {},
    )
    if admission_reason:
        # 2026-10-14（S6）：准入不再需要用户确认 —— 这里只是"正式行还没物化好"的进度说明，
        # 不再引导调用 `resolve_file_import_admission`（该 op 随 S6 退役）。
        return {
            "success": False,
            "completed": False,
            "error_code": "quality_file_import_rows_pending",
            "error": f"{admission_reason}，暂时不能生成正式数据质量报告。",
            "datasource_id": int(datasource.id),
            "retry_suggestion": "正式数据行物化完成后重试；问题行由平台自动排除并在导入结果里列出。",
        }

    reconciliation = await _reconcile_file_rows_for_quality(db, datasource)
    if reconciliation.get("complete"):
        return None

    pending_error = _pending_file_row_materialization_error(datasource)
    if pending_error is not None:
        return pending_error
    return _file_row_reconciliation_error(datasource, reconciliation)


async def _recover_quality_payload_from_timeline(
    db: AsyncSession,
    *,
    conversation: Any = None,
    session_id: str = "",
    preferred_tools: Tuple[str, ...] = (),
    message_id: str = "",
    require_message_id: bool = False,
    datasource_id: Any = None,
) -> Dict[str, Any]:
    conversation_id = str(
        getattr(conversation, "conversation_id", "")
        or getattr(conversation, "id", "")
        or session_id
        or ""
    ).strip()
    if not conversation_id:
        return {}
    try:
        from app.models.ai_runtime import ConversationTimelineEvent

        timeline_query = sa_select(ConversationTimelineEvent).where(
            ConversationTimelineEvent.conversation_id == conversation_id
        )
        # A quality turn can run several tools in parallel and produce a long
        # execution chain. Once the caller supplies the source message, scope
        # the database read first; applying a global recent-event limit before
        # that scope can discard the quality tool's own start/finish pair.
        if str(message_id or "").strip():
            timeline_query = timeline_query.where(
                ConversationTimelineEvent.message_id == str(message_id).strip()
            )
        timeline_query = timeline_query.order_by(ConversationTimelineEvent.sequence.desc())
        # Datasource filtering happens against the structured tool payloads
        # below. Do not truncate the conversation before that filter, or a
        # long/multi-source turn can hide the requested datasource evidence.
        if not str(message_id or "").strip() and datasource_id in (None, ""):
            timeline_query = timeline_query.limit(80)
        result = await db.execute(timeline_query)
    except Exception as exc:
        logger.debug("recover quality payload from timeline failed: %s", exc)
        return {}

    events = result.scalars().all()
    anchor_message_id = str(message_id or "").strip()
    if require_message_id and not anchor_message_id:
        return {}
    tool_call_datasource_ids: Dict[str, str] = {}
    for event in events:
        event_data = dict(getattr(event, "event_data", {}) or {})
        call_id = str(
            event_data.get("tool_call_id")
            or event_data.get("call_id")
            or ""
        ).strip()
        args = event_data.get("args")
        arg_datasource_id = str(
            event_data.get("datasource_id")
            or (args.get("datasource_id") if isinstance(args, Mapping) else "")
            or ""
        ).strip()
        if call_id and arg_datasource_id:
            tool_call_datasource_ids[call_id] = arg_datasource_id
    profile_results: Dict[str, Any] = {}
    preferred = set(preferred_tools)
    preferred_candidates: List[Dict[str, Any]] = []
    fallback_candidate: Dict[str, Any] = {}
    requested_datasource_id = str(datasource_id or "").strip()
    candidate_datasource_ids: Set[str] = set()
    for event in events:
        if anchor_message_id and str(getattr(event, "message_id", "") or "").strip() != anchor_message_id:
            continue
        data = dict(getattr(event, "event_data", {}) or {})
        tool_key = str(data.get("tool_key") or data.get("tool_name") or "")
        args = data.get("args")
        output_data = data.get("data")
        call_id = str(
            data.get("tool_call_id")
            or data.get("call_id")
            or ""
        ).strip()
        event_datasource_id = str(
            data.get("datasource_id")
            or (args.get("datasource_id") if isinstance(args, Mapping) else "")
            or tool_call_datasource_ids.get(call_id, "")
            or ""
        ).strip()
        for candidate in (args, output_data):
            if isinstance(candidate, Mapping):
                normalized = _normalize_nested_payload(candidate)
                if not normalized.get("datasource_id") and event_datasource_id:
                    normalized["datasource_id"] = event_datasource_id
                normalized_datasource_id = str(normalized.get("datasource_id") or "").strip()
                if normalized_datasource_id:
                    candidate_datasource_ids.add(normalized_datasource_id)
                if (
                    requested_datasource_id
                    and normalized.get("datasource_id") is not None
                    and str(normalized.get("datasource_id")).strip() != requested_datasource_id
                ):
                    continue
                if _looks_like_quality_report_payload(normalized) or _has_quality_evidence(normalized):
                    if tool_key in preferred:
                        preferred_candidates.append(normalized)
                        continue
                    fallback_candidate = fallback_candidate or normalized
                metric_key = normalized.get("metric_key")
                if metric_key:
                    profile_results[f"profile_quality_{metric_key}"] = {"data": normalized}
        if tool_key.startswith("profile_quality_") and isinstance(output_data, Mapping):
            profile_results[tool_key] = {"data": _normalize_nested_payload(output_data)}

    if not requested_datasource_id and len(candidate_datasource_ids) > 1:
        # A single conversation may run quality checks for several data
        # sources in the same message.  Returning an arbitrary candidate would
        # silently mix reports, so leave recovery to the caller's explicit
        # datasource-scoped evidence instead.
        return {}
    if preferred_candidates:
        if preferred == {"profile_data_quality"}:
            return _merge_profile_data_quality_payloads(reversed(preferred_candidates))
        return preferred_candidates[0]
    if fallback_candidate:
        return fallback_candidate
    if profile_results:
        return {"prior_results": profile_results}
    return {}


def _profile_dimension_evidence_strength(profile: Mapping[str, Any]) -> Tuple[int, int, int, int]:
    requested_count = int(profile.get("requested_count") or 0)
    checked_count = int(profile.get("checked_count") or 0)
    issue_count = len(
        [
            item
            for item in profile.get("investigation_issues") or []
            if isinstance(item, Mapping)
        ]
    )
    item_count = len(
        [
            item
            for item in profile.get("items") or []
            if isinstance(item, Mapping)
        ]
    )
    return (
        requested_count,
        checked_count,
        issue_count,
        item_count,
    )


def _investigation_item_signature(item: Mapping[str, Any]) -> str:
    """Return a stable signature for one investigation request/result."""

    fields = (
        "kind",
        "table_name",
        "field_name",
        "key_fields",
        "determinant_fields",
        "dependent_fields",
        "business_object",
        "from_table",
        "from_fields",
        "to_table",
        "to_fields",
        "start_field",
        "end_field",
        "pattern",
    )
    return json.dumps(
        {key: item.get(key) for key in fields},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )


def _merge_investigation_profiles(
    profiles: Iterable[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Merge investigation batches without discarding earlier evidence."""

    merged: Dict[str, Any] = {}
    items_by_signature: Dict[str, Dict[str, Any]] = {}
    issues_by_signature: Dict[str, Dict[str, Any]] = {}
    for raw_profile in profiles:
        if not isinstance(raw_profile, Mapping):
            continue
        for key, value in raw_profile.items():
            if value not in (None, ""):
                merged[key] = value
        for raw_item in raw_profile.get("items") or []:
            if isinstance(raw_item, Mapping):
                items_by_signature[_investigation_item_signature(raw_item)] = dict(raw_item)
        for raw_issue in (
            raw_profile.get("investigation_issues")
            or raw_profile.get("issues")
            or []
        ):
            if not isinstance(raw_issue, Mapping):
                continue
            signature = _investigation_item_signature(raw_issue)
            issues_by_signature[signature] = dict(raw_issue)

    if items_by_signature:
        merged["items"] = list(items_by_signature.values())
    if issues_by_signature:
        merged["investigation_issues"] = list(issues_by_signature.values())

    items = list(items_by_signature.values())
    if items:
        invalid_statuses = {"invalid", "failed", "error"}
        not_checked_statuses = {"not_checked", "unsupported", "unavailable"}
        merged["requested_count"] = len(items)
        merged["checked_count"] = sum(
            str(item.get("status") or "").strip().casefold()
            not in invalid_statuses | not_checked_statuses
            for item in items
        )
        merged["invalid_count"] = sum(
            str(item.get("status") or "").strip().casefold() in invalid_statuses
            for item in items
        )
        merged["not_checked_count"] = sum(
            str(item.get("status") or "").strip().casefold() in not_checked_statuses
            for item in items
        )
    return merged


def _verified_business_keys_from_investigations(
    profiles: Mapping[str, Any] | None,
) -> Dict[str, Dict[str, Any]]:
    verified: Dict[str, Dict[str, Any]] = {}
    investigation_profile = (profiles or {}).get("investigations")
    if not isinstance(investigation_profile, Mapping):
        return verified
    identity_profile = (profiles or {}).get("identifiability")
    table_row_counts = {
        str(item.get("table") or item.get("table_name") or "").strip(): int(item.get("row_count") or 0)
        for item in (identity_profile.get("table_profiles") or [])
        if isinstance(item, Mapping)
    } if isinstance(identity_profile, Mapping) else {}
    for raw_item in investigation_profile.get("items") or []:
        if not isinstance(raw_item, Mapping):
            continue
        if str(raw_item.get("status") or "").strip().casefold() != "passed":
            continue
        if str(raw_item.get("kind") or "").strip() not in {
            "key_candidate",
            "grain_uniqueness",
        }:
            continue
        table_name = str(raw_item.get("table_name") or raw_item.get("table") or "").strip()
        fields = [
            str(value).strip()
            for value in (
                raw_item.get("key_fields")
                or raw_item.get("identity_fields")
                or []
            )
            if str(value).strip()
        ]
        if not table_name or not fields:
            continue
        metrics = raw_item.get("metrics")
        if not isinstance(metrics, Mapping):
            continue
        row_count = int(metrics.get("row_count") or table_row_counts.get(table_name) or 0)
        if row_count <= 0 or "duplicate_row_count" not in metrics or "empty_key_row_count" not in metrics:
            continue
        if (
            int(metrics.get("duplicate_row_count") or 0) > 0
            or int(metrics.get("duplicate_group_count") or 0) > 0
            or int(metrics.get("empty_key_row_count") or 0) > 0
        ):
            continue
        verified[table_name] = {
            "fields": fields,
            "metrics": {**dict(metrics), "row_count": row_count},
        }
    return verified


def _reconcile_identifiability_profile(profiles: Mapping[str, Any] | None) -> None:
    """Apply passed key investigations to the deterministic identity profile."""

    if not isinstance(profiles, dict):
        return
    identifiability = profiles.get("identifiability")
    if not isinstance(identifiability, Mapping):
        return
    verified = _verified_business_keys_from_investigations(profiles)
    if not verified:
        return

    profile = dict(identifiability)
    unverified_profiles = [
        dict(item)
        for item in profile.get("table_profiles") or []
        if isinstance(item, Mapping)
    ]
    table_count = int(profile.get("table_count") or 0)
    if table_count <= 0:
        return
    healthy_count = int(profile.get("healthy_table_count") or 0)
    evaluated_count = int(profile.get("evaluated_table_count") or 0)
    if evaluated_count <= 0:
        inferred_count = sum(
            _identity_profile_is_evaluable(item) for item in unverified_profiles
        )
        if healthy_count > 0:
            inferred_count += healthy_count
        elif not unverified_profiles and profile.get("score") is not None:
            inferred_count = table_count
        evaluated_count = inferred_count
    score_total = float(
        profile.get("identity_score_total")
        if profile.get("identity_score_total") is not None
        else float(profile.get("partial_score") or profile.get("score") or 0.0)
        * evaluated_count
    )
    resolved_count = 0
    remaining_profiles: list[Dict[str, Any]] = []
    for table_profile in unverified_profiles:
        table_name = str(table_profile.get("table") or table_profile.get("table_name") or "").strip()
        resolved = verified.get(table_name)
        if not resolved:
            remaining_profiles.append(table_profile)
            continue
        resolved_count += 1
        if _identity_profile_is_evaluable(table_profile):
            score_total -= float(table_profile.get("score") or 0.0)
            evaluated_count = max(0, evaluated_count - 1)
        metrics = resolved.get("metrics") or {}
        row_count = int(table_profile.get("row_count") or metrics.get("row_count") or 0)
        if row_count <= 0:
            remaining_profiles.append(table_profile)
            continue
        empty_count = int(metrics.get("empty_key_row_count") or 0)
        duplicate_count = int(metrics.get("duplicate_row_count") or 0)
        non_null_rate = max(0.0, min(1.0, 1 - empty_count / row_count))
        unique_rate = max(0.0, min(1.0, 1 - duplicate_count / row_count))
        identity_score = round(100 * ((non_null_rate + unique_rate) / 2), 1)
        score_total += identity_score
        evaluated_count += 1
        healthy_count += 1

    if not resolved_count:
        return
    partial_score = round(score_total / evaluated_count, 1) if evaluated_count else None
    profile["score"] = (
        partial_score if evaluated_count == table_count and table_count else None
    )
    profile["partial_score"] = partial_score
    profile["identity_score_total"] = score_total
    profile["evaluated_table_count"] = evaluated_count
    profile["unassessed_table_count"] = max(0, table_count - evaluated_count)
    profile["verified_table_count"] = healthy_count
    profile["tables_with_candidate_key"] = int(profile.get("tables_with_candidate_key") or 0) + resolved_count
    profile["tables_without_stable_key"] = max(0, table_count - healthy_count)
    profile["healthy_table_count"] = healthy_count
    profile["table_profiles"] = remaining_profiles
    profile["table_profile_scope"] = "unverified_only"
    existing_candidates = [
        dict(item)
        for item in profile.get("stable_key_candidates") or []
        if isinstance(item, Mapping)
    ]
    existing_candidate_tables = {
        str(item.get("table") or item.get("table_name") or "").strip()
        for item in existing_candidates
    }
    for table_name, resolved in verified.items():
        if table_name in existing_candidate_tables:
            continue
        metrics = resolved.get("metrics") or {}
        row_count = int(metrics.get("row_count") or 0)
        existing_candidates.append(
            {
                "table": table_name,
                "identity_fields": list(resolved.get("fields") or []),
                "strategy": "verified_business_key",
                "scan_scope": "full",
                "sample_size": row_count,
                "non_null_rate": 1.0,
                "unique_rate": 1.0,
                "row_count": row_count,
            }
        )
    profile["stable_key_candidates"] = existing_candidates
    profile["identity_issues"] = [
        issue
        for issue in profile.get("identity_issues") or []
        if str(issue.get("table") or issue.get("table_name") or "").strip()
        not in verified
    ]
    profile["basis"] = (
        "先检查 Schema 和候选字段，再合并已通过的业务键唯一性调查；未声明主键但已验证的业务键不再视为缺少身份。"
    )
    if profile["score"] is None:
        profile["status"] = "not_checked"
        profile["evidence_gap"] = (
            f"{profile['unassessed_table_count']}/{table_count} 张表尚未取得可计分身份依据；"
            "请确认主键或业务键后重新评估。"
        )
    else:
        profile.pop("status", None)
        profile.pop("evidence_gap", None)
    profiles["identifiability"] = profile


def _merge_profile_data_quality_payloads(
    payloads: Iterable[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Merge same-message profiles, preferring richer per-dimension evidence."""

    merged: Dict[str, Any] = {}
    selected_profiles: Dict[str, Dict[str, Any]] = {}
    selected_strengths: Dict[str, Tuple[int, int, int, int]] = {}
    investigation_profiles: list[Mapping[str, Any]] = []
    for raw_payload in payloads:
        if not isinstance(raw_payload, Mapping):
            continue
        candidate = dict(raw_payload)
        merged.update(candidate)
        profiles = candidate.get("profiles")
        if not isinstance(profiles, Mapping):
            continue
        investigation_profile = profiles.get("investigations")
        if isinstance(investigation_profile, Mapping):
            investigation_profiles.append(investigation_profile)
        for raw_dimension, raw_profile in profiles.items():
            if not isinstance(raw_profile, Mapping):
                continue
            dimension = str(raw_dimension)
            profile = dict(raw_profile)
            strength = _profile_dimension_evidence_strength(profile)
            current_strength = selected_strengths.get(dimension)
            if current_strength is None or strength >= current_strength:
                selected_profiles[dimension] = profile
                selected_strengths[dimension] = strength

    if selected_profiles:
        if investigation_profiles:
            selected_profiles["investigations"] = _merge_investigation_profiles(
                investigation_profiles
            )
        _reconcile_identifiability_profile(selected_profiles)
        merged["profiles"] = selected_profiles
        merged["dimension_scores"] = {
            dimension: _coerce_score(profile.get("score"))
            for dimension, profile in selected_profiles.items()
            if profile.get("score") is not None
        }
        merged["dimension_count"] = sum(
            dimension in QUALITY_DIMENSIONS for dimension in selected_profiles
        )
        investigation_profile = selected_profiles.get("investigations")
        if isinstance(investigation_profile, Mapping):
            merged["investigation_count"] = _coerce_positive_int(
                investigation_profile.get("requested_count")
            )
            merged["checked_investigation_count"] = _coerce_positive_int(
                investigation_profile.get("checked_count")
            )
            merged["not_checked_investigation_count"] = _coerce_positive_int(
                investigation_profile.get("not_checked_count")
            )
            merged["invalid_investigation_count"] = _coerce_positive_int(
                investigation_profile.get("invalid_count")
            )
    return merged


def _has_quality_evidence(payload: Mapping[str, Any]) -> bool:
    if not isinstance(payload, Mapping):
        return False
    if isinstance(payload.get("dimension_scores"), Mapping) and payload.get("dimension_scores"):
        return True
    if payload.get("overall_score") is not None:
        return True
    if isinstance(payload.get("evidence"), Mapping) and payload.get("evidence"):
        return True
    return any(
        key in payload
        for key in (
            "completeness_score",
            "uniqueness_score",
            "validity_score",
            "profile_quality_completeness",
            "profile_quality_uniqueness",
            "profile_quality_validity",
            "prior_results",
            "tool_results",
            "results",
            "profile_data_quality",
            "profiles",
        )
    )


def _iter_quality_profile_payloads(payload: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    seen: Set[int] = set()

    def unwrap(candidate: Any) -> Any:
        if hasattr(candidate, "data"):
            candidate = getattr(candidate, "data")
        if isinstance(candidate, Mapping) and isinstance(candidate.get("data"), Mapping):
            return candidate.get("data")
        return candidate

    def visit(candidate: Any) -> Iterable[Mapping[str, Any]]:
        candidate = unwrap(candidate)
        if not isinstance(candidate, Mapping):
            return
        marker = id(candidate)
        if marker in seen:
            return
        seen.add(marker)
        yield candidate
        profiles = candidate.get("profiles")
        if isinstance(profiles, Mapping):
            for value in profiles.values():
                yield from visit(value)
        for key in QUALITY_DIMENSIONS:
            if isinstance(candidate.get(key), Mapping):
                yield from visit(candidate[key])

    yield from visit(payload)
    for key in (
        "profile_data_quality",
        "profile_quality_completeness",
        "profile_quality_uniqueness",
        "profile_quality_validity",
        "completeness_result",
        "uniqueness_result",
        "validity_result",
    ):
        yield from visit(payload.get(key))
    for results_key in ("tool_results", "prior_results", "results"):
        results = payload.get(results_key)
        if isinstance(results, Mapping):
            for value in results.values():
                yield from visit(value)
        elif isinstance(results, list):
            for value in results:
                yield from visit(value)


def _iter_tool_result_candidates(payload: Mapping[str, Any]) -> Iterable[Dict[str, Any]]:
    def unwrap(candidate: Any) -> Any:
        if hasattr(candidate, "data"):
            candidate = getattr(candidate, "data")
        if isinstance(candidate, Mapping) and isinstance(candidate.get("data"), Mapping):
            return candidate.get("data")
        if isinstance(candidate, Mapping) and isinstance(candidate.get("result_payload"), Mapping):
            return candidate.get("result_payload")
        if isinstance(candidate, Mapping) and isinstance(candidate.get("result"), Mapping):
            return candidate.get("result")
        return candidate

    for source_key in ("assemble_quality_report", "tool_results", "prior_results", "results"):
        source = payload.get(source_key)
        if isinstance(source, Mapping):
            direct = unwrap(source)
            if isinstance(direct, Mapping):
                yield dict(direct)
            for value in source.values():
                candidate = unwrap(value)
                if isinstance(candidate, Mapping):
                    yield dict(candidate)
        elif isinstance(source, list):
            for value in source:
                candidate = unwrap(value)
                if isinstance(candidate, Mapping):
                    yield dict(candidate)


def _looks_like_quality_report_payload(payload: Mapping[str, Any]) -> bool:
    return bool(
        payload.get("overall_score") is not None
        or isinstance(payload.get("dimension_scores"), Mapping)
        or payload.get("quality_level")
    )


def _is_complete_quality_report_payload(payload: Mapping[str, Any]) -> bool:
    if not isinstance(payload, Mapping):
        return False
    datasource_id = _resolve_datasource_id(payload)
    dimension_scores = payload.get("dimension_scores")
    has_dimension_scores = isinstance(dimension_scores, Mapping)
    has_score = "overall_score" in payload
    has_nonzero_score = _coerce_score(payload.get("overall_score")) > 0 or any(
        _coerce_score(value) > 0 for value in (dimension_scores or {}).values()
    )
    summary = payload.get("summary")
    has_diagnostic_content = bool(payload.get("issues")) or bool(
        isinstance(summary, Mapping) and summary.get("semantic_diagnosis")
    )
    has_profile_evidence = bool(payload.get("profiles")) or bool(
        isinstance(summary, Mapping)
        and (
            summary.get("evidence_coverage") is not None
            or summary.get("authoritative_dimension_count") is not None
        )
    )
    quality_level = str(payload.get("quality_level") or "").strip().lower()
    summary_payload = payload.get("summary") if isinstance(payload.get("summary"), Mapping) else {}
    has_level = bool(quality_level) and (
        quality_level != "unknown"
        or summary_payload.get("quality_status") in {"partial", "blocked", "needs_review"}
    )
    return bool(
        datasource_id
        and has_dimension_scores
        and has_score
        and has_level
        and (has_nonzero_score or has_diagnostic_content or has_profile_evidence)
    )


def _normalize_quality_dimension_scores(raw_scores: Mapping[str, Any] | None) -> Tuple[Dict[str, float], Dict[str, Any]]:
    raw = dict(raw_scores or {})
    normalized: Dict[str, float] = {}
    buckets: Dict[str, List[float]] = {dimension: [] for dimension in QUALITY_DIMENSIONS}

    for raw_key, raw_value in raw.items():
        target_key = DIMENSION_ALIASES.get(str(raw_key), str(raw_key))
        if target_key not in buckets:
            continue
        if raw_value in (None, ""):
            continue
        buckets[target_key].append(_coerce_score(raw_value))

    for dimension, scores in buckets.items():
        if scores:
            normalized[dimension] = round(sum(scores) / len(scores), 1)
    if not buckets["validity"] and "semantic_clarity" in raw:
        normalized["validity"] = _coerce_score(raw.get("semantic_clarity"))

    return normalized, raw


def _derive_quality_overall_score(dimension_scores: Mapping[str, Any]) -> float:
    scores = [
        _coerce_score(dimension_scores.get(dimension))
        for dimension in QUALITY_DIMENSIONS
        if dimension in dimension_scores and dimension_scores.get(dimension) is not None
    ]
    return round(sum(scores) / len(scores), 1) if scores else 0.0


def _build_quality_recommendations(issues: Iterable[Any], ai_diagnosis: Optional[Mapping[str, Any]]) -> List[str]:
    recommendations: List[str] = []
    for issue in issues or []:
        recommendation = (
            getattr(issue, "recommendation", None)
            if not isinstance(issue, Mapping)
            else issue.get("recommendation")
        )
        _append_unique_text(recommendations, recommendation)

    if isinstance(ai_diagnosis, Mapping):
        for item in ai_diagnosis.get("priority_fixes") or []:
            _append_unique_text(recommendations, item)
        raw_recommendations = ai_diagnosis.get("recommendations")
        if isinstance(raw_recommendations, list):
            for item in raw_recommendations:
                _append_unique_text(recommendations, item)
        else:
            _append_unique_text(recommendations, raw_recommendations)

    if not recommendations:
        recommendations.append("Review the quality report and confirm source metadata before modeling.")
    return recommendations


async def _persist_quality_report(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Dict[str, Any]:
    from app.models import DataSource, QualityReport

    fence = payload.get("_quality_run_fence")
    if isinstance(fence, Mapping):
        from services.quality_execution.run_service import QualityRunService

        run_id = str(fence.get("run_id") or "").strip()
        worker_id = str(fence.get("worker_id") or "").strip()
        attempt = int(fence.get("attempt") or 0)
        if not run_id or not worker_id or not await QualityRunService(db).heartbeat(
            run_id,
            worker_id=worker_id,
            attempt=attempt,
        ):
            raise RuntimeError("quality_run_worker_fenced")

    project_id = int(payload.get("project_id") or getattr(conversation, "project_id", 0))
    datasource_id = _resolve_datasource_id(payload)
    if project_id <= 0 or not datasource_id:
        raise ValueError("quality_project_scope_required")
    from app.models import DataSource

    scoped_datasource = await db.scalar(
        sa_select(DataSource).where(
            DataSource.id == int(datasource_id),
            DataSource.project_id == project_id,
        )
    )
    if scoped_datasource is None:
        raise ValueError("quality_datasource_scope_conflict")
    dimension_scores, _ = _normalize_quality_dimension_scores(
        payload.get("dimension_scores")
        if isinstance(payload.get("dimension_scores"), Mapping)
        else {}
    )
    profiles = payload.get("profiles") if isinstance(payload.get("profiles"), Mapping) else {}
    from services.quality_execution.scoring import (
        aggregate_quality_scores,
        metrics_from_dimension_scores,
    )

    raw_issues = payload.get("issues") if isinstance(payload.get("issues"), list) else []
    source_blocking_issue_count = sum(
        bool(issue.get("blocking"))
        for issue in raw_issues
        if isinstance(issue, Mapping)
    )
    score_result = aggregate_quality_scores(
        metrics_from_dimension_scores(dimension_scores, dict(profiles)),
        blocking_issue_count=source_blocking_issue_count,
    )
    summary_payload = dict(payload.get("summary") or {})
    summary_payload.update({
        "quality_status": score_result.quality_status,
        "governance_status": score_result.governance_status,
        "computed_overall_score": score_result.overall_score,
        "evaluated_score": score_result.evaluated_score,
        "dimension_evidence": score_result.dimension_evidence,
        "dimension_confidence": score_result.dimension_confidence,
        "unassessed_dimensions": score_result.unassessed_dimensions,
        "proxy_dimensions": score_result.proxy_dimensions,
        "unknown_dimensions": score_result.unknown_dimensions,
        "sampled_dimensions": score_result.sampled_dimensions,
        "authoritative_dimension_count": score_result.authoritative_dimension_count,
        "sampled_dimension_count": score_result.sampled_dimension_count,
        "evidence_coverage": score_result.evidence_coverage,
        "blocking_issue_count": score_result.blocking_issue_count,
        "score_basis": "仅六维权威依据完整时生成综合分；样本画像按 sampled 等级单独计分并标注。",
    })
    overall_score = score_result.overall_score
    payload = {
        **payload,
        "dimension_scores": dimension_scores,
        "overall_score": overall_score,
        "quality_level": _quality_level_from_score(overall_score),
        "summary": summary_payload,
    }
    if not _is_complete_quality_report_payload(payload):
        raise ValueError("quality_report_payload_incomplete")
    report_id = str(payload.get("report_id") or "").strip()
    if not report_id or report_id == str(payload.get("raw_service_report_id") or ""):
        message_scope = str(
            payload.get("source_message_id")
            or payload.get("execution_id")
            or ""
        ).strip()
        if message_scope:
            report_id = "qr_" + uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"data-gov:quality-report:{project_id}:{datasource_id}:{message_scope}",
            ).hex[:12]
        else:
            report_id = f"qr_{uuid.uuid4().hex[:12]}"
    persisted_at = local_now()
    datasource_name = str(payload.get("datasource_name") or "").strip()
    if not datasource_name and datasource_id:
        datasource = await db.get(DataSource, int(datasource_id))
        datasource_name = str(getattr(datasource, "name", "") or "").strip()
    generated_at = str(payload.get("generated_at") or persisted_at.isoformat())
    normalized_issues = _normalize_quality_issues(payload.get("issues") or [])
    from services.quality_governance_chain import build_quality_governance_chain, governance_chain_digest

    governance_chain = await build_quality_governance_chain(
        db,
        project_id=project_id,
        datasource_id=int(datasource_id),
        assessment_issue_count=len(normalized_issues),
        assessment_checked_at=generated_at,
    )
    chain_summary = governance_chain.get("summary") if isinstance(governance_chain.get("summary"), Mapping) else {}
    report_summary = dict(payload.get("summary") or {})
    report_summary["source_issue_count"] = len(normalized_issues)
    report_summary["issue_count"] = len(normalized_issues)
    report_summary["governance_issue_count"] = int(chain_summary.get("issue_count") or 0)
    report_summary["governance_blocking_issue_count"] = int(chain_summary.get("blocking_issue_count") or 0)
    report_summary["governance_unattributed_issue_count"] = int(chain_summary.get("unattributed_issue_count") or 0)
    payload = {
        **payload,
        "summary": report_summary,
        "issues": normalized_issues,
        "governance_chain": governance_chain,
    }

    report_data = {
        "raw_service_report_id": payload.get("raw_service_report_id"),
        "quality_run_id": payload.get("quality_run_id"),
        "source_revision": payload.get("source_revision"),
        "schema_revision": payload.get("schema_revision"),
        "raw_dimension_scores": payload.get("raw_dimension_scores") or {},
        "profiles": payload.get("profiles") or {},
        "scan_scope": payload.get("scan_scope"),
        "failures": payload.get("failures") or {},
        "investigation_count": payload.get("investigation_count"),
        "generated_relationship_investigation_count": payload.get(
            "generated_relationship_investigation_count"
        ),
        "checked_investigation_count": payload.get("checked_investigation_count"),
        "not_checked_investigation_count": payload.get("not_checked_investigation_count"),
        "invalid_investigation_count": payload.get("invalid_investigation_count"),
        "recommendations": payload.get("recommendations") or [],
        "ai_diagnosis": payload.get("ai_diagnosis"),
        "tables": payload.get("tables") or [],
        "governance_chain": governance_chain,
        "governance_chain_digest": governance_chain_digest(governance_chain),
        "trigger_source": payload.get("trigger_source") or "tool_adapter",
        "session_id": session_id,
        "ai_investigation_plan": payload.get("ai_investigation_plan")
        if isinstance(payload.get("ai_investigation_plan"), Mapping)
        else {},
    }
    db_report = (
        await db.execute(
            sa_select(QualityReport).where(QualityReport.report_id == report_id)
        )
    ).scalar_one_or_none()
    if db_report is not None:
        if int(db_report.project_id) != project_id or (
            db_report.datasource_id is not None
            and int(db_report.datasource_id) != int(datasource_id)
        ):
            raise ValueError("quality_report_id_scope_conflict")
        db_report.datasource_id = int(datasource_id) if datasource_id else None
        db_report.overall_score = (
            float(payload["overall_score"])
            if payload.get("overall_score") is not None
            else None
        )
        db_report.quality_level = str(payload.get("quality_level") or "unknown")
        db_report.dimension_scores = dict(payload.get("dimension_scores") or {})
        db_report.summary = report_summary
        db_report.issues = normalized_issues
        db_report.report_data = report_data
        db_report.duration_seconds = float(payload.get("duration_seconds") or 0.0)
        db_report.completed_at = persisted_at
        db_report.updated_at = persisted_at
    else:
        db_report = QualityReport(
            report_id=report_id,
            project_id=project_id,
            datasource_id=int(datasource_id) if datasource_id else None,
            overall_score=(
                float(payload["overall_score"])
                if payload.get("overall_score") is not None
                else None
            ),
            quality_level=str(payload.get("quality_level") or "unknown"),
            dimension_scores=dict(payload.get("dimension_scores") or {}),
            summary=report_summary,
            issues=normalized_issues,
            report_data=report_data,
            duration_seconds=float(payload.get("duration_seconds") or 0.0),
            started_at=persisted_at,
            completed_at=persisted_at,
            created_at=persisted_at,
            updated_at=persisted_at,
        )
        db.add(db_report)
    if datasource_id:
        from services.quality_execution.finding_service import (
            resolve_quality_findings_not_seen,
        )

    if datasource_id and normalized_issues:
        from services.quality_execution.finding_service import upsert_quality_findings

        await upsert_quality_findings(
            db,
            findings=normalized_issues,
            project_id=project_id,
            datasource_id=int(datasource_id),
            source_revision=str(
                payload.get("source_revision")
                or payload.get("execution_id")
                or db_report.report_id
            ),
        )
    if datasource_id:
        from services.quality_execution.finding_service import normalize_quality_finding

        source_revision = str(
            payload.get("source_revision")
            or payload.get("execution_id")
            or db_report.report_id
        )
        seen_finding_ids = {
            str(issue.get("finding_id") or "").strip()
            for issue in normalized_issues
            if isinstance(issue, Mapping) and str(issue.get("finding_id") or "").strip()
        }
        if not seen_finding_ids:
            seen_finding_ids = {
                normalize_quality_finding(
                    issue,
                    project_id=project_id,
                    datasource_id=int(datasource_id),
                    source_revision=source_revision,
                )["finding_id"]
                for issue in normalized_issues
                if isinstance(issue, Mapping)
            }
        await resolve_quality_findings_not_seen(
            db,
            project_id=project_id,
            datasource_id=int(datasource_id),
            source_revision=source_revision,
            seen_finding_ids=seen_finding_ids,
            scan_scope=str(payload.get("scan_scope") or "unknown"),
        )
    if isinstance(fence, Mapping):
        from services.quality_execution.run_service import QualityRunService

        if not await QualityRunService(db).verify_commit_fence(
            str(fence.get("run_id") or ""),
            worker_id=str(fence.get("worker_id") or ""),
            attempt=int(fence.get("attempt") or 0),
        ):
            raise RuntimeError("quality_run_worker_fenced")
    else:
        await db.commit()
        await db.refresh(db_report)
    if isinstance(fence, Mapping):
        await db.flush()
    db_report_id = int(db_report.id)

    artifact_refs: list[Dict[str, Any]] = []
    persist_error: Optional[Dict[str, Any]] = None
    try:
        from services.quality_report_artifacts import persist_quality_report_artifacts

        async with db.begin_nested():
            artifact_refs = await persist_quality_report_artifacts(
                db,
                report=db_report,
                payload={
                    **payload,
                    "report_id": db_report.report_id,
                    "datasource_name": datasource_name or "当前数据源",
                    "generated_at": generated_at,
                    "issues": list(db_report.issues or []),
                },
                conversation_id=str(
                    payload.get("conversation_id")
                    or getattr(conversation, "conversation_id", "")
                    or session_id
                ),
                source_message_id=str(
                    payload.get("source_message_id")
                    or payload.get("execution_id")
                    or ""
                ),
                user_id=(
                    int(payload["user_id"])
                    if payload.get("user_id") is not None
                    else getattr(conversation, "owner_user_id", None)
                ),
                workspace_root=payload.get("workspace_root"),
            )
            if not artifact_refs:
                raise RuntimeError("quality_report_artifacts_empty")
        report_data = dict(db_report.report_data or {})
        report_data["artifact_delivery"] = {
            "protocol": "governed_artifact_v1",
            "root": "/artifacts/deliverables",
            "status": "completed",
            "artifact_group_id": artifact_refs[0].get("artifact_group_id") if artifact_refs else None,
        }
        report_data["artifacts"] = artifact_refs
        db_report.report_data = report_data
        if not isinstance(fence, Mapping):
            await db.commit()
        else:
            await db.flush()
    except Exception as exc:
        logger.error("quality report artifact generation failed: %s", exc, exc_info=True)
        db_report = await db.get(QualityReport, db_report_id)
        persist_error = {
            "code": "quality_report_artifact_generation_failed",
            "message": "质量报告已保存，但可下载文件生成失败，请重试生成报告文件。",
            "technical_message": str(exc),
        }
        if db_report is not None:
            report_data = dict(db_report.report_data or {})
            report_data["artifact_delivery"] = {
                "protocol": "governed_artifact_v1",
                "root": "/artifacts/deliverables",
                "status": "failed",
                "error_code": persist_error["code"],
            }
            db_report.report_data = report_data
            db_report.updated_at = local_now()
            if not isinstance(fence, Mapping):
                await db.commit()
                await db.refresh(db_report)
            else:
                await db.flush()

    report_payload = {
        "report_id": db_report.report_id,
        "persisted": True,
        "project_id": db_report.project_id,
        "datasource_id": db_report.datasource_id,
        "datasource_name": datasource_name or "当前数据源",
        "generated_at": generated_at,
        "overall_score": db_report.overall_score,
        "quality_level": db_report.quality_level,
        "dimension_scores": dict(db_report.dimension_scores or {}),
        "summary": dict(db_report.summary or {}),
        "issues": list(db_report.issues or []),
        "recommendations": list((db_report.report_data or {}).get("recommendations") or []),
        "governance_chain": dict((db_report.report_data or {}).get("governance_chain") or {}),
        "artifacts": artifact_refs,
    }
    if persist_error:
        report_payload["persist_error"] = persist_error
        report_payload["retryable"] = True
    semantic = report_payload["summary"].get("semantic_diagnosis")
    if semantic:
        report_payload["semantic_diagnosis"] = semantic
    return report_payload


def _build_quality_payload(
    *,
    report: Any,
    project_id: int,
    datasource_id: Any,
    datasource_name: str,
    dimension_scores: Dict[str, float],
    raw_dimension_scores: Dict[str, Any],
    issues: List[Dict[str, Any]],
    recommendations: List[str],
    ai_diagnosis: Optional[Dict[str, Any]],
    table_count: int,
) -> Dict[str, Any]:
    from services.quality_report_artifacts import QUALITY_LEVEL_LABELS

    raw_service_report_id = str(getattr(report, "report_id", "") or "")
    quality_level = getattr(report, "quality_level", "unknown")
    quality_level_value = quality_level.value if hasattr(quality_level, "value") else str(quality_level)
    quality_level_label = QUALITY_LEVEL_LABELS.get(
        quality_level_value.strip().lower(),
        quality_level_value if quality_level_value in QUALITY_LEVEL_LABELS.values() else "待评估",
    )
    raw_overall_score = getattr(report, "overall_score", None)
    overall_score = (
        _coerce_score(raw_overall_score)
        if raw_overall_score is not None
        else None
    )
    summary = getattr(report, "summary", {}) or {}

    payload = {
        "report_id": "",
        "raw_service_report_id": raw_service_report_id,
        "project_id": project_id,
        "datasource_id": datasource_id,
        "overall_score": overall_score,
        "quality_level": quality_level_value,
        "dimension_scores": dimension_scores,
        "raw_dimension_scores": raw_dimension_scores,
        "summary": summary,
        "issue_count": len(issues),
        "issues": issues,
        "recommendations": recommendations,
        "duration_seconds": float(getattr(report, "duration_seconds", 0.0) or 0.0),
        "tables": [_table_quality_to_dict(table) for table in (getattr(report, "tables", []) or [])],
        "display": {
            "title": f"数据治理评估：{datasource_name or '当前数据源'}",
            "summary": f"综合评分 {overall_score if overall_score is not None else '待评估'}，质量等级 {quality_level_label}，发现问题 {len(issues)} 个；未标注全量的问题按本次样本范围呈现。",
            "highlights": [
                f"综合评分：{overall_score if overall_score is not None else '待评估'}",
                f"质量等级：{quality_level_label}",
                f"问题数量：{len(issues)}",
                "检查口径：抽样问题会明确标注样本范围",
            ],
            "metrics": {
                "overall_score": overall_score,
                "issue_count": len(issues),
                "table_count": table_count,
            },
            "action_links": [{"label": "查看源分析结果", "type": "navigate", "target": "source_analysis_result"}],
        },
    }
    if ai_diagnosis:
        payload["ai_diagnosis"] = ai_diagnosis
        payload["display"]["ai_summary"] = ai_diagnosis.get("summary", "")
    return payload


def _quality_issue_to_dict(issue: Any) -> Dict[str, Any]:
    dimension = getattr(issue, "dimension", "")
    return {
        "dimension": dimension.value if hasattr(dimension, "value") else str(dimension),
        "table": getattr(issue, "table_name", None) or "",
        "column": getattr(issue, "column_name", None) or "",
        "issue_type": getattr(issue, "issue_type", None) or "",
        "description": getattr(issue, "description", None) or "",
        "severity": getattr(issue, "severity", None) or "low",
        "affected_count": int(getattr(issue, "affected_count", 0) or 0),
        "affected_percentage": float(getattr(issue, "affected_percentage", 0.0) or 0.0),
        "recommendation": getattr(issue, "recommendation", None) or "",
    }


def _table_quality_to_dict(table: Any) -> Dict[str, Any]:
    quality_level = getattr(table, "quality_level", "")
    return {
        "table_name": getattr(table, "table_name", "") or "",
        "overall_score": (
            float(getattr(table, "overall_score"))
            if getattr(table, "overall_score", None) is not None
            else None
        ),
        "quality_level": quality_level.value if hasattr(quality_level, "value") else str(quality_level),
        "row_count": getattr(table, "row_count", 0) or 0,
        "column_count": getattr(table, "column_count", 0) or 0,
        "issues_count": len(getattr(table, "issues", []) or []),
    }


def _resolve_datasource_id(payload: Mapping[str, Any]) -> Any:
    datasource_id = payload.get("datasource_id")
    if datasource_id:
        return datasource_id
    datasource_ids = payload.get("datasource_ids")
    if isinstance(datasource_ids, list) and datasource_ids:
        return datasource_ids[0]
    return None


def _coerce_score(value: Any) -> float:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return 0.0


def _append_unique_text(items: List[str], value: Any) -> None:
    text = str(value or "").strip()
    if text and text not in items:
        items.append(text)


async def _load_sample_rows(
    db: AsyncSession,
    datasource_id: Any,
    *,
    limit_per_table: int = 200,
) -> Dict[str, List[Dict[str, Any]]]:
    rows_by_table, _scan_scope = await _load_quality_rows(
        db,
        datasource_id,
        limit_per_table=limit_per_table,
    )
    return rows_by_table


def _quality_sample_limit(datasource: Any, fallback: int = 200) -> int:
    """读取数据源级采样预算（50~1000 行/表），未配置时用默认值。"""
    config = datasource.config if isinstance(datasource.config, Mapping) else {}
    sampling = config.get("quality_sampling")
    if isinstance(sampling, Mapping):
        try:
            raw = int(sampling.get("limit_per_table") or 0)
        except (TypeError, ValueError):
            raw = 0
        if 50 <= raw <= 1000:
            return raw
    return fallback


async def _load_quality_rows(
    db: AsyncSession,
    datasource_id: Any,
    *,
    limit_per_table: Optional[int] = 200,
    access_diagnostics: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, List[Dict[str, Any]]], str]:
    if not datasource_id:
        return {}, "sample"

    from app.models import DataSource, DatasourceRow, TableSchema

    # 采样预算来自数据源配置；显式传入的 limit 优先（调用方限定场景）
    datasource_row = await db.scalar(sa_select(DataSource).where(DataSource.id == int(datasource_id)))
    if limit_per_table is None:
        limit_per_table = _quality_sample_limit(datasource_row)
    bounded_limit = max(int(limit_per_table or 200), 0)

    rows_by_table: Dict[str, List[Dict[str, Any]]] = {}
    # Do not load the complete datasource and then truncate in Python.  Large
    # Excel uploads can contain millions of rows; one bounded query per table
    # keeps the Harness sample path independent of the persisted row count.
    table_result = await db.execute(
        sa_select(DatasourceRow.table_name)
        .where(
            DatasourceRow.datasource_id == int(datasource_id),
            or_(
                DatasourceRow.row_state.is_(None),
                DatasourceRow.row_state != "deleted",
            ),
        )
        .distinct()
        .order_by(DatasourceRow.table_name.asc())
    )
    persisted_table_names = [
        str(name or "default") for (name,) in table_result.all()
    ]
    for table_name in persisted_table_names:
        statement = (
            sa_select(DatasourceRow)
            .where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == table_name,
                or_(
                    DatasourceRow.row_state.is_(None),
                    DatasourceRow.row_state != "deleted",
                ),
            )
            .order_by(DatasourceRow.row_index.asc())
        )
        if bounded_limit:
            statement = statement.limit(bounded_limit)
        rows_result = await db.execute(statement)
        rows_by_table[table_name] = [
            decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None))
            for row in rows_result.scalars().all()
            if isinstance(row.row_data, Mapping)
        ]
    if rows_by_table:
        schema_result = await db.execute(
            sa_select(TableSchema)
            .where(TableSchema.data_source_id == int(datasource_id))
            .order_by(TableSchema.schema_name.asc().nullsfirst(), TableSchema.table_name.asc())
        )
        expected_row_counts = {
            str(schema.table_name or ""): int(schema.row_count or 0)
            for schema in schema_result.scalars().all()
            if str(schema.table_name or "").strip()
        }
        scan_scope = "full"
        for table_name, expected_count in expected_row_counts.items():
            if expected_count > len(rows_by_table.get(table_name, [])):
                scan_scope = "sample"
                break
        return rows_by_table, scan_scope

    datasource = datasource_row
    if datasource is None:
        return {}, "sample"

    schema_result = await db.execute(
        sa_select(TableSchema)
        .where(TableSchema.data_source_id == int(datasource_id))
        .order_by(TableSchema.schema_name.asc().nullsfirst(), TableSchema.table_name.asc())
    )
    schemas = schema_result.scalars().all()
    if not schemas:
        return {}, "sample"

    diagnostics = access_diagnostics if isinstance(access_diagnostics, dict) else None
    if diagnostics is not None:
        diagnostics["schema_table_count"] = len(schemas)
        diagnostics.setdefault("accessed_tables", set())
        diagnostics.setdefault("source_access_failures", [])

    from services.datasource_types import API_SOURCE_TYPES

    if datasource.type in API_SOURCE_TYPES:
        from services.source_data_reader import SourceDataReader
        from services.source_sample_coverage import api_sample_coverage

        reader = SourceDataReader(db)
        for schema in schemas:
            table_name = str(schema.table_name or schema.table_ref or "").strip()
            table_ref = str(schema.table_ref or table_name)
            if not table_name:
                continue
            started = time.monotonic()
            try:
                result = await reader.read_table_sample(
                    project_id=datasource.project_id, datasource_id=int(datasource_id),
                    table_name=table_name, table_ref=table_ref, schema_name=schema.schema_name,
                    purpose="quality_sample", limit=bounded_limit or 200,
                )
            except Exception as exc:
                logger.warning("quality API sample failed for datasource=%s table=%s type=%s",
                               datasource_id, table_name, type(exc).__name__)
                if diagnostics is not None:
                    message = "接口数据暂时无法读取，请检查数据源连接或重试。"
                    diagnostics["source_access_failures"].append({
                        "error_code": "quality_source_table_unavailable", "scope": "table",
                        "table_name": table_name, "table_ref": table_ref,
                        "error_type": type(exc).__name__, "message": message,
                    })
                    diagnostics.setdefault("api_preview_facts", []).append({
                        "table": table_name, "sampled_rows": 0, "total_count": None,
                        "has_more": None, "error": message,
                    })
                continue
            rows = [dict(row) for row in result.rows if isinstance(row, Mapping)]
            rows_by_table[table_name] = rows
            if diagnostics is not None:
                diagnostics["accessed_tables"].add(table_name)
                coverage = api_sample_coverage(result.pagination, returned_count=len(rows))
                diagnostics.setdefault("api_preview_facts", []).append({
                    "table": table_name, "sampled_rows": len(rows), "total_count": result.total_count,
                    "has_more": coverage["has_more"] if coverage else None,
                    "latency_ms": round((time.monotonic() - started) * 1000, 1),
                    "observed_fields": list(dict.fromkeys(field for row in rows for field in row)),
                    "read_coverage": coverage,
                })
        return rows_by_table, "sample"

    from services.connector_manager import connector_manager
    from services.connectors.base import normalize_preview_result

    connector = None
    try:
        connector = connector_manager.get_connector(datasource.type, datasource.config)
    except Exception as exc:
        logger.warning("quality live sample connector unavailable for datasource=%s: %s", datasource_id, exc)
        if diagnostics is not None:
            diagnostics["source_access_failures"].append({
                "error_code": "quality_source_connector_unavailable",
                "scope": "datasource",
                "table_name": "",
                "table_ref": "",
                "affected_table_count": len(schemas),
                "error_type": type(exc).__name__,
                "message": str(exc)[:500],
            })
        return rows_by_table, "sample"

    try:
        for schema in schemas:
            table_name = str(schema.table_name or schema.table_ref or "").strip()
            if not table_name:
                continue
            preview_table_name = str(schema.table_ref or schema.table_name or "").strip()
            try:
                try:
                    raw_preview = await connector.preview_data(
                        table_name=preview_table_name,
                        limit=bounded_limit,
                        offset=0,
                    )
                except TypeError:
                    raw_preview = await connector.preview_data(
                        table_name=preview_table_name,
                        limit=bounded_limit,
                    )
                preview = normalize_preview_result(raw_preview, limit=bounded_limit)
            except Exception as exc:
                logger.warning(
                    "quality sample preview failed for datasource=%s table=%s: %s",
                    datasource_id,
                    preview_table_name,
                    exc,
                )
                if diagnostics is not None:
                    diagnostics["source_access_failures"].append({
                        "error_code": "quality_source_table_unavailable",
                        "scope": "table",
                        "table_name": table_name,
                        "table_ref": preview_table_name,
                        "error_type": type(exc).__name__,
                        "message": str(exc)[:500],
                    })
                continue
            sampled = [
                dict(row)
                for row in preview.rows[:bounded_limit]
                if isinstance(row, Mapping)
            ]
            rows_by_table[table_name] = sampled
            if diagnostics is not None:
                diagnostics["accessed_tables"].add(table_name)
    finally:
        try:
            await connector.close()
        except Exception:
            logger.warning(
                "quality live sample connector close failed for datasource=%s",
                datasource_id,
            )
    return rows_by_table, "sample"


async def _quality_scan_metadata(
    db: AsyncSession,
    datasource_id: Any,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int], str]:
    """Read schema/count metadata without loading any business rows."""
    if not datasource_id:
        return {}, {}, "sample"

    from app.models import DataSource, DatasourceRow
    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    schema_by_table = await _load_schema_metadata(db, datasource_id)
    count_result = await db.execute(
        sa_select(DatasourceRow.table_name, func.count(DatasourceRow.id))
        .where(
            DatasourceRow.datasource_id == int(datasource_id),
            or_(
                DatasourceRow.row_state.is_(None),
                DatasourceRow.row_state != "deleted",
            ),
        )
        .group_by(DatasourceRow.table_name)
    )
    persisted_counts = {
        str(table_name or "default"): int(count or 0)
        for table_name, count in count_result.all()
    }
    datasource = await db.get(DataSource, int(datasource_id))
    local_persisted = (
        str(getattr(datasource, "type", "") or "").strip().lower()
        in LOCAL_STRUCTURED_SOURCE_TYPES
    )
    if local_persisted:
        # 文件型/本地结构化源是**全量持久化**的：schema 元数据里的 row_count 是导入瞬间的快照，
        # 用户在「源数据管理」里软删除若干行后会偏大（真机 2026-09-21：预览显示 7 行、体量事实
        # 报 9 行，用户以为"预览和统计对不上"）。活动行数才等于用户在预览里看到的行数，取它。
        table_row_counts = {
            table_name: persisted_counts.get(table_name, 0)
            for table_name in schema_by_table
        }
        for table_name, count in persisted_counts.items():
            table_row_counts.setdefault(table_name, count)
    else:
        table_row_counts = {
            table_name: max(
                int(metadata.get("row_count") or 0),
                persisted_counts.get(table_name, 0),
            )
            for table_name, metadata in schema_by_table.items()
        }
        for table_name, count in persisted_counts.items():
            table_row_counts.setdefault(table_name, count)
    expected_counts = {
        table_name: int(metadata.get("row_count") or 0)
        for table_name, metadata in schema_by_table.items()
        if int(metadata.get("row_count") or 0) > 0
    }
    scan_scope = (
        "full"
        if bool(persisted_counts)
        and all(persisted_counts.get(table_name, 0) >= expected for table_name, expected in expected_counts.items())
        else "sample"
    )
    return schema_by_table, table_row_counts, scan_scope


async def _iter_persisted_quality_rows(
    db: AsyncSession,
    datasource_id: Any,
    *,
    batch_size: int = 5000,
    table_names: Optional[Set[str]] = None,
) -> AsyncIterator[Tuple[str, int, Dict[str, Any]]]:
    """Yield persisted file rows through a server-side cursor."""
    if not datasource_id:
        return

    from app.models import DatasourceRow

    statement = sa_select(DatasourceRow).where(
        DatasourceRow.datasource_id == int(datasource_id),
        or_(
            DatasourceRow.row_state.is_(None),
            DatasourceRow.row_state != "deleted",
        ),
    )
    normalized_tables = {
        str(table_name).strip()
        for table_name in (table_names or set())
        if str(table_name).strip()
    }
    if normalized_tables:
        statement = statement.where(DatasourceRow.table_name.in_(normalized_tables))
    statement = statement.order_by(
        DatasourceRow.table_name.asc(),
        DatasourceRow.row_index.asc(),
    ).execution_options(yield_per=batch_size, stream_results=True)
    result = await db.stream_scalars(statement)
    try:
        async for row in result:
            if isinstance(row.row_data, Mapping):
                yield str(row.table_name or "default"), int(row.row_index or 0), decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None))
    finally:
        await result.close()


async def _iter_quality_rows(
    db: AsyncSession,
    datasource_id: Any,
    *,
    batch_size: int = 5000,
    sample_limit_per_table: int = 200,
    access_diagnostics: Optional[Dict[str, Any]] = None,
    full_scan: bool = True,
) -> AsyncIterator[Tuple[str, int, Dict[str, Any]]]:
    """Stream persisted file rows, or use the governed live-source sample."""

    yielded_persisted = False
    if full_scan:
        async for table_name, row_index, row in _iter_persisted_quality_rows(
            db,
            datasource_id,
            batch_size=batch_size,
        ):
            yielded_persisted = True
            yield table_name, row_index, row
        if yielded_persisted:
            return
    rows_by_table, _scan_scope = await _load_quality_rows(
        db,
        datasource_id,
        limit_per_table=sample_limit_per_table,
        access_diagnostics=access_diagnostics,
    )
    for table_name, rows in rows_by_table.items():
        for row_index, row in enumerate(rows, start=1):
            if isinstance(row, Mapping):
                yield str(table_name), row_index, dict(row)


async def _profile_file_spilled_identity_and_uniqueness(
    db: AsyncSession,
    *,
    datasource_id: Any,
    dimensions: Set[str],
    access_diagnostics: Optional[Dict[str, Any]] = None,
    progress_callback: Any = None,
    full_scan: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """Profile file identity dimensions with PostgreSQL-backed group aggregation.

    The persisted row table remains the preview/audit source, while uniqueness /
    identifiability grouping is pushed down to PostgreSQL (GROUP BY).  No
    per-row digest set is kept in the Python worker.
    """

    schema_by_table, table_row_counts, scan_scope = await _quality_scan_metadata(
        db, datasource_id
    )
    table_names = sorted(table_row_counts)
    if access_diagnostics is not None:
        access_diagnostics["schema_table_count"] = len(table_names)
        access_diagnostics.setdefault("accessed_tables", set()).update(table_names)

    from services.quality_execution.file_executor import FileQualityCheck

    columns_by_table = {
        table_name: {
            str(column.get("name") or column.get("field_name") or ""): str(
                column.get("type") or ""
            ).lower()
            for column in (metadata.get("columns") or [])
            if isinstance(column, Mapping)
            and str(column.get("name") or column.get("field_name") or "").strip()
        }
        for table_name, metadata in schema_by_table.items()
    }
    observed_row_counts: Dict[str, int] = defaultdict(int)
    total_fields = 0
    missing_fields = 0
    missing_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
    checked_values = 0
    invalid_values = 0
    invalid_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}

    async def accumulate_scan_metrics() -> None:
        nonlocal total_fields, missing_fields, checked_values, invalid_values
        processed_tables: set[str] = set()
        current_table = ""
        async for table_name, row_index, row in _iter_quality_rows(
            db,
            datasource_id,
            access_diagnostics=access_diagnostics,
            full_scan=full_scan,
        ):
            if not isinstance(row, Mapping):
                continue
            table_key = str(table_name)
            if table_key != current_table:
                if current_table:
                    processed_tables.add(current_table)
                    if callable(progress_callback):
                        callback_result = progress_callback(
                            {
                                "table_name": current_table,
                                "processed_tables": len(processed_tables),
                                "total_tables": len(table_names),
                            }
                        )
                        if hasattr(callback_result, "__await__"):
                            await callback_result
                current_table = table_key
            observed_row_counts[table_key] += 1
            if "completeness" in dimensions:
                for field_name, value in row.items():
                    if not _quality_field_is_completeness_relevant(
                        table_key, field_name, schema_by_table
                    ):
                        continue
                    total_fields += 1
                    if value not in (None, ""):
                        continue
                    missing_fields += 1
                    stat = missing_stats.setdefault(
                        (table_key, str(field_name)),
                        {
                            "table": table_key,
                            "column": str(field_name),
                            "missing_count": 0,
                            "total_rows": table_row_counts.get(table_key, 0),
                            "sample_size": table_row_counts.get(table_key, 0),
                            "scan_scope": scan_scope,
                            "sample_rows": [],
                        },
                    )
                    stat["missing_count"] += 1
                    if len(stat["sample_rows"]) < 5:
                        stat["sample_rows"].append(row_index)
            if "validity" in dimensions:
                columns = columns_by_table.get(table_key, {})
                for field_name, value in row.items():
                    if value is None or field_name not in columns:
                        continue
                    checked_values += 1
                    if _looks_valid_for_type(value, columns[field_name]):
                        continue
                    invalid_values += 1
                    stat = invalid_stats.setdefault(
                        (table_key, str(field_name)),
                        {
                            "table": table_key,
                            "column": str(field_name),
                            "expected_type": columns[field_name],
                            "invalid_count": 0,
                            "total_rows": table_row_counts.get(table_key, 0),
                            "sample_size": table_row_counts.get(table_key, 0),
                            "scan_scope": scan_scope,
                            "sample_rows": [],
                            "sample_values": [],
                        },
                    )
                    stat["invalid_count"] += 1
                    if len(stat["sample_rows"]) < 5:
                        stat["sample_rows"].append(row_index)
                    if len(stat["sample_values"]) < 5:
                        stat["sample_values"].append(str(value))
        if current_table:
            processed_tables.add(current_table)
            if callable(progress_callback):
                callback_result = progress_callback(
                    {
                        "table_name": current_table,
                        "processed_tables": len(processed_tables),
                        "total_tables": len(table_names),
                    }
                )
                if hasattr(callback_result, "__await__"):
                    await callback_result

    checks: list[FileQualityCheck] = []
    identity_groups_by_table: Dict[str, List[Tuple[str, ...]]] = {}
    for table_name in table_names:
        if "uniqueness" in dimensions:
            checks.append(
                FileQualityCheck(
                    f"exact_row:{table_name}",
                    "uniqueness",
                    table_name,
                    [],
                )
            )
        if "identifiability" not in dimensions:
            continue
        columns = [
            item
            for item in (schema_by_table.get(table_name, {}).get("columns") or [])
            if isinstance(item, Mapping)
        ]
        declared_fields = [
            _quality_column_name(column)
            for column in columns
            if _quality_column_name(column) and _quality_column_is_primary_key(column)
        ]
        if declared_fields:
            groups = [tuple(declared_fields)]
        else:
            candidate_names = _quality_identity_candidate_names(columns)
            groups = [
                tuple(field_group)
                for size in (1, 2, 3)
                for field_group in combinations(candidate_names[:8], size)
            ]
        identity_groups_by_table[table_name] = groups
        for index, fields in enumerate(groups):
            checks.append(
                FileQualityCheck(
                    f"identity:{table_name}:{index}",
                    "identifiability",
                    table_name,
                    list(fields),
                )
            )

    await accumulate_scan_metrics()
    # 分组聚合改 PostgreSQL 下推（替代 SQLite spill）：整行去重 + 候选键唯一性
    check_metrics: Dict[str, Dict[str, int]] = {}
    failure_locators: list[Dict[str, Any]] = []
    for table_name in table_names:
        if "uniqueness" in dimensions:
            dup = await _sql_duplicate_groups(
                db, datasource_id, table_name, fields=[], exact_row=True, locator_limit=100,
            )
            check_metrics[f"exact_row:{table_name}"] = {
                "duplicate_group_count": int(dup["duplicate_group_count"]),
                "duplicate_row_count": int(dup["duplicate_row_count"]),
                "total_count": int(table_row_counts.get(table_name, 0)),
                "complete_count": int(table_row_counts.get(table_name, 0)),
            }
            for loc in dup["locators"]:
                failure_locators.append({
                    "check_key": f"exact_row:{table_name}",
                    "table_name": table_name,
                    "field_name": "",
                    "row_locator": {"row_index": int(loc["row_index"])},
                    "locator_kind": "file_row",
                    "business_key": None,
                    "group_row_count": int(loc["group_row_count"]),
                })
        if "identifiability" in dimensions:
            for index, fields in enumerate(identity_groups_by_table.get(table_name) or []):
                dup = await _sql_duplicate_groups(
                    db, datasource_id, table_name, fields=list(fields), exact_row=False, locator_limit=100,
                )
                key_metrics = await _sql_key_metrics(db, datasource_id, table_name, fields=list(fields))
                check_metrics[f"identity:{table_name}:{index}"] = {
                    "duplicate_group_count": int(dup["duplicate_group_count"]),
                    "duplicate_row_count": int(dup["duplicate_row_count"]),
                    "total_count": int(key_metrics["row_count"]),
                    "complete_count": int(key_metrics["row_count"] - key_metrics["empty_key_row_count"]),
                }
    profiles: Dict[str, Dict[str, Any]] = {}

    if "completeness" in dimensions:
        null_fields = []
        for stat in missing_stats.values():
            denominator = max(int(stat.get("total_rows") or 0), 1)
            stat["affected_percentage"] = round(
                int(stat.get("missing_count") or 0) / denominator * 100, 1
            )
            null_fields.append(stat)
        profiles["completeness"] = {
            "metric_key": "completeness",
            "basis": COMPLETENESS_PROFILE_BASIS,
            "score": None
            if total_fields == 0
            else round(100 * (1 - missing_fields / total_fields), 1),
            **({"status": "not_checked", "evidence_gap": "没有明确必填、主键或业务身份字段可用于完整性评估。"} if total_fields == 0 else {}),
            "total_fields": total_fields,
            "missing_fields": missing_fields,
            "scan_scope": scan_scope,
            "execution_mode": "persisted_rows_streaming_scan",
            "tables": table_names,
            "null_fields": sorted(
                null_fields,
                key=lambda item: (item["missing_count"], item["affected_percentage"]),
                reverse=True,
            )[:50],
        }

    if "validity" in dimensions:
        invalid_fields = []
        for stat in invalid_stats.values():
            denominator = max(int(stat.get("total_rows") or 0), 1)
            stat["affected_percentage"] = round(
                int(stat.get("invalid_count") or 0) / denominator * 100, 1
            )
            invalid_fields.append(stat)
        profiles["validity"] = {
            "metric_key": "validity",
            "score": None
            if checked_values == 0
            else round(100 * (1 - invalid_values / checked_values), 1),
            **({"status": "not_checked", "evidence_gap": "没有可按 Schema 类型校验的非空值。"} if checked_values == 0 else {}),
            "checked_values": checked_values,
            "invalid_values": invalid_values,
            "scan_scope": scan_scope,
            "execution_mode": "persisted_rows_streaming_scan",
            "tables": table_names,
            "invalid_fields": sorted(
                invalid_fields,
                key=lambda item: (item["invalid_count"], item["affected_percentage"]),
                reverse=True,
            )[:50],
        }

    if "uniqueness" in dimensions:
        total_rows = sum(int(value or 0) for value in table_row_counts.values())
        duplicate_rows = 0
        duplicate_groups = 0
        duplicate_group_items: list[dict[str, Any]] = []
        for table_name in table_names:
            metrics = check_metrics.get(f"exact_row:{table_name}") or {}
            duplicate_rows += int(metrics.get("duplicate_row_count") or 0)
            duplicate_groups += int(metrics.get("duplicate_group_count") or 0)
        for locator in failure_locators:
            if str(locator.get("check_key") or "").startswith("exact_row:"):
                duplicate_group_items.append(locator)
        profiles["uniqueness"] = {
            "metric_key": "uniqueness",
            "basis": UNIQUENESS_PROFILE_BASIS,
            "score": round(100 * (1 - duplicate_rows / max(total_rows, 1)), 1)
            if total_rows
            else None,
            **({"status": "not_checked", "evidence_gap": "没有可读取业务行可用于整行重复检查。"} if not total_rows else {}),
            "total_rows": total_rows,
            "duplicate_rows": duplicate_rows,
            "duplicate_group_count": duplicate_groups,
            "duplicate_groups": duplicate_group_items[:30],
            "scan_scope": scan_scope,
            "execution_mode": "postgres_group_by",
            "tables": table_names,
        }

    if "identifiability" in dimensions:
        table_profiles: list[dict[str, Any]] = []
        identity_issues: list[dict[str, Any]] = []
        for table_name in table_names:
            metadata = schema_by_table.get(table_name, {})
            columns = [
                item
                for item in (metadata.get("columns") or [])
                if isinstance(item, Mapping)
            ]
            groups = identity_groups_by_table.get(table_name) or []
            if not groups:
                table_profiles.append(
                    {
                        "table": table_name,
                        "strategy": "identity_missing",
                        "identity_fields": [],
                        "needs_attention": False,
                        "scan_scope": scan_scope,
                        "score": None,
                        "status": "not_checked",
                        "evidence_gap": "未声明主键或业务键；本次不将身份缺失伪装成满分。",
                    }
                )
                continue
            best_profile: dict[str, Any] | None = None
            for index, fields in enumerate(groups):
                metrics = check_metrics.get(f"identity:{table_name}:{index}") or {}
                row_count = int(table_row_counts.get(table_name) or metrics.get("total_count") or 0)
                complete_count = int(metrics.get("complete_count") or 0)
                duplicate_count = int(metrics.get("duplicate_row_count") or 0)
                duplicate_group_count = int(metrics.get("duplicate_group_count") or 0)
                unique_count = max(complete_count - duplicate_count + duplicate_group_count, 0)
                non_null_rate = round(complete_count / max(row_count, 1), 4) if row_count else 1.0
                unique_rate = round(unique_count / max(complete_count, 1), 4)
                score = round((non_null_rate * 0.45 + unique_rate * 0.55) * 100, 1)
                needs_attention = bool(complete_count < row_count or duplicate_group_count)
                candidate = {
                    "table": table_name,
                    "strategy": "declared_primary_key"
                    if _has_primary_key_schema_columns(columns, fields)
                    else (
                        "unstable_candidate_key"
                        if needs_attention
                        else "verified_business_key"
                    ),
                    "identity_fields": list(fields),
                    "row_count": row_count,
                    "sample_size": row_count,
                    "non_null_rate": non_null_rate,
                    "unique_rate": unique_rate,
                    "unique_count": unique_count,
                    "duplicate_group_count": duplicate_group_count,
                    "score": score,
                    "needs_attention": needs_attention,
                    "scan_scope": scan_scope,
                    "execution_mode": "postgres_group_by",
                    "evidence": ["文件固化行 PostgreSQL 下推全量聚合"],
                }
                if best_profile is None or (
                    not candidate["needs_attention"],
                    candidate["score"],
                ) > (
                    not best_profile["needs_attention"],
                    best_profile["score"],
                ):
                    best_profile = candidate
            profile = best_profile or {
                "table": table_name,
                "strategy": "identity_missing",
                "identity_fields": [],
                "needs_attention": True,
                "scan_scope": scan_scope,
                "score": 0.0,
            }
            table_profiles.append(profile)
            if not profile.get("needs_attention"):
                continue
            fields = list(profile.get("identity_fields") or [])
            field_text = "、".join(fields)
            identity_issues.append(
                {
                    "title": f"{table_name} 缺少稳定记录标识",
                    "dimension": "identifiability",
                    "severity": "high" if float(profile.get("score") or 0) < 50 else "medium",
                    "table": table_name,
                    "column": field_text,
                    "table_name": table_name,
                    "field_name": field_text,
                    "issue_scope": "field" if fields else "table",
                    "scan_scope": scan_scope,
                    "sample_size": profile.get("sample_size") or 0,
                    "affected_count": profile.get("row_count") or 0,
                    "affected_percentage": 100.0,
                    "description": (
                        f"表「{table_name}」的候选标识字段「{field_text}」存在空值或重复，"
                        "尚不能稳定标识每条记录。"
                        if fields
                        else f"表「{table_name}」未声明主键，也未找到可验证的编号、编码或业务标识字段。"
                    ),
                    "cause": "文件源候选身份字段未通过全量唯一性聚合。",
                    "impact": "缺少稳定标识会影响对象去重、字段映射、增量合并和目标端幂等写入。",
                    "recommendation": "确认主键或业务键，修复重复并保证组成字段非空唯一。",
                }
            )
        rollup = _build_identifiability_rollup(table_profiles)
        profiles["identifiability"] = {
            "metric_key": "identifiability",
            "score": rollup["score"],
            "partial_score": rollup["partial_score"],
            "identity_score_total": rollup["identity_score_total"],
            "evaluated_table_count": rollup["evaluated_table_count"],
            "unassessed_table_count": rollup["unassessed_table_count"],
            "verified_table_count": rollup["verified_table_count"],
            **({
                "status": "not_checked",
                "evidence_gap": "没有已声明或已验证的身份字段和可读取数据行可用于可识别性评估。",
            } if rollup["score"] is None else {}),
            "table_count": len(table_profiles),
            "tables_with_declared_key": sum(
                item.get("strategy") == "declared_primary_key" for item in table_profiles
            ),
            "tables_with_candidate_key": sum(
                item.get("strategy") == "verified_business_key"
                and _identity_profile_is_stable(item)
                for item in table_profiles
            ),
            "tables_without_stable_key": rollup["tables_without_stable_key"],
            "healthy_table_count": rollup["healthy_table_count"],
            "scan_scope": scan_scope,
            "execution_mode": "postgres_group_by",
            "tables": table_names,
            "table_profiles": rollup["unverified_table_profiles"],
            "table_profile_scope": "unverified_only",
            "stable_key_candidates": _compact_stable_identity_candidates(table_profiles),
            "identity_issues": identity_issues,
        }
    return profiles


def _has_primary_key_schema_columns(columns: list[Mapping[str, Any]], fields: tuple[str, ...]) -> bool:
    field_set = set(fields)
    return bool(fields) and all(
        str(column.get("name") or column.get("field_name") or "").strip() in field_set
        and any(column.get(key) is True for key in ("primary_key", "is_primary_key"))
        for column in columns
        if str(column.get("name") or column.get("field_name") or "").strip() in field_set
    )


async def _profile_deterministic_quality_dimensions(
    db: AsyncSession,
    datasource_id: Any,
    dimensions: Iterable[str],
    *,
    access_diagnostics: Optional[Dict[str, Any]] = None,
    _skip_file_spill: bool = False,
    progress_callback: Any = None,
    full_scan: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """Compute deterministic quality dimensions through one streamed row pass."""
    from app.models import DataSource

    datasource_row = await db.scalar(
        sa_select(DataSource).where(DataSource.id == int(datasource_id or 0))
    )
    sample_limit_per_table = _quality_sample_limit(datasource_row)
    requested = {
        str(item).strip()
        for item in dimensions
        if str(item).strip()
        in {"completeness", "uniqueness", "validity", "identifiability"}
    }
    if not requested:
        return {}

    if not _skip_file_spill:
        datasource_type = str(
            (getattr(datasource_row, "type", None) or "")
        ).strip().lower()
        if full_scan and datasource_type in FILE_DATASOURCE_TYPES and requested.intersection(
            {"uniqueness", "identifiability"}
        ):
            spilled = await _profile_file_spilled_identity_and_uniqueness(
                db,
                datasource_id=datasource_id,
                dimensions=requested,
                access_diagnostics=access_diagnostics,
                progress_callback=progress_callback,
            )
            return spilled

    schema_by_table, table_row_counts, scan_scope = await _quality_scan_metadata(
        db, datasource_id
    )
    excluded_tables = await _load_identity_check_exclusions(db, datasource_id)
    table_names = sorted(table_row_counts)
    if full_scan and schema_by_table and all(
        int(metadata.get("row_count") or 0) == 0
        for metadata in schema_by_table.values()
    ):
        # A completed file may legitimately contain only empty tables.  That
        # is still a verified full scope, not an unknown sample scope.
        scan_scope = "full"
    if not full_scan and any(
        int(row_count or 0) > sample_limit_per_table
        for row_count in table_row_counts.values()
    ):
        # Keep the Harness path bounded for large files. Small, fully
        # persisted tables that fit inside the cap still produce full-scope
        # evidence without waiting for the background worker.
        scan_scope = "sample"
    observed_row_counts: Dict[str, int] = defaultdict(int)
    if access_diagnostics is not None:
        access_diagnostics["schema_table_count"] = len(table_names)
        access_diagnostics.setdefault("accessed_tables", set())
        access_diagnostics.setdefault("source_access_failures", [])

    total_fields = 0
    missing_fields = 0
    missing_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}

    total_rows = sum(table_row_counts.values()) if scan_scope == "full" else 0
    duplicate_rows = 0
    seen_by_table: Dict[str, Set[bytes]] = defaultdict(set)
    duplicate_samples: Dict[Tuple[str, bytes], List[int]] = defaultdict(list)
    duplicate_counts: Dict[Tuple[str, bytes], int] = defaultdict(int)

    checked_values = 0
    invalid_values = 0
    invalid_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
    columns_by_table = {
        table_name: {
            str(column.get("name")): str(column.get("type") or "").lower()
            for column in metadata.get("columns", [])
            if isinstance(column, Mapping) and column.get("name")
        }
        for table_name, metadata in schema_by_table.items()
    }

    identity_groups_by_table: Dict[str, List[Tuple[str, ...]]] = {}
    identity_states: Dict[str, Dict[str, Any]] = {}
    if "identifiability" in requested:
        for table_name in table_names:
            metadata = schema_by_table.get(table_name, {})
            if table_name in excluded_tables:
                continue
            columns = [
                item for item in metadata.get("columns", []) if isinstance(item, Mapping)
            ]
            column_names = [
                _quality_column_name(column)
                for column in columns
                if _quality_column_name(column)
            ]
            declared_fields = [
                _quality_column_name(column)
                for column in columns
                if _quality_column_name(column) and _quality_column_is_primary_key(column)
            ]
            if declared_fields:
                identity_groups_by_table[table_name] = [tuple(declared_fields)]
            else:
                candidate_names = _quality_identity_candidate_names(columns)
                identity_groups_by_table[table_name] = [
                    tuple(field_group)
                    for size in (1, 2, 3)
                    for field_group in combinations(candidate_names[:8], size)
                ]
            identity_states[table_name] = {
                "sample_size": 0,
                "complete_count": defaultdict(int),
                "unique_values": defaultdict(set),
                "unique_counts": defaultdict(int),
                "sample_fields": [],
            }

    async for table_name, row_index, row in _iter_quality_rows(
        db,
        datasource_id,
        sample_limit_per_table=sample_limit_per_table,
        access_diagnostics=access_diagnostics,
        full_scan=full_scan,
    ):
        if not isinstance(row, Mapping):
            continue
        table_key = str(table_name)
        observed_row_counts[table_key] += 1
        table_row_count = table_row_counts.get(table_key, 0)

        if "completeness" in requested:
            for field_name, value in row.items():
                if not _quality_field_is_completeness_relevant(
                    table_key, field_name, schema_by_table
                ):
                    continue
                total_fields += 1
                if value not in (None, ""):
                    continue
                missing_fields += 1
                stat = missing_stats.setdefault(
                    (table_key, str(field_name)),
                    {
                        "table": table_key,
                        "column": str(field_name),
                        "missing_count": 0,
                        "total_rows": table_row_count,
                        "sample_size": table_row_count,
                        "scan_scope": scan_scope,
                        "sample_rows": [],
                    },
                )
                stat["missing_count"] += 1
                if len(stat["sample_rows"]) < 5:
                    stat["sample_rows"].append(row_index)

        if "uniqueness" in requested and not (full_scan and scan_scope == "full"):
            if scan_scope != "full":
                total_rows += 1
            marker = json.dumps(
                row, sort_keys=True, ensure_ascii=False, default=str
            ).encode("utf-8")
            digest = hashlib.blake2b(marker, digest_size=16).digest()
            if digest in seen_by_table[table_key]:
                duplicate_rows += 1
                group_key = (table_key, digest)
                duplicate_counts[group_key] += 1
                if len(duplicate_samples[group_key]) < 5:
                    duplicate_samples[group_key].append(row_index)
            else:
                seen_by_table[table_key].add(digest)

        if "validity" in requested:
            columns = columns_by_table.get(table_key, {})
            for field_name, value in row.items():
                if value is None or field_name not in columns:
                    continue
                checked_values += 1
                if _looks_valid_for_type(value, columns[field_name]):
                    continue
                invalid_values += 1
                stat = invalid_stats.setdefault(
                    (table_key, str(field_name)),
                    {
                        "table": table_key,
                        "column": str(field_name),
                        "expected_type": columns[field_name],
                        "invalid_count": 0,
                        "total_rows": table_row_count,
                        "sample_size": table_row_count,
                        "scan_scope": scan_scope,
                        "sample_rows": [],
                        "sample_values": [],
                    },
                )
                stat["invalid_count"] += 1
                if len(stat["sample_rows"]) < 5:
                    stat["sample_rows"].append(row_index)
                if len(stat["sample_values"]) < 5:
                    stat["sample_values"].append(str(value))

        if "identifiability" in requested:
            state = identity_states.setdefault(
                table_key,
                {
                    "sample_size": 0,
                    "complete_count": defaultdict(int),
                    "unique_values": defaultdict(set),
                    "unique_counts": defaultdict(int),
                    "sample_fields": [],
                },
            )
            state["sample_size"] += 1
            if not state["sample_fields"]:
                state["sample_fields"] = [str(field) for field in row]
            for fields in identity_groups_by_table.get(table_key, []):
                values = tuple(
                    str(row.get(field) if row.get(field) is not None else "").strip()
                    for field in fields
                )
                if not all(values):
                    continue
                state["complete_count"][fields] += 1
                if not (full_scan and scan_scope == "full"):
                    state["unique_values"][fields].add(
                        hashlib.blake2b(
                            json.dumps(values, ensure_ascii=False).encode("utf-8"),
                            digest_size=16,
                        ).digest()
                    )

    if full_scan and scan_scope == "full" and "uniqueness" in requested:
        total_rows, duplicate_rows = await _full_scan_uniqueness_stats(
            db, datasource_id, table_names
        )

    if full_scan and scan_scope == "full" and "identifiability" in requested:
        await _full_scan_identity_stats(
            db,
            datasource_id,
            identity_groups_by_table,
            identity_states,
            table_row_counts,
        )

    if access_diagnostics is not None:
        if scan_scope == "full":
            access_diagnostics["accessed_tables"].update(table_names)
        else:
            access_diagnostics["accessed_tables"].update(observed_row_counts)

    profiles: Dict[str, Dict[str, Any]] = {}
    if "completeness" in requested:
        null_fields = []
        for stat in missing_stats.values():
            if scan_scope != "full":
                stat["total_rows"] = observed_row_counts.get(str(stat.get("table") or ""), 0)
                stat["sample_size"] = stat["total_rows"]
            denominator = max(int(stat.get("total_rows") or 0), 1)
            stat["affected_percentage"] = round(stat["missing_count"] / denominator * 100, 1)
            null_fields.append(stat)
        null_fields.sort(
            key=lambda item: (item["missing_count"], item["affected_percentage"]),
            reverse=True,
        )
        profiles["completeness"] = {
            "metric_key": "completeness",
            "basis": COMPLETENESS_PROFILE_BASIS,
            "score": None if total_fields == 0 else round(100 * (1 - missing_fields / total_fields), 1),
            **({"status": "not_checked", "evidence_gap": "没有明确必填、主键或业务身份字段可用于完整性评估。"} if total_fields == 0 else {}),
            "total_fields": total_fields,
            "missing_fields": missing_fields,
            "scan_scope": scan_scope,
            "tables": table_names,
            "null_fields": null_fields[:50],
        }

    if "uniqueness" in requested:
        duplicate_groups = [
            {
                "table": table_name,
                "duplicate_count": duplicate_counts[(table_name, digest)],
                "sample_size": (
                    table_row_counts.get(table_name, 0)
                    if scan_scope == "full"
                    else observed_row_counts.get(table_name, 0)
                ),
                "scan_scope": scan_scope,
                "sample_rows": sample_rows[:5],
            }
            for (table_name, digest), sample_rows in duplicate_samples.items()
        ]
        profiles["uniqueness"] = {
            "metric_key": "uniqueness",
            "basis": UNIQUENESS_PROFILE_BASIS,
            "score": None if total_rows == 0 else round(100 * (1 - duplicate_rows / total_rows), 1),
            **({"status": "not_checked", "evidence_gap": "没有可读取业务行可用于整行重复检查。"} if total_rows == 0 else {}),
            "total_rows": total_rows,
            "duplicate_rows": duplicate_rows,
            "scan_scope": scan_scope,
            "tables": table_names,
            "duplicate_groups": duplicate_groups[:30],
        }

    if "validity" in requested:
        invalid_fields = []
        for stat in invalid_stats.values():
            if scan_scope != "full":
                stat["total_rows"] = observed_row_counts.get(str(stat.get("table") or ""), 0)
                stat["sample_size"] = stat["total_rows"]
            denominator = max(int(stat.get("total_rows") or 0), 1)
            stat["affected_percentage"] = round(stat["invalid_count"] / denominator * 100, 1)
            invalid_fields.append(stat)
        invalid_fields.sort(
            key=lambda item: (item["invalid_count"], item["affected_percentage"]),
            reverse=True,
        )
        profiles["validity"] = {
            "metric_key": "validity",
            "score": None if checked_values == 0 else round(100 * (1 - invalid_values / checked_values), 1),
            **({"status": "not_checked", "evidence_gap": "没有可按 Schema 类型校验的非空值。"} if checked_values == 0 else {}),
            "checked_values": checked_values,
            "invalid_values": invalid_values,
            "scan_scope": scan_scope,
            "tables": table_names,
            "invalid_fields": invalid_fields[:50],
        }

    if "identifiability" in requested:
        table_profiles: List[Dict[str, Any]] = []
        identity_issues: List[Dict[str, Any]] = []
        for table_name in table_names:
            metadata = schema_by_table.get(table_name, {})
            if table_name in excluded_tables:
                table_profiles.append(
                    _excluded_identity_profile(
                        table_name=table_name,
                        scan_scope=scan_scope,
                        declared_row_count=int(metadata.get("row_count") or 0),
                    )
                )
                continue
            columns = [
                item for item in metadata.get("columns", []) if isinstance(item, Mapping)
            ]
            state = identity_states.get(table_name) or {}
            if not columns and state.get("sample_size"):
                columns = [
                    {"name": name, "primary_key": False}
                    for name in state.get("sample_fields", [])
                ]
            stats_by_fields = {
                tuple(fields): {
                    "sample_size": int(state.get("sample_size") or 0),
                    "complete_count": int((state.get("complete_count") or {}).get(fields, 0)),
                    "unique_count": int(
                        (state.get("unique_counts") or {}).get(fields)
                        or len((state.get("unique_values") or {}).get(fields, set()))
                    ),
                }
                for fields in identity_groups_by_table.get(table_name, [])
            }
            profile = _profile_table_identifiability_from_stats(
                table_name=table_name,
                columns=columns,
                stats_by_fields=stats_by_fields,
                scan_scope=scan_scope,
                declared_row_count=int(metadata.get("row_count") or 0),
            )
            table_profiles.append(profile)
            if (
                not profile["needs_attention"]
                or not profile.get("identity_fields")
                or not int(profile.get("sample_size") or 0)
            ):
                continue
            fields = list(profile.get("identity_fields") or [])
            field_text = "、".join(fields)
            description = (
                f"表「{table_name}」的候选标识字段「{field_text}」在当前检查范围内"
                f"非空率为 {profile['non_null_rate'] * 100:.1f}%、唯一率为 {profile['unique_rate'] * 100:.1f}%，"
                "尚不能稳定标识每条记录。"
                if fields
                else f"表「{table_name}」未声明主键，也未找到可验证的编号、编码或业务标识字段。"
            )
            identity_issues.append({
                "title": f"{table_name} 缺少稳定记录标识",
                "dimension": "identifiability",
                "severity": "high" if profile["score"] < 50 else "medium",
                "table": table_name,
                "column": ", ".join(fields),
                "table_name": table_name,
                "field_name": ", ".join(fields),
                "issue_scope": "field" if fields else "table",
                "scan_scope": scan_scope,
                "sample_size": profile["sample_size"],
                "affected_count": profile["sample_size"] if scan_scope == "sample" else profile["row_count"],
                "affected_percentage": 100.0,
                "description": description,
                "cause": "源结构未声明主键，或现有业务键存在空值、重复值，无法形成稳定记录身份。",
                "impact": "缺少稳定标识会影响对象去重、字段映射、增量合并和目标端幂等写入。",
                "recommendation": f"请确认「{table_name}」的主键或业务键，并保证组成字段非空且唯一；必要时增加受治理的组合键或代理键。",
            })
        rollup = _build_identifiability_rollup(table_profiles)
        profiles["identifiability"] = {
            "metric_key": "identifiability",
            "score": rollup["score"],
            "partial_score": rollup["partial_score"],
            "identity_score_total": rollup["identity_score_total"],
            "evaluated_table_count": rollup["evaluated_table_count"],
            "unassessed_table_count": rollup["unassessed_table_count"],
            "verified_table_count": rollup["verified_table_count"],
            **({"status": "not_checked", "evidence_gap": "没有已声明或已验证的身份字段可用于可识别性评估。"} if rollup["score"] is None else {}),
            "table_count": len(table_profiles),
            "tables_with_declared_key": sum(item["strategy"] == "declared_primary_key" for item in table_profiles),
            "tables_with_candidate_key": sum(
                item["strategy"] == "verified_business_key"
                and _identity_profile_is_stable(item)
                for item in table_profiles
            ),
            "tables_without_stable_key": rollup["tables_without_stable_key"],
            "healthy_table_count": rollup["healthy_table_count"],
            "scan_scope": scan_scope,
            "tables": table_names,
            "table_profiles": rollup["unverified_table_profiles"],
            "table_profile_scope": "unverified_only",
            "stable_key_candidates": _compact_stable_identity_candidates(table_profiles),
            "identity_issues": identity_issues,
            "basis": "自动检查 Schema 显式主键和明确标注的业务键；其他身份候选由 Agent 语义判断后通过 key_candidate 调查验证。",
        }
    if scan_scope == "sample":
        # 有界样本画像：可计分但置信受限，标注 bounded_sample 依据等级
        for profile in profiles.values():
            if not str(profile.get("evidence_basis") or "").strip():
                profile["evidence_basis"] = "bounded_sample"
    return profiles


async def _load_schema_metadata(db: AsyncSession, datasource_id: Any) -> Dict[str, Dict[str, Any]]:
    if not datasource_id:
        return {}

    from app.models import TableSchema

    schema_result = await db.execute(
        sa_select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
    )
    schema_by_table: Dict[str, Dict[str, Any]] = {}
    for table in schema_result.scalars().all():
        schema_by_table[str(table.table_name)] = {
            "columns": list(table.columns or []),
            "foreign_keys": list(table.foreign_keys or []),
            "row_count": table.row_count or 0,
            "table_ref": str(table.table_ref or table.table_name or ""),
            # 表中文名：模型字段是 table_comment；用 getattr 防测试替身对象缺字段
            "comment": str(getattr(table, "table_comment", "") or ""),
        }
    await _apply_confirmed_identity_keys(db, datasource_id, schema_by_table)
    return schema_by_table


async def _apply_confirmed_identity_keys(
    db: AsyncSession,
    datasource_id: Any,
    schema_by_table: Dict[str, Dict[str, Any]],
) -> None:
    """把用户确认的业务键回填为 identity 依据（P0-b 身份键确认渠道）。"""

    if not datasource_id or not schema_by_table:
        return
    from app.models import DataSource

    datasource = await db.scalar(sa_select(DataSource).where(DataSource.id == int(datasource_id)))
    config = datasource.config if datasource is not None and isinstance(datasource.config, Mapping) else {}
    identity_keys = config.get("quality_identity_keys")
    if not isinstance(identity_keys, Mapping):
        return
    for table_name, entry in identity_keys.items():
        metadata = schema_by_table.get(str(table_name))
        if metadata is None or not isinstance(entry, Mapping):
            continue
        confirmed_fields = {
            str(item).strip()
            for item in (entry.get("fields") or [])
            if str(item or "").strip()
        }
        if not confirmed_fields:
            continue
        for column in metadata.get("columns") or []:
            if not isinstance(column, Mapping):
                continue
            if str(column.get("name") or "").strip() in confirmed_fields:
                column["identity_key"] = True


def _looks_valid_for_type(value: Any, column_type: str) -> bool:
    if value in (None, ""):
        return True

    normalized_type = str(column_type or "").lower()
    text = str(value).strip()
    if any(token in normalized_type for token in ("int", "bigint", "smallint")):
        try:
            int(text)
            return True
        except (TypeError, ValueError):
            return False
    if any(token in normalized_type for token in ("decimal", "numeric", "float", "double", "real", "number")):
        try:
            float(text)
            return True
        except (TypeError, ValueError):
            return False
    if any(token in normalized_type for token in ("date", "time", "timestamp")):
        try:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
            return True
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%Y/%m/%d %H:%M:%S"):
            try:
                datetime.strptime(text, fmt)
                return True
            except ValueError:
                continue
        return False
    if any(token in normalized_type for token in ("bool", "bit")):
        return text.lower() in {
            "true",
            "false",
            "1",
            "0",
            "yes",
            "no",
            "y",
            "n",
            # Excel and many Chinese business systems use 是/否 for boolean
            # values.  The schema/type-evidence layer already recognizes this
            # representation as boolean, so validity must use the same contract.
            "是",
            "否",
        }
    return True


def _extract_quality_metrics(payload: Mapping[str, Any]) -> Dict[str, float]:
    metrics: Dict[str, float] = {}

    def absorb(candidate: Any) -> None:
        if not isinstance(candidate, Mapping):
            return
        metric_key = candidate.get("metric_key")
        if metric_key and candidate.get("score") is not None:
            metrics[str(metric_key)] = _coerce_score(candidate.get("score"))
        dimension_scores = candidate.get("dimension_scores")
        if isinstance(dimension_scores, Mapping):
            for key, value in dimension_scores.items():
                if value is not None:
                    metrics[str(key)] = _coerce_score(value)
        for key in QUALITY_DIMENSIONS:
            if key in candidate and candidate.get(key) is not None:
                metrics[key] = _coerce_score(candidate.get(key))
            score_key = f"{key}_score"
            if score_key in candidate and candidate.get(score_key) is not None:
                metrics[key] = _coerce_score(candidate.get(score_key))

    for candidate in _iter_quality_profile_payloads(payload):
        absorb(candidate)

    return metrics


def _build_metric_issues(
    payload: Mapping[str, Any],
    dimension_scores: Mapping[str, Any],
    *,
    threshold: float = 80.0,
    schema_by_table: Mapping[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    verified_identity_tables = _verified_identity_tables_from_profiles(
        payload.get("profiles") if isinstance(payload.get("profiles"), Mapping) else {}
    )
    declared_issues = (
        list(payload.get("issues") or [])
        if isinstance(payload.get("issues"), list)
        else []
    )
    declared_issues = [
        issue
        for issue in declared_issues
        if isinstance(issue, Mapping)
        and _quality_issue_is_user_actionable(issue)
        and not _quality_issue_is_resolved_identity_gap(issue, verified_identity_tables)
        and not _quality_issue_is_redundant_boolean_narrative(issue, schema_by_table)
    ]
    issues = _merge_declared_issues_with_profile_evidence(
        declared_issues,
        _build_evidence_quality_issues(payload, schema_by_table=schema_by_table),
    )
    issues = [
        issue
        for issue in issues
        if _quality_issue_is_reportable(issue)
        and not _quality_issue_is_resolved_identity_gap(issue, verified_identity_tables)
        and not _quality_issue_is_redundant_boolean_narrative(issue, schema_by_table)
    ]
    unique_issues: List[Dict[str, Any]] = []
    seen_issue_keys: Set[Tuple[str, str, str, str]] = set()
    for issue in issues:
        key = _quality_issue_evidence_key(issue)
        if key is not None and key in seen_issue_keys:
            continue
        if key is not None:
            seen_issue_keys.add(key)
        unique_issues.append(issue)
    issues = unique_issues
    return issues


def _verified_identity_tables_from_profiles(
    profiles: Mapping[str, Any] | None,
) -> Set[str]:
    verified_tables = set(_verified_business_keys_from_investigations(profiles))
    identifiability = (
        profiles.get("identifiability") if isinstance(profiles, Mapping) else None
    )
    if not isinstance(identifiability, Mapping):
        return verified_tables
    for candidate in identifiability.get("stable_key_candidates") or []:
        if not isinstance(candidate, Mapping):
            continue
        if str(candidate.get("scan_scope") or "").strip().casefold() != "full":
            continue
        if float(candidate.get("non_null_rate") or 0.0) < 1.0:
            continue
        if float(candidate.get("unique_rate") or 0.0) < 1.0:
            continue
        table_name = str(
            candidate.get("table") or candidate.get("table_name") or ""
        ).strip()
        if table_name:
            verified_tables.add(table_name)
    return verified_tables


def _quality_issue_is_resolved_identity_gap(
    issue: Mapping[str, Any],
    verified_identity_tables: Set[str],
) -> bool:
    """Drop stale missing-key narration once a business key is verified."""

    if not verified_identity_tables:
        return False
    if str(issue.get("dimension") or "").strip().casefold() != "identifiability":
        return False
    table_name = str(
        issue.get("table_name") or issue.get("table") or ""
    ).strip()
    if table_name not in verified_identity_tables:
        return False
    issue_kind = _quality_issue_kind(issue)
    if issue_kind == "identity_conflict":
        return False
    if issue_kind == "empty_candidate_key":
        return True
    text = " ".join(
        str(issue.get(key) or "").strip().casefold()
        for key in ("title", "description", "cause", "issue_kind", "issue_type")
    )
    return any(
        marker in text
        for marker in (
            "缺少稳定记录标识",
            "未声明主键",
            "未找到可验证",
            "identity_missing",
            "stable record identity",
        )
    )


def _quality_issue_kind(issue: Mapping[str, Any]) -> str:
    explicit_kind = str(
        issue.get("issue_kind") or issue.get("issue_type") or issue.get("kind") or ""
    ).strip().casefold()
    if explicit_kind:
        return explicit_kind

    dimension = str(issue.get("dimension") or "").strip().casefold()
    if dimension != "identifiability":
        return ""
    narrative = " ".join(
        str(issue.get(key) or "").strip().casefold()
        for key in ("title", "description", "cause")
    )
    identity_terms = ("身份", "identity")
    conflict_terms = ("冲突", "conflict")
    if any(term in narrative for term in identity_terms) and any(
        term in narrative for term in conflict_terms
    ):
        return "identity_conflict"
    return ""


def _quality_issue_is_user_actionable(issue: Mapping[str, Any]) -> bool:
    """Exclude confirmations and business summaries from the issue ledger."""

    if issue.get("actionable") is False or issue.get("is_issue") is False:
        return False
    if _quality_issue_is_evidence_gap(issue):
        return False
    text = " ".join(
        str(issue.get(key) or "").strip().casefold()
        for key in ("title", "description", "issue", "issue_type", "cause")
    )
    dimension = str(issue.get("dimension") or "").strip().casefold()
    if not dimension and text:
        dimension = _infer_issue_dimension(text)
    identity_missing_narrative = any(
        marker in text
        for marker in (
            "缺少稳定身份",
            "缺少稳定主键",
            "缺少稳定记录标识",
            "未声明主键",
            "未找到可验证的编号",
            "未找到可验证的业务标识",
            "identity_missing",
        )
    )
    issue_family = _quality_issue_family(issue)
    concrete_identity_families = {
        "identity_conflict",
        "duplicate_candidate_key",
        "duplicate_business_grain",
        "functional_dependency_violation",
    }
    if dimension == "identifiability" and issue_family not in concrete_identity_families and (
        issue_family == "identity_missing" or identity_missing_narrative
    ):
        # Not having an identity declaration is a modeling choice.  It becomes
        # actionable only after an explicit identity candidate is checked and
        # produces concrete duplicate/empty/conflict evidence.
        return False
    status = str(issue.get("status") or "").strip().casefold()
    if status in {"passed", "resolved", "closed", "not_applicable"}:
        return False
    if not text:
        return False
    if any(
        marker in text
        for marker in (
            "业务合理",
            "无需处理",
            "不需要处理",
            "未发现问题",
            "没有问题",
            "状态分布",
            "订单状态分布",
            "引用完整性100%",
            "引用完整性 100%",
            "均唯一非空",
            "全部通过",
            "已通过",
        )
    ):
        return False
    return True


def _quality_issue_is_evidence_gap(issue: Mapping[str, Any]) -> bool:
    status = str(
        issue.get("evidence_status")
        or issue.get("evidence_state")
        or ""
    ).strip().casefold()
    if status in {"failed", "error", "insufficient", "missing", "unavailable"}:
        return True
    if issue.get("evidence_gap") or issue.get("requires_evidence"):
        return True
    text = " ".join(
        str(issue.get(key) or "").strip().casefold()
        for key in ("title", "description", "issue", "issue_type", "cause")
    )
    return any(
        marker in text
        for marker in (
            "无法定位",
            "依据不足",
            "缺少依据",
            "未提供依据",
            "无法评估",
            "未纳入本次评分",
            "evidence gap",
            "insufficient evidence",
            "evidence unavailable",
        )
    )


def _quality_issue_has_evidence(issue: Mapping[str, Any]) -> bool:
    """Require concrete evidence before exposing an issue to users.

    A dimension name or a generic Agent sentence is not a data-quality finding.
    Counts, percentages, samples, conflict examples, explicit evidence gaps,
    and failed checks are concrete enough to keep.  ``sample_size`` alone is
    deliberately excluded because it only describes coverage, not an issue.
    """

    for key in ("affected_count", "affected_row_count", "affected_percentage"):
        value = issue.get(key)
        try:
            if float(value or 0) > 0:
                return True
        except (TypeError, ValueError):
            continue

    for key in (
        "missing_count",
        "invalid_count",
        "duplicate_count",
        "conflict_count",
        "affected_rows",
        "violation_count",
        "sample_rows",
        "row_numbers",
        "sample_values",
        "sample_value",
        "conflict_examples",
        "duplicate_groups",
        "invalid_values",
        "missing_values",
        "examples",
        "findings",
        "evidence",
    ):
        value = issue.get(key)
        if isinstance(value, (list, tuple, set, Mapping)) and value:
            return True
        if value not in (None, "", 0, False):
            return True

    if _quality_issue_is_evidence_gap(issue):
        return False

    evidence_type = str(
        issue.get("evidence_type")
        or issue.get("finding_type")
        or ""
    ).strip().casefold()
    if evidence_type in {"dimension_score", "profile_score", "quality_check_failure"}:
        return True

    text = " ".join(
        str(issue.get(key) or "").strip()
        for key in ("title", "description", "issue", "issue_type")
    )
    if not text:
        return False
    lowered = text.casefold()
    has_quantity = bool(
        re.search(
            r"(?:\d+(?:\.\d+)?\s*%|\d+\s*(?:条|行|个|项|字段|值|记录|次|rows?|values?|records?))",
            text,
            flags=re.IGNORECASE,
        )
    )
    issue_markers = (
        "空值",
        "缺失",
        "无效",
        "异常",
        "重复",
        "冲突",
        "未通过",
        "不一致",
        "不符合",
        "隐式关联",
        "缺少",
        "无法",
        "missing",
        "null",
        "invalid",
        "duplicate",
        "conflict",
        "failed",
    )
    if has_quantity and any(marker in lowered for marker in issue_markers):
        return True
    has_specific_location = any(
        str(issue.get(key) or "").strip()
        for key in ("table", "table_name", "field", "field_name", "column", "column_name")
    ) or any(marker in lowered for marker in ("部分", "关键", "候选", "字段", "表", "记录"))
    return has_specific_location and any(
        marker in lowered
        for marker in issue_markers
    )


def _quality_issue_is_reportable(issue: Mapping[str, Any]) -> bool:
    return _quality_issue_is_user_actionable(issue) and _quality_issue_has_evidence(issue)


def _quality_issue_is_redundant_boolean_narrative(
    issue: Mapping[str, Any],
    schema_by_table: Mapping[str, Any] | None,
) -> bool:
    """Drop stale Agent claims that treat the supported 是/否 representation as invalid."""

    if str(issue.get("dimension") or "").strip().casefold() != "validity":
        return False
    text = " ".join(
        str(issue.get(key) or "").strip().casefold()
        for key in ("title", "description", "cause", "field_name", "column")
    )
    if "是/否" not in text and "是／否" not in text:
        return False
    if "boolean" not in text and "布尔" not in text and "bool" not in text:
        return False

    table_text = str(issue.get("table_name") or issue.get("table") or "").strip()
    field_text = str(issue.get("field_name") or issue.get("column") or "").strip()
    fields = [
        item.strip()
        for item in re.split(r"[,，、]", field_text)
        if item.strip()
    ]
    tables = [
        item.strip()
        for item in re.split(r"[,，、]", table_text)
        if item.strip()
    ]
    if not fields:
        fields = [field_text]
    if not tables:
        return bool(re.search(r"is[_-]?\*|所有.*布尔|所有.*is_", text))

    checked = 0
    for table_name in tables:
        table_payload = schema_by_table.get(table_name) if isinstance(schema_by_table, Mapping) else None
        if not isinstance(table_payload, Mapping):
            table_payload = next(
                (
                    value
                    for key, value in (schema_by_table or {}).items()
                    if str(key).strip().casefold() == table_name.casefold()
                ),
                None,
            ) if isinstance(schema_by_table, Mapping) else None
        columns = table_payload.get("columns") if isinstance(table_payload, Mapping) else []
        for column in columns or []:
            if not isinstance(column, Mapping):
                continue
            name = str(column.get("name") or "").strip()
            if not name:
                continue
            wildcard_match = any("*" in field and name.casefold().startswith(field.split("*", 1)[0].casefold()) for field in fields)
            exact_match = any(name.casefold() == field.casefold() for field in fields)
            if not (wildcard_match or exact_match or not fields):
                continue
            declared_type = str(column.get("type") or column.get("data_type") or "").casefold()
            family = _quality_column_semantic_family(column)
            if "bool" not in declared_type and "bit" not in declared_type and family != "boolean":
                continue
            checked += 1
            evidence = column.get("type_evidence")
            sample_values = evidence.get("sample_values") if isinstance(evidence, Mapping) else []
            if not sample_values:
                continue
            if all(
                str(value).strip().casefold()
                in {"是", "否", "true", "false", "1", "0", "yes", "no", "y", "n"}
                for value in sample_values
            ):
                continue
            return False
    return checked > 0


def _quality_issue_family(issue: Mapping[str, Any]) -> str:
    """Normalize explicit and narrated issue kinds for evidence deduplication."""

    explicit = _quality_issue_kind(issue)
    if explicit:
        return explicit
    text = " ".join(
        str(issue.get(key) or "").strip().casefold()
        for key in ("title", "description", "issue", "cause", "recommendation")
    )
    markers = (
        ("orphan_reference", ("孤儿", "未命中", "不存在", "orphan", "not found")),
        ("blank_relationship_key", ("连接字段为空", "关联字段为空", "缺少关系连接字段")),
        ("duplicate_business_grain", ("业务粒度重复", "重复粒度", "重复记录", "duplicate")),
        ("identity_missing", ("缺少稳定记录标识", "未声明主键", "稳定身份", "identity")),
        ("identity_conflict", ("身份冲突", "候选业务身份存在冲突", "identity conflict")),
        ("functional_dependency_violation", ("函数依赖", "决定字段对应多个", "functional dependency")),
    )
    for family, family_markers in markers:
        if any(marker in text for marker in family_markers):
            return family
    return ""


def _quality_issue_evidence_key(issue: Mapping[str, Any]) -> Tuple[str, str, str, str] | None:
    title = str(issue.get("title") or "").strip().casefold()
    dimension = str(issue.get("dimension") or "").strip().casefold()
    table_name = _resolve_quality_issue_table_name(issue).casefold()
    field_name = _resolve_quality_issue_field_name(issue).casefold()
    issue_kind = _quality_issue_family(issue)
    if not dimension or (not issue_kind and not title and not table_name and not field_name):
        return None
    return dimension, table_name, field_name, issue_kind or f"title:{title}"


def _merge_declared_issues_with_profile_evidence(
    declared_issues: Iterable[Any],
    evidence_issues: Iterable[Any],
) -> List[Dict[str, Any]]:
    """Enrich Agent narration with deterministic profile facts from the same turn."""

    evidence_items = [
        dict(item) for item in evidence_issues if isinstance(item, Mapping)
    ]
    evidence_keys = {
        key
        for item in evidence_items
        if (key := _quality_issue_evidence_key(item)) is not None
    }
    rule_dependent_kinds = {
        "value_pattern",
        "value_pattern_violation",
        "temporal_consistency",
        "temporal_order_violation",
    }
    merged: List[Dict[str, Any]] = []
    for item in declared_issues:
        if not isinstance(item, Mapping):
            continue
        declared = dict(item)
        key = _quality_issue_evidence_key(declared)
        if _quality_issue_kind(declared) in rule_dependent_kinds and key not in evidence_keys:
            continue
        merged.append(declared)
    issue_indexes = {
        key: index
        for index, issue in enumerate(merged)
        if (key := _quality_issue_evidence_key(issue)) is not None
    }
    for evidence in evidence_items:
        key = _quality_issue_evidence_key(evidence)
        if key is None or key not in issue_indexes:
            if key is not None:
                issue_indexes[key] = len(merged)
            merged.append(evidence)
            continue

        index = issue_indexes[key]
        declared = merged[index]
        enriched = {
            **evidence,
            **{
                field: value
                for field, value in declared.items()
                if value not in (None, "", [], {})
            },
        }
        for count_key in (
            "affected_count",
            "affected_row_count",
            "sample_size",
        ):
            enriched[count_key] = max(
                int(evidence.get(count_key) or 0),
                int(declared.get(count_key) or 0),
            )
        enriched["affected_percentage"] = max(
            float(evidence.get("affected_percentage") or 0.0),
            float(declared.get("affected_percentage") or 0.0),
        )
        for list_key in (
            "sample_rows",
            "sample_values",
            "resolution_options",
            "conflict_examples",
        ):
            evidence_values = evidence.get(list_key)
            declared_values = declared.get(list_key)
            if isinstance(evidence_values, list) and evidence_values:
                enriched[list_key] = list(evidence_values)
            elif isinstance(declared_values, list) and declared_values:
                enriched[list_key] = list(declared_values)
        if str(evidence.get("scan_scope") or "").strip() == "full":
            enriched["scan_scope"] = "full"
        merged[index] = enriched
    return merged


def _quality_affected_percentage_label(scan_scope: Any) -> str:
    scope = str(scan_scope or "").strip().lower()
    if scope == "full":
        return "全量影响占比"
    if scope == "sample":
        return "样本影响占比"
    return "影响占比"


def _quality_identity_field_refs(payload: Mapping[str, Any]) -> Set[Tuple[str, str]]:
    refs: Set[Tuple[str, str]] = set()
    for metric in _collect_metric_payloads(payload):
        profile_items = list(metric.get("table_profiles") or []) + list(
            metric.get("stable_key_candidates") or []
        )
        for table_profile in profile_items:
            if not isinstance(table_profile, Mapping):
                continue
            table_name = str(
                table_profile.get("table_name") or table_profile.get("table") or ""
            ).strip().casefold()
            if not table_name:
                continue
            for field_name in table_profile.get("identity_fields") or []:
                normalized_field = str(field_name or "").strip().casefold()
                if normalized_field:
                    refs.add((table_name, normalized_field))
    return refs


def _build_evidence_quality_issues(
    payload: Mapping[str, Any],
    *,
    schema_by_table: Mapping[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    identity_field_refs = _quality_identity_field_refs(payload)
    for metric in _collect_metric_payloads(payload):
        for item in metric.get("identity_issues") or []:
            if isinstance(item, Mapping):
                issues.append(dict(item))

        for item in metric.get("investigation_issues") or []:
            if isinstance(item, Mapping):
                issues.append(dict(item))

        for item in metric.get("null_fields") or []:
            if not isinstance(item, Mapping):
                continue
            if not _quality_null_field_is_actionable(
                item,
                schema_by_table,
                identity_field_refs,
            ):
                continue
            table = str(item.get("table") or "")
            column = str(item.get("column") or "")
            count = int(item.get("missing_count") or 0)
            percentage = float(item.get("affected_percentage") or 0.0)
            sample_rows = list(item.get("sample_rows") or [])
            scan_scope = _resolve_quality_issue_scan_scope(item)
            issues.append({
                "dimension": "completeness",
                "severity": _severity_from_percentage(percentage),
                "table": table,
                "column": column,
                "table_name": table,
                "field_name": column,
                "affected_count": count,
                "affected_percentage": percentage,
                "sample_size": int(item.get("sample_size") or item.get("total_rows") or 0),
                "scan_scope": scan_scope,
                "sample_rows": sample_rows,
                "description": f"表「{table}」字段「{column}」存在 {count} 条空值，{_quality_affected_percentage_label(scan_scope)} {percentage:.1f}%"
                + (f"，样例行：{_format_sample_rows(sample_rows)}。" if sample_rows else "。"),
                "cause": "该字段在部分记录中没有值；仅凭数据无法确认这是业务允许的可选值，还是会影响身份或关联。",
                "impact": "如果该字段用于关联业务记录，空值会使相应记录无法建立关联；如果该字段本来就是可选项，则不需要处理。",
                "recommendation": f"请在当前治理工作台确认「{table}.{column}」是否作为对象身份、关系或必填属性使用；如果确实需要它，再在本体建模或映射规则中补充处理，否则可保留为空。",
            })

        for item in metric.get("invalid_fields") or []:
            if not isinstance(item, Mapping):
                continue
            table = str(item.get("table") or "")
            column = str(item.get("column") or "")
            expected_type = str(item.get("expected_type") or "字段类型")
            count = int(item.get("invalid_count") or 0)
            percentage = float(item.get("affected_percentage") or 0.0)
            sample_rows = list(item.get("sample_rows") or [])
            sample_values = [str(value) for value in (item.get("sample_values") or []) if str(value)]
            scan_scope = _resolve_quality_issue_scan_scope(item)
            issues.append({
                "dimension": "validity",
                "severity": _severity_from_percentage(percentage),
                "table": table,
                "column": column,
                "table_name": table,
                "field_name": column,
                "affected_count": count,
                "affected_percentage": percentage,
                "sample_size": int(item.get("sample_size") or item.get("total_rows") or 0),
                "scan_scope": scan_scope,
                "sample_rows": sample_rows,
                "sample_values": sample_values[:5],
                "description": f"表「{table}」字段「{column}」有 {count} 条取值不符合类型 {expected_type}，{_quality_affected_percentage_label(scan_scope)} {percentage:.1f}%"
                + (f"，样例值：{'、'.join(sample_values[:3])}。" if sample_values else "。"),
                "cause": "字段声明类型与实际数据格式不一致，或上游写入了不符合类型/格式的值（例如 Excel 日期序列、混合类型等）。",
                "impact": "类型不一致会导致预览、映射、同步转换或目标库写入失败，也会降低 AI 对字段语义的判断准确性。",
                "recommendation": f"源数据的格式差异属于数据映射环节的处理范围：确认「{table}.{column}」的字段语义后，在映射画布中为该字段配置类型或日期格式转换规则；样例值 {('、'.join(sample_values[:3]) if sample_values else '异常取值')} 若与业务含义不符，再回到数据源处理异常值。",
            })

        for item in metric.get("duplicate_groups") or []:
            if not isinstance(item, Mapping):
                continue
            table = str(item.get("table") or "")
            count = int(item.get("duplicate_count") or 0)
            sample_rows = list(item.get("sample_rows") or [])
            issues.append({
                "dimension": "uniqueness",
                "severity": "medium" if count < 10 else "high",
                "table": table,
                "column": "",
                "table_name": table,
                "field_name": "",
                "affected_count": count,
                "affected_percentage": 0.0,
                "sample_size": int(item.get("sample_size") or 0),
                "scan_scope": str(item.get("scan_scope") or "sample"),
                "sample_rows": sample_rows,
                "description": f"表「{table}」发现 {count} 条重复记录"
                + (f"，样例行：{_format_sample_rows(sample_rows)}。" if sample_rows else "。"),
                "cause": "上游缺少唯一键约束，或导入过程重复写入同一业务记录。",
                "impact": "重复记录会导致统计结果膨胀、对象重复建模、同步后目标系统产生重复业务对象。",
                "recommendation": f"请在本体建模中确认「{table}」的业务唯一键，再在映射或同步前决定重复记录的处理方式。",
            })
    return issues[:80]


def _merge_semantic_issues_with_profile_facts(
    profile_issues: Iterable[Any],
    semantic_issues: Iterable[Any],
) -> List[Dict[str, Any]]:
    """Attach identity-conflict narration to one authoritative profile fact."""

    merged = [dict(item) for item in profile_issues if isinstance(item, Mapping)]
    for raw_semantic in semantic_issues:
        if not isinstance(raw_semantic, Mapping):
            continue
        semantic = dict(raw_semantic)
        kind = _quality_issue_kind(semantic)
        if kind in {
            "value_pattern",
            "value_pattern_violation",
            "temporal_consistency",
            "temporal_order_violation",
        }:
            semantic_key = _quality_issue_evidence_key(semantic)
            matching_indexes = [
                index
                for index, issue in enumerate(merged)
                if semantic_key is not None
                and _quality_issue_evidence_key(issue) == semantic_key
            ]
            if len(matching_indexes) != 1:
                continue
            narrative = str(
                semantic.get("detail")
                or semantic.get("description")
                or semantic.get("issue")
                or ""
            ).strip()
            if narrative:
                merged[matching_indexes[0]]["semantic_detail"] = narrative
            continue
        if kind != "identity_conflict":
            merged.append(semantic)
            continue

        dimension = str(semantic.get("dimension") or "").strip().casefold()
        table_name = _resolve_quality_issue_table_name(semantic).casefold()
        field_name = _resolve_quality_issue_field_name(semantic).casefold()
        candidate_indexes = []
        for index, issue in enumerate(merged):
            if _quality_issue_kind(issue) != kind:
                continue
            if dimension and str(issue.get("dimension") or "").strip().casefold() != dimension:
                continue
            if table_name and _resolve_quality_issue_table_name(issue).casefold() != table_name:
                continue
            if field_name and _resolve_quality_issue_field_name(issue).casefold() != field_name:
                continue
            candidate_indexes.append(index)

        if len(candidate_indexes) != 1:
            merged.append(semantic)
            continue

        index = candidate_indexes[0]
        narrative = str(
            semantic.get("detail")
            or semantic.get("description")
            or semantic.get("issue")
            or ""
        ).strip()
        if narrative:
            merged[index]["semantic_detail"] = narrative
    return merged


def _collect_metric_payloads(payload: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    collected: List[Mapping[str, Any]] = []

    def collect(candidate: Any) -> None:
        if not isinstance(candidate, Mapping):
            return
        collected.append(candidate)
        for key in QUALITY_DIMENSIONS:
            if isinstance(candidate.get(key), Mapping):
                collected.append(candidate[key])

    for candidate in _iter_quality_profile_payloads(payload):
        collect(candidate)
    return collected


def _severity_from_percentage(percentage: float) -> str:
    if percentage >= 30:
        return "critical"
    if percentage >= 10:
        return "high"
    return "medium"


def _format_sample_rows(sample_rows: Iterable[Any]) -> str:
    return "、".join(str(row) for row in list(sample_rows or [])[:5])


def _normalize_quality_issues(raw_issues: Iterable[Any]) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for raw_issue in raw_issues or []:
        if isinstance(raw_issue, Mapping):
            if not _quality_issue_is_reportable(raw_issue):
                continue
            issue = dict(raw_issue)
            description = str(
                issue.get("description")
                or issue.get("issue")
                or issue.get("issue_type")
                or issue.get("issue_kind")
                or ""
            ).strip()
            dimension = _normalize_quality_issue_dimension(
                issue.get("dimension"),
                description,
            )
            severity = str(issue.get("severity") or "").strip() or _infer_issue_severity(description)
            table_name = _resolve_quality_issue_table_name(issue)
            field_name = _resolve_quality_issue_field_name(issue)
            scan_scope = _resolve_quality_issue_scan_scope(issue)
            sample_size = _coerce_positive_int(
                issue.get("sample_size")
                or issue.get("sample_count")
                or issue.get("total_rows")
                or issue.get("row_count")
            )
            issue["dimension"] = dimension
            issue["severity"] = severity
            issue["table"] = table_name
            issue["column"] = field_name
            issue["table_name"] = table_name
            issue["field_name"] = field_name
            issue["issue_scope"] = "field" if field_name else "table" if table_name else "datasource"
            issue["scan_scope"] = scan_scope
            if sample_size:
                issue["sample_size"] = sample_size
            issue["scope_note"] = _quality_issue_scope_note(scan_scope, sample_size)
            issue["affected_count"] = int(issue.get("affected_count") or 0)
            affected_percentage = float(issue.get("affected_percentage") or 0.0)
            affected_rows = _coerce_positive_int(issue.get("affected_row_count"))
            if affected_percentage <= 0 and sample_size > 0:
                affected_total = affected_rows or issue["affected_count"]
                if affected_total > 0:
                    affected_percentage = round(
                        min(affected_total, sample_size) / sample_size * 100,
                        1,
                    )
            issue["affected_percentage"] = affected_percentage
            issue["description"] = _localize_issue_description(
                description,
                dimension,
                issue,
            )
            issue["cause"] = _localize_issue_cause(
                str(issue.get("cause") or "").strip(),
                dimension,
            )
            issue["impact"] = _localize_issue_impact(
                str(issue.get("impact") or "").strip(),
                dimension,
            )
            issue["recommendation"] = _localize_issue_recommendation(
                str(issue.get("recommendation") or "").strip(),
                dimension,
                issue,
            )
            issue_kind = _quality_issue_kind(issue)
            if issue_kind:
                issue["issue_kind"] = issue_kind
            normalized.append(issue)
            continue

        description = str(raw_issue or "").strip()
        if not description:
            continue
        if not _quality_issue_is_reportable({"description": description}):
            continue
        dimension = _infer_issue_dimension(description)
        normalized.append(
            {
                "dimension": dimension,
                "severity": _infer_issue_severity(description),
                "description": description,
                "table": "",
                "column": "",
                "table_name": "",
                "field_name": "",
                "issue_scope": "datasource",
                "scan_scope": "unknown",
                "scope_note": "当前问题未包含行数范围，建议回到数据源评估报告确认检查口径。",
                "affected_count": 0,
                "affected_percentage": 0.0,
                "cause": _dimension_default_cause(dimension),
                "impact": _dimension_default_impact(dimension),
                "recommendation": _dimension_default_recommendation(dimension),
            }
        )
    # Agent narratives and deterministic profiles can describe the same fact.
    # Merge them before persistence/display so a report contains one actionable
    # item with the strongest available scope and counts.
    merged: dict[tuple[str, str, str, str], Dict[str, Any]] = {}
    scope_rank = {"unknown": 0, "sample": 1, "full": 2}
    for issue in normalized:
        issue_kind = _quality_issue_family(issue) or str(
            issue.get("description") or issue.get("issue") or ""
        ).strip().casefold()
        key = (
            str(issue.get("dimension") or "").strip().casefold(),
            str(issue.get("table_name") or issue.get("table") or "").strip().casefold(),
            str(issue.get("field_name") or issue.get("column") or "").strip().casefold(),
            issue_kind,
        )
        existing = merged.get(key)
        if existing is None:
            merged[key] = issue
            continue
        existing_scope = str(existing.get("scan_scope") or "unknown").strip().casefold()
        incoming_scope = str(issue.get("scan_scope") or "unknown").strip().casefold()
        if scope_rank.get(incoming_scope, 0) > scope_rank.get(existing_scope, 0):
            preferred, secondary = issue, existing
        elif scope_rank.get(incoming_scope, 0) < scope_rank.get(existing_scope, 0):
            preferred, secondary = existing, issue
        else:
            # Deterministic records normally carry counts/sample size; prefer the
            # record with more measured coverage and retain the other narrative.
            preferred, secondary = (
                (issue, existing)
                if (
                    int(issue.get("sample_size") or 0),
                    int(issue.get("affected_count") or 0),
                    len(str(issue.get("description") or "")),
                )
                > (
                    int(existing.get("sample_size") or 0),
                    int(existing.get("affected_count") or 0),
                    len(str(existing.get("description") or "")),
                )
                else (existing, issue)
            )
        for numeric_key in ("sample_size", "affected_count", "affected_row_count"):
            if numeric_key in secondary:
                preferred[numeric_key] = max(
                    int(preferred.get(numeric_key) or 0),
                    int(secondary.get(numeric_key) or 0),
                )
        preferred["affected_percentage"] = max(
            float(preferred.get("affected_percentage") or 0.0),
            float(secondary.get("affected_percentage") or 0.0),
        )
        sample_rows = list(preferred.get("sample_rows") or [])
        for row in secondary.get("sample_rows") or []:
            if row not in sample_rows:
                sample_rows.append(row)
        if sample_rows:
            preferred["sample_rows"] = sample_rows[:10]
        if len(str(secondary.get("description") or "")) > len(
            str(preferred.get("description") or "")
        ):
            preferred["description"] = secondary["description"]
        for field in ("cause", "impact", "recommendation", "scope_note"):
            if not str(preferred.get(field) or "").strip() and str(
                secondary.get(field) or ""
            ).strip():
                preferred[field] = secondary[field]
        merged[key] = preferred
    return list(merged.values())


def _resolve_quality_issue_table_name(issue: Mapping[str, Any]) -> str:
    return str(
        issue.get("table_name")
        or issue.get("tableName")
        or issue.get("table")
        or issue.get("source_table")
        or issue.get("sourceTable")
        or issue.get("table_ref")
        or ""
    ).strip()


def _resolve_quality_issue_field_name(issue: Mapping[str, Any]) -> str:
    return str(
        issue.get("field_name")
        or issue.get("fieldName")
        or issue.get("field")
        or issue.get("column_name")
        or issue.get("columnName")
        or issue.get("column")
        or issue.get("source_field")
        or issue.get("sourceField")
        or ""
    ).strip()


def _resolve_quality_issue_scan_scope(issue: Mapping[str, Any]) -> str:
    raw_scope = str(
        issue.get("scan_scope")
        or issue.get("scope")
        or issue.get("data_scope")
        or issue.get("sample_scope")
        or ""
    ).strip().lower()
    if raw_scope in {"full", "full_scan", "all", "all_rows", "全量"} or issue.get("is_full_scan") is True:
        return "full"
    if raw_scope in {"sample", "sampled", "sampling", "抽样"}:
        return "sample"
    if any(issue.get(key) not in (None, "", 0, []) for key in ("sample_size", "sample_count", "sample_rows")):
        return "sample"
    return "unknown"


def _coerce_positive_int(value: Any) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(number, 0)


def _quality_issue_scope_note(scan_scope: str, sample_size: int = 0) -> str:
    if scan_scope == "full":
        return "全量检查：该问题来自当前可访问数据范围的全量扫描。"
    if scan_scope == "sample":
        size_text = f"{sample_size} 行" if sample_size else "系统保留的样本范围"
        return f"抽样检查：该问题来自本次样本 {size_text}，用于建模风险提示，不等同于全量质量审计。"
    return "检查范围未明确：建议重新执行质量评估并确认是抽样检查还是全量检查。"


def _infer_issue_dimension(description: str) -> str:
    text = str(description or "").lower()
    if any(token in text for token in ("完整", "缺失", "空值", "null", "missing", "completeness")):
        return "completeness"
    if any(token in text for token in ("准确", "格式", "异常值", "accuracy")):
        return "accuracy"
    if any(token in text for token in ("一致", "关联", "外键", "consistency")):
        return "consistency"
    if any(token in text for token in ("唯一", "重复", "duplicate", "uniqueness")):
        return "uniqueness"
    if any(token in text for token in ("有效", "校验", "验证", "validity", "invalid")):
        return "validity"
    if any(token in text for token in ("可识别", "稳定标识", "主键", "业务键", "identifiability")):
        return "identifiability"
    return "quality"


def _infer_issue_severity(description: str) -> str:
    text = str(description or "").lower()
    if any(token in text for token in ("严重", "critical")):
        return "critical"
    if any(token in text for token in ("高风险", "high", "低于阈值")):
        return "high"
    if any(token in text for token in ("中", "medium")):
        return "medium"
    return "medium"


def _dimension_default_description(dimension: str) -> str:
    return {
        "completeness": "发现字段存在缺失值。",
        "accuracy": "存在准确性问题。",
        "consistency": "存在一致性问题。",
        "uniqueness": "存在唯一性问题。",
        "validity": "存在有效性问题。",
        "identifiability": "存在可识别性问题。",
    }.get(dimension, "当前依据显示存在需要确认的数据问题。")


def _normalize_quality_issue_dimension(value: Any, description: str = "") -> str:
    raw = str(value or "").strip()
    key = re.sub(r"[\s\-]+", "_", raw.casefold())
    normalized = DIMENSION_ALIASES.get(key)
    if normalized:
        return normalized
    inferred = _infer_issue_dimension(description)
    if inferred in QUALITY_DIMENSIONS:
        return inferred
    return raw or "quality"


def _quality_issue_text_is_internal(text: str, dimension: str) -> bool:
    key = re.sub(r"[\s\-]+", "_", str(text or "").strip().casefold())
    return key in {
        dimension.casefold(),
        "completeness",
        "accuracy",
        "consistency",
        "uniqueness",
        "validity",
        "identifiability",
        "null_values",
        "missing_values",
        "invalid_values",
        "duplicate_values",
        "identity_conflict",
        "完整性",
        "准确性",
        "一致性",
        "唯一性",
        "有效性",
        "可识别性",
    }


def _quality_issue_evidence_description(
    dimension: str,
    issue: Mapping[str, Any] | None,
) -> str:
    issue = issue or {}
    table = _resolve_quality_issue_table_name(issue)
    field = _resolve_quality_issue_field_name(issue)
    location = ""
    if table and field:
        location = f"表「{table}」字段「{field}」"
    elif table:
        location = f"表「{table}」"
    count = _coerce_positive_int(issue.get("affected_count") or issue.get("affected_row_count"))
    try:
        percentage = float(issue.get("affected_percentage") or 0.0)
    except (TypeError, ValueError):
        percentage = 0.0

    if dimension == "completeness":
        if count:
            return f"{location or '当前数据'}发现 {count} 条缺失值。"
        if percentage > 0:
            return f"{location or '当前数据'}发现约 {percentage:g}% 的记录缺少取值。"
        if issue.get("sample_rows") or issue.get("sample_values"):
            return f"{location or '当前数据'}发现缺失值，报告列出了样例记录供确认。"
    elif dimension == "validity" and (count or percentage > 0):
        if count:
            return f"{location or '当前数据'}发现 {count} 条取值未通过格式或值域检查。"
        return f"{location or '当前数据'}约有 {percentage:g}% 的取值未通过格式或值域检查。"
    elif dimension == "uniqueness" and (count or issue.get("duplicate_groups")):
        return f"{location or '当前数据'}发现重复记录或重复业务键。"
    elif dimension == "identifiability" and (
        count or issue.get("conflict_examples") or issue.get("evidence")
    ):
        return f"{location or '当前数据'}发现身份识别存在冲突或不稳定。"
    return _dimension_default_description(dimension)


def _localize_issue_description(
    description: str,
    dimension: str,
    issue: Mapping[str, Any] | None = None,
) -> str:
    text = str(description or "").strip()
    if (
        not text
        or _quality_issue_text_is_internal(text, dimension)
        or "score is below threshold" in text.casefold()
        or text.casefold().startswith("review source data")
    ):
        return _quality_issue_evidence_description(dimension, issue)
    return text


def _localize_issue_cause(cause: str, dimension: str) -> str:
    text = str(cause or "").strip()
    if not text or "源数据规则不完整" in text or text.casefold().startswith("source data"):
        return _dimension_default_cause(dimension)
    return text


def _localize_issue_impact(impact: str, dimension: str) -> str:
    text = str(impact or "").strip()
    if not text or "会降低数据治理链路" in text or text.casefold().startswith("this may reduce"):
        return _dimension_default_impact(dimension)
    return text


def _localize_issue_recommendation(
    recommendation: str,
    dimension: str,
    issue: Mapping[str, Any] | None = None,
) -> str:
    text = str(recommendation or "").strip()
    if (
        not text
        or text.casefold().startswith("review source data")
        or "请根据质量报告中的定位" in text
    ):
        if dimension == "completeness" and issue:
            table = _resolve_quality_issue_table_name(issue)
            field = _resolve_quality_issue_field_name(issue)
            location = f"「{table}.{field}」" if table and field else "该字段"
            return (
                f"请在当前治理工作台确认{location}是否承担对象身份、关系或必填属性："
                "如果需要，调整本体建模或映射规则后重新检查；如果业务允许为空，则无需处理。"
            )
        return _dimension_default_recommendation(dimension)
    if "before ontology modeling" in text:
        return "请在后续建模和同步前保留质量监控，并对新增问题设置告警或复核规则。"
    return text


def _dimension_label(dimension: str) -> str:
    return {
        "completeness": "完整性",
        "accuracy": "准确性",
        "consistency": "一致性",
        "uniqueness": "唯一性",
        "validity": "有效性",
        "identifiability": "可识别性",
    }.get(dimension, "数据质量")


def _dimension_default_cause(dimension: str) -> str:
    return {
        "completeness": "该字段在部分记录中为空；当前依据还不能判断空值是业务允许的可选项，还是需要补齐的必填值。",
        "accuracy": "字段取值与业务规则不一致，可能存在格式、枚举、金额或日期口径偏差。",
        "consistency": "跨表主外键、状态流转或枚举定义没有统一约束。",
        "uniqueness": "源表缺少唯一键约束，或导入链路重复写入业务记录。",
        "validity": "字段类型、格式或值域校验不足，导致部分值不能按当前 Schema 正常解释。",
        "identifiability": "源结构未声明主键，或候选业务键存在空值、重复值。",
    }.get(dimension, "当前依据显示存在需要确认的数据问题，但还不能判断具体业务原因。")


def _dimension_default_impact(dimension: str) -> str:
    return {
        "completeness": "如果该字段用于关联业务记录，空值会使相应记录无法建立关联；如果该字段本来就是可选项，则不需要处理。",
        "accuracy": "不准确的取值会误导 AI 语义判断，也可能造成映射和同步结果错误。",
        "consistency": "不一致会导致跨表关系推断不稳定，后续同步和指标计算口径不统一。",
        "uniqueness": "重复记录会造成对象重复、统计膨胀和目标系统重复写入。",
        "validity": "无效值可能导致预览、转换、映射或目标库写入失败。",
        "identifiability": "记录无法稳定识别会影响对象去重、映射关联和同步幂等性。",
    }.get(dimension, "如果该问题涉及建模或关联，可能影响后续治理结果；当前报告只呈现已确认的影响。")


def _dimension_default_recommendation(dimension: str) -> str:
    return {
        "completeness": "请在当前治理工作台确认缺失字段是否作为对象身份、关系或必填属性使用；仅对确实需要的字段补充处理。",
        "accuracy": "请在字段语义或映射规则中确认取值口径，并对确实不符合口径的值设置处理。",
        "consistency": "请在本体建模或字段映射中确认跨表关联字段和状态口径，再重新检查。",
        "uniqueness": "请在本体建模中确认业务唯一键，再在映射或同步前决定重复记录的处理方式。",
        "validity": "请在字段语义或映射规则中确认类型和值域；符合业务含义的表示无需修改。",
        "identifiability": "请在本体建模中确认每张表的主键或业务键，并保持后续对象身份使用一致。",
    }.get(dimension, "请根据报告中的表、字段和样例确认是否需要在本体或映射中处理；没有依据支持的字段不需要额外处理。")


def _build_metric_recommendations(issues: Iterable[Mapping[str, Any]]) -> List[str]:
    recommendations: List[str] = []
    for issue in issues or []:
        if isinstance(issue, Mapping):
            _append_unique_text(recommendations, issue.get("recommendation"))
    return recommendations


def _build_evidence_gap_recommendations(
    *,
    unassessed_dimensions: Iterable[Any],
    profiles: Mapping[str, Any] | None,
) -> list[str]:
    """Turn missing assessment evidence into explicit governance next steps."""

    unresolved = {
        str(item or "").strip()
        for item in unassessed_dimensions or []
        if str(item or "").strip()
    }
    source_profiles = profiles if isinstance(profiles, Mapping) else {}
    recommendations: list[str] = []
    if "completeness" in unresolved:
        _append_unique_text(
            recommendations,
            "确认每张表的必填字段、主键和业务身份字段；只有明确必填的字段才会进入完整性评分。",
        )
    if "accuracy" in unresolved:
        _append_unique_text(
            recommendations,
            "补充业务规则、权威参考表或跨源对账口径后重新评估准确性；类型和格式通过不能代表业务值准确。",
        )
    if "consistency" in unresolved:
        _append_unique_text(
            recommendations,
            "确认跨字段、跨表、主外键、业务粒度和状态流转约束后重新评估一致性。",
        )
    if "identifiability" in unresolved:
        identity = source_profiles.get("identifiability")
        identity = identity if isinstance(identity, Mapping) else {}
        table_count = int(identity.get("table_count") or 0)
        unverified_count = int(identity.get("tables_without_stable_key") or 0)
        scope = (
            f"{unverified_count}/{table_count} 张表"
            if table_count > 0
            else "未取得身份依据的表"
        )
        _append_unique_text(
            recommendations,
            f"为 {scope} 确认主键或业务键，并通过全量非空和重复检查验证；整行不重复不等于业务记录可稳定识别。",
        )
    if "uniqueness" in unresolved:
        _append_unique_text(
            recommendations,
            "补充可验证的主键或业务键后执行候选键重复检查；仅检查整行重复不足以证明业务记录唯一。",
        )
    if "validity" in unresolved:
        _append_unique_text(
            recommendations,
            "补充字段类型、格式、枚举、范围或日期约束后重新评估有效性。",
        )
    return recommendations


def _with_evidence_gap_summary(
    summary: str,
    *,
    unassessed_dimensions: Iterable[Any],
) -> str:
    labels = [
        _dimension_label(str(item))
        for item in unassessed_dimensions or []
        if str(item or "").strip()
    ]
    if not labels:
        return summary
    prefix = str(summary or "").strip() or "本次未发现已确认的源数据问题。"
    return (
        f"{prefix} 但{ '、'.join(labels) }尚未取得权威评估依据，"
        "不能给出整体质量结论。"
    )


def _extract_semantic_diagnosis(payload: Mapping[str, Any]) -> Dict[str, Any]:
    candidate = payload.get("semantic_diagnosis")
    if hasattr(candidate, "data"):
        candidate = getattr(candidate, "data")
    if not isinstance(candidate, Mapping):
        return {}
    return dict(candidate)


async def _load_quality_issue_context(db: AsyncSession, datasource_id: Any) -> Dict[str, Any]:
    if not datasource_id:
        return {"tables": {}, "scan_scope": "unknown"}
    schema_by_table = await _load_schema_metadata(db, datasource_id)
    rows_by_table, scan_scope = await _load_quality_rows(db, datasource_id)
    tables: Dict[str, Dict[str, Any]] = {}
    for table_name, schema in schema_by_table.items():
        row_count = int(schema.get("row_count") or 0)
        persisted_count = len(rows_by_table.get(table_name, []))
        table_scope = "full" if row_count > 0 and persisted_count >= row_count else scan_scope
        tables[table_name] = {
            "columns": [
                str(column.get("name") or "").strip()
                for column in schema.get("columns") or []
                if isinstance(column, Mapping) and str(column.get("name") or "").strip()
            ],
            "row_count": row_count,
            "persisted_row_count": persisted_count,
            "scan_scope": table_scope,
        }
    return {"tables": tables, "scan_scope": scan_scope}


def _extract_semantic_issues(
    semantic_diagnosis: Mapping[str, Any],
    *,
    issue_context: Mapping[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    raw_issues = semantic_diagnosis.get("issues")
    if not isinstance(raw_issues, list):
        return []

    issues: List[Dict[str, Any]] = []
    for raw_issue in raw_issues:
        if isinstance(raw_issue, Mapping) and _quality_issue_is_user_actionable(raw_issue):
            expanded = _expand_semantic_issue_by_location(
                dict(raw_issue),
                issue_context=issue_context or {},
            )
            issues.extend(item for item in expanded if _quality_issue_is_reportable(item))
    return issues


def _expand_semantic_issue_by_location(
    issue: Dict[str, Any],
    *,
    issue_context: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    if _resolve_quality_issue_table_name(issue) and _resolve_quality_issue_field_name(issue):
        return [issue]

    description = str(issue.get("description") or issue.get("issue") or "").strip()
    table_name, field_names = _infer_table_fields_from_issue_description(description, issue_context)
    if not table_name or not field_names:
        return [issue]

    table_context = ((issue_context.get("tables") or {}) if isinstance(issue_context, Mapping) else {}).get(table_name) or {}
    row_count = int(table_context.get("row_count") or 0)
    affected_count = _infer_affected_count_from_issue_description(description) or int(issue.get("affected_count") or 0)
    affected_percentage = _infer_affected_percentage_from_issue_description(description)
    if affected_count <= 0 and ("全字段" in description or "100%" in description) and row_count > 0:
        affected_count = row_count
    if affected_percentage is None and affected_count > 0 and row_count > 0:
        affected_percentage = round(affected_count / row_count * 100, 1)

    scan_scope = str(table_context.get("scan_scope") or issue_context.get("scan_scope") or "unknown")
    expanded: List[Dict[str, Any]] = []
    for field_name in field_names:
        item = dict(issue)
        item.update(
            {
                "table": table_name,
                "table_name": table_name,
                "column": field_name,
                "field_name": field_name,
                "affected_count": affected_count,
                "affected_percentage": float(affected_percentage if affected_percentage is not None else item.get("affected_percentage") or 0.0),
                "scan_scope": scan_scope,
            }
        )
        if row_count > 0:
            item.setdefault("sample_size", row_count)
            item.setdefault("total_rows", row_count)
        if not item.get("recommendation"):
            item["recommendation"] = f"请检查「{table_name}.{field_name}」的来源计算或接入清洗规则，确认该字段是否应回填或从后续规则派生。"
        expanded.append(item)
    return expanded


def _infer_table_fields_from_issue_description(
    description: str,
    issue_context: Mapping[str, Any],
) -> Tuple[str, List[str]]:
    tables = (issue_context.get("tables") or {}) if isinstance(issue_context, Mapping) else {}
    for table_name, table_context in tables.items():
        if not table_name or f"{table_name}表" not in description:
            continue
        columns = [
            str(column or "").strip()
            for column in (table_context.get("columns") or [])
            if str(column or "").strip()
        ]
        fields = [column for column in columns if column in description]
        if fields:
            return str(table_name), fields

    match = re.search(r"(?P<table>[A-Za-z_][A-Za-z0-9_]*)表(?P<fields>[^，。；;（）()]+)", description)
    if not match:
        return "", []
    raw_fields = match.group("fields")
    raw_fields = re.split(r"全字段|字段|为空|缺失|异常|不符合|存在", raw_fields, maxsplit=1)[0]
    fields = [
        item.strip()
        for item in re.split(r"[、,，/]|和|及", raw_fields)
        if item.strip()
    ]
    return match.group("table"), fields


def _infer_affected_count_from_issue_description(description: str) -> int:
    match = re.search(r"(\d+)\s*行", description)
    if not match:
        return 0
    return _coerce_positive_int(match.group(1))


def _infer_affected_percentage_from_issue_description(description: str) -> float | None:
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", description)
    if not match:
        return None
    try:
        return round(float(match.group(1)), 1)
    except ValueError:
        return None


def _append_semantic_recommendations(
    recommendations: List[str],
    semantic_diagnosis: Mapping[str, Any],
) -> None:
    raw_recommendations = semantic_diagnosis.get("recommendations")
    if isinstance(raw_recommendations, list):
        for item in raw_recommendations:
            if _quality_recommendation_is_user_actionable(item):
                _append_unique_text(recommendations, item)
    else:
        if _quality_recommendation_is_user_actionable(raw_recommendations):
            _append_unique_text(recommendations, raw_recommendations)

    for item in semantic_diagnosis.get("priority_fixes") or []:
        if _quality_recommendation_is_user_actionable(item):
            _append_unique_text(recommendations, item)


def _quality_recommendation_is_user_actionable(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    return not any(
        marker in text
        for marker in (
            "业务合理",
            "无需处理",
            "不需要处理",
            "已通过",
            "均唯一非空",
            "引用完整性100%",
            "引用完整性 100%",
            "状态分布",
            "订单状态分布",
        )
    )


def _build_user_quality_summary(issues: Iterable[Mapping[str, Any]]) -> str:
    issue_list = [item for item in issues if isinstance(item, Mapping)]
    if not issue_list:
        return "本次评估未发现需要用户处理的明确问题。"
    return f"本次评估确认 {len(issue_list)} 项需要处理或确认的问题，已按表和字段列出。"


def _build_user_quality_impact(issues: Iterable[Mapping[str, Any]]) -> str:
    dimensions = {
        _dimension_label(str(item.get("dimension") or "").strip())
        for item in issues
        if isinstance(item, Mapping) and item.get("dimension")
    }
    if not dimensions:
        return "当前没有已确认的源数据问题。"
    dimension_text = "、".join(sorted(dimensions))
    return f"这些问题可能影响后续对象识别、关联或数据发布；请按明细在本体建模或映射页面处理。涉及维度：{dimension_text}。"


def _quality_level_from_score(score: float | None) -> str:
    if score is None:
        return "unknown"
    if score >= 90:
        return "excellent"
    if score >= 80:
        return "good"
    if score >= 60:
        return "acceptable"
    return "poor"


def _normalize_quality_investigations(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _relationship_join_pairs(value: Any) -> List[Tuple[str, str, str, str]]:
    items = value if isinstance(value, list) else [value]
    if isinstance(value, str):
        items = [
            part.strip()
            for part in re.split(r"\s+AND\s+", value, flags=re.IGNORECASE)
            if part.strip()
        ]
    pairs: List[Tuple[str, str, str, str]] = []
    for item in items:
        if isinstance(item, str):
            match = re.fullmatch(
                r"\s*([A-Za-z_][\w]*)\.([A-Za-z_][\w]*)\s*=\s*"
                r"([A-Za-z_][\w]*)\.([A-Za-z_][\w]*)\s*",
                item,
            )
            if match:
                pairs.append(tuple(match.groups()))
            continue
        if not isinstance(item, Mapping):
            continue
        operator = str(item.get("operator") or "field_eq").strip().lower()
        if operator not in {"field_eq", "eq", "equals"}:
            continue
        left_table = str(item.get("from_table") or item.get("left_table") or "").strip()
        left_field = str(item.get("from_field") or item.get("left_field") or "").strip()
        right_table = str(item.get("to_table") or item.get("right_table") or "").strip()
        right_field = str(item.get("to_field") or item.get("right_field") or "").strip()
        if all((left_table, left_field, right_table, right_field)):
            pairs.append((left_table, left_field, right_table, right_field))
    return list(dict.fromkeys(pairs))


def _build_relationship_investigations(
    relationships: Iterable[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Build deterministic checks from persisted relationship materialization rules.

    The Harness may still add more targeted checks. These generated checks make
    sure a saved executable relationship is examined during quality profiling
    even when the model did not explicitly repeat the investigation payload.
    """

    investigations: List[Dict[str, Any]] = []
    for raw in relationships:
        if not isinstance(raw, Mapping):
            continue
        rule = raw.get("relationship_rule")
        if not isinstance(rule, Mapping):
            continue
        relationship_key = str(raw.get("relationship_key") or "").strip()
        if not relationship_key:
            continue
        driver_table = str(
            (rule.get("materialization_driver") or {}).get("table")
            if isinstance(rule.get("materialization_driver"), Mapping)
            else ""
        ).strip()
        join_pairs = _relationship_join_pairs(
            rule.get("join_condition")
        )
        # 2026-09-17：原先这里还会派生一条 `relationship_materialization`（把连接链上各表数据
        # 拉进平台做行集 join）。该调查已停役——它要回答的问题在执行面由 data-sync 的数据面
        # 桥接查询回答（读真实数据、SQL 下推），而平台侧只读受控样本、结论偏悲观；三条执行路径
        # 都故意没实现它。文件源缺跨表检查的真实缺口另立需求（见 docs/lessons/decisions.md）。
        # 现在每条关系派生的是**逐连接对**的 referential_integrity + join_cardinality。
        for left_table, left_field, right_table, right_field in join_pairs:
            if driver_table == right_table and driver_table != left_table:
                from_table, from_fields = right_table, [right_field]
                to_table, to_fields = left_table, [left_field]
            else:
                from_table, from_fields = left_table, [left_field]
                to_table, to_fields = right_table, [right_field]
            common = {
                "relationship_key": relationship_key,
                "from_table": from_table,
                "from_fields": from_fields,
                "to_table": to_table,
                "to_fields": to_fields,
                "relationship_rule": dict(rule),
                "source": "saved_ontology_relationship",
                "expected_cardinality": str(raw.get("cardinality") or "").strip() or None,
                "required": bool(rule.get("required"))
                or str(rule.get("null_handling") or "").strip().lower()
                in {"fail", "block", "error", "required"},
            }
            investigations.extend([
                {"kind": "referential_integrity", **common},
                {"kind": "join_cardinality", **common},
            ])
    return investigations


def _merge_quality_investigations(
    explicit_investigations: Iterable[Mapping[str, Any]],
    generated_investigations: Iterable[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    explicit = [dict(item) for item in explicit_investigations if isinstance(item, Mapping)]
    generated = [dict(item) for item in generated_investigations if isinstance(item, Mapping)]

    def companion_signature(item: Mapping[str, Any]) -> tuple[Any, ...] | None:
        kind = str(item.get("kind") or "").strip()
        if kind not in {"referential_integrity", "join_cardinality"}:
            return None
        return (
            kind,
            str(item.get("from_table") or "").strip(),
            tuple(str(value).strip() for value in (item.get("from_fields") or [])),
            str(item.get("to_table") or "").strip(),
            tuple(str(value).strip() for value in (item.get("to_fields") or [])),
        )

    governed_signatures = {
        signature
        for item in generated
        if (signature := companion_signature(item)) is not None
    }
    candidates = [
        item
        for item in explicit
        if companion_signature(item) not in governed_signatures
    ]
    candidates.extend(generated)

    merged: List[Dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for item in candidates:
        kind = str(item.get("kind") or "").strip()
        key = (
            kind,
            str(item.get("relationship_key") or "").strip(),
            str(item.get("table_name") or "").strip(),
            str(item.get("field_name") or "").strip(),
            tuple(str(value).strip() for value in (item.get("key_fields") or [])),
            tuple(str(value).strip() for value in (item.get("determinant_fields") or [])),
            tuple(str(value).strip() for value in (item.get("dependent_fields") or [])),
            str(item.get("business_object") or "").strip(),
            str(item.get("from_table") or "").strip(),
            tuple(str(value).strip() for value in (item.get("from_fields") or [])),
            json.dumps(item.get("from_filters") or [], sort_keys=True, ensure_ascii=False, default=str),
            str(item.get("to_table") or "").strip(),
            tuple(str(value).strip() for value in (item.get("to_fields") or [])),
            json.dumps(item.get("to_filters") or [], sort_keys=True, ensure_ascii=False, default=str),
            str(item.get("expected_cardinality") or "").strip(),
            str(item.get("start_field") or "").strip(),
            str(item.get("end_field") or "").strip(),
            str(item.get("pattern") or "").strip(),
            json.dumps(
                item.get("expectation_evidence") or {},
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            ),
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


async def _load_saved_relationship_investigations(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: Any = None,
) -> List[Dict[str, Any]]:
    from app.models import OntologyRelationship

    query = sa_select(OntologyRelationship).where(
        OntologyRelationship.project_id == int(project_id)
    )
    if ontology_id:
        query = query.where(OntologyRelationship.ontology_id == int(ontology_id))
    query = query.order_by(OntologyRelationship.id.desc())
    rows = (await db.execute(query)).scalars().all()
    seen: set[str] = set()
    selected: List[Dict[str, Any]] = []
    for relationship in rows:
        relationship_key = str(relationship.relationship_key or "").strip()
        if not relationship_key or relationship_key in seen:
            continue
        seen.add(relationship_key)
        selected.append({
            "relationship_key": relationship_key,
            "cardinality": relationship.cardinality,
            "relationship_rule": relationship.relationship_rule or {},
        })
    return _build_relationship_investigations(selected)


def _not_checked_investigation_result(
    investigations: Iterable[Mapping[str, Any]],
    *,
    evidence_gap: str,
) -> Dict[str, Any]:
    from services.data_quality_investigations import (
        INVESTIGATION_CONTRACT,
        _with_investigation_context,
    )

    items = [
        _with_investigation_context({
            "kind": str(item.get("kind") or "unknown"),
            "status": "not_checked",
            "scan_scope": "unknown",
            "evidence_gap": evidence_gap,
        }, item)
        for item in investigations
    ]
    return {
        "contract": INVESTIGATION_CONTRACT,
        "execution_mode": "unavailable",
        "scan_scope": "unknown",
        "requested_count": len(items),
        "checked_count": 0,
        "not_checked_count": len(items),
        "invalid_count": 0,
        "items": items,
        "issues": [],
        "investigation_issues": [],
    }


_ROW_STATE_NOT_DELETED = "(row_state IS NULL OR row_state <> 'deleted')"


def _sql_json_text(field: str) -> str:
    """JSON 字段提取表达式：row_data->>'字段名'（字段名单引号转义，防注入）。"""
    escaped = str(field).replace("'", "''")
    return f"row_data->>'{escaped}'"


async def _sql_duplicate_groups(
    db: AsyncSession,
    datasource_id: int,
    table_name: str,
    *,
    fields: List[str],
    exact_row: bool = False,
    locator_limit: int = 100,
) -> Dict[str, Any]:
    """在 PostgreSQL 上对 datasource_rows 做分组去重（替代 SQLite spill）。

    exact_row=True 时按整行 JSON 文本去重；否则按 fields 组合键去重（空键行不计入重复）。
    """
    from sqlalchemy import text as sa_text

    bounded_limit = max(0, min(int(locator_limit), 1000))
    if exact_row or not fields:
        group_expr = "row_data::text"
        key_select = "row_data::text AS group_key"
        non_null_clause = ""
    else:
        parts = [_sql_json_text(field) for field in fields]
        group_expr = ", ".join(parts)
        key_select = ", ".join(f"{parts[index]} AS k{index}" for index in range(len(parts)))
        non_null_clause = " AND " + " AND ".join(
            f"({part} IS NOT NULL AND {part} <> '')" for part in parts
        )
    duplicate_rows_expr = "SUM(row_count - 1)" if exact_row else "SUM(row_count)"
    aggregate_sql = sa_text(
        f"""
        SELECT COUNT(*) AS duplicate_group_count,
               COALESCE({duplicate_rows_expr}, 0) AS duplicate_row_count
        FROM (
            SELECT {group_expr}, COUNT(*) AS row_count
            FROM datasource_rows
            WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}
              {non_null_clause}
            GROUP BY {group_expr}
            HAVING COUNT(*) > 1
        ) dup
        """
    )
    aggregate = (await db.execute(aggregate_sql, {"ds": int(datasource_id), "tbl": str(table_name)})).first()
    duplicate_groups = int(aggregate[0] or 0) if aggregate else 0
    duplicate_rows = int(aggregate[1] or 0) if aggregate else 0
    locators: List[Dict[str, Any]] = []
    if bounded_limit:
        locator_sql = sa_text(
            f"""
            SELECT {key_select}, MIN(row_index) AS first_row_index, COUNT(*) AS row_count
            FROM datasource_rows
            WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}
              {non_null_clause}
            GROUP BY {group_expr}
            HAVING COUNT(*) > 1
            ORDER BY row_count DESC
            LIMIT :limit
            """
        )
        rows = (await db.execute(
            locator_sql,
            {"ds": int(datasource_id), "tbl": str(table_name), "limit": bounded_limit},
        )).fetchall()
        if exact_row or not fields:
            locators = [
                {"row_index": int(row[1]), "group_row_count": int(row[2])}
                for row in rows
            ]
        else:
            locators = [
                {
                    "key_values": [row[index] for index in range(len(fields))],
                    "row_index": int(row[len(fields)]),
                    "group_row_count": int(row[len(fields) + 1]),
                }
                for row in rows
            ]
    return {
        "duplicate_group_count": duplicate_groups,
        "duplicate_row_count": duplicate_rows,
        "locators": locators,
    }


async def _sql_key_metrics(
    db: AsyncSession,
    datasource_id: int,
    table_name: str,
    *,
    fields: List[str],
) -> Dict[str, Any]:
    """候选键/业务键的空键统计与总行数（PostgreSQL 下推）。"""
    from sqlalchemy import text as sa_text

    total_sql = sa_text(
        f"""
        SELECT COUNT(*) FROM datasource_rows
        WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}
        """
    )
    row_count = int((await db.execute(total_sql, {"ds": int(datasource_id), "tbl": str(table_name)})).scalar() or 0)
    if not fields:
        return {"row_count": row_count, "empty_key_row_count": 0, "first_empty_row_index": None}
    empty_clause = " OR ".join(
        f"({_sql_json_text(field)} IS NULL OR {_sql_json_text(field)} = '')" for field in fields
    )
    empty_sql = sa_text(
        f"""
        SELECT COUNT(*) AS empty_count, MIN(row_index) AS first_empty_row_index
        FROM datasource_rows
        WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}
          AND ({empty_clause})
        """
    )
    empty_row = (await db.execute(empty_sql, {"ds": int(datasource_id), "tbl": str(table_name)})).first()
    return {
        "row_count": row_count,
        "empty_key_row_count": int(empty_row[0] or 0) if empty_row else 0,
        "first_empty_row_index": int(empty_row[1]) if empty_row and empty_row[1] is not None else None,
    }


async def _sql_functional_dependency(
    db: AsyncSession,
    datasource_id: int,
    table_name: str,
    *,
    determinant_fields: List[str],
    dependent_fields: List[str],
    locator_limit: int = 100,
) -> Dict[str, Any]:
    """函数依赖冲突聚合：同一决定键 → 多个依赖值（PostgreSQL 下推）。"""
    from sqlalchemy import text as sa_text

    determinant_expr = ", ".join(_sql_json_text(field) for field in determinant_fields)
    determinant_null = " AND ".join(
        f"({_sql_json_text(field)} IS NOT NULL AND {_sql_json_text(field)} <> '')" for field in determinant_fields
    )
    dependent_distinct = ", ".join(
        f"COUNT(DISTINCT {_sql_json_text(field)})" for field in dependent_fields
    )
    dependent_conflict = " OR ".join(
        f"COUNT(DISTINCT {_sql_json_text(field)}) > 1" for field in dependent_fields
    )
    # 冲突值明细：每个依赖字段取最多 5 个不同取值，供问题卡片展示「具体哪些值冲突」。
    conflict_value_limit = 5
    dependent_conflict_values = ", ".join(
        f"(array_agg(DISTINCT {_sql_json_text(field)}))[1:{conflict_value_limit + 1}] AS conflict_{index}"
        for index, field in enumerate(dependent_fields)
    )
    aggregate_sql = sa_text(
        f"""
        SELECT COUNT(*) AS violating_count, COALESCE(SUM(row_count), 0) AS affected_rows
        FROM (
            SELECT {determinant_expr}, COUNT(*) AS row_count
            FROM datasource_rows
            WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}
              AND {determinant_null}
            GROUP BY {determinant_expr}
            HAVING {dependent_conflict}
        ) conflicts
        """
    )
    aggregate = (await db.execute(aggregate_sql, {"ds": int(datasource_id), "tbl": str(table_name)})).first()
    violating_count = int(aggregate[0] or 0) if aggregate else 0
    affected_rows = int(aggregate[1] or 0) if aggregate else 0
    bounded_limit = max(0, min(int(locator_limit), 1000))
    locators: List[Dict[str, Any]] = []
    if bounded_limit:
        locator_sql = sa_text(
            f"""
            SELECT {determinant_expr}, MIN(row_index) AS first_row_index, COUNT(*) AS row_count,
                   {dependent_conflict_values}
            FROM datasource_rows
            WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}
              AND {determinant_null}
            GROUP BY {determinant_expr}
            HAVING {dependent_conflict}
            ORDER BY row_count DESC
            LIMIT :limit
            """
        )
        rows = (await db.execute(
            locator_sql,
            {"ds": int(datasource_id), "tbl": str(table_name), "limit": bounded_limit},
        )).fetchall()
        conflict_column_offset = len(determinant_fields) + 2
        locators = [
            {
                "identity_values": [row[index] for index in range(len(determinant_fields))],
                "row_index": int(row[len(determinant_fields)]),
                "row_count": int(row[len(determinant_fields) + 1]),
                "conflicts": [
                    {
                        "field": dependent_fields[index],
                        "values": [
                            str(value)
                            for value in (row[conflict_column_offset + index] or [])
                            if value not in (None, "")
                        ],
                    }
                    for index in range(len(dependent_fields))
                    if row[conflict_column_offset + index]
                ],
            }
            for row in rows
        ]
    return {
        "violating_count": violating_count,
        "affected_rows": affected_rows,
        "locators": locators,
    }


async def _profile_file_spill_investigations_sql(
    db: AsyncSession,
    datasource_id: int,
    investigations: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """key_candidate / grain_uniqueness / functional_dependency 的 PostgreSQL 下推聚合。

    替代 SQLite spill：直接在 datasource_rows 上用 GROUP BY 聚合重复/冲突。
    """
    from services.data_quality_investigations import (
        INVESTIGATION_CONTRACT,
        _with_investigation_context,
    )

    items: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    for index, investigation in enumerate(investigations):
        kind = str(investigation.get("kind") or "").strip()
        table_name = str(investigation.get("table_name") or "").strip()
        if kind in {"key_candidate", "grain_uniqueness"}:
            fields = [str(f).strip() for f in (investigation.get("key_fields") or []) if str(f).strip()]
            if not fields or not table_name:
                items.append(_with_investigation_context({
                    "kind": kind, "status": "invalid",
                    "message": "调查缺少表或键字段，未执行扫描。",
                }, investigation))
                continue
            dup = await _sql_duplicate_groups(
                db, datasource_id, table_name, fields=fields, locator_limit=100,
            )
            key_metrics = await _sql_key_metrics(db, datasource_id, table_name, fields=fields)
            duplicate_groups = int(dup["duplicate_group_count"])
            duplicate_rows = int(dup["duplicate_row_count"])
            empty_key_rows = int(key_metrics["empty_key_row_count"])
            row_count = int(key_metrics["row_count"])
            first_empty_row_index = key_metrics["first_empty_row_index"]
            item = {
                "kind": kind,
                "status": "issues_found" if duplicate_groups or empty_key_rows else "passed",
                "scan_scope": "full",
                "execution_mode": "postgres_group_by",
                "metrics": {
                    "row_count": row_count,
                    "empty_key_row_count": empty_key_rows,
                    "duplicate_group_count": duplicate_groups,
                    "duplicate_row_count": duplicate_rows,
                },
                "examples": [
                    {"key_values": dict(zip(fields, loc.get("key_values") or [])), "sample_rows": [int(loc["row_index"])]}
                    for loc in dup["locators"]
                ],
            }
            items.append(_with_investigation_context(item, investigation))
            if not duplicate_groups and not empty_key_rows:
                continue
            if kind == "key_candidate" and str(investigation.get("source") or "").strip() == "quality_ai_planner":
                affected_count = duplicate_groups or empty_key_rows
                affected_row_count = duplicate_rows + empty_key_rows
                sample_rows = [int(loc["row_index"]) for loc in dup["locators"][:10]]
                if first_empty_row_index is not None and first_empty_row_index not in sample_rows and len(sample_rows) < 100:
                    sample_rows.append(first_empty_row_index)
                issues.append({
                    "title": "AI 候选身份未通过全量验证",
                    "issue_kind": "candidate_identity_rule_review",
                    "review_category": "identity_rule",
                    "dimension": "identifiability",
                    "responsibility": "governance_config",
                    "severity": "medium",
                    "blocking": False,
                    "issue_scope": "field",
                    "table_name": table_name,
                    "field_name": ", ".join(fields),
                    "scan_scope": "full",
                    "sample_size": row_count,
                    "sample_rows": sample_rows,
                    "sample_values": [" + ".join(str(v) for v in (loc.get("key_values") or [])) for loc in dup["locators"][:10]],
                    "affected_count": affected_count,
                    "affected_row_count": affected_row_count,
                    "description": "数据全量检查表明 AI 提出的候选身份不能稳定标识记录，需要确认业务身份或业务粒度。",
                    "recommendation": "确认业务身份和事实粒度；必要时改用组合键或将该字段保留为普通属性。",
                    "resolution_options": [
                        {"action": "revise_identity_rule", "label": "重新定义业务身份"},
                        {"action": "confirm_business_grain", "label": "确认业务粒度"},
                        {"action": "repair_source_identity", "label": "确认后修复源数据"},
                    ],
                })
                continue
            if duplicate_groups:
                issues.append({
                    "title": "业务粒度存在重复" if kind == "grain_uniqueness" else "候选键存在重复",
                    "issue_kind": "duplicate_business_grain" if kind == "grain_uniqueness" else "duplicate_candidate_key",
                    "dimension": "uniqueness",
                    "severity": "high",
                    "issue_scope": "field",
                    "table_name": table_name,
                    "field_name": ", ".join(fields),
                    "scan_scope": "full",
                    "sample_size": row_count,
                    "sample_rows": [int(loc["row_index"]) for loc in dup["locators"][:10]],
                    "sample_values": [" + ".join(str(v) for v in (loc.get("key_values") or [])) for loc in dup["locators"][:10]],
                    "affected_count": duplicate_groups,
                    "affected_row_count": duplicate_rows,
                    "description": f"数据全量检查发现 {duplicate_groups} 组重复业务记录组合，涉及 {duplicate_rows} 行。",
                    "recommendation": "确认业务粒度和唯一键，修复重复事实或调整组合键定义。",
                })
            if empty_key_rows:
                issues.append({
                    "title": "候选键存在空值",
                    "issue_kind": "empty_candidate_key",
                    "dimension": "identifiability",
                    "severity": "high",
                    "issue_scope": "field",
                    "table_name": table_name,
                    "field_name": ", ".join(fields),
                    "scan_scope": "full",
                    "sample_size": row_count,
                    "sample_rows": [first_empty_row_index] if first_empty_row_index is not None else [],
                    "affected_count": empty_key_rows,
                    "affected_row_count": empty_key_rows,
                    "description": f"数据全量检查发现 {empty_key_rows} 行无法形成完整候选键。",
                    "recommendation": "补齐关键字段，或基于业务依据选择其他稳定身份字段。",
                })
        elif kind == "functional_dependency":
            determinant_fields = [str(f).strip() for f in (investigation.get("determinant_fields") or []) if str(f).strip()]
            dependent_fields = [str(f).strip() for f in (investigation.get("dependent_fields") or []) if str(f).strip()]
            if not determinant_fields or not dependent_fields or not table_name:
                items.append(_with_investigation_context({
                    "kind": kind, "status": "invalid",
                    "message": "调查缺少决定或依赖字段，未执行扫描。",
                }, investigation))
                continue
            result = await _sql_functional_dependency(
                db, datasource_id, table_name,
                determinant_fields=determinant_fields,
                dependent_fields=dependent_fields,
                locator_limit=100,
            )
            violating_count = int(result["violating_count"])
            affected_rows = int(result["affected_rows"])
            business_object = str(investigation.get("business_object") or "").strip()
            item = {
                "kind": "functional_dependency",
                "status": "issues_found" if violating_count else "passed",
                "scan_scope": "full",
                "execution_mode": "postgres_group_by",
                "metrics": {
                    "violating_determinant_count": violating_count,
                    "affected_row_count": affected_rows,
                },
                "examples": [
                    {
                        "identity_values": dict(zip(determinant_fields, loc.get("identity_values") or [])),
                        "sample_rows": [int(loc["row_index"])],
                    }
                    for loc in result["locators"]
                ],
            }
            items.append(_with_investigation_context(item, investigation))
            if not violating_count:
                continue
            issue = {
                "title": f"{business_object}候选业务身份存在冲突" if business_object else "字段函数依赖存在冲突",
                "issue_kind": "identity_conflict" if business_object else "functional_dependency_violation",
                "dimension": "identifiability" if business_object else "consistency",
                "severity": "high",
                "issue_scope": "field",
                "table_name": table_name,
                "field_name": ", ".join(determinant_fields),
                "dependent_fields": list(dependent_fields),
                "conflict_examples": [
                    {
                        "identity_values": list(loc.get("identity_values") or []),
                        "conflicts": [
                            {
                                "field": conflict.get("field"),
                                "values": [str(value) for value in (conflict.get("values") or [])[:5]],
                            }
                            for conflict in (loc.get("conflicts") or [])
                            if conflict.get("field") and conflict.get("values")
                        ],
                    }
                    for loc in result["locators"][:10]
                    if loc.get("conflicts")
                ],
                "scan_scope": "full",
                "sample_size": affected_rows,
                "sample_rows": [int(loc["row_index"]) for loc in result["locators"][:10]],
                "sample_values": [" + ".join(str(v) for v in (loc.get("identity_values") or [])) for loc in result["locators"][:10]],
                "affected_count": violating_count,
                "affected_row_count": affected_rows,
                "description": f"数据全量检查发现 {violating_count} 组候选身份或决定字段对应多个冲突值。",
                "recommendation": "修复源数据或基于业务依据调整身份、属性归属和映射规则。",
            }
            if business_object:
                issue["resolution_options"] = [
                    {"action": "repair_source_identity", "label": "修复源数据"},
                    {"action": "revise_identity_rule", "label": "重新定义业务身份"},
                    {"action": "filter_object_materialization", "label": "对象物化时排除冲突身份"},
                    {"action": "skip_object_materialization", "label": "暂不发布该对象实例"},
                ]
            issues.append(issue)
        else:
            items.append(_with_investigation_context({
                "kind": kind or "unknown", "status": "not_checked",
                "evidence_gap": "当前文件调查器没有该类型的聚合实现。",
            }, investigation))
    checked_count = sum(item.get("status") in {"passed", "issues_found"} for item in items)
    return {
        "contract": INVESTIGATION_CONTRACT,
        "execution_mode": "postgres_group_by",
        "scan_scope": "full" if checked_count else "unknown",
        "requested_count": len(investigations),
        "checked_count": checked_count,
        "not_checked_count": sum(item.get("status") == "not_checked" for item in items),
        "invalid_count": sum(item.get("status") == "invalid" for item in items),
        "items": items,
        "issues": issues,
        "investigation_issues": issues,
    }


async def _profile_file_domain_investigations_streaming(
    db: AsyncSession,
    *,
    datasource_id: int,
    investigations: List[Dict[str, Any]],
    schema_by_table: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    """Evaluate domain distributions in one pass without retaining business rows."""
    from services.data_quality_investigations import (
        INVESTIGATION_CONTRACT,
        _with_investigation_context,
    )

    available_fields = {
        str(table_name): {
            str(column.get("name") or column.get("field_name") or "").strip()
            for column in (metadata.get("columns") or [])
            if isinstance(column, Mapping)
            and str(column.get("name") or column.get("field_name") or "").strip()
        }
        for table_name, metadata in schema_by_table.items()
    }
    items: List[Optional[Dict[str, Any]]] = [None] * len(investigations)
    fields_by_table: Dict[str, List[Tuple[int, str]]] = defaultdict(list)
    value_counts: Dict[int, Counter[str]] = defaultdict(Counter)
    row_counts: Counter[str] = Counter()

    for index, investigation in enumerate(investigations):
        table_name = str(investigation.get("table_name") or "").strip()
        field_name = str(investigation.get("field_name") or "").strip()
        if table_name not in available_fields or field_name not in available_fields.get(table_name, set()):
            items[index] = _with_investigation_context({
                "kind": "domain_distribution",
                "status": "invalid",
                "missing_tables": [table_name] if table_name not in available_fields else [],
                "missing_fields": [field_name] if field_name not in available_fields.get(table_name, set()) else [],
                "message": "调查引用的表或字段不存在，未执行扫描。",
            }, investigation)
            continue
        fields_by_table[table_name].append((index, field_name))

    async for table_name, _row_index, row in _iter_persisted_quality_rows(
        db,
        datasource_id,
        table_names=set(fields_by_table),
    ):
        targets = fields_by_table.get(table_name)
        if not targets:
            continue
        row_counts[table_name] += 1
        for index, field_name in targets:
            value = row.get(field_name)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            value_counts[index][str(value)] += 1

    issues: List[Dict[str, Any]] = []
    for index, investigation in enumerate(investigations):
        if items[index] is not None:
            continue
        table_name = str(investigation.get("table_name") or "").strip()
        field_name = str(investigation.get("field_name") or "").strip()
        raw_counts = value_counts[index]
        normalized_groups: Dict[str, Set[str]] = defaultdict(set)
        for raw_value in raw_counts:
            normalized_groups[raw_value.strip().casefold()].add(raw_value)
        variants = [
            sorted(values)
            for values in normalized_groups.values()
            if len(values) > 1
        ]
        metrics = {
            "row_count": int(row_counts[table_name]),
            "non_empty_count": int(sum(raw_counts.values())),
            "distinct_value_count": len(raw_counts),
            "normalized_distinct_value_count": len(normalized_groups),
            "normalized_variant_group_count": len(variants),
            "top_values": [
                {"value": value, "count": count}
                for value, count in raw_counts.most_common(20)
            ],
        }
        items[index] = _with_investigation_context({
            "kind": "domain_distribution",
            "status": "issues_found" if variants else "passed",
            "scan_scope": "full",
            "metrics": metrics,
        }, investigation)
        if variants:
            issues.append({
                "title": "枚举值存在格式漂移",
                "issue_kind": "domain_value_variants",
                "dimension": "consistency",
                "severity": "medium",
                "issue_scope": "field",
                "table_name": table_name,
                "field_name": field_name,
                "scan_scope": "full",
                "sample_size": int(row_counts[table_name]),
                "sample_values": [" / ".join(values) for values in variants[:10]],
                "affected_count": len(variants),
                "description": f"字段「{table_name}.{field_name}」存在大小写或首尾空格不同但语义相同的值。",
                "recommendation": "在映射规则中统一空格、大小写和枚举标准值。",
            })

    finalized_items = [item for item in items if item is not None]
    checked_count = sum(
        item.get("status") in {"passed", "issues_found"}
        for item in finalized_items
    )
    return {
        "contract": INVESTIGATION_CONTRACT,
        "execution_mode": "persisted_rows_streaming_scan",
        "scan_scope": "full",
        "requested_count": len(investigations),
        "checked_count": checked_count,
        "not_checked_count": 0,
        "invalid_count": sum(item.get("status") == "invalid" for item in finalized_items),
        "items": finalized_items,
        "issues": issues,
        "investigation_issues": issues,
    }


async def _profile_file_streaming_investigations(
    db: AsyncSession,
    *,
    datasource_id: int,
    investigations: List[Dict[str, Any]],
    schema_by_table: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    """单表流式调查：domain_distribution / temporal_consistency / text_profile / value_pattern。

    一次流式扫描完成四类聚合，内存只保留聚合结果，不保留业务行。
    """
    from services.data_quality_investigations import (
        INVESTIGATION_CONTRACT,
        _temporal_value,
        _with_investigation_context,
    )

    available_fields = {
        str(table_name): {
            str(column.get("name") or column.get("field_name") or "").strip()
            for column in (metadata.get("columns") or [])
            if isinstance(column, Mapping)
            and str(column.get("name") or column.get("field_name") or "").strip()
        }
        for table_name, metadata in schema_by_table.items()
    }
    items: List[Optional[Dict[str, Any]]] = [None] * len(investigations)
    targets_by_table: Dict[str, List[Tuple[int, Dict[str, Any]]]] = defaultdict(list)
    value_counts: Dict[int, Counter] = defaultdict(Counter)
    text_min: Dict[int, int] = {}
    text_max: Dict[int, int] = {}
    text_sum: Dict[int, int] = defaultdict(int)
    text_count: Dict[int, int] = defaultdict(int)
    text_distinct: Dict[int, set] = defaultdict(set)
    pattern_invalid: Dict[int, List[Tuple[int, str]]] = defaultdict(list)
    pattern_total: Dict[int, int] = defaultdict(int)
    temporal_invalid: Dict[int, List[int]] = defaultdict(list)
    temporal_unparsable: Dict[int, List[int]] = defaultdict(list)
    temporal_total: Dict[int, int] = defaultdict(int)
    row_counts: Counter = Counter()

    for index, investigation in enumerate(investigations):
        kind = str(investigation.get("kind") or "").strip()
        table_name = str(investigation.get("table_name") or "").strip()
        if kind == "domain_distribution":
            field_name = str(investigation.get("field_name") or "").strip()
            refs = [field_name]
        elif kind in {"value_pattern", "text_profile"}:
            field_name = str(investigation.get("field_name") or "").strip()
            refs = [field_name]
        elif kind == "temporal_consistency":
            refs = [
                str(investigation.get("start_field") or "").strip(),
                str(investigation.get("end_field") or "").strip(),
            ]
        else:
            refs = []
        missing_tables = [] if not table_name or table_name in available_fields else [table_name]
        missing_fields = [
            field for field in refs
            if not field or field not in available_fields.get(table_name, set())
        ]
        if missing_tables or missing_fields or not refs:
            items[index] = _with_investigation_context({
                "kind": kind or "unknown",
                "status": "invalid",
                "missing_tables": missing_tables,
                "missing_fields": missing_fields,
                "message": "调查引用的表或字段不存在，未执行扫描。",
            }, investigation)
            continue
        if kind == "value_pattern":
            pattern_text = str(investigation.get("pattern") or "")
            try:
                pattern = re.compile(pattern_text)
            except re.error as exc:
                items[index] = _with_investigation_context({
                    "kind": kind, "status": "invalid",
                    "message": f"正则表达式无效：{exc}",
                }, investigation)
                continue
            investigation = {**investigation, "_compiled_pattern": pattern}
        targets_by_table[table_name].append((index, investigation))

    async for table_name, row_index, row in _iter_persisted_quality_rows(
        db,
        datasource_id,
        table_names=set(targets_by_table),
    ):
        targets = targets_by_table.get(table_name)
        if not targets:
            continue
        row_counts[table_name] += 1
        for index, investigation in targets:
            kind = str(investigation.get("kind") or "").strip()
            if kind == "domain_distribution":
                field_name = str(investigation.get("field_name") or "").strip()
                value = row.get(field_name)
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                value_counts[index][str(value)] += 1
            elif kind == "text_profile":
                field_name = str(investigation.get("field_name") or "").strip()
                value = row.get(field_name)
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                length = len(str(value))
                text_min[index] = min(text_min.get(index, length), length)
                text_max[index] = max(text_max.get(index, 0), length)
                text_sum[index] += length
                text_count[index] += 1
                text_distinct[index].add(str(value))
            elif kind == "value_pattern":
                field_name = str(investigation.get("field_name") or "").strip()
                value = row.get(field_name)
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                pattern_total[index] += 1
                if investigation.get("_compiled_pattern") and investigation["_compiled_pattern"].fullmatch(str(value)) is None:
                    pattern_invalid[index].append((row_index, str(value)))
            elif kind == "temporal_consistency":
                start_field = str(investigation.get("start_field") or "").strip()
                end_field = str(investigation.get("end_field") or "").strip()
                temporal_total[index] += 1
                start = _temporal_value(row.get(start_field))
                end = _temporal_value(row.get(end_field))
                if start is None or end is None:
                    if not (
                        (row.get(start_field) in (None, "") or (isinstance(row.get(start_field), str) and not row.get(start_field).strip()))
                        and (row.get(end_field) in (None, "") or (isinstance(row.get(end_field), str) and not row.get(end_field).strip()))
                    ):
                        temporal_unparsable[index].append(row_index)
                    continue
                if start > end:
                    temporal_invalid[index].append(row_index)

    issues: List[Dict[str, Any]] = []
    for index, investigation in enumerate(investigations):
        if items[index] is not None:
            continue
        kind = str(investigation.get("kind") or "").strip()
        table_name = str(investigation.get("table_name") or "").strip()
        if kind == "domain_distribution":
            field_name = str(investigation.get("field_name") or "").strip()
            raw_counts = value_counts[index]
            normalized_groups: Dict[str, Set[str]] = defaultdict(set)
            for raw_value in raw_counts:
                normalized_groups[raw_value.strip().casefold()].add(raw_value)
            variants = [sorted(values) for values in normalized_groups.values() if len(values) > 1]
            metrics = {
                "row_count": int(row_counts[table_name]),
                "non_empty_count": int(sum(raw_counts.values())),
                "distinct_value_count": len(raw_counts),
                "normalized_distinct_value_count": len(normalized_groups),
                "normalized_variant_group_count": len(variants),
                "top_values": [{"value": value, "count": count} for value, count in raw_counts.most_common(20)],
            }
            items[index] = _with_investigation_context({
                "kind": "domain_distribution",
                "status": "issues_found" if variants else "passed",
                "scan_scope": "full",
                "metrics": metrics,
            }, investigation)
            if variants:
                issues.append({
                    "title": "枚举值存在格式漂移", "issue_kind": "domain_value_variants",
                    "dimension": "consistency", "severity": "medium", "issue_scope": "field",
                    "table_name": table_name, "field_name": field_name, "scan_scope": "full",
                    "sample_size": int(row_counts[table_name]),
                    "sample_values": [" / ".join(values) for values in variants[:10]],
                    "affected_count": len(variants),
                    "description": f"字段「{table_name}.{field_name}」存在大小写或首尾空格不同但语义相同的值。",
                    "recommendation": "在映射规则中统一空格、大小写和枚举标准值。",
                })
        elif kind == "text_profile":
            field_name = str(investigation.get("field_name") or "").strip()
            count = text_count.get(index, 0)
            metrics = {
                "row_count": int(row_counts[table_name]),
                "non_empty_count": count,
                "distinct_value_count": len(text_distinct.get(index, set())),
                "min_length": text_min.get(index, 0),
                "max_length": text_max.get(index, 0),
                "average_length": round(text_sum.get(index, 0) / count, 2) if count else 0.0,
            }
            items[index] = _with_investigation_context({
                "kind": "text_profile",
                "status": "passed",
                "scan_scope": "full",
                "metrics": metrics,
            }, investigation)
        elif kind == "value_pattern":
            field_name = str(investigation.get("field_name") or "").strip()
            invalid = pattern_invalid.get(index, [])
            metrics = {"row_count": int(row_counts[table_name]), "invalid_value_count": len(invalid)}
            items[index] = _with_investigation_context({
                "kind": "value_pattern",
                "status": "issues_found" if invalid else "passed",
                "scan_scope": "full",
                "metrics": metrics,
            }, investigation)
            if invalid:
                issues.append({
                    "title": "字段值不符合预期格式", "issue_kind": "value_pattern_violation",
                    "dimension": "validity", "severity": "medium", "issue_scope": "field",
                    "table_name": table_name, "field_name": field_name, "scan_scope": "full",
                    "sample_size": int(row_counts[table_name]),
                    "sample_rows": [item[0] for item in invalid[:10]],
                    "sample_values": [item[1] for item in invalid[:10]],
                    "affected_count": len(invalid), "affected_row_count": len(invalid),
                    "description": f"字段「{table_name}.{field_name}」有 {len(invalid)} 个值不符合预期格式。",
                    "recommendation": "修正源值或在映射规则中增加明确的格式解析。",
                })
        elif kind == "temporal_consistency":
            start_field = str(investigation.get("start_field") or "").strip()
            end_field = str(investigation.get("end_field") or "").strip()
            invalid_rows = temporal_invalid.get(index, [])
            unparsable_rows = temporal_unparsable.get(index, [])
            metrics = {
                "row_count": int(row_counts[table_name]),
                "invalid_order_count": len(invalid_rows),
                "unparsable_row_count": len(unparsable_rows),
            }
            items[index] = _with_investigation_context({
                "kind": "temporal_consistency",
                "status": "issues_found" if invalid_rows else "passed",
                "scan_scope": "full",
                "metrics": metrics,
            }, investigation)
            if invalid_rows:
                issues.append({
                    "title": "时间先后顺序存在矛盾", "issue_kind": "temporal_order_violation",
                    "dimension": "validity", "severity": "high", "issue_scope": "field",
                    "table_name": table_name, "field_name": f"{start_field}, {end_field}",
                    "scan_scope": "full", "sample_size": int(row_counts[table_name]),
                    "sample_rows": invalid_rows[:10],
                    "affected_count": len(invalid_rows), "affected_row_count": len(invalid_rows),
                    "description": f"表「{table_name}」有 {len(invalid_rows)} 行的开始时间晚于结束时间。",
                    "recommendation": "修正时间字段，或明确业务允许的逆序场景和转换规则。",
                })

    finalized_items = [item for item in items if item is not None]
    checked_count = sum(item.get("status") in {"passed", "issues_found"} for item in finalized_items)
    return {
        "contract": INVESTIGATION_CONTRACT,
        "execution_mode": "persisted_rows_streaming_scan",
        "scan_scope": "full",
        "requested_count": len(investigations),
        "checked_count": checked_count,
        "not_checked_count": 0,
        "invalid_count": sum(item.get("status") == "invalid" for item in finalized_items),
        "items": finalized_items,
        "issues": issues,
        "investigation_issues": issues,
    }


# ── 文件源跨表关系检查（SQL 下推，2026-09-17）────────────────────────────────────
#
# 为什么补这段：**在线关系型源早就有这份检查**——`data_quality_investigations._live_referential_integrity`
# / `_live_join_cardinality` 把 LEFT JOIN 聚合下推到**客户的库**上跑。而文件源的类型分支把
# `referential_integrity` / `join_cardinality` 归进 `unsupported` → `not_checked`，于是本机 87% 的
# 数据源（excel/staging/csv/sql）在建模期拿不到任何「这条关系的数据连不连得上」的结论。
# 文件源的行是**全量物化**在 `datasource_rows` 里的，所以同一套 LEFT JOIN / 去重聚合可以在平台自己的
# PG 上做；**指标名与 issue_kind 必须与在线源同名同义**，否则同一个质量事实在两类源上会说两套话。
#
# 硬约束（真机实测 2026-09-17，本机 268 万行 / 6.1GB）：
#   · `row_data->>'field'` **没有表达式索引**，只能表达式哈希/排序；930k 行的表冷缓存 18.9s、热 6.15s；
#     大分区上规划器会退化成全表扫，成本随整张 `datasource_rows` 走、而不是随参与 join 的两张表走。
#   · `work_mem=4MB` 时连 19k×19k 的排序都落盘（external sort 6.7MB + 9.7MB）。
# 所以顺序是：**先按 `table_schemas.row_count` 做预算门**（超预算直接 `not_checked`，不查、不猜），
# 再用实际持久化行数确认「导入已完成」，最后才发查询；查询前设 statement_timeout / work_mem / 关掉
# 空闲事务红线，并用进程内串行闸保证同一时刻只跑一个跨表扫描（它跟导入、页面查询抢的是同一个 PG）。

FILE_CROSS_TABLE_ROW_BUDGET = 200_000
FILE_CROSS_TABLE_STATEMENT_TIMEOUT_MS = 20_000
FILE_CROSS_TABLE_WORK_MEM = "64MB"
FILE_CROSS_TABLE_KINDS = {"referential_integrity", "join_cardinality"}
FILE_CROSS_TABLE_EXECUTION_MODE = "postgres_join_pushdown"

_CROSS_TABLE_GATE: Dict[str, Any] = {"loop": None, "semaphore": None}


def _cross_table_gate() -> Any:
    """进程内跨表扫描闸：按事件循环缓存信号量（worker 重连/测试换循环时要重建）。

    大 join 会跟导入、页面查询抢同一个 PG，所以同一时刻只跑一个；这与
    `sql_dump_adapters.SQL_DUMP_SCAN_CONCURRENCY = 1` 是同一个理由。
    """

    loop = asyncio.get_running_loop()
    if _CROSS_TABLE_GATE["semaphore"] is None or _CROSS_TABLE_GATE["loop"] is not loop:
        _CROSS_TABLE_GATE["loop"] = loop
        _CROSS_TABLE_GATE["semaphore"] = asyncio.Semaphore(1)
    return _CROSS_TABLE_GATE["semaphore"]


def _cross_table_row_budget(datasource: Any) -> int:
    """数据源级行数预算（`config.quality_sampling.cross_table_row_budget`），否则用默认常量。"""

    config = getattr(datasource, "config", None)
    sampling = config.get("quality_sampling") if isinstance(config, Mapping) else None
    if isinstance(sampling, Mapping):
        try:
            raw = int(sampling.get("cross_table_row_budget") or 0)
        except (TypeError, ValueError):
            raw = 0
        if raw > 0:
            return raw
    return FILE_CROSS_TABLE_ROW_BUDGET


def _sql_json_text_aliased(field: str, *, qualifier: str = "") -> str:
    """带表别名的 JSON 文本提取（字段名单引号转义，防注入）。"""

    escaped = str(field or "").replace("'", "''")
    return f"{qualifier}row_data->>'{escaped}'"


def _file_blank_condition(field: str, *, qualifier: str = "") -> str:
    """连接键「没有值」的判定：NULL / 空串 / 纯空白。

    与 `relation_fetch_spec.is_blank_value` 同口径（纯空白也算没有值）。**注意**：在线源的
    `_non_null_condition` 目前只判 `IS NOT NULL`、空串仍会被当成有效键（两边暂不一致，已登记）。
    这里用 `BTRIM`（PostgreSQL）是安全的；要拉齐到其它方言需要各自实现，属独立改动。
    """

    return f"COALESCE(BTRIM({_sql_json_text_aliased(field, qualifier=qualifier)}), '') = ''"


def _sql_string_literal(value: Any) -> str:
    text = str(value if value is not None else "").replace("'", "''")
    return text[:200]


def _file_relationship_scope_clause(
    investigation: Mapping[str, Any],
    *,
    table_name: str,
    qualifier: str = "",
) -> str:
    """把已保存连接条件里属于这张表的过滤条件翻成 WHERE（与在线源同语义）。

    条件解析走唯一实现 `relation_fetch_spec.parse_relation_conditions`（literal_eq / is_not_null），
    外加调查项自带的结构化 `from_filters` / `to_filters`。`qualifier` 用于 JOIN 查询：两侧都有
    `row_data` 列，必须带表别名限定，否则 PG 报 `column reference "row_data" is ambiguous`。
    """

    from services.data_quality_investigations import _as_row_filters
    from services.relation_fetch_spec import parse_relation_conditions

    rule = investigation.get("relationship_rule")
    parsed = parse_relation_conditions(rule) if isinstance(rule, Mapping) else {}
    clauses: List[str] = []
    for entry in parsed.get("filters") or []:
        if str(entry.get("table") or "") != table_name:
            continue
        literal = _sql_string_literal(entry.get("literal"))
        clauses.append(
            f"{_sql_json_text_aliased(str(entry.get('field') or ''), qualifier=qualifier)} = '{literal}'"
        )
    for entry in parsed.get("not_null") or []:
        if str(entry.get("table") or "") != table_name:
            continue
        clauses.append(
            f"{_sql_json_text_aliased(str(entry.get('field') or ''), qualifier=qualifier)} IS NOT NULL"
        )
    filter_key = (
        "from_filters"
        if str(investigation.get("from_table") or "") == table_name
        else "to_filters"
        if str(investigation.get("to_table") or "") == table_name
        else ""
    )
    for entry in _as_row_filters(investigation.get(filter_key)) if filter_key else []:
        field_sql = _sql_json_text_aliased(str(entry.get("field_name") or ""), qualifier=qualifier)
        operator = str(entry.get("operator") or "")
        if operator == "is_null":
            clauses.append(f"{field_sql} IS NULL")
        elif operator == "is_not_null":
            clauses.append(f"{field_sql} IS NOT NULL")
        else:
            literal = _sql_string_literal(entry.get("value"))
            clauses.append(f"{field_sql} {'=' if operator == 'eq' else '<>'} '{literal}'")
    return " AND ".join(clauses)


def _file_table_relation(table_param: str) -> str:
    return (
        "(SELECT row_data FROM datasource_rows "
        f"WHERE datasource_id = :ds AND table_name = :{table_param} "
        f"AND {_ROW_STATE_NOT_DELETED})"
    )


async def _file_persisted_row_count(db: AsyncSession, *, datasource_id: int, table_name: str) -> int:
    """实际持久化行数（走 (datasource_id, table_name, row_state) 索引；930k 行实测 ~0.1–0.2s）。"""

    from sqlalchemy import text as sa_text

    sql = sa_text(
        "SELECT COUNT(*) FROM datasource_rows "
        f"WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}"
    )
    return int((await db.execute(sql, {"ds": int(datasource_id), "tbl": str(table_name)})).scalar() or 0)


async def _apply_cross_table_session_guards(db: AsyncSession) -> None:
    """本次扫描的会话守卫：语句超时 + work_mem + 关掉空闲事务红线（`SET LOCAL` 只作用于当前事务）。"""

    from sqlalchemy import text as sa_text

    for key, value in (
        ("statement_timeout", str(FILE_CROSS_TABLE_STATEMENT_TIMEOUT_MS)),
        ("work_mem", FILE_CROSS_TABLE_WORK_MEM),
        ("idle_in_transaction_session_timeout", "0"),
    ):
        await db.execute(
            sa_text("SELECT set_config(:key, :value, true)"), {"key": key, "value": value}
        )


def _cross_table_not_checked(investigation: Mapping[str, Any], *, kind: str, gap: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "relationship_key": str(investigation.get("relationship_key") or "").strip() or None,
        "status": "not_checked",
        "scan_scope": "unknown",
        "evidence_gap": gap,
    }


async def _file_referential_integrity(
    db: AsyncSession,
    *,
    datasource_id: int,
    investigation: Mapping[str, Any],
) -> tuple[dict[str, Any], List[Dict[str, Any]]]:
    """引用完整性下推：孤儿行 + 空连接键（与在线源 `_live_referential_integrity` 同口径）。"""

    from sqlalchemy import text as sa_text

    from services.data_quality_investigations import _as_fields

    from_table = str(investigation.get("from_table") or "")
    to_table = str(investigation.get("to_table") or "")
    from_fields = _as_fields(investigation.get("from_fields"))
    to_fields = _as_fields(investigation.get("to_fields"))
    relationship_key = str(investigation.get("relationship_key") or "").strip() or None
    if not from_table or not to_table or not from_fields or not to_fields:
        return {
            "kind": "referential_integrity",
            "relationship_key": relationship_key,
            "status": "invalid",
            "message": "关系调查缺少两端表或连接字段，未执行扫描。",
        }, []

    source_scope = _file_relationship_scope_clause(investigation, table_name=from_table)
    # JOIN 查询两侧都有 row_data 列，过滤条件必须带表别名限定
    source_scope_qualified = _file_relationship_scope_clause(
        investigation, table_name=from_table, qualifier="source_rows."
    )
    scope_predicate = source_scope or "TRUE"
    blank_clause = " OR ".join(_file_blank_condition(field) for field in from_fields)
    params = {"ds": int(datasource_id), "src_table": from_table, "tgt_table": to_table}

    # 与在线源同口径：raw 是全表行数，scoped 才是过了连接条件过滤的行；
    # 空键只在 scoped 范围内统计（不然会把手写条件之外的行也算成「关系缺键」）。
    counts = (
        await db.execute(
            sa_text(
                "SELECT COUNT(*) AS raw_source_row_count, "
                f"COUNT(*) FILTER (WHERE {scope_predicate}) AS source_row_count, "
                f"COUNT(*) FILTER (WHERE ({scope_predicate}) AND ({blank_clause})) AS blank_join_count "
                "FROM datasource_rows "
                f"WHERE datasource_id = :ds AND table_name = :src_table AND {_ROW_STATE_NOT_DELETED}"
            ),
            params,
        )
    ).first()
    raw_source_row_count = int(counts[0] or 0) if counts else 0
    source_row_count = int(counts[1] or 0) if counts else 0
    blank_count = int(counts[2] or 0) if counts else 0

    join_condition = " AND ".join(
        f"{_sql_json_text_aliased(source, qualifier='source_rows.')} = "
        f"{_sql_json_text_aliased(target, qualifier='target_rows.')}"
        for source, target in zip(from_fields, to_fields)
    )
    source_non_null = " AND ".join(
        f"NOT ({_file_blank_condition(field, qualifier='source_rows.')})" for field in from_fields
    )
    orphan_row = (
        await db.execute(
            sa_text(
                "SELECT COUNT(*) AS orphan_row_count FROM "
                f"{_file_table_relation('src_table')} source_rows LEFT JOIN "
                f"{_file_table_relation('tgt_table')} target_rows ON {join_condition} "
                f"WHERE {source_non_null}"
                f"{' AND (' + source_scope_qualified + ')' if source_scope_qualified else ''} "
                f"AND target_rows.row_data->>'{_sql_string_literal(to_fields[0])}' IS NULL"
            ),
            params,
        )
    ).first()
    orphan_count = int(orphan_row[0] or 0) if orphan_row else 0

    blank_is_issue = not (
        str(investigation.get("source") or "") == "saved_ontology_relationship"
        and not bool(investigation.get("required"))
    )
    item = {
        "kind": "referential_integrity",
        "relationship_key": relationship_key,
        "status": "issues_found" if orphan_count or (blank_count and blank_is_issue) else "passed",
        "scan_scope": "full",
        "execution_mode": FILE_CROSS_TABLE_EXECUTION_MODE,
        "required": bool(investigation.get("required")),
        "blank_is_issue": blank_is_issue,
        "metrics": {
            "source_row_count": source_row_count,
            "raw_source_row_count": raw_source_row_count,
            "filtered_row_count": raw_source_row_count - source_row_count,
            "orphan_row_count": orphan_count,
            "blank_join_count": blank_count,
        },
    }
    issues: List[Dict[str, Any]] = []
    if blank_count and blank_is_issue:
        issues.append({
            "title": "关系连接字段为空",
            "issue_kind": "blank_relationship_key",
            "relationship_key": relationship_key,
            "dimension": "consistency",
            "severity": "medium",
            "issue_scope": "field",
            "table_name": from_table,
            "field_name": ", ".join(from_fields),
            "scan_scope": "full",
            "sample_size": source_row_count,
            "affected_count": blank_count,
            "affected_row_count": blank_count,
            "description": f"数据全量检查发现 {blank_count} 行缺少关系连接字段，无法建立「{to_table}」关系。",
            "recommendation": "确认该关系是否允许为空；如果不允许，请补齐连接字段或在本体关系规则中明确可选关系。",
        })
    if orphan_count:
        issues.append({
            "title": "关系引用存在对端找不到的记录",
            "issue_kind": "orphan_reference",
            "relationship_key": relationship_key,
            "dimension": "consistency",
            "severity": "high",
            "issue_scope": "field",
            "table_name": from_table,
            "field_name": ", ".join(from_fields),
            "scan_scope": "full",
            "sample_size": source_row_count,
            "affected_count": orphan_count,
            "affected_row_count": orphan_count,
            "description": f"表「{from_table}」有 {orphan_count} 行在「{to_table}」中找不到对应的记录。",
            "recommendation": "修复外键值、补齐目标主数据，或在关系物化时明确排除孤儿记录。",
        })
    return item, issues


async def _file_join_cardinality(
    db: AsyncSession,
    *,
    datasource_id: int,
    investigation: Mapping[str, Any],
) -> tuple[dict[str, Any], List[Dict[str, Any]]]:
    """连接基数下推：两端键去重聚合推断基数（与在线源 `_live_join_cardinality` 同口径）。"""

    from sqlalchemy import text as sa_text

    from services.data_quality_investigations import _as_fields

    from_table = str(investigation.get("from_table") or "")
    to_table = str(investigation.get("to_table") or "")
    from_fields = _as_fields(investigation.get("from_fields"))
    to_fields = _as_fields(investigation.get("to_fields"))
    relationship_key = str(investigation.get("relationship_key") or "").strip() or None
    if not from_table or not to_table or not from_fields or not to_fields:
        return {
            "kind": "join_cardinality",
            "relationship_key": relationship_key,
            "status": "invalid",
            "message": "关系调查缺少两端表或连接字段，未执行扫描。",
        }, []

    async def duplicate_profile(table_name: str, fields: List[str]) -> tuple[int, int]:
        scope = _file_relationship_scope_clause(investigation, table_name=table_name)
        non_null = " AND ".join(
            f"NOT ({_file_blank_condition(field)})" for field in fields
        )
        where_sql = " AND ".join(part for part in (non_null, scope) if part)
        group_fields = ", ".join(_sql_json_text_aliased(field) for field in fields)
        row = (
            await db.execute(
                sa_text(
                    "SELECT COUNT(*) AS duplicate_key_count, COALESCE(MAX(group_row_count), 0) AS max_fanout "
                    "FROM (SELECT COUNT(*) AS group_row_count FROM datasource_rows "
                    "WHERE datasource_id = :ds AND table_name = :tbl "
                    f"AND {_ROW_STATE_NOT_DELETED} AND {where_sql} "
                    f"GROUP BY {group_fields} HAVING COUNT(*) > 1) grouped_keys"
                ),
                {"ds": int(datasource_id), "tbl": table_name},
            )
        ).first()
        return (int(row[0] or 0), int(row[1] or 0)) if row else (0, 0)

    async def scoped_row_count(table_name: str) -> tuple[int, int]:
        scope = _file_relationship_scope_clause(investigation, table_name=table_name)
        scope_filter = f" AND ({scope})" if scope else ""
        row = (
            await db.execute(
                sa_text(
                    "SELECT COUNT(*) AS raw_count, "
                    f"COUNT(*) FILTER (WHERE NOT ({scope}) ) AS scoped_count "
                    "FROM datasource_rows "
                    f"WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}"
                    if scope
                    else "SELECT COUNT(*) AS raw_count, COUNT(*) AS scoped_count "
                    "FROM datasource_rows "
                    f"WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}"
                ),
                {"ds": int(datasource_id), "tbl": table_name},
            )
        ).first()
        raw = int(row[0] or 0) if row else 0
        scoped = int(row[1] or 0) if row else 0
        return raw, scoped

    source_duplicates, max_source_fanout = await duplicate_profile(from_table, from_fields)
    target_duplicates, max_target_fanout = await duplicate_profile(to_table, to_fields)
    raw_source_row_count, source_row_count = await scoped_row_count(from_table)
    raw_target_row_count, target_row_count = await scoped_row_count(to_table)

    cardinality = (
        "many_to_many" if source_duplicates and target_duplicates
        else "many_to_one" if source_duplicates
        else "one_to_many" if target_duplicates
        else "one_to_one"
    )
    expected = str(investigation.get("expected_cardinality") or "").strip()
    mismatch = bool(expected and expected != cardinality)
    risky = cardinality == "many_to_many"
    item = {
        "kind": "join_cardinality",
        "relationship_key": relationship_key,
        "status": "issues_found" if risky or mismatch else "passed",
        "scan_scope": "full",
        "execution_mode": FILE_CROSS_TABLE_EXECUTION_MODE,
        "metrics": {
            "source_row_count": source_row_count,
            "target_row_count": target_row_count,
            "filtered_source_row_count": raw_source_row_count - source_row_count,
            "filtered_target_row_count": raw_target_row_count - target_row_count,
            "inferred_cardinality": cardinality,
            "expected_cardinality": expected or None,
            "source_duplicate_key_count": source_duplicates,
            "target_duplicate_key_count": target_duplicates,
            "max_source_fanout": max_source_fanout,
            "max_target_fanout": max_target_fanout,
        },
    }
    if not (risky or mismatch):
        return item, []
    description = (
        f"全量聚合推断的连接基数为 {cardinality}，与预期 {expected} 不一致。"
        if mismatch
        else f"「{from_table}」与「{to_table}」的连接键两端都不唯一，直接 Join 可能放大事实记录。"
    )
    return item, [{
        "title": "关系 Join 基数与预期不一致" if mismatch else "关系 Join 可能产生多对多扩张",
        "issue_kind": "join_cardinality_mismatch" if mismatch else "join_cardinality_risk",
        "relationship_key": relationship_key,
        "dimension": "consistency",
        "severity": "high",
        "issue_scope": "table",
        "table_name": from_table,
        "field_name": ", ".join(from_fields),
        "scan_scope": "full",
        "affected_count": source_duplicates + target_duplicates,
        "description": description,
        "recommendation": "确认真实关系粒度，补充关联表、去重条件或更完整的组合连接键。",
    }]


async def _profile_file_cross_table_investigations_sql(
    db: AsyncSession,
    *,
    datasource: Any,
    investigations: List[Dict[str, Any]],
    schema_by_table: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    """文件源的跨表关系检查（referential_integrity / join_cardinality）SQL 下推。

    每一步都先问「该不该跑」，再问「跑得起吗」，最后才发查询：
    预算门（`table_schemas.row_count`）→ 持久化行数确认导入已完成 → 会话守卫 → 单飞闸 → 聚合查询。
    任何一关不过就 `not_checked` + `evidence_gap`，**绝不返回半个数字**。
    """

    from services.data_quality_investigations import _with_investigation_context

    items: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    datasource_id = int(getattr(datasource, "id", 0) or 0)
    budget = _cross_table_row_budget(datasource)
    guarded = False
    gate = _cross_table_gate()
    async with gate:
        for raw in investigations:
            investigation = dict(raw) if isinstance(raw, Mapping) else {}
            kind = str(investigation.get("kind") or "").strip()
            if kind not in FILE_CROSS_TABLE_KINDS:
                continue
            from_table = str(investigation.get("from_table") or "")
            to_table = str(investigation.get("to_table") or "")
            declared = {
                table: int((schema_by_table.get(table) or {}).get("row_count") or 0)
                for table in (from_table, to_table)
                if table
            }
            if len(declared) != 2:
                items.append(_with_investigation_context(
                    _cross_table_not_checked(
                        investigation,
                        kind=kind,
                        gap="关系调查引用的表不在该数据源的 schema 里，未执行跨表检查。",
                    ),
                    investigation,
                ))
                continue
            over_budget = {table: count for table, count in declared.items() if count > budget}
            if over_budget:
                detail = "、".join(f"「{table}」{count} 行" for table, count in over_budget.items())
                items.append(_with_investigation_context(
                    _cross_table_not_checked(
                        investigation,
                        kind=kind,
                        gap=(
                            f"参与连接的表超出跨表检查预算（{detail}，预算 {budget} 行/表）："
                            "本次不执行，也不使用有限样本冒充全量结论；请在发布时看同步结果。"
                        ),
                    ),
                    investigation,
                ))
                continue
            actual = {
                table: await _file_persisted_row_count(
                    db, datasource_id=datasource_id, table_name=table
                )
                for table in declared
            }
            over_budget = {table: count for table, count in actual.items() if count > budget}
            if over_budget:
                detail = "、".join(f"「{table}」{count} 行" for table, count in over_budget.items())
                items.append(_with_investigation_context(
                    _cross_table_not_checked(
                        investigation,
                        kind=kind,
                        gap=(
                            f"参与连接的表超出跨表检查预算（{detail}，预算 {budget} 行/表）："
                            "本次不执行。"
                        ),
                    ),
                    investigation,
                ))
                continue
            incomplete = {
                table: (declared[table], actual[table])
                for table in declared
                if declared[table] and actual[table] < declared[table]
            }
            if incomplete:
                detail = "、".join(
                    f"「{table}」已物化 {count} 行 / schema 声明 {expected} 行"
                    for table, (expected, count) in incomplete.items()
                )
                items.append(_with_investigation_context(
                    _cross_table_not_checked(
                        investigation,
                        kind=kind,
                        gap=f"持久化行数少于 schema 声明（{detail}），导入可能尚未完成，未执行跨表检查。",
                    ),
                    investigation,
                ))
                continue
            if not guarded:
                await _apply_cross_table_session_guards(db)
                guarded = True
            try:
                if kind == "referential_integrity":
                    item, found = await _file_referential_integrity(
                        db, datasource_id=datasource_id, investigation=investigation
                    )
                else:
                    item, found = await _file_join_cardinality(
                        db, datasource_id=datasource_id, investigation=investigation
                    )
            except Exception as exc:
                logger.warning(
                    "file cross-table investigation failed for datasource=%s kind=%s: %s",
                    datasource_id,
                    kind,
                    exc,
                )
                items.append(_with_investigation_context(
                    _cross_table_not_checked(
                        investigation,
                        kind=kind,
                        gap="源端跨表聚合未能安全完成（超时或查询失败），未执行跨表检查。",
                    ),
                    investigation,
                ))
                continue
            items.append(_with_investigation_context(item, investigation))
            issues.extend(found)

    checked_count = sum(item.get("status") in {"passed", "issues_found"} for item in items)
    return {
        "contract": "data_quality_investigations/v1",
        "execution_mode": FILE_CROSS_TABLE_EXECUTION_MODE,
        "scan_scope": "full" if checked_count else "unknown",
        "requested_count": len(investigations),
        "checked_count": checked_count,
        "not_checked_count": sum(item.get("status") == "not_checked" for item in items),
        "invalid_count": sum(item.get("status") == "invalid" for item in items),
        "items": items,
        "issues": issues,
        "investigation_issues": issues,
    }


async def _profile_downstream_readiness_investigations(
    db: AsyncSession,
    *,
    datasource: Any,
    investigations: List[Dict[str, Any]],
    full_scan: bool = True,
) -> Dict[str, Any]:
    from services.data_quality_investigations import (
        evaluate_row_investigations,
        execute_live_investigations,
    )

    schema_by_table = await _load_schema_metadata(db, datasource.id)
    datasource_type = str(datasource.type or "").strip().lower()
    if datasource_type in FILE_DATASOURCE_TYPES:
        STREAMING_KINDS = {"domain_distribution", "temporal_consistency", "text_profile", "value_pattern"}
        streaming = [
            item for item in investigations
            if str(item.get("kind") or "").strip() in STREAMING_KINDS
        ]
        spill_kinds = {"key_candidate", "grain_uniqueness", "functional_dependency"}
        spill = [
            item for item in investigations
            if str(item.get("kind") or "").strip() in spill_kinds
        ]
        # 跨表类（referential_integrity / join_cardinality）：由 `datasource_rows` 上的
        # LEFT JOIN / 去重聚合下推承担（2026-09-17 补齐；此前一律 not_checked）。
        cross_table = [
            item for item in investigations
            if str(item.get("kind") or "").strip() in FILE_CROSS_TABLE_KINDS
        ]
        unsupported = [
            item for item in investigations
            if str(item.get("kind") or "").strip() not in STREAMING_KINDS
            and str(item.get("kind") or "").strip() not in spill_kinds
            and str(item.get("kind") or "").strip() not in FILE_CROSS_TABLE_KINDS
        ]
        results: list[Dict[str, Any]] = []
        issues: list[Dict[str, Any]] = []
        executed_modes: list[str] = []
        if streaming:
            streaming_result = await _profile_file_streaming_investigations(
                db,
                datasource_id=int(datasource.id),
                investigations=streaming,
                schema_by_table=schema_by_table,
            )
            executed_modes.append(str(streaming_result.get("execution_mode") or ""))
            results.extend(streaming_result.get("items") or [])
            issues.extend(streaming_result.get("issues") or [])
        if spill:
            spill_result = await _profile_file_spill_investigations_sql(
                db,
                datasource_id=int(datasource.id),
                investigations=spill,
            )
            executed_modes.append(str(spill_result.get("execution_mode") or ""))
            results.extend(spill_result.get("items") or [])
            issues.extend(spill_result.get("issues") or [])
        if cross_table:
            cross_result = await _profile_file_cross_table_investigations_sql(
                db,
                datasource=datasource,
                investigations=cross_table,
                schema_by_table=schema_by_table,
            )
            executed_modes.append(str(cross_result.get("execution_mode") or ""))
            results.extend(cross_result.get("items") or [])
            issues.extend(cross_result.get("issues") or [])
        for item in results:
            if not isinstance(item, Mapping):
                continue
            table_name = str(item.get("table_name") or "").strip()
            row_count = int((schema_by_table.get(table_name) or {}).get("row_count") or 0)
            metrics = item.get("metrics") if isinstance(item.get("metrics"), Mapping) else {}
            if row_count > 0 and "row_count" not in metrics:
                item["metrics"] = {**dict(metrics), "row_count": row_count}
        if unsupported:
            unavailable = _not_checked_investigation_result(
                unsupported,
                evidence_gap="跨表关系调查需要已保存关系契约，当前文件源未提供安全的跨表下推实现。",
            )
            results.extend(unavailable.get("items") or [])
        checked_count = sum(
            item.get("status") in {"passed", "issues_found"}
            for item in results
        )
        # 聚合 execution_mode 必须反映**实际执行方式**：文件源走平台内持久化行流式扫描
        # （必要时对 datasource_rows 做 SQL 分组），不能再统一报成 postgres_group_by ——
        # 那会让模型以为发生了源端下推（2026-09-17 修，见 test_file_domain_investigations_*）。
        executed_modes = [mode for mode in executed_modes if mode]
        execution_mode = (
            "unavailable"
            if not executed_modes
            else executed_modes[0]
            if len(set(executed_modes)) == 1
            else "mixed"
        )
        return {
            "contract": "data_quality_investigations/v1",
            "execution_mode": execution_mode,
            "scan_scope": "full" if checked_count else "unknown",
            "requested_count": len(investigations),
            "checked_count": checked_count,
            "not_checked_count": sum(item.get("status") == "not_checked" for item in results),
            "invalid_count": sum(item.get("status") == "invalid" for item in results),
            "items": results,
            "issues": issues,
            "investigation_issues": issues,
        }

    connector = None
    try:
        from services.connector_manager import connector_manager

        connector = connector_manager.get_connector(datasource.type, datasource.config)
        return await execute_live_investigations(
            connector=connector,
            datasource_type=datasource_type,
            investigations=investigations,
            schema_by_table=schema_by_table,
        )
    except Exception as exc:
        logger.warning(
            "quality aggregate investigation unavailable for datasource=%s: %s",
            datasource.id,
            type(exc).__name__,
        )
        return _not_checked_investigation_result(
            investigations,
            evidence_gap="在线数据源的只读聚合调查未能建立；未使用有限样本冒充全量结论。",
        )
    finally:
        if connector is not None:
            try:
                await connector.close()
            except Exception:
                logger.warning(
                    "quality investigation connector close failed for datasource=%s",
                    datasource.id,
                )


async def _load_attribute_accuracy_rules(db: AsyncSession, datasource_id: Any) -> List[Dict[str, Any]]:
    """本体属性约束契约 → 准确性业务规则（枚举/范围/格式），供准确性画像计分。"""

    if not datasource_id:
        return []
    from app.models import OntologyAttribute

    attributes = (
        await db.execute(sa_select(OntologyAttribute).where(OntologyAttribute.enabled.is_(True)))
    ).scalars().all()
    datasource_token = int(datasource_id)
    rules: List[Dict[str, Any]] = []
    for attribute in attributes:
        refs = attribute.source_field_refs
        if isinstance(refs, Mapping) and isinstance(refs.get("fields"), list):
            raw_fields = refs.get("fields") or []
        elif isinstance(refs, Mapping):
            raw_fields = [refs]
        elif isinstance(refs, list):
            raw_fields = refs
        else:
            continue
        spec = attribute.constraint_spec
        if not isinstance(spec, Mapping):
            continue
        for ref in raw_fields:
            if not isinstance(ref, Mapping):
                continue
            if int(ref.get("datasource_id") or 0) != datasource_token:
                continue
            table_name = str(ref.get("table_name") or "").strip()
            field_name = str(ref.get("field_name") or "").strip()
            if not table_name or not field_name:
                continue
            enum_values = spec.get("enum")
            if isinstance(enum_values, Mapping):
                enum_values = enum_values.get("values")
            if isinstance(enum_values, list) and enum_values:
                rules.append({
                    "table_name": table_name,
                    "field_name": field_name,
                    "kind": "enum",
                    "values": [value for value in enum_values if value is not None],
                })
            range_spec = spec.get("range")
            if isinstance(range_spec, Mapping) and (
                range_spec.get("min") is not None or range_spec.get("max") is not None
            ):
                rules.append({
                    "table_name": table_name,
                    "field_name": field_name,
                    "kind": "range",
                    "range": {
                        "min": range_spec.get("min"),
                        "max": range_spec.get("max"),
                        "min_inclusive": range_spec.get("min_inclusive", True),
                        "max_inclusive": range_spec.get("max_inclusive", True),
                    },
                })
            format_spec = spec.get("format")
            if isinstance(format_spec, Mapping) and str(format_spec.get("pattern") or "").strip():
                rules.append({
                    "table_name": table_name,
                    "field_name": field_name,
                    "kind": "format",
                    "pattern": str(format_spec.get("pattern") or "").strip(),
                })
    return rules


# ── 业务口径候选过滤：数据库设计原则常识 + 业务语义 ─────────────────────
# 这些字段即使数据形态“像枚举/范围”，也不应被自动建议为硬约束
_CONSTRAINT_ENUM_EXCLUDE_TOKENS = (
    "id", "no", "num", "code", "sn", "uuid", "guid", "key",
    "编号", "单号", "流水", "序号", "编码", "代码", "标识",
    "time", "date", "at", "时间", "日期",
    "amount", "price", "money", "fee", "金额", "价格", "费用",
    "count", "qty", "quantity", "total", "数量", "总计",
    "name", "title", "名称", "标题", "描述", "备注", "说明", "desc", "remark", "note", "comment",
    "phone", "mobile", "电话", "手机", "address", "地址", "email", "邮箱", "mail", "url", "链接", "json",
)


def _constraint_field_is_enum_eligible(column: Mapping[str, Any]) -> bool:
    """按数据库设计常识过滤枚举候选：标识/编号/金额/时间/自由文本/主外键不参与。"""
    if not isinstance(column, Mapping):
        return False
    if any(
        column.get(key) is True
        for key in ("primary_key", "is_primary_key", "foreign_key", "is_foreign_key")
    ):
        return False
    name = str(column.get("name") or "").strip().lower()
    if not name or any(token in name for token in _CONSTRAINT_ENUM_EXCLUDE_TOKENS):
        return False
    type_evidence = column.get("type_evidence")
    if isinstance(type_evidence, Mapping):
        value_type = str(type_evidence.get("value_type") or "").lower()
        if value_type in {"date", "timestamp", "integer", "decimal", "double", "boolean"}:
            # 数值/时间形态字段不做枚举（布尔由语义层处理）
            return False
    column_type = str(column.get("type") or column.get("data_type") or "").lower()
    if any(token in column_type for token in ("int", "decimal", "numeric", "float", "double", "date", "time", "timestamp", "bool")):
        return False
    return True


def _constraint_semantic_hints(column: Mapping[str, Any]) -> Dict[str, Any]:
    """从字段名/显示名/注释里提取业务语义提示：是否、状态、类型、性别、百分比等。"""
    if not isinstance(column, Mapping):
        return {}
    text = " ".join(
        str(column.get(key) or "")
        for key in ("name", "display_name", "semantic_name", "comment", "semantic_description")
    ).lower()
    hints = {}
    if any(token in text for token in ("是否", "is_", "flag", "enable", "disable", "yn", "有无")):
        hints["boolean_hint"] = True
    if any(token in text for token in ("状态", "status", "类型", "type", "类别", "category", "级别", "level", "阶段", "stage", "渠道", "channel", "来源", "source", "性别", "gender")):
        hints["enum_hint"] = True
    if any(token in text for token in ("率", "比例", "百分比", "ratio", "rate", "percent", "占比")):
        hints["percent_hint"] = True
    # 注释中的枚举说明模式：0-女 1-男 / 0:否 1:是
    import re as _re

    comment = str(column.get("comment") or column.get("semantic_description") or "")
    mappings = _re.findall(r"(\d+)\s*[-:：]\s*([\u4e00-\u9fa5A-Za-z][\u4e00-\u9fa5A-Za-z/]{0,8})", comment)
    if mappings:
        hints["comment_enum"] = [(int(code), label) for code, label in mappings][:20]
    return hints


def _quality_column_display_label(column: Mapping[str, Any] | None, fallback: str = "") -> str:
    """列的中文显示名（display_name/semantic_name/comment 优先）。"""
    if not isinstance(column, Mapping):
        return fallback
    for key in ("display_name", "semantic_name", "comment"):
        value = str(column.get(key) or "").strip()
        if value:
            return value
    return fallback


def _derive_constraint_suggestions(
    rows_by_table: Mapping[str, List[Dict[str, Any]]],
    schema_by_table: Mapping[str, Mapping[str, Any]],
    *,
    max_enum_values: int = 30,
    max_suggestions: int = 80,
) -> List[Dict[str, Any]]:
    """从 Schema/语义/数据画像三层依据推断业务口径候选。

    原则：
    - 硬约束（枚举/范围/长度）只建议给有依据支持的字段；金额、编号、时间等按常识排除；
    - 范围不再用样本 min/max：只有“率/比例”类语义才直接建议 0~100，其余连续量只给
      P5~P95 分布参考（软参考），由用户确认后固化为边界；
    - 每条建议带 evidence（schema/semantic/profile/common_sense）、confidence 与 rationale。
    """

    suggestions: List[Dict[str, Any]] = []
    for table_name, raw_rows in rows_by_table.items():
        schema = schema_by_table.get(table_name, {})
        columns = {
            str(column.get("name") or "").strip(): column
            for column in (schema.get("columns") or [])
            if isinstance(column, Mapping)
        }
        rows = [row for row in raw_rows if isinstance(row, Mapping)]
        if not rows:
            continue
        for field_name in sorted({str(field) for row in rows for field in row}):
            column = columns.get(field_name) or {}
            hints = _constraint_semantic_hints(column)
            values = [
                row.get(field_name)
                for row in rows
                if row.get(field_name) not in (None, "")
            ]
            sample_size = len(values)
            column_type = str(column.get("type") or column.get("data_type") or "").lower()
            type_evidence = column.get("type_evidence")
            value_type = (
                str(type_evidence.get("value_type") or "").lower()
                if isinstance(type_evidence, Mapping)
                else ""
            )

            # ── 长度建议（schema 层 / 画像层） ──
            declared_length = None
            match = re.match(r"varchar\((\d+)\)|char\((\d+)\)", column_type)
            if match:
                declared_length = int(match.group(1) or match.group(2))
            observed_max_length = max((len(str(value)) for value in values), default=0)
            if declared_length and declared_length > 0:
                suggestions.append({
                    "table_name": table_name,
                    "field_name": field_name,
                    "kind": "length",
                    "max_length": declared_length,
                    "sample_size": sample_size,
                    "observed_max_length": observed_max_length,
                    "evidence": "schema",
                    "confidence": "high",
                    "rationale": f"Schema 声明 {column_type}，建议限制最大长度 {declared_length}。",
                })

            # ── 语义层：注释枚举模式（强依据） ──
            if hints.get("comment_enum"):
                suggestions.append({
                    "table_name": table_name,
                    "field_name": field_name,
                    "kind": "enum",
                    "values": [label for _code, label in hints["comment_enum"]],
                    "sample_size": sample_size,
                    "evidence": "semantic",
                    "confidence": "high",
                    "rationale": "字段注释/说明中包含枚举映射（如 0-女 1-男），按注释语义生成候选。",
                })

            # ── 语义层：是否/布尔字段 ──
            if hints.get("boolean_hint") and not hints.get("comment_enum"):
                suggestions.append({
                    "table_name": table_name,
                    "field_name": field_name,
                    "kind": "enum",
                    "values": ["是", "否"],
                    "sample_size": sample_size,
                    "evidence": "semantic",
                    "confidence": "medium",
                    "rationale": "字段语义为是否/开关类，建议允许值 {是, 否}（可编辑）。",
                })

            # ── 数据画像层：枚举候选（过滤 + 覆盖率 + 分布均衡） ──
            if (
                not hints.get("comment_enum")
                and not hints.get("boolean_hint")
                and _constraint_field_is_enum_eligible(column)
                and sample_size >= 10
            ):
                distinct: List[Any] = []
                seen: set = set()
                for value in values:
                    try:
                        token = str(value)
                    except Exception:
                        token = repr(value)
                    if len(token) > 20:
                        distinct = []
                        break
                    if token not in seen:
                        seen.add(token)
                        distinct.append(value)
                    if len(distinct) > max_enum_values:
                        distinct = []
                        break
                if distinct and len(distinct) <= max_enum_values:
                    coverage = len(distinct) / sample_size
                    if coverage >= 0.8:
                        enum_hint = hints.get("enum_hint")
                        suggestions.append({
                            "table_name": table_name,
                            "field_name": field_name,
                            "kind": "enum",
                            "values": distinct,
                            "sample_size": sample_size,
                            "distinct_count": len(distinct),
                            "evidence": "profile",
                            "confidence": "high" if enum_hint else "medium",
                            "rationale": (
                                f"样本覆盖率 {round(coverage * 100)}% 且字段语义为状态/类型类，建议枚举（可编辑）。"
                                if enum_hint
                                else f"样本覆盖率 {round(coverage * 100)}%、离散值 {len(distinct)} 个且分布稳定，建议枚举候选（需业务确认，可编辑）。"
                            ),
                        })

            # ── 语义层：百分比/比例 → 0~100 硬范围 ──
            if hints.get("percent_hint") and value_type in {"decimal", "double", "integer"}:
                suggestions.append({
                    "table_name": table_name,
                    "field_name": field_name,
                    "kind": "range",
                    "min": 0,
                    "max": 100,
                    "sample_size": sample_size,
                    "evidence": "semantic",
                    "confidence": "high",
                    "rationale": "字段语义为率/比例/百分比，建议值域 0~100（边界可编辑）。",
                })

            # ── 数据画像层：连续量分布参考（软参考，不直接当硬约束） ──
            if (
                not hints.get("percent_hint")
                and value_type in {"decimal", "double", "integer"}
                and sample_size >= 10
                and not any(
                    column.get(key) is True
                    for key in ("primary_key", "is_primary_key", "foreign_key", "is_foreign_key")
                )
            ):
                numeric_values: List[float] = []
                for value in values:
                    try:
                        numeric_values.append(float(value))
                    except (TypeError, ValueError):
                        pass
                if numeric_values and len(numeric_values) >= 10:
                    ordered = sorted(numeric_values)
                    p5 = ordered[int(len(ordered) * 0.05)]
                    p95 = ordered[min(int(len(ordered) * 0.95), len(ordered) - 1)]
                    if p95 > p5:
                        suggestions.append({
                            "table_name": table_name,
                            "field_name": field_name,
                            "kind": "distribution",
                            "p5": p5,
                            "p95": p95,
                            "sample_size": len(numeric_values),
                            "evidence": "profile",
                            "confidence": "low",
                            "rationale": "金额/连续量字段不建议按样本极值设硬边界；给出样本 P5~P95 分布参考，确认业务上下界后可固化为范围。",
                        })
    deduped: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for item in suggestions:
        # 中文名补全：界面显示英文标识时同时给出中文标签
        table_meta = schema_by_table.get(str(item.get("table_name") or "")) or {}
        table_comment = str(table_meta.get("comment") or "").strip()
        item["table_label"] = table_comment or str(item.get("table_name") or "")
        columns_by_name = {
            str(column.get("name") or "").strip(): column
            for column in (table_meta.get("columns") or [])
            if isinstance(column, Mapping)
        }
        item["field_label"] = _quality_column_display_label(
            columns_by_name.get(str(item.get("field_name") or "")),
            str(item.get("field_name") or ""),
        )
        deduped.setdefault((str(item["table_name"]), str(item["field_name"]), str(item["kind"])), item)
    return sorted(
        deduped.values(),
        key=lambda item: (item["table_name"], item["field_name"], item["kind"]),
    )[:max_suggestions]


def _accuracy_value_violates(value: Any, rule: Mapping[str, Any]) -> bool:
    """宽松评估一个值是否违反已确认业务规则；无法评估的值不算违例。"""

    if value in (None, ""):
        return False
    kind = str(rule.get("kind") or "")
    if kind == "enum":
        allowed = list(rule.get("values") or [])
        if not allowed:
            return False
        try:
            if value in allowed:
                return False
        except TypeError:
            pass
        # 类型不匹配时按字符串宽松比对，避免把 "5" 与 5 判成违例
        text = str(value)
        return not any(str(item) == text for item in allowed)
    if kind == "range":
        range_spec = rule.get("range") if isinstance(rule.get("range"), Mapping) else {}
        if range_spec.get("min") is None and range_spec.get("max") is None:
            return False
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return False
        minimum = range_spec.get("min")
        maximum = range_spec.get("max")
        if minimum is not None:
            try:
                bound = float(minimum)
            except (TypeError, ValueError):
                return False
            if numeric < bound or (numeric == bound and range_spec.get("min_inclusive", True) is False):
                return True
        if maximum is not None:
            try:
                bound = float(maximum)
            except (TypeError, ValueError):
                return False
            if numeric > bound or (numeric == bound and range_spec.get("max_inclusive", True) is False):
                return True
        return False
    if kind == "format":
        pattern = str(rule.get("pattern") or "")
        if not pattern:
            return False
        try:
            return re.search(pattern, str(value)) is None
        except re.error:
            return False
    return False


async def _profile_file_consistency(
    db: AsyncSession,
    datasource: Any,
    *,
    access_diagnostics: Optional[Dict[str, Any]] = None,
    progress_callback: Any = None,
    full_scan: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """文件型一致性：持久化行上的外键值域命中核验（引用完整性）。"""

    if not full_scan:
        return {}
    schema_by_table, _table_row_counts, _scan_scope = await _quality_scan_metadata(db, datasource.id)
    from services.quality_execution.relational_executor import _resolve_reference_table

    fk_pairs: List[Tuple[str, str, str, str]] = []
    for table_name, metadata in schema_by_table.items():
        for foreign_key in (metadata.get("foreign_keys") or []):
            if not isinstance(foreign_key, Mapping):
                continue
            child_column = str(foreign_key.get("column") or "").strip()
            referenced_table = str(
                foreign_key.get("referenced_table_ref") or foreign_key.get("referenced_table") or ""
            ).strip()
            referenced_column = str(foreign_key.get("referenced_column") or "").strip()
            if not child_column or not referenced_column:
                continue
            resolved = _resolve_reference_table(referenced_table, schema_by_table)
            if resolved is None:
                continue
            fk_pairs.append((str(table_name), child_column, resolved, referenced_column))
    if not fk_pairs:
        return {"consistency": {
            "metric_key": "consistency",
            "score": None,
            "status": "not_checked",
            "scan_scope": "full",
            "execution_mode": "persisted_rows_streaming_scan",
            "basis": "文件型外键值域命中核验",
            "evidence_basis": "persisted_full_scan",
            "fk_check_count": 0,
            "evidence_gap": "没有可核验的外键/引用约束可用于一致性评估。",
        }}

    VALUE_SET_CAP = 3_000_000
    reference_sets: Dict[Tuple[str, str], set] = {}
    child_value_sets: Dict[Tuple[str, str, str], set] = {}
    capped_tables: List[str] = []
    reference_tables = {pair[2] for pair in fk_pairs}
    total_ref_values = 0
    async for table_name, _row_index, row in _iter_persisted_quality_rows(
        db, datasource.id, table_names=reference_tables
    ):
        for pair in fk_pairs:
            if pair[2] != table_name:
                continue
            key = (table_name, pair[3])
            value = row.get(pair[3])
            if value in (None, ""):
                continue
            if total_ref_values >= VALUE_SET_CAP:
                if table_name not in capped_tables:
                    capped_tables.append(table_name)
                continue
            target = reference_sets.setdefault(key, set())
            try:
                target.add(value)
            except TypeError:
                target.add(str(value))
            total_ref_values += 1
    # Join 基数覆盖度：子表值集合（有界），用于统计无任何子行引用的父行
    total_child_values = 0
    async for table_name, _row_index, row in _iter_persisted_quality_rows(
        db, datasource.id, table_names={pair[0] for pair in fk_pairs}
    ):
        for child_table, child_column, referenced_table, referenced_column in fk_pairs:
            if table_name != child_table:
                continue
            value = row.get(child_column)
            if value in (None, ""):
                continue
            if total_child_values >= VALUE_SET_CAP:
                if table_name not in capped_tables:
                    capped_tables.append(table_name)
                continue
            target = child_value_sets.setdefault((referenced_table, referenced_column, child_table), set())
            try:
                target.add(value)
            except TypeError:
                target.add(str(value))
            total_child_values += 1
    total_rows = 0
    orphan_rows = 0
    fk_checks: List[Dict[str, Any]] = []
    child_tables = {pair[0] for pair in fk_pairs}
    async for table_name, _row_index, row in _iter_persisted_quality_rows(
        db, datasource.id, table_names=child_tables
    ):
        for child_table, child_column, referenced_table, referenced_column in fk_pairs:
            if table_name != child_table:
                continue
            value = row.get(child_column)
            if value in (None, ""):
                continue
            total_rows += 1
            ref_set = reference_sets.get((referenced_table, referenced_column), set())
            matched = False
            try:
                matched = value in ref_set
            except TypeError:
                matched = str(value) in ref_set
            if not matched:
                orphan_rows += 1
    unreferenced_parents = 0
    for child_table, child_column, referenced_table, referenced_column in fk_pairs:
        ref_set = reference_sets.get((referenced_table, referenced_column), set())
        child_set = child_value_sets.get((referenced_table, referenced_column, child_table), set())
        per_fk_unreferenced = sum(1 for value in ref_set if value not in child_set)
        unreferenced_parents += per_fk_unreferenced
        fk_checks.append({
            "table": child_table,
            "column": child_column,
            "referenced_table": referenced_table,
            "referenced_column": referenced_column,
            "reference_value_count": len(ref_set),
            "unreferenced_parents": per_fk_unreferenced,
        })
    evidence_gap = (
        f"引用值集合超过 {VALUE_SET_CAP} 上限（{', '.join(sorted(capped_tables))}），部分命中统计按有界集合计算。"
        if capped_tables else None
    )
    return {"consistency": {
        "metric_key": "consistency",
        "score": round(max(0.0, min(100.0, 100 * (1 - orphan_rows / total_rows))), 1) if total_rows else None,
        **({"status": "not_checked", "evidence_gap": evidence_gap or "引用表没有可读取数据行。"} if not total_rows else {}),
        "total_rows": total_rows,
        "orphan_rows": orphan_rows,
        "unreferenced_parent_rows": unreferenced_parents,
        "fk_check_count": len(fk_pairs),
        "fk_checks": fk_checks[:50],
        "scan_scope": "full",
        "execution_mode": "persisted_rows_streaming_scan",
        "basis": "文件型外键值域命中核验（对端找不到的行）与连接行数覆盖度（无引用父行）",
        "evidence_basis": "persisted_full_scan",
        "tables": sorted(child_tables),
    }}


async def _profile_file_accuracy(
    db: AsyncSession,
    datasource: Any,
    *,
    access_diagnostics: Optional[Dict[str, Any]] = None,
    progress_callback: Any = None,
    full_scan: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """文件型准确性：持久化行流式评估已确认业务规则（属性约束契约）与参考数据绑定。"""

    if not full_scan:
        return {}
    rules = await _load_attribute_accuracy_rules(db, datasource.id)
    reference_bindings = await _load_reference_bindings(db, datasource)
    if not rules and not reference_bindings:
        return {}
    rule_index: Dict[Tuple[str, str], List[Mapping[str, Any]]] = defaultdict(list)
    for rule in rules:
        rule_index[(str(rule.get("table_name") or ""), str(rule.get("field_name") or ""))].append(rule)
    target_tables = {str(rule.get("table_name") or "") for rule in rules if rule.get("table_name")}
    # 参考数据值集合（有界），供目标表全量行流式比对
    reference_sets: Dict[Tuple[str, str], tuple[set, Mapping[str, Any]]] = {}
    REFERENCE_VALUE_CAP = 3_000_000
    for binding in reference_bindings:
        target_key = (str(binding.get("target_table") or ""), str(binding.get("target_field") or ""))
        ref_datasource_id = int(binding.get("ref_datasource_id") or 0)
        ref_table = str(binding.get("ref_table") or "")
        ref_field = str(binding.get("ref_field") or "")
        if not target_key[0] or not target_key[1] or not ref_datasource_id or not ref_table or not ref_field:
            continue
        target_tables.add(target_key[0])
        value_set: set = set()
        total_ref_values = 0
        capped = False
        async for _table_name, _row_index, row in _iter_persisted_quality_rows(
            db, ref_datasource_id, table_names={ref_table}
        ):
            value = row.get(ref_field)
            if value in (None, ""):
                continue
            if total_ref_values >= REFERENCE_VALUE_CAP:
                capped = True
                break
            try:
                value_set.add(value)
            except TypeError:
                value_set.add(str(value))
            total_ref_values += 1
        reference_sets[target_key] = (
            value_set,
            {
                "ref_datasource_id": ref_datasource_id,
                "ref_table": ref_table,
                "ref_field": ref_field,
                "reference_value_count": len(value_set),
                "capped": capped,
            },
        )
    checked_values = 0
    violation_values = 0
    rule_checks: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    reference_checks: Dict[Tuple[str, str], Dict[str, Any]] = {}
    async for table_name, _row_index, row in _iter_persisted_quality_rows(
        db, datasource.id, table_names=target_tables
    ):
        for (rule_table, rule_field), field_rules in rule_index.items():
            if table_name != rule_table:
                continue
            value = row.get(rule_field)
            if value in (None, ""):
                continue
            for rule in field_rules:
                key = (table_name, rule_field, str(rule.get("kind") or ""))
                counter = rule_checks.setdefault(key, {
                    "table": table_name,
                    "column": rule_field,
                    "kind": str(rule.get("kind") or ""),
                    "checked_values": 0,
                    "violation_values": 0,
                })
                counter["checked_values"] += 1
                checked_values += 1
                if _accuracy_value_violates(value, rule):
                    counter["violation_values"] += 1
                    violation_values += 1
        for (target_table, target_field), (value_set, meta) in reference_sets.items():
            if table_name != target_table:
                continue
            value = row.get(target_field)
            if value in (None, ""):
                continue
            key = (target_table, target_field)
            counter = reference_checks.setdefault(key, {
                **meta,
                "target_table": target_table,
                "target_field": target_field,
                "checked_values": 0,
                "violation_values": 0,
            })
            counter["checked_values"] += 1
            checked_values += 1
            matched = value in value_set if not meta["capped"] else False
            if not matched and meta["capped"]:
                # 有界集合内的匹配仍可判定；不在集合内且被截断时按宽松匹配
                matched = str(value) in value_set
            if not matched:
                counter["violation_values"] += 1
                violation_values += 1
    evidence_basis = "business_rule" if rules else ("reference_dataset" if reference_sets else None)
    return {"accuracy": {
        "metric_key": "accuracy",
        "score": round(max(0.0, min(100.0, 100 * (1 - violation_values / checked_values))), 1) if checked_values else None,
        **({"status": "not_checked", "evidence_gap": "已配置业务规则/比对基准的字段没有可读取的数据行。"} if not checked_values else {}),
        "checked_rule_count": len(rules),
        "reference_check_count": len(reference_sets),
        "violation_values": violation_values,
        "total_values": checked_values,
        "rule_checks": sorted(
            list(rule_checks.values()),
            key=lambda item: item["violation_values"],
            reverse=True,
        )[:50],
        "reference_checks": sorted(
            list(reference_checks.values()),
            key=lambda item: item["violation_values"],
            reverse=True,
        )[:20],
        "scan_scope": "full",
        "execution_mode": "persisted_rows_streaming_scan",
        "basis": (
            "业务规则与权威清单（比对基准）逐行核验"
            if rules and reference_sets else
            "权威清单（比对基准）逐行核验" if reference_sets else
            "已确认业务规则逐行核验"
        ),
        "evidence_basis": evidence_basis,
        "tables": sorted(target_tables),
    }}


async def _load_reference_bindings(db: AsyncSession, datasource: Any) -> List[Dict[str, Any]]:
    """读取目标数据源上配置的比对基准（要检查的字段 ↔ 权威清单取值字段）。"""
    from app.models import DataSource

    config = datasource.config if isinstance(datasource.config, Mapping) else {}
    raw_bindings = config.get("quality_reference_bindings")
    if not isinstance(raw_bindings, list):
        return []
    valid_bindings: List[Dict[str, Any]] = []
    for item in raw_bindings:
        if not isinstance(item, Mapping):
            continue
        ref_datasource_id = int(item.get("ref_datasource_id") or 0)
        if not ref_datasource_id:
            continue
        ref_source = await db.scalar(
            sa_select(DataSource).where(
                DataSource.id == ref_datasource_id,
                DataSource.project_id == int(datasource.project_id),
            )
        )
        if ref_source is None:
            continue
        if str(ref_source.type or "").strip().lower() not in FILE_DATASOURCE_TYPES:
            continue
        valid_bindings.append(dict(item))
    return valid_bindings


async def _build_api_source_facts(
    db: AsyncSession,
    datasource: Any,
    access_diagnostics: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """API 源专属质量事实：采样行数/总量/分页完整性/响应时延/契约覆盖/观测时间。

    这些事实属于 source_contract 依据：只能证明“我们观测到的接口行为”，
    不冒充全量扫描结论。
    """

    diagnostics = access_diagnostics if isinstance(access_diagnostics, dict) else {}
    facts = list(diagnostics.get("api_preview_facts") or [])
    schema_by_table = await _load_schema_metadata(db, datasource.id)
    resources: List[Dict[str, Any]] = []
    pagination_complete = bool(facts)
    error_resource_count = 0
    for item in facts:
        table_name = str(item.get("table") or "").strip()
        total = item.get("total_count")
        sampled = int(item.get("sampled_rows") or 0)
        has_more = item.get("has_more")
        error = str(item.get("error") or "").strip()
        coverage = item.get("read_coverage") or {}
        complete = not error and coverage.get("complete") is True
        if not complete:
            pagination_complete = False
        if error:
            error_resource_count += 1
        schema_columns = [
            str(column.get("name") or "").strip()
            for column in (schema_by_table.get(table_name, {}).get("columns") or [])
            if isinstance(column, Mapping) and str(column.get("name") or "").strip()
        ]
        observed_fields = [str(field) for field in (item.get("observed_fields") or [])]
        contract_coverage = (
            round(len(set(observed_fields).intersection(schema_columns)) / len(schema_columns) * 100, 1)
            if schema_columns else None
        )
        resources.append({
            "resource": table_name,
            "sampled_rows": sampled,
            "total_count": total,
            "has_more": has_more,
            "pagination_complete": complete,
            "read_coverage": coverage or None,
            "latency_ms": item.get("latency_ms"),
            "schema_field_count": len(schema_columns),
            "observed_field_count": len(observed_fields),
            "contract_coverage": contract_coverage,
            "error": error or None,
        })
    observed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "metric_key": "api_source_facts",
        "evidence_basis": "source_contract",
        "resource_count": len(resources),
        "error_resource_count": error_resource_count,
        "pagination_complete": pagination_complete,
        "observed_at": observed_at,
        "freshness_basis": "以本次受控探测时间为观测时间；源系统业务时间戳需由 Provider 声明后补充。",
        "resources": resources[:100],
    }


async def _profile_volume_freshness(
    db: AsyncSession,
    datasource: Any,
    *,
    coverage_complete: bool = True,
) -> Dict[str, Any]:
    """体量与新鲜度事实：表行数相对上次评估基线的变化、元数据与评估时间。

    事实仅描述观测差异，不直接计分；建模前提示“数据是否陈旧/是否突然变化”。
    """

    from app.models import QualityReport

    schema_by_table, table_row_counts, _scan_scope = await _quality_scan_metadata(db, datasource.id)
    config = datasource.config if isinstance(datasource.config, Mapping) else {}
    baseline = config.get("quality_volume_baseline")
    baseline = baseline if isinstance(baseline, Mapping) else {}
    previous_counts = {
        str(table_name): int(baseline.get(table_name) or 0)
        for table_name in table_row_counts
    }
    last_report = (
        await db.execute(
            sa_select(QualityReport.created_at)
            .where(QualityReport.datasource_id == int(datasource.id))
            .order_by(QualityReport.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    observed_at = datetime.now(timezone.utc)
    source_updated_at = getattr(datasource, "updated_at", None)
    tables = []
    for table_name, row_count in sorted(table_row_counts.items()):
        previous = previous_counts.get(table_name, 0)
        delta = int(row_count or 0) - previous
        tables.append({
            "table": table_name,
            "table_label": str(schema_by_table.get(table_name, {}).get("comment") or "").strip() or table_name,
            "row_count": int(row_count or 0),
            "previous_row_count": previous,
            "delta": delta,
            "delta_percent": round(delta / previous * 100, 1) if previous else None,
        })
    def _age_days(value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            candidate = value
        else:
            try:
                candidate = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except ValueError:
                return None
        if candidate.tzinfo is None:
            candidate = candidate.replace(tzinfo=timezone.utc)
        return round((observed_at - candidate.astimezone(timezone.utc)).total_seconds() / 86400, 1)

    return {
        "metric_key": "volume_freshness",
        "evidence_basis": "source_contract",
        "observed_at": observed_at.isoformat().replace("+00:00", "Z"),
        "source_updated_at": source_updated_at.isoformat() if source_updated_at else None,
        "source_age_days": _age_days(source_updated_at),
        "last_assessed_at": last_report.isoformat() if last_report else None,
        "assessment_age_days": _age_days(last_report),
        "table_count": len(tables),
        "changed_table_count": sum(1 for item in tables if item["delta"] != 0),
        "coverage_complete": coverage_complete,
        "freshness_basis": "元数据更新时间与上次评估时间；源系统业务时间戳需由用户或 Provider 声明后补充。",
        "tables": tables[:100],
    }


async def _persist_volume_baseline(db: AsyncSession, datasource: Any) -> None:
    """把本次观测的表行数写入数据源配置，作为下次评估的体量基线。

    基线是观测性元数据，不是来源数据或 Schema 变化：写入时保留
    ``updated_at``，避免质量运行自己把 revision 门禁（依赖 updated_at
    兜底令牌）给顶掉，导致 ``quality_run_revision_changed`` 自伤。
    """
    schema_by_table, table_row_counts, _scan_scope = await _quality_scan_metadata(db, datasource.id)
    if not table_row_counts:
        return
    config = dict(datasource.config) if isinstance(datasource.config, Mapping) else {}
    config["quality_volume_baseline"] = {
        str(table_name): int(row_count or 0)
        for table_name, row_count in table_row_counts.items()
    }
    from app.models import DataSource as _DataSource

    await db.execute(
        sa_update(_DataSource)
        .where(_DataSource.id == int(datasource.id))
        .values(config=config, updated_at=_DataSource.updated_at)
    )
    await db.flush()


async def _profile_attribute_domain_consistency(
    db: AsyncSession,
    datasource: Any,
    *,
    sample_limit: int = 200,
) -> Dict[str, Any]:
    """多源业务口径一致性：同一本体属性映射的多个来源字段，比较样本值域重叠与类型。

    业务中心建模最需要的前置事实之一：多表/多字段合并到同一业务属性时，
    值域重叠过低或类型冲突说明口径可能不一致，建模前需要业务确认。
    """

    from app.models import OntologyAttribute, OntologyModel

    ontology_ids = (
        await db.execute(
            sa_select(OntologyModel.id).where(OntologyModel.project_id == int(datasource.project_id))
        )
    ).scalars().all()
    if not ontology_ids:
        return {
            "metric_key": "attribute_domain_consistency",
            "evidence_basis": "bounded_sample",
            "group_count": 0,
            "conflict_group_count": 0,
            "groups": [],
            "evidence_gap": "项目还没有本体模型，暂无多源口径可比对。",
        }
    attributes = (
        await db.execute(
            sa_select(OntologyAttribute).where(
                OntologyAttribute.ontology_id.in_(list(ontology_ids)),
                OntologyAttribute.enabled.is_(True),
            )
        )
    ).scalars().all()
    datasource_token = int(datasource.id)
    candidate_groups = []
    for attribute in attributes:
        refs = attribute.source_field_refs
        if isinstance(refs, Mapping) and isinstance(refs.get("fields"), list):
            raw_fields = refs.get("fields") or []
        elif isinstance(refs, Mapping):
            raw_fields = [refs]
        elif isinstance(refs, list):
            raw_fields = refs
        else:
            continue
        source_fields = []
        seen = set()
        for ref in raw_fields:
            if not isinstance(ref, Mapping):
                continue
            if int(ref.get("datasource_id") or 0) != datasource_token:
                continue
            table_name = str(ref.get("table_name") or "").strip()
            field_name = str(ref.get("field_name") or "").strip()
            if not table_name or not field_name:
                continue
            key = (table_name, field_name)
            if key in seen:
                continue
            seen.add(key)
            source_fields.append({"table_name": table_name, "field_name": field_name})
        if len(source_fields) >= 2:
            candidate_groups.append({
                "attribute_key": str(attribute.attr_key),
                "attribute_name": str(attribute.name_zh or attribute.name_en or attribute.attr_key),
                "source_fields": source_fields,
            })
    if not candidate_groups:
        return {
            "metric_key": "attribute_domain_consistency",
            "evidence_basis": "bounded_sample",
            "group_count": 0,
            "conflict_group_count": 0,
            "groups": [],
            "evidence_gap": "没有同一本体属性映射多个来源字段的候选组。",
        }
    rows_by_table, _scope = await _load_quality_rows(
        db, datasource.id, limit_per_table=sample_limit
    )
    schema_by_table = await _load_schema_metadata(db, datasource.id)
    groups = []
    for group in candidate_groups:
        field_profiles = []
        for source in group["source_fields"]:
            rows = rows_by_table.get(source["table_name"]) or []
            values = [
                row.get(source["field_name"])
                for row in rows
                if isinstance(row, Mapping) and row.get(source["field_name"]) not in (None, "")
            ]
            distinct = []
            seen_values = set()
            for value in values[:500]:
                try:
                    token = str(value)
                except Exception:
                    token = repr(value)
                if token not in seen_values:
                    seen_values.add(token)
                    distinct.append(value)
            table_meta = schema_by_table.get(source["table_name"]) or {}
            column = {
                str(column.get("name") or "").strip(): column
                for column in (table_meta.get("columns") or [])
                if isinstance(column, Mapping)
            }.get(source["field_name"])
            field_profiles.append({
                **source,
                "table_label": str(table_meta.get("comment") or "").strip() or source["table_name"],
                "field_label": _quality_column_display_label(column, source["field_name"]),
                "sample_size": len(values),
                "distinct_count": len(distinct),
                "distinct_preview": [str(item) for item in distinct[:8]],
            })
        overlaps = []
        type_sets = [
            "numeric" if _sample_values_look_numeric(item["distinct_preview"]) else "categorical"
            for item in field_profiles
        ]
        for left in range(len(field_profiles)):
            for right in range(left + 1, len(field_profiles)):
                left_values = set(field_profiles[left]["distinct_preview"])
                right_values = set(field_profiles[right]["distinct_preview"])
                union = left_values | right_values
                if not union:
                    continue
                overlaps.append(round(len(left_values & right_values) / len(union), 3))
        min_overlap = min(overlaps) if overlaps else None
        type_conflict = len(set(type_sets)) > 1
        comparable = all(item["distinct_count"] >= 5 for item in field_profiles)
        conflict = comparable and (type_conflict or (min_overlap is not None and min_overlap < 0.3))
        groups.append({
            **group,
            "field_profiles": field_profiles,
            "min_overlap": min_overlap,
            "type_conflict": type_conflict,
            "conflict": conflict,
        })
    return {
        "metric_key": "attribute_domain_consistency",
        "evidence_basis": "bounded_sample",
        "group_count": len(groups),
        "conflict_group_count": sum(1 for item in groups if item["conflict"]),
        "groups": groups[:50],
        "basis": "同一本体属性的多来源字段在受控样本上的值域重叠与类型比对；低重叠或类型冲突提示口径待业务确认。",
    }


# text 族类型表示自由文本（对话原文/说明/备注），其值随行变化、不是随身份稳定的短属性；
# 身份冲突候选发现不能把这种字段当成「同一身份应稳定决定」的依赖属性。
_FREE_TEXT_TYPE_TOKENS = frozenset({"text", "longtext", "mediumtext", "clob", "ntext", "nclob", "long"})

# 超长 varchar/char 同样是自由文本（如 MySQL 里 reason_description varchar(1000)），
# 阈值 256：常规短属性（姓名/编码 varchar(64~128)）不受影响，长描述/备注/正文被跳过。
_FREE_TEXT_VARCHAR_MIN_LENGTH = 256
_FREE_TEXT_VARCHAR_RE = re.compile(
    r"^(?:n?varchar2?|char|character(?:\s+varying)?)\s*\(\s*(\d+)\s*\)",
    re.IGNORECASE,
)

# id 命名身份字段（主键/身份后缀）与外键命名字段（引用别的对象），用于字段身份角色分类。
_IDENTITY_NAME_RE = re.compile(r"(id|no|code|key|uuid)$", re.IGNORECASE)
_FK_NAME_RE = re.compile(r"(_id$|_fk$|_ref$|_code$|_no$|外键|关联)", re.IGNORECASE)


def _is_free_text_column(column_type: Any) -> bool:
    """判断列类型是否为自由文本（text 族或超长 varchar），避免把对话原文误当稳定属性。"""
    type_str = str(column_type or "").strip().lower()
    if type_str in _FREE_TEXT_TYPE_TOKENS:
        return True
    match = _FREE_TEXT_VARCHAR_RE.match(type_str)
    if match:
        try:
            return int(match.group(1)) >= _FREE_TEXT_VARCHAR_MIN_LENGTH
        except ValueError:
            return False
    return False


def _classify_identity_role(
    column_name: str,
    *,
    unique_rate: float | None,
    is_declared: bool,
) -> str:
    """把「id 命名」字段归入身份角色（identifier / foreign_key / attribute）。

    组合特征：名字 + 唯一率 + 是否显式声明键。
    - identifier：真主键（显式声明，或值域高唯一 ≥95%）。
    - foreign_key：外键（低-中唯一 0.01~0.95，引用别的对象，只用于建关系）。
    - attribute：其它（唯一率接近 0 或依据不足）。

    外键是「被引用对象的身份」，不是当前表的身份，绝不能当主键，
    身份冲突检查据此跳过外键、关系发现据此优先用外键。
    """
    name = str(column_name or "").strip()
    if is_declared:
        return "identifier"
    if not _IDENTITY_NAME_RE.search(name) and not _FK_NAME_RE.search(name):
        return "attribute"
    if unique_rate is None:
        return "attribute"
    if unique_rate >= 0.95:
        return "identifier"
    if 0.01 <= unique_rate < 0.95:
        return "foreign_key"
    return "attribute"


async def _persist_field_identity_roles(
    db: AsyncSession,
    datasource_id: Any,
    field_roles_by_table: Mapping[str, Mapping[str, str]],
) -> int:
    """把字段身份角色回写 TableSchema.columns，供身份冲突/关系发现跨次复用。

    只写 id 命名/声明键字段的角色，落 `field_role` + `is_identifier` + `is_foreign_key`。
    幂等：角色未变化时不动。返回发生变化的表数。
    """
    if not datasource_id or not field_roles_by_table:
        return 0
    from sqlalchemy.orm.attributes import flag_modified

    from app.models import TableSchema

    schemas = (
        await db.execute(
            sa_select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
        )
    ).scalars().all()
    changed = 0
    for schema in schemas:
        roles = field_roles_by_table.get(str(schema.table_name or ""))
        if not roles:
            continue
        columns = list(schema.columns or [])
        updated = False
        for column in columns:
            if not isinstance(column, Mapping):
                continue
            col_name = str(column.get("name") or column.get("field_name") or "").strip()
            role = roles.get(col_name)
            if not role or column.get("field_role") == role:
                continue
            column["field_role"] = role
            column["is_identifier"] = role == "identifier"
            column["is_foreign_key"] = role == "foreign_key"
            updated = True
        if updated:
            schema.columns = columns
            # JSON 列原地改 dict 后 SQLAlchemy 不会自动标记脏，显式 flag_modified
            # 才能确保 UPDATE 真正把新列清单落库。
            flag_modified(schema, "columns")
            changed += 1
    if changed:
        await db.commit()
    return changed


async def _file_table_field_unique_rates(
    db: AsyncSession,
    *,
    datasource_id: Any,
    table_name: str,
    fields: list[str],
) -> dict[str, dict[str, Any]]:
    """文件源单表全量唯一率（COUNT DISTINCT），替代受控样本唯一率做身份角色判定。

    受控样本唯一率不可靠：grid_code 前 200 行 197 个不重复（0.985）被误判成主键，
    全量 8568 行仅 5350 个不重复（0.62）。这里对每列做全量 COUNT(DISTINCT)，
    返回 {field: {distinct_count, non_null_count, unique_rate}}，让「真主键(≈1)」
    与「码值/外键(0.01~0.95)」能被正确区分。只对文件源（行已物化）执行。
    """
    if not fields:
        return {}
    from app.models import DatasourceRow

    expressions = [
        func.count(func.distinct(DatasourceRow.row_data[field].as_string())).label(f"d_{index}")
        for index, field in enumerate(fields)
    ]
    non_null_expressions = [
        func.count(DatasourceRow.row_data[field].as_string()).label(f"n_{index}")
        for index, field in enumerate(fields)
    ]
    statement = sa_select(*expressions, *non_null_expressions).where(
        DatasourceRow.datasource_id == int(datasource_id),
        DatasourceRow.table_name == table_name,
        or_(DatasourceRow.row_state.is_(None), DatasourceRow.row_state != "deleted"),
    )
    row = (await db.execute(statement)).first()
    if row is None:
        return {}
    field_count = len(fields)
    result: dict[str, dict[str, Any]] = {}
    for index, field in enumerate(fields):
        distinct = int(row[index] or 0)
        non_null = int(row[field_count + index] or 0)
        if non_null <= 0:
            result[field] = {"distinct_count": 0, "non_null_count": 0, "unique_rate": None}
            continue
        result[field] = {
            "distinct_count": distinct,
            "non_null_count": non_null,
            "unique_rate": round(distinct / non_null, 4),
        }
    return result


async def _file_table_distinct_values(
    db: AsyncSession,
    *,
    datasource_id: Any,
    table_name: str,
    columns: list[str],
) -> dict[str, set[str]]:
    """文件源单表全量去重值集合，用于跨表包含修正（child ⊆ parent 全量判断）。

    受控样本包含率不可靠：父表行数 > 样本上限（200）时，父表去重值集合不完整，
    会把「高唯一外键」漏判（如 conversation.CustomerID 全量 0.993 但引用 customer 表）。
    这里返回 {column: set(全量非空去重值)}，只对调用方给定的候选键列执行，避免全列扫描。
    """
    if not columns:
        return {}
    from app.models import DatasourceRow

    result: dict[str, set[str]] = {}
    for column in columns:
        statement = (
            sa_select(DatasourceRow.row_data[column].as_string())
            .where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == table_name,
                or_(DatasourceRow.row_state.is_(None), DatasourceRow.row_state != "deleted"),
            )
            .distinct()
        )
        values = (await db.execute(statement)).scalars().all()
        result[column] = {
            str(value) for value in values
            if value is not None and str(value).strip()
        }
    return result


async def _profile_dependency_candidates(
    db: AsyncSession,
    datasource: Any,
    *,
    sample_limit: int = 200,
) -> Dict[str, Any]:
    """依赖与关系候选发现（候选依据，不进评分主链路）。

    在受控样本上发现：①函数依赖候选 X→Y（X 决定 Y 的有效率 ≥95%）；②跨表键包含候选
    （子表列值 ⊆ 父表列值且父表列近似唯一）。全部只作为建模参考事实，需业务确认。
    """

    schema_by_table = await _load_schema_metadata(db, datasource.id)
    rows_by_table, _scope = await _load_quality_rows(db, datasource.id, limit_per_table=sample_limit)
    is_file_source = str(getattr(datasource, "type", "") or "").strip().lower() in FILE_DATASOURCE_TYPES
    MAX_FDS = 10
    MAX_CROSS = 12
    MAX_CONFLICTS = 30
    fd_candidates: List[Dict[str, Any]] = []
    cross_table_candidates: List[Dict[str, Any]] = []
    identity_conflict_candidates: List[Dict[str, Any]] = []
    # 字段身份角色（table → column → identifier/foreign_key/attribute），
    # 供身份冲突与关系发现共用，并回写 schema 持久化。
    field_roles_by_table: Dict[str, Dict[str, str]] = {}
    # 字段唯一率（table → column → unique_rate），用于判定每张表的主键（唯一率最高者），
    # 跨表包含修正时排除主键、只改判外键。
    field_unique_rate_by_table: Dict[str, Dict[str, float]] = {}
    # 文件源全量去重值集合（table → column → set），用于「高唯一外键」的跨表包含修正：
    # child ⊆ parent 全量判断，避免受控样本父表行数 > 样本上限时包含率漏判。
    full_distinct_by_table: Dict[str, Dict[str, set]] = {}
    # 名称启发式只用于「候选发现」：身份字段（ID/编码/编号等后缀）与属性字段之间的
    # 函数依赖冲突，作为候选交给后续验证，不作为事实结论。

    def _object_prefix(field: str) -> str:
        """身份字段的对象前缀：去掉身份后缀（ID/code/no/key/uuid）后的部分。

        用于确定性判断「属性字段是否属于同一候选对象」：DeliveryStationID → DeliveryStation，
        DeliveryStationName 以该前缀开头 → 视为同一对象的属性；ManagerID → Manager，
        AgentName 不以 Manager 开头 → 视为跨对象（主管→客服的一对多是正常关系，非冲突）。
        """
        base = _IDENTITY_NAME_RE.sub("", str(field or "").strip()).strip("_").strip()
        # 前缀过短（如 pid→p、aid→a）无法可靠表示「同一对象」，会误把无关属性
        # （如 sys_menu.permission 以 p 开头）配成同一候选对象，产生无意义的冲突，
        # 直接视为无对象前缀，跳过该身份字段的冲突候选发现。
        if len(base) < 2:
            return ""
        return base

    def _non_null_values(rows: List[Mapping[str, Any]], field: str, cap: int = 600) -> List[str]:
        values: List[str] = []
        for row in rows:
            value = row.get(field)
            if value in (None, ""):
                continue
            values.append(str(value))
            if len(values) >= cap:
                break
        return values

    for table_name, metadata in schema_by_table.items():
        rows = [row for row in (rows_by_table.get(table_name) or []) if isinstance(row, Mapping)]
        if len(rows) < 10:
            continue
        columns = [
            str(column.get("name") or "").strip()
            for column in (metadata.get("columns") or [])
            if isinstance(column, Mapping) and str(column.get("name") or "").strip()
        ]
        declared_keys = [
            str(column.get("name") or "").strip()
            for column in (metadata.get("columns") or [])
            if isinstance(column, Mapping)
            and any(
                column.get(key) is True
                for key in ("primary_key", "is_primary_key", "business_key", "is_business_key", "identity_key", "is_identity_key")
            )
        ]
        identity_like = [c for c in columns if _IDENTITY_NAME_RE.search(c)]
        column_types = {
            str(column.get("name") or "").strip(): str(column.get("type") or "").strip()
            for column in (metadata.get("columns") or [])
            if isinstance(column, Mapping) and str(column.get("name") or "").strip()
        }
        # 计算每个 id 命名字段（含显式声明键）的身份角色，供身份冲突/关系发现共用并回写。
        roles_for_table: Dict[str, str] = {}
        rates_for_table: Dict[str, float] = {}
        candidate_fields = list(dict.fromkeys([*identity_like, *declared_keys]))
        # 文件源用全量唯一率替代受控样本唯一率，避免 grid_code 这类「样本高唯一、全量非唯一」
        # 的码值/外键被误判成主键；在线源仍用受控样本（没有全量物化行可查）。
        full_rates: dict[str, dict[str, Any]] = {}
        if is_file_source:
            try:
                full_rates = await _file_table_field_unique_rates(
                    db,
                    datasource_id=datasource.id,
                    table_name=table_name,
                    fields=candidate_fields,
                )
            except Exception:
                logger.warning(
                    "full-data unique rate unavailable datasource=%s table=%s",
                    datasource.id,
                    table_name,
                    exc_info=True,
                )
        for candidate in candidate_fields:
            full_rate = full_rates.get(candidate, {}).get("unique_rate")
            if full_rate is not None:
                unique_rate = full_rate
            else:
                values = [
                    str(row.get(candidate))
                    for row in rows[:600]
                    if row.get(candidate) not in (None, "")
                ]
                unique_rate = (len(set(values)) / len(values)) if values else None
            roles_for_table[candidate] = _classify_identity_role(
                candidate,
                unique_rate=unique_rate,
                is_declared=candidate in declared_keys,
            )
            if unique_rate is not None:
                rates_for_table[candidate] = unique_rate
        field_roles_by_table[table_name] = roles_for_table
        field_unique_rate_by_table[table_name] = rates_for_table
        # 文件源：加载 identifier 角色候选键的全量去重值集合，供跨表包含修正判「高唯一外键」。
        if is_file_source:
            identifier_columns = [
                column for column, role in roles_for_table.items() if role == "identifier"
            ]
            if identifier_columns:
                try:
                    full_distinct_by_table[table_name] = await _file_table_distinct_values(
                        db,
                        datasource_id=datasource.id,
                        table_name=table_name,
                        columns=identifier_columns,
                    )
                except Exception:
                    logger.warning(
                        "full-data distinct values unavailable datasource=%s table=%s",
                        datasource.id,
                        table_name,
                        exc_info=True,
                    )
        determinants = list(dict.fromkeys([*(identity_like[:6]), *(declared_keys[:4]), *columns]))[:8]
        dependents = columns[:14]
        for determinant in determinants:
            for dependent in dependents:
                if determinant == dependent:
                    continue
                buckets: Dict[str, str] = {}
                violations = 0
                checked = 0
                for row in rows[:600]:
                    x_value = row.get(determinant)
                    y_value = row.get(dependent)
                    if x_value in (None, "") or y_value in (None, ""):
                        continue
                    checked += 1
                    key = str(x_value)
                    current = buckets.get(key)
                    if current is None:
                        buckets[key] = str(y_value)
                    elif current != str(y_value):
                        violations += 1
                if checked >= 20 and len(buckets) >= 2:
                    validity = round(1 - violations / checked, 3)
                    if validity >= 0.95:
                        fd_candidates.append({
                            "table": table_name,
                            "determinant": determinant,
                            "dependent": dependent,
                            "validity": validity,
                            "checked_rows": checked,
                            "distinct_determinant": len(buckets),
                        })
        # 身份冲突候选：identity-like 字段对「同前缀属性字段」的冲突（同一身份 → 多个取值）。
        # 独立遍历全部列，不受上面 dependents 前 14 列截断影响（如 DeliveryStationName 在第 56 列）。
        # 名称启发式只做「候选发现」，最终是否写入问题由 functional_dependency 确定性调查验证。
        for determinant in identity_like[:10]:
            prefix = _object_prefix(determinant)
            if not prefix:
                continue
            # 判定该字段的身份角色：显式声明键 / 高唯一 → identifier（主键）；
            # 低-中唯一 → foreign_key（外键，引用别的对象）；其余 → attribute。
            # 只按名字 id/code/no 结尾不足以判定身份，外键低唯一、冲突应归
            # 「函数依赖不稳定」而非「身份冲突」。
            det_is_declared = determinant in declared_keys
            # 与字段身份角色同口径：文件源优先用全量唯一率，避免样本高唯一误判。
            full_rate = full_rates.get(determinant, {}).get("unique_rate")
            if full_rate is not None:
                det_unique_rate = full_rate
            else:
                det_values = [
                    str(row.get(determinant))
                    for row in rows[:600]
                    if row.get(determinant) not in (None, "")
                ]
                det_unique_rate = (len(set(det_values)) / len(det_values)) if det_values else 0.0
            det_role = _classify_identity_role(
                determinant,
                unique_rate=det_unique_rate,
                is_declared=det_is_declared,
            )
            for dependent in columns:
                if dependent == determinant:
                    continue
                if _IDENTITY_NAME_RE.search(dependent):
                    continue
                # 自由文本字段（text 族）如对话原文/备注等，其值随行变化
                # 不是随身份稳定的短属性，直接跳过，避免误报「身份冲突」。
                if _is_free_text_column(column_types.get(dependent)):
                    continue
                if not dependent.lower().startswith(prefix.lower()):
                    continue
                buckets: Dict[str, str] = {}
                conflict_keys: set = set()
                checked = 0
                for row in rows[:600]:
                    x_value = row.get(determinant)
                    y_value = row.get(dependent)
                    if x_value in (None, "") or y_value in (None, ""):
                        continue
                    checked += 1
                    key = str(x_value)
                    current = buckets.get(key)
                    if current is None:
                        buckets[key] = str(y_value)
                    elif current != str(y_value):
                        conflict_keys.add(key)
                if checked >= 20 and len(buckets) >= 2 and conflict_keys:
                    identity_conflict_candidates.append({
                        "table": table_name,
                        "determinant": determinant,
                        "dependent": dependent,
                        "validity": round(1 - len(conflict_keys) / len(buckets), 3),
                        "checked_rows": checked,
                        "distinct_determinant": len(buckets),
                        "conflict_group_count": len(conflict_keys),
                        "determinant_role": det_role,
                        "determinant_unique_rate": det_unique_rate,
                        "determinant_is_declared": det_is_declared,
                    })
    fd_candidates.sort(key=lambda item: (item["validity"], item["checked_rows"]), reverse=True)

    table_names = list(schema_by_table.keys())[:30]
    for child_table in table_names:
        child_rows = [row for row in (rows_by_table.get(child_table) or []) if isinstance(row, Mapping)]
        if len(child_rows) < 10:
            continue
        child_columns = [
            str(column.get("name") or "").strip()
            for column in (schema_by_table.get(child_table, {}).get("columns") or [])
            if isinstance(column, Mapping) and str(column.get("name") or "").strip()
        ][:6]
        for parent_table in table_names:
            if parent_table == child_table:
                continue
            parent_rows = [row for row in (rows_by_table.get(parent_table) or []) if isinstance(row, Mapping)]
            if len(parent_rows) < 10:
                continue
            parent_columns = [
                str(column.get("name") or "").strip()
                for column in (schema_by_table.get(parent_table, {}).get("columns") or [])
                if isinstance(column, Mapping) and str(column.get("name") or "").strip()
            ][:6]
            for child_column in child_columns:
                child_values = _non_null_values(child_rows, child_column)
                if len(child_values) < 10:
                    continue
                # 子表字段角色：外键（低-中唯一、引用别的对象）才是跨表连接键，
                # 用作排序偏好，减少纯值碰撞（非键列偶然包含）的误判。
                child_unique_rate = len(set(child_values)) / len(child_values)
                child_role = _classify_identity_role(
                    child_column, unique_rate=child_unique_rate, is_declared=False
                )
                for parent_column in parent_columns:
                    parent_values = _non_null_values(parent_rows, parent_column)
                    if len(parent_values) < 10:
                        continue
                    child_set = set(child_values)
                    parent_set = set(parent_values)
                    inclusion = round(len(child_set & parent_set) / len(child_set), 3)
                    uniqueness = round(len(parent_set) / len(parent_values), 3)
                    if inclusion >= 0.9 and uniqueness >= 0.9:
                        cross_table_candidates.append({
                            "child_table": child_table,
                            "child_column": child_column,
                            "parent_table": parent_table,
                            "parent_column": parent_column,
                            "inclusion": inclusion,
                            "target_uniqueness": uniqueness,
                            "child_column_role": child_role,
                        })
    cross_table_candidates.sort(
        key=lambda item: (
            item.get("child_column_role") == "foreign_key",
            item["inclusion"],
            item["target_uniqueness"],
        ),
        reverse=True,
    )
    identity_conflict_candidates.sort(
        key=lambda item: (item["conflict_group_count"], -item["validity"]),
        reverse=True,
    )
    # 跨表键包含修正：子表字段值 ⊆ 父表字段值且父表近似唯一，说明子表字段是
    # 「引用父表主键」的外键。即使子表字段自身高唯一（如 order.CustomerID 每个订单
    # 对应不同客户），也要改判为 foreign_key，而不是被唯一率误判成主键。
    # 但一对一关系里跨表发现是双向的（order.OrderID ↔ session.MainOrderID 都通过），
    # 必须排除「本表主键」：主键 = id 命名字段里唯一率最高者（剔除平台合成行键）。
    primary_key_by_table: Dict[str, str] = {}
    for table, rates in field_unique_rate_by_table.items():
        real_rates = {
            col: rate for col, rate in rates.items() if not str(col).startswith("__")
        }
        if real_rates:
            primary_key_by_table[table] = max(real_rates, key=real_rates.get)
    foreign_key_child_columns = {
        (str(item["child_table"]), str(item["child_column"]))
        for item in cross_table_candidates
    }
    # 全量包含修正（文件源）：identifier 角色的子表字段，若全量值 ⊆ 另一表 identifier 字段，
    # 则判为外键。受控样本包含率不可靠——父表行数 > 样本上限时父表去重值集合不完整，
    # 会漏判「高唯一外键」（如 conversation.CustomerID 全量 0.993 但引用 customer 表）。
    for child_table in table_names:
        child_distinct = full_distinct_by_table.get(child_table) or {}
        for child_column, child_set in child_distinct.items():
            if not child_set or primary_key_by_table.get(child_table) == child_column:
                continue
            for parent_table in table_names:
                if parent_table == child_table:
                    continue
                parent_distinct = full_distinct_by_table.get(parent_table) or {}
                for parent_column, parent_set in parent_distinct.items():
                    if not parent_set:
                        continue
                    inclusion = len(child_set & parent_set) / len(child_set)
                    parent_rate = field_unique_rate_by_table.get(parent_table, {}).get(parent_column)
                    if inclusion >= 0.9 and (parent_rate is None or parent_rate >= 0.9):
                        foreign_key_child_columns.add((child_table, child_column))
                        break
    for table, column in foreign_key_child_columns:
        if primary_key_by_table.get(table) == column:
            continue
        table_roles = field_roles_by_table.get(table)
        if table_roles and table_roles.get(column) == "identifier":
            table_roles[column] = "foreign_key"
    for item in cross_table_candidates:
        if (str(item["child_table"]), str(item["child_column"])) in foreign_key_child_columns:
            item["child_column_role"] = "foreign_key"
    for item in identity_conflict_candidates:
        if (
            (str(item["table"]), str(item["determinant"])) in foreign_key_child_columns
            and item.get("determinant_role") == "identifier"
            and primary_key_by_table.get(str(item["table"])) != str(item["determinant"])
        ):
            item["determinant_role"] = "foreign_key"
    # 中文名补全：界面显示英文标识时同时给出中文标签
    def table_label(table_name: str) -> str:
        meta = schema_by_table.get(table_name) or {}
        return str(meta.get("comment") or "").strip() or table_name

    def field_label(table_name: str, field_name: str) -> str:
        meta = schema_by_table.get(table_name) or {}
        column = {
            str(column.get("name") or "").strip(): column
            for column in (meta.get("columns") or [])
            if isinstance(column, Mapping)
        }.get(field_name)
        return _quality_column_display_label(column, field_name)

    for fd in fd_candidates:
        fd["table_label"] = table_label(fd["table"])
        fd["determinant_label"] = field_label(fd["table"], fd["determinant"])
        fd["dependent_label"] = field_label(fd["table"], fd["dependent"])
    for item in cross_table_candidates:
        item["child_table_label"] = table_label(item["child_table"])
        item["child_column_label"] = field_label(item["child_table"], item["child_column"])
        item["parent_table_label"] = table_label(item["parent_table"])
        item["parent_column_label"] = field_label(item["parent_table"], item["parent_column"])

    def _business_object_label(label: str) -> str:
        """从身份字段中文名推断业务对象名（去掉「唯一标识/编码/编号」等后缀）。"""
        if not label:
            return ""
        cleaned = re.sub(
            r"(唯一)?(标识|编码|编号|主键|ID|No\.?)$",
            "",
            str(label).strip(),
            flags=re.IGNORECASE,
        ).strip()
        return cleaned or str(label).strip()

    for item in identity_conflict_candidates:
        determinant_label = field_label(item["table"], item["determinant"])
        item["table_label"] = table_label(item["table"])
        item["determinant_label"] = determinant_label
        item["dependent_label"] = field_label(item["table"], item["dependent"])
        # 只有「已确认的主键身份」才给出 business_object，让下游归为「身份冲突」（阻断级）。
        # 受控样本高唯一的自动分类不可靠（如 twin_hua_she_wang_ge.grid_code 前 200 行
        # 197 个不重复、样本唯一率 0.985 判为 identifier，但全量 8568 行仅 5350 个不重复、
        # 唯一率 0.62 根本不是主键），绝不能据此把冲突升级成阻断级「身份冲突」；
        # 未确认键的冲突归「函数依赖不稳定」（非阻断），待业务确认主键后再升级。
        is_business_identity = (
            item.get("determinant_role") == "identifier"
            and item.get("determinant_is_declared") is True
        )
        item["business_object"] = (
            _business_object_label(determinant_label) if is_business_identity else ""
        )
    # 回写字段身份角色到 schema，供后续身份冲突/关系发现复用（幂等）。
    try:
        await _persist_field_identity_roles(db, datasource.id, field_roles_by_table)
    except Exception:
        logger.warning(
            "persist field identity roles failed for datasource=%s",
            datasource.id,
            exc_info=True,
        )
    return {
        "metric_key": "dependency_candidates",
        "evidence_basis": "bounded_sample",
        "fd_count": len(fd_candidates),
        "cross_table_count": len(cross_table_candidates),
        "conflict_count": len(identity_conflict_candidates),
        "function_dependencies": fd_candidates[:MAX_FDS],
        "cross_table_keys": cross_table_candidates[:MAX_CROSS],
        "identity_conflict_candidates": identity_conflict_candidates[:MAX_CONFLICTS],
        "field_roles": {
            table: dict(roles) for table, roles in field_roles_by_table.items() if roles
        },
        "basis": "受控样本上的函数依赖与跨表键包含候选；仅供建模参考，必须经业务确认后才可作为关系或键使用。",
    }


def _deterministic_time_pairs(time_fields: List[str]) -> List[Tuple[str, str, str]]:
    """从时间字段名识别明确的先后字段对：created<updated、start<end，以及业务阶段顺序。

    名称启发式只生成「候选期望」，最终由 temporal_consistency 确定性调查验证，
    期望依据引用 schema（source_type=schema），不把字段名当成已确认业务规则。
    """
    lower = {field: field.lower() for field in time_fields}

    def find(tokens: tuple[str, ...]) -> str | None:
        return next(
            (field for field in time_fields if any(token in lower[field] for token in tokens)),
            None,
        )

    pairs: List[Tuple[str, str, str]] = []

    created = find(("created", "create_time"))
    updated = find(("updated", "update_time"))
    if created and updated and created != updated:
        pairs.append((created, updated, f"{created} 应早于 {updated}"))

    start = find(("start", "begin"))
    end = find(("end", "finish", "close"))
    if start and end and start != end:
        pairs.append((start, end, f"{start} 应早于 {end}"))

    # 业务阶段顺序：下单 → 支付 → 发货 → 签收 → 完成（电商/物流通用顺序）
    stages = (
        ("order", "下单"), ("payment", "支付"), ("ship", "发货"),
        ("sign", "签收"), ("receipt", "收货"), ("complete", "完成"),
    )
    found: List[Tuple[str, str]] = []
    for token, label in stages:
        field = find((token,))
        if field and field not in (item[0] for item in found):
            found.append((field, label))
    for (first_field, first_label), (second_field, second_label) in zip(found, found[1:]):
        if first_field != second_field:
            pairs.append((first_field, second_field, f"{first_label} 应早于 {second_label}"))
    return pairs


def _deterministic_identifier_pattern(column: Mapping[str, Any], field: str) -> str:
    """标识类字段的确定性格式：仅对「纯数字标识」给出 pattern，避免误伤前导零/混合编码。"""
    evidence = column.get("type_evidence") if isinstance(column.get("type_evidence"), Mapping) else {}
    recommended = str(evidence.get("recommended_type") or column.get("type") or column.get("data_type") or "").lower()
    if recommended in {"int", "bigint", "integer", "smallint"}:
        return r"^\d+$"
    return ""


async def _profile_deterministic_investigations(
    db: AsyncSession,
    datasource: Any,
    *,
    sample_limit: int = 200,
) -> List[Dict[str, Any]]:
    """确定性发现单表/跨表语义类调查（不进评分主链路，验证后写成问题）。

    覆盖 SKILL 调查空间里可由纯确定性启发式发现的类别：
    - grain_uniqueness：声明业务键/主键出现重复（业务粒度重复）
    - domain_distribution：低基数枚举字段的大小写/首尾空格变体（枚举漂移）
    - text_profile：长文本字段的分布画像（信息性，不写问题）
    - temporal_consistency：created/updated、start/end 时间字段对逆序（schema 语义依据）
    - value_pattern：纯数字标识类字段的格式（type_semantics 依据）
    - referential_integrity / join_cardinality：已声明 foreign_keys 的关系检查
    """
    schema_by_table = await _load_schema_metadata(db, datasource.id)
    rows_by_table, _scope = await _load_quality_rows(db, datasource.id, limit_per_table=sample_limit)
    investigations: List[Dict[str, Any]] = []
    IDENTITY_LIKE_RE = re.compile(r"(id|no|code|key|uuid)$", re.IGNORECASE)
    MAX_PER_KIND = 8
    IDENTITY_KEY_ATTRS = (
        "primary_key", "is_primary_key", "business_key",
        "is_business_key", "identity_key", "is_identity_key",
    )

    for table_name, metadata in schema_by_table.items():
        rows = [row for row in (rows_by_table.get(table_name) or []) if isinstance(row, Mapping)]
        if len(rows) < 10:
            continue
        columns = [column for column in (metadata.get("columns") or []) if isinstance(column, Mapping)]
        col_by_name = {
            str(column.get("name") or column.get("field_name") or "").strip(): column
            for column in columns
            if str(column.get("name") or column.get("field_name") or "").strip()
        }
        col_names = list(col_by_name)
        declared_keys = [
            name for name in col_names
            if any(col_by_name[name].get(key) is True for key in IDENTITY_KEY_ATTRS)
        ]
        schema_ref = f"schema:{int(datasource.id)}:{table_name}"

        # grain_uniqueness：声明业务键重复
        if declared_keys:
            seen: set = set()
            dup = 0
            for row in rows[:600]:
                marker = json.dumps([str(row.get(field)) for field in declared_keys], ensure_ascii=False)
                if marker in seen:
                    dup += 1
                else:
                    seen.add(marker)
            if dup > 0:
                investigations.append({
                    "kind": "grain_uniqueness",
                    "table_name": table_name,
                    "key_fields": declared_keys,
                    "reason": f"声明业务键「{' + '.join(declared_keys)}」在样本中出现 {dup} 次重复，疑似业务粒度重复。",
                    "source": "deterministic_candidate",
                })

        # domain_distribution：低基数枚举字段的大小写/空格变体
        enum_count = 0
        for field in col_names:
            if field in declared_keys or IDENTITY_LIKE_RE.search(field):
                continue
            values = [str(row.get(field)).strip() for row in rows[:600] if row.get(field) not in (None, "")]
            if not values or len({value.casefold() for value in values}) > 40:
                continue
            groups: Dict[str, set] = {}
            for value in values:
                groups.setdefault(value.casefold(), set()).add(value)
            variants = [sorted(group) for group in groups.values() if len(group) > 1]
            if variants:
                investigations.append({
                    "kind": "domain_distribution",
                    "table_name": table_name,
                    "field_name": field,
                    "reason": f"字段「{field}」存在 {len(variants)} 组大小写或首尾空格不同但语义相同的枚举值。",
                    "source": "deterministic_candidate",
                })
                enum_count += 1
                if enum_count >= MAX_PER_KIND:
                    break

        # text_profile：长文本字段
        text_count = 0
        for field in col_names:
            lengths = [len(str(row.get(field))) for row in rows[:200] if row.get(field) not in (None, "")]
            if lengths and max(lengths) >= 80:
                investigations.append({
                    "kind": "text_profile",
                    "table_name": table_name,
                    "field_name": field,
                    "reason": f"字段「{field}」最大长度 {max(lengths)}，作为文本结构化候选。",
                    "source": "deterministic_candidate",
                })
                text_count += 1
                if text_count >= MAX_PER_KIND:
                    break

        # temporal_consistency：时间字段对逆序
        time_fields = [
            name for name in col_names
            if str(
                (col_by_name[name].get("type_evidence") or {}).get("recommended_type")
                if isinstance(col_by_name[name].get("type_evidence"), Mapping)
                else col_by_name[name].get("type") or col_by_name[name].get("data_type") or ""
            ).lower() in {"timestamp", "date", "datetime"}
        ]
        for start_field, end_field, expectation in _deterministic_time_pairs(time_fields)[:MAX_PER_KIND]:
            investigations.append({
                "kind": "temporal_consistency",
                "table_name": table_name,
                "start_field": start_field,
                "end_field": end_field,
                "expectation_evidence": {
                    "source_type": "schema",
                    "source_ref": schema_ref,
                    "expectation": expectation,
                },
                "reason": f"按字段时间语义检查「{start_field}」应不晚于「{end_field}」。",
                "source": "deterministic_candidate",
            })

        # value_pattern：纯数字标识类字段格式
        pattern_count = 0
        for field in col_names:
            column = col_by_name[field]
            family = str(
                (column.get("type_semantics") or {}).get("family")
                if isinstance(column.get("type_semantics"), Mapping)
                else (column.get("type_evidence") or {}).get("semantic_family")
                if isinstance(column.get("type_evidence"), Mapping)
                else ""
            ).casefold()
            if family != "identifier":
                continue
            pattern = _deterministic_identifier_pattern(column, field)
            if not pattern:
                continue
            investigations.append({
                "kind": "value_pattern",
                "table_name": table_name,
                "field_name": field,
                "pattern": pattern,
                "expectation_evidence": {
                    "source_type": "schema",
                    "source_ref": schema_ref,
                    "expectation": f"字段「{field}」为标识类字段，值应符合格式 {pattern}。",
                },
                "reason": f"标识类字段「{field}」按类型语义检查格式。",
                "source": "deterministic_candidate",
            })
            pattern_count += 1
            if pattern_count >= MAX_PER_KIND:
                break

    # referential_integrity / join_cardinality：已声明 foreign_keys
    for table_name, metadata in schema_by_table.items():
        for fk in (metadata.get("foreign_keys") or []):
            if not isinstance(fk, Mapping):
                continue
            from_field = str(fk.get("column") or fk.get("field_name") or "").strip()
            to_table = str(fk.get("referenced_table") or fk.get("target_table") or "").strip()
            to_field = str(
                fk.get("referenced_column") or fk.get("target_field")
                or fk.get("referenced_field") or ""
            ).strip()
            if not from_field or not to_table:
                continue
            if not to_field:
                to_keys = [
                    str(column.get("name") or column.get("field_name") or "").strip()
                    for column in (schema_by_table.get(to_table, {}).get("columns") or [])
                    if isinstance(column, Mapping)
                    and any(column.get(key) is True for key in IDENTITY_KEY_ATTRS)
                ]
                to_field = to_keys[0] if to_keys else ""
            if not to_field:
                continue
            relationship_key = f"fk:{table_name}.{from_field}->{to_table}.{to_field}"
            investigations.append({
                "kind": "referential_integrity",
                "from_table": table_name,
                "from_fields": [from_field],
                "to_table": to_table,
                "to_fields": [to_field],
                "relationship_key": relationship_key,
                "required": False,
                "reason": f"已声明外键 {table_name}.{from_field} → {to_table}.{to_field}，检查孤儿引用。",
                "source": "deterministic_candidate",
            })
            investigations.append({
                "kind": "join_cardinality",
                "from_table": table_name,
                "from_fields": [from_field],
                "to_table": to_table,
                "to_fields": [to_field],
                "relationship_key": relationship_key,
                # 不硬编码 expected_cardinality：外键的基数既可以是 one_to_one（1:1
                # 如 af_audit_record ↔ af_service_order）也可以是 many_to_one（N:1），
                # 只有 many_to_many（两端都不唯一）才是真正的 Join 扩张风险。
                "reason": f"已声明外键 {table_name}.{from_field} → {to_table}.{to_field}，检查 Join 基数。",
                "source": "deterministic_candidate",
            })
    return investigations


def _sample_values_look_numeric(preview: List[str]) -> bool:
    values = [item for item in (preview or []) if item not in (None, "")]
    if not values:
        return False
    numeric = 0
    for item in values:
        try:
            float(item)
            numeric += 1
        except (TypeError, ValueError):
            pass
    return numeric / len(values) >= 0.8


async def _profile_relational_quality_dimensions(
    db: AsyncSession,
    *,
    datasource: Any,
    dimensions: Iterable[str],
    access_diagnostics: Dict[str, Any],
    progress_callback: Any = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Run supported default dimensions through source-side aggregates."""

    datasource_type = str(getattr(datasource, "type", "") or "").strip().lower()
    if datasource_type in FILE_DATASOURCE_TYPES:
        return {}, {}
    from services.api_sources.identity import is_api_source_type

    if is_api_source_type(datasource_type):
        # API 源没有任意 SQL 能力，确定性画像走有界采样路径，不产生 pushdown 失败噪音
        return {}, {}
    from services.connector_manager import connector_manager
    from services.quality_execution.relational_executor import profile_relational_dimensions

    schema_by_table = await _load_schema_metadata(db, datasource.id)
    access_diagnostics["schema_table_count"] = len(schema_by_table)
    accuracy_rules = await _load_attribute_accuracy_rules(db, datasource.id) if "accuracy" in set(dimensions) else []
    try:
        connector = connector_manager.get_connector(datasource.type, datasource.config)
    except Exception as exc:
        access_diagnostics.setdefault("source_access_failures", []).append(
            {
                "error_code": "quality_source_connector_unavailable",
                "scope": "datasource",
                "table_name": "",
                "table_ref": "",
                "affected_table_count": len(schema_by_table),
                "error_type": type(exc).__name__,
                "message": str(exc)[:500],
            }
        )
        return {}, {
            "relational_pushdown": {
                "status": "not_checked",
                "error_code": "quality_source_connector_unavailable",
                "message": str(exc)[:500],
                "retryable": True,
            }
        }
    if not callable(getattr(connector, "execute_query", None)):
        awaitable_close = getattr(connector, "close", None)
        if callable(awaitable_close):
            try:
                close_result = awaitable_close()
                if hasattr(close_result, "__await__"):
                    await close_result
            except Exception:
                pass
        return {}, {
            "relational_pushdown": {
                "status": "not_checked",
                "error_code": "quality_source_aggregate_unsupported",
                "message": "当前关系型连接器未提供受控只读聚合执行能力。",
                "retryable": True,
            }
        }
    try:
        profiles, failures = await profile_relational_dimensions(
            connector,
            datasource_type=datasource_type,
            schema_by_table=schema_by_table,
            dimensions=set(dimensions),
            progress_callback=progress_callback,
            accuracy_rules=accuracy_rules,
        )
        failed_tables: set[str] = set()
        for failure in failures.values():
            if not isinstance(failure, Mapping):
                continue
            table_name = str(failure.get("table_name") or "").strip()
            if table_name:
                failed_tables.add(table_name)
                access_diagnostics.setdefault("source_access_failures", []).append(
                    {
                        "error_code": str(failure.get("error_code") or "quality_source_table_unavailable"),
                        "scope": "table",
                        "table_name": table_name,
                        "table_ref": table_name,
                        "error_type": "QualityQueryError",
                        "message": str(failure.get("message") or "源端质量聚合查询失败")[:500],
                    }
                )
            else:
                access_diagnostics.setdefault("source_access_failures", []).append(
                    {
                        "error_code": str(failure.get("error_code") or "quality_source_access_incomplete"),
                        "scope": "datasource",
                        "table_name": "",
                        "table_ref": "",
                        "affected_table_count": len(schema_by_table),
                        "error_type": "QualityQueryError",
                        "message": str(failure.get("message") or "关系型源端聚合未完成")[:500],
                    }
                )
        access_diagnostics.setdefault("accessed_tables", set()).update(
            set(schema_by_table).difference(failed_tables)
        )
        return profiles, failures
    finally:
        try:
            await connector.close()
        except Exception:
            logger.warning(
                "quality relational connector close failed for datasource=%s",
                datasource.id,
            )


async def adapter_profile_data_quality(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
    progress_callback: Any = None,
) -> Tuple[Dict[str, Any], str, bool]:
    """Profile selected data-quality dimensions through one governed tool."""
    from app.models import DataSource

    datasource_id = _resolve_datasource_id(payload)
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id or not datasource_id:
        return {
            "success": False,
            "completed": False,
            "error_code": "quality_project_scope_required",
            "error": "质量画像必须明确 project_id 和 datasource_id。",
            "retry_suggestion": "请从当前项目工作台重新发起质量评估。",
        }, "missing_params", False
    datasource_query = sa_select(DataSource).where(
        DataSource.id == int(datasource_id),
        DataSource.project_id == int(project_id),
    )
    datasource = (await db.execute(datasource_query)).scalar_one_or_none()
    if datasource is None:
        return {
            "success": False,
            "completed": False,
            "error_code": "quality_datasource_not_found",
            "error": "数据源不存在或不属于当前项目，无法执行质量画像。",
            "datasource_id": datasource_id,
            "retry_suggestion": "请先确认数据源仍存在并完成结构识别。",
        }, "quality_evidence_not_ready", False

    is_file_datasource = str(datasource.type or "").lower() in FILE_DATASOURCE_TYPES
    requested_scan_scope = str(payload.get("scan_scope") or "full").strip().lower()
    if requested_scan_scope not in {"full", "sample"}:
        requested_scan_scope = "full"
    background_full_scan = bool(payload.get("_quality_profile_background")) and requested_scan_scope == "full"
    reconciliation: Dict[str, Any] | None = None
    if is_file_datasource:
        reconciliation = await _reconcile_file_rows_for_quality(db, datasource)
        if background_full_scan and not reconciliation.get("complete"):
            pending_error = _pending_file_row_materialization_error(datasource) or _file_row_reconciliation_error(
                datasource, reconciliation
            )
            return pending_error, "quality_evidence_not_ready", False
        if (
            not background_full_scan
            and not reconciliation.get("complete")
            and int(reconciliation.get("expected_table_count") or 0) == 0
        ):
            # There is no Schema or bounded source evidence yet.  A sample
            # profile would be misleading; retain the explicit readiness
            # contract until structure recognition has produced a table.
            pending_error = _pending_file_row_materialization_error(datasource) or {
                "success": False,
                "completed": False,
                "error_code": "quality_file_rows_not_ready",
                "error": "文件型数据源尚未完成结构识别，暂时没有可用于质量画像的表和样本。",
                "datasource_id": int(datasource.id),
                "schema_ready": False,
                "rows_ready": False,
                "completion_pending": True,
                "next_required_op": None,
                "retry_suggestion": "请继续结构识别；无需重复执行全量物化。",
            }
            return pending_error, "quality_evidence_not_ready", False

    dimensions_value = payload.get("dimensions") if "dimensions" in payload else None
    has_explicit_investigations = bool(payload.get("investigations"))
    # A targeted investigation call should not silently repeat the expensive
    # six-dimension profile. Calls without investigations retain the complete-profile default.
    dimensions = (
        []
        if dimensions_value is None and has_explicit_investigations
        else list(QUALITY_DIMENSIONS)
        if dimensions_value is None
        else dimensions_value
    )
    if isinstance(dimensions, str):
        try:
            parsed_dimensions = json.loads(dimensions)
            dimensions = parsed_dimensions if isinstance(parsed_dimensions, list) else [dimensions]
        except json.JSONDecodeError:
            dimensions = [dimensions]
    dimensions = [str(item).strip() for item in dimensions if str(item).strip()]
    quality_schedule: Dict[str, Any] = {"status": "not_requested"}
    profiles: Dict[str, Any] = {}
    failures: Dict[str, Any] = {}
    access_diagnostics: Dict[str, Any] = {
        "schema_table_count": 0,
        "accessed_tables": set(),
        "source_access_failures": [],
    }
    deterministic_dimensions = {
        "completeness", "uniqueness", "validity", "identifiability",
        # 一致性：外键引用完整性（关系型源端聚合 / 文件型持久化行值域核验）
        "consistency",
        # 准确性：已确认业务规则（本体属性约束契约 enum/range/format）
        "accuracy",
    }
    requested_deterministic = [
        dimension for dimension in dimensions if dimension in deterministic_dimensions
    ]
    try:
        relational_profiles, relational_failures = ({}, {})
        if requested_scan_scope == "full":
            relational_profiles, relational_failures = await _profile_relational_quality_dimensions(
                db,
                datasource=datasource,
                dimensions=requested_deterministic,
                access_diagnostics=access_diagnostics,
                progress_callback=progress_callback,
            )
        profiles.update(relational_profiles)
        failures.update(relational_failures)
        remaining_deterministic = [
            dimension
            for dimension in requested_deterministic
            if dimension not in relational_profiles
        ]
        if is_file_datasource and remaining_deterministic:
            # 文件型数据源的一致性/准确性走持久化行流式核验，其余维度交给统一行扫描
            if "consistency" in remaining_deterministic:
                profiles.update(
                    await _profile_file_consistency(
                        db,
                        datasource,
                        access_diagnostics=access_diagnostics,
                        progress_callback=progress_callback,
                        full_scan=requested_scan_scope == "full" and (
                            not is_file_datasource or background_full_scan
                        ),
                    )
                )
            if "accuracy" in remaining_deterministic:
                profiles.update(
                    await _profile_file_accuracy(
                        db,
                        datasource,
                        access_diagnostics=access_diagnostics,
                        progress_callback=progress_callback,
                        full_scan=requested_scan_scope == "full" and (
                            not is_file_datasource or background_full_scan
                        ),
                    )
                )
            remaining_deterministic = [
                dimension
                for dimension in remaining_deterministic
                if dimension not in profiles
            ]
        if remaining_deterministic:
            profiles.update(
                await _profile_deterministic_quality_dimensions(
                    db,
                    datasource.id,
                    remaining_deterministic,
                    access_diagnostics=access_diagnostics,
                    progress_callback=progress_callback,
                    full_scan=requested_scan_scope == "full" and (
                        not is_file_datasource or background_full_scan
                    ),
                )
            )
        # API 源专属质量事实：采样/总量/分页完整性/时延/契约覆盖/观测时间
        from services.api_sources.identity import is_api_source_type as _is_api_source_type

        if _is_api_source_type(str(datasource.type or "")):
            profiles["api_source_facts"] = await _build_api_source_facts(
                db,
                datasource,
                access_diagnostics=access_diagnostics,
            )
    except Exception as exc:
        logger.error(
            "deterministic quality profile failed for datasource=%s: %s",
            datasource.id,
            exc,
            exc_info=True,
        )
        for dimension in requested_deterministic:
            failures[dimension] = {
                "status": "failed",
                "result": {"error": str(exc), "retryable": True},
            }
    for dimension in dimensions:
        if dimension not in deterministic_dimensions and dimension not in {"accuracy", "consistency"}:
            failures[dimension] = {"error": "当前维度暂无确定性画像工具"}
    profiles.update(_derive_semantic_quality_profiles(dimensions, profiles))
    for dimension in list(failures):
        if dimension in profiles:
            failures.pop(dimension, None)
    source_access_failures = [
        dict(item)
        for item in access_diagnostics.get("source_access_failures") or []
        if isinstance(item, Mapping)
    ]
    accessed_tables = {
        str(item).strip()
        for item in access_diagnostics.get("accessed_tables") or set()
        if str(item).strip()
    }
    schema_table_count = int(access_diagnostics.get("schema_table_count") or 0)
    scanned_table_count = len(accessed_tables)
    coverage_complete = not source_access_failures and (
        schema_table_count == 0 or scanned_table_count >= schema_table_count
    )
    # 体量与新鲜度事实（所有源类型）+ 观测基线回写
    profiles["volume_freshness"] = await _profile_volume_freshness(
        db,
        datasource,
        coverage_complete=coverage_complete,
    )
    if coverage_complete:
        try:
            await _persist_volume_baseline(db, datasource)
        except Exception:
            logger.warning(
                "quality volume baseline persist failed for datasource=%s",
                datasource.id,
                exc_info=True,
            )
    # 多源业务口径一致性（业务中心建模前置事实）
    try:
        domain_consistency = await _profile_attribute_domain_consistency(
            db,
            datasource,
            sample_limit=_quality_sample_limit(datasource),
        )
        if domain_consistency.get("group_count"):
            profiles["attribute_domain_consistency"] = domain_consistency
    except Exception:
        logger.warning(
            "attribute domain consistency profile failed for datasource=%s",
            datasource.id,
            exc_info=True,
        )
    # 依赖与关系候选发现（候选依据，不进评分主链路）
    dependency_conflict_investigations: List[Dict[str, Any]] = []
    try:
        dependency_candidates = await _profile_dependency_candidates(
            db,
            datasource,
            sample_limit=_quality_sample_limit(datasource),
        )
        if (
            dependency_candidates.get("fd_count")
            or dependency_candidates.get("cross_table_count")
            or dependency_candidates.get("conflict_count")
        ):
            profiles["dependency_candidates"] = dependency_candidates
        # 身份冲突候选 → functional_dependency 调查：确定性发现「同一身份字段 → 多个属性值」
        # 冲突，转成交由确定性执行器验证的调查，验证确认后写成可定位的身份冲突问题。
        for conflict in (dependency_candidates.get("identity_conflict_candidates") or [])[:20]:
            determinant = str(conflict.get("determinant") or "").strip()
            dependent = str(conflict.get("dependent") or "").strip()
            table_name = str(conflict.get("table") or "").strip()
            if not determinant or not dependent or not table_name:
                continue
            dependency_conflict_investigations.append({
                "kind": "functional_dependency",
                "table_name": table_name,
                "determinant_fields": [determinant],
                "dependent_fields": [dependent],
                "business_object": str(conflict.get("business_object") or "").strip(),
                "reason": (
                    f"确定性扫描发现身份字段「{conflict.get('determinant_label') or determinant}」"
                    f"对「{conflict.get('dependent_label') or dependent}」存在 "
                    f"{conflict.get('conflict_group_count')} 组冲突取值。"
                )[:240],
                "source": "deterministic_conflict_candidate",
            })
    except Exception:
        logger.warning(
            "dependency candidate discovery failed for datasource=%s",
            datasource.id,
            exc_info=True,
        )
    # 确定性语义调查发现：粒度重复/枚举漂移/文本/时间逆序/值格式/关系完整性
    deterministic_investigations: List[Dict[str, Any]] = []
    try:
        deterministic_investigations = await _profile_deterministic_investigations(
            db,
            datasource,
            sample_limit=_quality_sample_limit(datasource),
        )
    except Exception:
        logger.warning(
            "deterministic semantic investigation discovery failed for datasource=%s",
            datasource.id,
            exc_info=True,
        )
    # 业务口径候选材料：随报告快照保存为只读建模材料，不直接生效；
    # 建模时由 AI 结合这些数据事实与业务语义提议属性约束，用户确认后写回契约。
    try:
        material_rows, _material_scope = await _load_quality_rows(
            db,
            datasource.id,
            limit_per_table=_quality_sample_limit(datasource),
        )
        material_schema = await _load_schema_metadata(db, datasource.id)
        suggestion_items = _derive_constraint_suggestions(material_rows, material_schema)
        profiles["constraint_suggestions"] = {
            "metric_key": "constraint_suggestions",
            "evidence_basis": "bounded_sample",
            "count": len(suggestion_items),
            "enum_count": sum(1 for item in suggestion_items if item["kind"] == "enum"),
            "length_count": sum(1 for item in suggestion_items if item["kind"] == "length"),
            "range_count": sum(1 for item in suggestion_items if item["kind"] == "range"),
            "distribution_count": sum(1 for item in suggestion_items if item["kind"] == "distribution"),
            "items": suggestion_items[:80],
            "basis": "Schema/业务语义/数据画像三层依据的约束候选，随报告保存为建模材料；不直接生效。",
        }
    except Exception:
        logger.warning(
            "constraint suggestion material failed for datasource=%s",
            datasource.id,
            exc_info=True,
        )
    if source_access_failures:
        failures["source_access"] = {
            "status": "partial",
            "error_code": "quality_source_access_incomplete",
            "retryable": True,
            "failed_table_count": len([
                item for item in source_access_failures if item.get("scope") == "table"
            ]),
            "failure_count": len(source_access_failures),
            "message": "部分源表当前不可访问，本次画像已保留可读取表的结果，但不能视为完整评估。",
        }
    explicit_investigations = _normalize_quality_investigations(
        payload.get("investigations")
    )
    generated_investigations: List[Dict[str, Any]] = []
    generated_investigations.extend(dependency_conflict_investigations)
    generated_investigations.extend(deterministic_investigations)
    if project_id and payload.get("ontology_id"):
        try:
            generated_investigations = await _load_saved_relationship_investigations(
                db,
                project_id=int(project_id),
                ontology_id=payload.get("ontology_id"),
            )
            schema_names = set((await _load_schema_metadata(db, datasource.id)).keys())
            # 派生出的检查一律是逐连接对的 referential_integrity / join_cardinality：
            # 只保留两端表都在该数据源 schema 里的，避免拿别的数据源的表去查。
            generated_investigations = [
                item
                for item in generated_investigations
                if str(item.get("from_table") or "") in schema_names
                and str(item.get("to_table") or "") in schema_names
            ]
        except Exception as exc:
            logger.warning(
                "quality relationship investigation derivation failed for project=%s: %s",
                project_id,
                type(exc).__name__,
            )
    investigations = _merge_quality_investigations(
        explicit_investigations,
        generated_investigations,
    )
    if investigations:
        profiles["investigations"] = await _profile_downstream_readiness_investigations(
            db,
            datasource=datasource,
            investigations=investigations,
            full_scan=not is_file_datasource or background_full_scan,
        )
        _reconcile_identifiability_profile(profiles)
    deterministic_count = len([
        key for key in profiles
        if key in {"completeness", "uniqueness", "validity", "identifiability"}
        and isinstance(profiles.get(key), Mapping)
        and profiles[key].get("score") is not None
        and str(profiles[key].get("status") or "pass").strip().lower()
        not in {"not_checked", "error", "failed"}
    ])
    deterministic_scopes = {
        str((profiles.get(key) or {}).get("scan_scope") or "").strip()
        for key in ("completeness", "uniqueness", "validity", "identifiability")
        if isinstance(profiles.get(key), Mapping)
    }
    investigation_profile = profiles.get("investigations")
    checked_investigation_count = 0
    not_checked_investigation_count = 0
    invalid_investigation_count = 0
    if isinstance(investigation_profile, Mapping):
        deterministic_scopes.add(
            str(investigation_profile.get("scan_scope") or "unknown").strip()
        )
        checked_investigation_count = min(
            len(investigations),
            _coerce_positive_int(investigation_profile.get("checked_count")),
        )
        not_checked_investigation_count = min(
            len(investigations),
            _coerce_positive_int(investigation_profile.get("not_checked_count")),
        )
        invalid_investigation_count = min(
            len(investigations),
            _coerce_positive_int(investigation_profile.get("invalid_count")),
        )
    if "sample" in deterministic_scopes:
        scan_scope = "sample"
        scope_summary = "当前确定性扫描基于可访问样本行；所有问题会标注抽样范围，不能替代全量质量审计。"
        scope_highlight = "抽样口径已标注"
    elif "full" in deterministic_scopes:
        scan_scope = "full"
        scope_summary = "当前确定性扫描基于系统已持久化的可访问数据全量；问题行数按当前数据源全量范围统计。"
        scope_highlight = "全量口径"
    else:
        scan_scope = "unknown"
        scope_summary = "当前确定性扫描范围未明确；请重新执行质量评估并确认抽样或全量口径。"
        scope_highlight = "口径待确认"
    investigation_summary = (
        f"{len(investigations)} 项定向调查中 "
        f"{checked_investigation_count} 项已检查、"
        f"{not_checked_investigation_count} 项尚未检查"
    )
    if invalid_investigation_count:
        investigation_summary += f"、{invalid_investigation_count} 项参数无效"
    coverage_summary = (
        "全部已登记表均已读取。"
        if coverage_complete
        else f"{len(source_access_failures)} 项源数据读取失败；已保留其余可读取表结果，本次画像不完整。"
    )
    dimension_count = len([key for key in profiles if key in QUALITY_DIMENSIONS])
    investigation_only = dimension_count == 0 and bool(investigations)
    if investigation_only:
        result_summary = f"已完成定向调查；{investigation_summary}；{coverage_summary}"
        display_title = "数据质量定向调查"
        display_summary = f"{investigation_summary}；{coverage_summary}"
        highlights = [
            f"{checked_investigation_count}/{len(investigations)} 项已检查",
            scope_highlight,
            f"{scanned_table_count}/{schema_table_count} 张表已读取",
        ]
    else:
        result_summary = (
            f"已生成 {dimension_count} 个维度画像，其中 {deterministic_count} 个维度取得可计分确定性依据；"
            f"{investigation_summary}；{scope_summary}{coverage_summary}"
        )
        display_title = "数据质量画像"
        display_summary = (
            f"已生成 {dimension_count} 个维度画像，其中 {deterministic_count} 个维度取得可计分依据；"
            f"{investigation_summary}；{coverage_summary}"
        )
        highlights = [
            f"{dimension_count} 个维度",
            f"{checked_investigation_count}/{len(investigations)} 项调查已检查",
            scope_highlight,
            f"{scanned_table_count}/{schema_table_count} 张表已读取",
        ]
    quality_profile_status = (
        "completed"
        if background_full_scan
        else str(quality_schedule.get("status") or "sample")
    )
    full_scan_pending = bool(
        is_file_datasource
        and not background_full_scan
        and quality_profile_status in {"waiting_materialization", "queued", "running", "failed"}
    )
    # 「本次请求是否真的产出了画像」不能只看 profiles 非空：`volume_freshness`、
    # `constraint_suggestions` 这类辅助事实对所有源类型无条件写入，会让"显式传空
    # dimensions 且没有调查项"的调用被报成 success/completed（2026-09-17 修，见 R9）。
    requested_profile_produced = bool(
        dimension_count or investigations or generated_investigations
    )
    profile_delivered = bool(
        requested_profile_produced or full_scan_pending or background_full_scan
    )
    return {
        "success": profile_delivered and not failures and coverage_complete,
        "profiles": profiles,
        "failures": failures,
        "coverage_complete": coverage_complete,
        "schema_table_count": schema_table_count,
        "scanned_table_count": scanned_table_count,
        "source_access_failure_count": len(source_access_failures),
        "source_access_failures": source_access_failures,
        "dimension_count": dimension_count,
        "deterministic_dimension_count": deterministic_count,
        "investigation_count": len(investigations),
        "generated_relationship_investigation_count": len(generated_investigations),
        "checked_investigation_count": checked_investigation_count,
        "not_checked_investigation_count": not_checked_investigation_count,
        "invalid_investigation_count": invalid_investigation_count,
        "scan_scope": scan_scope,
        "summary": result_summary,
        "display": {
            "title": display_title,
            "summary": display_summary,
            "highlights": highlights,
            "metrics": {
                "dimension_count": dimension_count,
                "deterministic_dimension_count": deterministic_count,
                "investigation_count": len(investigations),
                "checked_investigation_count": checked_investigation_count,
                "not_checked_investigation_count": not_checked_investigation_count,
                "invalid_investigation_count": invalid_investigation_count,
                "failure_count": len(failures),
                "scan_scope": scan_scope,
                "coverage_complete": coverage_complete,
                "schema_table_count": schema_table_count,
                "scanned_table_count": scanned_table_count,
                "source_access_failure_count": len(source_access_failures),
            },
            "action_links": [],
        },
        "full_scan_pending": full_scan_pending,
        "quality_profile_status": quality_profile_status,
        "quality_profile_task_id": quality_schedule.get("task_id") if not background_full_scan else None,
        "quality_profile_error": quality_schedule.get("error") if not background_full_scan else None,
    }, "completed" if profile_delivered else "failed", profile_delivered


async def adapter_investigate_data_quality(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Run only explicit, bounded investigations from a Harness turn."""

    investigations = _normalize_quality_investigations(payload.get("investigations"))
    ontology_id = int(payload.get("ontology_id") or 0)
    if not investigations and ontology_id <= 0:
        return {
            "success": False,
            "error_code": "quality_investigations_required",
            "error": "质量结果深入调查必须提供结构化 investigations 或明确的 ontology_id。",
            "retryable": False,
        }, "invalid_investigations", False
    return await adapter_profile_data_quality(
        db,
        payload={
            **payload,
            "dimensions": [],
            "investigations": investigations,
        },
        conversation=conversation,
        session_id=session_id,
    )


def _derive_semantic_quality_profiles(
    requested_dimensions: Iterable[str],
    profiles: Mapping[str, Any],
) -> Dict[str, Any]:
    requested = {str(item) for item in requested_dimensions}
    derived: Dict[str, Any] = {}
    completeness = _coerce_score((profiles.get("completeness") or {}).get("score"))
    uniqueness = _coerce_score((profiles.get("uniqueness") or {}).get("score"))
    validity = _coerce_score((profiles.get("validity") or {}).get("score"))
    if "accuracy" in requested and "accuracy" not in profiles:
        validity_score = (profiles.get("validity") or {}).get("score")
        derived["accuracy"] = {
            "metric_key": "accuracy",
            "score": None,
            "proxy_score": validity if validity_score is not None else None,
            "status": "not_checked",
            "basis": "以字段类型、格式和值域有效性作为可计算代理；业务真实性由 Agent 结合样本和语义继续诊断。",
            "source_metrics": ["validity"],
            "evidence_basis": "sample_proxy",
            "evidence_gap": "缺少业务规则、权威参考或对账事实；代理值不进入权威评分。",
        }
    if "consistency" in requested and "consistency" not in profiles:
        basis_scores = [
            score for key, score in (
                ("completeness", (profiles.get("completeness") or {}).get("score")),
                ("uniqueness", (profiles.get("uniqueness") or {}).get("score")),
                ("validity", (profiles.get("validity") or {}).get("score")),
            ) if key in profiles and score is not None
        ]
        derived["consistency"] = {
            "metric_key": "consistency",
            "score": None,
            "proxy_score": round(sum(basis_scores) / len(basis_scores), 1) if basis_scores else None,
            "status": "not_checked",
            "basis": "以完整性、唯一性和有效性作为结构一致性的可计算代理；跨表业务一致性由 Agent 结合 Schema 与样本解释。",
            "source_metrics": ["completeness", "uniqueness", "validity"],
            "evidence_basis": "sample_proxy",
            "evidence_gap": "缺少跨字段、跨表、函数依赖或 Join 约束；代理值不进入权威评分。",
        }
    return derived


_QUALITY_OPERATION_ISSUE_PREVIEW_LIMIT = 10


def _compact_quality_operation_result(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Bound Agent context without changing the persisted report contract."""

    compact = dict(payload)
    issues = compact.pop("issues", None)
    if not isinstance(issues, list):
        return compact
    compact["issue_count"] = len(issues)
    compact["issue_preview"] = issues[:_QUALITY_OPERATION_ISSUE_PREVIEW_LIMIT]
    compact["issues_truncated"] = len(issues) > _QUALITY_OPERATION_ISSUE_PREVIEW_LIMIT
    return compact


async def adapter_apply_quality_report_operations(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Assemble or persist quality reports through one governed operation tool."""
    operation = str(payload.get("op") or payload.get("operation") or "").strip()
    operation_aliases = {
        "assemble_quality_report": "assemble",
        "persist_quality_report": "persist",
    }
    operation = operation_aliases.get(operation, operation)
    payload = {**payload, "op": operation}
    if operation == "assemble":
        result, status, success = await adapter_assemble_quality_report(
            db,
            payload=payload,
            conversation=conversation,
            session_id=session_id,
        )
        return (
            _compact_quality_operation_result(result) if success else result,
            status,
            success,
        )
    if operation == "persist":
        result, status, success = await adapter_persist_quality_report(
            db,
            payload=payload,
            conversation=conversation,
            session_id=session_id,
        )
        return (
            _compact_quality_operation_result(result) if success else result,
            status,
            success,
        )
    if operation == "assemble_and_persist":
        assembled, status, success = await adapter_assemble_quality_report(db, payload=payload, conversation=conversation, session_id=session_id)
        if not success:
            return assembled, status, success
        merged = {**payload, **assembled}
        result, status, success = await adapter_persist_quality_report(
            db,
            payload=merged,
            conversation=conversation,
            session_id=session_id,
        )
        return (
            _compact_quality_operation_result(result) if success else result,
            status,
            success,
        )
    return {
        "success": False,
        "error": f"不支持的质量报告操作: {operation}",
        "allowed_ops": ["assemble", "persist", "assemble_and_persist"],
    }, "failed", False


async def adapter_configure_quality_identity(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """确认某表业务键，或明确该表不参与身份/唯一性校验（治本）。"""
    del session_id
    from app.models import DataSource, TableSchema

    op = str(payload.get("op") or payload.get("operation") or "").strip()
    if op not in {"set_identity_key", "clear_identity_key", "exclude_from_identity_check"}:
        return {
            "success": False,
            "error": "op 必须是 set_identity_key / clear_identity_key / exclude_from_identity_check。",
            "allowed_ops": ["set_identity_key", "clear_identity_key", "exclude_from_identity_check"],
        }, "invalid_params", False
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    datasource_id = payload.get("datasource_id")
    table_name = str(payload.get("table_name") or "").strip()
    if not project_id or not datasource_id or not table_name:
        return {
            "success": False,
            "error": "缺少 project_id / datasource_id / table_name。",
        }, "missing_params", False

    datasource = (
        await db.scalar(
            sa_select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    )
    if datasource is None:
        return {
            "success": False,
            "error": "数据源不存在或不属于当前项目。",
        }, "not_found", False

    schema = (
        await db.scalar(
            sa_select(TableSchema).where(
                TableSchema.data_source_id == int(datasource_id),
                TableSchema.table_name == table_name,
            )
        )
    )
    if schema is None:
        return {
            "success": False,
            "error_code": "quality_identity_table_not_found",
            "error": "该数据源中找不到对应表，无法配置业务键。",
        }, "not_found", False

    config = dict(datasource.config or {})
    user_id = payload.get("current_user_id") or payload.get("user_id")
    reason = str(payload.get("reason") or "").strip()

    if op == "clear_identity_key":
        from services.table_identity import clear_table_identity

        clear_table_identity(schema, config=config)
        datasource.config = config
        await db.commit()
        return {
            "success": True,
            "op": "clear_identity_key",
            "datasource_id": int(datasource_id),
            "table_name": table_name,
            "field_names": [],
            "reason": reason,
            "business_refresh_events": ["data_access_quality_refreshed"],
        }, "completed", True

    if op == "set_identity_key":
        from services.table_identity import apply_table_identity, clear_table_identity

        field_names = [
            str(field).strip()
            for field in (payload.get("field_names") or [])
            if str(field or "").strip()
        ]
        identity_keys = dict(config.get("quality_identity_keys") or {})
        if not field_names:
            # 清空业务键：与页面 HTTP 入口对齐（两边都支持"取消已确认的业务键"）。
            # 表级主键腾空、列级 business_key 标记清除；DDL 的 columns[].primary_key 不动。
            clear_table_identity(schema, config=config)
            datasource.config = config
            await db.commit()
            return {
                "success": True,
                "op": "clear_identity_key",
                "datasource_id": int(datasource_id),
                "table_name": table_name,
                "field_names": [],
                "reason": reason,
                "business_refresh_events": ["data_access_quality_refreshed"],
            }, "completed", True

        # 表级 primary_key 与列级 business_key 一起写（唯一入口，见 services/table_identity.py）。
        applied = apply_table_identity(
            schema,
            field_names,
            note=reason,
            confirmed_by=int(user_id) if user_id else None,
            confirmed_at=utc_now_iso(),
        )
        if not applied["applied"]:
            return {
                "success": False,
                "error_code": "quality_identity_field_not_found",
                "error": applied.get("error") or "字段不存在",
            }, "invalid_params", False
        identity_keys[table_name] = {
            "fields": applied["fields"],
            "note": reason,
            "confirmed_by": int(user_id) if user_id else None,
            "confirmed_at": utc_now_iso(),
        }
        config["quality_identity_keys"] = identity_keys
        # 确认过的表不再保留「排除身份校验」——否则两个配置会互相打架
        exclusions = dict(config.get("quality_identity_check_exclusions") or {})
        if exclusions.pop(table_name, None) is not None:
            config["quality_identity_check_exclusions"] = exclusions
        datasource.config = config
        await db.commit()
        # 唯一性/空值校验：只对持久化行能算，重复/空值只提示不阻断（用户可能有正当理由）
        from services.table_identity import verify_identity_fields

        verification = await verify_identity_fields(
            db,
            datasource=datasource,
            table_name=table_name,
            fields=applied["fields"],
        )
        return {
            "success": True,
            "op": "set_identity_key",
            "datasource_id": int(datasource_id),
            "table_name": table_name,
            "field_names": applied["fields"],
            "dropped_fields": applied.get("dropped_fields") or [],
            "reason": reason,
            # 已写入 table_schemas.primary_key（健康检查/身份就绪/发布都读它），不是只写配置。
            "primary_key_synced": True,
            # 唯一性/空值风险：status=verified_unique / duplicates / empty_values /
            # empty_table / not_verified（在线库源没有行数据可校验）
            "identity_verification": verification,
            # 行身份口径：row_key 在行写入时按当时的业务键算一次，历史行不会因配置变化自动重算。
            # 不写清楚的话，AI 回读看到 row_key 仍是 physical:* 会误判"配置没生效"并反复重试
            # （conv_6115f5f237e6 就是这样重试了两次）。
            "row_identity_note": (
                "业务键已写入表结构（primary_key）。历史行的行身份（DatasourceRow.row_key）"
                "只在重导或显式重算时按新业务键重建，当前仍是 physical:<表>:row:<n> 属于预期，"
                "不代表配置失败；下游发布/同步读的是 primary_key，不受影响。"
            ),
            "business_refresh_events": ["data_access_quality_refreshed"],
        }, "completed", True

    # op == "exclude_from_identity_check"
    exclusions = dict(config.get("quality_identity_check_exclusions") or {})
    exclusions[table_name] = {
        "excluded": True,
        "note": reason,
        "by": int(user_id) if user_id else None,
        "at": utc_now_iso(),
    }
    config["quality_identity_check_exclusions"] = exclusions
    # 排除身份校验时清除已确认的业务键：两个配置不能同时生效
    identity_keys = dict(config.get("quality_identity_keys") or {})
    if identity_keys.pop(table_name, None) is not None:
        config["quality_identity_keys"] = identity_keys
    datasource.config = config
    await db.commit()
    return {
        "success": True,
        "op": "exclude_from_identity_check",
        "datasource_id": int(datasource_id),
        "table_name": table_name,
        "reason": reason,
        "business_refresh_events": ["data_access_quality_refreshed"],
    }, "completed", True


async def adapter_resolve_quality_findings(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """把质量发现标记为已处理/忽略，或重新打开（治标兜底）。"""
    del session_id
    from app.models import GovernanceQualityFinding

    finding_id = str(payload.get("finding_id") or "").strip()
    status = str(payload.get("status") or "").strip()
    if not finding_id:
        return {
            "success": False,
            "error_code": "quality_finding_id_required",
            "error": "缺少质量发现标识。",
        }, "missing_params", False
    if status not in {"acknowledged", "ignored", "reopen"}:
        return {
            "success": False,
            "error": "status 必须是 acknowledged/ignored/reopen。",
            "allowed_statuses": ["acknowledged", "ignored", "reopen"],
        }, "invalid_params", False
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return {
            "success": False,
            "error": "缺少 project_id。",
        }, "missing_params", False

    finding = (
        await db.scalar(
            sa_select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.finding_id == finding_id,
                GovernanceQualityFinding.project_id == int(project_id),
            )
        )
    )
    if finding is None:
        return {
            "success": False,
            "error_code": "quality_finding_not_found",
            "error": "质量发现不存在或不属于当前项目。",
        }, "not_found", False

    target_status = "open" if status == "reopen" else status
    finding.status = target_status
    finding.resolved_at = utc_now() if target_status in {"acknowledged", "ignored"} else None
    source_ref = dict(finding.source_ref or {})
    note = str(payload.get("note") or "").strip()
    user_id = payload.get("current_user_id") or payload.get("user_id")
    if note:
        source_ref.update({
            "resolution_note": note,
            "resolution_note_at": utc_now_iso(),
            "resolution_note_by": int(user_id) if user_id else None,
        })
    elif target_status == "open":
        source_ref.pop("resolution_note", None)
        source_ref.pop("resolution_note_at", None)
        source_ref.pop("resolution_note_by", None)
    finding.source_ref = source_ref
    finding.updated_at = utc_now()
    await db.commit()
    return {
        "success": True,
        "finding_id": finding_id,
        "status": target_status,
        "note": note,
        "business_refresh_events": ["data_access_quality_refreshed"],
    }, "completed", True
