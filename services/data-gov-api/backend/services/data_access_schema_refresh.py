"""Shared data-access schema refresh and file parsing service.

AI Runtime workbench tools call this module directly.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict
from datetime import datetime
import hashlib
import inspect
import json
import re

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.log_config import get_logger
from app.models import DataSource
from app.time_utils import utc_now
from services.json_safety import row_to_json_safe
from services.typed_values import encode_persisted_row
from services.connectors.base import TableSchema as ConnectorTableSchema
from services.file_source_contract import (
    EXCEL_SOURCE_CONTRACT_VERSION as _EXCEL_SOURCE_CONTRACT_VERSION,
    EXCEL_SOURCE_KIND as _EXCEL_SOURCE_KIND,
    build_excel_source_ref as _build_excel_source_ref,
    excel_physical_key as _excel_physical_key,
    is_legacy_excel_file as _is_legacy_excel_file,
)
from services.field_type_contract import (
    TYPE_EVIDENCE_CONTRACT,
    FieldTypeAccumulator,
    analyze_field_type,
    apply_type_evidence_to_column,
    canonical_governance_type,
    normalize_agent_type_semantics,
    validate_mapping_type_contract,
)
from services.excel_semantic_evidence import (
    ExcelSemanticEvidenceError,
    apply_excel_semantic_evidence,
)
from services.structure_semantic_material import (
    apply_material_to_layout_decisions,
    classify_excel_snapshots,
    load_excel_semantic_material,
)
from services.datasource_catalog import (
    mark_existing_datasource_as_structure_material,
)
from services.technical_naming import (
    technical_name_from_source,
    technical_name_from_translation,
    unique_technical_name,
)
from services.phrase_translation import translate_phrases
from services.source_change_impact_service import summarize_data_batch_impact
from services.schema_field_semantics import (
    is_platform_synthetic_field,
    schema_field_semantics_breakdown,
    schema_semantic_field_counts,
)

logger = get_logger(__name__)

# 导入行数达到该阈值后，在事务内刷新 datasource_rows 的 keyset 列统计，
# 让紧随其后的数据同步查询立即使用准确统计（避免陈旧统计选错计划）。
_POST_IMPORT_ANALYZE_MIN_ROWS = 1_000


async def _copy_datasource_row_batch(session, rows: list[dict[str, Any]]) -> bool:
    """COPY 快路径：大文件导入时比多行 INSERT 快约 3 倍（实测）。

    复用当前会话事务，通过 asyncpg 驱动级 COPY 写入。只有“取得驱动
    连接/探测能力”阶段失败才回退（此时事务仍干净）；COPY 本身一旦
    失败事务即中止，直接抛出让整个导入回滚，绝不静默续跑。
    """
    try:
        connection = await session.connection()
        raw_connection = await connection.get_raw_connection()
        driver_connection = getattr(raw_connection, "driver_connection", raw_connection)
        copy_records = getattr(driver_connection, "copy_records_to_table", None)
        if not callable(copy_records):
            # 非 asyncpg 驱动或测试桩：回退 SQLAlchemy 批量插入。
            return False
    except Exception:
        logger.warning(
            "[Activity] 无法取得驱动级 COPY 连接，回退多行 INSERT",
            exc_info=True,
        )
        return False
    created_at = utc_now()
    await copy_records(
        "datasource_rows",
        columns=[
            "datasource_id",
            "table_name",
            "row_key",
            "row_index",
            "row_data",
            "row_hash",
            "row_version",
            "data_revision_id",
            "row_state",
            "source_row_ref",
            "created_at",
        ],
        records=[
            (
                int(row["datasource_id"]),
                str(row["table_name"]),
                str(row["row_key"]),
                int(row["row_index"]),
                json.dumps(row["row_data"], ensure_ascii=False, default=str),
                str(row["row_hash"] or ""),
                int(row.get("row_version") or 1),
                row.get("data_revision_id"),
                str(row.get("row_state") or "active"),
                json.dumps(row.get("source_row_ref") or {}, ensure_ascii=False, default=str),
                created_at,
            )
            for row in rows
        ],
    )
    return True

def _excel_row_import_batch_size() -> int:
    """Return the bounded persistence batch size for file row imports."""
    try:
        from app.config import settings

        configured = getattr(settings, "EXCEL_ROW_IMPORT_BATCH_SIZE", 500)
    except Exception:  # pragma: no cover - defensive import fallback
        configured = 500
    try:
        return max(1, int(configured))
    except (TypeError, ValueError):
        return 500


def _excel_semantic_sample_rows() -> int:
    """Return the bounded per-table sample used before full row materialization."""
    try:
        from app.config import settings

        configured = getattr(settings, "EXCEL_SEMANTIC_SAMPLE_ROWS", 2_000)
    except Exception:  # pragma: no cover - defensive import fallback
        configured = 2_000
    try:
        return max(1, int(configured))
    except (TypeError, ValueError):
        return 2_000


def _file_connector_config(datasource: Any, project_id: int) -> dict[str, Any]:
    """Resolve a stored workspace-relative file path for a worker connector."""
    config = dict(getattr(datasource, "config", None) or {})
    config["project_id"] = int(project_id)
    if str(getattr(datasource, "type", "") or "").lower() in {
        "excel",
        "csv",
        "json",
        "parquet",
        "tsv",
        "sql",
    } and config.get("file_path"):
        from pathlib import Path
        from services.file_storage import file_storage

        file_path = Path(str(config["file_path"]))
        if not file_path.is_absolute():
            config["file_path"] = str(file_storage.base_path / file_path)
        # The upload detector may label a .tsv upload as generic csv. The
        # structure snapshot still reads it with Tab, but the SmartCSV row
        # materializer defaults to comma unless given the delimiter. Keep both
        # passes on the same physical file contract.
        if Path(str(config["file_path"])).suffix.lower() in {".tsv", ".tab"}:
            config.setdefault("delimiter", "\t")
    return config

_TECHNICAL_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_GENERIC_FILE_TABLE_NAME_RE = re.compile(r"^(sheet|table|block)_\d+$", re.IGNORECASE)
_GENERIC_FILE_COLUMN_NAME_RE = re.compile(r"^(col|column|unnamed)_?\d+$", re.IGNORECASE)
_TYPE_TOKENS = {
    "string",
    "str",
    "text",
    "varchar",
    "char",
    "int",
    "integer",
    "bigint",
    "smallint",
    "double",
    "float",
    "decimal",
    "number",
    "numeric",
    "date",
    "datetime",
    "timestamp",
    "time",
    "bool",
    "boolean",
}
_NON_TECHNICAL_HEADER_NAMES = {
    "对象英文名",
    "对象中文名",
    "对象注释",
    "字段英文名",
    "字段中文名",
    "字段数据类型",
    "字段注释",
    "字段说明",
    "表英文名",
    "表中文名",
}
_EXCEL_PHYSICAL_REF_FIELDS = {
    "source_kind",
    "contract_version",
    "physical_key",
    "sheet_name",
    "header_row",
    "data_start_row",
    "column_index",
    "original_name",
    "physical_column_count",
}


def _table_semantic_label(item: Dict[str, Any]) -> str:
    """Return the canonical human-readable name for a recognized table."""

    return _first_scalar_text(
        item.get("display_name"),
        item.get("table_comment"),
    )


def _is_technical_name(value: str) -> bool:
    return bool(_TECHNICAL_NAME_RE.match(str(value or "").strip()))


def _technical_column_name_from_source(
    value: Any,
    index: int,
    *,
    identity: Any = "",
    used_names: set[str] | None = None,
) -> str:
    raw = str(value or "").strip()
    name, _method = technical_name_from_source(
        raw,
        prefix="field",
        identity=identity or index + 1,
    )
    if raw in _NON_TECHNICAL_HEADER_NAMES or _GENERIC_FILE_COLUMN_NAME_RE.match(raw):
        name, _method = technical_name_from_source(
            raw,
            prefix="field",
            identity=identity or index + 1,
        )
    if used_names is not None:
        name = unique_technical_name(
            name,
            used_names=used_names,
            identity=identity or index + 1,
        )
    return name


def _technical_table_name_from_source(
    value: Any,
    index: int,
    *,
    identity: Any = "",
    used_names: set[str] | None = None,
) -> str:
    raw = str(value or "").strip()
    name, _method = technical_name_from_source(
        raw,
        prefix="table",
        identity=identity or index + 1,
    )
    if used_names is not None:
        name = unique_technical_name(
            name,
            used_names=used_names,
            identity=identity or index + 1,
        )
    return name


def _normalized_source_name(value: Any) -> str:
    return str(value or "").strip().casefold()


def _excel_column_match_tokens(column: Dict[str, Any]) -> set[str]:
    source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
    return {
        token
        for value in (
            source_ref.get("original_name"),
            column.get("original_name"),
            column.get("source_name"),
            column.get("name"),
            column.get("column_name"),
            column.get("display_name"),
            column.get("semantic_name"),
            column.get("comment"),
        )
        for token in [_normalized_source_name(value)]
        if token
    }


def _excel_original_name_mismatch_error(
    column: Dict[str, Any],
    selected: Dict[str, Any],
) -> ValueError:
    column_name = column.get("name")
    column_index = selected.get("column_index")
    if not _normalized_source_name(selected.get("original_name")):
        return ValueError(
            f"字段 {column_name} 绑定的 Excel 第 {column_index} 列真实表头为空；"
            "col_* 是读取结果的内部占位名，不能写入 source_ref.original_name。"
            "请保留 source_ref.original_name=null，并原样回传该列的 column_index 或 physical_key。"
        )
    return ValueError(f"字段 {column_name} 的 original_name 与 Excel 真实表头不一致")


def _bind_excel_column_source_ref(
    column: Dict[str, Any],
    physical_columns: list[Dict[str, Any]],
) -> Dict[str, Any]:
    requested_ref = dict(column.get("source_ref") or {})
    selected: Dict[str, Any] | None = None
    requested_key = str(requested_ref.get("physical_key") or "").strip()

    if requested_key:
        selected = next(
            (item for item in physical_columns if item.get("physical_key") == requested_key),
            None,
        )
        if selected is None:
            raise ValueError(f"字段 {column.get('name')} 的 Excel 物理列引用不存在：{requested_key}")
    elif requested_ref.get("column_index") is not None:
        try:
            requested_index = int(requested_ref["column_index"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"字段 {column.get('name')} 的 column_index 必须是正整数") from exc
        selected = next(
            (item for item in physical_columns if item.get("column_index") == requested_index),
            None,
        )
        if selected is None:
            raise ValueError(f"字段 {column.get('name')} 的 column_index={requested_index} 超出 Excel 物理列范围")
        if "original_name" in requested_ref:
            if _normalized_source_name(requested_ref.get("original_name")) != _normalized_source_name(selected.get("original_name")):
                raise _excel_original_name_mismatch_error(column, selected)
        else:
            selected_name = _normalized_source_name(selected.get("original_name"))
            if not selected_name or selected_name not in _excel_column_match_tokens(column):
                raise ValueError(
                    f"字段 {column.get('name')} 的 column_index={requested_index} 与真实表头不匹配；"
                    "请同时提供确定性解析结果中的 original_name 或 physical_key"
                )
    else:
        tokens = _excel_column_match_tokens(column)
        matches = [
            item
            for item in physical_columns
            if _normalized_source_name(item.get("original_name")) in tokens
        ]
        if len(matches) > 1:
            raise ValueError(
                f"字段 {column.get('name')} 命中了重复表头，无法唯一定位 Excel 物理列；"
                "请使用确定性解析结果中的 physical_key 或 column_index"
            )
        if not matches:
            raise ValueError(
                f"字段 {column.get('name')} 无法唯一定位 Excel 物理列；"
                "请提供确定性解析结果中的 physical_key，或同时提供 column_index 与 original_name"
            )
        selected = matches[0]

    if "original_name" in requested_ref:
        if _normalized_source_name(requested_ref.get("original_name")) != _normalized_source_name(selected.get("original_name")):
            raise _excel_original_name_mismatch_error(column, selected)

    preserved = {
        key: value
        for key, value in requested_ref.items()
        if key not in _EXCEL_PHYSICAL_REF_FIELDS
    }
    preserved.update(selected)
    return preserved


def _column_semantic_lookup_keys(column: Dict[str, Any]) -> list[str]:
    source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
    keys: list[str] = []
    for value in (
        column.get("name"),
        column.get("column_name"),
        source_ref.get("original_name"),
        source_ref.get("physical_key"),
        column.get("original_name"),
        column.get("source_name"),
        column.get("display_name"),
        column.get("semantic_name"),
        column.get("comment"),
    ):
        text_value = _first_scalar_text(value)
        if text_value and text_value not in keys:
            keys.append(text_value)
    return keys


def _semantic_for_column(
    semantic_map: Dict[str, Any],
    column: Dict[str, Any],
) -> Any | None:
    lookup_keys = _column_semantic_lookup_keys(column)
    for key in lookup_keys:
        if key in semantic_map:
            return semantic_map[key]
    normalized_semantics = {
        _normalized_source_name(key): value
        for key, value in semantic_map.items()
        if _normalized_source_name(key)
    }
    for key in lookup_keys:
        matched = normalized_semantics.get(_normalized_source_name(key))
        if matched is not None:
            return matched
    return None


def _semantic_keys_for_column(
    semantic_map: Dict[str, Any],
    column: Dict[str, Any],
) -> set[str]:
    normalized_lookup = {
        _normalized_source_name(key)
        for key in _column_semantic_lookup_keys(column)
        if _normalized_source_name(key)
    }
    return {
        key
        for key in semantic_map
        if _normalized_source_name(key) in normalized_lookup
    }


def _semantic_key_matches_any_column(
    semantic_name: Any,
    columns: list[Dict[str, Any]],
) -> bool:
    normalized = _normalized_source_name(semantic_name)
    if not normalized:
        return False
    return any(
        normalized == _normalized_source_name(key)
        for column in columns
        for key in _column_semantic_lookup_keys(column)
    )


def _apply_compact_column_name_mappings(
    columns: list[Dict[str, Any]],
    column_name_mappings: Dict[str, str] | None,
    *,
    table_label: str,
) -> list[Dict[str, Any]]:
    mappings = dict(column_name_mappings or {})
    matched_mapping_keys: set[str] = set()
    resolved: list[Dict[str, Any]] = []
    used_target_names: set[str] = set()

    for index, column in enumerate(columns):
        next_column = dict(column)
        source_ref = (
            dict(next_column.get("source_ref") or {})
            if isinstance(next_column.get("source_ref"), dict)
            else {}
        )
        source_name = _first_scalar_text(
            source_ref.get("original_name"),
            next_column.get("original_name"),
            next_column.get("display_name"),
            next_column.get("semantic_name"),
            next_column.get("comment"),
            next_column.get("name"),
            next_column.get("column_name"),
        )
        current_name = _first_scalar_text(
            next_column.get("name"),
            next_column.get("column_name"),
        )
        mapped_name = _semantic_for_column(mappings, next_column) if mappings else None
        if mapped_name is not None:
            matched_mapping_keys.update(_semantic_keys_for_column(mappings, next_column))
            base_name = _first_scalar_text(mapped_name)
            naming_method = "agent_override"
        elif (
            _is_technical_name(source_name)
            and source_name not in _NON_TECHNICAL_HEADER_NAMES
            and not _GENERIC_FILE_COLUMN_NAME_RE.match(source_name)
        ):
            base_name = source_name
            naming_method = "source"
        elif (
            _is_technical_name(current_name)
            and current_name not in _NON_TECHNICAL_HEADER_NAMES
            and not _GENERIC_FILE_COLUMN_NAME_RE.match(current_name)
        ):
            base_name = current_name
            naming_method = str(
                next_column.get("technical_name_method")
                or "generated_stable_key"
            )
        else:
            base_name, naming_method = technical_name_from_source(
                source_name or current_name,
                prefix="field",
                identity=(
                    source_ref.get("physical_key")
                    or f"{table_label}:{index + 1}"
                ),
            )
        if (
            not _is_technical_name(base_name)
            or base_name in _NON_TECHNICAL_HEADER_NAMES
            or _GENERIC_FILE_COLUMN_NAME_RE.match(base_name)
        ):
            raise ValueError(
                f"表 {table_label} 的字段 {source_name or index + 1} 映射到的英文技术名无效："
                f"{base_name}"
            )
        target_name = unique_technical_name(
            base_name,
            used_names=used_target_names,
            identity=(
                source_ref.get("physical_key")
                or f"{table_label}:{source_name}:{index + 1}"
            ),
        )
        if target_name != base_name:
            naming_method = f"{naming_method}_deduplicated"
        next_column["name"] = target_name
        next_column["technical_name_method"] = naming_method
        resolved.append(next_column)

    unmatched_keys = [key for key in mappings if key not in matched_mapping_keys]
    if unmatched_keys:
        raise ValueError(
            f"表 {table_label} 的 column_name_mappings 包含不存在的来源字段："
            + ", ".join(unmatched_keys[:20])
        )
    return resolved


def _looks_like_type_token(value: Any) -> bool:
    text_value = str(value or "").strip().lower()
    if not text_value:
        return False
    text_value = re.sub(r"\(.*\)$", "", text_value).strip()
    return text_value in _TYPE_TOKENS


def _looks_like_data_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    text_value = _first_scalar_text(value)
    if not text_value or _looks_like_type_token(text_value):
        return False
    if len(text_value) > 64:
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?", text_value):
        return True
    # Short business identifiers such as PAY-3001 or SHP-4001 are data, not
    # display-name labels. Without this, the two-row-header heuristic drops the
    # first data row of an ordinary single-header CSV/TSV and uses its cell
    # values as column labels.
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]*[-_]\d{3,}", text_value):
        return True
    if re.search(r"\d{6,}", text_value):
        return True
    if len(text_value) >= 10 and re.search(r"[_-]", text_value) and re.search(r"\d", text_value):
        return True
    if len(text_value) >= 12 and text_value.upper() == text_value and re.search(r"\d", text_value):
        return True
    return False


def _looks_like_encoded_identifier(value: Any) -> bool:
    """Recognize common machine identifiers that are unlikely header labels."""
    text_value = _first_scalar_text(value)
    return bool(
        text_value
        and len(text_value) >= 10
        and re.search(r"[_-]", text_value)
        and re.search(r"\d", text_value)
    )


def _looks_like_header_label(value: Any) -> bool:
    text_value = _first_scalar_text(value)
    if not text_value or _looks_like_type_token(text_value) or _looks_like_data_value(value):
        return False
    if len(text_value) > 48:
        return False
    if re.search(r"[\u4e00-\u9fff]", text_value):
        return True
    if _is_technical_name(text_value):
        return not re.search(r"\d{3,}", text_value)
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_ ./()#%-]{0,47}", text_value))


def _non_empty_values(row: list[Any]) -> list[str]:
    values = []
    for value in row or []:
        text_value = _first_scalar_text(value)
        if text_value:
            values.append(text_value)
    return values


def _row_ratio(row: list[Any], predicate) -> float:
    values = _non_empty_values(row)
    if not values:
        return 0.0
    return sum(1 for value in values if predicate(value)) / len(values)


def _technical_header_candidate(row: list[Any]) -> bool:
    """Recognize a technical header without treating its position as fixed.

    A later data row can contain perfectly valid identifiers such as
    ``ORGSTRATEGY_000000004`` and therefore score as a technical name.  The
    earliest credible technical row is the stronger structural signal; later
    rows must only win when they have explicit type-row evidence handled by
    ``detect_excel_header_layout`` below.
    """
    values = _non_empty_values(row)
    if len(values) < 2:
        return False
    technical_ratio = _row_ratio(row, _is_technical_name)
    data_value_ratio = _row_ratio(row, _looks_like_data_value)
    header_label_ratio = _row_ratio(row, _looks_like_header_label)
    # A header is not expected to contain an encoded business identifier (for
    # example ``ORGSTRATEGY_000000004``).  Requiring a clean data-value ratio
    # avoids treating the first business row as a header merely because its
    # other cells are text-shaped.  Numeric-looking field names are handled by
    # the scored fallback below rather than this high-confidence shortcut.
    if not (
        technical_ratio >= 0.5
        and header_label_ratio >= 0.5
        and data_value_ratio == 0.0
    ):
        return False
    # 两列表格的数据行会把「技术名」与「表头标签」落在不同单元格上各自凑到 0.5，
    # 让整行错位过线（例：``[C001, 张三]`` —— C001 是技术名、张三是表头标签）。
    # 真正的表头里技术名本身也是表头标签（``[customer_code, customer_name]``），
    # 因此要求至少有一个单元格同时满足两者，挡掉这种错位凑比例的数据行。
    return any(
        _is_technical_name(value) and _looks_like_header_label(value)
        for value in values
    )


def _layout_rows_after_header(
    rows: list[list[Any]],
    header_index: int,
) -> tuple[int, int | None]:
    """Derive data/display rows relative to a selected physical header row."""
    data_start = header_index + 2
    display_row = None
    header_row = rows[header_index] if header_index < len(rows) else []
    next_row = rows[header_index + 1] if header_index + 1 < len(rows) else []
    header_is_technical = _row_ratio(header_row, _is_technical_name) >= 0.6
    # Type row（三行表头：英文 + 类型 + 中文）
    if _row_ratio(next_row, _looks_like_type_token) >= 0.5:
        data_start = header_index + 3
        if header_index + 2 < len(rows):
            display_row = header_index + 3
            data_start = header_index + 4
        return data_start, display_row
    # Chinese display-name row（两行表头：英文 + 中文注释）。
    # 只有表头本身是英文技术名时才把下一行当「中文注释行」跳过；
    # 中文单行表头（表头是中文、下一行是数据）不能这样跳，否则会把首行数据当注释。
    if (
        header_is_technical
        and _row_ratio(next_row, _is_technical_name) < 0.5
        and _row_ratio(next_row, _looks_like_header_label) >= 0.6
        and _row_ratio(next_row, _looks_like_data_value) < 0.4
    ):
        data_start = header_index + 3
        display_row = header_index + 2
    return data_start, display_row


def _looks_like_relationship_sheet(rows: list[list[Any]]) -> bool:
    if not rows:
        return False
    header = {_first_scalar_text(value).strip().lower() for value in rows[0] if _first_scalar_text(value)}
    # 原表 / 目标表 是必选列；关系名支持「关系中文名」或旧「关系名称」；源/目标字段列
    # 支持多种常见命名（Original/原字段/原表属性 等），兼容已有表达习惯与新中文规范。
    _src_cols = {"original", "原表属性", "原字段", "原表字段", "source_column", "from_column"}
    _tgt_cols = {"目标属性", "target", "目标字段", "target_column", "to_column"}
    _name_cols = {"关系中文名", "关系名称"}
    return (
        {"原表", "目标表"}.issubset(header)
        and bool(header & _name_cols)
        and bool(header & _src_cols)
        and bool(header & _tgt_cols)
    )


def _parse_relationship_sheet(rows: list[list[Any]]) -> list[Dict[str, Any]]:
    if not rows or not _looks_like_relationship_sheet(rows):
        return []
    headers = [_first_scalar_text(value).strip() for value in rows[0]]
    header_index = {header.lower(): index for index, header in enumerate(headers) if header}

    def cell(row: list[Any], *names: str) -> str:
        for name in names:
            idx = header_index.get(name.lower())
            if idx is not None and idx < len(row):
                text_value = _first_scalar_text(row[idx])
                if text_value:
                    return text_value
        return ""

    relationships: list[Dict[str, Any]] = []
    for row in rows[1:]:
        source_table = cell(row, "原表", "source_table", "from_table")
        source_column = cell(row, "Original", "原字段", "原表字段", "source_column", "from_column")
        source_label = cell(row, "原表属性", "source_label")
        target_table = cell(row, "目标表", "target_table", "to_table")
        target_column = cell(row, "目标属性", "目标字段", "target_column", "to_column")
        target_label = cell(row, "目标表属性", "target_label")
        # 关系名：优先「关系中文名」，兼容旧模板的「关系名称」；英文名单独一列。
        # 只填了中文名时英文名由提案端机械兜底（belongsTo 等）；只填了英文名时中文名兜底「归属于」。
        relation_name = cell(row, "关系中文名", "关系名称", "relation_name", "relationship_name")
        relation_name_en = cell(row, "关系英文名", "relation_name_en", "relationship_name_en")
        if not source_table or not source_column or not target_table or not target_column:
            continue
        relationships.append({
            "source_table": source_table,
            "column": source_column,
            "source_column": source_column,
            "source_label": source_label,
            "referenced_table": target_table,
            "target_table": target_table,
            "referenced_column": target_column,
            "target_column": target_column,
            "target_label": target_label,
            "relation_name": relation_name or relation_name_en or f"{source_table}_{target_table}",
            "relation_name_zh": relation_name,
            "relation_name_en": relation_name_en,
            "constraint_name": f"fk_{source_table}_{source_column}_{target_table}_{target_column}",
            "evidence_source": "relationship_sheet",
        })
    return relationships


def _resolve_relationship_column_reference(
    decision: dict[str, Any] | None,
    value: Any,
) -> str:
    """把关系 Sheet 的字段引用解析成目标表的技术字段名。

    关系 Sheet 里的字段允许填英文技术名，也允许填表头里的中文/显示名。中文表头
    会生成 ``field_<hash>`` 技术名，用户无从手写，因此必须支持按显示名反查，否则
    中文模板声明外键会被 fk_field_missing 误拦。找不到时原样返回，交给校验报错。
    """
    raw = _first_scalar_text(value)
    if not raw or not isinstance(decision, dict):
        return raw
    columns = [
        column
        for column in (decision.get("columns") or [])
        if isinstance(column, dict)
    ]
    for column in columns:
        if _first_scalar_text(column.get("name")) == raw:
            return _first_scalar_text(column.get("name"))
    for column in columns:
        for key in ("display_name", "semantic_name", "comment"):
            if _first_scalar_text(column.get(key)) == raw:
                return _first_scalar_text(column.get("name"))
    return raw


def _parse_table_dictionary(rows: list[list[Any]]) -> list[Dict[str, str]]:
    """Extract source table technical names from an auxiliary evidence block.

    Workbooks commonly place a table catalog in a notes/dictionary sheet. The
    block may start after a title or blank rows, so detection is based on the
    header labels rather than a fixed sheet or row number.
    """
    if not rows:
        return []

    def normalized(value: Any) -> str:
        return re.sub(r"\s+", "", _first_scalar_text(value)).casefold()

    for header_index, row in enumerate(rows):
        headers = [normalized(value) for value in row or []]
        table_index = next(
            (index for index, value in enumerate(headers) if value in {"表名", "表英文名", "tablename", "table_name"}),
            None,
        )
        display_index = next(
            (index for index, value in enumerate(headers) if value in {"中文名", "表中文名", "中文表名", "表语义名", "displayname", "display_name"}),
            None,
        )
        if table_index is None or display_index is None:
            continue

        mappings: list[Dict[str, str]] = []
        for data_row in rows[header_index + 1 :]:
            if not data_row or not any(_non_empty_values(data_row)):
                if mappings:
                    break
                continue
            source_name = _first_scalar_text(
                data_row[table_index] if table_index < len(data_row) else ""
            )
            display_name = _first_scalar_text(
                data_row[display_index] if display_index < len(data_row) else ""
            )
            if not source_name or not display_name:
                continue
            if not _is_technical_name(source_name) or _is_generic_file_table_name(source_name):
                continue
            mappings.append({
                "source_table_name": source_name,
                "display_name": display_name,
            })
        if mappings:
            return mappings
    return []


# 模板导入声明的表头结构：逐行声明「这一行是什么」+「数据从第几行开始」。
# 为什么不用「单行/两行/三行」三选一：真实文件常有标题行、空行、中文名在前/英文名
# 在后等前导结构，三种预置表达不了，用户只能先去改文件。逐行声明能精确表达，
# 并且彻底不再猜表头位置（项目 109 的表头被猜成第 9 行就是这个猜测造成的）。
DECLARED_ROW_ROLES = ("field_name", "display_name", "type")
_ROW_ROLE_TO_KEY = {
    "field_name": "header_row",
    "display_name": "display_row",
    "type": "type_row",
}
# 旧契约（三种预置模板类型）→ 逐行声明，保证已落库的 config 与旧客户端继续可用。
# 形状与逐行声明完全一致（含 primary_key_column=None）：调用方读声明不应因来源不同
# 而缺键——旧写法没有主键列声明，就是「不指定主键」。
_LEGACY_LAYOUT_DECLARATIONS: dict[str, dict[str, Any]] = {
    "simple": {"header_row": 1, "display_row": None, "type_row": None, "data_start_row": 2, "primary_key_column": None},
    "two_row_header": {"header_row": 1, "display_row": 2, "type_row": None, "data_start_row": 3, "primary_key_column": None},
    "standard": {"header_row": 1, "display_row": 3, "type_row": 2, "data_start_row": 4, "primary_key_column": None},
}
_HEADER_LAYOUT_ALIASES = {
    "one_row": "simple",
    "single_row": "simple",
    "three_row": "standard",
    "three_row_header": "standard",
}


def _positive_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 1 else None


def normalize_layout_declaration(value: Any) -> dict[str, Any] | None:
    """归一化用户声明的表头结构；空值/auto 表示自动识别。

    返回 {"header_row", "display_row", "type_row", "data_start_row"}（1-based，
    未声明的角色为 None）。非法声明直接抛 ValueError，绝不静默降级成推断。
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if not text or text == "auto":
            return None
        text = _HEADER_LAYOUT_ALIASES.get(text, text)
        if text in _LEGACY_LAYOUT_DECLARATIONS:
            return dict(_LEGACY_LAYOUT_DECLARATIONS[text])
        raise ValueError(
            "模板表头结构声明不可用：字符串形式只接受 simple / two_row_header / "
            f"standard，或改为逐行声明（header_row/display_row/type_row/data_start_row），收到：{value!r}"
        )
    if not isinstance(value, dict):
        raise ValueError(f"模板表头结构声明格式不正确，应为对象或字符串，收到：{type(value).__name__}")

    # 支持 {rows: [{row, role}...], data_start_row} 与扁平两种写法
    rows = value.get("rows")
    flat = dict(value)
    if isinstance(rows, list):
        for item in rows:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").strip()
            row = _positive_int(item.get("row"))
            key = _ROW_ROLE_TO_KEY.get(role)
            if key and row:
                flat[key] = row
    flat.pop("rows", None)

    header_row = _positive_int(flat.get("header_row"))
    display_row = _positive_int(flat.get("display_row"))
    type_row = _positive_int(flat.get("type_row"))
    data_start_row = _positive_int(flat.get("data_start_row"))
    # 主键列（1-based，可选）：声明「第几列是主键」。这是**声明**而不是推断——
    # 模板导入不猜主键（模板 Excel 里也不写死的），用户声明后按列取字段名。
    primary_key_column = _positive_int(flat.get("primary_key_column") or flat.get("pk_column"))
    if not header_row:
        raise ValueError("模板表头结构声明缺少「字段名行」（第 1 行是什么必须声明）。")
    if not data_start_row:
        raise ValueError("模板表头结构声明缺少「数据从第几行开始」。")
    if data_start_row <= header_row:
        raise ValueError(
            f"数据起始行（第 {data_start_row} 行）必须在字段名行（第 {header_row} 行）之后。"
        )
    for label, role_row in (("中文名行", display_row), ("字段类型行", type_row)):
        if role_row and role_row >= data_start_row:
            raise ValueError(f"{label}（第 {role_row} 行）不能落在数据区（数据从第 {data_start_row} 行开始）。")
    declared_rows = [row for row in (header_row, display_row, type_row) if row]
    if len(set(declared_rows)) != len(declared_rows):
        raise ValueError("同一行不能被声明为两种角色（字段名 / 中文名 / 字段类型各占一行）。")
    return {
        "header_row": header_row,
        "display_row": display_row,
        "type_row": type_row,
        "data_start_row": data_start_row,
        "primary_key_column": primary_key_column,
    }


def declared_header_layout_rows(value: Any) -> tuple[int, int, int | None] | None:
    """返回声明对应的 (表头行, 数据起始行, 中文名行)；未声明（或 auto）返回 None。"""
    declaration = normalize_layout_declaration(value)
    if not declaration:
        return None
    return declaration["header_row"], declaration["data_start_row"], declaration.get("display_row")


def normalize_header_layout(value: Any) -> dict[str, Any] | None:
    """向后兼容别名：归一化表头声明（旧代码按名字调用）。"""
    return normalize_layout_declaration(value)


def detect_excel_header_layout(rows: list[list[Any]]) -> tuple[int, int, int | None]:
    """Return 1-based header row, data start row and optional display-name row."""
    # ``rows`` is already a bounded workbook snapshot. Inspect every candidate
    # row in that evidence window instead of assuming the header must appear in
    # the first few physical rows.
    max_scan = len(rows)
    if max_scan == 0:
        return 1, 2, None
    # Common governed-sheet pattern: English field row, type row, Chinese label row.
    if (
        _row_ratio(rows[0], _is_technical_name) >= 0.6
        and _row_ratio(rows[0], _looks_like_data_value) == 0.0
        and max_scan >= 2
        and _row_ratio(rows[1], _looks_like_type_token) >= 0.5
    ):
        display_row = 3 if max_scan >= 3 and _row_ratio(rows[2], lambda value: not _is_technical_name(value)) >= 0.4 else None
        data_start = 4 if display_row else 3
        return 1, data_start, display_row

    # Two-row header: English field row + Chinese display-name row (no type row).
    # Common in DB export tools（列名 + 列注释 → 数据）.
    if (
        _row_ratio(rows[0], _is_technical_name) >= 0.6
        and _row_ratio(rows[0], _looks_like_data_value) == 0.0
        and max_scan >= 3
        and _row_ratio(rows[1], _is_technical_name) < 0.5
        and _row_ratio(rows[1], _looks_like_header_label) >= 0.6
        and _row_ratio(rows[1], _looks_like_data_value) < 0.4
    ):
        return 1, 3, 2

    # Technical workbooks often have identifier-like values in every data
    # row.  Pick the earliest credible technical header before scoring later
    # rows; this is still content-driven and does not assume row 1 globally.
    # Preamble/title rows normally have one populated cell and are excluded by
    # the candidate check.  Type/comment rows are handled relative to the
    # selected candidate so their data region is preserved.
    for index, row in enumerate(rows):
        if _technical_header_candidate(row):
            data_start, display_row = _layout_rows_after_header(rows, index)
            return index + 1, data_start, display_row

    best_index = 0
    best_score = -1.0
    for index in range(max_scan):
        row = rows[index]
        values = _non_empty_values(row)
        if len(values) < 2:
            continue
        unique_ratio = len({value.lower() for value in values}) / max(len(values), 1)
        technical_ratio = _row_ratio(row, _is_technical_name)
        header_label_ratio = _row_ratio(row, _looks_like_header_label)
        data_value_ratio = _row_ratio(row, _looks_like_data_value)
        type_next_bonus = 0.35 if index + 1 < max_scan and _row_ratio(rows[index + 1], _looks_like_type_token) >= 0.5 else 0
        score = (
            len(values) * 0.06
            + unique_ratio * 0.35
            + technical_ratio * 0.25
            + header_label_ratio * 1.4
            + type_next_bonus
            - data_value_ratio * 0.8
        )
        if score > best_score:
            best_score = score
            best_index = index
    data_start, display_row = _layout_rows_after_header(rows, best_index)
    return best_index + 1, data_start, display_row


# 关系 Sheet（外键声明）是结构性元数据，不是数据明细：它的每一行就是一条外键声明，
# 只读前 20 行会让第 19 条之后的关系**静默消失**（军工样例 19 条关系实测丢最后一条）。
# 其它 Sheet 仍按 20 行的有界取证窗口读取（布局识别只需要窗口）。
RELATIONSHIP_SHEET_NAME_RE = re.compile(
    r"^\s*_?(relationships?|relations|relationship|关系|外键|表关系|关系声明|外键声明)\s*$",
    re.IGNORECASE,
)
RELATIONSHIP_SHEET_SNAPSHOT_ROWS = 2000
_SHEET_SNAPSHOT_ROWS = 20
# 表中文名清单（`_tables`：表名/中文名）同样是结构性元数据：一行一张表，
# 20 行窗口会让第 19 张表之后的中文名**静默消失**（CRM 样例 22 张表实测丢最后 3 张）。
# 只认平台约定的清单名（`_tables` 前缀下划线 / 中文别名）：业务表叫 `tables` 时不受影响。
TABLE_LABEL_SHEET_NAME_RE = re.compile(
    r"^\s*(_(tables?|table_list|table_labels?)|表清单|表中文名|中文表名)\s*$",
    re.IGNORECASE,
)


def _snapshot_row_limit(sheet_name: str) -> int:
    """关系 / 表中文名 Sheet 读满（上限 2000 行），其余 Sheet 保持 20 行有界窗口。"""
    name = str(sheet_name or "")
    if RELATIONSHIP_SHEET_NAME_RE.match(name) or TABLE_LABEL_SHEET_NAME_RE.match(name):
        return RELATIONSHIP_SHEET_SNAPSHOT_ROWS
    return _SHEET_SNAPSHOT_ROWS


def _load_excel_sheet_snapshots(file_path: str) -> list[Dict[str, Any]]:
    snapshots: list[Dict[str, Any]] = []
    if _is_legacy_excel_file(file_path):
        try:
            import pandas as pd
        except Exception as exc:  # pragma: no cover - dependency is available in runtime
            raise ValueError("缺少 pandas/xlrd，无法读取旧版 Excel 文件") from exc
        excel_file = pd.ExcelFile(file_path)
        try:
            for sheet_name in excel_file.sheet_names:
                raw_frame = pd.read_excel(file_path, sheet_name=sheet_name, header=None)
                preview_rows = [
                    [None if value is None or pd.isna(value) else value for value in row]
                    for row in raw_frame.iloc[: _snapshot_row_limit(sheet_name)].values.tolist()
                ]
                snapshots.append({
                    "sheet_name": sheet_name,
                    "preview_rows": preview_rows,
                    "row_count": len(raw_frame),
                })
        finally:
            close = getattr(excel_file, "close", None)
            if callable(close):
                close()
        return snapshots

    try:
        from services.connectors.smart_excel import load_streaming_xlsx_workbook
    except Exception as exc:  # pragma: no cover - dependency is available in runtime
        raise ValueError("缺少 openpyxl，无法自动识别 Excel 结构") from exc

    workbook = load_streaming_xlsx_workbook(file_path, data_only=True)
    try:
        for sheet_name in workbook.sheetnames:
            worksheet = workbook[sheet_name]
            # openpyxl populated this private value from the cheap ``<dimension>``
            # tag during workbook load.  It is ``None`` when the tag is absent
            # (the dangerous case), so never fall back to the max_row property.
            known_row_count = getattr(worksheet, "_max_row", None)
            try:
                known_row_count = (
                    int(known_row_count) if known_row_count is not None else None
                )
            except (TypeError, ValueError):
                known_row_count = None
            preview_rows = [
                list(row)
                for row in worksheet.iter_rows(
                    min_row=1,
                    max_row=_snapshot_row_limit(sheet_name),
                    values_only=True,
                )
            ]
            snapshots.append({
                "sheet_name": sheet_name,
                "preview_rows": preview_rows,
                # Read-only openpyxl may scan the entire sheet XML when
                # ``max_row`` is accessed and the producer omitted a
                # dimension tag.  Layout detection only needs a bounded
                # evidence window; the importer computes the authoritative
                # row count later.
                "row_count": known_row_count,
                "sampled_row_count": len(preview_rows),
                "row_count_complete": known_row_count is not None,
                "sampling_mode": "bounded_stream",
            })
    finally:
        workbook.close()
    return snapshots


def _load_delimited_sheet_snapshots(file_path: str) -> list[Dict[str, Any]]:
    """把 CSV/TSV 读成「单 Sheet」快照（与 Excel 快照同形状）。

    约定：**一个 CSV/TSV = 一张表**，表名取文件名。CSV 没有多 Sheet 概念，
    但表头行/数据起始行的识别口径与 Excel 完全一致，检查与导入两条链路共用同一份事实。
    """

    import csv
    from pathlib import Path

    from services.text_encoding import detect_text_encoding

    path = Path(str(file_path))
    suffix = path.suffix.lower()
    delimiter = "\t" if suffix in {".tsv", ".tab"} else ","
    rows: list[list[Any]] = []
    # 编码按内容探测（GBK/GB18030 现场文件很常见）：以前硬编码 utf-8-sig，
    # 一份 GBK 台账会让 inspect_workbook / 归一化校验整条链路报 0xbf 非法起始字节。
    with open(path, "r", encoding=detect_text_encoding(path), newline="") as handle:
        for row in csv.reader(handle, delimiter=delimiter):
            rows.append(list(row))
    sheet_name = path.stem
    preview_rows = rows[: _snapshot_row_limit(sheet_name)]
    return [{
        "sheet_name": sheet_name,
        "preview_rows": preview_rows,
        "row_count": max(0, len(rows) - 1),
        "sampled_row_count": len(preview_rows),
        "row_count_complete": len(preview_rows) == len(rows),
        "sampling_mode": "bounded_stream",
    }]


def load_sheet_snapshots(file_path: str) -> list[Dict[str, Any]]:
    """按文件类型分派：`.xlsx/.xlsm` 走 Excel 读取，`.csv/.tsv` 走分隔文本读取。"""

    from pathlib import Path

    suffix = Path(str(file_path)).suffix.lower()
    if suffix in {".csv", ".tsv", ".tab"}:
        return _load_delimited_sheet_snapshots(file_path)
    return _load_excel_sheet_snapshots(file_path)


def detect_template_type_row(
    rows: list[list[Any]],
    *,
    header_row: int,
    data_start_row: int,
    display_row: int | None,
) -> tuple[int | None, int]:
    """按「三行表头」约定校正类型行与数据起始行，返回 (type_row, data_start_row)。

    模板约定是「第1行字段名 / 第2行中文名 / 第3行类型 / 第4行起数据」，而通用的表头推断
    最多只认两行，会把**类型行当成第一行数据**（`data_start_row` 偏小一行）——这样"推荐声明"
    交给导入就会多导一行 `varchar,varchar`。这里按内容（类型标记占比）把类型行认出来，
    并把数据起始行推到它之后。只在下一行确实像类型行时才动手，避免误吞真实数据。
    """

    if not rows:
        return None, data_start_row
    if (
        display_row
        and 0 <= int(display_row) < len(rows)
        and _row_ratio(rows[int(display_row)], _looks_like_type_token) >= 0.5
    ):
        type_row = int(display_row) + 1
        return type_row, max(int(data_start_row), type_row + 1)
    if (
        data_start_row != header_row + 1
        and header_row < len(rows)
        and _row_ratio(rows[header_row], _looks_like_type_token) >= 0.5
    ):
        type_row = header_row + 1
        return type_row, max(int(data_start_row), type_row + 1)
    return None, data_start_row


def _build_auto_excel_layout_decisions_from_snapshots(
    snapshots: list[Dict[str, Any]],
    header_layout: str | None = None,
) -> list[Dict[str, Any]]:
    """Build deterministic layout decisions from bounded workbook snapshots.

    ``header_layout`` 是用户在模板导入时声明的表头类型（simple / two_row_header /
    standard）。声明后表头行与数据起始行按声明取，不再逐 Sheet 推断；留空仍是自动
    识别（AI 接入路径与历史数据源走这条）。
    """
    structure_material = classify_excel_snapshots(snapshots)
    declared_layout = declared_header_layout_rows(header_layout)
    declared_declaration = normalize_layout_declaration(header_layout) or {}
    declared_type_row = declared_declaration.get("type_row")
    # 声明的主键列（1-based）：只在用户/接入方明确声明时生效，绝不按列名或列位置推断
    declared_primary_key_column = declared_declaration.get("primary_key_column")
    auxiliary_sheets = {
        str(item.get("sheet_name") or "").strip().casefold()
        for item in structure_material.get("sheets") or []
        if item.get("include_as_table") is False
        and str(item.get("sheet_name") or "").strip()
    }
    decisions: list[Dict[str, Any]] = []
    relationship_rows: list[Dict[str, Any]] = []
    table_aliases: dict[str, str] = {}
    used_table_names: set[str] = set()
    source_table_names: dict[str, str] = {}
    for snapshot in snapshots:
        for mapping in _parse_table_dictionary(snapshot.get("preview_rows") or []):
            source_table_names.setdefault(
                _normalized_source_name(mapping["display_name"]),
                mapping["source_table_name"],
            )

    for sheet_index, snapshot in enumerate(snapshots):
        sheet_name = str(snapshot.get("sheet_name") or "")
        preview_rows = snapshot.get("preview_rows") or []
        if not preview_rows or not any(_non_empty_values(row) for row in preview_rows):
            continue
        if _parse_table_dictionary(preview_rows):
            continue
        if _looks_like_relationship_sheet(preview_rows):
            relationship_rows.extend(_parse_relationship_sheet(preview_rows))
            continue
        if sheet_name.strip().casefold() in auxiliary_sheets:
            continue

        if declared_layout:
            header_row, data_start_row, display_row = declared_layout
        else:
            header_row, data_start_row, display_row = detect_excel_header_layout(preview_rows)
        header_values = preview_rows[header_row - 1] if header_row - 1 < len(preview_rows) else []
        # 声明式：类型行按声明取（可能不在表头下一行）；自动识别：沿用「表头下一行且
        # 半数以上是类型词」的判定，行为与改造前完全一致。
        if declared_type_row:
            type_values = (
                preview_rows[declared_type_row - 1]
                if declared_type_row - 1 < len(preview_rows)
                else []
            )
        else:
            type_values = (
                preview_rows[header_row]
                if header_row < len(preview_rows) and _row_ratio(preview_rows[header_row], _looks_like_type_token) >= 0.5
                else []
            )
        display_values = preview_rows[display_row - 1] if display_row and display_row - 1 < len(preview_rows) else []
        columns: list[Dict[str, Any]] = []
        used_column_names: set[str] = set()
        physical_columns: list[Dict[str, Any]] = []
        for column_index, header_value in enumerate(header_values):
            original_name = _first_scalar_text(header_value)
            source_ref = _build_excel_source_ref(
                sheet_name=sheet_name,
                header_row=header_row,
                data_start_row=data_start_row,
                column_index=column_index + 1,
                original_name=original_name,
                physical_column_count=len(header_values),
            )
            physical_columns.append(source_ref)
            if not original_name:
                continue
            display_name = _first_scalar_text(display_values[column_index] if column_index < len(display_values) else "")
            type_name = _first_scalar_text(type_values[column_index] if column_index < len(type_values) else "")
            _generated_name, technical_name_method = technical_name_from_source(
                original_name,
                prefix="field",
                identity=source_ref.get("physical_key") or f"{sheet_name}:{column_index + 1}",
            )
            safe_name = _technical_column_name_from_source(
                original_name,
                column_index,
                identity=source_ref.get("physical_key") or f"{sheet_name}:{column_index + 1}",
                used_names=used_column_names,
            )
            technical_table_name = _technical_table_name_from_source(
                sheet_name,
                sheet_index,
                identity=sheet_name or sheet_index + 1,
            )
            columns.append({
                "name": safe_name,
                "display_name": display_name or original_name,
                "semantic_name": display_name or original_name,
                "comment": display_name or original_name,
                "type": type_name if _looks_like_type_token(type_name) else "string",
                "nullable": True,
                "technical_name_method": technical_name_method,
                # Layout detection is physical parsing only.  It must not
                # infer identity semantics from ``ID`` suffixes, table names,
                # or column position.  The Harness relationship-semantics Tool
                # supplies identity decisions from business evidence.
                #
                # 唯一例外是**声明**：用户在模板导入弹框里声明了主键列
                # （``template_layout.primary_key_column``）时，按声明的列标记主键；
                # 没声明就一律为空，由用户接入后在「编辑表信息」里指定。
                "primary_key": bool(
                    declared_primary_key_column
                    and column_index == int(declared_primary_key_column) - 1
                ),
                "source_ref": dict(source_ref),
            })
        if not columns:
            continue
        source_table_name = source_table_names.get(_normalized_source_name(sheet_name))
        table_name = source_table_name or _technical_table_name_from_source(
            sheet_name,
            sheet_index,
            identity=sheet_name or sheet_index + 1,
            used_names=used_table_names,
        )
        if source_table_name:
            if source_table_name in used_table_names:
                table_name = unique_technical_name(
                    source_table_name,
                    used_names=used_table_names,
                    identity=sheet_name or sheet_index + 1,
                )
                technical_name_method = "generated_stable_key"
            else:
                used_table_names.add(source_table_name)
                technical_name_method = "source"
        else:
            technical_name_method = "generated_stable_key"
        table_aliases[sheet_name] = table_name
        table_aliases[table_name] = table_name
        decisions.append({
            "table_name": table_name,
            "source_table_name": source_table_name or "",
            "technical_name_method": technical_name_method,
            "display_name": sheet_name,
            "sheet_name": sheet_name,
            "table_ref": sheet_name,
            "header_row": header_row,
            "data_start_row": data_start_row,
            "row_count": max(0, int(snapshot.get("row_count") or 0) - data_start_row + 1),
            "columns": columns,
            "physical_columns": physical_columns,
            "foreign_keys": [],
            # 声明的主键（可能为空）：写入层按这里落到 TableSchema.primary_key，
            # 1:1 直映提案再据此生成对象身份规则。
            "primary_keys": [
                str(column.get("name") or "")
                for column in columns
                if column.get("primary_key") and column.get("name")
            ],
        })

    decisions_by_table = {item["table_name"]: item for item in decisions}
    for relation in relationship_rows:
        source_table = table_aliases.get(relation.get("source_table") or "", relation.get("source_table") or "")
        target_table = table_aliases.get(relation.get("referenced_table") or "", relation.get("referenced_table") or "")
        source_decision = decisions_by_table.get(source_table)
        if not source_decision:
            continue
        fk = dict(relation)
        fk["source_table"] = source_table
        fk["referenced_table"] = target_table
        fk["target_table"] = target_table
        # 关系 Sheet 的字段引用既可能是英文技术名，也可能是表头里的中文显示名；
        # 统一解析到技术字段名，避免中文模板声明外键时对不上列。
        source_column = _resolve_relationship_column_reference(
            source_decision, relation.get("source_column")
        )
        target_column = _resolve_relationship_column_reference(
            decisions_by_table.get(target_table), relation.get("referenced_column")
        )
        if source_column:
            fk["source_column"] = source_column
            fk["column"] = source_column
        if target_column:
            fk["referenced_column"] = target_column
            fk["target_column"] = target_column
        source_decision.setdefault("foreign_keys", []).append(fk)

    decisions, _material_report = apply_material_to_layout_decisions(
        decisions,
        structure_material,
        exclude_auxiliary_sheets=False,
    )
    return decisions


def _build_auto_excel_layout_decisions(
    file_path: str,
    header_layout: str | None = None,
) -> list[Dict[str, Any]]:
    """Build deterministic layout decisions from a real workbook."""
    return _build_auto_excel_layout_decisions_from_snapshots(
        load_sheet_snapshots(file_path),
        header_layout=header_layout,
    )


def _read_excel_header_values(
    file_path: str,
    sheet_name: str,
    header_row: int,
) -> list[Any]:
    """Read one physical Excel header row without parsing the whole sheet."""
    if not file_path or not sheet_name or header_row <= 0:
        return []
    if _is_legacy_excel_file(file_path):
        try:
            import pandas as pd
        except Exception as exc:  # pragma: no cover - runtime dependency
            raise ValueError("缺少 pandas/xlrd，无法读取旧版 Excel 表头") from exc
        raw_frame = pd.read_excel(
            file_path,
            sheet_name=sheet_name,
            header=None,
            nrows=header_row,
            dtype=object,
        )
        if len(raw_frame) < header_row:
            return []
        return list(raw_frame.iloc[header_row - 1].tolist())

    from services.connectors.smart_excel import load_streaming_xlsx_workbook

    workbook = load_streaming_xlsx_workbook(file_path, data_only=True)
    try:
        worksheet = workbook[sheet_name]
        rows = list(
            worksheet.iter_rows(
                min_row=header_row,
                max_row=header_row,
                values_only=True,
            )
        )
        return list(rows[0]) if rows else []
    except KeyError:
        return []
    finally:
        workbook.close()


def _physical_columns_for_excel_header(
    file_path: str,
    snapshot: Dict[str, Any],
    *,
    sheet_name: str,
    header_row: int,
    data_start_row: int,
) -> list[Dict[str, Any]]:
    """Build physical columns from the selected header, never from a stale auto row."""
    preview_rows = [list(row or []) for row in (snapshot.get("preview_rows") or [])]
    header_index = header_row - 1
    header_values = (
        list(preview_rows[header_index])
        if 0 <= header_index < len(preview_rows)
        else []
    )
    if not header_values:
        header_values = _read_excel_header_values(file_path, sheet_name, header_row)
    if not header_values:
        return []

    # A blank header cell is still a physical column.  Use the bounded sample
    # width so a later data row cannot silently shift the column indexes.
    sampled_width = max((len(row) for row in preview_rows), default=0)
    physical_width = max(len(header_values), sampled_width)
    header_values = list(header_values) + [None] * (physical_width - len(header_values))
    return [
        _build_excel_source_ref(
            sheet_name=sheet_name,
            header_row=header_row,
            data_start_row=data_start_row,
            column_index=column_index,
            original_name=_first_scalar_text(value) or None,
            physical_column_count=physical_width,
        )
        for column_index, value in enumerate(header_values, start=1)
    ]


def _rebuild_source_columns_from_physical_headers(
    auto_columns: list[Dict[str, Any]] | None,
    physical_columns: list[Dict[str, Any]],
    *,
    table_label: str,
) -> list[Dict[str, Any]]:
    """Reuse semantic metadata only when its physical header still matches."""
    auto_by_index = {
        int((column.get("source_ref") or {}).get("column_index")): column
        for column in (auto_columns or [])
        if isinstance(column, dict)
        and isinstance(column.get("source_ref"), dict)
        and str((column.get("source_ref") or {}).get("column_index") or "").isdigit()
    }
    used_names: set[str] = set()
    rebuilt: list[Dict[str, Any]] = []
    for index, physical in enumerate(physical_columns, start=1):
        original_name = _first_scalar_text(physical.get("original_name"))
        if not original_name:
            continue
        existing = auto_by_index.get(index)
        existing_ref = existing.get("source_ref") if isinstance(existing, dict) else {}
        if (
            isinstance(existing, dict)
            and _normalized_source_name(existing_ref.get("original_name"))
            == _normalized_source_name(original_name)
        ):
            column = dict(existing)
            column["source_ref"] = dict(physical)
            rebuilt.append(column)
            used_names.add(_first_scalar_text(column.get("name")))
            continue

        safe_name = _technical_column_name_from_source(
            original_name,
            index - 1,
            identity=physical.get("physical_key") or f"{table_label}:{index}",
            used_names=used_names,
        )
        rebuilt.append({
            "name": safe_name,
            "display_name": original_name,
            "semantic_name": original_name,
            "comment": original_name,
            "type": "string",
            "data_type": "string",
            "nullable": True,
            "primary_key": False,
            "technical_name_method": "source" if safe_name == original_name else "generated_stable_key",
            "source_ref": dict(physical),
        })
    return rebuilt


def _rebind_columns_after_header_correction(
    columns: list[Dict[str, Any]],
    physical_columns: list[Dict[str, Any]],
) -> list[Dict[str, Any]]:
    """Move explicit semantic columns onto a newly verified physical header.

    A stale structure plan may contain ``source_ref`` values from the wrong
    row.  Once the physical header is corrected, retain the Agent's semantic
    field definitions but replace only the physical coordinates and original
    source label.  Positional binding is safe here because the correction is
    made from the same Sheet and the old plan already supplied a physical
    column index (or a stable list order).
    """
    by_index = {
        int(column.get("column_index") or 0): column
        for column in physical_columns
        if int(column.get("column_index") or 0) > 0
    }
    rebound: list[Dict[str, Any]] = []
    for position, column in enumerate(columns, start=1):
        if not isinstance(column, dict):
            rebound.append(column)
            continue
        requested_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
        try:
            column_index = int(requested_ref.get("column_index") or position)
        except (TypeError, ValueError):
            column_index = position
        physical = by_index.get(column_index)
        if physical is None:
            rebound.append(column)
            continue
        next_column = dict(column)
        preserved = {
            key: value
            for key, value in requested_ref.items()
            if key not in _EXCEL_PHYSICAL_REF_FIELDS
        }
        source_ref = dict(preserved)
        source_ref.update(physical)
        next_column["source_ref"] = source_ref
        rebound.append(next_column)
    return rebound


def _compact_source_type_profile(type_evidence: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": type_evidence.get("status"),
        "recommended_type": type_evidence.get("recommended_type"),
        "non_null_count": int(type_evidence.get("non_null_count") or 0),
        "null_count": int(type_evidence.get("null_count") or 0),
        "observed_types": {
            str(key): int(value)
            for key, value in dict(type_evidence.get("observed_types") or {}).items()
            if int(value or 0) > 0
        },
        "direct_mapping_safe": bool(type_evidence.get("direct_mapping_safe")),
        "sample_values": list(type_evidence.get("sample_values") or [])[:3],
        "issue_codes": [
            str(item.get("code"))
            for item in list(type_evidence.get("issues") or [])
            if isinstance(item, dict) and str(item.get("code") or "").strip()
        ],
    }


def _sampled_column_uniqueness(values: list[Any]) -> dict[str, Any]:
    """从有界样本行计算列的唯一性信号（distinct/non_null/unique_rate）。

    未落库 Excel 没有持久化行可查，这里对证据窗口内的数据行做采样唯一性，
    供 Agent 判断「哪些列更像主键」。不是全量唯一率，但足以区分主键列
    （值几乎全唯一）与普通维度列（值高度重复）。
    """
    non_null = [v for v in values if v is not None and str(v).strip() != ""]
    distinct = len(set(str(v).strip() for v in non_null))
    unique_rate = round(distinct / len(non_null), 4) if non_null else None
    return {
        "distinct_count": distinct,
        "non_null_count": len(non_null),
        "unique_rate": unique_rate,
    }


def build_excel_source_schema_evidence(
    file_path: str,
    *,
    sample_limit: int = 3,
) -> dict[str, list[Dict[str, Any]]]:
    """Return bounded source truth using the same Excel layout detector as import.

    The returned schemas are evidence, not persisted governance schemas. Source
    sheet/header labels therefore remain unchanged, while physical column refs,
    detected header rows and bounded type evidence are attached explicitly.
    """
    snapshots = load_sheet_snapshots(file_path)
    decisions = _build_auto_excel_layout_decisions_from_snapshots(snapshots)
    snapshots_by_sheet = {
        _first_scalar_text(item.get("sheet_name")): item
        for item in snapshots
        if _first_scalar_text(item.get("sheet_name"))
    }
    schemas: list[Dict[str, Any]] = []
    source_samples: list[Dict[str, Any]] = []

    for decision in decisions:
        sheet_name = _first_scalar_text(
            decision.get("sheet_name"),
            decision.get("table_ref"),
        )
        snapshot = snapshots_by_sheet.get(sheet_name) or {}
        preview_rows = [list(row or []) for row in (snapshot.get("preview_rows") or [])]
        width = max((len(row) for row in preview_rows), default=0)
        if width:
            preview_rows = [row + [None] * (width - len(row)) for row in preview_rows]
        data_start_row = max(1, int(decision.get("data_start_row") or 1))
        data_rows = preview_rows[data_start_row - 1 :]

        evidence_columns: list[Dict[str, Any]] = []
        for column in decision.get("columns") or []:
            if not isinstance(column, dict):
                continue
            source_ref = dict(column.get("source_ref") or {})
            column_index = int(source_ref.get("column_index") or 0)
            original_name = _first_scalar_text(source_ref.get("original_name"))
            if not original_name or column_index <= 0:
                continue
            values = [
                row[column_index - 1] if column_index <= len(row) else None
                for row in data_rows
            ]
            type_evidence = analyze_field_type(values, source_kind="excel")
            technical_name = _first_scalar_text(column.get("name"))
            technical_name_method = str(
                column.get("technical_name_method")
                or ("source" if technical_name == original_name else "generated_stable_key")
            )
            uniqueness = _sampled_column_uniqueness(values)
            evidence_columns.append({
                "name": original_name,
                "technical_name": technical_name,
                "technical_name_method": technical_name_method,
                "display_name": original_name,
                "semantic_name": original_name,
                "comment": original_name,
                "type": type_evidence["recommended_type"],
                "data_type": type_evidence["recommended_type"],
                "source_type_profile": _compact_source_type_profile(type_evidence),
                "type_validation_status": type_evidence["status"],
                "nullable": True,
                "primary_key": bool(column.get("primary_key")),
                # 采样唯一性信号：供 Agent 判断哪些列更像主键（未落库 Excel 无持久化行）
                "unique_rate": uniqueness.get("unique_rate"),
                "distinct_count": uniqueness.get("distinct_count"),
                "non_null_count": uniqueness.get("non_null_count"),
                "technical_name_ready": True,
                "source_ref": source_ref,
            })

        sample_rows: list[Dict[str, Any]] = []
        for row in data_rows:
            sample = row_to_json_safe({
                str(column["name"]): row[int(column["source_ref"]["column_index"]) - 1]
                if int(column["source_ref"]["column_index"]) <= len(row)
                else None
                for column in evidence_columns
            })
            sample = {
                key: value[:200]
                if isinstance(value, str) and len(value) > 200
                else value
                for key, value in sample.items()
            }
            if any(value is not None and str(value).strip() for value in sample.values()):
                sample_rows.append(sample)
            if len(sample_rows) >= max(0, int(sample_limit)):
                break

        schemas.append({
            "schema_name": None,
            "table_name": sheet_name,
            "table_ref": sheet_name,
            "display_name": sheet_name,
            "comment": sheet_name,
            "columns": evidence_columns,
            "foreign_keys": list(decision.get("foreign_keys") or []),
            "row_count": decision.get("row_count"),
            "source_layout": {
                "header_row": int(decision.get("header_row") or 1),
                "data_start_row": data_start_row,
            },
            "technical_name_mapping_required_count": 0,
            "generated_technical_name_count": sum(
                1
                for column in evidence_columns
                if column.get("technical_name_method") != "source"
            ),
        })
        source_samples.append({
            "table_name": sheet_name,
            "rows": sample_rows,
        })

    return {
        "schemas": schemas,
        "source_samples": source_samples,
    }


def _align_excel_layout_decisions_with_auto_detected_rows(
    file_path: str,
    layout_decisions: list[Dict[str, Any]] | None,
) -> list[Dict[str, Any]]:
    """Correct row-position metadata when an Excel template has type/comment rows.

    Agent decisions remain the semantic source for table/column names. The
    workbook remains the deterministic source for physical row positions, so a
    type row or Chinese description row cannot be imported as business data.
    """
    if not layout_decisions:
        return []
    try:
        snapshots = load_sheet_snapshots(file_path)
        auto_decisions = _build_auto_excel_layout_decisions_from_snapshots(snapshots)
    except Exception as exc:
        logger.warning("[Activity] Excel 自动行号校验失败，沿用 Agent 布局: %s", exc)
        return layout_decisions

    row_count_by_sheet = {
        _first_scalar_text(snapshot.get("sheet_name")).strip().lower(): int(
            snapshot.get("row_count") or 0
        )
        for snapshot in snapshots
        if isinstance(snapshot, dict)
        and _first_scalar_text(snapshot.get("sheet_name")).strip()
    }
    preview_rows_by_sheet = {
        _first_scalar_text(snapshot.get("sheet_name")).strip().lower(): list(
            snapshot.get("preview_rows") or []
        )
        for snapshot in snapshots
        if isinstance(snapshot, dict)
        and _first_scalar_text(snapshot.get("sheet_name")).strip()
    }
    snapshot_by_sheet = {
        _first_scalar_text(snapshot.get("sheet_name")).strip().lower(): snapshot
        for snapshot in snapshots
        if isinstance(snapshot, dict)
        and _first_scalar_text(snapshot.get("sheet_name")).strip()
    }

    def _key_values(item: Dict[str, Any]) -> set[str]:
        return {
            value
            for raw in (item.get("sheet_name"), item.get("table_ref"), item.get("source_table"), item.get("display_name"))
            for value in [_first_scalar_text(raw).strip().lower()]
            if value
        }

    auto_by_key: dict[str, Dict[str, Any]] = {}
    for auto in auto_decisions:
        for key in _key_values(auto):
            auto_by_key[key] = auto

    aligned: list[Dict[str, Any]] = []
    for decision in layout_decisions:
        if not isinstance(decision, dict):
            aligned.append(decision)
            continue
        matched_auto = next((auto_by_key.get(key) for key in _key_values(decision) if auto_by_key.get(key)), None)
        if not matched_auto:
            aligned.append(decision)
            continue
        auto_header = matched_auto.get("header_row")
        auto_data_start = matched_auto.get("data_start_row")
        if auto_header is None or auto_data_start is None:
            aligned.append(decision)
            continue
        next_decision = dict(decision)
        explicit_header_row = decision.get("header_row") is not None
        explicit_data_start_row = decision.get("data_start_row") is not None
        selected_sheet_key = _first_scalar_text(
            decision.get("sheet_name"),
            decision.get("table_ref"),
            matched_auto.get("sheet_name"),
        ).strip().lower()
        selected_preview_rows = preview_rows_by_sheet.get(selected_sheet_key, [])
        original_header_row = int(decision.get("header_row") or 0) if explicit_header_row else None
        header_was_corrected = False
        if (
            explicit_header_row
            and original_header_row
            and int(auto_header) > original_header_row
            and original_header_row <= len(selected_preview_rows)
            and int(auto_header) <= len(selected_preview_rows)
        ):
            explicit_values = selected_preview_rows[original_header_row - 1]
            detected_values = selected_preview_rows[int(auto_header) - 1]
            explicit_data_ratio = _row_ratio(explicit_values, _looks_like_data_value)
            explicit_encoded_ratio = _row_ratio(explicit_values, _looks_like_encoded_identifier)
            explicit_technical_ratio = _row_ratio(explicit_values, _is_technical_name)
            detected_data_ratio = _row_ratio(detected_values, _looks_like_data_value)
            detected_technical_ratio = _row_ratio(detected_values, _is_technical_name)
            detected_label_ratio = _row_ratio(detected_values, _looks_like_header_label)
            explicit_label_ratio = _row_ratio(explicit_values, _looks_like_header_label)
            explicit_width = len(_non_empty_values(explicit_values))
            repeated_prior_rows = sum(
                1
                for prior_row in selected_preview_rows[: int(auto_header) - 1]
                if len(_non_empty_values(prior_row)) == explicit_width
            )
            explicit_row_is_data = (
                explicit_encoded_ratio > 0.0
                or explicit_data_ratio > 0.0
                or (
                    explicit_technical_ratio < 0.5
                    and detected_technical_ratio >= 0.6
                    and repeated_prior_rows >= 2
                )
            )
            # Agent plans generated from an old/short preview commonly point
            # to the first business row. Correct only when the explicit row
            # visibly contains data and the later detector row is a cleaner
            # header. A valid user-selected header remains authoritative.
            if (
                explicit_row_is_data
                and detected_data_ratio == 0.0
                and detected_label_ratio >= explicit_label_ratio
            ):
                next_decision["header_row_corrected_from"] = original_header_row
                next_decision["header_row_correction_reason"] = (
                    "显式表头行包含编码型业务数据，已采用 Excel 物理表头检测结果"
                )
                header_was_corrected = True
        next_decision["header_row"] = int(
            auto_header if header_was_corrected else (
                decision.get("header_row") if explicit_header_row else auto_header
            )
        )
        if explicit_data_start_row and not header_was_corrected:
            next_decision["data_start_row"] = int(decision["data_start_row"])
        elif explicit_header_row and not header_was_corrected:
            # A user-selected physical header establishes the layout anchor.
            # Do not inherit a stale auto-detected data row from another
            # candidate header (for example a later English row in a
            # code-heavy sheet). Derive any type/comment rows relative to the
            # selected header in the same bounded evidence window.
            derived_data_start, _derived_display_row = _layout_rows_after_header(
                selected_preview_rows,
                next_decision["header_row"] - 1,
            )
            next_decision["data_start_row"] = int(derived_data_start)
        else:
            next_decision["data_start_row"] = int(auto_data_start)
        next_decision["sheet_name"] = _first_scalar_text(
            decision.get("sheet_name"),
            matched_auto.get("sheet_name"),
            matched_auto.get("table_ref"),
        )
        next_decision["table_ref"] = _first_scalar_text(
            decision.get("table_ref"),
            matched_auto.get("table_ref"),
            next_decision.get("sheet_name"),
        )
        if next_decision["data_start_row"] <= next_decision["header_row"]:
            raise ValueError(
                f"Excel Sheet {next_decision['sheet_name']} 的 data_start_row 必须大于 header_row"
            )
        sheet_row_count = row_count_by_sheet.get(
            _first_scalar_text(next_decision.get("sheet_name")).strip().lower(), 0
        )
        # 合法模板可以仅含表头：数据区紧接最后一行已声明的表头元数据时为零行，
        # 不能把任意越界起点（或跳过现有业务行）都放行。
        last_header_row = max(
            next_decision["header_row"],
            int(next_decision.get("type_row") or 0),
            int(next_decision.get("display_row") or 0),
        )
        header_only_sheet = (
            sheet_row_count == last_header_row
            and next_decision["data_start_row"] == sheet_row_count + 1
        )
        if (
            sheet_row_count
            and next_decision["data_start_row"] > sheet_row_count
            and not header_only_sheet
        ):
            raise ValueError(
                f"Excel Sheet {next_decision['sheet_name']} 的 data_start_row "
                f"超出 Sheet 行数 {sheet_row_count}"
            )
        if decision.get("header_row") is not None and not header_was_corrected:
            preview_rows = preview_rows_by_sheet.get(
                _first_scalar_text(next_decision.get("sheet_name")).strip().lower(), []
            )
            header_index = next_decision["header_row"] - 1
            explicit_header_values = (
                preview_rows[header_index]
                if 0 <= header_index < len(preview_rows)
                else []
            )
            if (
                next_decision["header_row"] != int(auto_header)
                and _row_ratio(explicit_header_values, _looks_like_type_token) >= 0.5
            ):
                raise ValueError(
                    f"Excel Sheet {next_decision['sheet_name']} 的显式 header_row "
                    "指向字段类型元数据行，与实际表头冲突"
                )
        agent_table_name = _first_scalar_text(decision.get("table_name"))
        source_table_name = _first_scalar_text(matched_auto.get("source_table_name"))
        if source_table_name and _is_technical_name(source_table_name):
            next_decision["table_name"] = source_table_name
            next_decision["technical_name_method"] = "source"
        elif not _is_technical_name(agent_table_name) or _is_generic_file_table_name(agent_table_name):
            next_decision["table_name"] = _first_scalar_text(
                matched_auto.get("table_name"),
                agent_table_name,
                next_decision.get("sheet_name"),
            )
        # 数据行数 = 物理 Sheet 行数 - data_start_row + 1。这里必须用物理行数
        # （``row_count_by_sheet``，来自 snapshot 的 ``_max_row``，含表头/类型/注释行），
        # 不能用 ``matched_auto.row_count``——它已经是「数据行数」（auto 决策在
        # ``_build_auto_excel_layout_decisions_from_snapshots`` 里已做过一次
        # ``- data_start_row + 1``），再减一次会把三行表头扣两遍（项目 46 ds70 每表少 3 行）。
        if sheet_row_count:
            next_decision["row_count"] = max(
                0,
                int(sheet_row_count) - next_decision["data_start_row"] + 1,
            )
        if matched_auto.get("foreign_keys") and not next_decision.get("foreign_keys"):
            next_decision["foreign_keys"] = matched_auto.get("foreign_keys")

        selected_sheet_key = _first_scalar_text(
            next_decision.get("sheet_name")
        ).strip().lower()
        selected_snapshot = snapshot_by_sheet.get(selected_sheet_key, {})
        physical_columns = _physical_columns_for_excel_header(
            file_path,
            selected_snapshot,
            sheet_name=next_decision["sheet_name"],
            header_row=next_decision["header_row"],
            data_start_row=next_decision["data_start_row"],
        )
        if not physical_columns:
            raise ValueError(
                f"Excel Sheet {next_decision['sheet_name']} 无法读取 header_row="
                f"{next_decision['header_row']} 的真实表头"
            )

        columns = next_decision.get("columns")
        if isinstance(columns, str) and columns in {"from_source", "__from_source__"}:
            auto_columns = matched_auto.get("columns")
            if isinstance(auto_columns, list) and auto_columns:
                columns = _rebuild_source_columns_from_physical_headers(
                    auto_columns,
                    physical_columns,
                    table_label=_first_scalar_text(
                        next_decision.get("display_name"),
                        next_decision.get("table_name"),
                        next_decision.get("sheet_name"),
                    ),
                )
                columns = _apply_compact_column_name_mappings(
                    columns,
                    next_decision.get("column_name_mappings"),
                    table_label=_first_scalar_text(
                        next_decision.get("display_name"),
                        next_decision.get("table_name"),
                        next_decision.get("sheet_name"),
                    ),
                )
                semantic_map = next_decision.get("column_type_semantics")
                if isinstance(semantic_map, dict):
                    for semantic_name in semantic_map:
                        if _semantic_key_matches_any_column(semantic_name, columns):
                            continue
                        placeholder_match = re.fullmatch(r"col_(\d+)", str(semantic_name), re.IGNORECASE)
                        if not placeholder_match:
                            continue
                        physical_index = int(placeholder_match.group(1))
                        physical_column = next(
                            (
                                column
                                for column in physical_columns
                                if int(column.get("column_index") or 0) == physical_index
                            ),
                            None,
                        )
                        if physical_column is None or _first_scalar_text(physical_column.get("original_name")):
                            continue
                        columns.append(
                            {
                                "name": semantic_name,
                                "display_name": semantic_name,
                                "semantic_name": semantic_name,
                                "comment": semantic_name,
                                "type": "string",
                                "nullable": True,
                                "primary_key": False,
                                "source_ref": dict(physical_column),
                            }
                        )
                    columns.sort(
                        key=lambda column: int(
                            (column.get("source_ref") or {}).get("column_index") or 0
                        )
                    )
                    matched_semantic_keys: set[str] = set()
                    for column in columns:
                        semantic_definition = _semantic_for_column(semantic_map, column)
                        if semantic_definition is None:
                            continue
                        column["type_semantics"] = dict(semantic_definition)
                        matched_semantic_keys.update(_semantic_keys_for_column(semantic_map, column))
                    unmatched_semantics = [
                        key
                        for key in semantic_map
                        if key not in matched_semantic_keys
                        and not _semantic_key_matches_any_column(key, columns)
                    ]
                    if unmatched_semantics:
                        next_decision["column_type_semantics_unmatched"] = unmatched_semantics
                next_decision["columns"] = columns
        if isinstance(columns, list):
            if header_was_corrected:
                columns = _rebind_columns_after_header_correction(
                    columns,
                    physical_columns,
                )
            next_columns = []
            used_physical_indexes: set[int] = set()
            for column in columns:
                if not isinstance(column, dict):
                    next_columns.append(column)
                    continue
                next_column = dict(column)
                source_ref = _bind_excel_column_source_ref(next_column, physical_columns)
                source_ref["header_row"] = next_decision["header_row"]
                source_ref["data_start_row"] = next_decision["data_start_row"]
                source_ref["physical_key"] = _excel_physical_key(
                    source_ref["sheet_name"],
                    source_ref["header_row"],
                    source_ref["column_index"],
                )
                physical_index = int(source_ref["column_index"])
                if physical_index in used_physical_indexes:
                    raise ValueError(
                        f"Excel 物理第 {physical_index} 列被多个目标字段重复使用，已拒绝写入"
                    )
                used_physical_indexes.add(physical_index)
                next_column["source_ref"] = source_ref
                next_columns.append(next_column)
            next_decision["columns"] = next_columns
            contract_errors = _excel_source_contract_errors(
                next_columns,
                physical_headers={
                    (
                        next_decision["sheet_name"],
                        next_decision["header_row"],
                    ): [
                        column.get("original_name")
                        for column in physical_columns
                    ]
                },
            )
            if contract_errors:
                raise ValueError(
                    "Excel 物理列契约校验失败：" + "；".join(contract_errors[:8])
                )
        aligned.append(next_decision)
    return aligned


def _filter_callable_kwargs(func, kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Pass only kwargs accepted by a connector method unless it supports **kwargs."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return kwargs
    parameters = signature.parameters
    if any(param.kind == inspect.Parameter.VAR_KEYWORD for param in parameters.values()):
        return kwargs
    return {key: value for key, value in kwargs.items() if key in parameters}


def _normalize_preview_rows(raw_rows: Any) -> list[Dict[str, Any]]:
    """Normalize connector preview output to row-oriented dictionaries."""
    if not raw_rows:
        return []
    if isinstance(raw_rows, dict):
        values = list(raw_rows.values())
        row_count = max((len(value) for value in values if isinstance(value, list)), default=0)
        rows = []
        for index in range(row_count):
            rows.append({
                str(column): (value[index] if isinstance(value, list) and index < len(value) else value)
                for column, value in raw_rows.items()
            })
        return rows
    return [dict(row or {}) for row in raw_rows]


def _remap_rows_to_schema_columns(raw_rows: list[Dict[str, Any]], columns: Any) -> list[Dict[str, Any]]:
    """Map connector row keys to Agent-produced schema column names by column order."""
    if not raw_rows or not isinstance(columns, list):
        return raw_rows
    ordered_columns = [
        column
        for column in columns
        if isinstance(column, dict) and str(column.get("name") or "").strip()
    ]
    if not ordered_columns:
        return raw_rows
    remapped: list[Dict[str, Any]] = []
    fallback_offset = 0
    if raw_rows:
        first_values = [list(row.values())[0] for row in raw_rows if isinstance(row, dict) and row]
        empty_first_values = [
            value
            for value in first_values
            if value is None or str(value).strip() == ""
        ]
        first_row_keys = list(raw_rows[0].keys()) if isinstance(raw_rows[0], dict) else []
        if (
            len(first_row_keys) == len(ordered_columns) + 1
            and first_values
            and len(empty_first_values) / max(1, len(first_values)) >= 0.8
        ):
            fallback_offset = 1
    for row in raw_rows:
        if not isinstance(row, dict):
            remapped.append(row)
            continue
        keys = list(row.keys())
        next_row: Dict[str, Any] = {}
        for fallback_index, column in enumerate(ordered_columns):
            source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
            raw_index = source_ref.get("column_index")
            try:
                source_index = int(raw_index) - 1 if raw_index is not None else fallback_index + fallback_offset
            except (TypeError, ValueError):
                source_index = fallback_index + fallback_offset
            if source_index < 0 or source_index >= len(keys):
                continue
            next_row[str(column["name"])] = row.get(keys[source_index])
        remapped.append(next_row if next_row else row)
    return remapped


def _excel_source_contract_errors(
    columns: Any,
    *,
    file_path: str | None = None,
    physical_headers: Dict[tuple[str, int], list[Any]] | None = None,
) -> list[str]:
    if not isinstance(columns, list) or not columns:
        return ["Excel 表缺少字段定义"]

    errors: list[str] = []
    used_indexes: set[int] = set()
    used_keys: set[str] = set()
    table_identity: tuple[str, int, int, int] | None = None
    header_cache: dict[tuple[str, int], list[Any]] = dict(physical_headers or {})

    for position, column in enumerate(columns):
        if not isinstance(column, dict) or not str(column.get("name") or "").strip():
            errors.append(f"第 {position + 1} 个字段定义无效")
            continue
        if is_platform_synthetic_field(column):
            # 平台合成身份/连接字段（__datagov_row_key / __datagov_join_*）
            # 没有 Excel 物理列来源，由平台在行物化后计算写入，不属于物理列契约范围
            continue
        column_name = str(column["name"])
        source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
        if source_ref.get("source_kind") != _EXCEL_SOURCE_KIND:
            errors.append(f"字段 {column_name} 缺少 Excel 物理列来源")
            continue
        try:
            contract_version = int(source_ref.get("contract_version"))
            column_index = int(source_ref.get("column_index"))
            header_row = int(source_ref.get("header_row"))
            data_start_row = int(source_ref.get("data_start_row"))
            physical_column_count = int(source_ref.get("physical_column_count"))
        except (TypeError, ValueError):
            errors.append(f"字段 {column_name} 的 Excel 物理列坐标不是有效整数")
            continue
        sheet_name = str(source_ref.get("sheet_name") or "").strip()
        physical_key = str(source_ref.get("physical_key") or "").strip()
        if contract_version != _EXCEL_SOURCE_CONTRACT_VERSION:
            errors.append(f"字段 {column_name} 的 Excel 物理列契约版本无效")
        if not sheet_name or header_row <= 0 or data_start_row <= header_row:
            errors.append(f"字段 {column_name} 的 Sheet 或数据区坐标无效")
        if column_index <= 0 or physical_column_count <= 0 or column_index > physical_column_count:
            errors.append(f"字段 {column_name} 的物理列索引越界：{column_index}/{physical_column_count}")
        expected_key = _excel_physical_key(sheet_name, header_row, column_index)
        if physical_key != expected_key:
            errors.append(f"字段 {column_name} 的 physical_key 与物理坐标不一致")
        if "original_name" not in source_ref:
            errors.append(f"字段 {column_name} 缺少原始物理表头")
        header_key = (sheet_name, header_row)
        if file_path and header_key not in header_cache:
            header_cache[header_key] = _read_excel_header_values(
                file_path,
                sheet_name,
                header_row,
            )
        actual_headers = header_cache.get(header_key) or []
        if actual_headers and column_index <= len(actual_headers):
            actual_name = _normalized_source_name(actual_headers[column_index - 1])
            persisted_name = _normalized_source_name(source_ref.get("original_name"))
            if actual_name != persisted_name:
                errors.append(
                    f"字段 {column_name} 的 original_name 与 Excel 真实表头不一致："
                    f"第 {column_index} 列应为 {actual_headers[column_index - 1]!s}"
                )
        if column_index in used_indexes:
            errors.append(f"Excel 物理第 {column_index} 列被多个目标字段重复使用")
        if physical_key in used_keys:
            errors.append(f"Excel 物理列 {physical_key} 被多个目标字段重复使用")
        used_indexes.add(column_index)
        used_keys.add(physical_key)

        identity = (sheet_name, header_row, data_start_row, physical_column_count)
        if table_identity is None:
            table_identity = identity
        elif identity != table_identity:
            errors.append(f"字段 {column_name} 与同表其他字段的 Excel 数据区不一致")

    return errors


def _require_excel_source_contract(columns: Any) -> None:
    errors = _excel_source_contract_errors(columns)
    if errors:
        raise ValueError("Excel 物理列契约校验失败：" + "；".join(errors[:8]))


def is_excel_source_contract_valid(columns: Any) -> bool:
    return not _excel_source_contract_errors(columns)


def _remap_physical_rows_to_schema_columns(raw_rows: list[Any], columns: Any) -> list[Dict[str, Any]]:
    _require_excel_source_contract(columns)
    ordered_columns = [column for column in columns if isinstance(column, dict)]
    expected_width = int(next(
        column["source_ref"]["physical_column_count"]
        for column in ordered_columns
        if column.get("synthetic") is not True
    ))
    remapped: list[Dict[str, Any]] = []
    for row_index, row in enumerate(raw_rows):
        if not isinstance(row, (list, tuple)):
            raise ValueError(f"Excel 第 {row_index + 1} 条物理行不是位置数组")
        if len(row) < expected_width:
            raise ValueError(
                f"Excel 第 {row_index + 1} 条物理行只有 {len(row)} 列，少于表头定义的 {expected_width} 列"
            )
        next_row: Dict[str, Any] = {}
        for column in ordered_columns:
            if is_platform_synthetic_field(column):
                # 平台合成身份/连接字段由行物化后计算写入，不映射 Excel 物理列
                continue
            source_index = int(column["source_ref"]["column_index"]) - 1
            next_row[str(column["name"])] = row[source_index]
        remapped.append(next_row)
    return remapped


def _first_scalar_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, (list, tuple, set)):
            for item in value:
                text = _first_scalar_text(item)
                if text:
                    return text
            continue
        if isinstance(value, dict):
            for key in ("name", "value", "text", "sheet_name", "table_ref"):
                text = _first_scalar_text(value.get(key))
                if text:
                    return text
            continue
        if not isinstance(value, (str, int, float, bool)) and hasattr(value, "value"):
            text = _first_scalar_text(getattr(value, "value", None))
            if text:
                return text
        if value is None:
            continue
        # 不能用 ``value or ""``：整数 0 / 0.0 / False 都是**真实单元格值**，用 or 会把
        # 它们当成空格。项目 109「数据质量检查」Sheet 的表头行被推断成第 9 行，就是
        # 因为该行第 3 列的 0 被抹掉后，这一行在表头打分里显得比真表头行更「干净」。
        text = value.strip() if isinstance(value, str) else str(value).strip()
        if text:
            return text
    return ""


def _fill_file_field_semantic_description_fallback(
    layout_decisions: list[Dict[str, Any]] | None,
) -> None:
    """文件源确定性兜底：字段缺 semantic_description 时用 display_name 填充。

    关系型源用数据库列注释兜底（apply_deterministic_field_semantics），文件源
    （excel/csv/json/parquet）没有列注释，AI 语义增强又默认关闭；若不在确定性
    路径补 semantic_description，semantic_fields_complete 恒为 0、semantic_status
    恒 pending，治理待办会误报「部分数据源尚未完成全量结构识别」。这里只在为空时
    补，不覆盖来源依据/物化依据已写入的真实语义描述。
    """
    for decision in layout_decisions or []:
        if not isinstance(decision, dict):
            continue
        for column in decision.get("columns") or []:
            if not isinstance(column, dict):
                continue
            if _first_scalar_text(column.get("semantic_description")):
                continue
            fallback = _first_scalar_text(
                column.get("display_name"),
                column.get("semantic_name"),
                column.get("name"),
            )
            if fallback:
                column["semantic_description"] = fallback


def _normalize_layout_decisions(layout_decisions: list[Dict[str, Any]] | None) -> list[Dict[str, Any]]:
    """Normalize Agent-supplied file layout decisions.

    This function validates execution metadata only. It does not infer which
    sheets/blocks are business tables and does not translate semantic names.
    """
    if not layout_decisions:
        return []
    if isinstance(layout_decisions, str):
        raise ValueError("layout_decisions 必须是数组，不能是 JSON 字符串；大内容请通过 layout_decisions_file 提交")
    if not isinstance(layout_decisions, list):
        raise ValueError("layout_decisions 必须是数组")
    normalized: list[Dict[str, Any]] = []
    used_table_names: set[str] = set()
    for index, item in enumerate(layout_decisions):
        if not isinstance(item, dict):
            continue
        table_name = _first_scalar_text(item.get("table_name"))
        sheet_name = _first_scalar_text(item.get("sheet_name"), item.get("table_ref"), item.get("source_table"))
        include_as_table = item.get("include_as_table")
        if include_as_table is None:
            include_as_table = item.get("persist_as_table")
        if include_as_table is False:
            if not sheet_name:
                raise ValueError(f"layout_decisions[{index}] 标记为不落表时必须提供 sheet_name/table_ref/source_table")
            sheet_role = _first_scalar_text(item.get("sheet_role"))
            reason = _first_scalar_text(item.get("reason"))
            if sheet_role != "auxiliary_evidence" or not reason:
                raise ValueError(
                    f"layout_decisions[{index}] 标记为不落表时必须提供 "
                    "sheet_role=auxiliary_evidence 和非空 reason"
                )
            normalized_item = dict(item)
            normalized_item["include_as_table"] = False
            normalized_item["sheet_name"] = sheet_name
            normalized_item["table_ref"] = _first_scalar_text(item.get("table_ref"), sheet_name)
            normalized_item["sheet_role"] = sheet_role
            normalized_item["reason"] = reason
            normalized_item.setdefault("columns", [])
            normalized.append(normalized_item)
            continue
        columns = item.get("columns")
        is_compact_columns = isinstance(columns, str) and columns in {"from_source", "__from_source__"}
        if not table_name:
            table_name = sheet_name or _first_scalar_text(item.get("display_name")) or f"table_{index + 1}"
        if not is_compact_columns and (not isinstance(columns, list) or not columns):
            raise ValueError(f"layout_decisions[{index}] 缺少 table_name 或 columns")
        if not _is_technical_name(table_name) or _is_generic_file_table_name(table_name):
            table_name, table_name_method = technical_name_from_source(
                table_name,
                prefix="table",
                identity=sheet_name or index + 1,
            )
        else:
            table_name_method = str(
                item.get("technical_name_method") or "source"
            )
        table_name = unique_technical_name(
            table_name,
            used_names=used_table_names,
            identity=sheet_name or index + 1,
        )
        table_display_name = _table_semantic_label(item) or sheet_name or table_name
        if not table_display_name:
            raise ValueError(
                f"layout_decisions[{index}] 缺少表中文语义名；"
                "请把表中文名写入 display_name 或 table_comment。"
            )
        header_row = item.get("header_row")
        data_start_row = item.get("data_start_row")
        try:
            header_row = int(header_row) if header_row is not None else None
            data_start_row = int(data_start_row) if data_start_row is not None else None
        except (TypeError, ValueError) as exc:
            raise ValueError(f"layout_decisions[{index}] 的 header_row/data_start_row 必须是数字") from exc
        column_type_semantics = item.get("column_type_semantics")
        normalized_column_type_semantics = None
        if column_type_semantics is not None:
            if not isinstance(column_type_semantics, dict) or not column_type_semantics:
                raise ValueError(
                    f"layout_decisions[{index}].column_type_semantics 必须是非空字段映射对象"
                )
            normalized_column_type_semantics = {}
            for field_name, semantics in column_type_semantics.items():
                normalized_field_name = str(field_name or "").strip()
                if not normalized_field_name:
                    raise ValueError(
                        f"layout_decisions[{index}].column_type_semantics 包含空字段名"
                    )
                try:
                    normalized_column_type_semantics[normalized_field_name] = normalize_agent_type_semantics(semantics)
                except ValueError as exc:
                    raise ValueError(
                        f"layout_decisions[{index}].column_type_semantics.{normalized_field_name}: {exc}"
                    ) from exc
        column_name_mappings = item.get("column_name_mappings")
        normalized_column_name_mappings = None
        if column_name_mappings is not None:
            if not isinstance(column_name_mappings, dict) or not column_name_mappings:
                raise ValueError(
                    f"layout_decisions[{index}].column_name_mappings 必须是非空来源字段映射对象"
                )
            normalized_column_name_mappings = {}
            used_target_names: set[str] = set()
            for source_name, target_name in column_name_mappings.items():
                normalized_source_name = str(source_name or "").strip()
                normalized_target_name = str(target_name or "").strip()
                if not normalized_source_name:
                    raise ValueError(
                        f"layout_decisions[{index}].column_name_mappings 包含空来源字段名"
                    )
                if (
                    not _is_technical_name(normalized_target_name)
                    or normalized_target_name in _NON_TECHNICAL_HEADER_NAMES
                    or _GENERIC_FILE_COLUMN_NAME_RE.match(normalized_target_name)
                ):
                    raise ValueError(
                        f"layout_decisions[{index}].column_name_mappings.{normalized_source_name} "
                        f"必须映射到稳定英文技术名，当前值：{normalized_target_name}"
                    )
                if normalized_target_name in used_target_names:
                    raise ValueError(
                        f"layout_decisions[{index}].column_name_mappings 产生重复英文技术名："
                        f"{normalized_target_name}"
                    )
                used_target_names.add(normalized_target_name)
                normalized_column_name_mappings[normalized_source_name] = normalized_target_name
        if is_compact_columns:
            normalized_item = dict(item)
            normalized_item["table_name"] = table_name
            normalized_item["technical_name_method"] = table_name_method
            normalized_item["display_name"] = table_display_name
            normalized_item.setdefault("table_comment", table_display_name)
            normalized_item["sheet_name"] = sheet_name or table_name
            normalized_item["table_ref"] = _first_scalar_text(item.get("table_ref"), sheet_name, table_name)
            normalized_item["columns"] = columns
            if normalized_column_type_semantics is not None:
                normalized_item["column_type_semantics"] = normalized_column_type_semantics
            if normalized_column_name_mappings is not None:
                normalized_item["column_name_mappings"] = normalized_column_name_mappings
            normalized.append(normalized_item)
            continue
        normalized_columns = []
        used_column_names: set[str] = set()
        for col_index, column in enumerate(columns):
            if not isinstance(column, dict):
                raise ValueError(f"layout_decisions[{index}].columns[{col_index}] 必须是对象")
            raw_name = str(column.get("name") or "").strip()
            col_source_ref = dict(column.get("source_ref") or {})
            source_label = _first_scalar_text(
                col_source_ref.get("original_name"),
                raw_name,
                column.get("display_name"),
                column.get("semantic_name"),
                column.get("comment"),
                f"field_{col_index + 1}",
            )
            if (
                not raw_name
                or raw_name in _NON_TECHNICAL_HEADER_NAMES
                or not _is_technical_name(raw_name)
                or _GENERIC_FILE_COLUMN_NAME_RE.match(raw_name)
            ):
                name, name_method = technical_name_from_source(
                    source_label,
                    prefix="field",
                    identity=(
                        col_source_ref.get("physical_key")
                        or f"{sheet_name or table_name}:{col_index + 1}"
                    ),
                )
            else:
                name = raw_name
                name_method = str(
                    column.get("technical_name_method") or "source"
                )
            name = unique_technical_name(
                name,
                used_names=used_column_names,
                identity=(
                    col_source_ref.get("physical_key")
                    or f"{sheet_name or table_name}:{col_index + 1}"
                ),
            )
            semantic_label = _first_scalar_text(
                column.get("display_name"),
                column.get("semantic_name"),
                column.get("comment"),
                col_source_ref.get("original_name"),
                raw_name,
            )
            if not semantic_label:
                semantic_label = name
            if sheet_name:
                col_source_ref.setdefault("sheet_name", sheet_name)
            if header_row is not None:
                col_source_ref.setdefault("header_row", header_row)
            if data_start_row is not None:
                col_source_ref.setdefault("data_start_row", data_start_row)
            normalized_column = dict(column)
            normalized_column["name"] = name
            normalized_column["technical_name_method"] = name_method
            if "type_semantics" in column:
                try:
                    normalized_column["type_semantics"] = normalize_agent_type_semantics(
                        column.get("type_semantics")
                    )
                except ValueError as exc:
                    raise ValueError(
                        f"layout_decisions[{index}].columns[{col_index}].type_semantics: {exc}"
                    ) from exc
            normalized_column.setdefault("type", column.get("data_type") or "string")
            normalized_column.setdefault("nullable", True)
            normalized_column.setdefault("primary_key", False)
            normalized_column["source_ref"] = col_source_ref
            normalized_columns.append(normalized_column)
        normalized_item = dict(item)
        normalized_item["table_name"] = table_name
        normalized_item["display_name"] = table_display_name
        normalized_item.setdefault("table_comment", table_display_name)
        normalized_item["sheet_name"] = sheet_name or table_name
        normalized_item["table_ref"] = _first_scalar_text(item.get("table_ref"), sheet_name, table_name)
        normalized_item["columns"] = normalized_columns
        normalized.append(normalized_item)
    return normalized


def _include_layout_decision_as_table(decision: Any) -> bool:
    if not isinstance(decision, dict):
        return True
    return decision.get("include_as_table") is not False and decision.get("persist_as_table") is not False


def _is_proven_semantic_material_only(
    material: dict[str, Any] | None,
    existing_table_schemas: list[Any] | None,
) -> bool:
    """Only classify a plan as material-only when the whole workbook proves it."""
    if material is None:
        # Legacy callers without a readable workbook have no business schema
        # to preserve; retain the established material-only behavior.
        return not existing_table_schemas
    return str(material.get("classification") or "").strip().lower() == "semantic_only"


def _schema_attr(schema: Any, key: str, default: Any = None) -> Any:
    if isinstance(schema, dict):
        return schema.get(key, default)
    return getattr(schema, key, default)


def _has_non_technical_schema_names(table_schemas: list[Any]) -> bool:
    for table in table_schemas or []:
        table_name = str(_schema_attr(table, "table_name", "") or "").strip()
        if table_name and not _is_technical_name(table_name):
            return True
        for column in (_schema_attr(table, "columns", []) or []):
            column_name = str(_schema_attr(column, "name", "") or _schema_attr(column, "column_name", "") or "").strip()
            if column_name and not _is_technical_name(column_name):
                return True
    return False


def build_shared_field_evidence(table_schemas: list[Any]) -> list[dict[str, Any]]:
    """Return repeated physical/source fields without assigning relationship semantics."""

    occurrences: dict[str, dict[str, Any]] = {}
    for table in table_schemas or []:
        table_name = _first_scalar_text(
            _schema_attr(table, "table_name", ""),
            _schema_attr(table, "table_ref", ""),
        )
        if not table_name:
            continue
        seen_in_table: set[str] = set()
        for column in (_schema_attr(table, "columns", []) or []):
            source_ref = _schema_attr(column, "source_ref", {})
            source_ref = source_ref if isinstance(source_ref, dict) else {}
            field_name = _first_scalar_text(
                source_ref.get("original_name"),
                _schema_attr(column, "name", ""),
                _schema_attr(column, "column_name", ""),
            )
            field_key = _normalized_source_name(field_name)
            if not field_key or field_key in seen_in_table:
                continue
            seen_in_table.add(field_key)
            item = occurrences.setdefault(
                field_key,
                {"field_name": field_name, "tables": set()},
            )
            item["tables"].add(table_name)

    return sorted(
        [
            {
                "field_name": item["field_name"],
                "tables": sorted(item["tables"]),
            }
            for item in occurrences.values()
            if len(item["tables"]) >= 2
        ],
        key=lambda item: str(item["field_name"]).casefold(),
    )


def _governance_types_are_compatible(left: Any, right: Any) -> bool:
    """两个治理类型是否**相容**（同族，或单侧放宽如 `timestamp ⊇ date`）。

    判据与 `services.source_type_adjudication.types_are_compatible` 完全一致；这里包一层只为了
    **不在本模块顶层 import** 那个模块（避免与它形成循环导入）。
    """
    from services.source_type_adjudication import types_are_compatible

    return types_are_compatible(left, right)


def build_schema_recognition_acceptance_report(
    table_schemas: list[Any],
    *,
    datasource_type: str,
    storage_mode: str,
    expected_source_names: list[str] | None = None,
    excluded_source_names: list[str] | None = None,
    persisted_rows_total: int | None = None,
    persistence_pending: bool = False,
    allow_empty_persistence: bool = False,
) -> dict[str, Any]:
    """Summarize deterministic schema-recognition acceptance facts.

    This is deliberately derived from the persisted schema and row counts. The
    Harness/quality reviewer can reason about semantic sufficiency from these
    facts, but it must not infer that a file was accepted merely because a
    model claimed that it had inspected it.
    """

    tables = list(table_schemas or [])
    expected_sources = [
        _first_scalar_text(value)
        for value in (expected_source_names or [])
        if _first_scalar_text(value)
    ]
    excluded_sources = [
        _first_scalar_text(value)
        for value in (excluded_source_names or [])
        if _first_scalar_text(value)
    ]
    table_semantic_missing: list[str] = []
    field_semantic_missing: list[str] = []
    field_description_missing: list[str] = []
    physical_contract_errors: list[str] = []
    covered_sources: set[str] = set()
    relationship_fields: set[str] = set()
    type_evidence_missing: list[dict[str, Any]] = []
    type_evidence_insufficient: list[dict[str, Any]] = []
    type_contract_conflicts: list[dict[str, Any]] = []
    explicit_transform_required: list[dict[str, Any]] = []
    foreign_keys_total = 0
    total_fields = 0
    rows_total = 0
    tables_with_rows = 0

    for table in tables:
        table_name = _first_scalar_text(_schema_attr(table, "table_name", ""))
        table_ref = _first_scalar_text(_schema_attr(table, "table_ref", ""))
        table_comment = _first_scalar_text(_schema_attr(table, "table_comment", ""))
        if table_ref:
            covered_sources.add(table_ref.lower())
        if not table_comment:
            table_semantic_missing.append(table_name or table_ref or "unknown_table")
        row_count = _schema_attr(table, "row_count", 0)
        try:
            row_count = max(0, int(row_count or 0))
        except (TypeError, ValueError):
            row_count = 0
        rows_total += row_count
        if row_count > 0:
            tables_with_rows += 1
        for column in (_schema_attr(table, "columns", []) or []):
            # 平台合成身份列（__datagov_row_key / __datagov_join_*）由后台生成，
            # 不参与结构识别验收：不占字段总数，也不要求语义名/描述/类型证据。
            # 统一用 schema_field_semantics.is_platform_synthetic_field 判定：
            # 同时覆盖 synthetic/is_synthetic 标记与旧库未打标记时的命名回退。
            if is_platform_synthetic_field(column):
                continue
            total_fields += 1
            if not isinstance(column, dict):
                field_semantic_missing.append(
                    f"{table_name or table_ref or 'unknown_table'}.unknown_column"
                )
                continue
            semantic_name = _first_scalar_text(
                column.get("display_name"),
                column.get("semantic_name"),
            )
            semantic_description = _first_scalar_text(
                column.get("semantic_description"),
                column.get("comment"),
            )
            column_name = _first_scalar_text(
                column.get("name"), column.get("column_name")
            )
            field_ref = (
                f"{table_name or table_ref or 'unknown_table'}."
                f"{column_name or 'unknown_column'}"
            )
            if not semantic_name:
                field_semantic_missing.append(field_ref)
            if not semantic_description:
                field_description_missing.append(field_ref)
            column_name = _first_scalar_text(
                column_name, column.get("field_name")
            )
            field_identity = {
                "table_name": table_name or table_ref or "unknown_table",
                "field_name": column_name or "unknown_column",
            }
            type_evidence = column.get("type_evidence")
            if not isinstance(type_evidence, dict) or type_evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
                type_evidence_missing.append({
                    **field_identity,
                    "message": "字段缺少全量值域与 Agent 语义双重验证依据。",
                })
                continue
            status = str(type_evidence.get("status") or "").strip()
            item = {
                **field_identity,
                "status": status or "missing",
                "current_type": canonical_governance_type(
                    column.get("type") or column.get("data_type")
                ) or None,
                "recommended_type": canonical_governance_type(
                    type_evidence.get("recommended_type")
                ) or None,
                "issues": list(type_evidence.get("issues") or []),
            }
            if status == "insufficient":
                type_evidence_insufficient.append(item)
            elif status == "conflict":
                type_contract_conflicts.append(item)
            elif status != "confirmed":
                type_evidence_missing.append({
                    **field_identity,
                    "message": "字段类型依据状态无效。",
                })
            elif (
                not item["current_type"]
                or not _governance_types_are_compatible(
                    item["current_type"], item["recommended_type"]
                )
            ):
                # 只有**不相容**才算冲突：`decimal` vs `double`、`varchar` vs `text`、`timestamp` vs `date`
                # 属同族/单侧放宽，落库类型保留声明是对的（2026-10-15 起声明类型优先）。
                # 以前这里写 `current_type != recommended_type`，会把"声明 decimal、值域看到小数"
                # 这种**完全正常**的列误报成"持久化类型与推荐不一致"（历史上靠改夹具绕过）。
                item["issues"].append({
                    "code": "persisted_type_mismatch",
                    "message": "持久化字段类型与值域画像推荐类型**不相容**，需要显式确认类型。",
                })
                type_contract_conflicts.append(item)
            elif (
                validate_mapping_type_contract(
                    source_evidence=type_evidence,
                    source_kind=datasource_type,
                    target_type=type_evidence.get("recommended_type"),
                    mapping_type="direct",
                )
                is not None
            ):
                # 直连裁决按当前口径重算，**不看落库的 direct_mapping_safe**：存量行会残留旧
                # 的 true，用它当开关会让「其实需要显式转换」的字段静默不报（2026-09-17）。
                explicit_transform_required.append({
                    **item,
                    "raw_value_types": dict(type_evidence.get("raw_value_types") or {}),
                    "suggested_transform_types": list(
                        type_evidence.get("suggested_transform_types") or []
                    ),
                })
        if str(datasource_type or "").strip().lower() == "excel":
            for error in _excel_source_contract_errors(_schema_attr(table, "columns", []) or []):
                physical_contract_errors.append(
                    f"{table_name or table_ref or 'unknown_table'}: {error}"
                )
        for relation in (_schema_attr(table, "foreign_keys", []) or []):
            if not isinstance(relation, dict):
                continue
            foreign_keys_total += 1
            for value in (
                relation.get("source_column"),
                relation.get("column"),
                relation.get("referenced_column"),
                relation.get("target_column"),
            ):
                normalized = _normalized_source_name(value)
                if normalized:
                    relationship_fields.add(normalized)

    covered_sources.update(value.lower() for value in excluded_sources)

    if persisted_rows_total is not None:
        try:
            rows_total = max(rows_total, int(persisted_rows_total or 0))
        except (TypeError, ValueError):
            pass

    missing_sources = [
        value for value in expected_sources if value.lower() not in covered_sources
    ]
    normalized_datasource_type = str(datasource_type or "").strip().lower()
    is_file_source = normalized_datasource_type in {"excel", "csv", "json", "parquet", "tsv", "sql"}
    semantic_required = True
    semantic_passed = (
        (not table_semantic_missing if is_file_source else True)
        and not field_semantic_missing
        and not field_description_missing
    )
    source_coverage_passed = not missing_sources
    persistence_passed = (
        not is_file_source
        or rows_total > 0
        or bool(allow_empty_persistence and tables)
    )
    if persistence_pending and is_file_source:
        persistence_passed = False
    physical_contract_passed = normalized_datasource_type != "excel" or not physical_contract_errors
    field_type_contract_passed = not is_file_source or bool(
        total_fields
        and not type_evidence_missing
        and not type_contract_conflicts
    )
    mapping_attention_count = (
        len(type_evidence_missing)
        + len(type_contract_conflicts)
    )
    shared_fields = build_shared_field_evidence(tables)
    shared_fields_without_foreign_keys = [
        item["field_name"]
        for item in shared_fields
        if _normalized_source_name(item["field_name"]) not in relationship_fields
    ]

    return {
        "passed": bool(
            tables
            and semantic_passed
            and source_coverage_passed
            and persistence_passed
            and physical_contract_passed
        ),
        "semantic": {
            "required": semantic_required,
            "tables_total": len(tables),
            "tables_with_semantic_name": len(tables) - len(table_semantic_missing),
            "missing_table_semantic_names": table_semantic_missing,
            "fields_total": total_fields,
            "fields_with_semantic_name": total_fields - len(field_semantic_missing),
            "missing_field_semantic_names": field_semantic_missing,
            "fields_with_description": total_fields - len(field_description_missing),
            "missing_field_descriptions": field_description_missing,
            "passed": semantic_passed,
        },
        "source_coverage": {
            "expected_source_names": expected_sources,
            "covered_source_names": sorted(covered_sources),
            "excluded_source_names": excluded_sources,
            "missing_source_names": missing_sources,
            "passed": source_coverage_passed,
        },
        "persistence": {
            "storage_mode": storage_mode,
            "rows_total": rows_total,
            "tables_with_rows": tables_with_rows,
            "passed": persistence_passed,
            "pending": bool(persistence_pending and is_file_source),
        },
        "physical_source_contract": {
            "required": normalized_datasource_type == "excel",
            "contract_version": _EXCEL_SOURCE_CONTRACT_VERSION if normalized_datasource_type == "excel" else None,
            "errors": physical_contract_errors,
            "passed": physical_contract_passed,
        },
        "field_type_contract": {
            "required": is_file_source,
            "contract_version": TYPE_EVIDENCE_CONTRACT if is_file_source else None,
            "fields_total": total_fields,
            "confirmed_fields": max(
                0,
                total_fields
                - len(type_evidence_missing)
                - len(type_evidence_insufficient)
                - len(type_contract_conflicts),
            ),
            "missing": type_evidence_missing,
            "insufficient": type_evidence_insufficient,
            "conflicts": type_contract_conflicts,
            "explicit_transform_required_count": len(explicit_transform_required),
            "explicit_transform_required": explicit_transform_required,
            "passed": field_type_contract_passed,
        },
        "mapping_readiness": {
            "direct_mapping_ready": field_type_contract_passed,
            "requires_attention_count": mapping_attention_count,
            "conflict_count": len(type_contract_conflicts),
            "missing_count": len(type_evidence_missing),
        },
        "relationships": {
            "foreign_keys_total": foreign_keys_total,
            "shared_fields": shared_fields,
            "shared_fields_without_foreign_keys": shared_fields_without_foreign_keys,
        },
    }


def _require_agent_layout_for_file_source(
    *,
    datasource_type: str,
    table_list: list[Any],
    layout_decisions: list[Dict[str, Any]] | None,
) -> None:
    if datasource_type not in {"excel", "csv", "json", "parquet", "tsv", "sql"} or layout_decisions:
        return
    has_placeholder_names = any(
        _GENERIC_FILE_TABLE_NAME_RE.match(str(_schema_attr(table, "table_name", "") or "").strip())
        or any(
            _GENERIC_FILE_COLUMN_NAME_RE.match(
                str(_schema_attr(column, "name", "") or _schema_attr(column, "column_name", "") or "").strip()
            )
            for column in (_schema_attr(table, "columns", []) or [])
        )
        for table in table_list or []
    )
    if _has_non_technical_schema_names(table_list) or has_placeholder_names:
        raise ValueError(
            "文件型数据源包含中文或占位表名/字段名，不能直接保存连接器默认结构。"
            "请由 Harness Agent 检查 Sheet、Schema 和样本后，通过 analyze_structure 提交 structure_plan。"
        )


def _source_schema_matches_decision(source_schema: Any, decision: Dict[str, Any]) -> bool:
    def _scalar_text(raw: Any) -> str:
        if isinstance(raw, (list, tuple, set, dict)):
            return ""
        return str(raw or "").strip().lower()

    wanted_values = {
        value
        for raw in (
            decision.get("sheet_name"),
            decision.get("table_ref"),
            decision.get("source_table"),
        )
        for value in [_scalar_text(raw)]
        if value
    }
    if not wanted_values:
        return False
    candidates = {
        value
        for raw in (
            _schema_attr(source_schema, "table_name", ""),
            _schema_attr(source_schema, "table_ref", ""),
            _schema_attr(source_schema, "schema_name", ""),
        )
        for value in [_scalar_text(raw)]
        if value
    }
    return bool(wanted_values & candidates)


def _expand_compact_layout_decisions(
    layout_decisions: list[Dict[str, Any]] | None,
    source_schemas: list[Any],
) -> list[Dict[str, Any]]:
    """Expand compact Agent decisions using connector-read source columns.

    Agent still decides which sheet/block maps to which business table. This
    helper only copies the deterministic source column list when the Agent
    explicitly asks for it with columns="from_source".
    """
    if not layout_decisions:
        return []
    expanded: list[Dict[str, Any]] = []
    used_table_names: set[str] = set()
    for decision in layout_decisions:
        if not isinstance(decision, dict):
            expanded.append(decision)
            continue
        columns_value = decision.get("columns")
        if not (isinstance(columns_value, str) and columns_value in {"from_source", "__from_source__"}):
            expanded.append(decision)
            continue
        matched_schema = next(
            (schema for schema in source_schemas if _source_schema_matches_decision(schema, decision)),
            None,
        )
        if matched_schema is None:
            available = sorted(
                {
                    str(_schema_attr(schema, "table_name", "") or "")
                    for schema in source_schemas
                    if str(_schema_attr(schema, "table_name", "") or "")
                }
            )
            raise ValueError(
                "layout_decisions 使用 columns='from_source' 时必须提供可匹配的 sheet_name/table_ref；"
                f"未找到来源：{decision.get('sheet_name') or decision.get('table_ref') or decision.get('source_table')}"
                f"；来源里可用的表名：{available}（请按其中一个传 sheet_name/table_ref）"
            )
        source_columns = _schema_attr(matched_schema, "columns", []) or []
        if not isinstance(source_columns, list) or not source_columns:
            raise ValueError(
                "layout_decisions 使用 columns='from_source' 时，来源表没有可复用字段："
                f"{decision.get('sheet_name') or decision.get('table_ref')}"
            )
        source_names = [
            _first_scalar_text(
                column.get("name") if isinstance(column, dict) else getattr(column, "name", None),
                column.get("column_name") if isinstance(column, dict) else getattr(column, "column_name", None),
                getattr(column, "value", None) if not isinstance(column, dict) else None,
            )
            for column in source_columns
        ]
        normalized_source_columns: list[Dict[str, Any]] = []
        for index, column in enumerate(source_columns):
            if isinstance(column, dict):
                normalized_source_columns.append(dict(column))
                continue
            source_name = source_names[index]
            normalized_source_columns.append({
                "name": source_name or f"col_{index + 1}",
                "type": str(
                    getattr(column, "type", "")
                    or getattr(column, "data_type", "")
                    or "string"
                ),
            })
        source_columns = _apply_compact_column_name_mappings(
            normalized_source_columns,
            decision.get("column_name_mappings"),
            table_label=_first_scalar_text(
                decision.get("display_name"),
                decision.get("table_name"),
                decision.get("sheet_name"),
            ),
        )
        semantic_map = decision.get("column_type_semantics")
        next_columns = []
        for index, column in enumerate(source_columns):
            if isinstance(column, dict):
                next_column = dict(column)
            else:
                source_name = _first_scalar_text(
                    getattr(column, "name", None),
                    getattr(column, "column_name", None),
                    getattr(column, "value", None),
                )
                next_column = {
                    "name": source_name or f"col_{index + 1}",
                    "type": str(getattr(column, "type", "") or getattr(column, "data_type", "") or "string"),
                }
            if isinstance(semantic_map, dict):
                semantic_definition = _semantic_for_column(semantic_map, next_column)
                if semantic_definition is not None:
                    next_column["type_semantics"] = dict(semantic_definition)
            original_name = _first_scalar_text(
                (next_column.get("source_ref") or {}).get("original_name")
                if isinstance(next_column.get("source_ref"), dict)
                else "",
                source_names[index] if index < len(source_names) else "",
                next_column.get("display_name"),
                next_column.get("semantic_name"),
                next_column.get("comment"),
                next_column.get("name"),
                next_column.get("column_name"),
            )
            semantic_label = _first_scalar_text(
                next_column.get("display_name"),
                next_column.get("semantic_name"),
                next_column.get("comment"),
            )
            if not semantic_label and semantic_map is not None:
                semantic_definition = semantic_map.get(source_names[index]) or {}
                semantic_label = _first_scalar_text(
                    semantic_definition.get("reason")
                    if isinstance(semantic_definition, dict)
                    else "",
                    *(semantic_definition.get("evidence") or [])
                    if isinstance(semantic_definition, dict)
                    else (),
                )
            if not semantic_label and original_name and original_name != next_column["name"]:
                semantic_label = original_name
            if semantic_label:
                next_column.setdefault("display_name", semantic_label)
                next_column.setdefault("semantic_name", semantic_label)
                next_column.setdefault("comment", semantic_label)
            next_column.setdefault("type", next_column.get("data_type") or "string")
            next_column.setdefault("nullable", True)
            source_ref = dict(next_column.get("source_ref") or {})
            sheet_name = _first_scalar_text(decision.get("sheet_name"), decision.get("table_ref"), decision.get("source_table"))
            if sheet_name:
                source_ref.setdefault("sheet_name", sheet_name)
            if decision.get("header_row") is not None:
                source_ref.setdefault("header_row", decision.get("header_row"))
            if decision.get("data_start_row") is not None:
                source_ref.setdefault("data_start_row", decision.get("data_start_row"))
            source_ref.setdefault("column_index", index + 1)
            if original_name:
                source_ref.setdefault("original_name", original_name)
            next_column["source_ref"] = source_ref
            next_columns.append(next_column)
        next_decision = dict(decision)
        current_table_name = _first_scalar_text(decision.get("table_name"))
        source_table_name = _first_scalar_text(
            _schema_attr(matched_schema, "table_name", ""),
            decision.get("sheet_name"),
            decision.get("display_name"),
        )
        if not _is_technical_name(current_table_name) or _is_generic_file_table_name(current_table_name):
            current_table_name, _table_name_method = technical_name_from_source(
                source_table_name or current_table_name,
                prefix="table",
                identity=decision.get("sheet_name") or source_table_name,
            )
        next_decision["table_name"] = unique_technical_name(
            current_table_name,
            used_names=used_table_names,
            identity=decision.get("sheet_name") or source_table_name,
        )
        next_decision["columns"] = next_columns
        expanded.append(next_decision)
    return expanded


def _existing_file_name_by_physical_key(
    existing_schemas: list[Any] | None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    existing_tables: dict[str, Any] = {}
    existing_columns: dict[str, dict[str, Any]] = {}
    for schema in existing_schemas or []:
        table_ref = _first_scalar_text(
            _schema_attr(schema, "table_ref", ""),
            _schema_attr(schema, "table_name", ""),
        )
        if table_ref:
            existing_tables[table_ref.casefold()] = schema
        columns = _schema_attr(schema, "columns", []) or []
        for column in columns:
            if not isinstance(column, dict):
                continue
            source_ref = column.get("source_ref")
            if not isinstance(source_ref, dict):
                continue
            physical_key = _first_scalar_text(source_ref.get("physical_key"))
            if physical_key:
                existing_columns[physical_key] = column
    return existing_tables, existing_columns


def _partition_field_semantic_enrichment_inputs(
    fields: list[dict[str, Any]],
    existing_schemas: list[Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Reuse semantic descriptions only when the physical field contract is unchanged.

    .. note::
       2026-09-13 起接入链路不再调用模型，本函数**当前没有生产调用方**，保留是因为
       它是「字段语义增强的幂等分批」通用逻辑（只重算物理契约变化的字段），
       显式语义增强入口（Harness / 后续 quick task）仍然需要它。单元测试仍在覆盖。
    """

    _, existing_columns = _existing_file_name_by_physical_key(existing_schemas)
    pending: list[dict[str, Any]] = []
    reused: list[dict[str, str]] = []
    for field in fields or []:
        field_id = _first_scalar_text(field.get("field_id"))
        authoritative_display_name = _first_scalar_text(
            field.get("authoritative_display_name")
        )
        authoritative_description = _first_scalar_text(
            field.get("authoritative_description")
        )
        if authoritative_display_name and authoritative_description:
            reused.append({
                "field_id": field_id,
                "display_name": authoritative_display_name,
                "description": authoritative_description,
            })
            continue
        existing = existing_columns.get(field_id)
        if existing is None:
            pending.append(field)
            continue
        authoritative_source_digest = _first_scalar_text(
            field.get("authoritative_source_digest")
        )
        existing_source_digest = _first_scalar_text(
            existing.get("semantic_source_digest")
        )
        if (
            authoritative_display_name
            and authoritative_source_digest
            and authoritative_source_digest != existing_source_digest
        ):
            pending.append(field)
            continue
        display_name = _first_scalar_text(
            existing.get("display_name"),
            existing.get("semantic_name"),
        )
        description = _first_scalar_text(
            existing.get("semantic_description"),
            existing.get("comment"),
        )
        description_key = _normalized_source_name(description)
        identity_keys = {
            _normalized_source_name(value)
            for value in (
                existing.get("name"),
                existing.get("column_name"),
                existing.get("display_name"),
                existing.get("semantic_name"),
                (existing.get("source_ref") or {}).get("original_name")
                if isinstance(existing.get("source_ref"), dict)
                else "",
                field.get("field_name"),
                field.get("source_label"),
            )
            if _normalized_source_name(value)
        }
        description_is_meaningful = bool(
            description_key and description_key not in identity_keys
        )
        existing_field_name = _first_scalar_text(
            existing.get("name"),
            existing.get("column_name"),
        )
        field_name_matches = _first_scalar_text(field.get("field_name")) == existing_field_name
        type_matches = canonical_governance_type(field.get("observed_type")) == canonical_governance_type(
            existing.get("type") or existing.get("data_type")
        )
        if display_name and description_is_meaningful and field_name_matches and type_matches:
            reused.append({
                "field_id": field_id,
                "display_name": authoritative_display_name or display_name,
                "description": description,
            })
        else:
            pending.append(field)
    return pending, reused


async def _translate_file_layout_names(
    layout_decisions: list[Dict[str, Any]],
    *,
    gateway: Any,
    system_prompt: str,
    user_prompt_template: str,
    existing_schemas: list[Any] | None = None,
) -> tuple[list[Dict[str, Any]], dict[str, Any]]:
    """Translate generated layout names in bounded batches.

    The physical source reference remains the identity. Existing translated
    names are reused by that reference, so a later model/prompt revision cannot
    silently rename an already mapped field.

    .. note::
       2026-09-13 起接入链路不再调用模型，本函数**当前没有生产调用方**（接入只做
       确定性语义）。表名/字段名翻译统一走「语义识别」（Harness）显式入口；
       本函数保留为受控批量翻译的复用实现，单元测试仍在覆盖。
    """

    existing_tables, existing_columns = _existing_file_name_by_physical_key(
        existing_schemas
    )
    translated_decisions = [dict(item) for item in layout_decisions or []]
    phrase_values: list[str] = []
    phrase_by_identity: dict[str, str] = {}
    reused_name_count = 0
    table_context: list[tuple[dict[str, Any], str, Any]] = []

    for decision in translated_decisions:
        if not isinstance(decision, dict) or decision.get("include_as_table") is False:
            continue
        source_identity = _first_scalar_text(
            decision.get("table_ref"),
            decision.get("sheet_name"),
            decision.get("display_name"),
            decision.get("table_name"),
        )
        if source_identity:
            decision["source_identity"] = source_identity
        existing_table = existing_tables.get(source_identity.casefold())
        if (
            existing_table is not None
            and str(decision.get("technical_name_method") or "").startswith(
                "generated"
            )
            and _first_scalar_text(_schema_attr(existing_table, "table_name", ""))
        ):
            decision["table_name"] = _first_scalar_text(
                _schema_attr(existing_table, "table_name", "")
            )
            decision["technical_name_method"] = "persisted"
            reused_name_count += 1
        elif (
            str(decision.get("technical_name_method") or "").startswith("generated")
            or not str(decision.get("technical_name_method") or "").strip()
        ):
            label = _first_scalar_text(
                decision.get("display_name"),
                decision.get("table_comment"),
                decision.get("sheet_name"),
            )
            if label:
                phrase_values.append(label)
                phrase_by_identity[f"table:{source_identity}"] = label
        table_context.append((decision, source_identity, existing_table))

        used_names: set[str] = set()
        columns = decision.get("columns") or []
        for column in columns:
            if not isinstance(column, dict):
                continue
            source_ref = column.get("source_ref")
            source_ref = source_ref if isinstance(source_ref, dict) else {}
            physical_key = _first_scalar_text(source_ref.get("physical_key"))
            existing_column = existing_columns.get(physical_key)
            if existing_column is not None and _first_scalar_text(
                existing_column.get("name")
            ):
                column["name"] = _first_scalar_text(existing_column.get("name"))
                # A compact PATCH is a semantic/relationship update, not a
                # replacement of the previously accepted field evidence. The
                # incoming source column often has no type_evidence at all;
                # retain the persisted contract when the physical column is
                # unchanged so reusing rows cannot invalidate acceptance.
                for key in (
                    "type",
                    "data_type",
                    "physical_type",
                    "type_evidence",
                    "source_type_profile",
                    "type_validation_status",
                    "display_name",
                    "semantic_name",
                    "semantic_name_en",
                    "semantic_description",
                    "comment",
                    "nullable",
                ):
                    if existing_column.get(key) not in (None, "", [], {}):
                        column[key] = existing_column[key]
                existing_source_ref = existing_column.get("source_ref")
                if isinstance(existing_source_ref, dict):
                    column["source_ref"] = {
                        **existing_source_ref,
                        **(source_ref or {}),
                    }
                if _first_scalar_text(existing_column.get("semantic_name_en")):
                    column["semantic_name_en"] = _first_scalar_text(
                        existing_column.get("semantic_name_en")
                    )
                column["technical_name_method"] = "persisted"
                reused_name_count += 1
                used_names.add(column["name"])
                continue
            method = str(column.get("technical_name_method") or "")
            if not method.startswith("generated"):
                used_names.add(_first_scalar_text(column.get("name")))
                continue
            label = _first_scalar_text(
                source_ref.get("original_name"),
                column.get("display_name"),
                column.get("semantic_name"),
                column.get("comment"),
                column.get("name"),
            )
            if label:
                phrase_values.append(label)
                phrase_by_identity[f"column:{physical_key or source_identity}:{len(used_names)}"] = label

    unique_labels = list(dict.fromkeys(phrase_values))
    try:
        translations = await translate_phrases(
            gateway=gateway,
            phrases=unique_labels,
            system_prompt=system_prompt,
            user_prompt_template=user_prompt_template,
            metadata={"task": "file_schema_semantic_name_translation"},
            batch_size=100,
        )
    except Exception:
        # 翻译失败（轻量模型未配置/调用异常）不阻断结构写入，走序号兜底。
        translations = []
    translation_by_source = {
        item["source_phrase"]: item["translation"] for item in translations
    }

    fallback_used_names: set[str] = set()
    for index, (decision, source_identity, _existing_table) in enumerate(table_context):
        if (
            str(decision.get("technical_name_method") or "").startswith("generated")
            or not str(decision.get("technical_name_method") or "").strip()
        ):
            table_label = phrase_by_identity.get(f"table:{source_identity}")
            translation = translation_by_source.get(table_label or "")
            if translation:
                table_name, method = technical_name_from_translation(
                    translation,
                    prefix="table",
                    identity=source_identity,
                )
                decision["table_name"] = unique_technical_name(
                    table_name,
                    used_names=fallback_used_names,
                    identity=source_identity,
                )
                decision["technical_name_method"] = method
                decision["semantic_name_en"] = translation
            else:
                # 翻译缺失/失败（如轻量模型未配置）时，用可读序号兜底（table_1、table_2…），
                # 不要退化成无业务语义的哈希名（table_<hash>），并在语义名缺口里记录原因。
                fallback = unique_technical_name(
                    f"table_{index + 1}",
                    used_names=fallback_used_names,
                    identity=source_identity or index + 1,
                )
                decision["table_name"] = fallback
                decision["technical_name_method"] = "generated_sequence_fallback"

        used_names = {
            _first_scalar_text(column.get("name"))
            for column in decision.get("columns") or []
            if isinstance(column, dict) and _first_scalar_text(column.get("name"))
        }
        for column in decision.get("columns") or []:
            if not isinstance(column, dict):
                continue
            column_method = str(column.get("technical_name_method") or "").strip()
            if column_method not in ("", "generated_stable_key"):
                continue
            source_ref = column.get("source_ref")
            source_ref = source_ref if isinstance(source_ref, dict) else {}
            physical_key = _first_scalar_text(source_ref.get("physical_key"))
            label = _first_scalar_text(
                source_ref.get("original_name"),
                column.get("display_name"),
                column.get("semantic_name"),
                column.get("comment"),
                column.get("name"),
            )
            translation = translation_by_source.get(label)
            if not translation:
                continue
            translated_name, method = technical_name_from_translation(
                translation,
                prefix="field",
                identity=physical_key or f"{source_identity}:{label}",
            )
            column["name"] = unique_technical_name(
                translated_name,
                used_names=used_names,
                identity=physical_key or label,
            )
            column["semantic_name_en"] = translation
            column["technical_name_method"] = method

    if not unique_labels:
        status = "reused"
    else:
        status = "completed"
    return translated_decisions, {
        "status": status,
        "requested_phrase_count": len(unique_labels),
        "translated_phrase_count": len(translations),
        "reused_name_count": reused_name_count,
    }


def _is_generic_file_table_name(value: Any) -> bool:
    return bool(_GENERIC_FILE_TABLE_NAME_RE.match(_first_scalar_text(value)))


def _file_layout_identity_keys(item: Any) -> set[str]:
    return {
        value
        for raw in (
            _schema_attr(item, "table_ref", ""),
            _schema_attr(item, "sheet_name", ""),
            _schema_attr(item, "source_table", ""),
            _schema_attr(item, "display_name", ""),
            _schema_attr(item, "table_comment", ""),
            _schema_attr(item, "comment", ""),
        )
        for value in [_first_scalar_text(raw).strip().lower()]
        if value
    }


def _apply_existing_file_layout_identity(
    layout_decisions: list[Dict[str, Any]] | None,
    existing_schemas: list[Any] | None,
) -> list[Dict[str, Any]]:
    if not layout_decisions or not existing_schemas:
        return layout_decisions or []
    existing_by_key: dict[str, Any] = {}
    for schema in existing_schemas:
        table_name = _first_scalar_text(_schema_attr(schema, "table_name", ""))
        if not table_name or _is_generic_file_table_name(table_name) or not _is_technical_name(table_name):
            continue
        for key in _file_layout_identity_keys(schema):
            existing_by_key.setdefault(key, schema)

    preserved: list[Dict[str, Any]] = []
    for decision in layout_decisions:
        if not isinstance(decision, dict):
            preserved.append(decision)
            continue
        next_decision = dict(decision)
        matched_schema = next((existing_by_key.get(key) for key in _file_layout_identity_keys(decision) if existing_by_key.get(key)), None)
        if matched_schema is not None and _is_generic_file_table_name(next_decision.get("table_name")):
            next_decision["table_name"] = _first_scalar_text(_schema_attr(matched_schema, "table_name", ""))
        if matched_schema is not None and "foreign_keys" not in next_decision:
            next_decision["foreign_keys"] = list(
                _schema_attr(matched_schema, "foreign_keys", []) or []
            )
        preserved.append(next_decision)
    return preserved


def _file_schema_merge_key(schema: Any) -> str:
    for raw in (
        _schema_attr(schema, "table_ref", ""),
        _schema_attr(schema, "table_name", ""),
        _schema_attr(schema, "schema_name", ""),
    ):
        value = _first_scalar_text(raw).strip().lower()
        if value:
            return value
    return ""


def _merge_existing_file_schemas_for_partial_plan(
    table_list: list[Any],
    existing_schemas: list[Any] | None,
    *,
    excluded_source_names: set[str] | None = None,
) -> list[Any]:
    if not table_list or not existing_schemas:
        return table_list
    incoming_keys = {_file_schema_merge_key(table) for table in table_list}
    merged = list(table_list)
    excluded_keys = {
        _normalized_source_name(value)
        for value in (excluded_source_names or set())
        if _normalized_source_name(value)
    }
    for schema in existing_schemas:
        schema_identity_keys = {
            _normalized_source_name(_schema_attr(schema, key, ""))
            for key in ("table_ref", "table_name", "schema_name")
            if _normalized_source_name(_schema_attr(schema, key, ""))
        }
        if excluded_keys.intersection(schema_identity_keys):
            continue
        key = _file_schema_merge_key(schema)
        if not key or key in incoming_keys:
            continue
        merged.append(
            ConnectorTableSchema(
                table_name=_first_scalar_text(_schema_attr(schema, "table_name", "")),
                schema_name=_schema_attr(schema, "schema_name", None),
                table_ref=_first_scalar_text(_schema_attr(schema, "table_ref", "")) or None,
                comment=_first_scalar_text(_schema_attr(schema, "table_comment", "")),
                columns=list(_schema_attr(schema, "columns", []) or []),
                primary_key=_schema_attr(schema, "primary_key", None),
                foreign_keys=list(_schema_attr(schema, "foreign_keys", []) or []),
                row_count=_schema_attr(schema, "row_count", None),
                semantic_metadata=dict(_schema_attr(schema, "semantic_metadata", {}) or {}),
            )
        )
        incoming_keys.add(key)
    return merged


def _attach_file_source_digest(
    layout_decisions: list[Dict[str, Any]],
    file_path: str,
) -> list[Dict[str, Any]]:
    """Stamp a stable file version onto physical column contracts."""

    hasher = hashlib.sha256()
    with open(file_path, "rb") as source_file:
        for chunk in iter(lambda: source_file.read(1024 * 1024), b""):
            hasher.update(chunk)
    digest = f"sha256:{hasher.hexdigest()}"
    updated: list[Dict[str, Any]] = []
    for raw_decision in layout_decisions or []:
        decision = dict(raw_decision or {})
        columns: list[Any] = []
        for raw_column in decision.get("columns") or []:
            if not isinstance(raw_column, dict):
                columns.append(raw_column)
                continue
            column = dict(raw_column)
            source_ref = column.get("source_ref")
            if isinstance(source_ref, dict) and source_ref:
                column["source_ref"] = {
                    **source_ref,
                    "source_file_digest": digest,
                }
            columns.append(column)
        decision["columns"] = columns
        updated.append(decision)
    return updated


def _file_row_projection_signature(schemas: list[Any] | None) -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
    """Return the persisted-row contract for a file-source schema.

    File rows are keyed by the technical table/column names produced during
    structure recognition.  A second analysis may update display metadata, but
    it only needs a full file re-import when this physical-to-technical
    projection changes.
    """

    tables: list[tuple[str, tuple[tuple[str, str], ...]]] = []
    for schema in schemas or []:
        table_name = _first_scalar_text(_schema_attr(schema, "table_name", ""))
        if not table_name:
            return ()
        columns: list[tuple[str, str]] = []
        for column in _schema_attr(schema, "columns", []) or []:
            if not isinstance(column, dict):
                return ()
            # 平台合成身份列（__datagov_row_key / __datagov_join_*）由后台生成，
            # 不属于 Excel 物理投影契约；参与指纹会导致主键识别补注册列后
            # 布局指纹漂移，使已批准的文件导入准入被错误判为“源已变化”。
            if is_platform_synthetic_field(column):
                continue
            column_name = _first_scalar_text(
                column.get("name"), column.get("column_name")
            )
            source_ref = column.get("source_ref")
            source_ref = source_ref if isinstance(source_ref, dict) else {}
            physical_key = _first_scalar_text(
                source_ref.get("physical_key"),
                "|".join(
                    str(part)
                    for part in (
                        source_ref.get("sheet_name"),
                        source_ref.get("header_row"),
                        source_ref.get("data_start_row"),
                        source_ref.get("column_index"),
                        source_ref.get("original_name"),
                    )
                    if part not in (None, "")
                ),
                column_name,
            )
            layout_contract = "|".join(
                str(part)
                for part in (
                    source_ref.get("sheet_name"),
                    source_ref.get("header_row"),
                    source_ref.get("data_start_row"),
                    source_ref.get("column_index"),
                    source_ref.get("source_file_digest"),
                )
                if part not in (None, "")
            )
            if not column_name or not physical_key:
                return ()
            columns.append((f"{physical_key}|{layout_contract}", column_name))
        if not columns:
            return ()
        tables.append((table_name, tuple(sorted(columns))))
    return tuple(sorted(tables))


def _schema_recognition_layout_fingerprint(schemas: list[Any] | None) -> str:
    """Hash only the file-row projection contract, never semantic metadata."""
    signature = _file_row_projection_signature(schemas)
    if not signature:
        return ""
    payload = json.dumps(
        signature,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def _prepare_semantic_only_layout_decisions(
    datasource: Any,
    existing_schemas: list[Any],
    *,
    file_path: str,
) -> list[Dict[str, Any]]:
    """Rehydrate a proven layout only when its file projection is unchanged."""
    state = (
        (datasource.config or {}).get("schema_recognition_state")
        if isinstance(getattr(datasource, "config", None), dict)
        else None
    )
    if (
        not isinstance(state, dict)
        or state.get("layout_status") != "complete"
        or state.get("data_status") != "complete"
    ):
        raise ExcelSemanticEvidenceError(
            "semantic_retry_conflict",
            "语义重试要求布局和业务数据阶段均已完成",
        )
    persisted_fingerprint = _first_scalar_text(state.get("layout_fingerprint"))
    existing_fingerprint = _schema_recognition_layout_fingerprint(existing_schemas)
    if not persisted_fingerprint or persisted_fingerprint != existing_fingerprint:
        raise ExcelSemanticEvidenceError(
            "semantic_retry_conflict",
            "语义重试的持久化布局指纹与当前 Schema 不一致",
        )

    decisions: list[Dict[str, Any]] = []
    for schema in existing_schemas:
        columns = [
            dict(column)
            for column in list(_schema_attr(schema, "columns", []) or [])
            if isinstance(column, dict)
        ]
        if not columns:
            continue
        source_ref = columns[0].get("source_ref")
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        decisions.append({
            "table_name": _first_scalar_text(_schema_attr(schema, "table_name", "")),
            "schema_name": _schema_attr(schema, "schema_name", None),
            "table_ref": _first_scalar_text(_schema_attr(schema, "table_ref", "")),
            "display_name": _first_scalar_text(
                _schema_attr(schema, "table_comment", ""),
                _schema_attr(schema, "table_name", ""),
            ),
            "sheet_name": _first_scalar_text(
                source_ref.get("sheet_name"),
                _schema_attr(schema, "table_ref", ""),
            ),
            "header_row": source_ref.get("header_row"),
            "data_start_row": source_ref.get("data_start_row"),
            "columns": columns,
            "foreign_keys": list(_schema_attr(schema, "foreign_keys", []) or []),
            "row_count": _schema_attr(schema, "row_count", None),
        })
    current_decisions = _attach_file_source_digest(decisions, file_path)
    current_fingerprint = _schema_recognition_layout_fingerprint(current_decisions)
    if current_fingerprint != persisted_fingerprint:
        raise ExcelSemanticEvidenceError(
            "semantic_retry_conflict",
            "语义重试检测到原文件或物理布局已变化，请重新执行布局识别",
        )
    return current_decisions


def _file_rows_can_be_reused(
    *,
    existing_schemas: list[Any] | None,
    refreshed_schemas: list[Any] | None,
    persisted_row_count: int,
    processing_state: Dict[str, Any] | None = None,
) -> bool:
    """Whether persisted file rows are authoritative and match the schema.

    A deferred structure refresh stores a bounded sample in ``datasource_rows``
    before the full materialization task runs. Shape equality alone cannot
    distinguish that sample from a complete import, so reuse is allowed only
    for an explicit completed/rows-ready processing state when one is supplied.
    """

    if int(persisted_row_count or 0) <= 0:
        return False
    if processing_state is not None:
        state = processing_state if isinstance(processing_state, dict) else {}
        if (
            str(state.get("stage") or "").strip().lower() != "completed"
            or state.get("rows_ready") is not True
            or bool(state.get("completion_pending"))
        ):
            return False
    existing_signature = _file_row_projection_signature(existing_schemas)
    refreshed_signature = _file_row_projection_signature(refreshed_schemas)
    return bool(existing_signature and existing_signature == refreshed_signature)


def _file_schema_type_evidence_is_complete(
    table_schemas: list[Any] | None,
) -> bool:
    """Return whether every persisted file field has the type contract."""

    schemas = list(table_schemas or [])
    if not schemas:
        return False
    for schema in schemas:
        columns = _schema_attr(schema, "columns", []) or []
        if not columns:
            return False
        for column in columns:
            evidence = _schema_attr(column, "type_evidence", None)
            if not isinstance(evidence, dict) or evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
                return False
    return True


async def _sync_persisted_file_row_counts(
    session: AsyncSession,
    *,
    datasource_id: int,
    table_schemas: list[Any] | None,
) -> int:
    """Synchronize cached table counts with the persisted file rows.

    ``TableSchema.row_count`` is metadata supplied by a structure plan and may
    be omitted (or be zero) on an incremental PATCH.  ``DatasourceRow`` is the
    authoritative file-source store, so a PATCH that reuses those rows must
    never replace their counts with the plan's placeholder values.
    """

    from app.models import DatasourceRow

    result = await session.execute(
        select(DatasourceRow.table_name, func.count(DatasourceRow.id))
        .where(
            DatasourceRow.datasource_id == int(datasource_id),
            or_(
                DatasourceRow.row_state.is_(None),
                DatasourceRow.row_state != "deleted",
            ),
        )
        .group_by(DatasourceRow.table_name)
    )
    counts: dict[str, int] = {}
    for row in result.all():
        table_name = _first_scalar_text(row[0])
        if table_name:
            counts[table_name] = int(row[1] or 0)

    for schema in table_schemas or []:
        table_name = _first_scalar_text(_schema_attr(schema, "table_name", ""))
        count = counts.get(table_name, 0)
        if isinstance(schema, dict):
            schema["row_count"] = count
        else:
            schema.row_count = count

    await session.flush()
    return sum(counts.values())


async def _load_project_structure_materials(
    session: AsyncSession,
    *,
    project_id: int,
) -> list[dict[str, Any]]:
    from app.models.knowledge_v2 import KnowledgeSource
    from services.structure_semantic_material import STRUCTURE_MATERIAL_SOURCE_KIND

    result = await session.execute(
        select(KnowledgeSource)
        .where(
            KnowledgeSource.project_id == int(project_id),
            KnowledgeSource.source_kind == STRUCTURE_MATERIAL_SOURCE_KIND,
        )
        .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id.desc())
    )
    materials: list[dict[str, Any]] = []
    for source in result.scalars().all():
        material = (source.metadata_json or {}).get("structure_material")
        if not isinstance(material, dict):
            continue
        materials.append({
            **material,
            "source_id": source.id,
            "source_name": source.source_name,
            "source_uri": source.source_uri,
        })
    return materials


def _decision_primary_key_fields(decision: dict[str, Any]) -> list[str]:
    """从布局决策中提取声明的主键字段名列表。

    主键来源按确定性排序：① 决策级声明 ``decision["primary_keys"]``（模板导入时用户
    声明的「主键列」走这条）；② 决策里由 Harness Agent 在 ``layout_plan`` 中打标的
    列 ``primary_key=True``。两处都没有就是**没有主键**（不推断），由用户接入后在
    「编辑表信息」里指定，或让 AI 通过表主键编辑能力声明。
    """
    declared = decision.get("primary_keys") or decision.get("primary_key")
    if declared:
        if isinstance(declared, str):
            return [declared.strip()] if declared.strip() else []
        return [str(value).strip() for value in declared if value and str(value).strip()]
    return [
        _first_scalar_text(column.get("name"), column.get("column_name"))
        for column in (decision.get("columns") or [])
        if isinstance(column, dict)
        and bool(column.get("primary_key"))
        and _first_scalar_text(column.get("name"), column.get("column_name"))
    ]


def _build_file_connector_table_list(
    layout_decisions: list[Dict[str, Any]],
) -> list[Any]:
    """把文件源布局决策转成连接器 TableSchema 列表，保留主键与语义元数据。

    主键来自决策级的 ``primary_keys``（确定性模板路径按用户声明的「主键列」写入），
    落到连接器 TableSchema.primary_key，再由 persist_connector_table_schemas 归一化后
    写入 TableSchema.primary_key。这里若不显式传递，主键会在本阶段被静默丢弃。
    **声明优先不变**；没有声明时由导入收尾的"身份就绪"按**全量唯一性**自动定稿候选键
    （`services/source_identity_readiness.py`，2026-10-11），已被映射引用的表只报警不自动改。
    """
    from services.connectors.base import TableSchema as ConnectorTableSchema

    return [
        ConnectorTableSchema(
            table_name=decision["table_name"],
            schema_name=decision.get("schema_name"),
            table_ref=decision.get("table_ref") or decision.get("sheet_name") or decision["table_name"],
            comment=decision.get("display_name") or decision.get("comment") or "",
            columns=decision.get("columns") or [],
            primary_key=_decision_primary_key_fields(decision) or None,
            foreign_keys=decision.get("foreign_keys") or [],
            row_count=decision.get("row_count"),
            semantic_metadata={
                key: decision[key]
                for key in (
                    "display_name",
                    "semantic_description",
                    "semantic_origin",
                    "semantic_evidence_refs",
                    "semantic_source_digest",
                    "semantic_source_properties",
                    "semantic_inference_basis",
                )
                if decision.get("semantic_origin")
                and decision.get(key) not in (None, "", [], {})
            },
        )
        for decision in layout_decisions
    ]


async def refresh_datasource_schemas(
    project_id: int,
    datasource_id: int,
    layout_decisions: list[Dict[str, Any]] | None = None,
    semantic_evidence_plan: list[Dict[str, Any]] | None = None,
    defer_row_import: bool = False,
    db: AsyncSession | None = None,
) -> Dict[str, Any]:
    """确定性刷新数据源表结构与可持久化样本。

    Args:
        project_id: 项目 ID
        datasource_id: 数据源 ID
        layout_decisions: Harness Agent 基于依据探索后提交的文件布局决策。
        semantic_evidence_plan: 独立的来源语义区域计划，不改变物理布局。
        defer_row_import: 对大型文件先完成结构和有限样本，稍后通过
            ``materialize_file_rows`` 执行全量业务行物化。

    Returns:
        刷新结果（total, new_tables, updated_tables, tables）
    """
    logger.info(f"[Activity] 执行结构刷新 - datasource_id={datasource_id}")

    from app.models import TableSchema, DatasourceRow
    from services.connector_manager import connector_manager
    from services.connectors.base import normalize_table_schemas

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _session_scope():
        if db is not None:
            yield db
        else:
            async with AsyncSessionLocal() as owned_session:
                yield owned_session

    async with _session_scope() as session:
        semantic_only = bool(semantic_evidence_plan and not layout_decisions)
        semantic_failure_error: str | None = None
        semantic_translation_report: dict[str, Any] = {
            "status": "not_requested",
            "requested_phrase_count": 0,
            "translated_phrase_count": 0,
            "reused_name_count": 0,
        }
        semantic_description_report: dict[str, Any] = {
            "status": "not_requested",
            "field_count": 0,
            "batch_count": 0,
        }
        structure_material_report: dict[str, Any] = {
            "status": "not_available",
            "source_count": 0,
            "excluded_sheet_count": 0,
            "matched_table_count": 0,
            "matched_field_count": 0,
            "matched_constraint_count": 0,
            "matched_relationship_count": 0,
            "unresolved_relationship_count": 0,
            "ambiguous_field_count": 0,
        }
        # 获取数据源
        result = await session.execute(
            select(DataSource).where(
                DataSource.id == datasource_id,
                DataSource.project_id == project_id
            )
        )
        datasource = result.scalar_one_or_none()
        if not datasource:
            raise ValueError(f"数据源不存在: {datasource_id}")

        from services.datasource_types import FILE_SOURCE_TYPES

        is_file_source = str(datasource.type or "").strip().lower() in FILE_SOURCE_TYPES
        prior_processing_state = (
            dict((datasource.config or {}).get("excel_processing") or {})
            if isinstance(datasource.config, dict)
            and isinstance((datasource.config or {}).get("excel_processing"), dict)
            else None
        )
        processing_state: dict[str, Any] = {
            "stage": "workbook_sampling" if is_file_source else "schema_persisting",
            "stages": [
                "workbook_sampling",
                "schema_persisting",
                "sample_row_importing",
                "row_importing",
                "rows_pending_materialization",
                "completed",
                "failed",
                "cancelled",
            ],
            "schema_ready": False,
            "rows_ready": not is_file_source,
            "completion_pending": False,
            "sample_rows_ready": False,
            "sample_rows": 0,
            "processed_rows": 0,
            "total_rows": None,
        }

        async def persist_processing_state(**updates: Any) -> None:
            processing_state.update(updates)
            if not is_file_source:
                return
            datasource.config = {
                **dict(datasource.config or {}),
                "excel_processing": processing_state,
            }
            await session.flush()

        if is_file_source:
            # Publish a durable starting point before workbook/material
            # inspection, which can take a long time on large files.
            await persist_processing_state()

        existing_schema_result = await session.execute(
            select(TableSchema).where(TableSchema.data_source_id == datasource_id)
        )
        existing_table_schemas = list(existing_schema_result.scalars().all())

        layout_decisions = _normalize_layout_decisions(layout_decisions)
        table_layout_decisions = [
            decision for decision in layout_decisions if _include_layout_decision_as_table(decision)
        ]
        # 从连接器拉取最新 Schema。此处只做确定性读取和持久化，
        # 业务区块判断、语义推断由 Harness Agent 通过 Skill 和工具结果完成。
        from services.datasource_secret_service import hydrate_datasource_config

        config_for_connector = await hydrate_datasource_config(
            session,
            project_id=project_id,
            connector_key=str(datasource.type or "").lower(),
            config=datasource.config or {},
            datasource_id=datasource.id,
        )
        config_for_connector["project_id"] = project_id
        # 文件型数据源把数据源业务名透传给连接器：CSV/TSV 单表文件用业务名作为
        # 表名（盘上文件名带 file_id 前缀），使结构写入的 sheet_name 与回读表名一致。
        #
        # 2026-10-15（真机数据源 481）：CSV/TSV **不再**走这条覆盖——业务名往往是中文
        # （「商品测试数据」），而平台写入时会把非技术名铸成 `table_<hash>`，于是
        # "计划里的 sheet_name（技术名）≠ 连接器报的表名（中文业务名）"，
        # `columns=from_source` 的布局决策直接失败（结构写不进去）。
        # 现在统一为：**技术名取文件名**（与「导入归一化工作簿」的托管路径、
        # `_csv_sheet_name_from_path` 同口径），中文业务名只作表的中文显示名。
        if str(datasource.type or "").strip().lower() in FILE_SOURCE_TYPES:
            datasource_name = str(getattr(datasource, "name", "") or "").strip()
            datasource_type = str(datasource.type or "").strip().lower()
            if datasource_name and datasource_type not in {"csv", "tsv"}:
                config_for_connector["name"] = datasource_name
        if str(datasource.type or "").strip().lower() in FILE_SOURCE_TYPES and "file_path" in config_for_connector:
            from services.file_storage import file_storage
            from pathlib import Path

            file_path = config_for_connector["file_path"]
            if not Path(file_path).is_absolute():
                abs_path = file_storage.base_path / file_path
                config_for_connector["file_path"] = str(abs_path)

        # 文件源在进入同步阻塞的语义材料读取前先提交早期只读事务：DataSource/TableSchema/
        # 密钥水合产生的 SELECT 会 auto-begin。大文件（多 Sheet / 全字段）的
        # load_excel_semantic_material 会阻塞事件循环数分钟；期间连接若仍挂着事务，
        # 会被 PG idle_in_transaction_session_timeout(5min) 掐断，后续
        # pg_advisory_xact_lock 报 "connection is closed"（见 docs/lessons/bugs.md
        # 2026-09-09 明道云 27.7MB/28Sheet onboarding 卡 write_structure）。关系型源
        # 在下方（进入连接器阻塞读取与 LLM 增强前）已有对应提交，这里补齐文件源路径。
        if is_file_source:
            await session.commit()

        current_workbook_material: dict[str, Any] | None = None
        project_structure_materials: list[dict[str, Any]] = []
        if datasource.type == "excel" and config_for_connector.get("file_path"):
            try:
                current_workbook_material = load_excel_semantic_material(
                    str(config_for_connector["file_path"])
                )
                current_excluded = [
                    _first_scalar_text(item.get("sheet_name"))
                    for item in current_workbook_material.get("sheets") or []
                    if item.get("include_as_table") is False
                    and _first_scalar_text(item.get("sheet_name"))
                ]
                if current_excluded:
                    configured_excluded = list(
                        (datasource.config or {}).get(
                            "schema_recognition_excluded_source_names"
                        )
                        or []
                    )
                    datasource.config = {
                        **dict(datasource.config or {}),
                        "schema_recognition_excluded_source_names": list(
                            dict.fromkeys([*configured_excluded, *current_excluded])
                        ),
                        "structure_material_classification": current_workbook_material.get(
                            "classification"
                        ),
                    }
            except Exception as exc:
                logger.warning(
                    "[Activity] 当前 Excel 的结构语义材料分类不可用：%s",
                    exc,
                )
            project_structure_materials = await _load_project_structure_materials(
                session,
                project_id=project_id,
            )

        if semantic_only:
            if datasource.type != "excel" or not config_for_connector.get("file_path"):
                raise ExcelSemanticEvidenceError(
                    "semantic_retry_conflict",
                    "语义专用重试当前仅支持具有原始文件的 Excel 数据源",
                )
            layout_decisions = _normalize_layout_decisions(
                _prepare_semantic_only_layout_decisions(
                    datasource,
                    existing_table_schemas,
                    file_path=str(config_for_connector["file_path"]),
                )
            )
            table_layout_decisions = [
                decision
                for decision in layout_decisions
                if _include_layout_decision_as_table(decision)
            ]

        if current_workbook_material:
            layout_decisions, exclusion_report = apply_material_to_layout_decisions(
                layout_decisions,
                current_workbook_material,
                exclude_auxiliary_sheets=True,
            )
            structure_material_report.update({
                "status": "applied",
                "excluded_sheet_count": exclusion_report.get(
                    "excluded_sheet_count", 0
                ),
            })
        table_layout_decisions = [
            decision
            for decision in layout_decisions
            if _include_layout_decision_as_table(decision)
        ]
        if layout_decisions and not table_layout_decisions:
            if not _is_proven_semantic_material_only(
                current_workbook_material,
                existing_table_schemas,
            ):
                raise ValueError(
                    "当前结构方案仅包含辅助 Sheet，不能把整个混合工作簿标记为语义材料；"
                    "请提交至少一张业务表，或显式提交完整 structure_plan。"
                )
            excluded_source_names = list(dict.fromkeys(
                _first_scalar_text(
                    decision.get("sheet_name"), decision.get("table_ref")
                )
                for decision in layout_decisions
                if not _include_layout_decision_as_table(decision)
                and _first_scalar_text(
                    decision.get("sheet_name"), decision.get("table_ref")
                )
            ))
            structure_material_report = {
                **structure_material_report,
                "status": "applied",
                "excluded_sheet_count": len(excluded_source_names),
                "classification": (
                    current_workbook_material.get("classification")
                    if isinstance(current_workbook_material, dict)
                    else None
                ),
            }
            conversion_material = current_workbook_material or {
                "version": 1,
                "classification": "semantic_only",
                "sheets": [
                    {
                        "sheet_name": _first_scalar_text(
                            decision.get("sheet_name"), decision.get("table_ref")
                        ),
                        "role": _first_scalar_text(
                            decision.get("sheet_role"), "auxiliary_evidence"
                        ),
                        "include_as_table": False,
                        "reason": _first_scalar_text(decision.get("reason")),
                    }
                    for decision in layout_decisions
                    if not _include_layout_decision_as_table(decision)
                ],
            }
            datasource_config = dict(datasource.config or {})
            object_key = _first_scalar_text(
                datasource_config.get("object_key"),
                datasource_config.get("workspace_object_key"),
                datasource_config.get("file_path"),
                datasource_config.get("file"),
                config_for_connector.get("file_path"),
            )
            conversion = await mark_existing_datasource_as_structure_material(
                session,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                user_id=None,
                file_name=_first_scalar_text(
                    datasource_config.get("file_name"),
                    datasource_config.get("original_filename"),
                    datasource.name,
                ),
                object_key=object_key,
                file_id=_first_scalar_text(datasource_config.get("file_id")) or None,
                material=conversion_material,
            )
            source_id = conversion.get("structure_material_source_id")
            cleanup = dict(conversion.get("cleanup") or {})
            datasource.config = {
                **dict(datasource.config or {}),
                "schema_recognition_excluded_source_names": excluded_source_names,
                "structure_material_report": {
                    **structure_material_report,
                    "source_id": source_id,
                },
            }
            await persist_processing_state(
                stage="completed",
                rows_ready=True,
                processed_rows=0,
                total_rows=0,
                completion_pending=False,
            )
            await session.flush()
            await _complete_semantic_material_only_transaction(
                session,
                external_session=db is not None,
            )
            report = {
                "datasource_id": datasource_id,
                "project_id": project_id,
                "outcome": "semantic_material_only",
                "tables_total": 0,
                "new_tables": 0,
                "updated_tables": 0,
                "storage_mode": "semantic_material",
                "strategy": "agent_layout_decision_refresh",
                "layout_decision_count": len(layout_decisions),
                "agent_reasoning_required": True,
                "structure_material": structure_material_report,
                "source_id": source_id,
                "hidden_datasource_id": int(datasource_id),
                "cleanup": cleanup,
                "stage_state": {
                    "layout_status": "complete",
                    "data_status": "not_applicable",
                    "semantic_status": "complete",
                },
                "acceptance": {
                    "passed": True,
                    "not_applicable": True,
                    "reason": "workbook_contains_semantic_material_only",
                },
            }
            return {
                "structure_material_only": True,
                "outcome": "semantic_material_only",
                "total": 0,
                "new_tables": 0,
                "updated_tables": 0,
                "tables": [],
                "structure_material": {
                    **structure_material_report,
                    "source_id": source_id,
                },
                "source_id": source_id,
                "hidden_datasource_id": int(datasource_id),
                "cleanup": cleanup,
                "schema_recognition_report": report,
            }

        # 关系型源在进入「阻塞读取 + LLM 语义增强」前先提交早期只读事务
        # （DataSource/TableSchema/密钥水合产生的 SELECT 也会 auto-begin），
        # 避免这些读取把连接的事务挂到后续的达梦 to_thread 阻塞读取与 LLM 网络调用之后，
        # 再叠加 pg_advisory_xact_lock 变成数分钟的 idle-in-transaction。
        if not is_file_source:
            await session.commit()

        await persist_processing_state(stage="schema_persisting")
        # 文件源的 persist_processing_state 会 flush datasource.config 并 auto-begin
        # 一个新事务；SmartExcelConnector.fetch_schemas 对超大工作簿（27MB+/28Sheet）
        # 会再次流式读取文件（load_streaming_xlsx_workbook，单次约 90s，多次叠加可超
        # 5min）。若不在此提交，该事务会在阻塞读取期间被 PG
        # idle_in_transaction_session_timeout(5min) 掐断，随后 pg_advisory_xact_lock
        # 报 "connection is closed"（见 docs/lessons/bugs.md 2026-09-09 明道云
        # 27.7MB/28Sheet onboarding 卡 write_structure）。关系型源的 persist_processing_state
        # 是空操作，不会重开事务，故无需再次提交。
        if is_file_source:
            await session.commit()
        connector = connector_manager.get_connector(datasource.type, config_for_connector)
        connector_closed = False

        async def close_connector() -> None:
            nonlocal connector_closed
            if connector_closed:
                return
            try:
                await connector.close()
            except Exception:
                logger.warning("[Activity] 关闭数据源连接器失败", exc_info=True)
            finally:
                connector_closed = True

        logger.info(f"[Activity] Connector 类型: {type(connector).__name__}, 模块: {type(connector).__module__}")
        try:
            table_list = normalize_table_schemas(await connector.fetch_schemas())
        except Exception as e:
            await close_connector()
            raise ValueError(f"无法连接数据源拉取表结构: {e}")
        if not is_file_source:
            from services.field_semantic_enrichment import apply_deterministic_field_semantics

            # 接入链路**不再调用模型**（2026-09-13 拍板移除「AI 语义识别」后台开关）。
            # 原因：内网模型慢、常返回空或非法 JSON，而这个调用发生在导入 worker 里、
            # 失败还会静默降级成 deterministic —— 对用户是黑盒，且会拖死整个导入。
            # 结构识别只做确定性语义（列注释 / 字段名），语义增强统一走显式入口：
            # 数据源菜单「语义识别」→ Harness（可见、可中断、失败有明确报错）。
            table_list = apply_deterministic_field_semantics(table_list)
            semantic_description_report = {
                "status": "deterministic_only",
                "field_count": 0,
                "batch_count": 0,
                "reason": "接入链路不调用模型；语义增强请走「语义识别」（Harness）显式入口",
            }
        try:
            _require_agent_layout_for_file_source(
                datasource_type=datasource.type,
                table_list=table_list,
                layout_decisions=layout_decisions,
            )
        except ValueError:
            await close_connector()
            raise
        if layout_decisions:
            if datasource.type == "excel" and config_for_connector.get("file_path"):
                table_layout_decisions = _align_excel_layout_decisions_with_auto_detected_rows(
                    str(config_for_connector["file_path"]),
                    table_layout_decisions,
                )
            table_layout_decisions = _expand_compact_layout_decisions(table_layout_decisions, table_list)
            if is_file_source:
                table_layout_decisions = _apply_existing_file_layout_identity(
                    table_layout_decisions,
                    existing_table_schemas,
                )
                if config_for_connector.get("file_path"):
                    table_layout_decisions = _attach_file_source_digest(
                        table_layout_decisions,
                        str(config_for_connector["file_path"]),
                    )
                material_sources: list[dict[str, Any]] = []
                if current_workbook_material:
                    material_sources.append(current_workbook_material)
                current_digest = _first_scalar_text(
                    (current_workbook_material or {}).get("workbook", {}).get("sha256")
                    if isinstance((current_workbook_material or {}).get("workbook"), dict)
                    else ""
                )
                for project_material in project_structure_materials:
                    workbook_metadata = project_material.get("workbook")
                    project_digest = _first_scalar_text(
                        workbook_metadata.get("sha256")
                        if isinstance(workbook_metadata, dict)
                        else ""
                    )
                    if current_digest and project_digest == current_digest:
                        continue
                    material_sources.append(project_material)
                for material_source in material_sources:
                    table_layout_decisions, material_application = (
                        apply_material_to_layout_decisions(
                            table_layout_decisions,
                            material_source,
                            exclude_auxiliary_sheets=False,
                        )
                    )
                    for metric in (
                        "matched_table_count",
                        "matched_field_count",
                        "matched_constraint_count",
                        "matched_relationship_count",
                        "unresolved_relationship_count",
                        "ambiguous_field_count",
                    ):
                        structure_material_report[metric] = int(
                            structure_material_report.get(metric) or 0
                        ) + int(material_application.get(metric) or 0)
                if material_sources:
                    structure_material_report["status"] = "applied"
                    structure_material_report["source_count"] = len(
                        material_sources
                    )
                if datasource.type == "excel" and config_for_connector.get("file_path"):
                    try:
                        table_layout_decisions = apply_excel_semantic_evidence(
                            str(config_for_connector["file_path"]),
                            table_layout_decisions,
                            semantic_evidence_plan=semantic_evidence_plan,
                        )
                    except ExcelSemanticEvidenceError as exc:
                        semantic_failure_error = str(exc)[:500]
                        logger.warning(
                            "[Activity] Excel 来源语义依据未完全应用：%s",
                            semantic_failure_error,
                        )
                # 接入链路**不再调用模型**（2026-09-13 拍板移除「AI 语义识别」后台开关）。
                # 内网模型慢、常返回空或非法 JSON，而这里发生在导入 worker 内、失败还会
                # 静默降级 —— 对用户是黑盒且拖死导入。表名/字段语义增强统一走显式入口：
                # 数据源菜单「语义识别」→ Harness。
                semantic_translation_report = {
                    "status": "deterministic_only",
                    "requested_phrase_count": 0,
                    "translated_phrase_count": 0,
                    "reused_name_count": 0,
                    "reason": "接入链路不调用模型；表名/字段语义翻译请走「语义识别」（Harness）显式入口",
                }
                semantic_description_report = {
                    "status": "deterministic_only",
                    "field_count": 0,
                    "batch_count": 0,
                    "reason": "接入链路不调用模型；字段语义增强请走「语义识别」（Harness）显式入口",
                }
                # 确定性兜底：文件源字段用已有的 display_name（表头中文名）填
                # semantic_description，确保 semantic_fields_complete 能正确计数、
                # semantic_status 能到 complete，避免治理待办误报「结构识别未完成」。
                _fill_file_field_semantic_description_fallback(table_layout_decisions)
            table_layout_decisions = _normalize_layout_decisions(table_layout_decisions)
            if _has_non_technical_schema_names(table_layout_decisions):
                await close_connector()
                raise ValueError(
                    "layout_decisions 仍包含非英文技术表名或字段名，已拒绝写入。"
                    "请修正 table_name 与 columns[].name；中文语义放入 display_name/semantic_name/comment。"
                )
        if layout_decisions and str(datasource.type or "").strip().lower() in FILE_SOURCE_TYPES:
            table_list = _build_file_connector_table_list(table_layout_decisions)
        if is_file_source and layout_decisions and existing_table_schemas:
            explicitly_excluded_source_names = {
                _first_scalar_text(decision.get("sheet_name"), decision.get("table_ref"))
                for decision in layout_decisions
                if not _include_layout_decision_as_table(decision)
                and _first_scalar_text(decision.get("sheet_name"), decision.get("table_ref"))
            }
            table_list = _merge_existing_file_schemas_for_partial_plan(
                table_list,
                existing_table_schemas,
                excluded_source_names=explicitly_excluded_source_names,
            )

        logger.info(f"[Activity] 拉取到 {len(table_list)} 个表，datasource.type={datasource.type}")
        # 调试：查看第一张表的字段
        if table_list:
            first_table = table_list[0]
            first_cols = first_table.columns[:3] if first_table.columns else []
            logger.info(f"[Activity] 第一张表 '{first_table.table_name}' 的前3个字段: {[c.get('name') if isinstance(c, dict) else getattr(c, 'name', str(c)) for c in first_cols]}")

        excluded_sheets = set()
        if excluded_sheets:
            table_list = [t for t in table_list if t.table_name not in excluded_sheets]

        persisted_row_count = 0
        reuse_persisted_rows = False
        if is_file_source and existing_table_schemas:
            persisted_row_count = int(
                await session.scalar(
                    select(func.count(DatasourceRow.id)).where(
                        DatasourceRow.datasource_id == datasource_id,
                        or_(
                            DatasourceRow.row_state.is_(None),
                            DatasourceRow.row_state != "deleted",
                        ),
                    )
                )
                or 0
            )
            reuse_persisted_rows = _file_rows_can_be_reused(
                existing_schemas=existing_table_schemas,
                refreshed_schemas=table_list,
                persisted_row_count=persisted_row_count,
                processing_state=prior_processing_state,
            )
            # A previous failed PATCH may have overwritten schema metadata
            # while leaving datasource_rows intact. Re-import in that case so
            # the existing rows cannot make an incomplete type contract look
            # reusable.
            reuse_persisted_rows = bool(
                reuse_persisted_rows
                and (
                    semantic_only
                    or _file_schema_type_evidence_is_complete(existing_table_schemas)
                )
            )

        # 结构读取的「长事务」问题：pg_advisory_xact_lock 是事务级锁，若在函数开头获取，
        # 会把「达梦阻塞读取（asyncio.to_thread）+ 字段语义增强（LLM 网络调用，内网不可达时
        # 可能挂起数分钟）」都包进同一个事务，连接长时间 idle-in-transaction，被 PG 端
        # idle_in_transaction_session_timeout 掐断后带着残留事务还回连接池，下一次 BEGIN 报
        # asyncpg「cannot use Connection.transaction() in a manually started transaction」。
        # 因此把锁下移到真正的写区（清行 + 持久化表结构）之前，读取与 LLM 增强不占事务。
        bind = session.get_bind()
        if getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:lock_key)"),
                {"lock_key": 4_200_000_000 + int(datasource_id)},
            )

        # Relational sources do not retain rows. Clear legacy cached rows only
        # after the source schema has been read successfully. File rows are
        # removed by the importer only when their physical projection changed.
        if not is_file_source:
            from sqlalchemy import delete as sa_delete

            await session.execute(
                sa_delete(DatasourceRow).where(
                    DatasourceRow.datasource_id == datasource_id
                )
            )

        from services.data_access_schema_cache import (
            mark_datasource_schema_recognized,
            persist_connector_table_schemas,
        )
        _, schema_stats = await persist_connector_table_schemas(
            session,
            datasource=datasource,
            table_list=table_list,
            mark_connected=False,
            allow_incomplete_semantics=is_file_source,
        )
        await session.flush()
        new_tables = schema_stats["new_tables"]
        updated_tables = schema_stats["updated_tables"]
        processing_state["schema_ready"] = True
        await persist_processing_state()

        # 观察8 修复：首次结构识别即建立 accepted SchemaSnapshot 基线，使后续
        # schema drift 扫描能以本次识别结果为基线检测之后发生的 DDL 变更，
        # 而不是把第一次扫描当成基线（吞掉"识别后、首次扫描前"的变更）。
        # 已有 accepted 基线时不覆盖，后续结构变化统一交由 drift 扫描检测。
        # 注意：文件型数据源同样需要建立该基线（conv_76a944f58a34 曾因 ds70 是
        # excel、无快照而让 Dry Run 误报「结构识别尚未落库」）；不再排除文件源。
        from app.models import SchemaSnapshot as _SchemaSnapshot

        existing_accepted = await session.scalar(
            select(_SchemaSnapshot)
            .where(
                _SchemaSnapshot.data_source_id == datasource_id,
                _SchemaSnapshot.status == "accepted",
            )
            .order_by(_SchemaSnapshot.id.desc())
            .limit(1)
        )
        if existing_accepted is None:
            from services.source_observation_service import persist_schema_observation

            observation = await persist_schema_observation(
                session,
                datasource=datasource,
                tables=table_list,
                connector_type=str(datasource.type or ""),
                completeness="complete",
                observation_run_id=f"structure-recognition:{datasource_id}",
                status="accepted",
            )
            snapshot = observation.get("snapshot")
            if snapshot is not None:
                datasource.accepted_schema_snapshot_id = snapshot.id
                datasource.current_schema_snapshot_id = snapshot.id

        # 返回最新表列表
        refreshed = await session.execute(
            select(TableSchema).where(TableSchema.data_source_id == datasource_id)
        )
        all_tables = refreshed.scalars().all()
        from services.ontology_modeling_scope import OntologyModelingScopeService

        await OntologyModelingScopeService(session).reconcile_schema_inventory(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            schema_changed=bool(
                int(schema_stats.get("new_tables") or 0)
                or int(schema_stats.get("changed_tables") or 0)
                or int(schema_stats.get("removed_tables") or 0)
            ),
        )

        # 导入业务数据到 datasource_rows。
        # 文件型数据源由平台持久化真实业务数据；关系型数据库只缓存结构，
        # 样本由 SourceDataReader/connector 按需实时采样，避免在源分析中搬运业务数据。
        relationship_evidence: dict[str, Any] | None = None
        persisted_file_rows_total: int | None = None
        if is_file_source and defer_row_import and not reuse_persisted_rows:
            # A deferred import may not publish a sample into datasource_rows:
            # that table is the managed data plane consumed by mapping, preview,
            # quality, and release. The worker will first run full admission
            # checks, then either request a decision or persist accepted rows.
            declared_rows_total = sum(
                max(0, int(getattr(table, "row_count", 0) or 0))
                for table in all_tables
            )
            await persist_processing_state(
                stage="rows_pending_materialization",
                rows_ready=False,
                sample_rows_ready=False,
                sample_rows=0,
                processed_rows=0,
                total_rows=declared_rows_total,
                completion_pending=True,
            )
            datasource.config = {
                **dict(datasource.config or {}),
                "ingestion_status": "rows_pending_materialization",
                "schema_recognition_acceptance_passed": False,
            }
            fields_breakdown = schema_field_semantics_breakdown(all_tables)
            fields_total, semantic_fields_complete = (
                fields_breakdown["business_fields"],
                fields_breakdown["with_both"],
            )
            from services.data_access_schema_cache import update_schema_recognition_state

            stage_state = update_schema_recognition_state(
                datasource,
                layout_status="complete",
                data_status="pending",
                layout_fingerprint=_schema_recognition_layout_fingerprint(all_tables),
                fields_total=fields_total,
                semantic_fields_complete=semantic_fields_complete,
                semantic_error=semantic_failure_error,
                # 中文名与业务说明分开落库：否则"名字齐、说明缺"会被读成 0/N（2026-10-15 真机 ds 515 就没这两维）
                fields_with_display_name=fields_breakdown["with_display_name"],
                fields_with_description=fields_breakdown["with_description"],
            )
            expected_source_names = (
                list((datasource.config or {}).get("sheet_names") or [])
                if datasource.type == "excel"
                else []
            )
            excluded_source_names = list(dict.fromkeys([
                *list(
                    (datasource.config or {}).get(
                        "schema_recognition_excluded_source_names"
                    )
                    or []
                ),
                *[
                    _first_scalar_text(
                        decision.get("sheet_name"), decision.get("table_ref")
                    )
                    for decision in layout_decisions
                    if not _include_layout_decision_as_table(decision)
                ],
            ]))
            acceptance = build_schema_recognition_acceptance_report(
                all_tables,
                datasource_type=str(datasource.type or ""),
                storage_mode="persisted_file_rows_pending",
                expected_source_names=expected_source_names,
                excluded_source_names=excluded_source_names,
                persisted_rows_total=0,
                persistence_pending=True,
            )
            report = {
                "datasource_id": datasource_id,
                "project_id": project_id,
                "tables_total": len(all_tables),
                "new_tables": new_tables,
                "updated_tables": updated_tables,
                "storage_mode": "persisted_file_rows_pending",
                "strategy": "agent_layout_decision_refresh",
                "layout_decision_count": len(layout_decisions),
                "agent_reasoning_required": True,
                "persisted_rows_reused": False,
                "persisted_row_count": 0,
                "processing": processing_state,
                "completion_pending": True,
                "stage_state": stage_state,
                "acceptance": acceptance,
            }
            await session.flush()
            if db is None:
                await session.commit()
            await close_connector()
            return {
                "total": len(all_tables),
                "new_tables": new_tables,
                "updated_tables": updated_tables,
                "tables": [
                    {"table_name": table.table_name, "table_ref": table.table_ref}
                    for table in all_tables
                ],
                "persisted_rows_reused": False,
                "persisted_row_count": 0,
                "processing": processing_state,
                "completion_pending": True,
                "schema_recognition_report": report,
            }
        if is_file_source:
            await persist_processing_state(
                stage="row_importing",
                processed_rows=0,
                total_rows=None,
            )

            async def on_import_progress(payload: dict[str, Any]) -> None:
                await persist_processing_state(
                    processed_rows=int(payload.get("processed_rows") or 0),
                    current_table=_first_scalar_text(payload.get("table_name")),
                )

            async def mark_processing_failure(stage: str, exc: BaseException) -> None:
                try:
                    await persist_processing_state(
                        stage=stage,
                        error=str(exc)[:500],
                        completion_pending=False,
                    )
                except Exception:
                    logger.warning(
                        "[Activity] 无法持久化 Excel 处理终态 stage=%s: %s",
                        stage,
                        exc,
                        exc_info=True,
                    )

            try:
                if not reuse_persisted_rows:
                    from services.file_import_admission import (
                        ADMISSION_STATUS_AWAITING_DECISION,
                    )
                    from services.file_import_admission_service import (
                        scan_file_import_admission,
                    )

                    inspection = await scan_file_import_admission(
                        session,
                        datasource_id=int(datasource_id),
                        project_id=int(project_id),
                        connector=connector,
                        table_schemas=all_tables,
                        datasource_type=str(datasource.type or ""),
                        progress_callback=on_import_progress,
                    )
                    if inspection.get("status") == ADMISSION_STATUS_AWAITING_DECISION:
                        # 2026-10-14（S6，用户拍板）：**不再等待用户确认**。这里只登记预检报告，
                        # 并把正式行交给行物化 worker——它按"合格行照常入库、问题行一律自动排除"
                        # 处置并把问题行作为报告回传。不再新建准入人工复核任务、不再写待确认状态。
                        admission = {
                            "blocking_problem_row_count": int(
                                inspection.get("blocking_problem_row_count") or 0
                            ),
                            "issues": (inspection.get("issues") or [])[:50],
                            "layout_fingerprint": _schema_recognition_layout_fingerprint(
                                all_tables
                            ),
                            "problem_row_count": int(
                                inspection.get("problem_row_count") or 0
                            ),
                            "source_fingerprint": inspection.get("source_fingerprint"),
                            "status": "auto_disposition_queued",
                            "total_row_count": int(
                                inspection.get("total_row_count") or 0
                            ),
                        }
                        await persist_processing_state(
                            stage="admission_scanning",
                            rows_ready=False,
                            completion_pending=False,
                            admission_status="auto_disposition_queued",
                            processed_rows=int(
                                inspection.get("total_row_count") or 0
                            ),
                            total_rows=int(
                                inspection.get("total_row_count") or 0
                            ),
                        )
                        datasource.config = {
                            **dict(datasource.config or {}),
                            "file_import_admission": admission,
                            "file_import_report": admission,
                            "ingestion_status": "rows_pending_materialization",
                            "schema_recognition_acceptance_passed": False,
                        }
                        from services.data_access_schema_cache import (
                            update_schema_recognition_state,
                        )

                        fields_breakdown = schema_field_semantics_breakdown(all_tables)
                        fields_total, semantic_fields_complete = (
                            fields_breakdown["business_fields"],
                            fields_breakdown["with_both"],
                        )
                        stage_state = update_schema_recognition_state(
                            datasource,
                            layout_status="complete",
                            data_status="pending",
                            layout_fingerprint=_schema_recognition_layout_fingerprint(
                                all_tables
                            ),
                            fields_total=fields_total,
                            semantic_fields_complete=semantic_fields_complete,
                            semantic_error=semantic_failure_error,
                            # 两个维度分开落库（同 4661 处口径）
                            fields_with_display_name=fields_breakdown["with_display_name"],
                            fields_with_description=fields_breakdown["with_description"],
                        )
                        await session.flush()
                        await session.commit()
                        # 正式行交给行物化 worker（自动排除问题行 + 报告）；队列不可用时如实回报，
                        # 不阻塞结构识别结论，也不退回"等用户确认"。
                        materialization = None
                        materialization_error = None
                        try:
                            from services.datasource_row_materialization import (
                                enqueue_file_row_materialization,
                            )

                            materialization = enqueue_file_row_materialization(
                                project_id=int(project_id),
                                datasource_id=int(datasource_id),
                                task_id="",
                            )
                        except RuntimeError as exc:
                            materialization_error = str(exc)[:500]
                            datasource.config = {
                                **dict(datasource.config or {}),
                                "ingestion_status": "materialization_queue_unavailable",
                            }
                            await session.commit()
                        return {
                            "total": len(all_tables),
                            "new_tables": new_tables,
                            "updated_tables": updated_tables,
                            "tables": [
                                {
                                    "table_name": table.table_name,
                                    "table_ref": table.table_ref,
                                }
                                for table in all_tables
                            ],
                            "admission_required": False,
                            "rows_pending": True,
                            "admission": admission,
                            "materialization": materialization,
                            "materialization_error": materialization_error,
                            "completion_pending": False,
                            "persisted_rows_reused": False,
                            "persisted_row_count": 0,
                            "processing": processing_state,
                            "schema_recognition_report": {
                                "admission": admission,
                                "acceptance": {
                                    "passed": False,
                                    "rows_pending": True,
                                },
                                "datasource_id": datasource_id,
                                "processing": processing_state,
                                "project_id": project_id,
                                "stage_state": stage_state,
                                "storage_mode": "file_rows_pending",
                                "tables_total": len(all_tables),
                            },
                        }
                    await _import_datasource_rows(
                        session,
                        datasource_id,
                        project_id,
                        connector,
                        all_tables,
                        max_rows=None,
                        datasource_type=datasource.type,
                        progress_callback=on_import_progress,
                        datasource=datasource,
                        parent_revision_id=getattr(datasource, "current_data_revision_id", None),
                        schema_snapshot_id=getattr(datasource, "current_schema_snapshot_id", None),
                    )
                from services.source_relationship_evidence import (
                    apply_file_source_relationship_evidence,
                )

                relationship_evidence = await apply_file_source_relationship_evidence(
                    session,
                    datasource_id=datasource_id,
                    table_schemas=all_tables,
                )
                datasource.config = {
                    **dict(datasource.config or {}),
                    "source_relationship_evidence": relationship_evidence,
                }
                await session.flush()
                # The structure plan may omit row_count during an incremental
                # relationship PATCH. Reconcile the cache from the persisted rows
                # before building acceptance, so preview and acceptance share one
                # authoritative count.
                persisted_file_rows_total = await _sync_persisted_file_row_counts(
                    session,
                    datasource_id=datasource_id,
                    table_schemas=all_tables,
                )
                persisted_row_count = persisted_file_rows_total
                # Row counts are authoritative only after persisted rows have
                # been reconciled. Build the confirmed logical tables afterwards
                # so their source metadata is accurate as well.
                if str(datasource.type or "").strip().lower() in FILE_SOURCE_TYPES and all_tables:
                    await _sync_confirmed_logical_tables(
                        session,
                        datasource_id,
                        project_id,
                        all_tables,
                    )
                await persist_processing_state(
                    stage="completed",
                    rows_ready=True,
                    processed_rows=int(persisted_file_rows_total or 0),
                    total_rows=int(persisted_file_rows_total or 0),
                    completion_pending=False,
                )
            except asyncio.CancelledError as exc:
                await mark_processing_failure("cancelled", exc)
                raise
            except Exception as exc:
                await mark_processing_failure("failed", exc)
                raise
            finally:
                await close_connector()
        logger.info(f"[Activity] 表结构刷新完成 - total={len(all_tables)}, new={new_tables}, updated={updated_tables}")

        await close_connector()
        storage_mode = "persisted_file_rows" if is_file_source else "live_connector"
        expected_source_names = (
            list((datasource.config or {}).get("sheet_names") or [])
            if datasource.type == "excel"
            else []
        )
        excluded_source_names = list(dict.fromkeys([
            *list(
                (datasource.config or {}).get(
                    "schema_recognition_excluded_source_names"
                )
                or []
            ),
            *[
                _first_scalar_text(
                    decision.get("sheet_name"), decision.get("table_ref")
                )
                for decision in layout_decisions
                if not _include_layout_decision_as_table(decision)
            ],
        ]))
        acceptance = build_schema_recognition_acceptance_report(
            all_tables,
            datasource_type=str(datasource.type or ""),
            storage_mode=storage_mode,
            expected_source_names=expected_source_names,
            excluded_source_names=excluded_source_names,
            persisted_rows_total=persisted_file_rows_total,
            allow_empty_persistence=(
                is_file_source
                and persisted_file_rows_total == 0
                and all(
                    int(getattr(table, "row_count", 0) or 0) == 0
                    for table in all_tables
                )
            ),
        )
        fields_breakdown = schema_field_semantics_breakdown(all_tables)
        fields_total, semantic_fields_complete = (
            fields_breakdown["business_fields"],
            fields_breakdown["with_both"],
        )
        from services.data_access_schema_cache import update_schema_recognition_state

        stage_state = update_schema_recognition_state(
            datasource,
            layout_status="complete",
            data_status="complete",
            layout_fingerprint=_schema_recognition_layout_fingerprint(all_tables),
            fields_total=fields_total,
            semantic_fields_complete=semantic_fields_complete,
            semantic_error=semantic_failure_error,
            # 两个维度分开落库（同 4661 处口径）
            fields_with_display_name=fields_breakdown["with_display_name"],
            fields_with_description=fields_breakdown["with_description"],
        )
        if acceptance.get("passed") is True:
            mark_datasource_schema_recognized(
                datasource,
                table_count=len(all_tables),
            )
            datasource.config = {
                **dict(datasource.config or {}),
                "schema_recognition_acceptance_passed": True,
                "structure_material_report": structure_material_report,
            }
        else:
            datasource.status = "connected"
            datasource.config = {
                **dict(datasource.config or {}),
                "ingestion_status": "schema_recognition_incomplete",
                "recognized_table_count": len(all_tables),
                "schema_recognition_acceptance_passed": False,
                "structure_material_report": structure_material_report,
            }
            # 时间口径（2026-10-15 拍板）：库里统一 UTC 朴素值（与模型 `created_at` 一致），
            # 本地时间只在出口渲染。此前这里写本地 `datetime.now()`，同一行差 8 小时。
            datasource.connected_at = datasource.connected_at or utc_now()
            datasource.updated_at = utc_now()
        await session.flush()
        if db is None:
            await session.commit()
        report = {
            "datasource_id": datasource_id,
            "project_id": project_id,
            "tables_total": len(all_tables),
            "new_tables": new_tables,
            "updated_tables": updated_tables,
            "storage_mode": storage_mode,
            "strategy": "agent_layout_decision_refresh" if layout_decisions else "deterministic_connector_refresh",
            "layout_decision_count": len(layout_decisions),
            "agent_reasoning_required": True,
            "semantic_translation": semantic_translation_report,
            "semantic_description": semantic_description_report,
            "structure_material": structure_material_report,
            "persisted_rows_reused": reuse_persisted_rows,
            "persisted_row_count": persisted_row_count,
            "relationship_evidence": relationship_evidence,
            "processing": processing_state,
            "stage_state": stage_state,
            "acceptance": acceptance,
        }
        return {
            "total": len(all_tables),
            "new_tables": new_tables,
            "updated_tables": updated_tables,
            "tables": [{"table_name": t.table_name, "table_ref": t.table_ref} for t in all_tables],
            "semantic_translation": semantic_translation_report,
            "semantic_description": semantic_description_report,
            "structure_material": structure_material_report,
            "persisted_rows_reused": reuse_persisted_rows,
            "persisted_row_count": persisted_row_count,
            "processing": processing_state,
            "schema_recognition_report": report,
        }


async def _complete_semantic_material_only_transaction(
    session: AsyncSession,
    *,
    external_session: bool,
) -> None:
    if not external_session:
        await session.commit()


async def _sync_confirmed_logical_tables(
    session: AsyncSession,
    datasource_id: int,
    project_id: int,
    table_schemas: list
):
    """将 TableSchema 同步为 ConfirmedLogicalTable（用于刷新表结构后的展示）。

    Args:
        session: 数据库会话
        datasource_id: 数据源 ID
        project_id: 项目 ID
        table_schemas: TableSchema 列表
    """
    from app.models import ArtifactBundle, ConfirmedLogicalTable
    import uuid

    def _normalize_confirmed_column(col: dict) -> dict:
        name = col.get("name") or col.get("field_name") or col.get("column_name") or ""
        column_type = col.get("type") or col.get("data_type") or col.get("inferred_type") or "string"
        display_name = (
            col.get("display_name")
            or col.get("displayName")
            or col.get("semantic_name")
            or col.get("semanticName")
            or col.get("comment")
            or col.get("business_name")
            or col.get("businessName")
            or ""
        )
        semantic_name = col.get("semantic_name") or col.get("semanticName") or display_name
        comment = col.get("comment") or display_name
        normalized = {
            "name": name,
            "display_name": display_name,
            "semantic_name": semantic_name,
            "type": column_type,
            "data_type": col.get("data_type") or col.get("dataType") or column_type,
            "nullable": col.get("nullable", True),
            "comment": comment,
        }
        if "primary_key" in col or "primaryKey" in col:
            normalized["primary_key"] = bool(col.get("primary_key") or col.get("primaryKey"))
        if isinstance(col.get("source_ref"), dict):
            normalized["source_ref"] = col["source_ref"]
        if col.get("semantic_name_en"):
            normalized["semantic_name_en"] = col["semantic_name_en"]
        if col.get("technical_name_method"):
            normalized["technical_name_method"] = col["technical_name_method"]
        return normalized

    # 查找或创建 ArtifactBundle
    bundle_result = await session.execute(
        select(ArtifactBundle).where(
            ArtifactBundle.project_id == project_id,
            ArtifactBundle.data_source_id == datasource_id,
        ).order_by(ArtifactBundle.created_at.desc()).limit(1)
    )
    bundle = bundle_result.scalar_one_or_none()

    if not bundle:
        # 创建新的 bundle
        bundle = ArtifactBundle(
            bundle_id=f"refresh_{datasource_id}_{uuid.uuid4().hex[:8]}",
            project_id=project_id,
            data_source_id=datasource_id,
            analysis_run_id=f"refresh_{datasource_id}_{int(__import__('time').time())}",
            bundle_type="source_analysis",
            schema_version="v1",
            status="completed",
            metadata={
                "source": "refresh_schemas",
                "description": "通过刷新表结构创建的逻辑表"
            }
        )
        session.add(bundle)
        await session.flush()

    # 删除旧的 ConfirmedLogicalTable
    await session.execute(
        select(ConfirmedLogicalTable).where(
            ConfirmedLogicalTable.bundle_id == bundle.id
        )
    )
    old_tables = (await session.execute(
        select(ConfirmedLogicalTable).where(
            ConfirmedLogicalTable.bundle_id == bundle.id
        )
    )).scalars().all()

    for old_table in old_tables:
        await session.delete(old_table)

    # 创建新的 ConfirmedLogicalTable
    for ts in table_schemas:
        source_ref = {}
        for col in (getattr(ts, "columns", None) or []):
            if isinstance(col, dict) and isinstance(col.get("source_ref"), dict):
                source_ref = col["source_ref"]
                break
        sheet_name = source_ref.get("sheet_name") or ts.table_ref or ts.table_name
        header_row = int(source_ref.get("header_row") or 1)
        data_start_row = int(source_ref.get("data_start_row") or header_row + 1)
        # Internal identifiers must stay independent from user-controlled table
        # names. Long translated names are valid business metadata, while the
        # persisted identifier has a fixed VARCHAR(64) contract.
        confirmed_table_id = f"clt_{uuid.uuid4().hex}"
        logical_table = ConfirmedLogicalTable(
            confirmed_table_id=confirmed_table_id,
            project_id=project_id,
            data_source_id=datasource_id,
            bundle_id=bundle.id,
            name=ts.table_name,
            display_name=ts.table_comment or ts.table_name,
            source_object_ref={
                "sheet_name": sheet_name,
                "data_region": {
                    "header_row": header_row,
                    "data_start_row": data_start_row,
                    "total_rows": ts.row_count or 0,
                }
            },
            columns=[
                _normalize_confirmed_column(col)
                for col in (ts.columns or [])
                if isinstance(col, dict)
            ],
            status="confirmed",
        )
        session.add(logical_table)

    await session.flush()
    logger.info(f"[Activity] 已同步 {len(table_schemas)} 个逻辑表到 ConfirmedLogicalTable")


async def _get_project_sync_policy(session: AsyncSession, project_id: int) -> dict:
    """读取项目同步策略配置。"""
    try:
        from sqlalchemy import text as sa_text
        r = await session.execute(
            sa_text("SELECT config FROM sync_policies WHERE project_id = :pid ORDER BY updated_at DESC LIMIT 1"),
            {"pid": project_id}
        )
        row = r.fetchone()
        if row and row[0]:
            import json as _json
            if isinstance(row[0], str):
                return _json.loads(row[0])
            return row[0] if isinstance(row[0], dict) else {}
    except Exception:
        pass
    return {}


async def _import_datasource_rows(
    session: AsyncSession,
    datasource_id: int,
    project_id: int,
    connector,
    table_schemas: list,
    max_rows: int | None = None,
    datasource_type: str = "",
    progress_callback: Any = None,
    datasource: Any = None,
    parent_revision_id: int | None = None,
    schema_snapshot_id: int | None = None,
    admission_collector: Any = None,
    admission_filter: Any = None,
    segment_rows: int = 0,
    checkpoint: dict[str, Any] | None = None,
    checkpoint_admission_id: str | None = None,
    checkpoint_exclude_problem_rows: bool = False,
):
    """导入样本数据到 datasource_rows 表（所有数据源类型统一），支持项目级抽样策略。

    Excel/CSV/JSON：全量导入（受 ``max_rows`` 与分段/断点控制）。
    MySQL/PostgreSQL 等关系型 DB：**通过连接器做有界读取（``preview_data`` 头 N 行，自然顺序）
    后落库**，不做随机/分层抽样——关系型源只承诺受控分页（代表性抽样只对已落库文件行生效，
    见 ``services/source_data_reader.py``）。项目策略 ``dataAccessDefaults`` 目前只作为
    预览默认值（``previewRows`` / ``samplingStrategy``）使用，不改变本函数的导入口径。

    读完后所有后续操作（预览、知识提取、源分析、本体建模）
    直接从 DB 读，不再需要重读源文件。

    正式全量导入（``max_rows is None`` 且非准入扫描）还支持分段提交：
    ``segment_rows > 0`` 时每写入一段就提交一次事务，并把断点
    （``datasource.config.excel_processing.segmented_import``）与行数据
    放在同一事务里原子落盘；传入 ``checkpoint`` 则从断点续导。
    """
    if not hasattr(connector, 'preview_data'):
        return

    from app.models import DatasourceRow, SourceDataChangeBatch, SourceDataRevision
    from sqlalchemy import insert as sa_insert
    from sqlalchemy.ext.asyncio import AsyncSession
    from services.managed_file_data_service import build_row_key, canonical_row_hash
    import json as _json
    from uuid import uuid4

    scan_only = admission_collector is not None
    if scan_only and admission_filter is not None:
        raise ValueError("文件准入扫描与正式行过滤不能在同一次导入中同时执行")
    resuming = bool(
        not scan_only
        and isinstance(checkpoint, dict)
        and int(segment_rows or 0) > 0
        and int(checkpoint.get("committed_rows") or 0) > 0
    )
    if resuming and max_rows is not None:
        raise ValueError("断点续导只适用于不限行的正式全量导入")
    if not scan_only and not resuming:
        # A full parser refresh must not silently overwrite rows that users have
        # edited in the managed PostgreSQL data plane. Existing managed rows must
        # go through the explicit reimport preview/apply conflict workflow.
        # 断点续导跳过删除：已提交分段保留，未提交分段早已随中断事务回滚。
        from sqlalchemy import delete as sa_delete
        scalar = getattr(session, "scalar", None)
        if (
            datasource is not None
            and getattr(datasource, "current_data_revision_id", None)
            and callable(scalar)
        ):
            existing_count = int(await scalar(
                select(func.count(DatasourceRow.id)).where(
                    DatasourceRow.datasource_id == int(datasource_id),
                    DatasourceRow.row_state != "deleted",
                )
            ) or 0)
            if existing_count:
                raise RuntimeError(
                    "该文件数据源已有托管数据，请先通过‘重导入对账’预览并确认冲突后再刷新"
                )
        await session.execute(
            sa_delete(DatasourceRow).where(DatasourceRow.datasource_id == datasource_id)
        )

    # Create the revision before writing rows so every inserted row can carry
    # the same immutable revision id.  ``pending`` is only visible inside the
    # current transaction; successful completion below changes it to
    # ``accepted`` and appends the auditable change batch.  Lightweight test
    # sessions from older contracts do not expose ``add``; row persistence
    # remains compatible for those adapters while real AsyncSession instances
    # always create the revision contract.
    parent_revision_id = parent_revision_id or getattr(
        datasource, "current_data_revision_id", None
    )
    schema_snapshot_id = schema_snapshot_id or getattr(
        datasource, "current_schema_snapshot_id", None
    )
    # A bounded probe is only an inspection sample.  It must not advance the
    # source's accepted-data revision or emit a change batch: doing so would
    # make a deferred file import look complete and expose sample rows as the
    # authoritative source version.  The relational-source path also uses a
    # bounded cap, so this keeps its controlled samples out of the revision
    # history as well.
    track_revision = max_rows is None and not scan_only
    revision: SourceDataRevision | None = None
    revision_id: int | None = None
    add_entity = getattr(session, "add", None)
    if resuming:
        # 断点续导复用第一个分段创建的 pending 修订，不再新建。
        revision_id = int(checkpoint.get("revision_id") or 0) or None
        parent_revision_id = (
            int(checkpoint.get("parent_revision_id") or 0) or None
        )
        schema_snapshot_id = (
            int(checkpoint.get("schema_snapshot_id") or 0) or None
        )
        if revision_id is None:
            raise RuntimeError("断点续导失败：断点缺少修订记录 ID")
        revision = await session.get(SourceDataRevision, revision_id)
        if revision is None or str(getattr(revision, "status", "") or "") != "pending":
            raise RuntimeError("断点续导失败：修订记录不存在或已非 pending")
    elif track_revision and callable(add_entity):
        revision = SourceDataRevision(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            parent_revision_id=parent_revision_id,
            schema_snapshot_id=schema_snapshot_id,
            content_fingerprint=f"pending:{uuid4().hex}",
            row_count=0,
            origin="file_import",
            status="pending",
        )
        add_entity(revision)
        await session.flush()
        raw_revision_id = getattr(revision, "id", None)
        revision_id = int(raw_revision_id) if isinstance(raw_revision_id, int) else None

    segmented = bool(
        not scan_only
        and track_revision
        and int(segment_rows or 0) > 0
        and datasource is not None
    )
    if segmented and not resuming:
        from services.file_import_segmentation import (
            new_segmented_checkpoint,
            source_file_signature,
        )

        checkpoint = new_segmented_checkpoint(
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            schema_snapshot_id=schema_snapshot_id,
            layout_fingerprint=_schema_recognition_layout_fingerprint(table_schemas),
            segment_rows=segment_rows,
            source_file=source_file_signature(
                _file_connector_config(datasource, int(project_id))
            ),
            admission_id=checkpoint_admission_id,
            exclude_problem_rows=checkpoint_exclude_problem_rows,
        )
    if resuming and not segmented:
        raise RuntimeError("断点续导需要启用分段提交（segment_rows > 0）")
    checkpoint = checkpoint if isinstance(checkpoint, dict) else None

    total_rows = 0
    if resuming:
        total_rows = int((checkpoint or {}).get("committed_rows") or 0)
    declared_row_counts_before_import = [
        getattr(schema, "row_count", None)
        for schema in (table_schemas or [])
    ]
    batch_size = _excel_row_import_batch_size()
    import_errors: list[str] = []
    use_core_batch_insert = isinstance(session, AsyncSession)
    fingerprint_hasher = hashlib.sha256()
    # 分段模式：每个分段用独立摘要器，再串接成可续算的内容指纹链。
    segment_hasher = hashlib.sha256()
    segment_uncommitted_rows = 0
    table_row_counts: dict[str, int] = {}
    if resuming:
        table_row_counts = {
            str(name): int(count or 0)
            for name, count in ((checkpoint or {}).get("table_row_counts") or {}).items()
        }

    async def persist_batch(rows: list[dict[str, Any]]) -> None:
        """Persist one bounded batch without retaining ORM row instances."""
        if not rows:
            return
        if use_core_batch_insert:
            if await _copy_datasource_row_batch(session, rows):
                return
            await session.execute(sa_insert(DatasourceRow), rows)
            return
        # Lightweight fake sessions and legacy adapters keep the old contract.
        session.add_all([
            DatasourceRow(
                datasource_id=datasource_id,
                table_name=row["table_name"],
                row_key=row["row_key"],
                row_index=row["row_index"],
                row_data=row["row_data"],
                row_hash=row["row_hash"],
                row_version=row.get("row_version", 1),
                data_revision_id=row.get("data_revision_id"),
                row_state=row.get("row_state", "active"),
                source_row_ref=row.get("source_row_ref") or {},
            )
            for row in rows
        ])
        await session.flush()

    async def persist_import_rows(
        rows: list[dict[str, Any]],
        *,
        table_name: str,
        table_schema: Any,
    ) -> int:
        """Persist or preflight bounded chunks without retaining ORM rows."""
        nonlocal total_rows, segment_uncommitted_rows
        persisted = 0
        for start in range(0, len(rows), batch_size):
            chunk = rows[start:start + batch_size]
            if scan_only:
                await admission_collector.add_rows(table_schema, chunk)
            else:
                await persist_batch(chunk)
            persisted += len(chunk)
            total_rows += len(chunk)
            segment_uncommitted_rows += len(chunk)
            logger.info(
                "[Activity] %s进度: table=%s processed_rows=%s batch_size=%s",
                "文件准入预检" if scan_only else "导入",
                table_name,
                total_rows,
                len(chunk),
            )
            if callable(progress_callback):
                progress_payload = {
                    "processed_rows": total_rows,
                    "table_name": table_name,
                }
                callback_result = progress_callback(progress_payload)
                if inspect.isawaitable(callback_result):
                    await callback_result
            # The connector is a synchronous generator. Explicitly yielding
            # after each persisted chunk keeps AI run leases and watchdog
            # heartbeats alive during large workbook imports.
            await asyncio.sleep(0)
        return persisted

    def primary_key_fields(table_schema: Any) -> list[str]:
        """Resolve the persisted/inferred identity fields for one table."""
        raw_primary_key = getattr(table_schema, "primary_key", None)
        if isinstance(raw_primary_key, str):
            fields = [raw_primary_key.strip()] if raw_primary_key.strip() else []
        elif isinstance(raw_primary_key, (list, tuple, set)):
            fields = [str(value).strip() for value in raw_primary_key if str(value).strip()]
        else:
            fields = []
        if fields:
            return fields
        for column in getattr(table_schema, "columns", None) or []:
            if not isinstance(column, dict) or not column.get("primary_key"):
                continue
            name = str(column.get("name") or column.get("column_name") or "").strip()
            if name:
                fields.append(name)
        return fields

    async def accepted_source_rows(
        *,
        table_name: str,
        rows: list[dict[str, Any]],
        source_offset: int,
    ) -> list[tuple[int, dict[str, Any]]]:
        indexed_rows = [
            (source_offset + index, row)
            for index, row in enumerate(rows)
        ]
        if admission_filter is None:
            return indexed_rows
        filter_rows = getattr(admission_filter, "filter_import_rows", None)
        if not callable(filter_rows):
            raise ValueError("文件准入过滤器不支持按行定位排除")
        candidates = [
            {"row_index": row_index, "row_data": row}
            for row_index, row in indexed_rows
        ]
        filtered = filter_rows(table_name, candidates)
        if hasattr(filtered, "__await__"):
            filtered = await filtered
        accepted_indexes = {
            int(item.get("row_index"))
            for item in filtered
            if isinstance(item, dict) and item.get("row_index") is not None
        }
        return [
            (row_index, row)
            for row_index, row in indexed_rows
            if row_index in accepted_indexes
        ]

    def resolve_row_identity(
        row_data: dict[str, Any],
        *,
        table_schema: Any,
        table_ref: str,
        source_row_number: int,
    ) -> tuple[str, str, str]:
        """Compute the stable (base_key, physical_key, identity_kind) for one row."""
        table_name = str(getattr(table_schema, "table_name", "") or "")
        key_fields = primary_key_fields(table_schema)
        physical_key = f"{table_ref or table_name}:row:{int(source_row_number)}"
        if len(physical_key) > 460:
            physical_key = "sha256:" + hashlib.sha256(physical_key.encode("utf-8")).hexdigest()
        if key_fields and all(row_data.get(field) not in (None, "") for field in key_fields):
            base_key = build_row_key(row_data, key_fields=key_fields)
            identity_kind = "primary_key"
        else:
            # Without a declared identity, the physical row location is the
            # only honest stable reference.  Reuse the managed-data helper so
            # re-import and CRUD paths agree on the key format.
            base_key = build_row_key(
                row_data,
                key_fields=key_fields,
                source_row_ref={"physical_key": physical_key},
                fallback=physical_key,
            )
            identity_kind = "physical_row"
        return base_key, physical_key, identity_kind

    async def seed_resumed_identity_occurrences(
        rows: list[tuple[int, dict[str, Any]]],
        *,
        table_name: str,
        table_schema: Any,
        table_ref: str,
        data_start_row: int,
    ) -> None:
        """Pre-load existing occurrence counts so resumed duplicate numbering continues.

        断点续导时，已提交分段里“恰好出现一次”的 base_key 没有记录在
        duplicate_offsets 里；这里用唯一部分索引批量核对本批 base_key 是否
        已落库，命中则把下一次编号从 1 开始，避免与已提交行冲突。
        """
        if not resuming:
            return
        base_keys: list[str] = []
        for row_index, row in rows:
            base_key, _physical_key, _kind = resolve_row_identity(
                row_to_json_safe(dict(row or {})),
                table_schema=table_schema,
                table_ref=table_ref,
                source_row_number=max(1, int(data_start_row or 1)) + row_index,
            )
            base_keys.append(base_key)
        base_keys = list(dict.fromkeys(base_keys))
        if not base_keys:
            return
        existing = (
            await session.execute(
                select(DatasourceRow.row_key).where(
                    DatasourceRow.datasource_id == int(datasource_id),
                    DatasourceRow.table_name == table_name,
                    DatasourceRow.row_key.in_(base_keys),
                    or_(
                        DatasourceRow.row_state.is_(None),
                        DatasourceRow.row_state != "deleted",
                    ),
                )
            )
        ).scalars().all()
        if not existing:
            return
        seen = table_key_counts.setdefault(table_name, {})
        for key in existing:
            seen.setdefault(str(key), 1)

    def build_import_row(
        row: Any,
        *,
        table_schema: Any,
        table_ref: str,
        row_index: int,
        source_row_number: int,
    ) -> dict[str, Any]:
        """Normalize one source row and attach deterministic v2 identity data."""
        # 旧 identity/hash 继续采用既有规范；类型保真单独版本化，禁止重解释旧行。
        row_data = row_to_json_safe(dict(row or {}))
        persisted_data, typed_metadata = encode_persisted_row(dict(row or {}))
        table_name = str(getattr(table_schema, "table_name", "") or "")
        base_key, physical_key, identity_kind = resolve_row_identity(
            row_data,
            table_schema=table_schema,
            table_ref=table_ref,
            source_row_number=source_row_number,
        )

        seen = table_key_counts.setdefault(table_name, {})
        occurrence = int(seen.get(base_key) or 0)
        seen[base_key] = occurrence + 1
        row_key = base_key if occurrence == 0 else f"{base_key}:duplicate:{occurrence}"
        source_row_ref = {
            "contract": "source_row_ref/v1",
            "typed_values": typed_metadata,
            "source_kind": "file_import",
            "table_ref": table_ref or table_name,
            "row_index": int(row_index),
            "row_number": int(source_row_number),
            "physical_key": physical_key,
            "identity_kind": identity_kind,
        }
        if occurrence:
            source_row_ref["identity_conflict"] = True
            source_row_ref["identity_conflict_occurrence"] = occurrence
        row_hash = canonical_row_hash(row_data)
        active_hasher = segment_hasher if segmented else fingerprint_hasher
        active_hasher.update(
            json.dumps(
                {
                    "table_name": table_name,
                    "row_key": row_key,
                    "row_hash": row_hash,
                    "row_index": int(row_index),
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8")
        )
        active_hasher.update(b"\n")
        table_row_counts[table_name] = int(table_row_counts.get(table_name) or 0) + 1
        return {
            "datasource_id": int(datasource_id),
            "table_name": table_name,
            "row_key": row_key,
            "row_index": int(row_index),
            "row_data": persisted_data,
            "row_hash": row_hash,
            "row_version": 1,
            "data_revision_id": revision_id,
            "row_state": "active",
            "source_row_ref": source_row_ref,
        }

    # Per-table duplicate detection prevents a malformed/inferred duplicate
    # primary key from aborting the whole import on the partial unique index.
    table_key_counts: dict[str, dict[str, int]] = {}

    async def commit_segment(
        *,
        table_name: str,
        table_finished: bool,
        source_offset: int,
        type_profiles: dict[str, Any] | None = None,
    ) -> None:
        """提交当前分段并把断点与行数据放在同一事务里原子落盘。

        分段提交后本函数会刷新 ``datasource``，使下一段从数据库里读回
        最新的断点状态；未提交分段在中断时随事务一起回滚，因此断点与
        已持久化行永远一致。
        """
        nonlocal segment_uncommitted_rows, segment_hasher, revision
        if not segmented or checkpoint is None:
            return
        if segment_uncommitted_rows <= 0 and not table_finished:
            return
        from services.file_import_segmentation import (
            accumulator_state,
            fingerprint_chain_update,
            merge_duplicate_offsets,
        )

        if segment_uncommitted_rows > 0:
            checkpoint["fingerprint_chain"] = fingerprint_chain_update(
                checkpoint.get("fingerprint_chain") or "",
                segment_hasher.hexdigest(),
            )
            checkpoint["committed_rows"] = int(
                checkpoint.get("committed_rows") or 0
            ) + segment_uncommitted_rows
            checkpoint["table_row_counts"][table_name] = int(
                table_row_counts.get(table_name) or 0
            )
            segment_hasher = hashlib.sha256()
            segment_uncommitted_rows = 0
        merge_duplicate_offsets(
            checkpoint,
            table_name=table_name,
            seen_counts=table_key_counts.get(table_name) or {},
        )
        if type_profiles is not None:
            profiles = dict(checkpoint.get("type_profiles") or {})
            profiles[table_name] = {
                str(column_name): accumulator_state(accumulator)
                for column_name, accumulator in type_profiles.items()
            }
            checkpoint["type_profiles"] = profiles
        if table_finished:
            tables_done = list(checkpoint.get("tables_done") or [])
            if table_name not in tables_done:
                tables_done.append(table_name)
            checkpoint["tables_done"] = tables_done
            checkpoint["current_table"] = None
            checkpoint["current_table_source_offset"] = 0
        else:
            checkpoint["current_table"] = table_name
            checkpoint["current_table_source_offset"] = int(source_offset or 0)

        # 断点与行数据同一事务提交：崩溃后要么两者都在，要么都不在。
        processing_state = dict(
            (getattr(datasource, "config", None) or {}).get("excel_processing") or {}
        )
        processing_state.update({
            "stage": "row_importing",
            "segmented_import": checkpoint,
            "processed_rows": int(checkpoint.get("committed_rows") or 0),
            "current_table": checkpoint.get("current_table"),
        })
        datasource.config = {
            **dict(getattr(datasource, "config", None) or {}),
            "excel_processing": processing_state,
            "ingestion_status": "row_materializing",
        }
        await session.commit()
        refresh = getattr(session, "refresh", None)
        if callable(refresh):
            await refresh(datasource)
        # 提交后 ORM 实例已过期；下一段以数据库中的断点为准。
        revision = None

    for ts in table_schemas:
        # 断点续导：已完成提交的表直接跳过；正在导入的表从断点偏移继续。
        if resuming and str(ts.table_name) in set((checkpoint or {}).get("tables_done") or []):
            logger.info(
                "[Activity] 断点续导跳过已提交表: table=%s", ts.table_name
            )
            continue
        # Get original sheet name and parse params from connector metadata.
        # New connector contract stores source_ref on columns so human-facing
        # table_comment can remain a semantic display name.
        sheet_name = ts.table_name
        header_row = 0
        skiprows = 0
        data_start_row = 1
        source_ref = {}
        for col in (getattr(ts, "columns", None) or []):
            if isinstance(col, dict) and isinstance(col.get("source_ref"), dict):
                source_ref = col["source_ref"]
                break
        if source_ref:
            if source_ref.get("sheet_name"):
                sheet_name = source_ref["sheet_name"]
            if source_ref.get("header_row") is not None:
                header_row = int(source_ref["header_row"] or 0)
            if source_ref.get("data_start_row") is not None:
                data_start_row = int(source_ref["data_start_row"] or 0)
                skiprows = max(0, data_start_row - 1)
        if ts.table_comment:
            try:
                cj = _json.loads(ts.table_comment)
                src = cj.get("source_ref", {})
                if src.get("sheet_name"):
                    sheet_name = src["sheet_name"]
                if src.get("header_row") is not None:
                    header_row = src["header_row"]
                if src.get("data_start_row") is not None:
                    skiprows = src["data_start_row"] - 1 if src["data_start_row"] > 0 else 0
            except (_json.JSONDecodeError, TypeError):
                pass

        try:
            # 使用原始 sheet_name（非 AI 生成的 block_id）读取数据
            table_ref = ts.table_ref or ts.table_name
            preview_ref = sheet_name  # 原始 sheet 名
            # 获取 AI 分析标记的需跳过列
            skip_cols = None
            if source_ref:
                skip_cols = source_ref.get("skip_columns")
            if ts.table_comment:
                try:
                    _cj = _json.loads(ts.table_comment) if isinstance(ts.table_comment, str) else ts.table_comment
                    skip_cols = skip_cols or (_cj.get("source_ref") or {}).get("skip_columns")
                except Exception:
                    pass
            logger.info(f"[Activity] 导入数据: table={ts.table_name}, sheet={preview_ref}, ref={table_ref}, header={header_row}, skip={skiprows}, skip_cols={skip_cols}")
            columns = getattr(ts, "columns", None)
            type_profiles = {
                str(column.get("name")): FieldTypeAccumulator()
                for column in (columns or [])
                if isinstance(column, dict) and str(column.get("name") or "").strip()
            }
            # 断点续导：恢复当前表的来源行偏移、已提交行数、重复键计数和
            # 类型依据累加器，保证 row_index/row_key/类型画像与一次性导入
            # 完全一致。
            resume_table = bool(
                resuming
                and str((checkpoint or {}).get("current_table") or "") == str(ts.table_name)
            )
            skip_remaining = 0
            base_row_count = 0
            if resume_table:
                from services.file_import_segmentation import (
                    accumulator_from_state,
                    seed_duplicate_offsets,
                )

                skip_remaining = int(
                    (checkpoint or {}).get("current_table_source_offset") or 0
                )
                base_row_count = int(
                    ((checkpoint or {}).get("table_row_counts") or {}).get(
                        str(ts.table_name)
                    )
                    or 0
                )
                table_key_counts.setdefault(str(ts.table_name), {}).update(
                    seed_duplicate_offsets(checkpoint, table_name=str(ts.table_name))
                )
                persisted_profiles = (
                    ((checkpoint or {}).get("type_profiles") or {}).get(str(ts.table_name))
                    or {}
                )
                type_profiles = {
                    column_name: (
                        accumulator_from_state(persisted_profiles.get(column_name))
                        or FieldTypeAccumulator()
                    )
                    for column_name in type_profiles
                }
                logger.info(
                    "[Activity] 断点续导表: table=%s offset=%s committed=%s",
                    ts.table_name,
                    skip_remaining,
                    base_row_count,
                )

            def observe_type_values(rows: list[dict[str, Any]]) -> None:
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    for column_name, accumulator in type_profiles.items():
                        accumulator.add(row.get(column_name))

            if resuming and not hasattr(connector, "iter_all_rows_physical") and not hasattr(connector, "iter_all_rows"):
                raise RuntimeError("断点续导需要支持流式读取的连接器")

            if hasattr(connector, "iter_all_rows_physical"):
                _require_excel_source_contract(columns)
                source_row_count = skip_remaining
                row_count = base_row_count
                for batch in connector.iter_all_rows_physical(
                    preview_ref,
                    header_row=header_row,
                    skiprows=skiprows,
                ):
                    if max_rows is not None and source_row_count >= max_rows:
                        break
                    normalized_batch = _remap_physical_rows_to_schema_columns(batch, columns)
                    skipped_in_batch = 0
                    if skip_remaining > 0:
                        skipped_in_batch = min(skip_remaining, len(normalized_batch))
                        normalized_batch = normalized_batch[skipped_in_batch:]
                        skip_remaining -= skipped_in_batch
                        source_row_count += skipped_in_batch
                    if max_rows is not None:
                        normalized_batch = normalized_batch[: max(0, max_rows - source_row_count)]
                    if not normalized_batch:
                        # 只有连接器真的产出空批才结束；因跳过断点偏移而变空的批继续读下一批。
                        if skipped_in_batch:
                            continue
                        break
                    admitted_rows = await accepted_source_rows(
                        table_name=ts.table_name,
                        rows=normalized_batch,
                        source_offset=source_row_count,
                    )
                    if resume_table:
                        await seed_resumed_identity_occurrences(
                            admitted_rows,
                            table_name=str(ts.table_name),
                            table_schema=ts,
                            table_ref=str(table_ref or ts.table_name),
                            data_start_row=int(data_start_row or 1),
                        )
                    observe_type_values([row for _, row in admitted_rows])
                    batch_insert: list[dict[str, Any]] = []
                    for row_index, row in admitted_rows:
                        batch_insert.append(
                            build_import_row(
                                row,
                                table_schema=ts,
                                table_ref=str(table_ref or ts.table_name),
                                row_index=row_index,
                                source_row_number=max(1, int(data_start_row or 1)) + row_index,
                            )
                        )
                    await persist_import_rows(
                        batch_insert,
                        table_name=ts.table_name,
                        table_schema=ts,
                    )
                    source_row_count += len(normalized_batch)
                    row_count += len(batch_insert)
                    if segmented and segment_uncommitted_rows >= segment_rows:
                        await commit_segment(
                            table_name=str(ts.table_name),
                            table_finished=False,
                            source_offset=source_row_count,
                            type_profiles=type_profiles,
                        )
                if max_rows is None and not scan_only:
                    ts.row_count = row_count
            elif not hasattr(connector, 'iter_all_rows'):
                # 回退到 preview_data（老代码兼容）
                preview_kwargs = {
                    "limit": max_rows,
                    "offset": 0,
                    "header_row": header_row,
                    "skiprows": skiprows,
                    "skip_columns": skip_cols,
                }
                if max_rows is None:
                    preview_kwargs["limit"] = None
                raw_rows = await connector.preview_data(
                    preview_ref,
                    **_filter_callable_kwargs(connector.preview_data, preview_kwargs),
                )
                if not raw_rows:
                    continue
                normalized_rows = _normalize_preview_rows(raw_rows)
                normalized_rows = _remap_rows_to_schema_columns(normalized_rows, columns)
                if max_rows is not None:
                    normalized_rows = normalized_rows[:max_rows]
                admitted_rows = await accepted_source_rows(
                    table_name=ts.table_name,
                    rows=normalized_rows,
                    source_offset=0,
                )
                observe_type_values([row for _, row in admitted_rows])
                row_count = base_row_count + len(admitted_rows)
                # Batch insert for fallback path
                batch_insert: list[dict[str, Any]] = []
                for row_index, row in admitted_rows:
                    batch_insert.append(
                        build_import_row(
                            row,
                            table_schema=ts,
                            table_ref=str(table_ref or ts.table_name),
                            row_index=row_index,
                            source_row_number=max(1, int(data_start_row or 1)) + row_index,
                        )
                    )
                    if len(batch_insert) >= batch_size:
                        await persist_import_rows(
                            batch_insert,
                            table_name=ts.table_name,
                            table_schema=ts,
                        )
                        batch_insert = []
                if batch_insert:
                    await persist_import_rows(
                        batch_insert,
                        table_name=ts.table_name,
                        table_schema=ts,
                    )
                if max_rows is None and not scan_only:
                    ts.row_count = row_count
            else:
                source_row_count = skip_remaining
                row_count = base_row_count
                for batch in connector.iter_all_rows(preview_ref, header_row=header_row, skiprows=skiprows, skip_columns=skip_cols):
                    if max_rows is not None and source_row_count >= max_rows:
                        break
                    normalized_batch = _remap_rows_to_schema_columns(_normalize_preview_rows(batch), columns)
                    skipped_in_batch = 0
                    if skip_remaining > 0:
                        skipped_in_batch = min(skip_remaining, len(normalized_batch))
                        normalized_batch = normalized_batch[skipped_in_batch:]
                        skip_remaining -= skipped_in_batch
                        source_row_count += skipped_in_batch
                    if max_rows is not None:
                        normalized_batch = normalized_batch[: max(0, max_rows - source_row_count)]
                    if not normalized_batch:
                        # 只有连接器真的产出空批才结束；因跳过断点偏移而变空的批继续读下一批。
                        if skipped_in_batch:
                            continue
                        break
                    admitted_rows = await accepted_source_rows(
                        table_name=ts.table_name,
                        rows=normalized_batch,
                        source_offset=source_row_count,
                    )
                    if resume_table:
                        await seed_resumed_identity_occurrences(
                            admitted_rows,
                            table_name=str(ts.table_name),
                            table_schema=ts,
                            table_ref=str(table_ref or ts.table_name),
                            data_start_row=int(data_start_row or 1),
                        )
                    observe_type_values([row for _, row in admitted_rows])
                    batch_insert: list[dict[str, Any]] = []
                    for row_index, row in admitted_rows:
                        batch_insert.append(
                            build_import_row(
                                row,
                                table_schema=ts,
                                table_ref=str(table_ref or ts.table_name),
                                row_index=row_index,
                                source_row_number=max(1, int(data_start_row or 1)) + row_index,
                            )
                        )
                    await persist_import_rows(
                        batch_insert,
                        table_name=ts.table_name,
                        table_schema=ts,
                    )
                    source_row_count += len(normalized_batch)
                    row_count += len(batch_insert)
                    if segmented and segment_uncommitted_rows >= segment_rows:
                        await commit_segment(
                            table_name=str(ts.table_name),
                            table_finished=False,
                            source_offset=source_row_count,
                            type_profiles=type_profiles,
                        )
                if max_rows is None and not scan_only:
                    ts.row_count = row_count
            if not scan_only and isinstance(columns, list) and type_profiles:
                ts.columns = [
                    apply_type_evidence_to_column(
                        column,
                        type_profiles[str(column.get("name"))],
                        physical_type=column.get("physical_type") or "",
                        source_kind=datasource_type,
                    )
                    if isinstance(column, dict) and str(column.get("name") or "") in type_profiles
                    else column
                    for column in columns
                ]
                # 导入收尾的**类型对齐**（2026-10-11 用户拍板）：列类型依据刚由画像定稿，
                # 立刻把引用这些列的**本体属性类型**对齐（此前只手工改列类型才级联 ⇒
                # 重识别后两边会永久错开，直到发布预检才炸）。只改类型 + 写审计，可回滚。
                try:
                    from services.type_contract_self_heal import (
                        align_mapped_attributes_with_columns,
                    )

                    await align_mapped_attributes_with_columns(
                        session,
                        datasource=datasource,
                        schema=ts,
                    )
                except Exception as exc:  # noqa: BLE001 —— 对齐失败不能影响导入本身
                    logger.warning(
                        "[TypeAdjudication] 数据源 %s 表 %s 导入收尾对齐失败：%s",
                        getattr(datasource, "id", ""),
                        getattr(ts, "table_name", ""),
                        exc,
                    )
                # 身份就绪（2026-10-11）：文件源没有主键会在发布/同步阶段以 `missing_identity_rule`
                # 硬阻断；这里按**全量唯一性**（行数据已全量落库）自动定稿主键候选，
                # 但**已被映射引用（已进入建模）的表只报警不自动改**（不要更改已发布身份）。
                try:
                    from services.source_identity_readiness import (
                        auto_confirm_identity_candidates,
                    )

                    await auto_confirm_identity_candidates(
                        session,
                        datasource=datasource,
                        schema=ts,
                    )
                except Exception as exc:  # noqa: BLE001 —— 身份裁决失败不能影响导入本身
                    logger.warning(
                        "[IdentityAdjudication] 数据源 %s 表 %s 身份定稿失败：%s",
                        getattr(datasource, "id", ""),
                        getattr(ts, "table_name", ""),
                        exc,
                    )
            if segmented:
                # 表边界是天然分段点：行数、列类型依据与断点同一事务提交。
                await commit_segment(
                    table_name=str(ts.table_name),
                    table_finished=True,
                    source_offset=0,
                    type_profiles=type_profiles,
                )
            logger.info(
                "[Activity] %s完成: %s → %s 行",
                "文件准入预检" if scan_only else "导入",
                ts.table_name,
                row_count,
            )
        except Exception as e:
            message = f"{ts.table_name}: {e}"
            import_errors.append(message)
            # `exc_info=True` 不能省：这个 except 把原始异常压成了 `表名: 文案`，
            # 真机 410 排查时日志里只剩 `dds_mkt_oper_record_info: expected <class 'float'>`，
            # **完全看不到抛点**（连接器单独读该表是正常的），只能再花一轮定位。
            logger.warning(
                f"[Activity] 导入数据失败 table={ts.table_name}: {e}",
                exc_info=True,
            )

    if import_errors:
        raise RuntimeError("文件数据行导入失败：" + "；".join(import_errors[:5]))

    if scan_only:
        return {
            "scanned_row_count": int(total_rows),
            "table_row_counts": dict(table_row_counts),
        }

    empty_result_explicitly_allowed = bool(declared_row_counts_before_import) and all(
        row_count is not None and int(row_count or 0) == 0
        for row_count in declared_row_counts_before_import
    )
    if (
        max_rows is None
        and table_schemas
        and total_rows == 0
        and not empty_result_explicitly_allowed
    ):
        if revision is not None:
            revision.status = "failed"
        raise RuntimeError("文件数据行导入结果为空：表结构已识别，但没有任何业务行写入 datasource_rows")

    if revision is not None and total_rows == 0:
        # A bounded/empty probe is not a publishable source revision.  Remove
        # the pending marker when the adapter supports transactional delete;
        # the outer transaction will still roll back on the strict full-file
        # path above.
        delete_entity = getattr(session, "delete", None)
        if callable(delete_entity):
            delete_result = delete_entity(revision)
            if inspect.isawaitable(delete_result):
                await delete_result

    if total_rows:
        if segmented:
            # 分段模式：行已分段提交；这里回读 pending 修订并做最终收尾
            # （指纹链、变更批次、断点清理），最后单独提交。
            if revision is None and revision_id is not None:
                revision = await session.get(SourceDataRevision, revision_id)
            content_fingerprint = str((checkpoint or {}).get("fingerprint_chain") or "")
            final_table_row_counts = {
                str(name): int(count or 0)
                for name, count in (
                    (checkpoint or {}).get("table_row_counts") or {}
                ).items()
            }
            if final_table_row_counts:
                table_row_counts = final_table_row_counts
        else:
            await session.flush()
            content_fingerprint = fingerprint_hasher.hexdigest()
        if revision is not None:
            revision.content_fingerprint = content_fingerprint
            revision.row_count = int(total_rows)
            revision.status = "accepted"
            revision.schema_snapshot_id = schema_snapshot_id
            await session.flush()
            raw_revision_id = getattr(revision, "id", None)
            revision_id = int(raw_revision_id) if isinstance(raw_revision_id, int) else revision_id
            if datasource is not None and revision_id is not None:
                datasource.current_data_revision_id = revision_id
            # 首次导入（无旧基线 parent_revision_id）是建立初始数据基线，不产生数据变更批次；
            # 只有重新导入/重新解析对账（存在既有数据修订）才生成待确认的变更批次。
            if parent_revision_id:
                batch_id = f"import:{uuid4().hex}"
                import_summary = {
                    "insert": int(total_rows),
                    "update": 0,
                    "delete": 0,
                    "row_count": int(total_rows),
                    "table_count": len(table_row_counts),
                    "table_row_counts": dict(table_row_counts),
                    "content_fingerprint": content_fingerprint,
                    "completeness": "complete",
                    "schema_snapshot_id": schema_snapshot_id,
                }
                batch = SourceDataChangeBatch(
                    batch_id=batch_id,
                    project_id=int(project_id),
                    datasource_id=int(datasource_id),
                    revision_before_id=parent_revision_id,
                    revision_after_id=revision_id,
                    idempotency_key=(
                        f"file_import:{int(datasource_id)}:{revision_id or uuid4().hex}"
                    ),
                    origin="file_import",
                    summary=import_summary,
                    impact_payload=summarize_data_batch_impact(import_summary),
                    approval_status="pending",
                    approval_payload={},
                    status="committed",
                    rollback_payload={
                        "strategy": "replace_file_rows",
                        "revision_before_id": parent_revision_id,
                        "revision_after_id": revision_id,
                    },
                )
                add_entity(batch)
                await session.flush()
        if segmented and checkpoint is not None:
            # 收尾提交：修订 accepted、变更批次与断点清理同一事务落盘。
            # 此后 segmented_import 只保留只读的完成摘要，续导入口不会再命中。
            processing_final = dict(
                (getattr(datasource, "config", None) or {}).get("excel_processing") or {}
            )
            processing_final["segmented_import"] = {
                "status": "completed",
                "version": checkpoint.get("version"),
                "committed_rows": int(checkpoint.get("committed_rows") or 0),
                "tables_done": list(checkpoint.get("tables_done") or []),
                "fingerprint_chain": content_fingerprint,
            }
            datasource.config = {
                **dict(getattr(datasource, "config", None) or {}),
                "excel_processing": processing_final,
            }
            await session.commit()
            refresh = getattr(session, "refresh", None)
            if callable(refresh):
                await refresh(datasource)
        # 导入完成后立即刷新 keyset 查询依赖的列统计：autovacuum 的
        # analyze 阈值是增量触发，大批量导入后立即发起数据同步时可能
        # 仍使用陈旧统计，导致视图查询选错计划（全表扫描+排序）。
        # 只分析同步查询真正用到的列，避免整表 ANALYZE 的开销；
        # 失败不回滚导入，由 autovacuum 兜底。
        if total_rows and total_rows >= _POST_IMPORT_ANALYZE_MIN_ROWS:
            try:
                analyze_result = session.execute(
                    text(
                        "ANALYZE public.datasource_rows "
                        "(datasource_id, table_name, row_index, row_key, row_state, data_revision_id)"
                    )
                )
                if inspect.isawaitable(analyze_result):
                    await analyze_result
            except Exception:
                logger.warning(
                    "[Activity] 导入后统计信息刷新失败，等待 autovacuum 兜底",
                    exc_info=True,
                )
        logger.info(
            "[Activity] 全量数据导入完成: %s 行, %s 张表, revision=%s",
            total_rows,
            len(table_schemas),
            revision_id,
        )
