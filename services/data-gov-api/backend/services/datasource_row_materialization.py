"""Background materialization for large local structured files.

Schema recognition only needs a bounded representative sample.  Full file-row
ingestion is intentionally performed by a Celery worker with its own database
session so a conversational/API session never owns a multi-minute import.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm.attributes import flag_modified

from app.database import AsyncSessionLocal
from app.config import settings
from app.log_config import get_logger
from app.models import DataSource, DatasourceRow, TableSchema
from services.data_access_schema_cache import (
    mark_datasource_schema_recognized,
    update_schema_recognition_state,
)
from services.data_access_schema_refresh import (
    _file_connector_config,
    _import_datasource_rows,
    _schema_recognition_layout_fingerprint,
    _sync_confirmed_logical_tables,
    _sync_persisted_file_row_counts,
    build_schema_recognition_acceptance_report,
)
from services.file_import_segmentation import (
    import_segment_rows,
    signature_matches,
)
from services.schema_field_semantics import schema_semantic_field_counts
from services.tasks.celery_app import celery_app, is_celery_runtime_available


logger = get_logger(__name__)

# 说明/报告/字典类表名（含英文技术名）：这些表本来就**不该有数据行**，
# 重导会主动跳过对应 Sheet，所以不能要求它们"有行"（见 `_empty_table_names_allowed`）。
_DOCUMENT_TABLE_NAME_RE = re.compile(
    r"(readme|check|report|summary|dictionary|说明|简介|概述|目录|文档|指南|介绍|索引"
    r"|帮助|备注|检查|校验|报告|清单|汇总|统计|口径|字典)",
    re.IGNORECASE,
)

FILE_ROW_MATERIALIZATION_TASK = "datagov.datasource_rows.materialize"
_FILE_TYPES = {"excel", "csv", "json", "parquet", "tsv", "sql"}
_PROGRESS_COMMIT_ROWS = 20_000
# 文件导入准入自动处置：问题行占比不超过此阈值时自动排除问题行继续导入，
# 不再打断用户确认；超过阈值时仍暂停等待人工决策（避免静默丢弃大量数据）。


def _admission_report_evidence(inspection: dict[str, Any]) -> dict[str, Any]:
    """仅保存限量问题定位与全量聚合计数，不复制原始行值或含重复值的报错。"""
    from services.file_import_admission_service import sanitize_file_import_inspection

    sanitized = sanitize_file_import_inspection({
        **inspection, "issues": inspection.get("issue_samples") or inspection.get("issues") or [],
    })
    samples = sanitized.get("issue_samples") or []
    summaries = inspection.get("issue_summary") or []
    safe_samples = []
    for item in samples[:50]:
        code = str(item.get("code") or "")[:100]
        field = str(item.get("field") or "")[:256] or None
        safe_samples.append({
            "table_name": str(item.get("table_name") or "")[:256],
            "code": code, "field": field,
            "row_index": int(item.get("row_index") or 0),
            "message": {
                "duplicate_identity": "业务身份字段组合值重复",
                "identity_value_missing": "业务身份字段为空",
                "type": "字段值不符合声明类型",
                "possible_layout_note": "疑似说明、备注或尾注行",
            }.get(code, "准入校验未通过"),
        })
    return {
        "issue_samples": safe_samples,
        "issue_summary": [
            {"table_name": str(item.get("table_name") or "")[:256],
             "code": str(item.get("code") or "")[:100],
             "field": str(item.get("field") or "")[:256] or None,
             "row_count": int(item.get("row_count") or 0)}
            for item in summaries[:200]
        ],
        "issue_count": int(inspection.get("issue_count") or len(samples)),
        "issues_truncated": bool(inspection.get("issues_truncated") or len(samples) > 50),
        "issue_summary_group_count": len(summaries),
        "issue_summary_truncated": len(summaries) > 200,
    }


class _ResumedAdmissionCollector:
    """断点续导时替身准入收集器：直接回放持久化的检查结论，不重新扫描。"""

    def __init__(self, inspection: dict[str, Any]) -> None:
        self._inspection = dict(inspection or {})

    async def finalize(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._inspection

    async def add_rows(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("断点续导不应重新执行准入扫描")

    async def close(self) -> None:
        return None


def _resumable_segmented_checkpoint(
    datasource: DataSource,
    table_schemas: list[TableSchema],
) -> dict[str, Any] | None:
    """Return a valid in-progress segmented checkpoint, or ``None``.

    断点必须同时满足：状态 in_progress、已提交行数 > 0、布局指纹未变、
    Schema 快照未变、来源文件签名未变。任何一项不满足都放弃续导，走
    常规重新导入（重新准入决策或复用已批准的决策）。
    """
    processing = _processing_state(datasource)
    checkpoint = processing.get("segmented_import")
    if not isinstance(checkpoint, dict):
        return None
    if str(checkpoint.get("status") or "") != "in_progress":
        return None
    if int(checkpoint.get("committed_rows") or 0) <= 0:
        return None
    if str(checkpoint.get("layout_fingerprint") or "") != str(
        _schema_recognition_layout_fingerprint(table_schemas) or ""
    ):
        logger.warning(
            "discard segmented checkpoint: layout fingerprint changed datasource=%s",
            getattr(datasource, "id", None),
        )
        return None
    if int(checkpoint.get("schema_snapshot_id") or 0) != int(
        getattr(datasource, "current_schema_snapshot_id", None) or 0
    ):
        logger.warning(
            "discard segmented checkpoint: schema snapshot changed datasource=%s",
            getattr(datasource, "id", None),
        )
        return None
    if not signature_matches(
        checkpoint.get("source_file"),
        _file_connector_config(datasource, int(getattr(datasource, "project_id", None) or 0)),
    ):
        logger.warning(
            "discard segmented checkpoint: source file changed datasource=%s",
            getattr(datasource, "id", None),
        )
        return None
    return dict(checkpoint)


@asynccontextmanager
async def _file_row_materialization_lock(db: Any, datasource_id: int):
    """Serialize full-row replacement for one datasource across task commits."""
    async_bind = getattr(db, "bind", None)
    dialect = getattr(getattr(async_bind, "dialect", None), "name", "")
    if async_bind is None or dialect != "postgresql":
        yield
        return

    lock_key = 4_300_000_000 + int(datasource_id)
    async with async_bind.connect() as lock_connection:
        # 大文件导入可能持续数分钟，而锁连接在此期间一直处于
        # idle-in-transaction 状态；本地/离线部署的
        # idle_in_transaction_session_timeout 会在导入中途杀掉该连接，
        # 最终 pg_advisory_unlock 抛 "connection is closed"。锁连接只做
        # 加锁/解锁，为它单独关闭 idle-in-transaction 超时是安全的。
        try:
            await lock_connection.execute(text("SET idle_in_transaction_session_timeout = 0"))
        except Exception:
            logger.warning(
                "unable to disable idle-in-transaction timeout on lock connection; "
                "long imports may fail at unlock",
                exc_info=True,
            )
        await lock_connection.execute(
            text("SELECT pg_advisory_lock(:lock_key)"),
            {"lock_key": lock_key},
        )
        try:
            yield
        finally:
            await lock_connection.execute(
                text("SELECT pg_advisory_unlock(:lock_key)"),
                {"lock_key": lock_key},
            )


def enqueue_file_row_materialization(
    *,
    project_id: int,
    datasource_id: int,
    task_id: str | None = None,
) -> dict[str, Any]:
    """Queue a full-row import; never fall back to API-session execution."""
    queue_name = str(settings.FILE_ROW_MATERIALIZATION_QUEUE).strip()
    if celery_app is None or not is_celery_runtime_available(queue_name):
        raise RuntimeError("file row materialization worker is not available")
    requested_task_id = str(task_id or uuid4())
    try:
        result = celery_app.send_task(
            FILE_ROW_MATERIALIZATION_TASK,
            kwargs={
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
            },
            queue=queue_name,
            task_id=requested_task_id,
        )
    except Exception as exc:
        raise RuntimeError("failed to submit file row materialization task") from exc
    return {
        "task_id": requested_task_id or str(result.id),
        "status": "PENDING",
        "queue": queue_name,
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
    }


def _processing_state(datasource: DataSource) -> dict[str, Any]:
    state = (datasource.config or {}).get("excel_processing")
    return dict(state) if isinstance(state, dict) else {}


def _set_processing_state(datasource: DataSource, **updates: Any) -> dict[str, Any]:
    state = _processing_state(datasource)
    state.update(updates)
    datasource.config = {
        **dict(datasource.config or {}),
        "excel_processing": state,
    }
    return state


def _looks_like_document_table_name(table_name: str) -> bool:
    """说明/报告/字典类表名（含英文技术名，如 `data_quality_check`）。

    2026-10-15 真机 ds 41：旧导入遗留了一张 `data_quality_check`（`row_count=0`）的 schema，
    而重导会**跳过**该 Sheet（`_is_document_like_sheet`）→ 该表永远 0 行 → 若把它当"缺失表"，
    `reconcile` 就永不 complete，报告/处理态也不会回写（又一次"陈旧记录锁死自愈"）。
    """
    name = str(table_name or "").strip()
    if not name:
        return False
    return bool(_DOCUMENT_TABLE_NAME_RE.search(name))


def _empty_table_names_allowed(
    datasource: DataSource,
    expected_counts: dict[str, int | None],
) -> set[str]:
    """Return declared empty tables that are safe to accept as complete.

    A zero row count is meaningful only after the full file import has reached
    its terminal state.  Before then it may simply be an unknown/preview
    count, so treating it as complete would hide a missing table.

    例外（2026-10-15）：**说明/报告/字典类**的空表无论如何都接受——它们本来就不该有数据行，
    而且重导会主动跳过这些 Sheet，要求它们"有行"等于永远判不完整。
    """
    document_like = {
        str(name).strip().casefold()
        for name, declared_count in expected_counts.items()
        if declared_count == 0 and str(name).strip() and _looks_like_document_table_name(str(name))
    }
    processing = _processing_state(datasource)
    if (
        str(processing.get("stage") or "").strip() != "completed"
        or processing.get("rows_ready") is not True
        or bool(processing.get("completion_pending"))
    ):
        return document_like
    return document_like | {
        str(name).strip().casefold()
        for name, declared_count in expected_counts.items()
        if declared_count == 0 and str(name).strip()
    }


async def reconcile_persisted_file_row_state(
    db: Any,
    datasource: DataSource,
    *,
    table_schemas: list[TableSchema] | None = None,
    repair: bool = True,
) -> dict[str, Any]:
    """Verify persisted file rows before trusting the processing state.

    A worker can fail after the importer has committed all rows (or a previous
    task can leave a stale ``failed`` marker).  The state flag is therefore
    not authoritative by itself.  Recovery is deliberately conservative:
    every recognized table must have persisted rows, unexpected table names
    are rejected, and any positive schema row count must match the stored
    count exactly.  A partial import remains blocked.
    """
    if table_schemas is None:
        result = await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == int(datasource.id))
            .order_by(TableSchema.id.asc())
        )
        table_schemas = list(result.scalars().all())
    else:
        table_schemas = list(table_schemas)

    row_result = await db.execute(
        select(DatasourceRow.table_name, func.count(DatasourceRow.id))
        .where(
            DatasourceRow.datasource_id == int(datasource.id),
            or_(
                DatasourceRow.row_state.is_(None),
                DatasourceRow.row_state != "deleted",
            ),
        )
        .group_by(DatasourceRow.table_name)
    )
    persisted_rows = row_result.all() if hasattr(row_result, "all") else []
    persisted_counts: dict[str, int] = {
        str(row[0]).strip(): int(row[1] or 0)
        for row in persisted_rows
        if str(row[0] or "").strip()
    }
    expected_counts: dict[str, int | None] = {
        str(getattr(table, "table_name", "") or "").strip(): (
            int(table.row_count) if getattr(table, "row_count", None) is not None else None
        )
        for table in table_schemas
        if str(getattr(table, "table_name", "") or "").strip()
    }
    unknown_expected_counts = sorted(
        name.casefold()
        for name, declared_count in expected_counts.items()
        if declared_count is None
    )
    empty_table_names_allowed = _empty_table_names_allowed(datasource, expected_counts)
    expected_names = {name.casefold() for name in expected_counts}
    persisted_names = {name.casefold() for name in persisted_counts}
    persisted_counts_by_fold = {
        name.casefold(): count for name, count in persisted_counts.items()
    }
    missing_tables = sorted(
        expected_names - persisted_names - empty_table_names_allowed
    )
    unexpected_tables = sorted(persisted_names - expected_names)
    count_mismatches: list[dict[str, Any]] = []
    stale_declared_counts: list[dict[str, Any]] = []
    for table_name, declared_count in expected_counts.items():
        actual_count = persisted_counts_by_fold.get(table_name.casefold(), 0)
        # 只有「实际 < 声明」才是真正的不完整导入（丢行），必须阻断。
        # 「实际 > 声明」（含声明 0）是结构采样期的过期行数元数据：采样按
        # ws.max_row 少算了表头/尾部行（项目 46 ds70 每表 +3），以 DatasourceRow
        # 权威计数为准修复，不阻断自愈——否则 rows 已物化却被卡在 pending/failed。
        if declared_count is not None and declared_count > 0 and actual_count < declared_count:
            count_mismatches.append(
                {
                    "table_name": table_name,
                    "declared": declared_count,
                    "persisted": actual_count,
                }
            )
        elif (
            declared_count is not None
            and declared_count >= 0
            and actual_count > declared_count
        ):
            stale_declared_counts.append(
                {
                    "table_name": table_name,
                    "declared": declared_count,
                    "persisted": actual_count,
                }
            )
        elif actual_count <= 0 and table_name.casefold() not in empty_table_names_allowed:
            missing_tables.append(table_name.casefold())

    processing = _processing_state(datasource)
    processing_stage = str(processing.get("stage") or "").strip()
    pending_stages = {
        "admission_scanning",
        "awaiting_admission_decision",
        "rows_pending_materialization",
        "materialization_queued",
        "row_importing",
        "row_import_interrupted",
    }
    checkpoint = processing.get("segmented_import")
    unfinished_import = isinstance(checkpoint, dict) and checkpoint.get("status") == "in_progress"
    recovery_blocked = (
        bool(processing.get("completion_pending"))
        or processing_stage in pending_stages
        or (not persisted_counts and unfinished_import)
    )
    complete = (
        bool(expected_counts)
        and not recovery_blocked
        and not unknown_expected_counts
        and not missing_tables
        and not unexpected_tables
        and not count_mismatches
    )
    total_rows = sum(persisted_counts.values()) if complete else 0
    repaired = False
    if complete and repair:
        previous_task_id = str(processing.get("materialization_task_id") or "").strip()
        pending_repair = (
            processing_stage != "completed"
            or bool(processing.get("completion_pending"))
            or processing.get("rows_ready") is not True
            or processing.get("schema_ready") is not True
            or bool(processing.get("materialization_task_id"))
        )
        row_count_changed = False
        for table in table_schemas:
            table_name = str(getattr(table, "table_name", "") or "").strip()
            if table_name.casefold() in persisted_counts_by_fold:
                persisted = persisted_counts_by_fold[table_name.casefold()]
                if getattr(table, "row_count", None) != persisted:
                    table.row_count = persisted
                    row_count_changed = True
        if not pending_repair and not row_count_changed:
            # 行依据与处理状态已经一致：不要为了“再修复一次”重写数据源行。
            # 每次 flush 都会触发 updated_at 的 onupdate，进而把依赖
            # updated_at 兜底令牌的质量运行 revision 门禁顶掉。
            return {
                "complete": complete,
                "repaired": False,
                "persisted_counts": persisted_counts,
                "total_rows": total_rows,
                "expected_table_count": len(expected_counts),
                "missing_tables": sorted(set(missing_tables)),
                "unknown_expected_counts": unknown_expected_counts,
                "empty_table_names_allowed": sorted(empty_table_names_allowed),
                "recovery_blocked": recovery_blocked,
                "unexpected_tables": unexpected_tables,
                "count_mismatches": count_mismatches,
                "stale_declared_counts": stale_declared_counts,
            }
        _set_processing_state(
            datasource,
            stage="completed",
            schema_ready=True,
            rows_ready=True,
            completion_pending=False,
            processed_rows=total_rows,
            total_rows=total_rows,
            current_table=None,
            error=None,
            materialization_task_id=None,
            recovered_from_task_id=previous_task_id or None,
            recovery_reason="persisted_rows_verified",
        )
        datasource.config = {
            **dict(datasource.config or {}),
            "ingestion_status": "rows_ready",
        }
        # 状态修复是观测性元数据回写，不是来源数据或 Schema 变化：
        # 保留 updated_at，避免自伤 revision 门禁（见 quality_run_revision_changed）。
        flag_modified(datasource, "updated_at")
        await db.flush()
        repaired = True

    return {
        "complete": complete,
        "repaired": repaired,
        "persisted_counts": persisted_counts,
        "total_rows": total_rows,
        "expected_table_count": len(expected_counts),
        "missing_tables": sorted(set(missing_tables)),
        "unknown_expected_counts": unknown_expected_counts,
        "empty_table_names_allowed": sorted(empty_table_names_allowed),
        "recovery_blocked": recovery_blocked,
        "unexpected_tables": unexpected_tables,
        "count_mismatches": count_mismatches,
        "stale_declared_counts": stale_declared_counts,
    }


async def _trigger_stale_relationship_reanalysis(
    *,
    project_id: int,
    datasource_id: int,
) -> None:
    """行物化完成后回补关系识别（行晚于关系步骤到位时的自愈钩子）。

    关系识别步骤可能在行物化前执行（例如文件行被准入确认阻断），
    当时没有行依据导致语义候选全部被核验拒绝。行到位后重新排队
    对应接入任务的关系识别步骤，重新拉起 runner。
    """
    try:
        from services.file_onboarding import (
            requeue_stale_relationship_analysis,
            run_onboarding_job,
        )

        async with AsyncSessionLocal() as hook_db:
            job_id = await requeue_stale_relationship_analysis(
                hook_db,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
            )
        if job_id:
            logger.info(
                "relationship reanalysis requeued after row materialization "
                "datasource=%s job=%s",
                datasource_id,
                job_id,
            )
            asyncio.create_task(run_onboarding_job(job_id))
    except Exception:
        # 回补失败只影响关系识别补跑，不得让已完成的行物化报错
        logger.exception(
            "stale relationship reanalysis trigger failed datasource=%s",
            datasource_id,
        )


def _auto_admission_action(inspection: dict[str, Any]) -> str | None:
    """返回可安全自动执行的准入动作；无法自动时返回 None。

    - 有业务主键 + 问题行 → exclude_problem_rows（仅导入合格行，问题行进隔离）
    - 无业务主键 → use_physical_row_identity（平台会用内容哈希合成身份兜底，
      synthetic_row_identity 在导入后统一物化 __datagov_row_key，比物理行号更稳定）
    """
    from services.file_import_admission import (
        ACTION_EXCLUDE_PROBLEM_ROWS,
        ACTION_USE_PHYSICAL_ROW_IDENTITY,
    )

    allowed = {str(value) for value in (inspection.get("allowed_actions") or [])}
    if ACTION_USE_PHYSICAL_ROW_IDENTITY in allowed:
        return ACTION_USE_PHYSICAL_ROW_IDENTITY
    if ACTION_EXCLUDE_PROBLEM_ROWS in allowed:
        return ACTION_EXCLUDE_PROBLEM_ROWS
    return None


async def run_file_row_materialization(
    *,
    project_id: int,
    datasource_id: int,
    task_id: str = "",
) -> dict[str, Any]:
    """Materialize all file rows using a worker-owned ``AsyncSessionLocal``.

    The worker keeps only one source connector and one fresh SQLAlchemy session
    for the job.  It does not receive, retain, or reuse the API/Harness
    adapter's session.
    """
    connector = None
    async with AsyncSessionLocal() as db, _file_row_materialization_lock(
        db,
        int(datasource_id),
    ):
        datasource = (
            await db.execute(
                select(DataSource).where(
                    DataSource.id == int(datasource_id),
                    DataSource.project_id == int(project_id),
                )
            )
        ).scalar_one_or_none()
        if datasource is None:
            raise ValueError(f"数据源不存在或不属于项目: {datasource_id}")
        await db.refresh(datasource)
        if str(datasource.type or "").lower() not in _FILE_TYPES:
            raise ValueError("仅文件型数据源支持后台全量数据行入库")

        table_schemas = list(
            (
                await db.execute(
                    select(TableSchema)
                    .where(TableSchema.data_source_id == int(datasource_id))
                    .order_by(TableSchema.id.asc())
                )
            ).scalars().all()
        )
        if not table_schemas:
            raise ValueError("数据源尚未完成表结构识别，不能物化业务行")

        reconciled = await reconcile_persisted_file_row_state(
            db,
            datasource,
            table_schemas=table_schemas,
            repair=True,
        )
        if reconciled["complete"]:
            # 自愈路径：行已物化、仅状态/行数元数据过期。补齐 schema_recognition_state
            # 的 data_status=complete 与联合验收标志，否则 data_status 会卡在 pending、
            # schema_recognition_acceptance_passed 恒 false（被误判「结构未识别」）。
            fields_total, semantic_fields_complete = schema_semantic_field_counts(table_schemas)
            update_schema_recognition_state(
                datasource,
                layout_status="complete",
                data_status="complete",
                layout_fingerprint=_schema_recognition_layout_fingerprint(table_schemas),
                fields_total=fields_total,
                semantic_fields_complete=semantic_fields_complete,
            )
            expected_source_names = list((datasource.config or {}).get("sheet_names") or [])
            excluded_source_names = list(
                (datasource.config or {}).get("schema_recognition_excluded_source_names")
                or []
            )
            acceptance = build_schema_recognition_acceptance_report(
                table_schemas,
                datasource_type=str(datasource.type or ""),
                storage_mode="persisted_file_rows",
                expected_source_names=expected_source_names,
                excluded_source_names=excluded_source_names,
                persisted_rows_total=reconciled["total_rows"],
                allow_empty_persistence=all(
                    int(getattr(table, "row_count", 0) or 0) == 0
                    for table in table_schemas
                ),
            )
            datasource.config = {
                **dict(datasource.config or {}),
                "schema_recognition_acceptance_passed": acceptance.get("passed") is True,
            }
            if acceptance.get("passed") is True:
                mark_datasource_schema_recognized(
                    datasource,
                    table_count=len(table_schemas),
                )
            else:
                datasource.status = "connected"
                datasource.config = {
                    **dict(datasource.config or {}),
                    "ingestion_status": "schema_recognition_incomplete",
                }
            # 历史行补齐平台合成身份字段（无主键/联合键文件的统一身份锚点）
            try:
                from services.synthetic_row_identity import ensure_synthetic_row_identity

                await ensure_synthetic_row_identity(
                    db,
                    datasource_id=int(datasource_id),
                    table_schemas=table_schemas,
                )
            except Exception:
                logger.exception(
                    "synthetic row identity ensure failed datasource=%s", datasource_id
                )
            await db.commit()
            await _trigger_stale_relationship_reanalysis(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
            )
            return {
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
                "task_id": str(task_id or ""),
                "status": "completed",
                "persisted_row_count": int(reconciled["total_rows"]),
                "recovered_existing_rows": bool(reconciled["repaired"]),
                "quality_profile": {"status": "not_requested"},
            }

        from services.file_import_admission import (
            ADMISSION_STATUS_AWAITING_DECISION,
            ACTION_EXCLUDE_PROBLEM_ROWS,
            ACTION_USE_PHYSICAL_ROW_IDENTITY,
            FileImportAdmissionCollector,
            decision_accepted_row_count,
            normalize_file_import_decision,
        )
        from services.file_import_admission_service import (
            FileImportAdmissionService,
            file_import_review_payload,
        )

        layout_fingerprint = _schema_recognition_layout_fingerprint(table_schemas)
        admission_service = FileImportAdmissionService(db)
        processing = _processing_state(datasource)
        admission_config = (datasource.config or {}).get("file_import_admission")
        admission_config = (
            dict(admission_config) if isinstance(admission_config, dict) else {}
        )
        bound_admission_id = str(
            processing.get("admission_id")
            or admission_config.get("admission_id")
            or ""
        ).strip()
        admission_task = await admission_service.find_by_id(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            admission_id=bound_admission_id,
            for_update=True,
        )
        if admission_task is None:
            admission_task = await admission_service.find_latest(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                active_only=True,
                for_update=True,
            )

        declared_total = sum(max(0, int(table.row_count or 0)) for table in table_schemas)
        _set_processing_state(
            datasource,
            stage="admission_scanning",
            schema_ready=True,
            rows_ready=False,
            completion_pending=False,
            error=None,
            processed_rows=0,
            total_rows=declared_total or None,
            current_table=None,
            materialization_task_id=str(task_id or "") or None,
        )
        datasource.config = {
            **dict(datasource.config or {}),
            "ingestion_status": "file_import_admission_scanning",
            "schema_recognition_acceptance_passed": False,
        }
        await db.commit()

        last_committed_progress = 0
        progress_stage = "admission_scanning"

        async def on_progress(progress: dict[str, Any]) -> None:
            nonlocal last_committed_progress
            processed_rows = int(progress.get("processed_rows") or 0)
            if processed_rows - last_committed_progress < _PROGRESS_COMMIT_ROWS:
                return
            # Progress is operational metadata, not part of the row-replace
            # transaction.  Persist it through a separate session so a later
            # import error can roll back both the delete and every inserted
            # row as one atomic unit.
            try:
                async with AsyncSessionLocal() as progress_db:
                    progress_datasource = await progress_db.get(
                        DataSource,
                        int(datasource_id),
                    )
                    if progress_datasource is not None:
                        _set_processing_state(
                            progress_datasource,
                            stage=progress_stage,
                            processed_rows=processed_rows,
                            current_table=str(progress.get("table_name") or "") or None,
                        )
                        await progress_db.commit()
            except Exception:
                # Observability must never make a successful import fail, nor
                # should it commit the main session as a fallback.
                logger.warning(
                    "file row materialization progress update failed datasource=%s processed_rows=%s",
                    datasource_id,
                    processed_rows,
                    exc_info=True,
                )
            last_committed_progress = processed_rows

        try:
            from services.connector_manager import connector_manager
            from services.source_relationship_evidence import (
                apply_file_source_relationship_evidence,
            )

            connector = connector_manager.get_connector(
                datasource.type,
                _file_connector_config(datasource, int(project_id)),
            )
            # 大文件分段提交 + 断点续导：任务重投后先检查上一轮留下的有效断点。
            segment_rows = import_segment_rows(settings)
            resume_checkpoint = (
                _resumable_segmented_checkpoint(datasource, table_schemas)
                if segment_rows > 0
                else None
            )
            resume_context_inspection: dict[str, Any] | None = None
            if resume_checkpoint is not None:
                if admission_task is not None:
                    context = (
                        admission_task.context_snapshot
                        if isinstance(admission_task.context_snapshot, dict)
                        else {}
                    )
                    resume_context_inspection = dict(context.get("inspection") or {})
                if not resume_context_inspection:
                    # 自动通过（无问题行）的导入没有准入记录，用等价结论回放。
                    resume_context_inspection = {
                        "status": "auto_accepted",
                        "problem_row_count": 0,
                        "total_row_count": int(declared_total or 0),
                        "source_fingerprint": None,
                        "table_issues": [],
                        "allowed_actions": [],
                        "issues": [],
                    }
                logger.info(
                    "resuming segmented file import datasource=%s committed_rows=%s",
                    datasource_id,
                    resume_checkpoint.get("committed_rows"),
                )
            resume_needs_rescan = bool(
                resume_checkpoint is not None
                and resume_checkpoint.get("exclude_problem_rows")
            )
            if resume_checkpoint is None or resume_needs_rescan:
                admission_collector = FileImportAdmissionCollector()
            else:
                # 非排除问题行的续导无需重扫：直接回放持久化的准入结论。
                admission_collector = _ResumedAdmissionCollector(
                    resume_context_inspection or {}
                )
            try:
                if resume_checkpoint is None or resume_needs_rescan:
                    await _import_datasource_rows(
                        db,
                        int(datasource_id),
                        int(project_id),
                        connector,
                        table_schemas,
                        max_rows=None,
                        datasource_type=str(datasource.type or ""),
                        progress_callback=on_progress,
                        admission_collector=admission_collector,
                    )
                inspection = await admission_collector.finalize(issue_limit=50)
                approved_decision = None
                # 2026-10-15：平台自动处置问题行（排除/合成身份）时置 True。
                # 准入复核任务已退役，这个标记是"本次处置是平台自动做的"的唯一事实源。
                auto_disposed = False
                if admission_task is not None:
                    context = (
                        admission_task.context_snapshot
                        if isinstance(admission_task.context_snapshot, dict)
                        else {}
                    )
                    source_matches = str(
                        context.get("source_fingerprint") or ""
                    ) == str(inspection.get("source_fingerprint") or "")
                    layout_matches = str(
                        context.get("layout_fingerprint") or ""
                    ) == layout_fingerprint
                    if admission_task.status == "cancelled":
                        if source_matches and layout_matches:
                            _set_processing_state(
                                datasource,
                                stage="admission_cancelled",
                                schema_ready=True,
                                rows_ready=False,
                                completion_pending=False,
                                admission_id=admission_task.review_task_id,
                                admission_status="cancelled",
                                processed_rows=int(inspection.get("total_row_count") or 0),
                                total_rows=int(inspection.get("total_row_count") or 0),
                                current_table=None,
                            )
                            datasource.config = {
                                **dict(datasource.config or {}),
                                "file_import_admission": {
                                    **admission_config,
                                    "admission_id": admission_task.review_task_id,
                                    "source_fingerprint": inspection.get("source_fingerprint"),
                                    "status": "cancelled",
                                },
                                "ingestion_status": "file_import_admission_cancelled",
                                "schema_recognition_acceptance_passed": False,
                            }
                            await db.commit()
                            return {
                                "project_id": int(project_id),
                                "datasource_id": int(datasource_id),
                                "task_id": str(task_id or ""),
                                "status": "admission_cancelled",
                                "admission": file_import_review_payload(admission_task),
                                "quality_profile": {"status": "not_requested"},
                            }
                        _set_processing_state(
                            datasource,
                            stage="admission_source_changed",
                            schema_ready=True,
                            rows_ready=False,
                            completion_pending=False,
                            admission_id=admission_task.review_task_id,
                            admission_status="source_changed",
                            processed_rows=int(inspection.get("total_row_count") or 0),
                            total_rows=int(inspection.get("total_row_count") or 0),
                            current_table=None,
                        )
                        datasource.config = {
                            **dict(datasource.config or {}),
                            "file_import_admission": {
                                **admission_config,
                                "admission_id": admission_task.review_task_id,
                                "source_fingerprint": inspection.get("source_fingerprint"),
                                "status": "source_changed_after_cancel",
                            },
                            "ingestion_status": "file_import_admission_source_changed",
                            "schema_recognition_acceptance_passed": False,
                        }
                        await db.commit()
                        return {
                            "project_id": int(project_id),
                            "datasource_id": int(datasource_id),
                            "task_id": str(task_id or ""),
                            "status": "admission_source_changed",
                            "quality_profile": {"status": "not_requested"},
                        }

                    if admission_task.status == "pending":
                        # 2026-10-14（S6）：不再等待用户确认。历史遗留的 pending 准入一律作废，
                        # 由下面的自动处置分支按同一口径重算（有主键→排除问题行；无主键→合成身份）。
                        await admission_service.mark_superseded(admission_task)
                        admission_task = None

                    if admission_task is not None and admission_task.status == "completed":
                        if (
                            source_matches
                            and layout_matches
                            and inspection.get("status") == ADMISSION_STATUS_AWAITING_DECISION
                        ):
                            result_payload = (
                                admission_task.result_payload
                                if isinstance(admission_task.result_payload, dict)
                                else {}
                            )
                            try:
                                terminal_decision = normalize_file_import_decision(
                                    inspection,
                                    dict(result_payload.get("decision") or {}).get("action"),
                                )
                            except ValueError:
                                terminal_decision = None
                            if (
                                terminal_decision is not None
                                and decision_accepted_row_count(
                                    inspection,
                                    terminal_decision,
                                ) <= 0
                            ):
                                approved_decision = terminal_decision
                            else:
                                raise RuntimeError(
                                    "文件准入记录已完成，但正式托管数据未通过完整性校验"
                                )
                        else:
                            _set_processing_state(
                                datasource,
                                stage="admission_source_changed",
                                schema_ready=True,
                                rows_ready=False,
                                completion_pending=False,
                                admission_id=admission_task.review_task_id,
                                admission_status="source_changed",
                                processed_rows=int(inspection.get("total_row_count") or 0),
                                total_rows=int(inspection.get("total_row_count") or 0),
                                current_table=None,
                            )
                            datasource.config = {
                                **dict(datasource.config or {}),
                                "file_import_admission": {
                                    **admission_config,
                                    "admission_id": admission_task.review_task_id,
                                    "source_fingerprint": inspection.get("source_fingerprint"),
                                    "status": "source_changed_after_completion",
                                },
                                "ingestion_status": "file_import_admission_source_changed",
                                "schema_recognition_acceptance_passed": False,
                            }
                            await db.commit()
                            return {
                                "project_id": int(project_id),
                                "datasource_id": int(datasource_id),
                                "task_id": str(task_id or ""),
                                "status": "admission_source_changed",
                                "quality_profile": {"status": "not_requested"},
                            }

                    if admission_task is not None and admission_task.status == "approved":
                        if (
                            source_matches
                            and layout_matches
                            and inspection.get("status") == ADMISSION_STATUS_AWAITING_DECISION
                        ):
                            try:
                                result_payload = (
                                    admission_task.result_payload
                                    if isinstance(admission_task.result_payload, dict)
                                    else {}
                                )
                                approved_decision = normalize_file_import_decision(
                                    inspection,
                                    dict(result_payload.get("decision") or {}).get("action"),
                                )
                            except ValueError:
                                approved_decision = None
                        if not (
                            source_matches
                            and layout_matches
                            and inspection.get("status") == ADMISSION_STATUS_AWAITING_DECISION
                            and approved_decision is not None
                        ):
                            await admission_service.mark_superseded(admission_task)
                            admission_task = None

                if (
                    inspection.get("status") == ADMISSION_STATUS_AWAITING_DECISION
                    and approved_decision is None
                ):
                    # 2026-10-14（S6，用户拍板）：**不再有"等待用户确认"这一支**。
                    # 合格行照常入库、问题行一律自动排除（无业务主键时用内容哈希合成身份兜底）；
                    # 连自动动作都给不出时不再阻塞，全量入库并把问题行作为报告回传。
                    #
                    # 2026-10-15 真机修正：这里原先还调 `admission_service.create_pending(...)`
                    # 落一条 HumanReviewTask，但 S6 把 `decision_request` 恒置 None 之后，那个
                    # 函数必然抛 ValueError（"文件导入检查没有可提交的用户决策"）→ 整批行物化
                    # 直接失败。真机证据：数据源 473（CRM 模板样例）22 张表结构就绪、4486 行一行
                    # 没进，`ingestion_status=row_materialization_failed`。准入记录已退役，
                    # 自动动作就地生效即可，不再写任何复核任务。
                    auto_action = _auto_admission_action(inspection)
                    if auto_action is not None:
                        approved_decision = normalize_file_import_decision(
                            inspection, auto_action
                        )
                        auto_disposed = True
                        logger.info(
                            "[admission] 平台自动处置问题行（不再要用户确认）：datasource=%s action=%s",
                            datasource_id,
                            approved_decision.get("action"),
                        )
                    else:
                        logger.warning(
                            "[admission] 无可自动执行的准入动作，改为全量入库并如实报告：datasource=%s",
                            datasource_id,
                        )

                if (
                    approved_decision is not None
                    and decision_accepted_row_count(inspection, approved_decision) <= 0
                ):
                    if admission_task is not None:
                        await admission_service.mark_completed(admission_task)
                    _set_processing_state(
                        datasource,
                        stage="completed",
                        schema_ready=True,
                        rows_ready=False,
                        completion_pending=False,
                        admission_id=(
                            admission_task.review_task_id
                            if admission_task is not None
                            else None
                        ),
                        admission_status="completed",
                        processed_rows=int(inspection.get("total_row_count") or 0),
                        total_rows=int(inspection.get("total_row_count") or 0),
                        current_table=None,
                    )
                    datasource.config = {
                        **dict(datasource.config or {}),
                        "file_import_admission": {
                            "admission_id": (
                                admission_task.review_task_id
                                if admission_task is not None
                                else None
                            ),
                            "problem_row_count": int(
                                inspection.get("problem_row_count") or 0
                            ),
                            "source_fingerprint": inspection.get("source_fingerprint"),
                            "status": "completed_without_accepted_rows",
                            "total_row_count": int(
                                inspection.get("total_row_count") or 0
                            ),
                        },
                        "file_import_report": {
                            **_admission_report_evidence(inspection),
                            "source_row_count": int(inspection.get("total_row_count") or 0),
                            "accepted_row_count": 0,
                            "excluded_row_count": int(inspection.get("problem_row_count") or 0),
                            "status": "completed_without_accepted_rows",
                            "source_fingerprint": inspection.get("source_fingerprint"),
                        },
                        "ingestion_status": "file_import_completed_without_accepted_rows",
                        "schema_recognition_acceptance_passed": False,
                    }
                    await db.commit()
                    return {
                        "project_id": int(project_id),
                        "datasource_id": int(datasource_id),
                        "task_id": str(task_id or ""),
                        "status": "completed_without_accepted_rows",
                        "skipped_problem_row_count": int(
                            inspection.get("problem_row_count") or 0
                        ),
                        "quality_profile": {"status": "not_requested"},
                    }

                progress_stage = "row_importing"
                _set_processing_state(
                    datasource,
                    stage="row_importing",
                    schema_ready=True,
                    rows_ready=False,
                    completion_pending=True,
                    error=None,
                    processed_rows=0,
                    total_rows=declared_total or None,
                    current_table=None,
                    materialization_task_id=str(task_id or "") or None,
                )
                datasource.config = {
                    **dict(datasource.config or {}),
                    "ingestion_status": "row_materializing",
                    "schema_recognition_acceptance_passed": False,
                }
                await db.commit()
                await _import_datasource_rows(
                    db,
                    int(datasource_id),
                    int(project_id),
                    connector,
                    table_schemas,
                    max_rows=None,
                    datasource_type=str(datasource.type or ""),
                    progress_callback=on_progress,
                    datasource=datasource,
                    parent_revision_id=getattr(datasource, "current_data_revision_id", None),
                    schema_snapshot_id=getattr(datasource, "current_schema_snapshot_id", None),
                    admission_filter=(
                        admission_collector
                        if approved_decision and approved_decision.get("exclude_problem_rows")
                        else None
                    ),
                    segment_rows=segment_rows,
                    checkpoint=resume_checkpoint,
                    checkpoint_admission_id=(
                        str(resume_checkpoint.get("admission_id") or "").strip()
                        if resume_checkpoint is not None
                        else str(admission_task.review_task_id or "").strip()
                        if admission_task is not None
                        else None
                    ),
                    checkpoint_exclude_problem_rows=bool(
                        approved_decision and approved_decision.get("exclude_problem_rows")
                    ),
                )
            finally:
                await admission_collector.close()
            # 行导入完成后为每个表物化平台合成身份字段（联合键/无主键文件的统一身份锚点），
            # 并在 TableSchema 登记 synthetic 列元数据；失败只记日志，不影响行物化结果
            try:
                from services.synthetic_row_identity import ensure_synthetic_row_identity

                synthetic_summary = await ensure_synthetic_row_identity(
                    db,
                    datasource_id=int(datasource_id),
                    table_schemas=table_schemas,
                )
                logger.info(
                    "synthetic row identity ensured datasource=%s tables=%s",
                    datasource_id,
                    len(synthetic_summary.get("tables") or []),
                )
            except Exception:
                logger.exception(
                    "synthetic row identity ensure failed datasource=%s", datasource_id
                )
            relationship_evidence = await apply_file_source_relationship_evidence(
                db,
                datasource_id=int(datasource_id),
                table_schemas=table_schemas,
            )
            persisted_rows = await _sync_persisted_file_row_counts(
                db,
                datasource_id=int(datasource_id),
                table_schemas=table_schemas,
            )
            # 2026-10-15 真机（项目 469 首次导入）：出现过"任务状态 completed、
            # `persisted_row_count=0`、验收也判通过"的组合——只有仔细的 AI 回读真实行数才发现
            # 一行没落。**来源明明有行却一行没落 = 失败**，绝不能报成功（否则下游映射/质量/发布
            # 会在"0 行"上继续）。注意：真的"全被排除"走上面的
            # `file_import_completed_without_accepted_rows` 早返回，不会到这里。
            expected_source_rows = int(inspection.get("total_row_count") or 0)
            if expected_source_rows > 0 and not persisted_rows:
                raise RuntimeError(
                    "文件行物化结果异常：来源共 "
                    f"{expected_source_rows} 行，但一行都没有落库（按失败处理，请重试或检查来源）"
                )
            # **导入收尾钩子（2026-10-11 真机发现并修）**：文件源的真实落行发生在**后台物化**这条路上
            # （结构刷新阶段行是延迟导入的、那时还没有数据），所以类型对齐与身份定稿必须在这里再跑一次。
            # 真机证据：300 行物化完成后 `primary_key` 仍为空、也没有 `identity_adjudication` 审计
            # —— 钩子只挂在结构刷新那块，等于永远看不到数据。
            # 全量唯一性扫描**整套只算一次**（按表调用会退化成 N 次全表去重）。
            try:
                from services.source_identity_readiness import (
                    auto_confirm_identity_candidates,
                    build_identity_readiness,
                )
                from services.type_contract_self_heal import align_mapped_attributes_with_columns

                identity_readiness = None
                for _schema_row in table_schemas:
                    try:
                        await align_mapped_attributes_with_columns(
                            db, datasource=datasource, schema=_schema_row
                        )
                    except Exception:  # noqa: BLE001 —— 对齐失败不能影响导入结果
                        logger.warning(
                            "[TypeAdjudication] 物化收尾类型对齐失败 table=%s",
                            getattr(_schema_row, "table_name", ""),
                            exc_info=True,
                        )
                    try:
                        if identity_readiness is None:
                            identity_readiness = await build_identity_readiness(
                                db,
                                project_id=int(project_id),
                                datasource_id=int(datasource_id),
                                scan=True,
                            )
                        await auto_confirm_identity_candidates(
                            db,
                            datasource=datasource,
                            schema=_schema_row,
                            readiness=identity_readiness,
                        )
                    except Exception:  # noqa: BLE001 —— 身份定稿失败不能影响导入结果
                        logger.warning(
                            "[IdentityAdjudication] 物化收尾身份定稿失败 table=%s",
                            getattr(_schema_row, "table_name", ""),
                            exc_info=True,
                        )
            except Exception:  # noqa: BLE001
                logger.warning("[ImportHooks] 物化收尾钩子不可用", exc_info=True)
            if str(datasource.type or "").lower() in {"excel", "csv", "json", "parquet", "tsv", "sql"}:
                await _sync_confirmed_logical_tables(
                    db,
                    int(datasource_id),
                    int(project_id),
                    table_schemas,
                )
            expected_source_names = list((datasource.config or {}).get("sheet_names") or [])
            excluded_source_names = list(
                (datasource.config or {}).get("schema_recognition_excluded_source_names")
                or []
            )
            acceptance = build_schema_recognition_acceptance_report(
                table_schemas,
                datasource_type=str(datasource.type or ""),
                storage_mode="persisted_file_rows",
                expected_source_names=expected_source_names,
                excluded_source_names=excluded_source_names,
                persisted_rows_total=persisted_rows,
                allow_empty_persistence=all(
                    int(getattr(table, "row_count", 0) or 0) == 0
                    for table in table_schemas
                ),
            )
            # 平台合成身份列不占结构识别语义统计（与验收报告同口径）。
            # 中文名与业务说明分开落库：否则"名字齐、说明缺"会被读成 0/116（2026-10-15 真机）。
            from services.schema_field_semantics import schema_field_semantics_breakdown

            breakdown = schema_field_semantics_breakdown(table_schemas)
            fields_total, semantic_fields_complete = (
                breakdown["business_fields"],
                breakdown["with_both"],
            )
            stage_state = update_schema_recognition_state(
                datasource,
                layout_status="complete",
                data_status="complete",
                layout_fingerprint=_schema_recognition_layout_fingerprint(table_schemas),
                fields_total=fields_total,
                semantic_fields_complete=semantic_fields_complete,
                fields_with_display_name=breakdown["with_display_name"],
                fields_with_description=breakdown["with_description"],
            )
            _set_processing_state(
                datasource,
                stage="completed",
                rows_ready=True,
                completion_pending=False,
                processed_rows=int(persisted_rows or 0),
                total_rows=int(persisted_rows or 0),
                current_table=None,
                error=None,
            )
            if admission_task is not None:
                await admission_service.mark_completed(admission_task)
            admission_auto_resolved = bool(
                auto_disposed
                or (
                    admission_task is not None
                    and isinstance(admission_task.result_payload, dict)
                    and admission_task.result_payload.get("auto_resolved")
                )
            )
            admission_status = (
                "auto_resolved"
                if admission_auto_resolved
                else "completed"
                if admission_task is not None
                else "auto_accepted"
            )
            final_admission = {
                "admission_id": (
                    admission_task.review_task_id
                    if admission_task is not None
                    else None
                ),
                "problem_row_count": int(
                    inspection.get("problem_row_count") or 0
                ),
                "skipped_problem_row_count": (
                    int(inspection.get("problem_row_count") or 0)
                    if approved_decision and approved_decision.get("exclude_problem_rows")
                    else 0
                ),
                "auto_resolved": admission_auto_resolved,
                "source_fingerprint": inspection.get("source_fingerprint"),
                "status": admission_status,
                "total_row_count": int(
                    inspection.get("total_row_count") or 0
                ),
            }
            # 2026-10-15：S6 拍板是"问题行一律自动排除 + **如实报告**"，但报告此前只在**登记结构时**
            # 写一次（`data_access_schema_refresh`），物化后的最终处置没有回写 —— 真机 20 万行 CSV
            # 丢了 133,334 行时 `file_import_report` 仍是 NULL，被排除的行只活在准入收集器的
            # **连接级 TEMP 表**里（连接断开即消失），"排除了多少、为什么"完全不可观测。
            # 这里把最终处置 + 原因 + 各表结论一并落盘，让界面与 AI 都读得到。
            excluded_rows = int(final_admission["skipped_problem_row_count"] or 0)
            final_report = {
                **final_admission,
                **_admission_report_evidence(inspection),
                # 与托管工作簿路径同口径：显式给出"本次输入的源行数"（准入扫描看到的总行数），
                # 与 `accepted_row_count`（落库）分开，避免体检时拿同一个数互相印证。
                "source_row_count": int(inspection.get("total_row_count") or 0),
                "accepted_row_count": int(persisted_rows or 0),
                "excluded_row_count": excluded_rows,
                "exclusion_reason": (
                    "问题行（准入预检判定）按平台口径自动排除，仅导入合格行；"
                    "如需保留请修正源文件后重新导入"
                    if excluded_rows
                    else "无问题行被排除"
                ),
                "table_issues": [
                    {
                        "table_name": str(item.get("table_name") or ""),
                        "code": str(item.get("code") or ""),
                    }
                    for item in (inspection.get("table_issues") or [])
                    if isinstance(item, dict)
                ][:20],
            }
            datasource.config = {
                **dict(datasource.config or {}),
                "file_import_admission": final_admission,
                "file_import_report": final_report,
                "source_relationship_evidence": relationship_evidence,
                "schema_recognition_acceptance_passed": acceptance.get("passed") is True,
            }
            if acceptance.get("passed") is True:
                mark_datasource_schema_recognized(
                    datasource,
                    table_count=len(table_schemas),
                )
            else:
                datasource.status = "connected"
                datasource.config = {
                    **dict(datasource.config or {}),
                    "ingestion_status": "schema_recognition_incomplete",
                }
            await db.commit()
            # 先提交行物化事务，再按目录统一锁序选择可用副本；失败前驱不得遮住本次成功数据。
            from services.datasource_catalog import reconcile_project_duplicate_visibility

            await reconcile_project_duplicate_visibility(db, project_id=int(project_id))
            await db.commit()
            await _trigger_stale_relationship_reanalysis(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
            )
            return {
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
                "task_id": str(task_id or ""),
                "status": "completed",
                "persisted_row_count": int(persisted_rows or 0),
                "skipped_problem_row_count": (
                    int(inspection.get("problem_row_count") or 0)
                    if approved_decision and approved_decision.get("exclude_problem_rows")
                    else 0
                ),
                "admission_auto_resolved": admission_auto_resolved,
                "relationship_evidence": relationship_evidence,
                "stage_state": stage_state,
                "acceptance": acceptance,
                "quality_profile": {"status": "not_requested"},
            }
        except asyncio.CancelledError as exc:
            # Explicit task cancellation must leave a terminal marker; without
            # it the UI would keep reporting ``completion_pending`` forever.
            # 已提交分段的断点保留，后续任务可以直接续导。
            await db.rollback()
            datasource = await db.get(DataSource, int(datasource_id))
            if datasource is not None:
                resumable = bool(
                    int(
                        (_processing_state(datasource).get("segmented_import") or {}).get(
                            "committed_rows"
                        )
                        or 0
                    )
                    > 0
                )
                if resumable:
                    _set_processing_state(
                        datasource,
                        stage="row_import_interrupted",
                        rows_ready=False,
                        completion_pending=True,
                        error=str(exc)[:500] or "任务已取消",
                    )
                else:
                    _set_processing_state(
                        datasource,
                        stage="cancelled",
                        rows_ready=False,
                        completion_pending=False,
                        error=str(exc)[:500] or "任务已取消",
                    )
                datasource.config = {
                    **dict(datasource.config or {}),
                    "ingestion_status": (
                        "row_materialization_interrupted"
                        if resumable
                        else "row_materialization_cancelled"
                    ),
                    "schema_recognition_acceptance_passed": False,
                }
                await db.commit()
            raise
        except Exception as exc:
            await db.rollback()
            datasource = await db.get(DataSource, int(datasource_id))
            if datasource is not None:
                resumable = bool(
                    int(
                        (_processing_state(datasource).get("segmented_import") or {}).get(
                            "committed_rows"
                        )
                        or 0
                    )
                    > 0
                )
                if resumable:
                    _set_processing_state(
                        datasource,
                        stage="row_import_interrupted",
                        rows_ready=False,
                        completion_pending=True,
                        error=str(exc)[:500],
                    )
                else:
                    _set_processing_state(
                        datasource,
                        stage="failed",
                        rows_ready=False,
                        completion_pending=False,
                        error=str(exc)[:500],
                    )
                datasource.config = {
                    **dict(datasource.config or {}),
                    "ingestion_status": (
                        "row_materialization_interrupted"
                        if resumable
                        else "row_materialization_failed"
                    ),
                    "schema_recognition_acceptance_passed": False,
                }
                await db.commit()
            raise
        finally:
            if connector is not None:
                try:
                    await connector.close()
                except Exception:
                    logger.warning(
                        "file row materialization connector close failed datasource=%s",
                        datasource_id,
                        exc_info=True,
                    )
