"""Auto-split from adapters.py"""
from __future__ import annotations
import asyncio
import copy
import json
import inspect
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from uuid import uuid4
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import settings
from app.models import DataSource, TableSchema, DatasourceRow, SchemaChange
from services.data_access_schema_cache import mark_datasource_schema_recognized
from services.data_access_schema_refresh import (
    build_excel_source_schema_evidence,
    build_shared_field_evidence,
    build_schema_recognition_acceptance_report,
    _sync_persisted_file_row_counts,
    is_excel_source_contract_valid,
    refresh_datasource_schemas,
)
from services.datasource_row_materialization import (
    enqueue_file_row_materialization,
    reconcile_persisted_file_row_state,
)
from services.datasource_types import (
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    FILE_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES,
)
import services.datasource_secret_service as datasource_secret_service
from services.excel_semantic_evidence import ExcelSemanticEvidenceError
from services.source_data_reader import SourceDataReader
from services.source_row_filter import normalize_filters, validate_filters
from services.source_identity import canonical_source_token
from services.text_integrity import text_integrity_issues

logger = logging.getLogger(__name__)

FILE_ROW_MATERIALIZATION_STALE_SECONDS = int(
    getattr(settings, "FILE_ROW_MATERIALIZATION_STALE_SECONDS", 300)
)


def _queued_materialization_is_stale(processing: dict[str, Any]) -> bool:
    if str(processing.get("materialization_error") or "").strip():
        return True
    queued_at = processing.get("materialization_queued_at")
    try:
        queued_at_value = float(queued_at)
    except (TypeError, ValueError):
        return True
    return (time.time() - queued_at_value) >= max(
        int(FILE_ROW_MATERIALIZATION_STALE_SECONDS),
        1,
    )


_RELATIONAL_DEFAULT_PORTS = {
    "mysql": 3306,
    "polardb": 3306,
    "postgresql": 5432,
    "oracle": 1521,
    "sqlserver": 1433,
}

_GENERIC_FILE_TABLE_RE = re.compile(r"^(sheet|table|block)_\d+$", re.IGNORECASE)
_GENERIC_FILE_COLUMN_RE = re.compile(r"^(col|column|unnamed)_?\d+$", re.IGNORECASE)
_TECHNICAL_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_FETCH_SCHEMAS_MODEL_RESULT_BUDGET_FLOOR = 18_000
_FETCH_SCHEMAS_MODEL_RESULT_BUDGET_CAP = 60_000


def _fetch_schemas_model_result_budget(
    *,
    model_max_input_tokens: Optional[int] = None,
) -> int:
    """Resolve the fetch_schemas tool-result budget (JSON chars) from model config.

    唯一来源是「系统设置 → 大模型配置」的上下文窗口/最大输入 tokens，
    不再让客户/运维配置工具内部预算。约窗口 5% tokens（×4 chars），
    下限 18000、上限 60000 字符；上限低于 DeepAgents 默认 20K tokens
    （约 80K chars）offload 阈值。读不到模型配置时回退 18000，由分页继续切。
    """
    if model_max_input_tokens and int(model_max_input_tokens) > 0:
        adaptive = int(int(model_max_input_tokens) * 0.05 * 4)
        return max(
            _FETCH_SCHEMAS_MODEL_RESULT_BUDGET_FLOOR,
            min(_FETCH_SCHEMAS_MODEL_RESULT_BUDGET_CAP, adaptive),
        )
    return _FETCH_SCHEMAS_MODEL_RESULT_BUDGET_FLOOR


async def _resolve_configured_model_max_input_tokens(db, conversation=None) -> Optional[int]:
    """Read the effective chat model window, honoring the conversation binding.

    会话级模型绑定（2026-10-08）必须优先：否则 200K 会话仍按平台默认配置算
    fetch_schemas 预算，大窗口优势完全用不上。
    """

    try:
        from services.llm_service import get_llm_service
        from services.platform_model_runtime import (
            build_domain_chat_config,
            is_platform_model_mode,
            resolve_verified_domain_id,
        )

        llm_config = None
        if is_platform_model_mode():
            domain_id = await resolve_verified_domain_id(
                db,
                project_id=getattr(conversation, "project_id", None),
            )
            llm_config = await build_domain_chat_config(domain_id, scene="default")
        else:
            service = get_llm_service(db)
            bound_id = getattr(conversation, "model_config_id", None)
            if bound_id not in (None, ""):
                try:
                    llm_config = await service.get_config_by_id(int(bound_id))
                except Exception:
                    llm_config = None
            if not llm_config:
                llm_config = await service.get_config("default")
        config = (llm_config or {}).get("config") or {}
        raw = config.get("max_input_tokens")
        if raw is None:
            raw = config.get("context_window_tokens")
        if raw in (None, ""):
            context_window_k = config.get("context_window_k")
            if context_window_k not in (None, ""):
                raw = int(context_window_k) * 1000
        if raw in (None, ""):
            # 配置里没写 max_input_tokens 时，按窗口减输出预留估算可用输入。
            window = config.get("context_window_tokens") or (
                int(config.get("context_window_k") or 0) * 1000
            )
            if window:
                raw = max(1, int(window) - max(8192, int(window * 0.15)))
        return int(raw) if raw not in (None, "") else None
    except Exception as exc:  # pragma: no cover - defensive; budget must never fail the tool
        logger.warning("Failed to resolve configured model window for schema budget: %s", exc)
        return None


def _fetch_schemas_full_table_batch_limit(model_max_input_tokens: Optional[int]) -> int:
    """按模型窗口决定 detail=full 单批表数；小窗口保守，大窗口不浪费往返。"""

    window = int(model_max_input_tokens or 0)
    if window <= 0:
        return 3
    if window <= 64_000:
        return 3
    if window <= 128_000:
        return 5
    if window <= 256_000:
        return 8
    return 12

_MANUAL_SEMANTIC_TEXT_LIMITS = {
    "table_comment": 500,
    "display_name": 255,
    "semantic_description": 2000,
}


def _should_defer_file_row_import(datasource: DataSource, payload: Dict[str, Any]) -> bool:
    """Return whether this file needs background full-row materialization.

    A caller may explicitly request either behaviour.  The default only
    defers a local structured file once its *actual* resolved size crosses the
    configured threshold; missing or non-local paths retain the historical
    synchronous import behaviour rather than changing an unknown source's
    semantics.
    """
    if bool(payload.get("materialize_rows")):
        return False
    if "defer_row_import" in payload:
        return bool(payload.get("defer_row_import"))
    if str(getattr(datasource, "type", "") or "").lower() not in {
        "excel",
        "csv",
        "json",
        "parquet",
        "tsv",
    }:
        return False
    configured_path = str((getattr(datasource, "config", None) or {}).get("file_path") or "").strip()
    if not configured_path:
        return False
    try:
        from app.config import settings
        from services.file_storage import file_storage

        file_path = Path(configured_path)
        if not file_path.is_absolute():
            file_path = file_storage.base_path / file_path
        if not file_path.is_file():
            return False
        return file_path.stat().st_size >= max(int(settings.EXCEL_LARGE_FILE_BYTES), 1)
    except (OSError, TypeError, ValueError):
        return False


def _manual_semantic_text(value: Any, *, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field} 不能为空")
    limit = _MANUAL_SEMANTIC_TEXT_LIMITS[field]
    if len(text) > limit:
        raise ValueError(f"{field} 长度不能超过 {limit} 个字符")
    integrity_issues = text_integrity_issues(text)
    if integrity_issues:
        # 2026-10-19 内网达梦：把 `�` 写回 display_name/description 会继续污染
        # 后续 AI 证据，且模型往往"修复"成另一个字符后被门禁反复拒绝。
        # 这里确定性拒绝，并明确告知这是编码问题、重试同样的乱码不会变好。
        raise ValueError(
            f"{field} 含乱码/非法字符（{'、'.join(integrity_issues)}），"
            "这通常是源数据或模型输出的编码问题；请先修正编码，"
            "不要反复重生成同样的乱码"
        )
    return text


def _schema_column_name(column: Any) -> str:
    if not isinstance(column, dict):
        return ""
    return str(column.get("name") or column.get("column_name") or "").strip()


async def _update_datasource_semantics(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Apply a human semantic patch without changing physical schema or rows."""
    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    datasource_id = payload.get("datasource_id") or payload.get("data_source_id")
    updates = payload.get("updates")
    if not project_id or not datasource_id:
        return {
            "success": False,
            "error": "update_semantics 需要 project_id 和 datasource_id。",
            "updated_tables": 0,
            "updated_columns": 0,
        }, "missing_params", False
    if not isinstance(updates, list) or not updates:
        return {
            "success": False,
            "error": "update_semantics 的 updates 必须是非空数组。",
            "updated_tables": 0,
            "updated_columns": 0,
        }, "validation_failed", False

    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        return {
            "success": False,
            "error": f"数据源 {datasource_id} 不存在或不属于当前项目 {project_id}。",
            "updated_tables": 0,
            "updated_columns": 0,
        }, "datasource_not_found", False

    schema_rows = list(
        (
            await db.execute(
                select(TableSchema)
                .where(TableSchema.data_source_id == int(datasource_id))
                .order_by(TableSchema.id.asc())
            )
        ).scalars().all()
    )
    by_id = {int(row.id): row for row in schema_rows}
    by_table_name: dict[str, list[TableSchema]] = {}
    by_table_ref: dict[str, list[TableSchema]] = {}
    for row in schema_rows:
        by_table_name.setdefault(str(row.table_name or "").strip(), []).append(row)
        if str(row.table_ref or "").strip():
            by_table_ref.setdefault(str(row.table_ref).strip(), []).append(row)

    prepared: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_tables: set[int] = set()
    for update_index, raw_update in enumerate(updates):
        if not isinstance(raw_update, dict):
            errors.append(f"updates[{update_index}] 必须是对象")
            continue
        table_id = raw_update.get("table_id")
        table_name = str(raw_update.get("table_name") or "").strip()
        table_ref = str(raw_update.get("table_ref") or "").strip()
        selector_count = sum(
            value not in (None, "")
            for value in (table_id, table_name, table_ref)
        )
        if selector_count != 1:
            errors.append(
                f"updates[{update_index}] 必须且只能提供 table_id、table_name、table_ref 其中一个"
            )
            continue
        candidates: list[TableSchema] = []
        if table_id not in (None, ""):
            try:
                target = by_id.get(int(table_id))
            except (TypeError, ValueError):
                target = None
            if target is not None:
                candidates = [target]
        elif table_name:
            candidates = by_table_name.get(table_name, [])
        else:
            candidates = by_table_ref.get(table_ref, [])
        if len(candidates) != 1:
            selector = table_name or table_ref or str(table_id or "")
            errors.append(
                f"updates[{update_index}] 无法唯一定位表 {selector or '<空>'}"
            )
            continue
        table = candidates[0]
        if int(table.id) in seen_tables:
            errors.append(f"updates[{update_index}] 重复修改同一张表 {table.table_name}")
            continue
        seen_tables.add(int(table.id))

        table_values: dict[str, str] = {}
        table_display_name = raw_update.get("table_display_name")
        table_comment = raw_update.get("table_comment")
        if table_display_name not in (None, "") and table_comment not in (None, ""):
            if str(table_display_name).strip() != str(table_comment).strip():
                # 报错必须可直接执行：模型常常把 fetch_schemas 读回的 table_comment 一起回传，
                # 于是"读到的旧值 + 新写的展示名"不一致 → 整批被拒，模型却以为参数格式不对
                # （现场 conv_32b4608bc92a 连改三轮）。这里明确告诉它只传哪一个。
                errors.append(
                    f"updates[{update_index}] 同时传了 table_display_name 与 table_comment 且不一致："
                    "表中文名只传 table_display_name 即可；table_comment 是读回时的展示字段，"
                    "不需要回传（要改就传同一个值）"
                )
                continue
        table_value = table_display_name if table_display_name not in (None, "") else table_comment
        if table_value not in (None, ""):
            try:
                table_values["table_comment"] = _manual_semantic_text(
                    table_value, field="table_comment"
                )
            except ValueError as exc:
                errors.append(f"updates[{update_index}]: {exc}")

        raw_columns = raw_update.get("columns")
        if raw_columns is None:
            raw_columns = []
        if not isinstance(raw_columns, list):
            errors.append(f"updates[{update_index}].columns 必须是数组")
            continue
        existing_columns = list(table.columns or [])
        column_index = {
            _schema_column_name(column): column
            for column in existing_columns
            if _schema_column_name(column)
        }
        prepared_columns: list[dict[str, Any]] = []
        seen_fields: set[str] = set()
        for column_index_in_update, raw_column in enumerate(raw_columns):
            if not isinstance(raw_column, dict):
                errors.append(f"updates[{update_index}].columns[{column_index_in_update}] 必须是对象")
                continue
            field_name = str(raw_column.get("field_name") or "").strip()
            if not field_name:
                errors.append(f"updates[{update_index}].columns[{column_index_in_update}] 缺少 field_name")
                continue
            if field_name in seen_fields:
                errors.append(f"updates[{update_index}] 重复修改字段 {field_name}")
                continue
            seen_fields.add(field_name)
            if field_name not in column_index:
                errors.append(
                    f"updates[{update_index}] 的字段 {field_name} 不存在于表 {table.table_name}"
                )
                continue
            has_display = raw_column.get("display_name") not in (None, "")
            has_description = raw_column.get("semantic_description") not in (None, "")
            has_comment = raw_column.get("comment") not in (None, "")
            if not (has_display or has_description or has_comment):
                errors.append(
                    f"updates[{update_index}].columns[{column_index_in_update}] 至少提供 display_name 或 semantic_description"
                )
                continue
            if has_comment and has_description and str(raw_column["comment"]).strip() != str(raw_column["semantic_description"]).strip():
                errors.append(
                    f"updates[{update_index}].columns[{column_index_in_update}] comment 与 semantic_description 冲突"
                )
                continue
            values: dict[str, str] = {"field_name": field_name}
            try:
                if has_display:
                    values["display_name"] = _manual_semantic_text(
                        raw_column["display_name"], field="display_name"
                    )
                description_value = (
                    raw_column["semantic_description"]
                    if has_description
                    else raw_column.get("comment")
                )
                if description_value not in (None, ""):
                    values["semantic_description"] = _manual_semantic_text(
                        description_value, field="semantic_description"
                    )
            except ValueError as exc:
                errors.append(f"updates[{update_index}].columns[{column_index_in_update}]: {exc}")
                continue
            prepared_columns.append(values)
        if table_value in (None, "") and not prepared_columns:
            errors.append(
                f"updates[{update_index}] 必须至少提供表语义或一个字段语义修改"
            )
            continue
        prepared.append({"table": table, "table_values": table_values, "columns": prepared_columns})

    if errors:
        return {
            "success": False,
            "error": "数据源语义修正未写入：" + "；".join(errors),
            "validation_issues": errors,
            "updated_tables": 0,
            "updated_columns": 0,
        }, "validation_failed", False

    changes: list[dict[str, Any]] = []
    updated_columns = 0
    try:
        for item in prepared:
            table: TableSchema = item["table"]
            before_columns = copy.deepcopy(list(table.columns or []))
            before_comment = table.table_comment
            next_columns = copy.deepcopy(before_columns)
            column_by_name = {
                _schema_column_name(column): column
                for column in next_columns
                if _schema_column_name(column)
            }
            changed_field_names: list[str] = []
            for column_update in item["columns"]:
                target_column = column_by_name[column_update["field_name"]]
                if "display_name" in column_update:
                    target_column["display_name"] = column_update["display_name"]
                if "semantic_description" in column_update:
                    target_column["semantic_description"] = column_update["semantic_description"]
                    target_column["comment"] = column_update["semantic_description"]
                target_column["semantic_origin"] = "human_edit"
                target_column["human_edit_properties"] = sorted(
                    set(target_column.get("human_edit_properties") or [])
                    | ({"display_name"} if "display_name" in column_update else set())
                    | ({"semantic_description"} if "semantic_description" in column_update else set())
                )
                target_column["human_edit_at"] = datetime.now().isoformat()
                changed_field_names.append(column_update["field_name"])
            if item["table_values"]:
                table.table_comment = item["table_values"]["table_comment"]
            if changed_field_names:
                table.columns = next_columns
                updated_columns += len(changed_field_names)
            metadata = copy.deepcopy(dict(table.semantic_metadata or {}))
            metadata["semantic_origin"] = "human_edit"
            metadata["human_edit_fields"] = sorted(
                set(metadata.get("human_edit_fields") or [])
                | ({"table_comment"} if item["table_values"] else set())
                | {f"column:{field}" for field in changed_field_names}
            )
            metadata["human_edit_session_id"] = str(session_id or "")
            metadata["human_edit_at"] = datetime.now().isoformat()
            table.semantic_metadata = metadata
            changes.append({
                "table_id": int(table.id),
                "table_name": table.table_name,
                "table_ref": table.table_ref,
                "before": {
                    "table_comment": before_comment,
                    "columns": before_columns,
                },
                "after": {
                    "table_comment": table.table_comment,
                    "columns": copy.deepcopy(next_columns),
                },
            })
        from services.ontology_modeling_scope import OntologyModelingScopeService

        await OntologyModelingScopeService(db).reconcile_schema_inventory(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            schema_changed=True,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {
        "success": True,
        "updated_tables": len(changes),
        "updated_columns": updated_columns,
        "changes": changes,
        "datasource_id": int(datasource_id),
        "project_id": int(project_id),
    }, "completed", True


async def _correct_file_field_type(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """修正文件型/staging 数据源字段的语义类型（解析完成后的类型纠错入口）。

    支持两种形态：
    - 单字段：table_name + field_name + family（+reason/evidence），向后兼容。
    - 批量：repairs 数组，每项含 table_name/field_name/family（+reason/evidence）；
      每张表只流式扫描一次、常量内存、原子写入，适合多字段批量纠错。
    关系型数据源不支持（物理类型由源库决定）。
    """
    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    datasource_id = payload.get("datasource_id") or payload.get("data_source_id")

    repairs = payload.get("repairs")
    if isinstance(repairs, list) and repairs:
        if not (project_id and datasource_id):
            return {
                "success": False,
                "error": "correct_field_type 的 repairs 形态需要 project_id 和 datasource_id。",
            }, "missing_params", False
        from services.file_table_curation import (
            load_curatable_datasource,
            update_file_table_column_types_batch,
        )

        try:
            datasource = await load_curatable_datasource(
                db,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                allowed_types=LOCAL_STRUCTURED_SOURCE_TYPES,
            )
        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc),
                "error_code": "field_type_evidence_repair_unsupported_source",
            }, "unsupported_source_type", False

        try:
            batch_result = await update_file_table_column_types_batch(
                db,
                datasource=datasource,
                repairs=repairs,
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False

        if batch_result.get("rejected_repairs"):
            return {
                "success": False,
                "error_code": "field_type_evidence_not_confirmed",
                "error": "字段类型依据修复未写入：存在无法由全量值域确认的字段，请按推荐类型修正或使用明确转换规则。",
                "updated_fields": [],
                "rejected_repairs": batch_result["rejected_repairs"],
                "requires_fetch_schemas": False,
            }, "value_domain_mismatch", False

        await db.commit()
        return {
            "success": True,
            "op": "correct_field_type",
            "project_id": int(project_id),
            "updated_fields": batch_result["updated_fields"],
            "requires_fetch_schemas": True,
        }, "completed", True

    table_name = str(payload.get("table_name") or "").strip()
    field_name = str(
        payload.get("field_name") or payload.get("column_name") or ""
    ).strip()
    family = str(payload.get("family") or "").strip()
    if not (project_id and datasource_id and table_name and field_name and family):
        return {
            "success": False,
            "error": "correct_field_type 需要 project_id、datasource_id、table_name、field_name 和 family。",
        }, "missing_params", False
    from services.file_table_curation import (
        find_file_table_schema,
        load_curatable_datasource,
        update_file_table_column_type,
    )

    try:
        datasource = await load_curatable_datasource(
            db,
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            allowed_types=LOCAL_STRUCTURED_SOURCE_TYPES,
        )
        schema = await find_file_table_schema(
            db, datasource=datasource, table_name=table_name
        )
        if schema is None:
            return {
                "success": False,
                "error": f"数据源 {datasource_id} 中不存在表 {table_name}。",
            }, "table_not_found", False
        result = await update_file_table_column_type(
            db,
            datasource=datasource,
            schema=schema,
            column_name=field_name,
            family=family,
            reason=payload.get("reason"),
            evidence=payload.get("evidence"),
        )
    except ValueError as exc:
        return {
            "success": False,
            "error": str(exc),
        }, "value_domain_mismatch", False
    await db.commit()
    return {
        "success": True,
        "op": "correct_field_type",
        "project_id": int(project_id),
        **result,
    }, "completed", True


def _schema_field_semantics_are_complete(existing_tables: list[Any]) -> bool:
    for table in existing_tables or []:
        columns = getattr(table, "columns", None) or []
        if not columns:
            return False
        for column in columns:
            if not isinstance(column, dict):
                return False
            # 平台合成列（__datagov_row_key / __datagov_join_*）由后台物化，
            # 不是业务来源字段，不要求 display_name 或 semantic_description
            if _is_synthetic_column(column):
                continue
            if not str(column.get("display_name") or "").strip():
                return False
            if not str(column.get("semantic_description") or "").strip():
                return False
    return bool(existing_tables)


def _is_synthetic_column(column: dict[str, Any]) -> bool:
    """平台合成身份/连接列不参与语义完整性检查（口径见 services/synthetic_row_identity）。"""
    from services.synthetic_row_identity import is_synthetic_source_field

    return is_synthetic_source_field(column)


def _file_source_analysis_is_reusable(
    existing_tables: list[Any],
    *,
    datasource_type: str,
) -> bool:
    if not _schema_field_semantics_are_complete(existing_tables):
        return False
    for table in existing_tables:
        table_name = str(getattr(table, "table_name", "") or "").strip()
        table_comment = str(getattr(table, "table_comment", "") or "").strip()
        columns = getattr(table, "columns", None) or []
        if (
            not _TECHNICAL_NAME_RE.fullmatch(table_name)
            or _GENERIC_FILE_TABLE_RE.match(table_name)
            or not table_comment
            or not columns
        ):
            return False
        for column in columns:
            column_name = str(
                (column.get("name") or column.get("column_name") or "")
                if isinstance(column, dict)
                else (getattr(column, "name", "") or getattr(column, "column_name", ""))
            ).strip()
            # 平台合成列（__datagov_row_key / __datagov_join_*）不参与技术名校验
            if _is_synthetic_column(column if isinstance(column, dict) else {"name": column_name}):
                continue
            if not _TECHNICAL_NAME_RE.fullmatch(column_name) or _GENERIC_FILE_COLUMN_RE.match(column_name):
                return False
        if str(datasource_type or "").strip().lower() == "excel" and not is_excel_source_contract_valid(columns):
            return False
    return True


def _first_present(payload: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = payload.get(key)
        if value not in (None, ""):
            return value
    return None


def _masked_datasource_config(config: Dict[str, Any]) -> Dict[str, Any]:
    masked = dict(config or {})
    if "password" in masked:
        masked["password"] = "***"
    if "token" in masked:
        masked["token"] = "***"
    return masked


def _connector_runtime_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Return the connector-visible config without mutating stored user input."""
    runtime_config = dict(config or {})
    host = str(runtime_config.get("host") or "").strip()
    if (os.getenv("DOCKER_CONTAINER") == "true" or os.path.exists("/.dockerenv")) and host in {"localhost", "127.0.0.1"}:
        runtime_config["runtime_host"] = "host.docker.internal"
    else:
        runtime_config["runtime_host"] = host
    return runtime_config


def _connection_status_patch(*, connected: bool, elapsed_ms: float | None = None, error: str | None = None) -> Dict[str, Any]:
    return {
        "connection_tested": True,
        "connection_ok": bool(connected),
        "connection_status": "connected" if connected else "failed",
        "connection_tested_at": datetime.now().isoformat(),
        "connection_elapsed_ms": round(float(elapsed_ms or 0), 1) if elapsed_ms is not None else None,
        "connection_error": error or None,
    }


def _read_workspace_json_file(*, workspace_root: Any, file_path: Any) -> Any:
    root = str(workspace_root or "").strip()
    path_value = str(file_path or "").strip()
    if not path_value:
        return None
    if not root:
        raise ValueError("缺少 workspace_root，无法读取 structure_plan_file。")
    root_path = Path(root).resolve()
    relative_path = path_value.strip().replace("\\", "/").lstrip("/")
    if relative_path.startswith("large_tool_results/"):
        raise ValueError(
            "structure_plan_file 不能使用 /large_tool_results/...。"
            "请先读取大结果并整理为工作区内的结构识别方案 JSON 文件。"
        )
    target = (root_path / relative_path).resolve()
    if not str(target).startswith(str(root_path)):
        raise ValueError("structure_plan_file 必须位于当前项目工作区内。")
    if not target.exists() or not target.is_file():
        raise ValueError(f"未找到 structure_plan_file：{path_value}")
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("structure_plan_file 不是有效的 JSON 文件。") from exc


def _normalize_structure_plan(value: Any, *, workspace_root: Any = None, file_path: Any = None) -> Any:
    """Parse the Agent-submitted structure plan before handing it to the refresh service."""
    if (value is None or value == "") and file_path:
        value = _read_workspace_json_file(workspace_root=workspace_root, file_path=file_path)
    if value is None or value == "":
        return None
    if isinstance(value, str):
        raise ValueError("structure_plan 必须直接传 JSON 数组，不能传 JSON 字符串；内容较长时请使用 structure_plan_file。")
    if isinstance(value, dict):
        for key in ("structure_plan", "tables", "sheets", "decisions"):
            nested = value.get(key)
            if isinstance(nested, list):
                value = nested
                break
    if not isinstance(value, list):
        raise ValueError(
            "structure_plan 必须是数组，数组元素为每张业务表的结构识别方案；"
            "如果你已经整理成对象，请使用 {\"structure_plan\": [...]} 或直接传数组。"
        )
    return _merge_duplicate_structure_plan_items(value)


def _normalize_analyze_structure_plans(
    payload: Dict[str, Any],
) -> tuple[list[Any] | None, list[Dict[str, Any]] | None, bool]:
    """Keep physical layout and source-semantic instructions independent."""
    legacy_supplied = payload.get("structure_plan") is not None or bool(
        str(payload.get("structure_plan_file") or "").strip()
    )
    layout_supplied = payload.get("layout_plan") is not None
    if legacy_supplied and layout_supplied:
        raise ValueError("layout_plan 与 structure_plan 不能同时提交")

    layout_plan = _normalize_structure_plan(
        payload.get("structure_plan") if legacy_supplied else payload.get("layout_plan"),
        workspace_root=payload.get("workspace_root"),
        file_path=payload.get("structure_plan_file") if legacy_supplied else None,
    )
    semantic_plan = payload.get("semantic_evidence_plan")
    if semantic_plan in (None, ""):
        normalized_semantic_plan = None
    elif not isinstance(semantic_plan, list) or not semantic_plan:
        raise ValueError("semantic_evidence_plan 必须是非空数组")
    elif not all(isinstance(item, dict) for item in semantic_plan):
        raise ValueError("semantic_evidence_plan 的每一项必须是对象")
    else:
        normalized_semantic_plan = [dict(item) for item in semantic_plan]
    return layout_plan, normalized_semantic_plan, legacy_supplied


def _merge_duplicate_structure_plan_items(value: list[Any]) -> list[Any]:
    merged: list[Any] = []
    indexes: dict[str, int] = {}
    for item in value:
        if not isinstance(item, dict):
            merged.append(item)
            continue
        key = _structure_plan_item_key(item)
        if not key or key not in indexes:
            indexes[key] = len(merged)
            merged.append(dict(item))
            continue

        existing = merged[indexes[key]]
        if not isinstance(existing, dict):
            merged.append(item)
            continue
        for field, incoming in item.items():
            if field == "foreign_keys":
                combined: list[Any] = []
                seen: set[str] = set()
                for foreign_key in [
                    *list(existing.get(field) or []),
                    *list(incoming or []),
                ]:
                    identity = json.dumps(
                        foreign_key, ensure_ascii=False, sort_keys=True, default=str
                    )
                    if identity not in seen:
                        seen.add(identity)
                        combined.append(foreign_key)
                existing[field] = combined
                continue
            current = existing.get(field)
            if current in (None, "", []):
                existing[field] = incoming
                continue
            if incoming in (None, "", []) or current == incoming:
                continue
            raise ValueError(
                f"同一结构项 {key} 的 {field} 存在冲突：{current!r} / {incoming!r}"
            )
    return merged


def _structure_plan_item_key(item: dict[str, Any]) -> str:
    for key in ("table_name", "sheet_name", "display_name", "table_ref"):
        text = str(item.get(key) or "").strip()
        if text:
            return text.lower()
    return ""


def _normalized_excel_sheet_names(config: Any) -> list[str]:
    if not isinstance(config, dict):
        return []
    names = config.get("sheet_names") or []
    if not isinstance(names, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for item in names:
        name = str(item or "").strip()
        key = name.lower()
        if name and key not in seen:
            seen.add(key)
            normalized.append(name)
    return normalized


def _schema_recognition_excluded_source_names(config: Any) -> list[str]:
    if not isinstance(config, dict):
        return []
    values = config.get("schema_recognition_excluded_source_names") or []
    if not isinstance(values, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        name = str(value or "").strip()
        key = name.casefold()
        if name and key not in seen:
            seen.add(key)
            normalized.append(name)
    return normalized


def _required_excel_sheet_names(config: Any) -> list[str]:
    excluded = {
        value.casefold()
        for value in _schema_recognition_excluded_source_names(config)
    }
    return [
        value
        for value in _normalized_excel_sheet_names(config)
        if value.casefold() not in excluded
    ]


def _structure_plan_sheet_names(structure_plan: Any) -> set[str]:
    names: set[str] = set()
    if not isinstance(structure_plan, list):
        return names
    for item in structure_plan:
        if not isinstance(item, dict):
            continue
        for key in ("sheet_name", "table_ref", "source_table", "display_name"):
            name = str(item.get(key) or "").strip()
            if name:
                names.add(name.lower())
    return names


def _existing_schema_sheet_names(existing_tables: list[Any]) -> set[str]:
    names: set[str] = set()
    for table in existing_tables or []:
        for attr in ("table_ref", "table_comment", "table_name"):
            name = str(getattr(table, attr, "") or "").strip()
            if name:
                names.add(name.lower())
    return names


def _sanitize_structure_plan_error(exc: Exception) -> str:
    text = str(exc or "").strip()
    if not text:
        return "结构识别方案校验失败，请检查表名、表头行、数据起始行和字段定义。"
    sanitized = (
        text.replace("layout_decisions_file", "structure_plan_file")
        .replace("layout_decisions", "structure_plan")
    )
    if ".columns[" in sanitized and ".name" in sanitized and "英文技术字段名" in sanitized:
        current_value = ""
        for marker in ("当前值：", "当前值:"):
            if marker in sanitized:
                current_value = sanitized.split(marker, 1)[1].strip()
                break
        suffix = f"：{current_value}" if current_value else ""
        return f"结构识别方案中有字段还没有生成英文技术名{suffix}。请基于字段语义生成稳定的英文 snake_case 名称后重新提交。"
    if ".table_name" in sanitized and "英文技术名" in sanitized:
        return "结构识别方案中有表还没有生成英文技术表名。请基于业务语义生成稳定的英文 snake_case 表名后重新提交。"
    return sanitized


def _normalize_requested_table_names(payload: Dict[str, Any]) -> List[str]:
    names: List[str] = []

    def add_names(value: Any) -> None:
        if not value:
            return
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    names.append(value)
                    return
                add_names(parsed)
                return
            names.append(value)
        elif isinstance(value, (list, tuple, set)):
            names.extend(str(item) for item in value if str(item or "").strip())

    def normalize_names() -> List[str]:
        seen = set()
        normalized: List[str] = []
        for name in names:
            stripped = str(name or "").strip()
            lowered = stripped.lower()
            if stripped and lowered not in seen:
                seen.add(lowered)
                normalized.append(stripped)
        return normalized

    explicit_count = 0
    # Only the tool-call parameters are explicit. ``selected_table_names`` is a
    # page-context hint and may contain tables from multiple datasources.
    for key in ("table_name", "table_names"):
        before = len(names)
        add_names(payload.get(key))
        explicit_count += len(names) - before
    if explicit_count > 0:
        return normalize_names()

    execution_context = payload.get("execution_context") if isinstance(payload.get("execution_context"), dict) else {}
    raw_datasource_id = payload.get("datasource_id")
    datasource_id = str(raw_datasource_id).strip() if raw_datasource_id is not None else ""
    matched_selected_scope = False
    for selected in execution_context.get("selected_datasources") or payload.get("selected_datasources") or []:
        if not isinstance(selected, dict):
            continue
        selected_id = str(
            selected.get("datasource_id")
            or selected.get("datasourceId")
            or selected.get("id")
            or ""
        ).strip()
        if datasource_id and selected_id and selected_id != datasource_id:
            continue
        if datasource_id and selected_id == datasource_id:
            matched_selected_scope = True
        table_names = selected.get("table_names") or selected.get("tables") or []
        add_names(table_names)

    if names or matched_selected_scope:
        return normalize_names()

    # Backward-compatible fallback for older callers that only stored a single
    # selected table list in the execution context. Do not use this when a
    # per-datasource selection exists, otherwise one source pollutes another.
    ctx_names = execution_context.get("selected_table_names") or execution_context.get("table_names")
    add_names(ctx_names)
    return normalize_names()


def _explicit_requested_table_names(payload: Dict[str, Any]) -> List[str]:
    """只取模型**显式**传的表名，忽略页面上下文合并进来的同名键。

    `_explicit_tool_arg_keys` 由 ToolGateway 写入（记录模型本次真正传了哪些参数）；
    有它时才能真正区分"模型要看的表"和"页面上下文里的选中表"。没有它（直接调用
    adapter 的单测/验证脚本）时，payload 里的 table_name/table_names 本身就是显式入参。
    """
    explicit_keys = payload.get("_explicit_tool_arg_keys")
    if isinstance(explicit_keys, (list, tuple, set)) and explicit_keys:
        explicit = {str(key) for key in explicit_keys}
        if "table_name" not in explicit and "table_names" not in explicit:
            return []
        return _normalize_requested_table_names({
            "table_name": payload.get("table_name") if "table_name" in explicit else None,
            "table_names": payload.get("table_names") if "table_names" in explicit else None,
        })
    return _normalize_requested_table_names({
        "table_name": payload.get("table_name"),
        "table_names": payload.get("table_names"),
    })


def _datasource_evidence_kind(datasource_type: Any) -> str:
    ds_type = str(datasource_type or "").lower()
    if ds_type in LOCAL_STRUCTURED_SOURCE_TYPES:
        return "local_structured"
    if ds_type in API_SOURCE_TYPES:
        return "api_source"
    if ds_type in DATABASE_SOURCE_TYPES:
        return "relational_database"
    return "connector"


def _schema_table_name(schema: Dict[str, Any]) -> str:
    return str(schema.get("table_name") or schema.get("name") or schema.get("table_ref") or "").strip()


def _physical_table_alias_map(schema_rows: list[Any]) -> dict[str, str]:
    """构建 展示名/别名 → 物理表名 的反向映射。

    结构识别未完成（governed_schema_rows 为空）时，TableSchema 里仍可能已有
    物化后的物理表名（table_<hash>）与展示名（table_ref，中文 sheet 名）。
    依据层必须把物理名作为 table_name 成对下发，否则 Agent 会用中文 sheet 名写
    身份规则，写入层归一化后校验错误却回显物理名，Agent 无法映射而空转
    （conv_9ccc9630cb4e）。
    """
    alias_map: dict[str, str] = {}
    for row in schema_rows or []:
        physical = str(getattr(row, "table_name", "") or "").strip()
        if not physical:
            continue
        ref = str(getattr(row, "table_ref", "") or "").strip()
        for alias in {ref, physical}:
            if alias:
                alias_map.setdefault(alias, physical)
    return alias_map


def _apply_physical_table_names(
    items: list[Any],
    physical_alias_map: dict[str, str],
) -> list[Any]:
    """把 Excel 源依据的 table_name（中文 sheet 名）对齐到物理表名。

    保留展示名到 table_ref，物理名写入 table_name，让读写两层用同一套「写引用」。
    """
    if not physical_alias_map:
        return list(items)
    enriched: list[Any] = []
    for item in items:
        if not isinstance(item, dict):
            enriched.append(item)
            continue
        current = str(
            item.get("table_name") or item.get("table_ref") or item.get("display_name") or ""
        ).strip()
        physical = physical_alias_map.get(current)
        if not physical or physical == current:
            enriched.append(item)
            continue
        next_item = dict(item)
        next_item["table_ref"] = item.get("table_ref") or current
        next_item["display_name"] = item.get("display_name") or current
        next_item["table_name"] = physical
        enriched.append(next_item)
    return enriched


def _schema_column_name(column: Any) -> str:
    if isinstance(column, dict):
        return str(column.get("name") or column.get("column_name") or "").strip()
    return str(getattr(column, "name", "") or getattr(column, "column_name", "")).strip()


def _semantic_schema_comment(schema: Dict[str, Any]) -> str:
    raw_comment = str(schema.get("comment") or schema.get("table_comment") or "").strip()
    if not raw_comment:
        return ""
    try:
        parsed = json.loads(raw_comment)
    except (TypeError, ValueError, json.JSONDecodeError):
        return raw_comment
    if not isinstance(parsed, dict):
        return raw_comment
    source_summary = str(parsed.get("source_summary") or "").strip()
    if source_summary:
        return source_summary
    if set(parsed).issubset(
        {"source_ref", "source_kind", "source_summary", "generated_by"}
    ):
        return ""
    return raw_comment


def _compact_schema_record(schema: Dict[str, Any]) -> Dict[str, Any]:
    columns = list(schema.get("columns") or [])
    primary_keys = [
        _schema_column_name(column)
        for column in columns
        if isinstance(column, dict)
        and bool(column.get("primary_key") or column.get("is_primary_key"))
        and _schema_column_name(column)
    ]
    foreign_keys = [
        _compact_schema_foreign_key(foreign_key, include_evidence=False)
        for foreign_key in list(schema.get("foreign_keys") or [])
        if isinstance(foreign_key, dict)
    ]
    schema_name = str(schema.get("schema_name") or "").strip()
    record = {
        "table_name": _schema_table_name(schema),
        "comment": _semantic_schema_comment(schema),
        "semantic_metadata": schema.get("semantic_metadata"),
        "source_layout": schema.get("source_layout"),
        "field_count": len(columns),
        "primary_key_fields": primary_keys,
    }
    technical_name_mapping_required_count = int(
        schema.get("technical_name_mapping_required_count") or 0
    )
    if technical_name_mapping_required_count:
        record["technical_name_mapping_required_count"] = (
            technical_name_mapping_required_count
        )
    generated_technical_name_count = int(
        schema.get("generated_technical_name_count") or 0
    )
    if generated_technical_name_count:
        record["generated_technical_name_count"] = generated_technical_name_count
    if foreign_keys:
        record["foreign_key_count"] = len(foreign_keys)
        record["foreign_keys"] = foreign_keys
    if schema_name and schema_name.lower() not in {"public", "dbo", "staging"}:
        record["schema_name"] = schema_name
    return {
        key: value
        for key, value in record.items()
        if value not in (None, "", [], {})
    }


def _compact_value_tags(column: Dict[str, Any]) -> Dict[str, Any]:
    """列 → 紧凑值域标签块（供 read 结果下发；只读，不重算）。

    依据优先级：① 在线源受控样本画像 `value_profile`（basis=controlled_sample）；
    ② 结构识别/物化时按全量值域算好的 `type_evidence.value_tags`（basis=full_scan）；
    ③ 老数据没有标签时用既有计数字段就地拼一个等价的最小集合（不重新扫描数据）。
    读结构热路径上永远不重算扫描，拿不到就如实留空。
    """
    profile = column.get("value_profile")
    if isinstance(profile, dict) and profile:
        return dict(profile)
    evidence = column.get("type_evidence")
    if not isinstance(evidence, dict):
        return {}
    tags = evidence.get("value_tags")
    if isinstance(tags, dict) and tags:
        return dict(tags)
    # 兼容改动前落库的 type_evidence：拿现成的计数拼出最小标签集（不新增扫描）
    fallback: Dict[str, Any] = {}
    non_null = int(evidence.get("non_null_count") or 0)
    null_count = int(evidence.get("null_count") or 0)
    total = non_null + null_count
    if total:
        fallback["null_rate"] = round(null_count / total, 4)
    if non_null:
        fallback["distinct_count_capped"] = True
    for source_key, target_key in (
        ("min_length", "min_length"),
        ("max_length", "max_length"),
        ("avg_length", "avg_length"),
    ):
        value = evidence.get(source_key)
        if value not in (None, "", 0):
            fallback[target_key] = value
    over_255_ratio = evidence.get("over_255_ratio")
    try:
        if float(over_255_ratio or 0) >= 0.8:
            fallback["long_text"] = True
    except (TypeError, ValueError):
        pass
    integer_min, integer_max = evidence.get("integer_min"), evidence.get("integer_max")
    if integer_min is not None and integer_max is not None:
        fallback["range"] = {"min": integer_min, "max": integer_max}
    return fallback


def _value_tags_are_notable(tags: Dict[str, Any]) -> bool:
    """字段目录级只给「值得建模多看一眼」的字段带标签，避免每列都膨胀。"""
    if not tags:
        return False
    if tags.get("long_text") or tags.get("enum"):
        return True
    try:
        if float(tags.get("null_rate") or 0) >= 0.3:
            return True
        if float(tags.get("distinct_ratio") or 1) <= 0.05:
            return True
    except (TypeError, ValueError):
        return True
    return False


# 目录级（盘点全部表）用的标签瘦身口径：枚举值只给预览、不给最高频值明细、
# 取值再截短。整表精读（detail=full）仍给完整标签——那才是做属性判断的地方。
DIRECTORY_ENUM_PREVIEW = 8
DIRECTORY_TAG_VALUE_CHARS = 24


def _compact_value_tags_for_directory(tags: Dict[str, Any]) -> Dict[str, Any]:
    """把值域标签压到目录级体积（字段多时不能每列几百字符）。"""
    if not tags:
        return {}
    slim: Dict[str, Any] = {}
    for key in (
        "basis",
        "null_rate",
        "distinct_count",
        "distinct_count_capped",
        "distinct_ratio",
        "min_length",
        "max_length",
        "avg_length",
        "long_text",
    ):
        value = tags.get(key)
        if value not in (None, "", [], {}):
            slim[key] = value
    enum = tags.get("enum")
    if isinstance(enum, dict) and enum.get("suspected"):
        values = [
            str(item)[:DIRECTORY_TAG_VALUE_CHARS]
            for item in list(enum.get("values") or [])[:DIRECTORY_ENUM_PREVIEW]
        ]
        preview: Dict[str, Any] = {"suspected": True, "values": values}
        if len(list(enum.get("values") or [])) > DIRECTORY_ENUM_PREVIEW:
            preview["values_truncated"] = True
        slim["enum"] = preview
    return slim


# 读表结构下发的 type_evidence 里 sample_values 的有界口径：长文本列的原始取值可达
# 数千字符，整段下发会把单表精读抬到几十 KB 并触发 offload（实测 1.6 万字符被转存、
# 模型只看到预览，等于没看到依据）。截断只影响「看原值长什么样」，结构事实不受影响。
TYPE_EVIDENCE_SAMPLE_VALUES = 3
TYPE_EVIDENCE_SAMPLE_CHARS = 300


def _bounded_type_evidence(evidence: Any) -> Any:
    """type_evidence 的读侧有界投影（不改变写入侧与类型裁决字段）。"""
    if not isinstance(evidence, dict):
        return evidence
    projected = dict(evidence)
    samples = list(projected.get("sample_values") or [])
    if samples:
        truncated = len(samples) > TYPE_EVIDENCE_SAMPLE_VALUES or any(
            len(str(item)) > TYPE_EVIDENCE_SAMPLE_CHARS for item in samples
        )
        projected["sample_values"] = [
            str(item)[:TYPE_EVIDENCE_SAMPLE_CHARS]
            for item in samples[:TYPE_EVIDENCE_SAMPLE_VALUES]
        ]
        if truncated:
            projected["sample_values_truncated"] = True
    return projected


#: `detail=full` 默认下发的是"能支撑判断"的类型依据（2026-10-15 真机量化：14 列表里
#: `type_evidence` 独占 58%、平均 1474 B/列，主因是**重复的 value_tags**（列级已另发一份
#: ~400 B）与 `observed_types`/`raw_value_types` 这类一次性盘点字段）。需要完整治理元数据
#: （结构识别 / 融入 / 追溯）时用 payload 的 `include_governance_evidence=true`。
_LEAN_TYPE_EVIDENCE_KEYS = (
    "status",
    "contract",
    "recommended_type",
    "declared_type",
    "detected_type",
    "inferred_type",
    "confidence",
    "reasons",
    "non_null_count",
    "null_count",
    "null_rate",
    "distinct_count",
    "distinct_ratio",
    "unique_ratio",
    "total_count",
    "scanned_rows",
    "sample_size",
    "integer_min",
    "integer_max",
    "numeric_min",
    "numeric_max",
    "min_value",
    "max_value",
    "min_length",
    "max_length",
    "avg_length",
    "over_255_ratio",
    "long_text",
)
_LEAN_TYPE_EVIDENCE_SAMPLES = 3
_LEAN_TYPE_EVIDENCE_REASONS = 3
_LEAN_TYPE_EVIDENCE_TEXT_CHARS = 48
_LEAN_SOURCE_REF_CHARS = 64


def _lean_type_evidence(evidence: Any) -> Any:
    """`type_evidence` 的默认精简投影：只留能支撑类型判断的标量。

    保留：裁决与依据（status/contract/recommended_type/…/reasons）、计数与取值边界
    （null_rate / distinct_ratio / integer_min…max / *_length / over_255_ratio）。
    砍掉：`value_tags`（列级已单独下发，重复约 400 B/列）、`observed_types` /
    `raw_value_types` / 直方图等盘点明细。样本只留 3 条、每条 ≤48 字符。
    """
    if not isinstance(evidence, dict):
        return evidence
    lean: Dict[str, Any] = {}
    for key in _LEAN_TYPE_EVIDENCE_KEYS:
        value = evidence.get(key)
        if value in (None, "", [], {}):
            continue
        if key == "reasons" and isinstance(value, list):
            lean[key] = [
                str(item)[:_LEAN_TYPE_EVIDENCE_TEXT_CHARS]
                for item in value[:_LEAN_TYPE_EVIDENCE_REASONS]
            ]
            continue
        lean[key] = value
    samples = evidence.get("sample_values")
    if isinstance(samples, list) and samples:
        lean["sample_values"] = [
            str(item)[:TYPE_EVIDENCE_SAMPLE_CHARS]
            for item in samples[:_LEAN_TYPE_EVIDENCE_SAMPLES]
        ]
    # 形状不认识时退回原来的"有界投影"，避免把依据直接丢掉（这种情况很少见）。
    return lean or _bounded_type_evidence(evidence)


def _slim_source_ref(value: Any) -> Any:
    """`source_ref` 的默认精简投影：只回来源种类与截断的定位键，不回整包治理元数据。"""
    if not isinstance(value, dict):
        return value
    slim: Dict[str, Any] = {}
    for key in ("source_kind", "file_name", "sheet_name", "header_row", "column_index"):
        item = value.get(key)
        if item not in (None, "", [], {}):
            slim[key] = item
    for key in ("physical_key", "object_key", "file_path"):
        item = value.get(key)
        if item not in (None, ""):
            slim[key] = str(item)[:_LEAN_SOURCE_REF_CHARS]
    return slim or value


def _lean_type_semantics(value: Any) -> Any:
    """`type_semantics` 的默认精简投影：留结论，砍长依据列表。"""
    if not isinstance(value, dict):
        return value
    lean: Dict[str, Any] = {}
    for key in ("family", "semantic_family", "reason", "confidence", "origin"):
        item = value.get(key)
        if item not in (None, "", [], {}):
            lean[key] = item
    for key in ("evidence", "reasons", "notes"):
        item = value.get(key)
        if isinstance(item, list) and item:
            lean[key] = [
                str(entry)[:_LEAN_TYPE_EVIDENCE_TEXT_CHARS]
                for entry in item[:_LEAN_TYPE_EVIDENCE_REASONS]
            ]
    return lean or value


def _value_profile_is_notable(compact: Mapping[str, Any]) -> bool:
    """扁平值域画像是否值得单独下发。

    2026-10-15 真机量化：单表 `detail=full` 响应 53.4 KB 里 `field_value_profiles` 独占
    **30 KB**，而同样的值域已经在列内 `value_tags` 里各带一份（重复下发）→ 结果必然被
    offload。这里按与目录级相同的口径只留「值得建模多看一眼」的字段：疑似枚举、空率高、
    基数低（或长文本标记）；其余字段的值域看列内标签即可。
    """
    if not compact:
        return False
    if compact.get("enum_suspected"):
        return True
    if compact.get("long_text"):
        return True
    try:
        if float(compact.get("null_rate") or 0) >= 0.3:
            return True
    except (TypeError, ValueError):
        return True
    try:
        if float(compact.get("distinct_ratio") or 1) <= 0.05:
            return True
    except (TypeError, ValueError):
        return True
    return False


#: 扁平值域画像的条数上限（只发"值得看"的字段后仍要有界）。
NOTABLE_VALUE_PROFILE_LIMIT = 80


def _compact_schema_column(
    column: Dict[str, Any],
    *,
    include_traceability: bool = True,
    lean_evidence: bool = False,
) -> Dict[str, Any]:
    name = _schema_column_name(column)
    type_name = str(column.get("data_type") or column.get("type") or "").strip()
    comment = str(column.get("comment") or column.get("description") or "").strip()
    record: Dict[str, Any] = {
        "name": name,
        "type": type_name,
    }
    if "nullable" in column and column.get("nullable") is not None:
        record["nullable"] = bool(column.get("nullable"))
    if bool(column.get("primary_key") or column.get("is_primary_key")):
        record["primary_key"] = True
    if comment:
        record["comment"] = comment
    # 建模只关心业务语义名/描述；这些是建模阶段的必备语义，始终保留。
    for key in (
        "display_name",
        "semantic_name",
        "semantic_description",
        "value_binding",
    ):
        value = column.get(key)
        if value not in (None, "", [], {}):
            record[key] = value
    # 结构识别 / 结构变更融合 / 写入绑定才需要的追溯元数据：建模阶段膨胀主因。
    # include_traceability=False（建模来源依据）时整组跳过，把 detail=full 从
    # 「每字段带全量治理元数据」收窄到「建模需要的业务语义」。
    if include_traceability:
        for key in (
            "source_ref",
            "source_type_profile",
            "type_validation_status",
            "type_evidence",
            "type_semantics",
            "type_semantics_origin",
            "semantic_name_en",
            "technical_name",
            "technical_name_method",
            "semantic_origin",
            "semantic_evidence_refs",
            "semantic_source_digest",
            "semantic_source_properties",
            "semantic_inference_basis",
        ):
            value = column.get(key)
            if value not in (None, "", [], {}):
                if key == "type_evidence":
                    record[key] = (
                        _lean_type_evidence(value)
                        if lean_evidence
                        else _bounded_type_evidence(value)
                    )
                elif key == "source_ref" and lean_evidence:
                    record[key] = _slim_source_ref(value)
                elif key == "type_semantics" and lean_evidence:
                    record[key] = _lean_type_semantics(value)
                else:
                    record[key] = value
        # 单表精读要能直接判断「枚举 / 长文本 / 空率 / 取值范围」：给每个有值域依据的
        # 列附上紧凑标签块（不含原始长样本），体积由响应预算裁剪逻辑统一负责。
        # 默认（lean）走目录级瘦身口径：枚举只给预览、取值截短——判据不变、体积小一截。
        tags = _compact_value_tags(column)
        if tags:
            record["value_tags"] = (
                _compact_value_tags_for_directory(tags) if lean_evidence else tags
            )
    return {
        key: value
        for key, value in record.items()
        if value not in (None, "", [], {})
    }


def _compact_schema_foreign_key(
    foreign_key: Dict[str, Any],
    *,
    include_evidence: bool = True,
) -> Dict[str, Any]:
    referenced_table = (
        foreign_key.get("target_table")
        or foreign_key.get("referenced_table_ref")
        or foreign_key.get("referenced_table")
        or foreign_key.get("to_table_hint")
    )
    referenced_table_label = foreign_key.get("referenced_table")
    record = {
        "column": (
            foreign_key.get("column")
            or foreign_key.get("source_column")
            or foreign_key.get("from_field")
        ),
        "referenced_table": referenced_table,
        "referenced_table_label": (
            referenced_table_label
            if referenced_table_label
            and str(referenced_table_label).strip()
            != str(referenced_table or "").strip()
            else None
        ),
        "referenced_column": (
            foreign_key.get("referenced_column")
            or foreign_key.get("target_column")
            or foreign_key.get("to_field_hint")
        ),
        "relation_type": foreign_key.get("relation_type"),
    }
    if include_evidence:
        record["relationship_evidence"] = foreign_key.get("relationship_evidence")
        for key in (
            "display_name",
            "semantic_description",
            "semantic_origin",
            "semantic_evidence_refs",
            "semantic_source_digest",
            "semantic_source_properties",
            "semantic_inference_basis",
        ):
            record[key] = foreign_key.get(key)
    return {
        key: value
        for key, value in record.items()
        if value not in (None, "", [], {})
    }


def _compact_schema_relationships(
    schemas: list[Dict[str, Any]],
) -> Dict[str, Any]:
    tables: list[Dict[str, Any]] = []
    foreign_key_count = 0
    for schema in schemas:
        foreign_keys = [
            _compact_schema_foreign_key(foreign_key, include_evidence=False)
            for foreign_key in list(schema.get("foreign_keys") or [])
            if isinstance(foreign_key, dict)
        ]
        foreign_key_count += len(foreign_keys)
        if foreign_keys:
            tables.append({
                "table_name": _schema_table_name(schema),
                "foreign_keys": foreign_keys,
            })
    return {
        "checked_table_count": len(schemas),
        "foreign_key_count": foreign_key_count,
        "tables": tables,
    }


def _column_page_columns(
    columns: Any,
    field_offset: int,
    field_limit: Optional[int],
) -> tuple[list[Dict[str, Any]], list[Dict[str, Any]]]:
    """Return (filtered_columns, selected_columns) for deterministic field paging.

    宽表（几百列的单表）单表就可能超过模型响应预算；这里按字段偏移/上限
    稳定切片，保证 Agent 能用 table_name + field_offset 把一张大表分批读完。
    """
    filtered = [
        column
        for column in list(columns or [])
        if isinstance(column, dict) and _schema_column_name(column)
    ]
    if field_limit is None:
        return filtered, filtered[field_offset:]
    return filtered, filtered[field_offset : field_offset + field_limit]


def _apply_field_page_to_schema(
    schema: Dict[str, Any],
    *,
    field_offset: int = 0,
    field_limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Return a copy of the schema with raw columns sliced to one field page.

    The copy carries column_count / returned_column_count / columns_truncated /
    next_field_offset so the response can derive a column-paging hint and the
    compact record stays consistent with the returned column page.
    """
    filtered, selected = _column_page_columns(schema.get("columns"), field_offset, field_limit)
    remaining = max(0, len(filtered) - field_offset)
    truncated = len(selected) < remaining
    sliced = dict(schema)
    sliced["columns"] = selected
    sliced["column_count"] = len(filtered)
    sliced["returned_column_count"] = len(selected)
    sliced["columns_truncated"] = truncated
    if truncated:
        sliced["next_field_offset"] = field_offset + len(selected)
    elif field_offset > 0:
        # 翻页读到最后一页的显式完成信号：不再需要继续翻页。
        sliced["column_page_complete"] = True
    return sliced


def _compact_full_schema_record(
    schema: Dict[str, Any],
    *,
    field_offset: int = 0,
    field_limit: Optional[int] = None,
    include_traceability: bool = True,
    lean_evidence: bool = False,
) -> Dict[str, Any]:
    table_name = _schema_table_name(schema)
    schema_name = str(schema.get("schema_name") or "").strip()
    table_ref = str(schema.get("table_ref") or "").strip()
    filtered, selected = _column_page_columns(schema.get("columns"), field_offset, field_limit)
    record: Dict[str, Any] = {
        "table_name": table_name,
        "comment": _semantic_schema_comment(schema),
        "semantic_metadata": schema.get("semantic_metadata"),
        "row_count": schema.get("row_count"),
        "source_layout": schema.get("source_layout"),
        "technical_name_mapping_required_count": schema.get(
            "technical_name_mapping_required_count"
        ),
        "generated_technical_name_count": schema.get(
            "generated_technical_name_count"
        ),
        "columns": [
            _compact_schema_column(
                column,
                include_traceability=include_traceability,
                lean_evidence=lean_evidence,
            )
            for column in selected
        ],
        "foreign_keys": [
            _compact_schema_foreign_key(foreign_key)
            for foreign_key in list(schema.get("foreign_keys") or [])
            if isinstance(foreign_key, dict)
        ],
    }
    truncated = False
    if field_limit is not None or len(selected) < len(filtered):
        remaining = max(0, len(filtered) - field_offset)
        truncated = len(selected) < remaining
        record["column_count"] = len(filtered)
        record["returned_column_count"] = len(selected)
        record["columns_truncated"] = truncated
        if truncated:
            record["next_field_offset"] = field_offset + len(selected)
    if field_offset > 0 and not truncated:
        # 翻页读到最后一页的显式完成信号：不再需要继续翻页。
        record["column_page_complete"] = True
    if schema_name and schema_name.lower() not in {"public", "dbo", "staging"}:
        record["schema_name"] = schema_name
    if table_ref and (table_ref != table_name or schema.get("source_layout")):
        record["table_ref"] = table_ref
    return {
        key: value
        for key, value in record.items()
        if value not in (None, "", [], {})
    }


def _serialized_json_size(value: Any) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        )
    )


def _compact_fields_schema_record(schema: Dict[str, Any]) -> Dict[str, Any]:
    """字段名目录：每表返回 字段名/类型/主键，不含语义注释，供一次性盘点全部表。"""
    fields: list[Dict[str, Any]] = []
    primary_keys: list[str] = []
    for column in list(schema.get("columns") or []):
        if not isinstance(column, dict) or not _schema_column_name(column):
            continue
        name = _schema_column_name(column)
        is_primary = bool(column.get("primary_key") or column.get("is_primary_key"))
        entry = {
            "name": name,
            "type": str(column.get("data_type") or column.get("type") or "").strip(),
        }
        if is_primary:
            entry["primary_key"] = True
            primary_keys.append(name)
        # 字段目录级只给「异常/值得关注的字段」带瘦身后的值域标签（长文本、疑似枚举、
        # 高空率、极低唯一率）：目录用来盘点，不能每列都膨胀；需要完整标签（含最高频值
        # 与全部枚举值）时用 detail=full 精读。
        tags = _compact_value_tags(column)
        if _value_tags_are_notable(tags):
            entry["value_tags"] = _compact_value_tags_for_directory(tags)
        fields.append(entry)
    record: Dict[str, Any] = {
        "table_name": _schema_table_name(schema),
        "field_count": len(fields),
        "fields": fields,
    }
    if primary_keys:
        record["primary_key_fields"] = primary_keys
    comment = _semantic_schema_comment(schema)
    if comment:
        record["comment"] = comment
    return {
        key: value
        for key, value in record.items()
        if value not in (None, "", [], {})
    }


# ── fetch_schemas(mode="index")：一次拿全库紧凑结构索引 ──────────────────────
# 为什么需要（2026-11-02 真机评测，project 654 / MySQL ds 760：100 表 / 8071 字段 / 184 外键）：
# 模型 24 分钟里调了 118 次 fetch_schemas 逐表读结构（每表 ~111 列），把上下文顶满、只覆盖
# 66/100 表；同时因为没有"一次的全库视图"，它断言"全库没有任何已声明外键"——而平台
# `/sources/760/tables` 实际有 79 张表、184 条外键。逐表读法既贵又容易得出错误结论。
# 索引只给「表名/中文名/列数/主键/外键计数与目标」这一层，不放列明细：
# 100 表真机实测约 15KB（默认分隔符 15,568 字符、紧凑序列化 14,291），模型一眼看清
# 全库规模与外键分布，再对要写属性的表用 mode="columns" 取列明细。
# **不要**再加第二个"全库概览"入口（工具语义会打架）。
_SCHEMA_INDEX_FK_TARGET_LIMIT = 5
_SCHEMA_INDEX_NOTE = (
    "大库建模：先用本 mode 拿全库概览，再对要写属性的表用 mode=columns 取列明细；"
    "不要逐表重复读结构。"
)


def _schema_index_fk_target(foreign_key: Mapping[str, Any]) -> str:
    """外键目标表名（只取表名，不带 schema 前缀，便于直接对上本库表）。

    在线连接器给的是 `referenced_table`（裸表名）与 `referenced_table_ref`
    （MySQL 为 `schema.table`）。索引列的是"指向哪张表"，优先裸表名；退回 ref 时
    去掉 schema 前缀——跨库同名表在索引层面按表名对上即可，精确引导仍看 columns 模式。
    """
    value = (
        foreign_key.get("referenced_table")
        or foreign_key.get("target_table")
        or foreign_key.get("referenced_table_ref")
        or foreign_key.get("to_table_hint")
        or ""
    )
    text = str(value or "").strip()
    if not text:
        return ""
    if "." in text:
        text = text.rsplit(".", 1)[-1].strip()
    return text


def _schema_primary_key_names(schema: Mapping[str, Any]) -> List[str]:
    """表级声明主键；没有表级声明时退回列级 primary_key 标记。

    口径与 `services.table_identity` 一致：表级声明（含用户在页面确认的业务键）优先，
    列级标记只作兜底，避免索引列出一个和 columns 模式/身份规则不一致的主键。
    """
    raw = schema.get("primary_key")
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.startswith("["):
            try:
                raw = json.loads(stripped)
            except (TypeError, ValueError):
                raw = [stripped]
        elif stripped:
            raw = [stripped]
        else:
            raw = []
    names: List[str] = []
    if isinstance(raw, (list, tuple)):
        names = [str(item or "").strip() for item in raw if str(item or "").strip()]
    if not names:
        names = [
            _schema_column_name(column)
            for column in list(schema.get("columns") or [])
            if isinstance(column, dict)
            and bool(column.get("primary_key") or column.get("is_primary_key"))
            and _schema_column_name(column)
        ]
    deduped: List[str] = []
    seen: set[str] = set()
    for name in names:
        key = name.casefold()
        if key not in seen:
            seen.add(key)
            deduped.append(name)
    return deduped


def _build_schema_index_entry(schema: Mapping[str, Any]) -> Dict[str, Any]:
    """单表 → 索引条目（字段名稳定、可自解释；**不含列明细**）。"""
    columns = [column for column in list(schema.get("columns") or []) if isinstance(column, dict)]
    foreign_keys = [
        foreign_key
        for foreign_key in list(schema.get("foreign_keys") or [])
        if isinstance(foreign_key, dict)
    ]
    entry: Dict[str, Any] = {
        "table_name": _schema_table_name(dict(schema)),
    }
    # 中文名取自表注释/语义展示名；没有就不放该键（不要造）。
    name_zh = _semantic_schema_comment(dict(schema))
    if name_zh:
        entry["name_zh"] = name_zh
    entry["column_count"] = sum(1 for column in columns if _schema_column_name(column))
    primary_keys = _schema_primary_key_names(schema)
    if primary_keys:
        # 复合主键用 `+` 连接（例：order_id+line_no）；字段名保持单一 string，不返回列明细。
        entry["primary_key"] = "+".join(primary_keys)
    entry["fk_count"] = len(foreign_keys)
    targets: List[str] = []
    seen_targets: set[str] = set()
    for foreign_key in foreign_keys:
        target = _schema_index_fk_target(foreign_key)
        key = target.casefold()
        if target and key not in seen_targets:
            seen_targets.add(key)
            targets.append(target)
    if targets:
        entry["fk_targets"] = targets[:_SCHEMA_INDEX_FK_TARGET_LIMIT]
        if len(targets) > _SCHEMA_INDEX_FK_TARGET_LIMIT:
            entry["fk_targets_truncated"] = True
    return entry


def _build_schema_index(
    schemas: Sequence[Mapping[str, Any]],
    datasource_id: Any,
    table_names: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """**纯函数**：把已读到的表结构折成「一次拿全库」的紧凑结构索引。

    返回契约见 `backend/tools/fetch_schemas/TOOL.md`（字段名稳定）：
    `{mode, datasource_id, summary{table_count, column_count,
    tables_with_foreign_keys, foreign_key_count}, tables[], notes[]}`。
    - `table_names` 只做收缩（按传入顺序），大小写不敏感；未匹配的表名进 notes，不静默丢；
    - `summary` 按**本次返回的表**统计（不传 table_names 时即全库），与 tables 自洽。
    """
    requested = [
        str(name or "").strip()
        for name in (table_names or [])
        if str(name or "").strip()
    ]
    requested_order = {
        name.casefold(): index for index, name in enumerate(requested)
    }
    indexed: List[tuple[int, Dict[str, Any]]] = []
    matched: set[str] = set()
    for schema in schemas or []:
        if not isinstance(schema, Mapping):
            continue
        entry = _build_schema_index_entry(schema)
        order = len(indexed)
        if requested:
            aliases = {
                str(entry.get("table_name") or "").strip().casefold(),
                str(schema.get("table_ref") or "").strip().casefold(),
            }
            hits = [requested_order[alias] for alias in aliases if alias in requested_order]
            if not hits:
                continue
            matched.update(
                alias for alias in aliases if alias in requested_order
            )
            order = min(hits)
        indexed.append((order, entry))
    if requested:
        indexed.sort(key=lambda item: item[0])
    tables = [entry for _order, entry in indexed]
    summary = {
        "table_count": len(tables),
        "column_count": sum(int(entry.get("column_count") or 0) for entry in tables),
        "tables_with_foreign_keys": sum(
            1 for entry in tables if int(entry.get("fk_count") or 0) > 0
        ),
        "foreign_key_count": sum(int(entry.get("fk_count") or 0) for entry in tables),
    }
    notes: List[str] = [_SCHEMA_INDEX_NOTE]
    if requested:
        notes.append(
            f"本次已按 table_names 收缩为 {len(tables)} 张表；拿全库概览请不传 table_names。"
        )
        missing = [name for name in requested if name.casefold() not in matched]
        if missing:
            suffix = "…" if len(missing) > 10 else ""
            notes.append(
                "table_names 中以下表未找到：" + "、".join(missing[:10]) + suffix
            )
    if not tables:
        notes.append(
            "没有读到表结构：在线关系型数据源需要先识别结构，文件型数据源需要先导入/识别。"
        )
    try:
        index_datasource_id: Any = int(datasource_id)
    except (TypeError, ValueError):
        index_datasource_id = datasource_id
    return {
        "mode": "index",
        "datasource_id": index_datasource_id,
        "summary": summary,
        "tables": tables,
        "notes": notes,
    }


def _lean_evidence_requested(payload: Dict[str, Any]) -> bool:
    """`detail=full` 是否走默认精简投影（除非调用方显式要完整治理元数据）。

    默认 True：真机量化显示完整投影里 `type_evidence` 独占 58%、单表 82.7 KB，
    结果必然被 offload，模型只能落盘后 grep（2026-10-15 A/B：167s/84 步）。
    """
    return not bool(payload.get("include_governance_evidence"))


def _resolve_schema_detail(
    payload: Dict[str, Any],
    *,
    schemas: list[Dict[str, Any]],
    source_samples: list[dict[str, Any]],
    budget: Optional[int] = None,
) -> str:
    requested = str(payload.get("detail") or "auto").strip().lower()
    if requested in {"summary", "fields", "full"}:
        return requested
    # 预算判断必须按**真正要下发的形状**量（2026-10-15：默认精简投影后 full 小了一截，
    # 若这里仍按旧形状估，会把能放下的 full 误判成 summary，模型又得反复读）。
    compact_full = [
        _compact_full_schema_record(schema, lean_evidence=_lean_evidence_requested(payload))
        for schema in schemas
    ]
    sample_payload = source_samples if source_samples else []
    effective_budget = (
        int(budget)
        if budget is not None
        else _fetch_schemas_model_result_budget()
    )
    if _serialized_json_size(
        {"schemas": compact_full, "source_samples": sample_payload}
    ) >= int(effective_budget * 0.72):
        return "summary"
    return "full"


def _fetch_schemas_tool_result_size(payload: Dict[str, Any]) -> int:
    display = payload.get("display") if isinstance(payload.get("display"), dict) else {}
    envelope = {
        "version": "v2",
        "tool_key": "fetch_schemas",
        "status": "completed",
        "success": True,
        "summary": "",
        "data": payload,
        "artifacts": [],
        "files": [],
        "action_links": [],
        "display": display,
        "error": None,
        "metrics": {},
        "retryable": False,
    }
    return _serialized_json_size(envelope)


def _compact_source_samples(
    samples: list[dict[str, Any]],
    *,
    max_rows_per_table: int = 1,
    max_fields_per_row: int = 8,
) -> list[dict[str, Any]]:
    compacted: list[dict[str, Any]] = []
    for item in samples:
        rows: list[dict[str, Any]] = []
        for raw_row in list(item.get("rows") or [])[:max_rows_per_table]:
            if not isinstance(raw_row, dict):
                continue
            rows.append(dict(list(raw_row.items())[:max_fields_per_row]))
        compacted.append({
            "table_name": item.get("table_name"),
            "rows": rows,
        })
    return compacted


def _schema_recognition_acceptance_failed(report: Any) -> bool:
    if not isinstance(report, dict):
        return False
    acceptance = report.get("acceptance")
    return isinstance(acceptance, dict) and acceptance.get("passed") is False


def _partial_structure_scope(
    structure_plan: list[dict[str, Any]] | None,
) -> tuple[set[str], dict[str, set[str]]]:
    """Return the tables and explicitly supplied fields covered by a partial plan.

    A partial structure refresh is an incremental fact update.  The plan may
    name a whole table, or may provide semantic evidence for only a few fields
    through ``column_type_semantics``/``columns[].type_semantics``.  The scope
    is used only for the incremental acceptance check; the persisted schema is
    still refreshed from the complete source.
    """
    tables: set[str] = set()
    fields_by_table: dict[str, set[str]] = {}
    for decision in structure_plan or []:
        if not isinstance(decision, dict) or decision.get("include_as_table") is False:
            continue
        table_name = str(
            decision.get("table_name")
            or decision.get("table_ref")
            or decision.get("sheet_name")
            or decision.get("source_table")
            or ""
        ).strip().casefold()
        if not table_name:
            continue
        tables.add(table_name)
        fields = fields_by_table.setdefault(table_name, set())
        semantics = decision.get("column_type_semantics")
        if isinstance(semantics, dict):
            fields.update(str(key).strip().casefold() for key in semantics if str(key).strip())
        columns = decision.get("columns")
        if isinstance(columns, list):
            for column in columns:
                if not isinstance(column, dict) or not isinstance(column.get("type_semantics"), dict):
                    continue
                field_name = str(
                    column.get("name") or column.get("column_name") or column.get("field_name") or ""
                ).strip().casefold()
                if field_name:
                    fields.add(field_name)
    return tables, fields_by_table


def _scope_schema_recognition_acceptance_for_partial_plan(
    acceptance: Any,
    structure_plan: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Evaluate only the facts submitted by an incremental structure plan.

    The complete report remains available as bounded readiness metadata, but a
    local semantic correction must not be rolled back because unrelated fields
    or auxiliary sheets still need later analysis.
    """
    if not isinstance(acceptance, dict):
        return {"passed": False, "scope": {"mode": "partial", "tables": []}}
    scope_tables, fields_by_table = _partial_structure_scope(structure_plan)

    def in_scope(item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        table = str(item.get("table_name") or item.get("table_ref") or "").strip().casefold()
        if table not in scope_tables:
            return False
        fields = fields_by_table.get(table) or set()
        if not fields:
            return True
        field = str(item.get("field_name") or item.get("column_name") or "").strip().casefold()
        return field in fields

    full_contract = dict(acceptance.get("field_type_contract") or {})
    contract = dict(full_contract)
    issue_keys = ("missing", "insufficient", "conflicts", "explicit_transform_required")
    for key in issue_keys:
        contract[key] = [item for item in list(full_contract.get(key) or []) if in_scope(item)]
    contract["fields_total"] = sum(len(fields) for fields in fields_by_table.values()) or int(
        full_contract.get("fields_total") or 0
    )
    contract["confirmed_fields"] = max(
        0,
        int(contract["fields_total"])
        - sum(len(contract.get(key) or []) for key in issue_keys if key != "explicit_transform_required"),
    )
    contract["explicit_transform_required_count"] = len(contract["explicit_transform_required"])
    contract["scope_only"] = True
    contract["passed"] = not any(contract.get(key) for key in issue_keys)

    physical = dict(acceptance.get("physical_source_contract") or {})
    physical_errors = [
        error for error in list(physical.get("errors") or [])
        if not scope_tables or str(error).split(":", 1)[0].strip().casefold() in scope_tables
    ]
    physical["errors"] = physical_errors
    physical["passed"] = not physical_errors
    source_coverage = dict(acceptance.get("source_coverage") or {})
    source_coverage.update({
        "mode": "partial_not_evaluated",
        "scope_passed": True,
    })
    scope_passed = bool(
        contract["passed"]
        and physical.get("passed", True)
        and dict(acceptance.get("persistence") or {}).get("passed", True)
    )
    scoped = dict(acceptance)
    # A partial correction may be valid in its own scope, but it cannot turn a
    # failed whole-source acceptance report into a modeling-ready datasource.
    scoped["passed"] = bool(acceptance.get("passed"))
    scoped["scope_passed"] = scope_passed
    scoped["scope"] = {
        "mode": "partial",
        "tables": sorted(scope_tables),
        "fields": {
            table: sorted(fields)
            for table, fields in sorted(fields_by_table.items())
            if fields
        },
    }
    scoped["full_dataset_readiness"] = {
        "passed": bool(acceptance.get("passed")),
        "missing_field_count": len(full_contract.get("missing") or []),
        "conflict_field_count": len(full_contract.get("conflicts") or []),
        "missing_source_count": len(source_coverage.get("missing_source_names") or []),
    }
    scoped["field_type_contract"] = contract
    scoped["physical_source_contract"] = physical
    scoped["source_coverage"] = source_coverage
    return scoped


def _bounded_list_contract(
    payload: Dict[str, Any],
    *,
    key: str,
    count_key: str,
    sample_key: str,
    sample_limit: int = 12,
) -> Dict[str, Any]:
    if key not in payload:
        return dict(payload)
    values = list(payload.get(key) or [])
    compact = {
        item_key: item_value
        for item_key, item_value in payload.items()
        if item_key != key
    }
    compact[count_key] = len(values)
    if len(values) <= sample_limit:
        compact[key] = values
    elif values:
        compact[sample_key] = values[:sample_limit]
    return compact


def _compact_relationship_evidence(evidence: Dict[str, Any]) -> Dict[str, Any]:
    bounded = dict(evidence or {})
    for key, count_key, sample_key in (
        ("accepted_relations", "accepted_relation_count", "accepted_relation_samples"),
        ("rejected_relations", "rejected_relation_count", "rejected_relation_samples"),
        ("candidate_relations", "candidate_relation_count", "candidate_relation_samples"),
        ("rejected_candidates", "rejected_candidate_count", "rejected_candidate_samples"),
    ):
        bounded = _bounded_list_contract(
            bounded,
            key=key,
            count_key=count_key,
            sample_key=sample_key,
        )
    return bounded


def _compact_shared_field(item: Any) -> Dict[str, Any]:
    if not isinstance(item, dict):
        return {"field_name": str(item or "")}
    tables = [
        str(value or "").strip()
        for value in list(item.get("tables") or [])
        if str(value or "").strip()
    ]
    return {
        "field_name": item.get("field_name"),
        "table_count": len(tables),
        **({"tables": tables[:6]} if tables else {}),
        **({"tables_truncated": True} if len(tables) > 6 else {}),
    }


def _compact_schema_recognition_acceptance(
    acceptance: Dict[str, Any],
) -> Dict[str, Any]:
    semantic = dict(acceptance.get("semantic") or {})
    semantic = _bounded_list_contract(
        semantic,
        key="missing_table_semantic_names",
        count_key="missing_table_semantic_name_count",
        sample_key="missing_table_semantic_name_samples",
    )
    semantic = _bounded_list_contract(
        semantic,
        key="missing_field_semantic_names",
        count_key="missing_field_semantic_name_count",
        sample_key="missing_field_semantic_name_samples",
    )
    semantic = _bounded_list_contract(
        semantic,
        key="missing_field_descriptions",
        count_key="missing_field_description_count",
        sample_key="missing_field_description_samples",
    )

    source_coverage = dict(acceptance.get("source_coverage") or {})
    for key in (
        "expected_source_names",
        "covered_source_names",
        "excluded_source_names",
        "missing_source_names",
    ):
        source_coverage = _bounded_list_contract(
            source_coverage,
            key=key,
            count_key=f"{key.removesuffix('_names')}_count",
            sample_key=f"{key.removesuffix('_names')}_samples",
        )

    physical_contract = _bounded_list_contract(
        dict(acceptance.get("physical_source_contract") or {}),
        key="errors",
        count_key="error_count",
        sample_key="error_samples",
    )

    field_type_contract = dict(acceptance.get("field_type_contract") or {})
    for key in (
        "missing",
        "insufficient",
        "conflicts",
        "explicit_transform_required",
    ):
        count_key = (
            "explicit_transform_required_count"
            if key == "explicit_transform_required"
            else f"{key}_count"
        )
        field_type_contract = _bounded_list_contract(
            field_type_contract,
            key=key,
            count_key=count_key,
            sample_key=f"{key}_samples",
        )

    relationships = dict(acceptance.get("relationships") or {})
    shared_fields = [
        _compact_shared_field(item)
        for item in list(relationships.pop("shared_fields", []) or [])
    ]
    if shared_fields:
        relationships["shared_field_count"] = len(shared_fields)
        relationships["shared_fields"] = shared_fields[:12]
        if len(shared_fields) > 12:
            relationships["shared_fields_truncated"] = True
    relationships = _bounded_list_contract(
        relationships,
        key="shared_fields_without_foreign_keys",
        count_key="shared_fields_without_foreign_keys_count",
        sample_key="shared_fields_without_foreign_keys_samples",
    )

    return {
        "passed": bool(acceptance.get("passed")),
        **(
            {"scope_passed": bool(acceptance.get("scope_passed"))}
            if "scope_passed" in acceptance
            else {}
        ),
        **(
            {"scope": dict(acceptance.get("scope") or {})}
            if isinstance(acceptance.get("scope"), dict)
            else {}
        ),
        **(
            {
                "full_dataset_readiness": dict(
                    acceptance.get("full_dataset_readiness") or {}
                )
            }
            if isinstance(acceptance.get("full_dataset_readiness"), dict)
            else {}
        ),
        "semantic": semantic,
        "source_coverage": source_coverage,
        "persistence": dict(acceptance.get("persistence") or {}),
        "physical_source_contract": physical_contract,
        "field_type_contract": field_type_contract,
        "mapping_readiness": dict(acceptance.get("mapping_readiness") or {}),
        "relationships": relationships,
    }


def _compact_schema_recognition_report(report: Dict[str, Any]) -> Dict[str, Any]:
    compact = dict(report or {})
    acceptance = compact.get("acceptance")
    if isinstance(acceptance, dict):
        compact["acceptance"] = _compact_schema_recognition_acceptance(acceptance)
    relationship_evidence = compact.get("relationship_evidence")
    if isinstance(relationship_evidence, dict):
        compact["relationship_evidence"] = _compact_relationship_evidence(
            relationship_evidence
        )
    return compact


def _schema_recognition_incomplete_error(report: Dict[str, Any]) -> str:
    acceptance = report.get("acceptance") if isinstance(report, dict) else {}
    field_contract = acceptance.get("field_type_contract") if isinstance(acceptance, dict) else {}
    if isinstance(field_contract, dict) and field_contract.get("passed") is False:
        conflicts = len(field_contract.get("conflicts") or [])
        insufficient = len(field_contract.get("insufficient") or [])
        missing = len(field_contract.get("missing") or [])
        total = conflicts + insufficient + missing
        if total:
            return (
                "结构识别尚未通过字段类型契约验收："
                f"还有 {total} 个字段缺少有效值域依据或存在类型冲突。"
            )
    return "结构识别结果尚未通过验收，需要补齐结构、持久化或字段类型依据后再继续。"


def _build_table_scope_metadata(
    *,
    datasource_type: Any,
    available_table_names: List[str],
    fetched_table_names: List[str],
    requested_table_names: List[str],
    max_tables: int,
    scope_key: str,
) -> Dict[str, Any]:
    available = [name for name in available_table_names if str(name or "").strip()]
    fetched = [name for name in fetched_table_names if str(name or "").strip()]
    available_lower = {name.lower() for name in available}
    fetched_lower = {name.lower() for name in fetched}
    unfetched = [name for name in available if name.lower() not in fetched_lower]
    requested = [name for name in requested_table_names if str(name or "").strip()]
    missing = [name for name in requested if name.lower() not in available_lower]
    truncated = len(fetched) < len([name for name in requested if name.lower() in available_lower]) if requested else len(fetched) < len(available)
    partial_requested = bool(requested) and len(fetched_lower) < len(available_lower)
    if partial_requested and truncated:
        scope = "partial_requested_truncated"
    elif partial_requested:
        scope = "partial_requested"
    elif truncated:
        scope = "truncated"
    else:
        scope = "full"
    is_complete = scope == "full" and not missing
    return {
        scope_key: scope,
        "is_complete": is_complete,
        "datasource_evidence_kind": _datasource_evidence_kind(datasource_type),
        "available_table_count": len(available),
        "available_table_names": available[:200],
        "fetched_table_count": len(fetched),
        "fetched_table_names": fetched,
        "requested_table_count": len(requested),
        "requested_table_names": requested,
        "missing_table_names": missing,
        "unfetched_table_names": unfetched[:200],
        "max_tables": max_tables,
    }


def _build_schema_scope_metadata(
    *,
    datasource_type: Any,
    available_table_names: List[str],
    returned_table_names: List[str],
    requested_table_names: List[str],
    remaining_table_names: List[str],
    missing_table_names: Optional[List[str]] = None,
    explicit_max_tables: Optional[int] = None,
) -> Dict[str, Any]:
    available = [name for name in available_table_names if str(name or "").strip()]
    returned = [name for name in returned_table_names if str(name or "").strip()]
    requested = [name for name in requested_table_names if str(name or "").strip()]
    remaining = [name for name in remaining_table_names if str(name or "").strip()]
    missing = [name for name in (missing_table_names or []) if str(name or "").strip()]
    available_lower = {name.lower() for name in available}
    requested_available = [name for name in requested if name.lower() in available_lower]
    request_complete = not remaining and not missing

    if requested:
        covers_all = (
            not missing
            and {name.lower() for name in requested_available} == available_lower
        )
        if remaining:
            scope = "partial_requested_truncated"
        elif covers_all:
            scope = "full"
        else:
            scope = "partial_requested"
    else:
        scope = "truncated" if remaining else "full"

    metadata: Dict[str, Any] = {
        "schema_scope": scope,
        "is_complete": scope == "full" and request_complete,
        "request_complete": request_complete,
        "datasource_evidence_kind": _datasource_evidence_kind(datasource_type),
        "available_table_count": len(available),
        "fetched_table_count": len(returned),
        "requested_table_count": len(requested),
    }
    if missing:
        metadata["missing_table_names"] = missing
    if remaining:
        metadata[
            "remaining_requested_table_names" if requested else "remaining_table_names"
        ] = remaining
    if explicit_max_tables is not None:
        metadata["max_tables"] = explicit_max_tables
    return metadata


def _table_scope_summary(prefix: str, metadata: Dict[str, Any], field_or_row_text: str) -> str:
    fetched = int(metadata.get("fetched_table_count") or 0)
    available = int(metadata.get("available_table_count") or fetched)
    scope = metadata.get("schema_scope") or metadata.get("sample_scope")
    if scope == "full":
        return f"{prefix}完整依据：{fetched}/{available} 张表、{field_or_row_text}"
    if scope == "truncated":
        return f"{prefix}前 {fetched}/{available} 张表、{field_or_row_text}；仍有 {max(available - fetched, 0)} 张未读取"
    if scope in {"partial_requested", "partial_requested_truncated"}:
        return f"{prefix}按请求读取部分依据：{fetched}/{available} 张表、{field_or_row_text}；仍有 {max(available - fetched, 0)} 张未读取"
    return f"{prefix}{fetched} 张表、{field_or_row_text}"


def _schema_response_payload(
    *,
    response_schemas: list[Dict[str, Any]],
    response_source_samples: list[dict[str, Any]],
    full_schemas: list[Dict[str, Any]],
    all_scoped_schemas: list[Dict[str, Any]],
    relationship_scope_schemas: list[Dict[str, Any]],
    available_table_names: list[str],
    requested_table_names: list[str],
    explicit_max_tables: Optional[int],
    datasource_id: Any,
    datasource_name: str,
    datasource_type: Any,
    schema_detail: str,
    source_evidence_kind: Optional[str],
    fetched_at: str,
    relationship_evidence: Optional[Dict[str, Any]] = None,
    source_relationship_facts: Optional[list[Dict[str, Any]]] = None,
    schemas_persisted: bool = False,
    requires_structure_plan: bool = False,
) -> Dict[str, Any]:
    source_evidence = bool(source_evidence_kind)
    returned_table_names = [_schema_table_name(schema) for schema in full_schemas]
    returned_lower = {name.lower() for name in returned_table_names}
    remaining_table_names = [
        _schema_table_name(schema)
        for schema in all_scoped_schemas
        if _schema_table_name(schema).lower() not in returned_lower
    ]
    scope_metadata = _build_schema_scope_metadata(
        datasource_type=datasource_type,
        available_table_names=available_table_names,
        returned_table_names=returned_table_names,
        requested_table_names=requested_table_names,
        remaining_table_names=remaining_table_names,
        explicit_max_tables=explicit_max_tables,
    )
    total_field_count = sum(
        len(schema.get("columns") or []) for schema in all_scoped_schemas
    )
    returned_field_count = sum(
        len(schema.get("columns") or []) for schema in full_schemas
    )
    summary = _table_scope_summary(
        "已读取源结构" if source_evidence else "已读取",
        scope_metadata,
        f"本批 {returned_field_count} 个字段",
    )
    column_paged_tables = [
        _schema_table_name(schema)
        for schema in full_schemas
        if bool(schema.get("columns_truncated"))
    ]
    if schema_detail == "fields":
        if remaining_table_names:
            detail_hint = (
                f"当前返回每张表的字段名目录（字段名/类型/主键），本批含 "
                f"{len(returned_table_names)} 张表，还有 {len(remaining_table_names)} 张未在结果中；"
                "请按 remaining_table_names 分簇继续读取，不要一次读全部表。"
                "需要字段注释、语义元数据或来源依据时，用 table_names 调用 detail=full 精读。"
            )
        else:
            detail_hint = (
                "当前返回每张表的字段名目录（字段名/类型/主键），不含字段语义注释；"
                "需要字段注释、语义元数据或来源依据时，请按相关 table_names 调用 detail=full 精读。"
            )
    elif schema_detail == "summary":
        detail_hint = (
            "当前返回 Schema 表级目录和已持久化关系两端。需要字段类型、注释和物理来源时，"
            "请按相关 table_names 调用 detail=full；工具会依据实际响应大小按完整表返回。"
        )
    elif column_paged_tables:
        next_offsets = {
            _schema_table_name(schema): schema.get("next_field_offset")
            for schema in full_schemas
            if bool(schema.get("columns_truncated"))
        }
        offset_hints = "、".join(
            f"表「{name}」→ field_offset={offset}"
            for name, offset in next_offsets.items()
        )
        detail_hint = (
            "本批包含被按列分批的宽表（columns_truncated=true），字段结构尚未读完："
            f"{offset_hints}。请携带 table_name 与对应 field_offset 继续读取后续列，"
            "逐页读完直到返回记录不带 columns_truncated / next_field_offset"
            "（最后一页带 column_page_complete=true）；读完前不要把该表表述为完整字段依据。"
            "表级未覆盖清单仍按 remaining_requested_table_names / remaining_table_names 继续读取。"
        )
    elif remaining_table_names:
        detail_hint = (
            "本批已返回完整字段结构（detail=full 按当前模型窗口与结果预算自动切批）；schema_relationships "
            "已覆盖本次请求范围的全部持久化关系。需要其余字段详情时，请使用 "
            "remaining_requested_table_names 或 remaining_table_names 按对象簇继续读取，"
            "不要一次 full 读全部表。"
        )
    else:
        detail_hint = None

    payload: Dict[str, Any] = {
        "schemas": response_schemas,
        "total_tables": len(all_scoped_schemas),
        "total_field_count": total_field_count,
        "returned_field_count": returned_field_count,
        "schema_detail": schema_detail,
        "full_schema_available": True,
        "detail_hint": detail_hint,
        **scope_metadata,
        "datasource_id": datasource_id,
        "datasource_name": datasource_name,
        "datasource_type": datasource_type,
        "relationship_evidence": relationship_evidence,
        "source_relationship_facts": list(source_relationship_facts or []),
        "schema_relationships": _compact_schema_relationships(
            relationship_scope_schemas
        ),
        "fetched_at": fetched_at,
        "display": {
            "title": (
                f"读取源结构: {datasource_name}"
                if source_evidence
                else f"读取表结构: {datasource_name}"
            ),
            "summary": summary,
            "highlights": [
                f"{len(full_schemas)}/{scope_metadata['available_table_count']} 张表",
                f"本批 {returned_field_count} 个字段",
            ],
            "metrics": {
                "table_count": len(full_schemas),
                "field_count": returned_field_count,
                "available_table_count": scope_metadata["available_table_count"],
                "fetched_table_count": scope_metadata["fetched_table_count"],
                "is_complete": scope_metadata["is_complete"],
                "request_complete": scope_metadata["request_complete"],
                "schema_detail": schema_detail,
            },
            "action_links": [],
        },
    }
    if source_evidence:
        payload.update({
            "datasource_evidence_kind": source_evidence_kind,
            "schemas_persisted": schemas_persisted,
        })
        if source_evidence_kind == "api_source" and not schemas_persisted:
            payload["catalog_status"] = "not_registered"
            payload["catalog_message"] = (
                "这是远端实时结构证据，未写入平台表目录，页面可能仍显示0张表；"
                "读取结构和连接测试都不会登记表。请按用户确认范围完成API资源绑定/结构登记后再核对页面。"
            )
            payload["display"]["summary"] = (
                f"远端读取到 {len(full_schemas)} 张表；平台表目录尚未登记，不能据此宣称接入完成。"
            )
        if source_evidence_kind == "local_structured_source":
            payload.update({
                "requires_structure_plan": requires_structure_plan,
                "shared_fields": build_shared_field_evidence(full_schemas),
                "source_samples": response_source_samples,
                "source_sample_detail": schema_detail,
            })
    return {
        key: value
        for key, value in payload.items()
        if value is not None
    }


def _fit_schema_response_to_budget(
    *,
    compact_schemas: list[Dict[str, Any]],
    full_schemas: list[Dict[str, Any]],
    fallback_schemas: list[Dict[str, Any]],
    source_samples: list[dict[str, Any]],
    payload_builder: Any,
    field_offset: int = 0,
    field_limit: Optional[int] = None,
    budget: Optional[int] = None,
    table_batch_limit: Optional[int] = None,
    lean_evidence: bool = True,
) -> Dict[str, Any]:
    effective_budget = (
        int(budget)
        if budget is not None
        else _fetch_schemas_model_result_budget()
    )

    def build_candidate(selected_count: int) -> Dict[str, Any]:
        selected_full = full_schemas[:selected_count]
        selected_names = {
            _schema_table_name(schema) for schema in selected_full
        }
        selected_samples = [
            sample
            for sample in source_samples
            if str(sample.get("table_name") or "").strip() in selected_names
        ]
        return payload_builder(
            response_schemas=compact_schemas[:selected_count],
            response_source_samples=selected_samples,
            full_schemas=selected_full,
        )

    if not compact_schemas:
        return build_candidate(0)

    lower = 1
    # detail=full 是「精读」，强制按表数切批（而非只按序列化预算），逼 Agent 按
    # 对象簇渐进读取，避免一次 full 读全部表把结果 offload 成大文件（见 12599 行
    # 字段详情 offload 的教训）。detail=fields 字段名目录在多表时同样会膨胀成
    # 大文件，也按表数切批（8 张）；summary 是表级目录，体量小不受此限。
    upper = len(compact_schemas)
    if table_batch_limit is not None and table_batch_limit > 0:
        upper = min(upper, table_batch_limit)
    best: Optional[Dict[str, Any]] = None
    while lower <= upper:
        selected_count = (lower + upper) // 2
        candidate = build_candidate(selected_count)
        if _fetch_schemas_tool_result_size(candidate) <= effective_budget:
            best = candidate
            lower = selected_count + 1
        else:
            upper = selected_count - 1
    if best is not None:
        return best

    # 单表就超过响应预算（宽表：字段很多或字段语义注释很长）：
    # 不再把整张表压进一个响应，退化为该表的“列分页”——按字段批次稳定切片，
    # 让 Agent 用 table_name + field_offset 继续读完剩余列，而不是只看一张残表。
    # fallback_schemas 始终是未分页的原始表结构，保证从 field_offset 起只切一次。
    single_table = fallback_schemas[0]
    filtered_columns, _ = _column_page_columns(
        single_table.get("columns"), 0, None
    )
    table_name = _schema_table_name(single_table)

    def build_column_candidate(column_limit: int) -> Dict[str, Any]:
        sliced = _apply_field_page_to_schema(
            single_table,
            field_offset=field_offset,
            field_limit=column_limit,
        )
        compact = _compact_full_schema_record(
            single_table,
            field_offset=field_offset,
            field_limit=column_limit,
            lean_evidence=lean_evidence,
        )
        return payload_builder(
            response_schemas=[compact],
            response_source_samples=[],
            full_schemas=[sliced],
        )

    column_lower = 1
    column_upper = max(1, len(filtered_columns) - field_offset)
    best_column_limit: Optional[int] = None
    while column_lower <= column_upper:
        column_limit = (column_lower + column_upper) // 2
        candidate = build_column_candidate(column_limit)
        if _fetch_schemas_tool_result_size(candidate) <= effective_budget:
            best_column_limit = column_limit
            column_lower = column_limit + 1
        else:
            column_upper = column_limit - 1
    if best_column_limit is None:
        # 连 1 列都放不下（极端长注释字段）：仍返回 1 列，保证可继续翻页
        best_column_limit = 1
    candidate = build_column_candidate(best_column_limit)
    candidate["single_table_exceeds_response_budget"] = True
    next_offset = field_offset + best_column_limit
    candidate["column_page_hint"] = (
        f"表「{table_name}」字段过多（共 {len(filtered_columns)} 列），本批只返回第 "
        f"{field_offset + 1}–{min(next_offset, len(filtered_columns))} 列。"
        f"继续调用 fetch_schemas(datasource_id 不变, table_name=\"{table_name}\", "
        f"detail=\"full\", field_offset={next_offset}) 读取后续列，"
        "逐页读完直到返回记录不带 columns_truncated / next_field_offset（最后一页带 "
        "column_page_complete=true）；读完前不要对这张表下“已完整读取”的结论。"
    )
    return candidate


def _normalize_table_alias(value: Any) -> str:
    return canonical_source_token(value)


async def _build_table_alias_index(db: AsyncSession, datasource_id: int) -> Dict[str, str]:
    result = await db.execute(
        select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
    )
    alias_index: Dict[str, str] = {}
    for row in result.scalars().all():
        logical_name = _normalize_table_alias(row.table_name)
        if not logical_name:
            continue
        for value in (row.table_name, row.schema_name, row.table_ref, row.table_comment):
            alias = _normalize_table_alias(value)
            if alias:
                alias_index[alias] = logical_name
    return alias_index


def _schema_matches_requested_table(
    schema: Dict[str, Any],
    requested: set[str],
    alias_index: Optional[Dict[str, str]] = None,
) -> bool:
    candidates = [
        schema.get("table_name"),
        schema.get("name"),
        schema.get("table_ref"),
        schema.get("schema_name"),
        schema.get("table_comment"),
        schema.get("comment"),
    ]
    for candidate in candidates:
        if candidate is None:
            continue
        text = str(candidate).strip().lower()
        if text in requested:
            return True
        if alias_index and alias_index.get(text) in requested:
            return True
        if isinstance(candidate, dict):
            nested_text = str(candidate.get("text") or "").strip().lower()
            if nested_text in requested:
                return True
            if alias_index and alias_index.get(nested_text) in requested:
                return True
    return False


def _filter_schemas_by_requested_tables(
    schemas: List[Dict[str, Any]],
    requested_table_names: List[str],
    alias_index: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    if not requested_table_names:
        return schemas, []
    requested = {name.strip().lower() for name in requested_table_names if name.strip()}
    filtered = [schema for schema in schemas if _schema_matches_requested_table(schema, requested, alias_index)]
    matched = set()
    for schema in filtered:
        for name in requested:
            if _schema_matches_requested_table(schema, {name}, alias_index):
                matched.add(name)
    missing = [
        name for name in requested_table_names
        if name.strip().lower() not in matched
    ]
    return filtered, missing


async def adapter_test_connection(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Test a data-source connection governed by the runtime.

    payload expectations:
        datasource_id (int): ID of the DataSource to test

    Returns:
        (result_payload, status_text, success_bool)
    """
    datasource_id = payload.get("datasource_id")
    if not datasource_id:
        return {
            "connected": False,
            "error": "缺少数据源 ID，无法测试连接。",
            "datasource_id": None,
        }, "missing_params", False

    try:
        from services.connector_manager import connector_manager

        result = await db.execute(
            select(DataSource).where(DataSource.id == int(datasource_id))
        )
        ds = result.scalar_one_or_none()
        if ds is None:
            return {
                "connected": False,
                "error": f"未找到数据源：{datasource_id}",
                "datasource_id": datasource_id,
            }, "datasource_not_found", False

        ds_type = str(ds.type or "").lower()
        ds_config = ds.config if isinstance(ds.config, dict) else {}

        # 文件型数据源：检查文件可访问性而非"连接"
        file_based_types = set(LOCAL_STRUCTURED_SOURCE_TYPES)
        if ds_type in file_based_types:
            if ds_type == "staging":
                table_count = await db.scalar(
                    select(func.count(TableSchema.id)).where(TableSchema.data_source_id == int(datasource_id))
                )
                row_count = await db.scalar(
                    select(func.count(DatasourceRow.id)).where(DatasourceRow.datasource_id == int(datasource_id))
                )
                return {
                    "connected": True,
                    "datasource_id": datasource_id,
                    "datasource_name": ds.name,
                    "datasource_type": ds_type,
                    "storage_mode": "local_postgres",
                    "tested_at": datetime.now().isoformat(),
                    "display": {
                        "title": f"本地数据源验证: {ds.name}",
                        "summary": f"本地结构化数据源可读，包含 {int(table_count or 0)} 张表、{int(row_count or 0)} 行数据",
                        "highlights": ["本地可读", f"{int(table_count or 0)} 张表", f"{int(row_count or 0)} 行"],
                        "metrics": {"connected": 1, "table_count": int(table_count or 0), "row_count": int(row_count or 0)},
                        "action_links": [],
                    },
                }, "completed", True
            file_path = ds_config.get("file_path")
            if not file_path:
                return {
                    "connected": False,
                    "datasource_id": datasource_id,
                    "datasource_name": ds.name,
                    "datasource_type": ds_type,
                    "error": f"文件型数据源配置缺少 file_path 字段",
                }, "config_error", False

            from pathlib import Path as _Path
            from app.config import settings as _settings
            storage_dir = getattr(_settings, 'FILE_STORAGE_PATH', './storage')
            abs_path = _Path(file_path) if _Path(file_path).is_absolute() else _Path(storage_dir) / file_path

            if not abs_path.exists():
                return {
                    "connected": False,
                    "datasource_id": datasource_id,
                    "datasource_name": ds.name,
                    "datasource_type": ds_type,
                    "error": f"数据文件不存在：{file_path}",
                    "file_path": str(file_path),
                }, "file_not_found", False

            return {
                "connected": True,
                "datasource_id": datasource_id,
                "datasource_name": ds.name,
                "datasource_type": ds_type,
                "file_path": str(file_path),
                "file_size_bytes": abs_path.stat().st_size,
                "tested_at": datetime.now().isoformat(),
                "display": {
                    "title": f"文件验证: {ds.name}",
                    "summary": f"文件 {_Path(file_path).name} 存在且可读（{abs_path.stat().st_size // 1024}KB）",
                    "highlights": ["文件可读", f"类型: {ds_type}", f"大小: {abs_path.stat().st_size // 1024}KB"],
                    "metrics": {"connected": 1, "file_size_kb": abs_path.stat().st_size // 1024},
                    "action_links": [],
                },
            }, "completed", True

        # API/database connector receives only an ephemeral, hydrated config.
        # The persisted datasource keeps the opaque secret_ref and never the
        # decrypted value.
        connector_config = await datasource_secret_service.hydrate_datasource_config(
            db,
            project_id=int(ds.project_id),
            connector_key=ds_type,
            config=ds_config,
            datasource_id=int(ds.id),
        )
        runtime_config = _connector_runtime_config(connector_config)
        if ds_type in DATABASE_SOURCE_TYPES:
            connector_config["host"] = runtime_config.get("runtime_host") or connector_config.get("host")
        connector = connector_manager.get_connector(ds_type, connector_config)
        start = time.monotonic()
        connected = await connector.connect()
        elapsed_ms = (time.monotonic() - start) * 1000
        try:
            await connector.close()
        except Exception:
            pass

        config_patch = _connection_status_patch(connected=bool(connected), elapsed_ms=elapsed_ms)
        if ds_type in DATABASE_SOURCE_TYPES:
            config_patch["runtime_host"] = runtime_config.get("runtime_host")
            config_patch["connection_test_source_host"] = ds_config.get("host")
        ds.config = {**ds_config, **config_patch}
        if connected:
            ds.status = "connected"
        else:
            ds.status = "connection_failed"
        await db.flush()

        status_text = "连接成功" if connected else "连接失败"
        summary = f"数据源 {ds.name} {status_text}（耗时 {round(elapsed_ms, 1)}ms）"

        return {
            "connected": connected,
            "connection_tested": True,
            "connection_status": "connected" if connected else "failed",
            "verification_scope": "connection_only",
            "schema_registration_verified": False,
            "next_action_hint": "本次仅验证连通性，未解析或登记表结构；不能据此判断页面表目录已完整。",
            "datasource_id": datasource_id,
            "datasource_name": ds.name,
            "datasource_type": ds_type,
            "source_host": ds_config.get("host") if ds_type in DATABASE_SOURCE_TYPES else None,
            "runtime_host": runtime_config.get("runtime_host") if ds_type in DATABASE_SOURCE_TYPES else None,
            "elapsed_ms": round(elapsed_ms, 1),
            "tested_at": datetime.now().isoformat(),
            "display": {
                "title": f"连接测试: {ds.name}",
                "summary": summary,
                "highlights": [status_text, f"耗时 {round(elapsed_ms, 1)}ms", f"类型: {ds_type}"],
                "metrics": {
                    "connected": 1 if connected else 0,
                    "elapsed_ms": round(elapsed_ms, 1),
                },
                "action_links": [
                    {"label": "查看数据源", "type": "navigate", "route": {"path": f"/data-access/{datasource_id}"}}
                ] if connected else [],
            },
        }, "completed", connected

    except Exception as exc:
        logger.exception(f"test_connection failed for datasource {datasource_id}: {exc}")
        try:
            result = await db.execute(select(DataSource).where(DataSource.id == int(datasource_id)))
            ds = result.scalar_one_or_none()
            if ds is not None:
                ds_config = ds.config if isinstance(ds.config, dict) else {}
                failure_patch = _connection_status_patch(connected=False, error=str(exc)[:300])
                if str(ds.type or "").lower() in DATABASE_SOURCE_TYPES:
                    runtime_config = _connector_runtime_config(ds_config)
                    failure_patch.update({
                        "runtime_host": runtime_config.get("runtime_host"),
                        "connection_test_source_host": ds_config.get("host"),
                    })
                ds.config = {
                    **ds_config,
                    **failure_patch,
                }
                ds.status = "connection_failed"
                await db.flush()
        except Exception:
            logger.debug("failed to persist connection failure for datasource %s", datasource_id, exc_info=True)
        return {
            "connected": False,
            "connection_tested": True,
            "connection_status": "failed",
            "error": f"连接测试异常: {str(exc)[:300]}",
            "datasource_id": datasource_id,
        }, "error", False




async def adapter_preview_data(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Preview governed data from a datasource table.

    payload expectations:
        datasource_id (int)
        table_name   (str)
        limit        (int, default 100)
        offset       (int, default 0)
        filters      (str, optional SQL WHERE clause)

    Returns:
        (result_payload, status_text, success_bool)
    """
    if "requests" in payload:
        from services.modeling_workspace import sample_batch

        try:
            return await sample_batch(db, payload, conversation, session_id)
        except ValueError as exc:
            return {"error": str(exc)}, "invalid_params", False
    if payload.get("destination") == "workspace":
        from services.modeling_workspace import sample_file

        try:
            return await sample_file(db, payload, conversation, session_id)
        except ValueError as exc:
            return {"error": str(exc)}, "invalid_params", False
    datasource_id = payload.get("datasource_id")
    table_name = payload.get("table_name")
    table_names = payload.get("table_names")
    if table_names and (payload.get('key_lookup') is not None or payload.get('page_token')):
        return {'error': '按键查询和续页需要指定一个 table_name。'}, 'invalid_params', False
    if table_names:
        # 多表代表性抽样：合并原 sample_records 的能力（table_names / field_names /
        # sample_size / sampling_strategy / offset）。sample_records 工具已删除，
        # 其能力由 preview_data 的多表抽样模式承接。
        from services.tools.adapters.knowledge import adapter_sample_records

        return await adapter_sample_records(
            db,
            payload=payload,
            conversation=conversation,
            session_id=session_id,
        )
    if not datasource_id or not table_name:
        return {
            "columns": [],
            "rows": [],
            "total_count": 0,
            "has_more": False,
            "error": "缺少数据源 ID 或表名，无法预览数据。",
        }, "missing_params", False

    limit = int(payload.get("limit") or 0) or None
    offset = int(payload.get("offset", 0))
    filter_spec = payload.get("filters")
    # 抽样策略：工具参数名是 sampling_strategy（旧调用方可能写 strategy）。
    # 代表性策略（spread/random/stratified/reservoir）只在文件型数据源真正生效；
    # 关系型 / API 源走受控分页，reader 会在 sampling_meta 里给出降级说明。
    requested_strategy = str(
        payload.get("sampling_strategy") or payload.get("strategy") or ""
    ).strip().lower() or None
    stratify_fields = [
        str(item).strip()
        for item in (payload.get("stratify_fields") or [])
        if str(item).strip()
    ]
    order_by = [
        {"column": str(item.get("column") or "").strip(), "direction": str(item.get("direction") or "asc").strip().lower()}
        for item in (payload.get("order_by") or [])
        if isinstance(item, dict) and str(item.get("column") or "").strip()
    ]
    projected_columns = [
        str(item).strip() for item in (payload.get("columns") or []) if str(item).strip()
    ]
    random_seed: int | None = None
    if payload.get("random_seed") not in (None, ""):
        try:
            random_seed = int(payload["random_seed"])
        except (TypeError, ValueError):
            random_seed = None
    try:
        filters = normalize_filters(filter_spec)
        validate_filters(filters)
        result = await db.execute(
            select(DataSource).where(DataSource.id == int(datasource_id))
        )
        ds = result.scalar_one_or_none()
        context_project = getattr(conversation, 'project_id', None) or payload.get('project_id')
        if ds is None or (context_project and int(context_project) != int(ds.project_id)):
            return {
                "columns": [], "rows": [], "total_count": 0, "has_more": False,
                "error": f"当前项目未找到数据源：{datasource_id}",
            }, "datasource_not_found", False

        actor_id = (getattr(conversation, 'user_id', None) or getattr(conversation, 'owner_user_id', None))
        scope = {'project_id': int(ds.project_id), 'datasource_id': int(datasource_id),
                 'table_name': str(table_name), 'table_ref': payload.get('table_ref'),
                 'schema_name': payload.get('schema_name')}
        if payload.get('key_lookup') is not None:
            from services.source_key_lookup import lookup_source_keys

            if filters or offset or order_by or payload.get('page_token'):
                return {'error': '按键查询请只指定 key_lookup 与要返回的 columns。'}, 'invalid_params', False
            result = await lookup_source_keys(SourceDataReader(db), scope=scope, datasource_type=ds.type,
                                              lookup=payload['key_lookup'], columns=projected_columns, actor_id=actor_id)
            return result, 'completed', True

        # 项目级接入默认值（dataAccessDefaults）过去只声明未消费，这里真正生效：
        # previewRows 作为未显式传 limit 时的默认行数；samplingStrategy 只对文件型
        # 数据源作为默认策略（关系型仍只承诺受控分页，避免给出误导性的代表性抽样承诺）。
        limit_from_project_policy = False
        try:
            from app.services.project_policy_service import get_project_policy, resolve_data_access_defaults

            policy_defaults = resolve_data_access_defaults(
                await get_project_policy(db, int(getattr(ds, "project_id", 0) or 0))
            )
        except Exception:
            policy_defaults = {}
        if limit is None and policy_defaults.get("preview_rows"):
            limit = int(policy_defaults["preview_rows"])
            limit_from_project_policy = True
        resolved_limit = max(1, min(int(limit or 100), 500))
        limit_clamped = limit is not None and int(limit) != resolved_limit
        limit = resolved_limit
        if not requested_strategy and ds.type in LOCAL_STRUCTURED_SOURCE_TYPES:
            requested_strategy = policy_defaults.get("sampling_strategy")

        # A newly registered file source exposes read-only layout evidence through
        # fetch_schemas, but preview_data is intentionally backed by the persisted
        # TableSchema/DatasourceRow contract.  Return an actionable contract
        # result instead of leaking a generic TableSchema 404 to the Harness.
        if ds.type in LOCAL_STRUCTURED_SOURCE_TYPES:
            schema_count = await db.scalar(
                select(func.count(TableSchema.id)).where(
                    TableSchema.data_source_id == int(datasource_id)
                )
            )
            if not int(schema_count or 0):
                return {
                    "columns": [],
                    "rows": [],
                    "total_count": 0,
                    "has_more": False,
                    "datasource_id": datasource_id,
                    "datasource_name": ds.name,
                    "table_name": table_name,
                    "schemas_persisted": False,
                    "error_code": "structure_not_persisted",
                    "error": "该文件数据源的结构尚未落库，当前只能读取 fetch_schemas 返回的源依据；请先调用 analyze_structure，再使用 preview_data。",
                    "next_required_op": "analyze_structure",
                }, "structure_not_persisted", False

        read_result = await SourceDataReader(db).read_table_sample(
            **scope,
            limit=limit,
            offset=offset,
            purpose="tool_preview",
            strategy=requested_strategy,
            stratify_fields=stratify_fields or None,
            sampling_seed=random_seed,
            order_by=order_by or None,
            columns=projected_columns or None,
            filters=filters,
            **({'page_token': payload.get('page_token'), 'preview_actor_id': actor_id}
               if payload.get('page_token') or actor_id else {}),
        )

        row_count = len(read_result.rows[:limit])
        col_count = len(read_result.columns)
        requested_table_name = str(table_name)
        resolved_table_name = str(read_result.table_name or requested_table_name)
        sampling_meta = dict(read_result.sampling_meta or {})
        page_filter = sampling_meta.get("filter_scope") == "current_page"
        pagination = getattr(read_result, 'pagination', None) or {}
        total_count = read_result.total_count
        if pagination:
            has_more = bool(pagination.get('has_more'))
        elif page_filter:
            has_more = bool(sampling_meta.get('has_more'))
        else:
            has_more = total_count is not None and total_count > offset + row_count
        return {
            "columns": read_result.columns,
            "rows": read_result.rows[:limit],
            "total_count": read_result.total_count,
            "has_more": has_more,
            **({'pagination': pagination} if pagination else {}),
            "next_action": (
                '保留同一资源、查询参数和页大小，并传入 pagination.next_page_token。'
                if pagination.get('next_page_token') else
                '以当前页作为样本，需要完整覆盖时使用受控读取或导出。'
            ),
            "datasource_id": datasource_id,
            "datasource_name": ds.name,
            "requested_table_name": requested_table_name,
            "table_name": resolved_table_name,
            "table_ref": read_result.table_ref,
            "sampled_at": datetime.now().isoformat(),
            "sampling": {
                "requested_strategy": sampling_meta.get("requested_strategy"),
                "effective_strategy": sampling_meta.get("effective_strategy") or read_result.strategy,
                "candidate_row_count": sampling_meta.get("candidate_row_count"),
                "selection_reason": sampling_meta.get("selection_reason"),
                "stratify_fields": sampling_meta.get("stratify_fields"),
                "random_seed": sampling_meta.get("random_seed"),
                "storage_mode": read_result.storage_mode,
                "pushdown": sampling_meta.get("pushdown"),
                **({
                    "filter_scope": "current_page",
                    "total_count_scope": sampling_meta.get("total_count_scope", "unfiltered_source"),
                    "filter_note": "仅过滤已读取的来源页，请勿用当前页的命中数判断全表关系覆盖。",
                } if page_filter else {}),
                **({"order_by_note": sampling_meta["order_by_note"]} if sampling_meta.get("order_by_note") else {}),
                **({"query_timed_out": True} if sampling_meta.get("query_timed_out") else {}),
                **({"primary_key": sampling_meta["primary_key"], "key_count": sampling_meta.get("key_count"),
                    "key_range": sampling_meta.get("key_range")} if sampling_meta.get("primary_key") else {}),
                **({"limit_from_project_policy": True} if limit_from_project_policy else {}),
                **({"limit_clamped_to_max": True} if limit_clamped else {}),
            },
            "display": {
                "title": f"预览数据: {requested_table_name}",
                "summary": (
                    f"当前页命中 {row_count} 行、返回 {col_count} 列" + (
                        f"（来源未过滤总数 {total_count} 行）" if total_count is not None else ""
                    ) if page_filter else f"共 {row_count} 行、{col_count} 列" + (
                        f"（总计 {total_count} 行）" if total_count is not None and total_count > row_count else ""
                    )
                ),
                "highlights": [f"{row_count} 行采样", f"{col_count} 个字段"],
                "metrics": {"row_count": row_count, "column_count": col_count, "total_count": read_result.total_count},
                "action_links": [],
            },
        }, "completed", True

    except Exception as exc:
        logger.exception(f"preview_data failed for {datasource_id}.{table_name}: {exc}")
        return {
            "columns": [],
            "rows": [],
            "total_count": 0,
            "has_more": False,
            "error": str(exc),
            "datasource_id": datasource_id,
            "table_name": table_name,
        }, "error", False




async def adapter_export_source_rows(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """把数据源表行流式导出到工作区文件，供脚本处理（兜底生成 SQL/MQL/ontomap）。

    与 ``preview_data`` 的边界：preview 只给「样本核验」（单页 ≤500 行，行数据进模型
    上下文）；本工具把全量/按需行落到工作区 ``outputs/`` 文件，模型只拿摘要，避免
    token 爆炸与手工搬运。2026-11-01 用户拍板的全类型兜底取数路径。
    """
    from services.source_row_export import SourceRowExportError, export_source_rows
    from services.tools.assets import ToolAssetResolver

    supplied = payload.get("_explicit_tool_arg_keys")
    if supplied is not None:
        known = ToolAssetResolver().resolve("export_source_rows").input_schema["properties"]
        unknown = sorted(set(supplied) - known.keys() - {"project_id", "conversation_id", "file_format"})
        if unknown:
            return {"error": f"未知参数 {', '.join(unknown)}；列投影使用 columns。", "unknown_parameters": unknown}, "invalid_params", False
    if "fields" in payload or "field_names" in payload:
        return {"error": "导出列投影使用 columns，未读取或写入任何行。"}, "invalid_params", False

    datasource_id = payload.get("datasource_id")
    bound_project = getattr(conversation, "project_id", None)
    requested_project = payload.get("project_id")
    if conversation is not None and (not bound_project or (requested_project and str(requested_project) != str(bound_project))):
        return {"success": False, "error": "导出项目必须与当前会话绑定的项目一致"}, "invalid_params", False
    project_id = bound_project or requested_project
    conversation_id = str(getattr(conversation, "conversation_id", None) or session_id or "").strip() or None
    if payload.get("conversation_id") and payload["conversation_id"] != conversation_id:
        return {"success": False, "error": "导出文件必须写入当前会话工作区"}, "invalid_params", False
    user_id = getattr(conversation, "owner_user_id", None)
    execution = payload.get("execution", "inline")
    job_token = payload.get("job_token")
    if (execution == "background" or job_token) and not (project_id and conversation_id and user_id):
        return {"success": False, "error": "后台导出需要已绑定项目的当前会话"}, "missing_params", False
    table_name = str(payload.get("table_name") or "").strip()
    if not job_token and not (datasource_id and project_id and table_name):
        return {"success": False, "error": "缺少 datasource_id / project_id / table_name，无法导出源数据行。"}, "missing_params", False
    file_format = str(payload.get("format") or payload.get("file_format") or "jsonl").strip().lower()
    try:
        filters = normalize_filters(payload.get("filters"))
        validate_filters(filters)
    except Exception as exc:  # noqa: BLE001 - 过滤条件不合法时回可行动错误
        return {
            "success": False,
            "error": f"filters 不合法：{exc}",
        }, "invalid_params", False
    try:
        if job_token:
            from services.tasks.source_row_export_tasks import get_source_row_export

            result = await get_source_row_export(token=job_token, project_id=int(project_id),
                                                 conversation_id=conversation_id, user_id=int(user_id))
        else:
            params = dict(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_name=table_name,
                columns=payload.get("columns"),
                filters=filters,
                order_by=payload.get("order_by"),
                offset=int(payload.get("offset") or 0),
                limit=payload.get("limit"),
                max_rows=payload.get("max_rows"),
                max_scanned_rows=payload.get("max_scanned_rows"),
                max_pages=payload.get("max_pages"),
                max_bytes=payload.get("max_bytes"),
                resume_token=payload.get("resume_token"),
                batch_size=payload.get("batch_size"),
                file_format=file_format,
                file_path=payload.get("file_path"),
                reuse_workspace=bool(conversation_id),
                refresh=bool(payload.get("refresh")),
                conversation_id=conversation_id,
                timeout_seconds=payload.get("timeout_seconds"),
                schema_name=payload.get("schema_name"),
                table_ref=payload.get("table_ref"),
            )
            if execution == "background":
                from services.tasks.source_row_export_tasks import submit_source_row_export

                result = await submit_source_row_export(params=params, user_id=int(user_id))
            else:
                result = await export_source_rows(db, **params)
    except SourceRowExportError as exc:
        return {"success": False, "error": str(exc)}, "invalid_params", False
    except Exception as exc:  # noqa: BLE001 - 导出失败要回可读错误，不吞异常栈
        logger.exception("export_source_rows failed: %s", exc)
        return {"success": False, "error": str(exc)}, "failed", False

    status = result["status"]
    if status in {"queued", "running", "failed"}:
        return {**result, "success": status != "failed"}, status, status != "failed"

    row_count = int(result.get("row_count") or 0)
    columns = list(result.get("columns") or [])
    summary = (
        f"{'已复用' if result.get('reused') else '已导出'} {row_count} 行，文件 {result.get('file_path')}"
        f"（{result.get('format')}，{result.get('byte_size')} 字节）"
        + ("，已到读取终点" if result["complete"] else f"，本次部分导出（{result['stop_reason']}）")
    )
    return {
        **result,
        "success": True,
        "summary": summary,
        "display": {
            "title": f"导出数据: {result.get('table_name')}",
            "summary": summary,
            "highlights": [
                f"{row_count} 行",
                f"{len(columns)} 个字段",
                f"文件: {result.get('file_path')}",
            ],
            "metrics": {
                "row_count": row_count,
                "column_count": len(columns),
                "byte_size": result.get("byte_size"),
                "elapsed_ms": result.get("elapsed_ms"),
            },
            "action_links": [],
        },
    }, "completed" if result["complete"] else "partial", True


async def adapter_inspect_joint_extraction(db, *, payload, conversation=None, session_id=""):
    from services.joint_preparation_commands import EvidenceRequest, inspect_evidence, validation_failure

    try:
        declared = set(payload.get('_explicit_tool_arg_keys') or []) - {'project_id'}
        unknown = declared - EvidenceRequest.model_fields.keys()
        if unknown:
            raise ValueError(f"预检或试抽参数未登记：{', '.join(sorted(unknown))}。运行方式请使用 mode。")
        request = EvidenceRequest.model_validate({k: payload[k] for k in EvidenceRequest.model_fields if k in payload})
        result = await inspect_evidence(db, _preparation_project(payload, conversation), request)
    except ValueError as exc:
        return validation_failure(exc), "validation_failed", False
    return {"success": True, **result}, "completed", True


async def adapter_fetch_datasources(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """列出项目下所有已注册的数据源（名称 + ID + 类型 + 状态 + 表数）。

    供 LLM Agent 在自由探索时发现可用的数据源，不需要预先知道 datasource_id。
    """
    if payload.get("joint_preparation_id") is not None:
        from services.joint_preparation_commands import read_job

        try:
            project_id = _preparation_project(payload, conversation)
            result = await read_job(db, project_id, int(payload["joint_preparation_id"]),
                                    int(payload.get("group_offset", 0)), int(payload.get("group_limit", 25)))
        except ValueError as exc:
            return {"error": str(exc)}, "validation_failed", False
        # A failed job is a successful status read. The ToolGateway reserves top-level error for invocation failures.
        return {k: v for k, v in result.items() if k != "error" or not v}, "completed", True
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    if not project_id:
        return {"datasources": [], "error": "缺少 project_id，无法列出数据源。"}, "missing_params", False

    try:
        from services.datasource_catalog import catalog_table_counts, filter_catalog_datasources

        result = await db.execute(
            select(DataSource).where(DataSource.project_id == int(project_id))
        )
        sources = filter_catalog_datasources(result.scalars().all())
        table_counts = await catalog_table_counts(db, [ds.id for ds in sources])

        items = []
        for ds in sources:
            items.append({
                "id": ds.id,
                "name": ds.name,
                "type": ds.type,
                "status": ds.status,
                "table_count": table_counts.get(ds.id, 0),
                "description": getattr(ds, "description", None),
                "created_at": ds.created_at.isoformat() if ds.created_at else None,
            })

        # 导入结果体检（2026-10-15）：文件型源"到底有没有丢行/缺中文名/缺身份"，
        # 以前要 AI 自己拼多条查询还可能被平台自述误导。默认附带（3 条聚合查询，
        # 与数据源数量无关）；传 `datasource_ids` 只看指定源，传
        # `include_import_health=false` 可关掉。
        include_health = payload.get("include_import_health")
        if include_health is None:
            include_health = True
        if include_health:
            # 体检是**辅助信号**：任何异常只记日志，绝不影响数据源清单本身
            # （与读侧其它信号同约定）。
            try:
                from services.file_import_health import build_project_import_health

                requested_ids = [
                    int(item)
                    for item in (payload.get("datasource_ids") or [])
                    if item is not None
                ]
                health_map = await build_project_import_health(
                    db,
                    project_id=int(project_id),
                    datasource_ids=requested_ids or None,
                )
                for item in items:
                    health = health_map.get(int(item["id"]))
                    if health:
                        item["import_health"] = health
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "import health signals unavailable project=%s: %s",
                    project_id,
                    str(exc)[:200],
                )

        return {
            "datasources": items,
            "total": len(items),
            "project_id": project_id,
            "import_health_included": bool(include_health),
        }, "completed", True
    except Exception as exc:
        logger.exception(f"fetch_datasources failed for project {project_id}: {exc}")
        return {"datasources": [], "error": str(exc)}, "error", False


async def adapter_list_schema_changes(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """读取项目内数据源结构变更，供 Harness Agent 做增量建模依据。"""
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    if not project_id:
        return {"changes": [], "error": "缺少 project_id，无法读取数据源结构变更。"}, "missing_params", False

    status = str(payload.get("status") or "detected").strip()
    change_ids = payload.get("change_ids") or payload.get("ids") or []
    datasource_ids = payload.get("datasource_ids") or []
    datasource_id = payload.get("datasource_id") or payload.get("data_source_id")
    if datasource_id is not None and datasource_id not in datasource_ids:
        datasource_ids = [*datasource_ids, datasource_id]
    table_names = payload.get("table_names") or []
    limit = max(1, min(int(payload.get("limit") or 100), 300))

    try:
        query = select(SchemaChange).where(SchemaChange.project_id == int(project_id))
        if change_ids:
            query = query.where(SchemaChange.id.in_([int(item) for item in change_ids if item is not None]))
        elif status and status != "all":
            query = query.where(SchemaChange.status == status)
        if datasource_ids:
            query = query.where(SchemaChange.data_source_id.in_([int(item) for item in datasource_ids if item is not None]))
        if table_names:
            normalized_tables = [str(item).strip() for item in table_names if str(item or "").strip()]
            if normalized_tables:
                query = query.where(SchemaChange.table_name.in_(normalized_tables))
        query = query.order_by(SchemaChange.detected_at.desc(), SchemaChange.id.desc()).limit(limit)
        result = await db.execute(query)
        changes = result.scalars().all()

        ds_ids = sorted({int(change.data_source_id) for change in changes if change.data_source_id})
        datasource_map: Dict[int, DataSource] = {}
        if ds_ids:
            ds_result = await db.execute(
                select(DataSource).where(
                    DataSource.project_id == int(project_id),
                    DataSource.id.in_(ds_ids),
                )
            )
            datasource_map = {int(ds.id): ds for ds in ds_result.scalars().all()}

        items = []
        for change in changes:
            datasource = datasource_map.get(int(change.data_source_id or 0))
            items.append({
                "id": change.id,
                "project_id": change.project_id,
                "datasource_id": change.data_source_id,
                "source_name": change.source_name or (datasource.name if datasource else None),
                "datasource_type": datasource.type if datasource else None,
                "change_type": change.change_type,
                "table_name": change.table_name,
                "column_name": change.column_name,
                "description": change.description,
                "risk_level": change.risk_level,
                "status": change.status,
                "ai_suggestion": change.ai_suggestion,
                "detected_at": change.detected_at.isoformat() if change.detected_at else None,
                "resolved_at": change.resolved_at.isoformat() if change.resolved_at else None,
            })

        return {
            "project_id": int(project_id),
            "changes": items,
            "total": len(items),
            "status_filter": status,
            "change_ids": [item.get("id") for item in items],
        }, "completed", True
    except Exception as exc:
        logger.exception("list_schema_changes failed for project %s: %s", project_id, exc)
        return {"changes": [], "error": str(exc)}, "error", False


async def adapter_read_source_change_proposal(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    project_id = int(payload.get("project_id") or getattr(conversation, "project_id", 0) or 0)
    change_id = int(payload.get("change_id") or 0)
    if project_id <= 0 or change_id <= 0:
        return {"error": "project_id 和 change_id 必须是正整数"}, "missing_params", False
    result = await db.execute(select(SchemaChange).where(
        SchemaChange.project_id == project_id,
        SchemaChange.id == change_id,
    ))
    change = result.scalar_one_or_none()
    if change is None:
        return {"error": "变更提案不存在", "change_id": change_id}, "not_found", False
    return {
        "project_id": project_id,
        "change": {
            "id": change.id,
            "datasource_id": change.data_source_id,
            "change_type": change.change_type,
            "table_name": change.table_name,
            "column_name": change.column_name,
            "status": change.status,
            "risk_level": change.risk_level,
            "compatibility_class": change.compatibility_class,
            "snapshot_before_id": change.snapshot_before_id,
            "snapshot_after_id": change.snapshot_after_id,
            "fingerprint_before": change.fingerprint_before,
            "fingerprint_after": change.fingerprint_after,
            "old_value": change.old_value,
            "new_value": change.new_value,
            "impact_status": change.impact_status,
            "impact_payload": change.impact_payload or {},
            "policy_revision": change.policy_revision,
            "policy_decision": change.policy_decision,
            "approval_payload": change.approval_payload or {},
            "detected_at": change.detected_at.isoformat() if change.detected_at else None,
        },
    }, "completed", True


async def adapter_preview_source_change_impact(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    from services.source_change_proposal_service import ProposalStateError, SourceChangeProposalService

    project_id = int(payload.get("project_id") or getattr(conversation, "project_id", 0) or 0)
    change_ids = [int(value) for value in payload.get("change_ids") or [] if int(value or 0) > 0]
    if project_id <= 0 or not change_ids:
        return {"error": "project_id 和非空 change_ids 是必需参数"}, "missing_params", False
    results = []
    for change_id in change_ids[:100]:
        try:
            item = await SourceChangeProposalService(db).preview_impact(project_id=project_id, change_id=change_id, policy=payload.get("policy"))
        except ProposalStateError as exc:
            return {"error": str(exc), "change_id": change_id}, "conflict", False
        decision = item["decision"]
        results.append({
            "change_id": change_id,
            "impact": item["impact"],
            "decision": {
                "action": decision.action,
                "reason_code": decision.reason_code,
                "policy_revision": decision.policy_revision,
            },
        })
    return {"project_id": project_id, "items": results, "count": len(results)}, "completed", True


async def adapter_approve_source_change_proposal(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    from services.source_change_proposal_service import ProposalStateError, SourceChangeProposalService

    project_id = int(payload.get("project_id") or getattr(conversation, "project_id", 0) or 0)
    change_id = int(payload.get("change_id") or 0)
    expected_snapshot_id = int(payload.get("expected_snapshot_id") or 0)
    reason = str(payload.get("confirmation_reason") or "").strip()
    actor_id = int(payload.get("user_id") or getattr(conversation, "user_id", 0) or 0)
    if project_id <= 0 or change_id <= 0 or expected_snapshot_id <= 0 or not reason:
        return {"error": "project_id/change_id/expected_snapshot_id/confirmation_reason 均为必需"}, "missing_params", False
    try:
        change = await SourceChangeProposalService(db).approve(
            project_id=project_id,
            change_id=change_id,
            actor_id=actor_id,
            expected_snapshot_id=expected_snapshot_id,
        )
    except ProposalStateError as exc:
        return {"error": str(exc), "change_id": change_id}, "conflict", False
    change.approval_payload = {
        **dict(change.approval_payload or {}),
        "confirmation_reason": reason,
    }
    await db.commit()
    return {"project_id": project_id, "change_id": change.id, "status": change.status, "approval_payload": change.approval_payload}, "completed", True



def _build_schema_pagination(payload: Dict[str, Any]) -> Dict[str, Any]:
    """统一分页契约：让 AI 不用从长说明里推断下一步怎么读。"""
    if not isinstance(payload, dict):
        return {"unit": "none", "complete": True}
    schemas = [item for item in (payload.get("schemas") or []) if isinstance(item, dict)]
    schema_detail = str(payload.get("schema_detail") or "summary")
    next_detail = "full" if schema_detail == "full" else "fields"
    datasource_id = payload.get("datasource_id")
    field_pages = [
        item for item in schemas
        if item.get("columns_truncated") and item.get("next_field_offset") is not None
    ]
    if field_pages:
        page = field_pages[0]
        table_name = str(page.get("table_name") or "").strip()
        return {
            "unit": "field",
            "complete": False,
            "table_name": table_name,
            "returned_columns": len(page.get("columns") or []),
            "total_columns": page.get("column_count") or len(page.get("columns") or []),
            "next_field_offset": page.get("next_field_offset"),
            "next_call": {
                "tool": "fetch_schemas",
                "arguments": {
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                    "detail": next_detail,
                    "field_offset": page.get("next_field_offset"),
                    "scope_filter": "included",
                },
            },
        }
    remaining = [
        str(name).strip()
        for name in (
            payload.get("remaining_requested_table_names")
            or payload.get("remaining_table_names")
            or []
        )
        if str(name).strip()
    ]
    if remaining:
        return {
            "unit": "table",
            "complete": False,
            "remaining_tables": remaining,
            "remaining_count": len(remaining),
            "next_call": {
                "tool": "fetch_schemas",
                "arguments": {
                    "datasource_id": datasource_id,
                    "table_names": remaining[:8],
                    "detail": next_detail,
                    "scope_filter": "included",
                },
            },
        }
    return {
        "unit": "table",
        "complete": True,
        "returned_tables": [str(item.get("table_name") or "") for item in schemas],
        "returned_field_count": payload.get("returned_field_count"),
    }


def _trim_fetch_schema_attachments(
    payload: Dict[str, Any],
    *,
    budget: Optional[int] = None,
) -> Dict[str, Any]:
    """把 `_attach_modeling_read_signals` 追加的画像/样本压回响应预算内。

    `_fit_schema_response_to_budget` 只按 schemas 计算；之后附加的
    `field_value_profiles`（项目 598 实测 14.9KB）会把单个 full 结果重新顶到
    33KB 并被 offload。这里按真实 payload 再裁一次，优先删低价值附加项，
    不破坏 schemas 的字段/分页契约。
    """
    if not isinstance(payload, dict):
        return payload
    effective_budget = int(budget) if budget else _fetch_schemas_model_result_budget()
    if len(json.dumps(payload, ensure_ascii=False)) <= effective_budget:
        return payload
    omitted: Dict[str, int] = {}
    for key in (
        "field_value_profiles",
        "samples",
        "text_structuring_candidates",
        "type_decisions_pending_ai",
        "type_reviews_pending_user",
    ):
        value = payload.get(key)
        if not isinstance(value, list):
            continue
        while value and len(json.dumps(payload, ensure_ascii=False)) > effective_budget:
            value.pop()
            omitted[key] = omitted.get(key, 0) + 1
        if not value:
            payload.pop(key, None)
    if omitted:
        payload["attachment_details_omitted"] = omitted
        payload["attachment_budget_hint"] = (
            "值域画像/样本/类型待办被响应预算裁剪；需要这些细节时按 table_name + "
            "field_offset 继续读，或单独读对应表。"
        )
    return payload


async def adapter_fetch_schemas(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Fetch table schemas from a governed datasource.

    payload expectations:
        datasource_id (int)
        table_name    (str, optional — fetch single table schema if set
        table_names   (list[str], optional — fetch the listed tables)
        max_tables    (int, optional explicit cap; columns 模式生效)
        mode          ("columns" 默认｜"index" 全库紧凑结构索引)

    `mode` 是两个**互不替代**的读法（2026-11-02 真机钉住，见 `_build_schema_index` 注释）：
    - `columns`（默认）：逐字段明细，行为与加 mode 之前完全一致；
    - `index`：一次拿全库紧凑索引（表名/中文名/列数/主键/外键计数与目标），**不含列明细**。
      大库先 index 看全貌，再对要写属性的表用 columns 读明细。

    Returns:
        (result_payload, status_text, success_bool)
    """
    datasource_id = payload.get("datasource_id")
    if not datasource_id:
        return {"schemas": [], "error": "缺少数据源 ID，无法读取表结构。"}, "missing_params", False

    raw_mode = str(payload.get("mode") or "").strip().lower()
    mode = raw_mode or "columns"
    if mode not in {"columns", "index", "extraction_dependencies"}:
        # 不做静默兜底：写错的 mode 若被当成 columns，模型会拿回逐表明细、还以为读了全库——
        # 正是真机误判"没有外键"的那类后果。直接回可执行的合法值。
        return {
            "mode": raw_mode,
            "error": (
                'mode 只支持 "columns"（字段明细）、"index"（结构索引）或 '
                '"extraction_dependencies"（联合抽取版本与上游依赖）；'
                f"收到 {raw_mode!r}。"
            ),
        }, "invalid_params", False
    index_mode = mode == "index"

    table_name = payload.get("table_name")
    requested_table_names = _normalize_requested_table_names(payload)
    # index 模式的范围口径：只认模型**显式**传的表名（页面上下文注入的选中表不收缩全库概览，
    # 否则一次 overview 会被静默缩成几张表——与真机"以为读了全库、其实只覆盖 66 张"同类）。
    index_table_names: List[str] = []
    explicit_max_tables = None
    # 宽表按列分批：field_offset 从 0 开始，field_limit 为空表示读到表尾。
    # 主要用于单表字段过多、整表超过模型响应预算时按列翻页。
    field_offset = 0
    field_limit: Optional[int] = None
    explicit_field_page = False
    if index_mode:
        index_table_names = _explicit_requested_table_names(payload)
        # 分支里不再按表收缩/报 selected_tables_missing：index 的收窄统一在
        # `_build_schema_index` 里做（未匹配表名进 notes，不吞错）。
        requested_table_names = []
    else:
        if payload.get("max_tables") not in (None, ""):
            explicit_max_tables = max(1, min(int(payload.get("max_tables")), 500))
        if payload.get("field_offset") not in (None, ""):
            field_offset = max(0, int(payload.get("field_offset")))
        if payload.get("field_limit") not in (None, ""):
            field_limit = max(1, min(int(payload.get("field_limit")), 800))
        explicit_field_page = field_offset > 0 or field_limit is not None

    try:
        context_project_id = getattr(conversation, "project_id", None) if conversation else None
        requested_project_id = payload.get("project_id")
        if context_project_id not in (None, "") and requested_project_id not in (None, ""):
            if int(context_project_id) != int(requested_project_id):
                return {
                    "schemas": [],
                    "error": (
                        f"项目上下文不一致: query.project_id={requested_project_id}, "
                        f"conversation.project_id={context_project_id}"
                    ),
                    "code": "project_context_mismatch",
                }, "project_context_mismatch", False

        from services.connector_manager import connector_manager
        from services.connectors.base import (
            normalize_table_schema,
            normalize_table_schemas,
        )

        effective_project_id = requested_project_id or context_project_id
        if mode == "extraction_dependencies":
            from services.joint_version_status import inspect_extraction_dependencies

            if not effective_project_id:
                return {"error": "查看抽取依赖需要项目上下文"}, "project_context_missing", False
            try:
                evidence = await inspect_extraction_dependencies(
                    db, project_id=int(effective_project_id), datasource_id=int(datasource_id), table_name=table_name,
                    verify_inputs=payload.get("verify_inputs") is True,
                    offset=int(payload.get("dependency_offset", 0)), limit=int(payload.get("dependency_limit", 25)),
                )
            except ValueError as exc:
                return {"error": str(exc)}, "invalid_params", False
            return evidence, "ok", True
        source_query = select(DataSource).where(DataSource.id == int(datasource_id))
        if effective_project_id not in (None, ""):
            source_query = source_query.where(DataSource.project_id == int(effective_project_id))
        result = await db.execute(source_query)
        ds = result.scalar_one_or_none()
        if ds is None:
            return {"schemas": [], "error": f"未找到数据源：{datasource_id}"}, "datasource_not_found", False
        table_alias_index = await _build_table_alias_index(db, int(datasource_id)) if requested_table_names else {}
        project_id = effective_project_id or getattr(ds, "project_id", None)
        from services.source_relationship_facts import list_project_source_relationship_facts

        project_relationship_facts = (
            await list_project_source_relationship_facts(
                db,
                project_id=int(project_id),
            )
            if project_id
            else []
        )

        from services.document_source_evidence import build_document_evidence_from_datasource_with_chunks, is_document_source

        if is_document_source(ds):
            if index_mode:
                # 文档源没有表结构：index 模式如实回 0 张表，不要把文档证据塞进索引契约
                # （两种 mode 的返回形状必须各自稳定，模型才不会把 document_evidence 当索引读）。
                return {
                    "mode": "index",
                    "datasource_id": int(datasource_id),
                    "summary": {
                        "table_count": 0,
                        "column_count": 0,
                        "tables_with_foreign_keys": 0,
                        "foreign_key_count": 0,
                    },
                    "tables": [],
                    "notes": ["该数据源是文档源，没有表结构；读文档证据请用默认 mode=columns。"],
                }, "completed", True
            evidence = await build_document_evidence_from_datasource_with_chunks(
                db,
                ds,
                project_id=getattr(ds, "project_id", None),
            )
            document_payload = {
                "schemas": [],
                "total_tables": 0,
                "schema_scope": "document_evidence",
                "is_complete": True,
                "datasource_evidence_kind": "document",
                "available_table_count": 0,
                "fetched_table_count": 0,
                "requested_table_count": len(requested_table_names),
                "request_complete": True,
                "datasource_id": datasource_id,
                "datasource_name": ds.name,
                "datasource_type": ds.type,
                "document_evidence": evidence,
                "source_relationship_facts": project_relationship_facts,
                "fetched_at": datetime.now().isoformat(),
            }
            from services.ontology_modeling_source_evidence import (
                apply_modeling_scope_projection_if_needed,
            )
            return await apply_modeling_scope_projection_if_needed(
                db,
                payload=payload,
                result=document_payload,
                datasource_id=int(datasource_id),
            ), "document_evidence", True

        from services.datasource_catalog import catalog_table_filter
        query = select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
        if not (index_table_names if index_mode else requested_table_names):
            query = query.where(catalog_table_filter())
        cached_result = await db.execute(query.order_by(TableSchema.id.asc()))
        schema_rows = cached_result.scalars().all()
        semantics_complete = _schema_field_semantics_are_complete(schema_rows)
        governed_schema_rows = schema_rows if semantics_complete else []
        # 兜底（2026-10-15 真机）：**语义不全 ≠ 表不存在**。托管 CSV/工作簿导入只写
        # `display_name`、不写 `semantic_description`，旧判据会把整份已落库 Schema 丢掉，
        # 于是 `fetch_schemas` 报 `selected_tables_missing / available_table_count=0`，
        # AI 读不到字段级结构只能绕路（并且会以为"结构读取有延迟"）。
        # 已落库的 TableSchema 仍是布局事实源：语义不全只降级"丰富度"，不影响"能不能读"。
        persisted_schema_rows = list(schema_rows)

        source_evidence_kind: Optional[str] = None
        source_samples: list[dict[str, Any]] = []
        if str(ds.type or "").lower() in LOCAL_STRUCTURED_SOURCE_TYPES:
            # 正式表目录决定哪些 Sheet 已接入及其行键；业务字段缺少说明仍可读正式布局。
            layout_state = (ds.config or {}).get("schema_recognition_state")
            confirmed_layout = bool(persisted_schema_rows) and (
                ds.accepted_schema_snapshot_id is not None
                or (
                    isinstance(layout_state, Mapping)
                    and str(layout_state.get("layout_status") or "").strip().lower() == "complete"
                )
            )
            if (
                str(ds.type or "").lower() == "excel"
                and not governed_schema_rows
                and not confirmed_layout
            ):
                from services.file_storage import file_storage

                ds_config = dict(ds.config or {})
                configured_path = Path(str(ds_config.get("file_path") or ""))
                source_path = (
                    configured_path
                    if configured_path.is_absolute()
                    else file_storage.base_path / configured_path
                )
                try:
                    source_bundle = await asyncio.wait_for(
                        asyncio.to_thread(
                            build_excel_source_schema_evidence,
                            str(source_path),
                            sample_limit=3,
                        ),
                        timeout=30.0,
                    )
                except Exception as exc:  # noqa: BLE001
                    # 源文件读不到（被删/编码/超时）不能把"表"也弄丢：退回已落库 Schema
                    logger.warning(
                        "excel source evidence unavailable datasource=%s: %s",
                        datasource_id,
                        str(exc)[:200],
                    )
                    source_bundle = {}
                schemas = list(source_bundle.get("schemas") or [])
                source_samples = list(source_bundle.get("source_samples") or [])
                source_evidence_kind = "local_structured_source"
                # 结构识别未完成时，TableSchema 里可能已有物化后的物理表名（table_<hash>）
                # 与展示名（table_ref）。依据层必须把物理名作为 table_name 成对下发，
                # 否则 Agent 拿中文 sheet 名写身份规则，写入层归一化后校验错误回显
                # 物理名而空转（conv_9ccc9630cb4e）。
                physical_alias_map = _physical_table_alias_map(schema_rows)
                schemas = _apply_physical_table_names(schemas, physical_alias_map)
                source_samples = _apply_physical_table_names(source_samples, physical_alias_map)
            else:
                schemas = [
                    {
                        "schema_name": row.schema_name,
                        "table_name": row.table_name,
                        "table_ref": row.table_ref or row.table_name,
                        "comment": row.table_comment,
                        "columns": row.columns or [],
                        "foreign_keys": row.foreign_keys or [],
                        # 表级声明主键（含用户确认的业务键）：fetch_schemas(mode="index")
                        # 的 primary_key 要按同一口径给出，不能只看列级标记。
                        "primary_key": list(getattr(row, "primary_key", None) or []),
                        "semantic_metadata": getattr(row, "semantic_metadata", None) or {},
                        "row_count": row.row_count,
                    }
                    for row in (governed_schema_rows or persisted_schema_rows)
                ]
                # 语义不全但用落库 Schema 兜底：如实标注依据来源，别让 AI 以为"这是完整治理视图"。
                # 注意这里只改 `source_evidence_kind`（会经响应构建器回成 `datasource_evidence_kind`），
                # **不要**去改入参 `payload` —— 那是工具输入，不该被读路径改写。
                if not governed_schema_rows and persisted_schema_rows:
                    source_evidence_kind = "persisted_schema_semantics_incomplete"
            available_schemas = list(schemas)
            schemas, missing_tables = _filter_schemas_by_requested_tables(
                schemas,
                requested_table_names,
                table_alias_index,
            )
            if missing_tables:
                scope_metadata = _build_schema_scope_metadata(
                    datasource_type=ds.type,
                    available_table_names=[_schema_table_name(schema) for schema in available_schemas],
                    returned_table_names=[_schema_table_name(schema) for schema in schemas],
                    requested_table_names=requested_table_names,
                    remaining_table_names=[],
                    missing_table_names=missing_tables,
                    explicit_max_tables=explicit_max_tables,
                )
                return {
                    "schemas": schemas,
                    "error": "部分已选择表未在数据源 Schema 中找到",
                    "missing_tables": missing_tables,
                    **scope_metadata,
                    "datasource_id": datasource_id,
                    "datasource_name": ds.name,
                }, "selected_tables_missing", False
            available_table_names = [_schema_table_name(schema) for schema in available_schemas]
        else:
            if governed_schema_rows or persisted_schema_rows:
                schemas = [
                    {
                        "schema_name": row.schema_name,
                        "table_name": row.table_name,
                        "table_ref": row.table_ref or row.table_name,
                        "comment": row.table_comment,
                        "columns": row.columns or [],
                        "foreign_keys": row.foreign_keys or [],
                        # 表级声明主键（含用户确认的业务键）：fetch_schemas(mode="index")
                        # 的 primary_key 要按同一口径给出，不能只看列级标记。
                        "primary_key": list(getattr(row, "primary_key", None) or []),
                        "semantic_metadata": getattr(row, "semantic_metadata", None) or {},
                        "row_count": row.row_count,
                    }
                    for row in (governed_schema_rows or persisted_schema_rows)
                ]
                available_schemas = list(schemas)
                schemas, missing_tables = _filter_schemas_by_requested_tables(
                    schemas,
                    requested_table_names,
                    table_alias_index,
                )
                if missing_tables:
                    scope_metadata = _build_schema_scope_metadata(
                        datasource_type=ds.type,
                        available_table_names=[
                            _schema_table_name(schema) for schema in available_schemas
                        ],
                        returned_table_names=[
                            _schema_table_name(schema) for schema in schemas
                        ],
                        requested_table_names=requested_table_names,
                        remaining_table_names=[],
                        missing_table_names=missing_tables,
                        explicit_max_tables=explicit_max_tables,
                    )
                    return {
                        "schemas": schemas,
                        "error": "部分已选择表未在数据源 Schema 中找到",
                        "missing_tables": missing_tables,
                        **scope_metadata,
                        "datasource_id": datasource_id,
                        "datasource_name": ds.name,
                    }, "selected_tables_missing", False
                available_table_names = [
                    _schema_table_name(schema) for schema in available_schemas
                ]
            else:
                ds_config = ds.config if isinstance(ds.config, dict) else {}
                connector_config = await datasource_secret_service.hydrate_datasource_config(
                    db,
                    project_id=int(ds.project_id),
                    connector_key=str(ds.type or "").lower(),
                    config=ds_config,
                    datasource_id=int(ds.id),
                )
                runtime_config = _connector_runtime_config(connector_config)
                if str(ds.type or "").lower() in DATABASE_SOURCE_TYPES:
                    connector_config["host"] = runtime_config.get("runtime_host") or connector_config.get("host")
                connector = connector_manager.get_connector(ds.type, connector_config)
                source_evidence_kind = (
                    "api_source"
                    if str(ds.type or "").lower() in API_SOURCE_TYPES
                    else "relational_source"
                )

                import asyncio as _asyncio

                try:
                    await _asyncio.wait_for(connector.connect(), timeout=15.0)
                    if table_name:
                        raw = await _asyncio.wait_for(
                            connector.fetch_schema(table_name), timeout=30.0
                        )
                        schema = normalize_table_schema(raw)
                        schemas = [schema.to_record()] if schema else []
                        available_table_names = [
                            _schema_table_name(schema) for schema in schemas
                        ]
                    else:
                        raw_list = await _asyncio.wait_for(
                            connector.fetch_schemas(), timeout=30.0
                        )
                        schemas_list = normalize_table_schemas(raw_list)
                        schemas = [schema.to_record() for schema in schemas_list]
                        # 用物化 TableSchema 的物理表名统一 table_name：connector 实时返回
                        # sheet 名（中文），物化表才是权威物理名；sheet 名降级为 table_ref。
                        physical_by_sheet = {
                            str(row.table_ref or "").strip().casefold(): str(row.table_name or "").strip()
                            for row in schema_rows
                            if str(row.table_ref or "").strip() and str(row.table_name or "").strip()
                        }
                        for _schema in schemas:
                            _current = str(_schema.get("table_name") or "").strip()
                            _physical = physical_by_sheet.get(_current.casefold())
                            if _physical and _physical != _current:
                                _schema["table_ref"] = _current
                                _schema["table_name"] = _physical
                            _schema.setdefault("datasource_id", int(datasource_id))
                        available_schemas = list(schemas)
                        schemas, missing_tables = _filter_schemas_by_requested_tables(
                            schemas,
                            requested_table_names,
                            table_alias_index,
                        )
                        if missing_tables:
                            scope_metadata = _build_schema_scope_metadata(
                                datasource_type=ds.type,
                                available_table_names=[
                                    _schema_table_name(schema)
                                    for schema in available_schemas
                                ],
                                returned_table_names=[
                                    _schema_table_name(schema) for schema in schemas
                                ],
                                requested_table_names=requested_table_names,
                                remaining_table_names=[],
                                missing_table_names=missing_tables,
                                explicit_max_tables=explicit_max_tables,
                            )
                            return {
                                "schemas": schemas,
                                "error": "部分已选择表未在数据源 Schema 中找到",
                                "missing_tables": missing_tables,
                                **scope_metadata,
                                "datasource_id": datasource_id,
                                "datasource_name": ds.name,
                            }, "selected_tables_missing", False
                        available_table_names = [
                            _schema_table_name(schema) for schema in available_schemas
                        ]
                except _asyncio.TimeoutError:
                    return {
                        "schemas": [],
                        "error": "数据源连接/读取超时（45s），请检查数据源连通性",
                        "datasource_id": datasource_id,
                        "datasource_name": ds.name,
                        "timeout": True,
                    }, "timeout", False
                finally:
                    try:
                        await connector.close()
                    except Exception:
                        pass

        if index_mode:
            # index 是**另一种读法**，不是 columns 的裁剪：它按数据源全量结构出全库索引，
            # 不参与 max_tables/字段分页/逐表切批（这些分页信号只服务 columns 的预算切批）。
            # 范围投影保持与 columns 一致（scope_filter=included / 建模模块上下文），
            # 避免两种 mode 对"哪些表在建模范围内"给出互相矛盾的答案。
            from services.ontology_modeling_source_evidence import (
                apply_modeling_scope_projection_if_needed,
            )

            scoped_index_result = await apply_modeling_scope_projection_if_needed(
                db,
                payload=payload,
                result={"schemas": list(schemas)},
                datasource_id=int(datasource_id),
            )
            index_schemas = [
                item
                for item in (scoped_index_result.get("schemas") or [])
                if isinstance(item, dict)
            ]
            index_result = _build_schema_index(
                index_schemas,
                int(datasource_id),
                index_table_names,
            )
            index_result["schemas_persisted"] = bool(schema_rows)
            if source_evidence_kind == "api_source" and not schema_rows:
                index_result["catalog_status"] = "not_registered"
                index_result.setdefault("notes", []).append(
                    "本结果是远端实时发现，不是平台已登记表目录；连接成功或读取结构成功不表示页面已有表。"
                )
            return index_result, "completed", True

        all_scoped_schemas = list(schemas)
        # 按调用方 table_names 的顺序切批：否则数据库默认顺序会把超大表排到第一批，
        # 单批只能返回 1 张，模型既看不出「本批读的是哪一簇」，也浪费往返。
        if requested_table_names:
            requested_order = {
                str(name or "").strip().lower(): index
                for index, name in enumerate(requested_table_names)
                if str(name or "").strip()
            }
            all_scoped_schemas.sort(
                key=lambda schema: requested_order.get(
                    _schema_table_name(schema).strip().lower(), 10_000
                )
            )
        full_schemas = (
            all_scoped_schemas[:explicit_max_tables]
            if explicit_max_tables is not None
            else all_scoped_schemas
        )
        fallback_full_schemas = list(full_schemas)
        relationship_scope_schemas = list(full_schemas)
        model_max_input_tokens = await _resolve_configured_model_max_input_tokens(
            db, conversation
        )
        schema_budget = _fetch_schemas_model_result_budget(
            model_max_input_tokens=model_max_input_tokens,
        )
        schema_detail = _resolve_schema_detail(
            payload,
            schemas=full_schemas,
            source_samples=source_samples,
            budget=schema_budget,
        )
        if explicit_field_page and schema_detail == "summary":
            # 调用方明确要按列精读时不再退化为表级目录
            schema_detail = "full"
        if schema_detail != "summary" and explicit_field_page:
            # 调用方明确按列分批：full_schemas 切成字段页供响应计数与提示使用；
            # fallback_full_schemas 保留未分页原始结构，供预算适配按原始列切片，
            # 避免“先分页再分页”的双重偏移。
            full_schemas = [
                _apply_field_page_to_schema(
                    schema,
                    field_offset=field_offset,
                    field_limit=field_limit,
                )
                for schema in full_schemas
            ]
        compact_schemas = (
            [_compact_schema_record(schema) for schema in full_schemas]
            if schema_detail == "summary"
            else (
                [_compact_fields_schema_record(schema) for schema in full_schemas]
                if schema_detail == "fields"
                else [
                    _compact_full_schema_record(
                        schema,
                        field_offset=field_offset,
                        field_limit=field_limit,
                        # 建模来源依据（source_evidence）只给业务语义，去掉
                        # source_ref/type_evidence 等结构治理追溯元数据，避免
                        # detail=full 膨胀成几万 token 被反复 offload。
                        include_traceability=not bool(source_evidence_kind),
                        # 默认精简：只下发能支撑判断的类型依据（完整治理元数据用
                        # payload 的 include_governance_evidence=true 显式取）。
                        lean_evidence=_lean_evidence_requested(payload),
                    )
                    for schema in fallback_full_schemas
                ]
            )
        )
        compact_source_samples = (
            _compact_source_samples(source_samples)
            if source_evidence_kind and schema_detail == "summary"
            else source_samples
        )
        fetched_at = datetime.now().isoformat()

        def build_response(**kwargs: Any) -> Dict[str, Any]:
            return _schema_response_payload(
                **kwargs,
                all_scoped_schemas=all_scoped_schemas,
                relationship_scope_schemas=relationship_scope_schemas,
                available_table_names=available_table_names,
                requested_table_names=requested_table_names,
                explicit_max_tables=explicit_max_tables,
                datasource_id=datasource_id,
                datasource_name=ds.name,
                datasource_type=ds.type,
                schema_detail=schema_detail,
                source_evidence_kind=source_evidence_kind,
                fetched_at=fetched_at,
                schemas_persisted=bool(schema_rows),
                requires_structure_plan=(
                    str(ds.type or "").lower() in LOCAL_STRUCTURED_SOURCE_TYPES
                    and not schema_rows
                ),
                relationship_evidence=(
                    _compact_relationship_evidence(
                        dict(
                            (ds.config or {}).get("source_relationship_evidence")
                            or {}
                        )
                    )
                    if isinstance(
                        (ds.config or {}).get("source_relationship_evidence"),
                        dict,
                    )
                    else None
                ),
                source_relationship_facts=project_relationship_facts,
            )

        response_payload = _fit_schema_response_to_budget(
            compact_schemas=compact_schemas,
            full_schemas=full_schemas,
            fallback_schemas=fallback_full_schemas,
            source_samples=compact_source_samples,
            payload_builder=build_response,
            field_offset=field_offset,
            field_limit=field_limit,
            budget=schema_budget,
            table_batch_limit=(
                _fetch_schemas_full_table_batch_limit(model_max_input_tokens)
                if schema_detail == "full"
                else 8 if schema_detail == "fields"
                else None
            ),
            lean_evidence=_lean_evidence_requested(payload),
        )
        from services.ontology_modeling_source_evidence import (
            apply_modeling_scope_projection_if_needed,
        )
        response_payload = await apply_modeling_scope_projection_if_needed(
            db,
            payload=payload,
            result=response_payload,
            datasource_id=int(datasource_id),
        )
        response_payload["context_window_tokens"] = (
            int(model_max_input_tokens) if model_max_input_tokens else None
        )
        response_payload["table_batch_limit"] = (
            _fetch_schemas_full_table_batch_limit(model_max_input_tokens)
            if schema_detail == "full"
            else 8 if schema_detail == "fields"
            else None
        )
        # 让每个 schema 自带 datasource_id：Agent 写 identity_rule 时能直接带上，
        # 避免 scope 写入门禁因「缺少 datasource_id」而无法定位来源（中文 sheet 名
        # 需要 datasource_id 才能唯一定位到物化的物理表名 table_<hash>）。
        for _schema in response_payload.get("schemas") or []:
            if isinstance(_schema, dict):
                _schema.setdefault("datasource_id", int(datasource_id))
        response_payload = await _attach_modeling_read_signals(
            db,
            payload=payload,
            result=response_payload,
            datasource=ds,
            datasource_id=int(datasource_id),
            schema_rows=list(schema_rows or []),
            schema_detail=schema_detail,
        )
        response_payload = _trim_fetch_schema_attachments(
            response_payload, budget=schema_budget
        )
        response_payload["pagination"] = _build_schema_pagination(response_payload)
        return (
            response_payload,
            "source_evidence" if source_evidence_kind else "completed",
            True,
        )

    except Exception as exc:
        logger.exception(f"fetch_schemas failed for datasource {datasource_id}: {exc}")
        return {"schemas": [], "error": str(exc), "datasource_id": datasource_id}, "error", False


# 单次读表结构最多内联的样本行/表数：读结构是模型热路径，样本只是「让模型看到真实值」
# 的最小抓手，真正的按字段深挖仍走 preview_data。
INLINE_SAMPLE_TABLES = 3
INLINE_SAMPLE_ROWS_PER_TABLE = 3
INLINE_SAMPLE_FIELDS_PER_ROW = 8
INLINE_SAMPLE_VALUE_CHARS = 120


async def _attach_modeling_read_signals(
    db,
    *,
    payload: Dict[str, Any],
    result: Dict[str, Any],
    datasource: Any,
    datasource_id: int,
    schema_rows: list[Any],
    schema_detail: str,
) -> Dict[str, Any]:
    """给读表结构结果补上「平台确定性信号」，让模型不必靠猜。

    2026-09-12 把旧的建模依据读工具合并进 fetch_schemas 时只搬了范围过滤，把这三样
    留在了无人调用的旧适配器上（成了死代码），导致：长文本列不再有确定性候选清单、
    模型看不到真实样本值、也没有「下一步读什么」的提示 —— 建模会话因此只能凭
    「类型=text」这条弱信号判断，长文本结构化基本靠运气。

    性能约定（读结构是热路径，本函数不许拖慢它）：
    - explore_hint / 长文本候选都只用**已经读进内存**的 Schema 行，零额外查询；
    - 内联样本只对文件型源（本地库有物化行，单次 limit 查询）、只在单表精读
      （detail=full）时取，最多 3 张表 × 3 行 × 8 字段；在线关系型/API 源不做，
      避免把远端采样挂到读结构上（模型需要时显式调 preview_data）；
    - 任何异常都只记日志，绝不影响结构读取本身。
    """
    if not isinstance(result, dict):
        return result
    try:
        from services.field_modeling_advice import (
            long_text_candidates_from_schema_rows,
        )
        from services.ontology_modeling_source_evidence import build_explore_hint
    except Exception as exc:  # noqa: BLE001
        logger.warning("modeling read signals unavailable: %s", str(exc)[:200])
        return result

    enriched: Dict[str, Any] = {}
    hint = build_explore_hint(result, detail=schema_detail, datasource_id=datasource_id)
    if hint:
        # 前置：超大结果被 offload/截断时，这条提示必须还在（同 scope_hash 的原因）
        enriched["explore_hint"] = hint
    enriched.update(result)

    candidates = long_text_candidates_from_schema_rows(schema_rows)
    if candidates:
        enriched["text_structuring_candidates"] = candidates

    # **类型/身份就绪信号**（2026-10-11）：把"哪一列需要 AI 补判类型""哪张表没有稳定身份"
    # 直接交给模型 —— 否则模型的写工具（`apply_datasource_operations` 的 correct_field_type /
    # set_primary_key）无从知道该动谁。默认在**非 summary 粒度**时附带（summary 是轻量目录，
    # 不拖慢它）；只回传待办项（有界 50 条），不回传全量列。
    readiness_wanted = payload.get("include_readiness")
    if readiness_wanted is None:
        readiness_wanted = schema_detail != "summary"
    if readiness_wanted:
        try:
            from services.source_type_adjudication import build_type_readiness

            readiness = await build_type_readiness(
                db,
                project_id=int(getattr(datasource, "project_id", 0) or 0),
                datasource_id=int(datasource_id),
            )
            pending_ai = list(readiness.get("pending_ai") or [])
            pending_review = list(readiness.get("pending_review") or [])
            if pending_ai:
                enriched["type_decisions_pending_ai"] = pending_ai[:50]
            if pending_review:
                enriched["type_reviews_pending_user"] = pending_review[:50]
            enriched["type_readiness_summary"] = readiness.get("summary") or {}
        except Exception as exc:  # noqa: BLE001 —— 读信号失败不影响结构读取
            logger.warning("type readiness signals unavailable: %s", str(exc)[:200])
        try:
            from services.source_identity_readiness import build_identity_readiness

            identity = await build_identity_readiness(
                db,
                project_id=int(getattr(datasource, "project_id", 0) or 0),
                datasource_id=int(datasource_id),
                scan=bool(payload.get("scan_identity")) if payload.get("scan_identity") is not None else False,
            )
            tables = [
                item
                for item in (identity.get("tables") or [])
                if item.get("conclusion") in ("candidate_single", "candidate_composite", "no_stable_identity")
            ]
            if tables:
                enriched["identity_readiness"] = {
                    "summary": identity.get("summary") or {},
                    "tables": tables[:50],
                }
        except Exception as exc:  # noqa: BLE001
            logger.warning("identity readiness signals unavailable: %s", str(exc)[:200])

    # 值域画像信号（零额外查询、只读内存里的 Schema 行）：**只在 detail=full 时附带**。
    # 2026-10-11 的初衷是"精读表结构时把它交给模型"；`detail=fields` 是显式的轻量字段名目录
    # （无语义注释），2026-10-15 实测它被挂上画像后 10 表涨到 51.8 KB —— 与"轻量"自相矛盾，
    # 而且模型此时并不在做属性判断。字段名目录就只回字段名。
    if schema_detail == "full":
        # **值域画像信号**（2026-10-11）：把"疑似枚举值域 / 空率 / 去重率 / 取值范围"交给模型。
        # 建模挑属性、问数语义定口径、质量规则设阈值都要这些事实；此前它们只存在于列里
        # （`columns[].value_profile` 采样画像 / `type_evidence.value_tags` 全量标签），模型看不到，
        # 只能靠样本值猜。零额外查询（只读已进内存的 Schema 行），有界 200 列。
        try:
            from services.source_type_adjudication import compact_value_profile

            # 扁平值域画像的**两条收缩口径**（2026-10-15 真机量化：单表 detail=full 53.4 KB 里
            # field_value_profiles 独占 30 KB，纯重复把结果顶到 offload）：
            # ① **范围**：只给本次响应覆盖的表——单表请求曾把全数据源 10 张表的画像都带上（22 KB），
            #    而模型根本看不到那些表（`result` 没有 schemas 键时保持原行为）；
            # ② **去重**：列内已经带 `value_tags` 的字段值域事实已在它身上，不再抄一份。
            response_tables = {
                str(block.get("table_name") or "")
                for block in (result.get("schemas") or [])
                if isinstance(block, Mapping)
            }
            inline_tagged: set[tuple[str, str]] = set()
            for schema_block in (result.get("schemas") or []):
                if not isinstance(schema_block, Mapping):
                    continue
                block_table = str(schema_block.get("table_name") or "")
                for block_column in (schema_block.get("columns") or []):
                    if isinstance(block_column, Mapping) and block_column.get("value_tags"):
                        column_label = str(block_column.get("name") or "")
                        if column_label:
                            inline_tagged.add((block_table, column_label))

            profile_columns: list[Dict[str, Any]] = []
            for schema_row in schema_rows or []:
                # schema_rows 是 ORM 行（TableSchema），不是 dict —— 用 model-safe 取名
                table_name = str(
                    getattr(schema_row, "table_name", "")
                    or getattr(schema_row, "table_ref", "")
                    or ""
                ).strip()
                if response_tables and table_name not in response_tables:
                    continue
                for column in (getattr(schema_row, "columns", None) or []):
                    if not isinstance(column, dict):
                        continue
                    name = str(
                        column.get("name") or column.get("field_name") or column.get("column_name") or ""
                    ).strip()
                    if not name:
                        continue
                    raw_profile = column.get("value_profile")
                    if not isinstance(raw_profile, dict) or not raw_profile:
                        evidence = column.get("type_evidence")
                        raw_profile = evidence.get("value_tags") if isinstance(evidence, dict) else None
                    compact = compact_value_profile(raw_profile)
                    if not compact:
                        continue
                    # 列内已下发同一份值域 → 不重复；其余只补"值得多看一眼"的字段
                    if (table_name, name) in inline_tagged:
                        continue
                    if not _value_profile_is_notable(compact):
                        continue
                    profile_columns.append({"table_name": table_name, "field_name": name, **compact})
                    if len(profile_columns) >= NOTABLE_VALUE_PROFILE_LIMIT:
                        break
                if len(profile_columns) >= NOTABLE_VALUE_PROFILE_LIMIT:
                    break
            if profile_columns:
                enriched["field_value_profiles"] = profile_columns
        except Exception as exc:  # noqa: BLE001
            logger.warning("value profile signals unavailable: %s", str(exc)[:200])

    include_samples = payload.get("include_samples")
    if include_samples is None:
        include_samples = True
    if include_samples and schema_detail == "full":
        samples = await _load_inline_file_samples(
            db,
            datasource=datasource,
            datasource_id=datasource_id,
            result=result,
        )
        if samples:
            enriched["samples"] = samples
    return enriched


async def _load_inline_file_samples(
    db,
    *,
    datasource: Any,
    datasource_id: int,
    result: Dict[str, Any],
) -> list[Dict[str, Any]]:
    """文件型源的少量内联样本（本地物化行，单次 limit 查询；失败返回空）。"""
    if str(getattr(datasource, "type", "") or "").strip().lower() not in LOCAL_STRUCTURED_SOURCE_TYPES:
        return []
    table_names = [
        _schema_table_name(schema)
        for schema in (result.get("schemas") or [])
        if isinstance(schema, dict) and _schema_table_name(schema)
    ][:INLINE_SAMPLE_TABLES]
    if not table_names:
        return []
    samples: list[Dict[str, Any]] = []
    for table_name in table_names:
        try:
            read = await SourceDataReader(db).read_table_sample(
                project_id=int(getattr(datasource, "project_id", 0) or 0),
                datasource_id=int(datasource_id),
                table_name=table_name,
                limit=INLINE_SAMPLE_ROWS_PER_TABLE,
                purpose="modeling_structure_read",
                strategy="spread",
            )
        except Exception as exc:  # noqa: BLE001 - 样本读不到不影响结构读取
            logger.info(
                "inline sample unavailable ds=%s table=%s reason=%s",
                datasource_id,
                table_name,
                str(exc)[:160],
            )
            continue
        rows: list[Dict[str, Any]] = []
        truncated_values = False
        for row in list(getattr(read, "rows", None) or [])[:INLINE_SAMPLE_ROWS_PER_TABLE]:
            if not isinstance(row, dict):
                continue
            trimmed: Dict[str, Any] = {}
            for key, value in list(row.items())[:INLINE_SAMPLE_FIELDS_PER_ROW]:
                if isinstance(value, str) and len(value) > INLINE_SAMPLE_VALUE_CHARS:
                    trimmed[key] = value[:INLINE_SAMPLE_VALUE_CHARS]
                    truncated_values = True
                else:
                    trimmed[key] = value
            rows.append(trimmed)
        if rows:
            # 单元值截断只影响「看真实值长什么样」，不影响结构事实；如实标注避免模型
            # 把截断后的短文本当成完整值（长文本列的原始值可达上千字符）。
            block: Dict[str, Any] = {"table_name": table_name, "rows": rows}
            if truncated_values:
                block["truncated_values"] = True
            samples.append(block)
    return samples


async def adapter_profile_relationship_candidates(
    db,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """确定性表间关系线索扫描适配器。

    只依据受控样本的值重叠与目标唯一性统计生成线索，不使用 LLM，也不按
    ID 后缀、表名或字段名相似度配对；线索仍需 Agent 结合业务语义判断，
    并统一通过 verify_relationship_candidates 核验，本工具不写入任何关系。

    线索池可达数百条（十万级字符）。整池回流会放大后续每一次 LLM 往返的
    prompt，因此这里把线索池落 `relationship_profile_runs`，只回摘要 + 一页
    线索（默认 Top-20）；需要更多时带 `profile_run_id` 分页回读，不重算。
    """
    from app.models.relationship_profile_run import RelationshipProfileRun
    from services.source_relationship_profiling import (
        DEFAULT_CANDIDATE_PAGE_SIZE,
        DEFAULT_SAMPLE_SIZE,
        DEFAULT_SEMANTIC_THRESHOLD,
        DEFAULT_SEMANTIC_TOP_K,
        MAX_CANDIDATE_PAGE_SIZE,
        MAX_PAIRS_EVALUATED,
        MAX_TOTAL_CANDIDATES,
        profile_relationship_candidates,
        relationship_truncation_hint as _relationship_truncation_hint,
    )

    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    if not project_id:
        return {
            "success": False,
            "error": "缺少项目 ID，无法执行表间关系线索扫描。",
        }, "missing_params", False

    def _page_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = default
        return max(minimum, min(parsed, maximum))

    offset = _page_int(payload.get("offset"), default=0, minimum=0, maximum=10000)
    limit = _page_int(
        payload.get("limit"),
        default=DEFAULT_CANDIDATE_PAGE_SIZE,
        minimum=0,
        maximum=MAX_CANDIDATE_PAGE_SIZE,
    )

    def _project_page(run: RelationshipProfileRun, *, reuse: bool) -> Dict[str, Any]:
        pool = list(run.candidates or [])
        total = len(pool)
        page = pool[offset : offset + limit] if limit else []
        next_offset = offset + len(page)
        has_more = next_offset < total
        payload_out: Dict[str, Any] = {
            "success": True,
            "project_id": int(run.project_id),
            "profile_run_id": int(run.id),
            "candidate_count": total,
            "candidates": page,
            "semantic_recall": dict(run.semantic_recall or {}),
            "summary": dict(run.summary or {}),
            "reused_profile_run": reuse,
            # 截断提示从 summary 派生：回读已落库的画像运行（reuse）时同样成立，
            # 不会出现"重算时说了、回读时不说"。
            "truncation_hint": _relationship_truncation_hint(dict(run.summary or {})),
            "paging": {
                "offset": offset,
                "limit": limit,
                "returned": len(page),
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
            },
        }
        if limit == 0:
            payload_out["note"] = (
                "本次只回摘要（limit=0）。需要线索时带 profile_run_id 与 offset/limit 分页读取。"
            )
        elif has_more:
            payload_out["note"] = (
                f"线索池共 {total} 条，本次返回第 {offset + 1}-{next_offset} 条；"
                f"需要更多时带 profile_run_id={int(run.id)}、offset={next_offset} 继续读取。"
            )
        summary = dict(run.summary or {})
        display_summary = (
            f"对 {summary.get('table_count', 0)} 张表完成确定性关系线索扫描"
            + (
                f"与列语义召回（{payload_out['semantic_recall'].get('candidate_count', 0)} 项语义线索）"
                if payload_out["semantic_recall"].get("available")
                else "（语义召回不可用，仅值重叠线索）"
            )
            + f"，线索池 {total} 条；本次返回 {len(page)} 条，只做线索提名，未写入任何关系。"
        )
        payload_out["display"] = {
            "title": "表间关系线索扫描",
            "summary": display_summary,
            "presentation_kind": "analysis",
        }
        return payload_out

    raw_run_id = payload.get("profile_run_id")
    if raw_run_id not in (None, ""):
        try:
            run_id = int(raw_run_id)
        except (TypeError, ValueError):
            return {
                "success": False,
                "error": "profile_run_id 必须是整数。",
            }, "missing_params", False
        run = (
            await db.execute(
                select(RelationshipProfileRun).where(
                    RelationshipProfileRun.id == run_id,
                    RelationshipProfileRun.project_id == int(project_id),
                )
            )
        ).scalars().first()
        if run is None:
            return {
                "success": False,
                "error": f"画像运行 {run_id} 不存在或不属于当前项目。",
            }, "not_found", False
        return _project_page(run, reuse=True), "completed", True

    raw_ids = payload.get("datasource_ids")
    if raw_ids in (None, "") and payload.get("datasource_id") not in (None, ""):
        raw_ids = [payload.get("datasource_id")]
    datasource_ids: list[int] = []
    for raw_id in raw_ids or []:
        try:
            value = int(raw_id)
        except (TypeError, ValueError):
            continue
        if value not in datasource_ids:
            datasource_ids.append(value)
    table_names = [
        str(item).strip()
        for item in (payload.get("table_names") or [])
        if str(item or "").strip()
    ] or None
    result = await profile_relationship_candidates(
        db,
        project_id=int(project_id),
        datasource_ids=datasource_ids or None,
        table_names=table_names,
        sample_size=int(payload.get("sample_size") or DEFAULT_SAMPLE_SIZE),
        max_candidates=int(payload.get("max_candidates") or MAX_TOTAL_CANDIDATES),
        enable_semantic_recall=bool(
            payload.get("enable_semantic_recall", True)
        ),
        semantic_threshold=float(
            payload.get("semantic_threshold") or DEFAULT_SEMANTIC_THRESHOLD
        ),
        semantic_top_k=int(payload.get("semantic_top_k") or DEFAULT_SEMANTIC_TOP_K),
        # 列对预算可显式提高（服务侧硬顶 5,000,000）：百表项目想一次扫全就得付这个时间；
        # 默认仍是 200,000，不改既有调用方行为。
        max_pairs=int(payload.get("max_pairs") or MAX_PAIRS_EVALUATED),
    )
    if not result.get("success"):
        return result, "failed", False

    run = RelationshipProfileRun(
        project_id=int(project_id),
        datasource_ids=list(datasource_ids),
        table_names=list(table_names or []),
        candidate_count=int(result.get("candidate_count") or 0),
        max_candidates=int(payload.get("max_candidates") or MAX_TOTAL_CANDIDATES),
        candidates=list(result.get("candidates") or []),
        summary=dict(result.get("summary") or {}),
        semantic_recall=dict(result.get("semantic_recall") or {}),
        created_by=str(
            payload.get("updated_by")
            or getattr(conversation, "owner_user_id", "")
            or ""
        ).strip()[:120]
        or None,
    )
    db.add(run)
    await db.flush()
    return _project_page(run, reuse=False), "completed", True


async def adapter_list_relationship_candidate_reviews(
    db,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """回读项目级关系候选复核队列（按项目/本体隔离的只读事实）。"""
    from services.relationship_candidate_review import list_review_candidates

    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    if not project_id:
        return {
            "success": False,
            "error": "缺少项目 ID，无法回读关系候选复核队列。",
        }, "missing_params", False
    result = await list_review_candidates(
        db,
        project_id=int(project_id),
        ontology_id=payload.get("ontology_id"),
        status=payload.get("status"),
        limit=int(payload.get("limit") or 200),
        offset=int(payload.get("offset") or 0),
    )
    result.setdefault("success", True)
    result["display"] = {
        "title": "关系候选复核队列",
        "summary": (
            f"队列共 {result.get('total')} 条候选，返回 {result.get('returned')} 条；"
            "确认后才会写为人工来源的来源事实。"
        ),
        "presentation_kind": "analysis",
    }
    return result, "completed", True


async def adapter_resolve_relationship_candidate_reviews(
    db,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """确认/拒绝关系候选；确认时把端点写为人工来源的项目级来源事实。

    用户通过对话给出的合并/连边端点也走本工具：decision 传 source/target
    端点即可（manual 来源），确认后建模阶段从 fetch_schemas.source_relationship_facts
    回读。本工具只写来源事实，不直接写本体关系。
    """
    from services.relationship_candidate_review import resolve_review_candidates

    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    if not project_id:
        return {
            "success": False,
            "error": "缺少项目 ID，无法处理关系候选复核。",
        }, "missing_params", False
    decisions = payload.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        return {
            "success": False,
            "error": "decisions 必须是非空数组；每项传 review_id 或完整 source/target 端点。",
        }, "missing_candidates", False
    resolved_by = payload.get("user_id") or (
        getattr(conversation, "owner_user_id", None) if conversation else None
    )
    result = await resolve_review_candidates(
        db,
        project_id=int(project_id),
        decisions=decisions,
        resolved_by=int(resolved_by) if resolved_by not in (None, "") else None,
    )
    if result.get("success"):
        status = "completed"
    elif result.get("confirmed_count") or result.get("rejected_count"):
        status = "partial"
    else:
        status = "failed"
    result["display"] = {
        "title": "关系候选复核处理",
        "summary": (
            f"确认 {result.get('confirmed_count')} 条、拒绝 {result.get('rejected_count')} 条；"
            "确认项已写为人工来源的来源事实。"
        ),
        "presentation_kind": "analysis",
    }
    return result, status, bool(result.get("success"))




async def adapter_analyze_structure(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Run source-structure analysis and cache schemas/rows for a datasource."""
    datasource_id = payload.get("datasource_id")
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    if not datasource_id or not project_id:
        return {
            "success": False,
            "completed": False,
            "datasource_id": datasource_id,
            "project_id": project_id,
            "error": "Missing datasource_id or project_id",
            "attempted_strategies": [
                "validate datasource_id",
                "validate project_id",
            ],
            "retry_suggestion": "请补充数据源 ID 和项目 ID 后重新执行结构识别。",
        }, "missing_params", False

    try:
        result = await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
        ds = result.scalar_one_or_none()
        if ds is None:
            return {
                "success": False,
                "completed": False,
                "datasource_id": datasource_id,
                "project_id": project_id,
                "error": f"未找到数据源：{datasource_id}",
                "attempted_strategies": [
                    "validate datasource",
                    "lookup datasource by id",
                ],
                "retry_suggestion": "请确认数据源存在且属于当前项目，然后重新执行结构识别。",
            }, "datasource_not_found", False

        execution_context = payload.get("execution_context") if isinstance(payload.get("execution_context"), dict) else {}
        force_refresh = bool(payload.get("force_refresh") or execution_context.get("force_refresh"))
        datasource_type = (ds.type or "").lower()
        file_types = set(LOCAL_STRUCTURED_SOURCE_TYPES)
        is_file = datasource_type in file_types
        structure_plan_supplied = any((
            payload.get("structure_plan") is not None,
            bool(str(payload.get("structure_plan_file") or "").strip()),
            payload.get("layout_plan") is not None,
            payload.get("semantic_evidence_plan") is not None,
        ))

        if (
            not force_refresh
            and not structure_plan_supplied
        ):
            existing_tables_result = await db.execute(
                select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
            )
            existing_tables = existing_tables_result.scalars().all()
            row_count = 0
            persisted_rows_complete = not is_file
            if is_file:
                row_count = int(
                    await db.scalar(
                        select(func.count(DatasourceRow.id)).where(
                            DatasourceRow.datasource_id == int(datasource_id)
                        )
                    )
                    or 0
                )
                if isinstance(db, AsyncSession):
                    # A previous worker failure may have left a stale failed
                    # marker even though all rows are already durable. Verify
                    # before changing cached counts, otherwise a partial import
                    # could make its own metadata look complete.
                    reconciliation = await reconcile_persisted_file_row_state(
                        db,
                        ds,
                        table_schemas=existing_tables,
                        repair=False,
                    )
                    persisted_rows_complete = bool(reconciliation.get("complete"))
                    if persisted_rows_complete:
                        await reconcile_persisted_file_row_state(
                            db,
                            ds,
                            table_schemas=existing_tables,
                            repair=True,
                        )
                        row_count = await _sync_persisted_file_row_counts(
                            db,
                            datasource_id=int(datasource_id),
                            table_schemas=existing_tables,
                        )
                else:
                    # Lightweight adapter fakes do not expose grouped row
                    # counts; preserve their existing reuse contract.
                    persisted_rows_complete = row_count > 0
            if (
                existing_tables
                and _schema_field_semantics_are_complete(existing_tables)
                and (
                not is_file
                or (
                    persisted_rows_complete
                    and
                    row_count > 0
                    and _file_source_analysis_is_reusable(
                        existing_tables,
                        datasource_type=datasource_type,
                    )
                )
                )
            ):
                storage_mode = "persisted_file_rows" if is_file else "live_connector"
                acceptance = build_schema_recognition_acceptance_report(
                    existing_tables,
                    datasource_type=str(ds.type or ""),
                    storage_mode=storage_mode,
                    expected_source_names=(
                        _normalized_excel_sheet_names(ds.config)
                        if str(ds.type or "") == "excel"
                        else []
                    ),
                    excluded_source_names=_schema_recognition_excluded_source_names(
                        ds.config
                    ),
                    persisted_rows_total=row_count if is_file else None,
                    allow_empty_persistence=(
                        is_file
                        and persisted_rows_complete
                        and all(
                            int(getattr(table, "row_count", 0) or 0) == 0
                            for table in existing_tables
                        )
                    ),
                )
                schema_report = {
                    "datasource_id": int(datasource_id),
                    "project_id": int(project_id),
                    "tables_total": len(existing_tables),
                    "storage_mode": storage_mode,
                    "strategy": "reuse_existing_analysis",
                    "agent_reasoning_required": True,
                    "relationship_evidence": (
                        (ds.config or {}).get("source_relationship_evidence")
                        if isinstance(
                            (ds.config or {}).get("source_relationship_evidence"),
                            dict,
                        )
                        else None
                    ),
                    "acceptance": acceptance,
                }
                if _schema_recognition_acceptance_failed(schema_report):
                    ds.config = {
                        **dict(ds.config or {}),
                        "ingestion_status": "schema_recognition_incomplete",
                        "schema_recognition_acceptance_passed": False,
                    }
                    await db.flush()
                    return {
                        "success": False,
                        "completed": False,
                        "datasource_id": int(datasource_id),
                        "project_id": int(project_id),
                        "name": ds.name,
                        "type": ds.type,
                        "datasource_name": ds.name,
                        "datasource_type": ds.type,
                        "tables_total": len(existing_tables),
                        "tables": [
                            {"table_name": table.table_name, "table_ref": table.table_ref}
                            for table in existing_tables
                        ],
                        "artifact_ref": {
                            "datasource_id": int(datasource_id),
                            "project_id": int(project_id),
                        },
                        "storage_mode": storage_mode,
                        "schema_recognition_report": _compact_schema_recognition_report(
                            schema_report
                        ),
                        "error": _schema_recognition_incomplete_error(schema_report),
                        "failure_stage": "schema_recognition_acceptance",
                        "retry_suggestion": (
                            "请根据 acceptance 中的具体缺口修正表结构、物理字段绑定或真实类型冲突后重试。"
                            "字段名称和说明由 analyze_structure 内部的轻量模型批量生成，"
                            "不要在 structure_plan 中逐字段手工补写。"
                        ),
                        "reused_existing_analysis": True,
                        "analyzed_at": datetime.now().isoformat(),
                    }, "schema_recognition_incomplete", False
                mark_datasource_schema_recognized(ds, table_count=len(existing_tables))
                await db.flush()
                return {
                    "success": True,
                    "completed": True,
                    "datasource_id": int(datasource_id),
                    "project_id": int(project_id),
                    "name": ds.name,
                    "type": ds.type,
                    "datasource_name": ds.name,
                    "datasource_type": ds.type,
                    "tables_total": len(existing_tables),
                    "new_tables": 0,
                    "updated_tables": 0,
                    "tables": [
                        {"table_name": table.table_name, "table_ref": table.table_ref}
                        for table in existing_tables
                    ],
                    "artifact_ref": {
                        "datasource_id": int(datasource_id),
                        "project_id": int(project_id),
                    },
                    "storage_mode": storage_mode,
                    "schema_recognition_report": _compact_schema_recognition_report(
                        schema_report
                    ),
                    "summary": (
                        f"已复用现有结构识别结果：{len(existing_tables)} 张表、{row_count} 行文件数据，可直接进入源分析。"
                        if is_file
                        else f"已复用现有结构识别结果：{len(existing_tables)} 张表，样本将通过连接器实时读取。"
                    ),
                    "reused_existing_analysis": True,
                    "analyzed_at": datetime.now().isoformat(),
                }, "completed", True

        try:
            structure_plan, semantic_evidence_plan, _compatibility_mode = (
                _normalize_analyze_structure_plans(payload)
            )
        except ValueError as exc:
            return {
                "success": False,
                "completed": False,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "error": _sanitize_structure_plan_error(exc),
                "failure_stage": "normalize_structure_plan",
                "attempted_strategies": [
                    "parse structure_plan",
                    "read structure_plan_file",
                    "validate structure_plan shape",
                ],
                "retry_suggestion": (
                    "请重新调用 analyze_structure，并把 structure_plan 作为 JSON 数组传入；"
                    "如果结构识别方案较长，可先写入工作区 JSON 文件，再传 structure_plan_file；"
                    "业务表项至少包含 table_name、sheet_name、header_row、data_start_row、columns；"
                    "非业务辅助 Sheet 用 include_as_table=false、sheet_name、sheet_role、reason 覆盖。"
                ),
            }, "invalid_structure_plan", False

        semantic_only = bool(semantic_evidence_plan and not structure_plan)
        if is_file and not structure_plan and not semantic_only:
            return {
                "success": False,
                "completed": False,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "error": (
                    "文件型数据源不能直接使用连接器默认结构刷新。"
                    "请先由 Harness Agent 探索文件布局，并提交 structure_plan；"
                    "业务表项至少包含 table_name、sheet_name、header_row、data_start_row、columns；"
                    "非业务辅助 Sheet 用 include_as_table=false、sheet_name、sheet_role、reason 覆盖。"
                ),
                "failure_stage": "missing_structure_plan",
                "attempted_strategies": [
                    "validate datasource",
                    "normalize structure_plan",
                    "guard file datasource schema refresh",
                ],
                "retry_suggestion": (
                    "请重新调用 analyze_structure，并传入 Agent 确认后的 structure_plan；"
                    "用户刚上传文件时的自动解析应通过 register_workspace_file 的自动分析链路完成。"
                ),
            }, "missing_structure_plan", False

        if datasource_type == "excel":
            try:
                from services.file_storage import file_storage
                from services.structure_semantic_material import (
                    load_excel_semantic_material,
                )

                configured_path = Path(str((ds.config or {}).get("file_path") or ""))
                physical_path = (
                    configured_path
                    if configured_path.is_absolute()
                    else file_storage.base_path / configured_path
                )
                if physical_path.exists():
                    detected_material = load_excel_semantic_material(str(physical_path))
                    detected_excluded = [
                        str(item.get("sheet_name") or "").strip()
                        for item in detected_material.get("sheets") or []
                        if item.get("include_as_table") is False
                        and str(item.get("sheet_name") or "").strip()
                    ]
                    if detected_excluded:
                        ds.config = {
                            **dict(ds.config or {}),
                            "schema_recognition_excluded_source_names": list(
                                dict.fromkeys([
                                    *_schema_recognition_excluded_source_names(ds.config),
                                    *detected_excluded,
                                ])
                            ),
                            "structure_material_classification": detected_material.get(
                                "classification"
                            ),
                        }
                        await db.flush()
            except Exception as exc:
                logger.warning(
                    "Excel structure material classification was unavailable for datasource %s: %s",
                    datasource_id,
                    exc,
                )
        expected_sheet_names = _required_excel_sheet_names(ds.config) if datasource_type == "excel" else []
        if is_file and expected_sheet_names and not payload.get("allow_partial_structure_plan"):
            existing_tables_result = await db.execute(
                select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
            )
            existing_tables = list(existing_tables_result.scalars().all())
            covered_sheet_names = _structure_plan_sheet_names(structure_plan) | _existing_schema_sheet_names(existing_tables)
            missing_sheet_names = [
                sheet_name
                for sheet_name in expected_sheet_names
                if sheet_name.strip().lower() not in covered_sheet_names
            ]
            if missing_sheet_names:
                return {
                    "success": False,
                    "completed": False,
                    "datasource_id": int(datasource_id),
                    "project_id": int(project_id),
                    "error": "多 Sheet Excel 的结构识别方案不完整，不能只基于首个 Sheet 或局部 Sheet 写入。",
                    "failure_stage": "incomplete_structure_plan",
                    "expected_sheet_names": expected_sheet_names,
                    "covered_sheet_names": sorted(covered_sheet_names),
                    "missing_sheet_names": missing_sheet_names,
                    "retry_suggestion": (
                        "请先读取工作簿全部 Sheet，并为缺失 Sheet 补充 structure_plan；"
                        "如果确实只想识别部分 Sheet，必须显式传 allow_partial_structure_plan=true。"
                    ),
                }, "incomplete_structure_plan", False

        try:
            refresh_kwargs: Dict[str, Any] = {
                "layout_decisions": structure_plan,
                "db": db,
            }
            defer_row_import = is_file and _should_defer_file_row_import(ds, payload)
            if defer_row_import:
                refresh_kwargs["defer_row_import"] = True
            if semantic_evidence_plan is not None:
                refresh_kwargs["semantic_evidence_plan"] = semantic_evidence_plan
            refresh = await refresh_datasource_schemas(
                int(project_id),
                int(datasource_id),
                **refresh_kwargs,
            )
        except ExcelSemanticEvidenceError as exc:
            return {
                "success": False,
                "completed": False,
                "code": exc.code,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "error": str(exc),
                "failure_stage": "semantic_evidence_validation",
                "retry_suggestion": (
                    "请重新读取错误中标明的原工作簿位置，修正 evidence_bindings 的目标、"
                    "value 或 evidence_refs 后重试；验证失败时平台不会部分更新 Schema。"
                ),
            }, exc.code, False
        except ValueError as exc:
            error = _sanitize_structure_plan_error(exc)
            if error.startswith("无法连接数据源拉取表结构"):
                return {
                    "success": False,
                    "completed": False,
                    "datasource_id": int(datasource_id),
                    "project_id": int(project_id),
                    "error": error,
                    "failure_stage": "source_schema_read",
                    "retryable": False,
                    "attempted_strategies": [
                        "validate datasource",
                        "read source schema through the governed connector",
                    ],
                    "retry_suggestion": (
                        "平台文件读取器未能产生可用 Schema；相同输入不要重复调用，"
                        "也不要创建替代 staging 数据源或重复登记文件。"
                        "请保留原数据源并报告平台读取错误，待读取器修复后从原数据源继续。"
                    ),
                }, "source_schema_read_failed", False
            raise RuntimeError(error) from exc
        if refresh.get("structure_material_only") is True:
            schema_report = refresh.get("schema_recognition_report") or {}
            return {
                "success": True,
                "completed": True,
                "outcome": "semantic_material_only",
                "purpose": "structure_material",
                "source_id": refresh.get("source_id"),
                "datasource_id": None,
                "hidden_datasource_id": int(
                    refresh.get("hidden_datasource_id") or datasource_id
                ),
                "project_id": int(project_id),
                "name": ds.name,
                "type": ds.type,
                "datasource_name": ds.name,
                "datasource_type": ds.type,
                "tables_total": 0,
                "new_tables": 0,
                "updated_tables": 0,
                "tables": [],
                "storage_mode": "semantic_material",
                "structure_material": refresh.get("structure_material") or {},
                "cleanup": dict(refresh.get("cleanup") or {}),
                "schema_recognition_report": _compact_schema_recognition_report(
                    schema_report
                ),
                "summary": (
                    "该文件已识别为结构语义材料，没有创建业务表；"
                    "材料分类和排除结果已保存，可供其他业务数据源解析使用。"
                ),
                "action_links": [],
                "analyzed_at": datetime.now().isoformat(),
            }, "completed", True
        if refresh.get("rows_pending") is True:
            # 2026-10-14（S6）：文件预检发现问题时**不再要用户确认**——正式行已排给行物化
            # worker（合格行照常入库、问题行一律自动排除 + 如实报告）。这里只如实转述。
            admission = refresh.get("admission") or {}
            return {
                "success": True,
                "completed": False,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "name": ds.name,
                "type": ds.type,
                "datasource_name": ds.name,
                "datasource_type": ds.type,
                "tables_total": refresh.get("total", 0),
                "tables": refresh.get("tables") or [],
                "storage_mode": "file_rows_pending",
                "processing": refresh.get("processing") or {},
                "admission": admission,
                "rows_pending": True,
                "materialization": refresh.get("materialization"),
                "materialization_error": refresh.get("materialization_error"),
                "requires_user_input": False,
                "schema_recognition_report": _compact_schema_recognition_report(
                    refresh.get("schema_recognition_report") or {}
                ),
                "summary": (
                    "文件结构已识别；正式数据行正在物化。预检发现的问题行由平台**自动排除**"
                    "并在结果里如实列出（无需用户确认）；"
                    f"本次预检问题行 {int(admission.get('problem_row_count') or 0)} 行。"
                ),
            }, "completed", True
        if refresh.get("completion_pending") is True:
            tables = refresh.get("tables") or []
            schema_report = refresh.get("schema_recognition_report") or {}
            materialization_queue = str(settings.FILE_ROW_MATERIALIZATION_QUEUE).strip()
            processing = dict(refresh.get("processing") or {})
            persisted_processing = (ds.config or {}).get("excel_processing")
            persisted_processing = (
                dict(persisted_processing)
                if isinstance(persisted_processing, dict)
                else {}
            )
            effective_stage = str(
                processing.get("stage")
                or persisted_processing.get("stage")
                or ""
            )
            existing_task_id = str(
                processing.get("materialization_task_id")
                or persisted_processing.get("materialization_task_id")
                or ""
            ).strip()
            # Older deployments may return a fresh ``rows_pending_materialization``
            # snapshot from refresh while the durable config still contains a
            # queued task whose broker publish was lost.  Preserve that task
            # identity and let stale recovery handle it instead of creating a
            # second task.
            persisted_stage = str(persisted_processing.get("stage") or "").strip()
            if (
                existing_task_id
                and persisted_stage in {"materialization_queued", "materialization_queue_unavailable"}
                and effective_stage not in {"row_importing", "completed"}
            ):
                effective_stage = "materialization_queued"
                # The durable queue state takes precedence over the refresh
                # snapshot.  The snapshot may still say rows_pending while a
                # task identifier has already been committed.
                processing = {**processing, **persisted_processing}
            materialization: Dict[str, Any]
            if existing_task_id and effective_stage in {
                "materialization_queued",
                "row_importing",
            }:
                queued_is_stale = (
                    effective_stage == "materialization_queued"
                    and _queued_materialization_is_stale(
                        {
                            **persisted_processing,
                            **processing,
                        }
                    )
                )
                if queued_is_stale:
                    queued_at = time.time()
                    processing.update({
                        "stage": "materialization_queued",
                        "materialization_queued_at": queued_at,
                        "materialization_requeued_at": queued_at,
                        "materialization_error": None,
                        "materialization_queue": materialization_queue,
                    })
                    ds.config = {
                        **dict(ds.config or {}),
                        "excel_processing": processing,
                        "ingestion_status": "rows_pending_materialization",
                        "schema_recognition_acceptance_passed": False,
                    }
                    await db.flush()
                    await db.commit()
                    try:
                        materialization = enqueue_file_row_materialization(
                            project_id=int(project_id),
                            datasource_id=int(datasource_id),
                            task_id=existing_task_id,
                        )
                        materialization["requeued"] = True
                    except RuntimeError as exc:
                        processing["materialization_error"] = str(exc)[:500]
                        ds.config = {
                            **dict(ds.config or {}),
                            "excel_processing": processing,
                            "ingestion_status": "rows_pending_materialization",
                            "schema_recognition_acceptance_passed": False,
                        }
                        await db.commit()
                        return {
                            "success": False,
                            "completed": False,
                            "completion_pending": True,
                            "datasource_id": int(datasource_id),
                            "project_id": int(project_id),
                            "task_id": existing_task_id,
                            "status": "UNAVAILABLE",
                            "queue": materialization_queue,
                            "retryable": True,
                            "requeued": False,
                            "error": str(exc),
                            "processing": processing,
                            "message": "陈旧的文件物化任务未能恢复投递，稍后可重试。",
                        }, "queue_unavailable", False
                    return {
                        "success": True,
                        "completed": True,
                        "completion_pending": True,
                        "datasource_id": int(datasource_id),
                        "project_id": int(project_id),
                        "task_id": existing_task_id,
                        "status": str(materialization.get("status") or "PENDING"),
                        "queue": materialization_queue,
                        "requeued": bool(materialization.get("requeued")),
                        "materialization": materialization,
                        "processing": processing,
                        "message": "检测到未入队的陈旧物化任务，已使用原任务标识恢复投递。",
                    }, "queued", True
                materialization = {
                    "task_id": existing_task_id,
                    "status": "STARTED" if effective_stage == "row_importing" else "PENDING",
                    "queue": str(
                        processing.get("materialization_queue")
                        or materialization_queue
                    ),
                }
            else:
                task_id = str(uuid4())
                processing.update({
                    "stage": "materialization_queued",
                    "schema_ready": True,
                    "rows_ready": False,
                    "completion_pending": True,
                    "materialization_task_id": task_id,
                    "materialization_queued_at": time.time(),
                    "materialization_queue": materialization_queue,
                })
                ds.config = {
                    **dict(ds.config or {}),
                    "excel_processing": processing,
                    "ingestion_status": "rows_pending_materialization",
                    "schema_recognition_acceptance_passed": False,
                }
                # Commit the pending state before publishing the task. A fast
                # worker must never finish against state that the API can still
                # overwrite after it returns.
                await db.flush()
                await db.commit()
                try:
                    materialization = enqueue_file_row_materialization(
                        project_id=int(project_id),
                        datasource_id=int(datasource_id),
                        task_id=task_id,
                    )
                except RuntimeError as exc:
                    # Keep this state eligible for stale recovery.  A missing
                    # broker message must not look like a submitted task.
                    processing["stage"] = "materialization_queued"
                    processing["materialization_error"] = str(exc)[:500]
                    ds.config = {
                        **dict(ds.config or {}),
                        "excel_processing": processing,
                        "ingestion_status": "rows_pending_materialization",
                        "schema_recognition_acceptance_passed": False,
                    }
                    await db.commit()
                    return {
                        "success": False,
                        "completed": False,
                        "completion_pending": True,
                        "next_required_op": None,
                        "datasource_id": int(datasource_id),
                        "project_id": int(project_id),
                        "task_id": task_id,
                        "status": "UNAVAILABLE",
                        "queue": materialization_queue,
                        "retryable": True,
                        "error": str(exc),
                        "processing": processing,
                        "schema_recognition_report": _compact_schema_recognition_report(
                            schema_report
                        ),
                        "summary": "数据源结构识别已完成，但全量文件行任务未能投递。",
                    }, "queue_unavailable", False
            return {
                "success": True,
                "completed": True,
                "completion_pending": True,
                "next_required_op": None,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "name": ds.name,
                "type": ds.type,
                "datasource_name": ds.name,
                "datasource_type": ds.type,
                "tables_total": refresh.get("total", len(tables)),
                "new_tables": refresh.get("new_tables", 0),
                "updated_tables": refresh.get("updated_tables", 0),
                "tables": tables,
                "artifact_ref": {
                    "datasource_id": int(datasource_id),
                    "project_id": int(project_id),
                },
                "storage_mode": "persisted_file_rows_pending",
                "processing": processing,
                "materialization": materialization,
                "schema_recognition_report": _compact_schema_recognition_report(
                    schema_report
                ),
                "summary": (
                    "数据源结构识别已完成，并已保存代表性样本；"
                    "全量业务数据行入库任务已自动提交到独立后台队列，"
                    "无需再次调用 materialize_file_rows。"
                ),
                "analyzed_at": datetime.now().isoformat(),
            }, "completed", True
        storage_mode = "persisted_file_rows" if is_file else "live_connector"
        summary = (
            "数据源结构识别完成：已完整解析文件并持久化数据行，可用于预览和样本读取。"
            if is_file
            else "数据源结构识别完成：已缓存表结构，样本数据将通过连接器实时读取。"
        )
        tables = refresh.get("tables") or []
        artifact_ref = refresh.get("artifact_ref") or {
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
        }
        schema_report = refresh.get("schema_recognition_report") or {
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
            "tables_total": refresh.get("total", len(tables)),
            "storage_mode": storage_mode,
            "strategy": "deterministic_connector_refresh",
            "agent_reasoning_required": True,
        }

        stage_state = schema_report.get("stage_state")
        if (
            semantic_evidence_plan
            and isinstance(stage_state, dict)
            and stage_state.get("semantic_status") != "complete"
        ):
            return {
                "success": False,
                "completed": False,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "tables_total": refresh.get("total", len(tables)),
                "tables": tables,
                "storage_mode": storage_mode,
                "schema_recognition_report": _compact_schema_recognition_report(
                    schema_report
                ),
                "data_preserved": True,
                "error": stage_state.get("last_semantic_error")
                or "来源语义仍有缺失，可在布局和数据不变的前提下重试语义阶段。",
                "failure_stage": "semantic_enrichment",
                "retry_suggestion": (
                    "只提交 semantic_evidence_plan 重试语义阶段；"
                    "不要重复提交完整布局或重新导入业务数据。"
                ),
            }, "semantic_incomplete", False

        # An explicitly partial plan is an incremental semantic correction.
        # Do not apply the full-dataset completion gate to it: unrelated
        # fields/sheets may still be pending by design, while the submitted
        # evidence must be persisted and checked immediately.
        if bool(payload.get("allow_partial_structure_plan")) and structure_plan:
            acceptance = schema_report.get("acceptance")
            if isinstance(acceptance, dict):
                schema_report = dict(schema_report)
                schema_report["acceptance"] = _scope_schema_recognition_acceptance_for_partial_plan(
                    acceptance,
                    structure_plan,
                )
                schema_report["incremental_update"] = True

        if _schema_recognition_acceptance_failed(schema_report):
            ds.config = {
                **dict(ds.config or {}),
                "ingestion_status": "schema_recognition_incomplete",
                "schema_recognition_acceptance_passed": False,
            }
            await db.flush()
            return {
                "success": False,
                "completed": False,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "name": ds.name,
                "type": ds.type,
                "datasource_name": ds.name,
                "datasource_type": ds.type,
                "tables_total": refresh.get("total", len(tables)),
                "new_tables": refresh.get("new_tables", 0),
                "updated_tables": refresh.get("updated_tables", 0),
                "tables": tables,
                "artifact_ref": artifact_ref,
                "storage_mode": storage_mode,
                "schema_recognition_report": _compact_schema_recognition_report(
                    schema_report
                ),
                "error": _schema_recognition_incomplete_error(schema_report),
                "failure_stage": "schema_recognition_acceptance",
                "retry_suggestion": (
                    "请根据 acceptance 中的具体缺口修正表结构、物理字段绑定或真实类型冲突后重试。"
                    "字段名称和说明由 analyze_structure 内部的轻量模型批量生成，"
                    "不要在 structure_plan 中逐字段手工补写。"
                ),
                "analyzed_at": datetime.now().isoformat(),
            }, "schema_recognition_incomplete", False

        if is_file:
            excluded_source_names = [
                str(item.get("sheet_name") or item.get("table_ref") or "").strip()
                for item in (structure_plan or [])
                if isinstance(item, dict)
                and item.get("include_as_table") is False
                and str(item.get("sheet_name") or item.get("table_ref") or "").strip()
            ]
            ds.config = {
                **dict(ds.config or {}),
                "schema_recognition_excluded_source_names": excluded_source_names,
            }
            await db.flush()

        # 在线结构化源（关系型数据库 / API 源）结构识别完成后，后台补一次表间关系
        # 线索扫描：完成校验要求多表项目有可回读的关系线索，否则会在建模会话里报
        # 「还没有表间关系线索」。这里不在请求里跑——逐表远端采样在慢链路上可能耗时
        # 数十秒，排到 Worker 上执行（含嵌入缓存预热），本请求只回排程结果。
        # 文件源由接入流水线负责（模板化确定性步骤 / AI 辅助 analyze_relationships 步骤）。
        clue_scan: Dict[str, Any] = {"scheduled": False, "reason": "not_evaluated"}
        value_profile: Dict[str, Any] = {"scheduled": False, "reason": "not_evaluated"}
        try:
            from services.relationship_clue_scan_jobs import (
                schedule_clue_scan_after_structure_write,
            )

            clue_scan = await schedule_clue_scan_after_structure_write(
                db,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                datasource_type=datasource_type,
            )
        except Exception as exc:  # noqa: BLE001 - 排程失败不影响结构识别结果
            logger.warning(
                "relationship clue scan scheduling skipped for datasource %s: %s",
                datasource_id,
                str(exc)[:200],
            )
            clue_scan = {"scheduled": False, "reason": "scheduling_failed"}
        # 在线关系型/API 源只有元数据、没有值域画像：后台按受控样本打「值域标签」
        # （空率/唯一率/最高频值/疑似枚举与枚举值域/取值范围/长度区间）。文件源不走这里，
        # 它的新画像在物化时已按全量值域产出；存量数据源由回填任务补齐。
        try:
            from services.value_profile_jobs import enqueue_value_profile_refresh

            online_types = {
                str(item).strip().lower()
                for item in (*DATABASE_SOURCE_TYPES, *API_SOURCE_TYPES)
                if str(item).strip()
            }
            if str(datasource_type).strip().lower() in online_types:
                value_profile = enqueue_value_profile_refresh(
                    project_id=int(project_id),
                    datasource_ids=[int(datasource_id)],
                    reason=f"analyze_structure:{int(datasource_id)}",
                )
            else:
                value_profile = {"scheduled": False, "reason": "not_online_structured_source"}
        except Exception as exc:  # noqa: BLE001 - 排程失败不影响结构识别结果
            logger.warning(
                "value profile scheduling skipped for datasource %s: %s",
                datasource_id,
                str(exc)[:200],
            )
            value_profile = {"scheduled": False, "reason": "scheduling_failed"}

        return {
            "success": True,
            "completed": True,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
            "name": ds.name,
            "type": ds.type,
            "datasource_name": ds.name,
            "datasource_type": ds.type,
            "tables_total": refresh.get("total", len(tables)),
            "new_tables": refresh.get("new_tables", 0),
            "updated_tables": refresh.get("updated_tables", 0),
            "tables": tables,
            "artifact_ref": artifact_ref,
            "storage_mode": storage_mode,
            "relationship_clue_scan": clue_scan,
            "value_profile": value_profile,
            "schema_recognition_report": _compact_schema_recognition_report(
                schema_report
            ),
            "summary": summary,
            "action_links": [
                {
                    "type": "navigate",
                    "label": "查看数据源详情",
                    "route": {"path": f"/data-access/{datasource_id}"},
                    "route_name": "data-access-detail",
                    "context": {
                        "project_id": int(project_id),
                        "datasource_id": int(datasource_id),
                    },
                }
            ],
            "analyzed_at": datetime.now().isoformat(),
        }, "completed", True

    except Exception as exc:
        logger.exception(f"analyze_structure failed for datasource {datasource_id}: {exc}")
        return {
            "success": False,
            "completed": False,
            "datasource_id": datasource_id,
            "project_id": project_id,
            "error": str(exc),
            "failure_stage": "refresh_schemas",
            "attempted_strategies": [
                "validate datasource",
                "refresh_datasource_schemas",
            ],
            "retry_suggestion": "请检查数据源连通性和文件可用性，然后重新执行结构识别。",
        }, "failed", False


async def adapter_delete(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Delete a datasource through the governed tool layer."""
    del session_id
    if payload.get("confirm") is not True:
        return {"error": "删除数据源需要显式 confirm=true", "requires_confirmation": True}, "invalid_context", False

    datasource_id = payload.get("datasource_id") or payload.get("data_source_id")
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not datasource_id or not project_id:
        return {"error": "缺少 project_id 或 datasource_id"}, "failed", False

    try:
        result = await db.execute(
            select(DataSource).where(DataSource.id == int(datasource_id), DataSource.project_id == int(project_id))
        )
        datasource = result.scalars().first()
        if not datasource:
            return {"error": f"数据源不存在: {datasource_id}"}, "failed", False
        name = datasource.name
        from services.ontology_modeling_scope import OntologyModelingScopeService
        from services.datasource_catalog import acquire_datasource_catalog_lock, reconcile_project_duplicate_visibility

        scope_service = OntologyModelingScopeService(db)
        await acquire_datasource_catalog_lock(db, int(project_id))
        await scope_service.get_state(int(project_id), for_update=True)
        previous_scope = await scope_service.resolve_project(int(project_id))
        from services.datasource_purge import purge_datasource_dependents

        dependents_cleanup = await purge_datasource_dependents(
            db, project_id=int(project_id), datasource_ids=[int(datasource_id)],
            user_id=payload.get("current_user_id") or getattr(conversation, "user_id", None),
            purge_files=payload.get("purge_files", True) is not False,
        )
        await db.delete(datasource)
        await db.flush()
        await reconcile_project_duplicate_visibility(db, project_id=int(project_id))
        scope_update = await scope_service.record_inventory_change(
            project_id=int(project_id),
            previous_scope_hash=previous_scope.scope_hash,
            reason="datasource_deleted",
            user_id=getattr(conversation, "user_id", None),
            details={"datasource_id": int(datasource_id)},
        )
        return {
            "datasource_id": int(datasource_id),
            "name": name,
            "deleted": True,
            "dependents_cleanup": dependents_cleanup,
            "project_id": int(project_id),
            "modeling_scope": scope_update,
            "business_refresh_events": ["ontology_modeling_scope_updated"],
        }, "completed", True
    except Exception as exc:
        logger.error("delete datasource failed: %s", exc, exc_info=True)
        return {"error": str(exc)}, "failed", False


async def adapter_create_relational_datasource(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Register a relational database datasource without testing the connection."""
    del session_id
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return {"success": False, "error": "缺少 project_id，无法创建数据源。"}, "failed", False

    connection = payload.get("connection") if isinstance(payload.get("connection"), dict) else {}
    config_payload = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    source = {**config_payload, **connection, **payload}
    datasource_type = str(
        _first_present(source, "type", "datasource_type", "data_source_type", "db_type", "database_type")
        or ""
    ).strip().lower()
    if not datasource_type and _first_present(source, "host", "hostname") and _first_present(source, "database", "database_name", "db_name"):
        datasource_type = "mysql"
    if datasource_type not in DATABASE_SOURCE_TYPES:
        return {
            "success": False,
            "error": "关系型数据库数据源需要提供有效类型。",
            "allowed_types": sorted(DATABASE_SOURCE_TYPES),
        }, "failed", False
    if datasource_type == "mongodb":
        return {
            "success": False,
            "error": "当前自然语言创建仅支持关系型数据库类型。",
            "allowed_types": sorted(_RELATIONAL_DEFAULT_PORTS),
        }, "failed", False

    host = str(_first_present(source, "host", "hostname", "server") or "").strip()
    database = str(_first_present(source, "database", "database_name", "db_name", "service_name") or "").strip()
    username = str(_first_present(source, "username", "user", "account") or "").strip()
    if not host or not username:
        return {
            "success": False,
            "error": "缺少连接信息：host 和 username 为必填。",
            "missing_fields": [
                key
                for key, value in {"host": host, "username": username}.items()
                if not value
            ],
        }, "failed", False

    raw_port = _first_present(source, "port")
    try:
        port = int(raw_port) if raw_port not in (None, "") else _RELATIONAL_DEFAULT_PORTS[datasource_type]
    except (TypeError, ValueError):
        return {"success": False, "error": "port 必须是数字。"}, "failed", False
    if port <= 0 or port > 65535:
        return {"success": False, "error": "port 必须在 1 到 65535 之间。"}, "failed", False

    name = str(_first_present(source, "name", "datasource_name", "data_source_name") or "").strip()
    if not name:
        name = f"{datasource_type}-{host}-{database or '待选择数据库'}"
    description = _first_present(source, "description", "remark")
    tags = source.get("tags") if isinstance(source.get("tags"), list) else []
    config = {
        "host": host,
        "port": port,
        "database": database,
        "username": username,
        "password": str(_first_present(source, "password") or ""),
        "charset": str(_first_present(source, "charset") or "utf8"),
        "manual_registration": True,
        "connection_tested": False,
        "schema_status": "database_selection_required" if not database else "pending_manual_analysis",
    }
    if not database:
        config["requires_database_selection"] = True
        config["database_selection_message"] = "已登记数据库实例连接信息；请补充要分析的 database/schema 后再测试连接和拉取结构。"
    for key in ("schema", "driver", "encrypt", "trust_server_certificate", "ssl", "ssl_mode", "timeout"):
        value = _first_present(source, key)
        if value not in (None, ""):
            config[key] = value
    if description:
        config["description"] = str(description)
    if tags:
        config["tags"] = list(tags)

    from services.ontology_modeling_scope import OntologyModelingScopeService

    scope_service = OntologyModelingScopeService(db)
    await scope_service.get_state(int(project_id), for_update=True)
    previous_scope = await scope_service.resolve_project(int(project_id))
    datasource = DataSource(
        project_id=int(project_id),
        name=name,
        type=datasource_type,
        config=config,
        status="pending",
    )
    db.add(datasource)
    await db.flush()
    scope_update = await scope_service.record_inventory_change(
        project_id=int(project_id),
        previous_scope_hash=previous_scope.scope_hash,
        reason="datasource_created",
        user_id=getattr(conversation, "user_id", None),
        details={"datasource_id": int(datasource.id)},
    )

    schema_status = "database_selection_required" if not database else "pending_manual_analysis"
    schema_summary = (
        "数据库实例已登记，尚未选择 database/schema。"
        if not database
        else "关系型数据库数据源已登记，尚未测试连接或解析表结构。"
    )
    schema_next_step = (
        "请先选择或补充 database/schema，再测试连接并拉取表结构。"
        if not database
        else "需要表结构时，由用户或 Agent 再调用 analyze_structure/fetch_schemas 等工具。"
    )
    response = {
        "success": True,
        "op": "create_relational",
        "project_id": int(project_id),
        "datasource_id": datasource.id,
        "data_source_id": datasource.id,
        "name": datasource.name,
        "type": datasource.type,
        "status": datasource.status,
        "modeling_scope": scope_update,
        "business_refresh_events": ["ontology_modeling_scope_updated"],
        "storage_mode": "relational_database",
        "tables_total": 0,
        "tables": [],
        "schema_recognition_report": {
            "status": schema_status,
            "summary": schema_summary,
            "next_step": schema_next_step,
        },
        "config": _masked_datasource_config(config),
        "refresh_events": ["data_access_refreshed", "data_source_registered"],
        "action_links": [
            {
                "type": "navigate",
                "label": "查看数据源详情",
                "route": {"path": f"/data-access/{datasource.id}"},
                "route_name": "data-access-detail",
                "context": {"project_id": int(project_id), "datasource_id": datasource.id},
            }
        ],
    }
    if not database:
        response.update({
            "requires_database_selection": True,
            "missing_fields": ["database"],
            "message": "已登记数据库实例，但还需要选择 database 后才能测试连接和拉取表结构。",
            "next_suggested_ops": ["select_database", "test_connection", "fetch_schemas"],
        })
    return response, "completed", True


async def adapter_materialize_file_rows(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Queue full file-row materialization without retaining the API session."""
    del session_id
    datasource_id = payload.get("datasource_id") or payload.get("data_source_id")
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not datasource_id or not project_id:
        return {
            "success": False,
            "error": "materialize_file_rows 需要 project_id 和 datasource_id。",
        }, "missing_params", False
    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        return {
            "success": False,
            "error": f"数据源 {datasource_id} 不存在或不属于当前项目。",
        }, "datasource_not_found", False
    if str(datasource.type or "").lower() not in {"excel", "csv", "json", "parquet", "tsv", "sql"}:
        return {
            "success": False,
            "error": "materialize_file_rows 仅支持文件型数据源。",
        }, "unsupported_datasource", False

    processing = (datasource.config or {}).get("excel_processing")
    processing = dict(processing) if isinstance(processing, dict) else {}
    if processing.get("stage") == "admission_cancelled":
        return {
            "success": True,
            "completed": True,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
            "admission_id": processing.get("admission_id"),
            "status": "cancelled",
            "message": "本次文件导入已取消；请重新识别文件后再发起新的导入。",
        }, "completed", True
    # 2026-10-14（S6，用户拍板）：**不再有"等用户确认行准入"这一支**。
    # 历史遗留的 `awaiting_admission_decision` 状态不再返回 `requires_user_input`，
    # 直接往下走正常物化——物料化路径按"合格行照常入库、问题行一律自动排除 + 如实报告"处置。
    reconciliation = await reconcile_persisted_file_row_state(db, datasource, repair=True)
    if reconciliation.get("complete"):
        await db.commit()
        return {
            "success": True,
            "completed": True,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
            "status": "completed",
            "persisted_row_count": int(reconciliation.get("total_rows") or 0),
            "recovered_existing_rows": bool(reconciliation.get("repaired")),
            "message": "文件业务行已完成持久化，已从持久化数据恢复处理状态。",
        }, "completed", True
    existing_task_id = str(processing.get("materialization_task_id") or "").strip()
    if processing.get("stage") in {
        "materialization_queued",
        "materialization_queue_unavailable",
        "row_importing",
    } and existing_task_id:
        if (
            processing.get("stage") in {
                "materialization_queued",
                "materialization_queue_unavailable",
            }
            and _queued_materialization_is_stale(processing)
        ):
            queued_at = time.time()
            processing.update({
                "materialization_queued_at": queued_at,
                "materialization_requeued_at": queued_at,
                "materialization_error": None,
            })
            datasource.config = {
                **dict(datasource.config or {}),
                "excel_processing": processing,
                "ingestion_status": "rows_pending_materialization",
                "schema_recognition_acceptance_passed": False,
            }
            await db.flush()
            await db.commit()
            try:
                submitted = enqueue_file_row_materialization(
                    project_id=int(project_id),
                    datasource_id=int(datasource_id),
                    task_id=existing_task_id,
                )
            except RuntimeError as exc:
                processing["materialization_error"] = str(exc)[:500]
                datasource.config = {
                    **dict(datasource.config or {}),
                    "excel_processing": processing,
                    "ingestion_status": "rows_pending_materialization",
                    "schema_recognition_acceptance_passed": False,
                }
                await db.commit()
                return {
                    "success": False,
                    "completed": False,
                    "completion_pending": True,
                    "datasource_id": int(datasource_id),
                    "project_id": int(project_id),
                    "task_id": existing_task_id,
                    "status": "UNAVAILABLE",
                    "retryable": True,
                    "error": str(exc),
                    "message": "陈旧的文件物化任务未能恢复投递，稍后可重试。",
                }, "queue_unavailable", False
            return {
                "success": True,
                "completed": True,
                "completion_pending": True,
                "datasource_id": int(datasource_id),
                "project_id": int(project_id),
                "task_id": str(submitted["task_id"]),
                "status": str(submitted.get("status") or "PENDING"),
                "queue": str(submitted.get("queue") or ""),
                "requeued": True,
                "message": "已恢复投递此前未被消费的文件数据行入库任务。",
            }, "queued", True
        return {
            "success": True,
            "completed": True,
            "completion_pending": True,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
            "task_id": existing_task_id,
            "status": "STARTED" if processing.get("stage") == "row_importing" else "PENDING",
            "message": "文件业务行已在后台物化队列中。",
        }, "queued", True

    task_id = str(uuid4())
    materialization_queue = str(settings.FILE_ROW_MATERIALIZATION_QUEUE).strip()
    processing.update({
        "stage": "materialization_queued",
        "schema_ready": True,
        "rows_ready": False,
        "completion_pending": True,
        "materialization_task_id": task_id,
        "materialization_queued_at": time.time(),
        "materialization_queue": materialization_queue,
    })
    datasource.config = {
        **dict(datasource.config or {}),
        "excel_processing": processing,
        "ingestion_status": "rows_pending_materialization",
        "schema_recognition_acceptance_passed": False,
    }
    await db.flush()
    await db.commit()
    try:
        submitted = enqueue_file_row_materialization(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            task_id=task_id,
        )
    except RuntimeError as exc:
        processing["stage"] = "materialization_queued"
        processing["materialization_error"] = str(exc)[:500]
        datasource.config = {
            **dict(datasource.config or {}),
            "excel_processing": processing,
            "ingestion_status": "rows_pending_materialization",
            "schema_recognition_acceptance_passed": False,
        }
        await db.commit()
        return {
            "success": False,
            "completed": False,
            "completion_pending": True,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
            "task_id": task_id,
            "status": "UNAVAILABLE",
            "queue": materialization_queue,
            "retryable": True,
            "error": str(exc),
            "retry_suggestion": "任务队列恢复后可重试 materialize_file_rows；当前仅结构和样本可用。",
        }, "queue_unavailable", False
    return {
        "success": True,
        "completed": True,
        "completion_pending": True,
        "datasource_id": int(datasource_id),
        "project_id": int(project_id),
        "task_id": str(submitted["task_id"]),
        "status": str(submitted.get("status") or "PENDING"),
        "queue": str(submitted.get("queue") or ""),
        "message": "已提交后台全量文件数据行入库；会话不会等待完整文件导入。",
    }, "queued", True


async def adapter_resolve_file_import_admission(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """已退役（2026-10-14，S6）：文件行准入不再需要用户确认。

    保留函数只为**存量入口**（老的 HTTP 端点 / 老会话恢复路径）不至于 500：直接返回可执行
    说明，而不是继续走"提交用户选择 → 重新物化"那条已退役的流程。新流程是：合格行照常入库、
    问题行一律自动排除并在导入结果里如实报告（见 `datasource_row_materialization`）。
    """

    del db, payload, conversation, session_id
    return {
        "success": False,
        "completed": False,
        "retired": True,
        "error_code": "file_import_admission_retired",
        "error": (
            "文件行准入已不再需要用户确认（该能力已于 2026-10-14 退役）："
            "合格行照常入库、问题行由平台自动排除，并在导入结果里列出问题行数与样本。"
            "请改用「导入归一化工作簿」或「文件行物化」推进，不要提交准入选择。"
        ),
    }, "retired", False
async def _save_source_relationships(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
) -> Tuple[Dict[str, Any], str, bool]:
    """保存已通过受控样本核验的项目级源关系事实（独立 helper，供 manage_source_relationship 复用）。"""
    context_project_id = getattr(conversation, "project_id", None) if conversation else None
    requested_project_id = payload.get("project_id")
    if context_project_id not in (None, "") and requested_project_id not in (None, ""):
        if int(context_project_id) != int(requested_project_id):
            return {
                "success": False,
                "op": "save_source_relationships",
                "code": "project_context_mismatch",
                "error": (
                    f"项目上下文不一致: query.project_id={requested_project_id}, "
                    f"conversation.project_id={context_project_id}"
                ),
            }, "project_context_mismatch", False
    project_id = requested_project_id or context_project_id
    relationships = payload.get("relationships") or payload.get("source_relationships") or []
    if not project_id:
        return {
            "success": False,
            "op": "save_source_relationships",
            "error": "save_source_relationships 需要 project_id。",
        }, "missing_params", False
    if not isinstance(relationships, list) or not relationships:
        return {
            "success": False,
            "op": "save_source_relationships",
            "error": "save_source_relationships 需要至少一条显式关系两端。",
        }, "missing_params", False
    from services.tools.adapters.ontology.relations import (
        verify_explicit_relationship_candidates,
    )

    verification, _, _ = await verify_explicit_relationship_candidates(
        db,
        project_id=int(project_id),
        candidates=relationships,
        sample_size=max(20, min(int(payload.get("sample_size") or 200), 1000)),
    )
    verified = list(verification.get("verified_candidates") or [])
    submitted_by_endpoint = {
        (
            int(dict(item.get("source") or {}).get("datasource_id") or 0),
            str(dict(item.get("source") or {}).get("table_name") or "").strip(),
            str(dict(item.get("source") or {}).get("field_name") or "").strip(),
            int(dict(item.get("target") or {}).get("datasource_id") or 0),
            str(dict(item.get("target") or {}).get("table_name") or "").strip(),
            str(dict(item.get("target") or {}).get("field_name") or "").strip(),
        ): item
        for item in relationships
        if isinstance(item, dict)
    }
    verified_for_save = []
    for item in verified:
        source = dict(item.get("source") or {})
        target = dict(item.get("target") or {})
        endpoint = (
            int(source.get("datasource_id") or 0),
            str(source.get("table_name") or "").strip(),
            str(source.get("field_name") or "").strip(),
            int(target.get("datasource_id") or 0),
            str(target.get("table_name") or "").strip(),
            str(target.get("field_name") or "").strip(),
        )
        submitted = dict(submitted_by_endpoint.get(endpoint) or {})
        verified_for_save.append({
            **submitted,
            **item,
            "relationship_key": submitted.get("relationship_key"),
            "semantic_reason": submitted.get("semantic_reason") or submitted.get("reason") or item.get("reason"),
            "validation_evidence": item.get("relationship_evidence") or {},
        })
    if not verified_for_save:
        return {
            "success": False,
            "op": "save_source_relationships",
            "project_id": int(project_id),
            "saved_count": 0,
            "rejected_count": len(verification.get("rejected_candidates") or []),
            "rejections": list(verification.get("rejected_candidates") or []),
            "error": "没有关系两端通过受控样本核验，未写入项目源关系事实。",
        }, "verification_failed", False
    from services.source_relationship_facts import upsert_project_source_relationship_facts

    result = await upsert_project_source_relationship_facts(
        db,
        project_id=int(project_id),
        relationships=verified_for_save,
    )
    verification_rejections = list(verification.get("rejected_candidates") or [])
    if verification_rejections:
        result["rejections"] = [
            *verification_rejections,
            *list(result.get("rejections") or []),
        ]
        result["rejected_count"] = len(result["rejections"])
    result.update({"op": "save_source_relationships", "project_id": int(project_id)})
    status = "completed" if not result.get("rejected_count") else "partial"
    return result, status, bool(result.get("success"))


async def _reject_file_structure_plan(db: AsyncSession, *, payload: Dict[str, Any]):
    """文件型数据源不再接受结构方案写入（2026-09-13 收敛），返回拒绝结果或 None。

    只有**文件型**数据源被拦；关系型/API 数据源不受影响。平台内部写结构的调用方
    （模板接入流水线、结构语义材料）直接使用 ``adapter_analyze_structure``，不经本 op。
    """
    datasource_id = payload.get("datasource_id") or payload.get("data_source_id")
    if not datasource_id:
        return None
    from sqlalchemy import select

    from app.models import DataSource
    from services.datasource_types import FILE_SOURCE_TYPES

    datasource = (await db.execute(
        select(DataSource).where(DataSource.id == int(datasource_id))
    )).scalar_one_or_none()
    if datasource is None:
        return None
    if str(getattr(datasource, "type", "") or "").strip().lower() not in {
        str(item).lower() for item in FILE_SOURCE_TYPES
    }:
        return None
    return {
        "success": False,
        "completed": False,
        "error_code": "file_structure_plan_retired",
        "op": "analyze_structure",
        "datasource_id": int(datasource_id),
        "error": "文件型数据源按业务表接入。布局复杂时先整理文件，已有字段释义可以单独更新。",
        "retry_suggestion": "核对表头和数据起点，再将原件中的业务 Sheet 或工作区整理好的文件交给逐表导入工具。",
    }


async def _execute_canvas_composition(db, payload, conversation, *, preview):
    from services.canvas_composition_dataset import CanvasCompositionRequest, materialize_canvas_composition

    project_id = getattr(conversation, "project_id", None) or payload.get("project_id")
    try:
        if not project_id or (payload.get("project_id") and int(payload["project_id"]) != int(project_id)):
            raise ValueError("组合计划需要当前项目")
        request = CanvasCompositionRequest.validate_python(payload["canvas_composition"])
        expected = payload.get("expected_result")
        if not preview and not expected:
            raise ValueError("请先预览组合结果并提交 result_fingerprint")
        result = await materialize_canvas_composition(
            db, project_id=int(project_id), request=request,
            actor_id=getattr(conversation, "owner_user_id", None) or getattr(conversation, "user_id", None),
            preview=preview, expected_result=expected,
        )
    except ValueError as exc:
        return {"success": False, "error": str(exc)}, "validation_failed", False
    return {"success": True, **result}, "completed", True


async def adapter_preview_object_composition(db, *, payload, conversation=None, session_id=""):
    if "canvas_composition" in payload:
        return await _execute_canvas_composition(db, payload, conversation, preview=True)
    from services.object_composition import preview_composition
    return await preview_composition(db, payload, conversation)


async def adapter_apply_datasource_operations(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Run whitelisted datasource operations through one governed tool surface."""
    operation = str(payload.get("op") or payload.get("operation") or "").strip()
    if not operation:
        return {"success": False, "error": "缺少 op"}, "failed", False
    payload = {**payload, "op": operation}
    if operation == "analyze_structure":
        from services.ai_runtime.datasource_operation_contract import (
            analyze_structure_validation_error,
            validate_analyze_structure_payload,
        )

        layout_issues = validate_analyze_structure_payload(payload)
        if layout_issues:
            return {
                "success": False,
                "op": operation,
                "error": analyze_structure_validation_error(layout_issues),
            }, "validation_failed", False
        # 2026-09-13 收敛：文件型数据源的结构识别不再走本操作。
        # 实测（项目 114 conv_3d1f6657c4ad）：Agent 先按新链路调用检查原语与归一化导入，
        # 被无损门禁连拦三次后**立刻退回本操作**写 layout_plan——旧分支只要还在，就是
        # 「一次结构写入 208s + 反复回读」老路的逃生口。这里把它关掉并指回新链路；
        # 平台内部（模板接入流水线 / 结构语义材料）直接调 adapter_analyze_structure，
        # 不经本 op，因此不受影响；关系型/API 数据源识别照旧。
        file_guard = await _reject_file_structure_plan(db, payload=payload)
        if file_guard is not None:
            return file_guard, "retired_operation", False
        # 显式 analyze_structure 的语义就是「现在重读源结构」：与页面按钮
        # `/sources/{id}/recognize-structure` 里的 force_refresh=True 保持同一口径。
        # 否则 API 源新增字段（表数量不变）会永远命中 reuse_existing_analysis，
        # 同一个动作在页面与 Agent 工具两个入口行为不一致。
        payload = {**payload, "force_refresh": True}
    if operation == "save_source_relationships":
        return await _save_source_relationships(db, payload=payload, conversation=conversation)
    if operation == "materialize_object_composition":
        if "canvas_composition" in payload:
            return await _execute_canvas_composition(db, payload, conversation, preview=False)
        from services.object_composition import materialize
        return await materialize(db, {**payload, 'conversation_id': session_id or getattr(conversation,'conversation_id',None) or payload.get('conversation_id')}, conversation)
    if operation in {"start_joint_preparation", "retry_joint_preparation"}:
        from services.joint_preparation_commands import PreparationRequest, dry_run_redirect, retry_job, start_job, validation_failure

        try:
            project_id = _preparation_project(payload, conversation)
            if "dry_run" in payload and not isinstance(payload["dry_run"], bool):
                raise ValueError("dry_run 需要 JSON 布尔值 true 或 false。")
            if payload.get("dry_run") is True:
                return dry_run_redirect(operation, payload), "validation_failed", False
            if operation == "start_joint_preparation":
                request = PreparationRequest.model_validate({k: payload.get(k) for k in PreparationRequest.model_fields})
                actor = getattr(conversation, "owner_user_id", None) or getattr(conversation, "user_id", None)
                result = await start_job(db, project_id, actor, request)
            else:
                result = await retry_job(db, project_id, int(payload.get("joint_preparation_id") or 0))
        except ValueError as exc:
            return validation_failure(exc), "validation_failed", False
        return {"success": True, **{k: v for k, v in result.items() if k != "error" or not v}}, "completed", True
    if operation == "create_sql_dataset":
        return await _create_sql_dataset(db, payload=payload, conversation=conversation)
    if operation == "materialize_merge_dataset":
        return await _materialize_merge_dataset(db, payload=payload, conversation=conversation)
    dispatch = {
        "test_connection": adapter_test_connection,
        "analyze_structure": adapter_analyze_structure,
        # update_semantics 一度只在 schema 的 updates 参数描述里、却漏出 op 枚举，
        # 导致模型按描述调用被枚举挡下（conv_8d827fdae62a）。这里与枚举保持同源。
        "update_semantics": _update_datasource_semantics,
        "materialize_file_rows": adapter_materialize_file_rows,
    }
    if operation in dispatch:
        result, status, success = await dispatch[operation](
            db,
            payload=payload,
            conversation=conversation,
            session_id=session_id,
        )
        if isinstance(result, dict):
            result.setdefault("success", success)
            result.setdefault("op", operation)
        return result, status, success
    return {
        "success": False,
        "error": f"不支持的数据源操作: {operation}",
        "allowed_ops": sorted(dispatch),
    }, "failed", False


def _preparation_project(payload, conversation):
    project_id = getattr(conversation, "project_id", None) or payload.get("project_id")
    if not project_id or str(payload.get("project_id") or project_id) != str(project_id):
        raise ValueError("作业必须使用当前会话的项目")
    return int(project_id)


async def _create_sql_dataset(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
) -> Tuple[Dict[str, Any], str, bool]:
    """`create_sql_dataset`：把一条受控只读查询物化成项目内的可建模来源。

    真正的实现在 `services/sql_dataset_service.upsert_sql_dataset`（本适配器只做
    参数收口与结果信封）。为什么要它：源库不给建视图权限 / 跨表 join / 分片 union all /
    先 distinct 再建对象——这些形态过去只能回源库改结构（把平台契约缺口转嫁给用户）。
    """

    from services.sql_dataset_service import SqlDatasetError, upsert_sql_dataset

    conversation_project = getattr(conversation, "project_id", None)
    if conversation_project and payload.get("project_id") and str(payload["project_id"]) != str(conversation_project):
        return {"success": False, "error": "来源及结果必须属于当前会话项目。"}, "validation_failed", False
    project_id = conversation_project or payload.get("project_id")
    if not project_id:
        return {"success": False, "error": "需要 project_id。"}, "missing_params", False
    source_datasource_id = payload.get("source_datasource_id")
    if source_datasource_id in (None, ""):
        return {
            "success": False,
            "error": "create_sql_dataset 需要 source_datasource_id（在哪个数据源上执行查询）。",
        }, "missing_params", False
    plan = payload.get("instance_derivation")
    refresh_table = payload.get("refresh_from_table")
    if refresh_table:
        from services.derived_instance_dataset import refresh_joint_version

        if plan is not None or payload.get("sql"):
            return {"success": False, "error": "refresh_from_table 用于重新执行原联合抽取。新建成员表请移除 refresh_from_table，将父表名填在 instance_derivation.table_name，并用 dry_run=true 预览。"}, "validation_failed", False
        try:
            result = await refresh_joint_version(
                db, project_id=int(project_id), datasource_id=int(source_datasource_id), table_name=refresh_table,
                actor_id=getattr(conversation, "owner_user_id", None) or getattr(conversation, "user_id", None),
                preview=payload.get("dry_run") is True, expected_result=payload.get("expected_result"),
                issue_offset=int(payload.get("issue_offset") or 0),
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False
        return {"success": True, "stage": "previewed" if payload.get("dry_run") is True else "materialized",
                **result}, "completed", True
    if plan is not None:
        from services.derived_instance_dataset import upsert_instance_dataset

        try:
            result = await upsert_instance_dataset(
                db, project_id=int(project_id), source_datasource_id=int(source_datasource_id),
                name=str(payload.get("name") or "").strip(), plan=plan,
                key_fields=payload.get("key_fields") or [],
                actor_id=getattr(conversation, "owner_user_id", None) or getattr(conversation, "user_id", None),
                preview=payload.get("dry_run") is True,
                expected_result=payload.get("expected_result"), issue_offset=int(payload.get("issue_offset") or 0),
            )
        except ValueError as exc:
            from pydantic import ValidationError
            if isinstance(exc, ValidationError):
                issues = [{"path": list(item["loc"]), "message": item["msg"].removeprefix("Value error, ")}
                          for item in exc.errors(include_input=False, include_url=False)]
                return {"success": False, "error": issues[0]["message"], "fields": issues}, "validation_failed", False
            return {"success": False, "error": str(exc)}, "validation_failed", False
        if plan.get("kind") == "expand" and payload.get("dry_run") is True and result.get("result_fingerprint"):
            result["save_action"] = {"tool": "apply_datasource_operations", "arguments": {
                "op": "create_sql_dataset", "source_datasource_id": int(source_datasource_id),
                "name": payload["name"], "instance_derivation": plan, "key_fields": payload["key_fields"],
                "expected_result": result["result_fingerprint"], "dry_run": False}}
        return {"success": True, "stage": "previewed" if payload.get("dry_run") is True else "materialized",
                "mapping_changes": 0, **result}, "completed", True
    try:
        result = await upsert_sql_dataset(
            db,
            project_id=int(project_id),
            source_datasource_id=int(source_datasource_id),
            name=str(payload.get("name") or "").strip(),
            sql=str(payload.get("sql") or ""),
            key_fields=payload.get("key_fields") or [],
            row_limit=payload.get("row_limit"),
            actor_id=getattr(conversation, "user_id", None) if conversation else None,
        )
    except SqlDatasetError as exc:
        # 只读边界/参数问题：原样回报给模型，让它改查询或换数据集名，而不是重试同一句
        return {
            "success": False,
            "op": "create_sql_dataset",
            "error": str(exc),
            "hint": "只允许单条 SELECT/WITH（禁分号、禁注释、禁写操作/DDL）；换名会新建数据集，同名是刷新。",
        }, "validation_failed", False
    except Exception as exc:  # 源库/连接错误：如实带出，不做兜底编造
        return {
            "success": False,
            "op": "create_sql_dataset",
            "error": f"创建 SQL 数据集失败：{exc}",
        }, "failed", False
    return {
        "success": True,
        "op": "create_sql_dataset",
        "datasource_id": result["datasource_id"],
        "datasource_name": result["datasource_name"],
        "table_name": result["table_name"],
        "table_ref": result["table_ref"],
        "dataset_name": result["dataset_name"],
        "row_count": result["row_count"],
        "columns": result["columns"],
        "key_fields": result["key_fields"],
        "data_revision_id": result["data_revision_id"],
        "source_datasource_id": result["source_datasource_id"],
        "next_step": (
            "该来源与表/视图完全一样：可以直接用它建模（fetch_schemas / upsert_ontology_entities），"
            "身份规则按 key_fields 或 __datagov_row_key 声明。"
        ),
    }, "completed", True


def _single_table_identity_from_merge(
    *,
    class_name: str,
    datasource_id: int,
    table_name: str,
    key_fields: "list[str]",
) -> Dict[str, Any]:
    """把跨表身份改写成的**单表身份规则**（指向刚物化出来的数据集）。

    表达式沿用平台口径：单键 → `{namespace}_<Class>:<表>.<字段>`；
    多键 → `hash_v1(<Class>:<表>.<键1>,<表>.<键2>)`（版本化哈希，不用分隔符拼接）。
    """

    fields = [str(item).strip() for item in (key_fields or []) if str(item).strip()]
    name = str(class_name or "").strip() or "Entity"
    if len(fields) == 1:
        expression = f"{{namespace}}_{name}:{{{table_name}.{fields[0]}}}"
    else:
        parts = ",".join(f"{{{table_name}.{field}}}" for field in fields)
        expression = f"hash_v1({name}:{parts})"
    return {
        "strategy": "single_table",
        "datasource_id": int(datasource_id),
        "primary_source_table": table_name,
        "source_key_fields": fields,
        "id_expression": expression,
    }


async def _materialize_merge_dataset(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
) -> Tuple[Dict[str, Any], str, bool]:
    """`materialize_merge_dataset`：把 `multi_table_merge` 身份**一键物化成可建模数据集**（目标 ④）。

    为什么要这个 op：跨表身份过去只有"声明"没有"执行"（`source_key_mappings` 没有 join 条件，
    执行层只拿得到当前这一行）→ 现在是明确阻断。物化成数据集后，身份回到"单表 + 行键"这条
    已真机验证的路径。两条路线由 `build_merge_spec_from_identity_rule` 自动判定：
    同源 → 在源库直接 join（SQL 数据集）；跨源 → 平台侧读多源按本地键匹配。
    """

    from services.sql_dataset_service import (
        SqlDatasetError,
        build_merge_spec_from_identity_rule,
        materialize_cross_source_merge,
        upsert_sql_dataset,
    )

    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    if not project_id:
        return {"success": False, "error": "需要 project_id。"}, "missing_params", False
    name = str(payload.get("name") or "").strip()
    if not name:
        return {
            "success": False,
            "error": "materialize_merge_dataset 需要 name（数据集名，同名即刷新）。",
        }, "missing_params", False

    identity_rule = payload.get("identity_rule")
    if not isinstance(identity_rule, dict) or not identity_rule:
        # 也允许直接给对象键，由平台读出该对象的身份规则（AI 更常只知道"哪个对象"）
        entity_key = str(payload.get("entity_key") or "").strip()
        ontology_id = payload.get("ontology_id")
        if not entity_key or not ontology_id:
            return {
                "success": False,
                "error": "需要 identity_rule，或 entity_key + ontology_id（由平台读出该对象的身份规则）。",
            }, "missing_params", False
        from app.models import OntologyEntity

        entity = (
            await db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.ontology_id == int(ontology_id),
                    OntologyEntity.entity_key == entity_key,
                )
            )
        ).scalars().first()
        if entity is None:
            return {
                "success": False,
                "error": f"对象 {entity_key} 不存在于本体 {ontology_id}。",
            }, "not_found", False
        for ref in entity.source_refs or []:
            rule = ref.get("identity_rule") if isinstance(ref, dict) else None
            if isinstance(rule, dict) and rule:
                identity_rule = rule
                break
        if not isinstance(identity_rule, dict) or not identity_rule:
            return {
                "success": False,
                "error": f"对象 {entity_key} 还没有身份规则，先声明身份再物化。",
            }, "not_found", False

    try:
        spec = build_merge_spec_from_identity_rule(identity_rule)
        key_fields = payload.get("key_fields") or None
        # 只有当那个源**能执行 SQL**（在线关系型）时才能走"源库直接 join"；
        # staging 数据集宿主与文件型源都跑不了 SQL → 一律走平台侧读行合并。
        from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

        route = spec["route"]
        if route == "single_source_sql":
            # 注意：本仓库的 `db.get()` 对缺失主键会抛 404（不是返回 None），这里要的是
            # "查不到就按在线源处理"，所以用 select 查询。
            primary_source = (
                await db.execute(
                    select(DataSource).where(
                        DataSource.id == int(spec["primary"]["datasource_id"])
                    )
                )
            ).scalars().first()
            primary_type = (
                str(getattr(primary_source, "type", "") or "").strip().lower()
            )
            if primary_type in LOCAL_STRUCTURED_SOURCE_TYPES:
                route = "platform_materialize"
        if route == "single_source_sql":
            result = await upsert_sql_dataset(
                db,
                project_id=int(project_id),
                source_datasource_id=int(spec["primary"]["datasource_id"]),
                name=name,
                sql=spec["sql"],
                key_fields=key_fields or list(spec["primary"]["key_fields"]),
                row_limit=payload.get("row_limit"),
                actor_id=getattr(conversation, "user_id", None) if conversation else None,
            )
        else:
            result = await materialize_cross_source_merge(
                db,
                project_id=int(project_id),
                name=name,
                identity_rule=identity_rule,
                row_limit=payload.get("row_limit"),
                actor_id=getattr(conversation, "user_id", None) if conversation else None,
                key_fields=key_fields,
            )
        await db.commit()
    except SqlDatasetError as exc:
        return {
            "success": False,
            "op": "materialize_merge_dataset",
            "error": str(exc),
        }, "validation_failed", False
    except Exception as exc:
        return {
            "success": False,
            "op": "materialize_merge_dataset",
            "error": f"多表合一物化失败：{exc}",
        }, "failed", False

    # 物化完成后，可选**顺手把对象身份改写成单表规则**（指向刚建好的数据集）——
    # 这样"跨表身份"从声明到可执行只差一次调用。改身份必须与受影响的关系端点同批提交，
    # 平台会整批校验：若对象有关系端点仍指向旧表达式，写入会被拒并返回 next_required_op 指引，
    # 这里**原样回报**，不做兜底拼装。
    rewrite: Dict[str, Any] | None = None
    if bool(payload.get("rewrite_identity")):
        entity_key = str(payload.get("entity_key") or "").strip()
        ontology_id = payload.get("ontology_id")
        if not entity_key or not ontology_id:
            rewrite = {
                "success": False,
                "reason": "rewrite_identity 需要 entity_key + ontology_id（要知道改哪个对象）",
            }
        else:
            from services.tools.adapters.ontology import adapter_upsert_ontology_entities

            rule = _single_table_identity_from_merge(
                class_name=str(payload.get("class_name") or entity_key),
                datasource_id=int(result["datasource_id"]),
                table_name=str(result["table_name"]),
                key_fields=list(result["key_fields"]),
            )
            write_payload = {
                "project_id": int(project_id),
                "ontology_id": int(ontology_id),
                "entities": [
                    {
                        "entity_key": entity_key,
                        "identity_rule": rule,
                        "source_refs": [
                            {
                                "datasource_id": int(result["datasource_id"]),
                                "table_name": str(result["table_name"]),
                            }
                        ],
                    }
                ],
                "relationships": payload.get("relationships") or [],
            }
            write_result, write_status, write_ok = await adapter_upsert_ontology_entities(
                db,
                payload=write_payload,
                conversation=conversation,
            )
            rewrite = {
                "success": bool(write_ok),
                "status": write_status,
                "identity_rule": rule,
                "detail": write_result,
            }
            if not write_ok and isinstance(write_result, dict):
                # 平台的原子批量指引（next_required_op / relationship_ops）要带给模型
                for key in ("next_required_op", "suggested_tool", "affected_relationship_keys"):
                    if key in write_result:
                        rewrite[key] = write_result[key]

    return {
        "success": True,
        "op": "materialize_merge_dataset",
        "route": route,
        "datasource_id": result["datasource_id"],
        "table_name": result["table_name"],
        "dataset_name": result["dataset_name"],
        "row_count": result["row_count"],
        "columns": result["columns"],
        "key_fields": result["key_fields"],
        "data_revision_id": result["data_revision_id"],
        "unmatched_primary_rows": result.get("unmatched_primary_rows"),
        "identity_rewrite": rewrite,
        "next_step": (
            "数据集已就绪：把对象身份改成单表规则（primary_source_table=该数据集表、"
            "source_key_fields=key_fields、id_expression 引用该表字段），即可走已验证的单表行键路径。"
            if rewrite is None
            else (
                "身份已改写为单表规则，可直接映射/发布。"
                if rewrite.get("success")
                else "物化成功，但身份改写被平台拒绝（多为关系端点需同批提交）——按 detail 里的指引提交一次原子批量操作。"
            )
        ),
    }, "completed", True


async def adapter_manage_source_relationship(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """源关系增删改：save 复用受控核验，delete/update 直接落库。"""
    op = str(payload.get("op") or "").strip()
    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    if not project_id:
        return {"success": False, "error": "需要 project_id。"}, "missing_params", False
    if op == "save":
        return await _save_source_relationships(db, payload=payload, conversation=conversation)
    source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
    target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
    if op == "delete":
        if not source or not target:
            return {"success": False, "error": "delete 需要 source 和 target 端点。"}, "missing_params", False
        from services.source_relationship_facts import delete_project_source_relationship_fact

        try:
            result = await delete_project_source_relationship_fact(
                db, project_id=int(project_id), source=source, target=target
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False
        result.update({"op": op, "project_id": int(project_id)})
        return result, "completed", bool(result.get("success"))
    if op == "update":
        if not source or not target:
            return {"success": False, "error": "update 需要 source 和 target 端点。"}, "missing_params", False
        from services.source_relationship_facts import update_project_source_relationship_fact

        try:
            result = await update_project_source_relationship_fact(
                db,
                project_id=int(project_id),
                source=source,
                target=target,
                semantic_reason=payload.get("semantic_reason"),
                new_source=payload.get("new_source"),
                new_target=payload.get("new_target"),
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False
        result.update({"op": op, "project_id": int(project_id)})
        return result, "completed", bool(result.get("success"))
    return {"success": False, "error": f"不支持的 op: {op}"}, "failed", False


async def _published_release_impacts_for_table(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
) -> list[dict[str, Any]]:
    """该表被哪些**已发布**的发布候选引用（`source_schema_refs` 里 datasource_id + table_name 命中）。

    用途：改身份（`set_primary_key`）时如实回给 Agent/用户——已发布版本的身份规则会与当前 Schema
    不一致，可能需要重新发布/同步。**只回事实，不做门禁**（门禁/确认机器已按拍板退役）。
    """
    target_table = str(table_name or "").strip()
    if not target_table:
        return []
    from app.models.ontology_release_candidate import OntologyReleaseCandidate

    candidates = (
        await db.execute(
            select(OntologyReleaseCandidate).where(
                OntologyReleaseCandidate.project_id == int(project_id),
                OntologyReleaseCandidate.status == "published",
            )
        )
    ).scalars().all()
    impacts: list[dict[str, Any]] = []
    for candidate in candidates:
        for ref in (candidate.source_schema_refs or []):
            if not isinstance(ref, dict):
                continue
            if int(ref.get("datasource_id") or 0) != int(datasource_id):
                continue
            if str(ref.get("table_name") or "").strip() != target_table:
                continue
            impacts.append({
                "candidate_id": candidate.id,
                "candidate_no": candidate.candidate_no,
                "version": candidate.version,
                "ontology_id": candidate.ontology_id,
                "status": candidate.status,
            })
            break
    return impacts


async def adapter_manage_source_field(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """字段级编辑：correct_type / set_comment / set_display_name / set_semantic_description / set_primary_key / update_semantics。"""
    op = str(payload.get("op") or "").strip()
    if op == "correct_type":
        return await _correct_file_field_type(db, payload=payload, conversation=conversation, session_id=session_id)
    if op == "update_semantics":
        # 批量定点语义修正：没有单一 table_name/field_name，必须走在这个守卫之前，
        # 否则会被下面的「需要 table_name 和 field_name」挡成 missing_params。
        return await _update_datasource_semantics(
            db, payload=payload, conversation=conversation, session_id=session_id
        )
    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    datasource_id = payload.get("datasource_id")
    table_name = str(payload.get("table_name") or "").strip()
    field_name = str(payload.get("field_name") or "").strip()
    # `set_primary_key` 不需要 `field_name`（它写的是"表 + 主键字段列表"）——TOOL.md 也是这么写的；
    # 原先的守卫强制要求 field_name，模型严格照文档组织参数会撞 missing_params
    # （2026-10-15 真机：P1-A 身份补齐时模型 19 次调用都多塞了一个 schema 里没声明的 field_name）。
    requires_field_name = op != "set_primary_key"
    required_ok = bool(project_id and datasource_id and table_name) and (
        bool(field_name) if requires_field_name else True
    )
    if not required_ok:
        if requires_field_name:
            return {"success": False, "error": "需要 project_id、datasource_id、table_name 和 field_name。"}, "missing_params", False
        return {"success": False, "error": "需要 project_id、datasource_id 和 table_name。"}, "missing_params", False
    if op == "set_value_binding":
        from services.field_value_binding_service import set_field_value_binding
        try:
            result = await set_field_value_binding(
                db, project_id=int(project_id), datasource_id=int(datasource_id),
                table_ref=table_name, field_name=field_name,
                key_path=payload.get("key_path") or "", key_priority=payload.get("key_priority"),
                clear=payload.get("clear") is True,
            )
            await db.commit()
        except (LookupError, ValueError) as exc:
            return {"success": False, "error": str(exc)}, "invalid_params", False
        return {"success": True, "op": op, **result}, "completed", True
    if op in {"add_field", "remove_field"}:
        from services.file_table_curation import (
            add_file_table_column,
            find_file_table_schema,
            load_curatable_datasource,
            remove_file_table_column,
        )

        try:
            datasource = await load_curatable_datasource(
                db, project_id=int(project_id), datasource_id=int(datasource_id),
                allowed_types=LOCAL_STRUCTURED_SOURCE_TYPES,
            )
            schema = await find_file_table_schema(db, datasource=datasource, table_name=table_name)
            if schema is None:
                return {"success": False, "error": f"数据源 {datasource_id} 中不存在表 {table_name}。"}, "table_not_found", False
            if op == "add_field":
                result = await add_file_table_column(
                    db,
                    datasource=datasource,
                    schema=schema,
                    column_name=field_name,
                    data_type=payload.get("data_type") or payload.get("family") or "string",
                    display_name=payload.get("display_name"),
                    semantic_description=payload.get("semantic_description"),
                    comment=payload.get("comment"),
                    nullable=payload.get("nullable") is not False,
                    default_value=payload.get("default_value"),
                )
            else:
                result = await remove_file_table_column(
                    db,
                    datasource=datasource,
                    schema=schema,
                    column_name=field_name,
                    reason=payload.get("reason"),
                )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False
        await db.commit()
        return {"success": True, "op": op, **result}, "completed", True
    if op == "set_primary_key":
        from services.file_table_curation import (
            find_file_table_schema,
            load_curatable_datasource,
            update_file_table_primary_key,
        )

        try:
            datasource = await load_curatable_datasource(
                db, project_id=int(project_id), datasource_id=int(datasource_id),
                allowed_types=LOCAL_STRUCTURED_SOURCE_TYPES,
            )
            schema = await find_file_table_schema(db, datasource=datasource, table_name=table_name)
            if schema is None:
                return {"success": False, "error": f"数据源 {datasource_id} 中不存在表 {table_name}。"}, "table_not_found", False
            result = await update_file_table_primary_key(
                db, datasource=datasource, schema=schema,
                primary_key_fields=list(payload.get("primary_key_fields") or []),
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False
        await db.commit()
        payload_out: Dict[str, Any] = {"success": True, "op": op, **result}
        # 如实回"这张表在哪些已发布候选里"（2026-10-15 真机：一次给 19 张表补身份，
        # 其中 17 张已在 published 候选里，而模型没有任何信号提示它——**平台不拦，但必须告知**）。
        try:
            impacts = await _published_release_impacts_for_table(
                db,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_name=str(table_name or ""),
            )
        except Exception as exc:  # noqa: BLE001 - 附加信号，失败不影响已完成的写入
            logger.warning("published release impact lookup failed: %s", str(exc)[:200])
            impacts = []
        if impacts:
            payload_out["published_release_impacts"] = impacts
            payload_out["warning"] = (
                f"该表出现在 {len(impacts)} 个**已发布**候选里（candidate_no="
                + "、".join(str(item.get("candidate_no")) for item in impacts)
                + "）：改身份会让已发布版本的身份规则与当前 Schema 不一致，可能需要重新发布/同步。"
                "**必须把这条如实告诉用户并取得同意**；平台不会替你拦下这次写入。"
            )
        return payload_out, "completed", True
    # set_comment / set_display_name / set_semantic_description：复用语义修正（文件型/关系型均可）。
    column_patch: Dict[str, Any] = {"field_name": field_name}
    if op == "set_comment" and payload.get("comment") is not None:
        column_patch["comment"] = payload.get("comment")
    elif op == "set_display_name" and payload.get("display_name") is not None:
        column_patch["display_name"] = payload.get("display_name")
    elif op == "set_semantic_description" and payload.get("semantic_description") is not None:
        column_patch["semantic_description"] = payload.get("semantic_description")
    else:
        return {"success": False, "error": f"{op} 需要对应字段值。"}, "missing_params", False
    return await _update_datasource_semantics(
        db,
        payload={
            "project_id": int(project_id),
            "datasource_id": int(datasource_id),
            "updates": [{"table_name": table_name, "columns": [column_patch]}],
        },
        conversation=conversation,
        session_id=session_id,
    )


async def adapter_manage_source_table(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """表级编辑：remove_table / set_comment。"""
    op = str(payload.get("op") or "").strip()
    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    datasource_id = payload.get("datasource_id")
    table_name = str(payload.get("table_name") or "").strip()
    if not (project_id and datasource_id and table_name):
        return {"success": False, "error": "需要 project_id、datasource_id 和 table_name。"}, "missing_params", False
    if op in {"remove_table", "set_comment"}:
        table_rows = (
            await db.execute(
                select(TableSchema.table_name).where(
                    TableSchema.data_source_id == int(datasource_id)
                )
            )
        ).scalars().all()
        available = sorted({str(name).strip() for name in table_rows if str(name or "").strip()})
        if table_name not in available:
            import difflib

            suggestions = difflib.get_close_matches(table_name, available, n=5, cutoff=0.3)
            return {
                "success": False,
                "error": (
                    f"数据源 {datasource_id} 中不存在表 {table_name}；"
                    f"可用表：{', '.join(available[:30])}"
                ),
                "table_not_found": True,
                "requested_table_name": table_name,
                "available_table_names": available,
                "did_you_mean": suggestions,
                "next_action": "请用 fetch_schemas 返回的物理 table_name 精确重试，不要用中文业务名或 ID 代替表名。",
            }, "table_not_found", False
    if op == "remove_table":
        from services.file_table_curation import (
            find_file_table_schema,
            load_curatable_datasource,
            remove_file_table,
        )

        try:
            datasource = await load_curatable_datasource(
                db, project_id=int(project_id), datasource_id=int(datasource_id),
                allowed_types=LOCAL_STRUCTURED_SOURCE_TYPES,
            )
            schema = await find_file_table_schema(db, datasource=datasource, table_name=table_name)
            if schema is None:
                return {"success": False, "error": f"数据源 {datasource_id} 中不存在表 {table_name}。"}, "table_not_found", False
            result = await remove_file_table(
                db, datasource=datasource, schema=schema, reason=payload.get("reason")
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False
        await db.commit()
        return {"success": True, "op": op, **result}, "completed", True
    if op == "set_comment":
        return await _update_datasource_semantics(
            db,
            payload={
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
                "updates": [{"table_name": table_name, "table_comment": payload.get("table_comment") or payload.get("table_display_name")}],
            },
            conversation=conversation,
            session_id=session_id,
        )
    return {"success": False, "error": f"不支持的 op: {op}"}, "failed", False


async def adapter_manage_datasource(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """数据源级：register_file / register_relational / rename / update_settings / delete。

    2026-10-15（S3）：`register_staging`（把抽取结果内联写进"托管容器"）已退役——它建出来的源
    没有源文件，说不清数据从哪来；内容生产统一走「三行表头模板文件 → 导入归一化工作簿」。
    """
    op = str(payload.get("op") or "").strip()
    if op == "register_file":
        explicit = payload.get("_explicit_tool_arg_keys")
        if isinstance(explicit, list):
            payload = dict(payload)
            for key in ("datasource_id", "data_source_id"):
                if key not in explicit:
                    payload.pop(key, None)
        # register_file 同时覆盖「工作区文件」与「附件文件」两条登记链路：
        # - 工作区相对路径（uploads/xxx、outputs/xxx，Agent 看到的就是这个）：走工作区登记，
        #   config 里记的是工作区相对路径，后续 inspect_sql_dump/import_sql_dump 与结构识别
        #   按路径就能匹配到这条数据源。f6f689a4 把数据源操作迁到本工具时漏接了这条分支，
        #   留下 register_workspace_file 成为孤儿路由（test_analyze_source_structure_adapter
        #   里的路由用例一直是红的）。
        # - file_id / object_key / attachment_id / 存储相对路径：走附件登记链路。
        workspace_file_path = (
            str(payload.get("file_path") or "").strip().replace("\\", "/").lstrip("/")
        )
        if workspace_file_path.startswith(("uploads/", "outputs/")):
            from services.tools.adapters.workspace import adapter_register_workspace_file

            result, status, success = await adapter_register_workspace_file(
                db,
                payload=payload,
                conversation=conversation,
                session_id=session_id,
            )
            if isinstance(result, dict):
                result.setdefault("success", success)
                # 结果里的 op 保持历史标签 register_workspace_file（旧契约与测试都按它判定），
                # 同时把模型请求的 op 也带上，便于排查。
                result.setdefault("op", "register_workspace_file")
                result.setdefault("requested_op", op)
            return result, status, success
        from services.tools.adapters.attachment import adapter_register_file

        result, status, success = await adapter_register_file(db, payload=payload, conversation=conversation, session_id=session_id)
        if isinstance(result, dict):
            result.setdefault("success", success)
            result.setdefault("op", op)
        return result, status, success
    if op == "register_relational":
        return await adapter_create_relational_datasource(db, payload=payload, conversation=conversation, session_id=session_id)
    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    if not project_id:
        return {"success": False, "error": "需要 project_id。"}, "missing_params", False
    if op == "update_settings":
        datasource_id = payload.get("datasource_id")
        if not datasource_id:
            return {"success": False, "error": "update_settings 需要 datasource_id。"}, "missing_params", False
        if payload.get("description") is None and payload.get("tags") is None:
            return {
                "success": False,
                "error": "update_settings 至少需要提供 description 或 tags 之一。",
            }, "missing_params", False
        datasource = (
            await db.execute(
                select(DataSource).where(
                    DataSource.id == int(datasource_id),
                    DataSource.project_id == int(project_id),
                )
            )
        ).scalar_one_or_none()
        if datasource is None:
            return {"success": False, "error": f"数据源 {datasource_id} 不存在或不属于当前项目。"}, "datasource_not_found", False
        config = dict(datasource.config or {})
        changed: list[str] = []
        if payload.get("description") is not None:
            config["description"] = str(payload["description"]).strip()
            changed.append("description")
        if payload.get("tags") is not None:
            config["tags"] = [str(item) for item in payload.get("tags") or []]
            changed.append("tags")
        datasource.config = config
        await db.commit()
        return {
            "success": True,
            "op": op,
            "datasource_id": int(datasource_id),
            "datasource_type": datasource.type,
            "updated": changed,
        }, "completed", True
    if op == "rename":
        datasource_id = payload.get("datasource_id")
        if not datasource_id:
            return {"success": False, "error": "rename 需要 datasource_id。"}, "missing_params", False
        datasource = (
            await db.execute(
                select(DataSource).where(
                    DataSource.id == int(datasource_id),
                    DataSource.project_id == int(project_id),
                )
            )
        ).scalar_one_or_none()
        if datasource is None:
            return {"success": False, "error": f"数据源 {datasource_id} 不存在或不属于当前项目。"}, "datasource_not_found", False
        if payload.get("name") is not None:
            datasource.name = str(payload["name"]).strip()
        if payload.get("description") is not None:
            config = dict(datasource.config or {})
            config["description"] = str(payload["description"]).strip()
            datasource.config = config
        if payload.get("tags") is not None:
            config = dict(datasource.config or {})
            config["tags"] = [str(item) for item in payload.get("tags") or []]
            datasource.config = config
        await db.commit()
        return {"success": True, "op": op, "datasource_id": int(datasource_id)}, "completed", True
    if op == "delete":
        datasource_ids = payload.get("datasource_ids")
        if not isinstance(datasource_ids, list) or not datasource_ids:
            return {"success": False, "error": "delete 需要非空 datasource_ids 数组。"}, "missing_params", False
        from services.ontology_modeling_scope import OntologyModelingScopeService
        from services.datasource_catalog import acquire_datasource_catalog_lock, reconcile_project_duplicate_visibility
        from services.datasource_purge import purge_datasource_dependents

        scope_service = OntologyModelingScopeService(db)
        await acquire_datasource_catalog_lock(db, int(project_id))
        await scope_service.get_state(int(project_id), for_update=True)
        previous_scope = await scope_service.resolve_project(int(project_id))
        targets: list[DataSource] = []
        for datasource_id in dict.fromkeys(int(item) for item in datasource_ids):
            datasource = (
                await db.execute(
                    select(DataSource).where(
                        DataSource.id == int(datasource_id),
                        DataSource.project_id == int(project_id),
                    )
                )
            ).scalar_one_or_none()
            if datasource is None:
                continue
            targets.append(datasource)
        dependents_cleanup: dict[str, Any] = {}
        if targets:
            # 与 HTTP 批删共用清理：整批父行仍在时判定共享原件，避免 SET NULL 后丢失来源。
            dependents_cleanup = await purge_datasource_dependents(
                db,
                project_id=int(project_id),
                datasource_ids=[int(item.id) for item in targets],
                user_id=getattr(conversation, "user_id", None),
                purge_files=bool(payload.get("purge_files", True)),
            )
        deleted = 0
        for datasource in targets:
            await db.delete(datasource)
            deleted += 1
        await db.flush()
        if deleted:
            await reconcile_project_duplicate_visibility(db, project_id=int(project_id))
            await scope_service.record_inventory_change(
                project_id=int(project_id),
                previous_scope_hash=previous_scope.scope_hash,
                reason="datasource_deleted",
                user_id=getattr(conversation, "user_id", None),
                details={"datasource_ids": [int(i) for i in datasource_ids]},
            )
        await db.commit()
        return {
            "success": True,
            "op": op,
            "deleted": deleted,
            "dependents_cleanup": dependents_cleanup,
        }, "completed", True
    return {"success": False, "error": f"不支持的 op: {op}"}, "failed", False


def _active_row_condition() -> Any:
    """Row-state filter shared by source-data repair operations."""
    return or_(DatasourceRow.row_state.is_(None), DatasourceRow.row_state != "deleted")


async def _resolve_active_source_rows(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    row_keys: List[str],
    row_indices: List[int],
) -> List[DatasourceRow]:
    """Resolve persisted active file rows by row_key or row_index."""
    query = select(DatasourceRow).where(
        DatasourceRow.datasource_id == int(datasource_id),
        DatasourceRow.table_name == table_name,
        _active_row_condition(),
    )
    if row_keys:
        query = query.where(DatasourceRow.row_key.in_(row_keys))
    else:
        query = query.where(DatasourceRow.row_index.in_([int(i) for i in row_indices]))
    query = query.order_by(DatasourceRow.row_index, DatasourceRow.id).execution_options(populate_existing=True)
    return (await db.execute(query)).scalars().all()


async def adapter_manage_source_data(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """删除或修正文件型数据源中的脏数据行（治本：改数据，不打标记）。

    只做**行级维护**（追加/删除/修正/清空）。数据集级落地与换版（脚本产物、AI 造数、
    外部取数结果成为数据源或整表替换）不走本工具：那条路径统一是「三行表头模板文件 →
    导入归一化工作簿」（`import_normalized_workbook`），以便源文件绑定、行级依据与
    问题行自动处置一起落账。2026-10-15 起本工具不再提供 `import_rows`（用户拍板 A）。
    """
    op = str(payload.get("op") or payload.get("operation") or "").strip()
    if op not in {"insert_rows", "delete_rows", "update_rows", "clear_rows"}:
        return {
            "success": False,
            "error": "op 必须是 insert_rows、delete_rows、update_rows 或 clear_rows。",
            "allowed_ops": ["insert_rows", "delete_rows", "update_rows", "clear_rows"],
        }, "invalid_params", False
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    datasource_id = payload.get("datasource_id")
    table_name = str(payload.get("table_name") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    if not project_id or not datasource_id or not table_name:
        return {
            "success": False,
            "error": "缺少 project_id / datasource_id / table_name。",
        }, "missing_params", False
    if not reason:
        return {
            "success": False,
            "error": "修复源数据必须提供 reason 以写入审计留痕。",
        }, "missing_params", False

    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        return {
            "success": False,
            "error": "数据源不存在或不属于当前项目。",
        }, "not_found", False

    datasource_type = str(datasource.type or "").strip().lower()
    online_structured_types = {
        str(item).strip().lower()
        for item in (DATABASE_SOURCE_TYPES | API_SOURCE_TYPES)
    }
    if datasource_type in online_structured_types:
        # 关系型/在线数据源只保存元数据、Schema 与受控采样，不持久化全量业务行，
        # 因此无法在平台内增删改单行；只有托管结构化数据源（文件型 / staging）逐行落库可编辑。
        return {
            "success": False,
            "error_code": "source_data_not_row_editable",
            "error": (
                "该数据源为关系型/在线数据源，平台只保存元数据、Schema 与受控采样，"
                "不持久化全量业务行，无法编辑行数据。"
                "仅托管结构化数据源（文件型 Excel/CSV/JSON/Parquet，以及 staging）支持行级编辑。"
            ),
            "datasource_id": int(datasource_id),
            "datasource_type": datasource_type,
        }, "unsupported_source_type", False

    from hashlib import sha256

    from app.exceptions import NotFoundException
    from sqlalchemy.exc import IntegrityError
    from services.managed_file_data_service import (
        ManagedDataConflict,
        ManagedDataIdempotencyConflict,
        ManagedFileDataService,
    )

    project_id, datasource_id = int(project_id), int(datasource_id)
    raw_actor = payload.get('current_user_id') or getattr(conversation, 'user_id', None) or getattr(conversation, 'owner_user_id', None)
    actor_id = int(raw_actor) if raw_actor is not None else None
    request_fields = {
        "insert_rows": ("rows",), "delete_rows": ("row_keys", "row_indices"),
        "update_rows": ("updates",), "clear_rows": (),
    }
    request = {key: payload[key] for key in (*request_fields[op], 'expected_data_revision') if payload.get(key) is not None}
    explicit_key = payload.get("idempotency_key")
    if explicit_key is not None and (not isinstance(explicit_key, str) or not explicit_key.strip() or len(explicit_key) > 128):
        return {"success": False, "error": "idempotency_key 必须是 1 至 128 字符的非空字符串。"}, "invalid_params", False
    if explicit_key is not None:
        request_key = f"explicit:{explicit_key.strip()}"
    elif payload.get("execution_id"):
        identity = [payload.get("conversation_id") or session_id, payload["execution_id"], op, reason, request]
        request_key = "execution:" + sha256(json.dumps(
            identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
        ).encode("utf-8")).hexdigest()
    else:
        request_key = f"invocation:{uuid4().hex}"

    async def prepare(schema: TableSchema) -> tuple[list[Mapping[str, Any]], dict[str, Any]]:
        return await _prepare_source_data_operations(
            db, datasource_id=datasource_id, table_name=table_name, op=op, request=request, schema=schema,
        )

    try:
        receipt = await ManagedFileDataService(db).apply_tool_batch(
            project_id=project_id, datasource_id=datasource_id, table_name=table_name,
            actor_id=actor_id, operation=op, reason=reason, request=request, request_key=request_key, prepare=prepare,
        )
    except NotFoundException:
        return {"success": False, "error": f"表 {table_name} 或数据源不存在。"}, "not_found", False
    except ManagedDataIdempotencyConflict as exc:
        return {"success": False, "error_code": "idempotency_conflict", "error": str(exc)}, "idempotency_conflict", False
    except ManagedDataConflict as exc:
        return {"success": False, "error": str(exc), "current": exc.current}, "conflict", False
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        return {"success": False, "error": "存在身份键冲突的行，整批未写入。"}, "conflict", False
    except (ValueError, TypeError) as exc:
        return {"success": False, "error": str(exc)}, "validation_failed", False
    if receipt.get("success", True) is False:
        return receipt, receipt.pop("status"), False
    return {
        "success": True,
        "op": op,
        "datasource_id": datasource_id,
        "table_name": table_name,
        "reason": reason,
        "business_refresh_events": ["source_data_updated", "data_access_refreshed"],
        **receipt,
    }, "completed", True


async def _prepare_source_data_operations(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    op: str,
    request: Mapping[str, Any],
    schema: TableSchema,
) -> tuple[list[Mapping[str, Any]], dict[str, Any]]:
    from services.managed_file_data_service import validate_row_values
    from services.typed_values import decode_persisted_row

    if op == "clear_rows":
        # 托管写入服务在共享锁内读取全部活动行，调用方无需传行列表。
        return [], {}
    if op == "insert_rows":
        rows = request.get("rows") or []
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
            return [], {"success": False, "status": "missing_params", "error": "insert_rows 需要 rows 数组，每项是该表的一行字段值。"}
        for index, values in enumerate(rows):
            issues = validate_row_values(schema, values, enforce_required=False)
            if issues:
                return [], {
                    "success": False, "status": "validation_failed", "inserted_count": 0,
                    "error": f"第 {index + 1} 行不满足表结构约束。", "issues": issues,
                }
        return [{"operation": "insert", "values": row} for row in rows], {}
    if op == "delete_rows":
        row_keys = [str(key).strip() for key in (request.get("row_keys") or []) if str(key or "").strip()]
        row_indices = [int(index) for index in (request.get("row_indices") or []) if index not in (None, "")]
        if not row_keys and not row_indices:
            return [], {"success": False, "status": "missing_params", "error": "delete_rows 需要 row_keys 或 row_indices 定位行。"}
        rows = await _resolve_active_source_rows(
            db, datasource_id=datasource_id, table_name=table_name, row_keys=row_keys, row_indices=row_indices,
        )
        if not rows:
            return [], {"success": False, "status": "not_found", "error": "未找到匹配的活动数据行。", "deleted_count": 0}
        return [
            {"operation": "delete", "row_key": row.row_key, "expected_row_version": row.row_version} for row in rows
        ], {"deleted_count": len(rows), "row_keys": [row.row_key for row in rows], "row_indices": [row.row_index for row in rows]}

    updates = request.get("updates")
    if not isinstance(updates, list) or not updates:
        return [], {"success": False, "status": "missing_params", "error": "update_rows 需要非空 updates 列表。"}
    operations: list[Mapping[str, Any]] = []
    results: list[dict[str, Any]] = []
    selected: set[str] = set()
    for item in updates:
        if not isinstance(item, dict):
            continue
        row_key = str(item.get("row_key") or "").strip()
        raw_index = item.get("row_index")
        patch = item.get("field_values")
        failure = {"row_key": row_key or None, "row_index": raw_index, "updated": False}
        if not isinstance(patch, dict) or not patch:
            results.append({**failure, "error": "缺少 field_values。"})
            continue
        if not row_key and raw_index in (None, ""):
            results.append({**failure, "error": "缺少 row_key 或 row_index。"})
            continue
        rows = await _resolve_active_source_rows(
            db, datasource_id=datasource_id, table_name=table_name,
            row_keys=[row_key] if row_key else [], row_indices=[] if row_key else [int(raw_index)],
        )
        if not rows:
            results.append({**failure, "error": "未找到匹配的活动数据行。"})
            continue
        row = rows[0]
        if row.row_key in selected:
            results.append({**failure, "error": "同一行的字段修改请合并成一项。"})
            continue
        before = decode_persisted_row(row.row_data, row.source_row_ref)
        merged = {**before, **patch}
        issues = validate_row_values(schema, merged, enforce_required=False)
        if issues:
            results.append({**failure, "error": "字段值不满足表结构约束。", "issues": issues})
            continue
        if any(merged.get(field) != before.get(field) for field in schema.primary_key or []):
            results.append({**failure, "error": "修改身份字段必须先提交身份规则变更。"})
            continue
        selected.add(row.row_key)
        operations.append({
            "operation": "update", "row_key": row.row_key, "expected_row_version": row.row_version, "patch": patch,
        })
        results.append({"row_key": row.row_key, "row_index": row.row_index, "updated": True})
    return operations, {
        "success": bool(operations), "updated_count": len(operations), "total": len(results), "updates": results,
        **({"status": "failed"} if not operations else {}),
    }
