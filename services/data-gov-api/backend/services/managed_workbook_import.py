"""把「模板格式的工作簿」写进托管数据源（文件型或 staging）。

2026-09-21 新增（用户要求 A）：`import_normalized_workbook` 指定已有 `datasource_id` 时，
显式 append/replace 对文件型与 staging 目标均按表写入，不替换原文件绑定。
未声明写入模式的文件重新接入仍走模板流水线。本模块按声明写「表结构 + 全量行」——
- 缺失的表自动建（列名/中文名/类型来自工作簿前三行）；
- 已存在的表按列名对齐（缺的列补上，已有的列不动，多余的行数据保留）；
- `mode=replace` 先清空该表已落库的活动行再写（整表替换）；`mode=append` 追加，
  并按「表名 + 行内容哈希」跳过重复行，不会静默堆积。

行键与托管数据服务同一口径：有主键按主键，无主键按内容哈希（确定性，可重复导入）。
本模块只做确定性写入，不调用模型、不改本体、不改字段映射。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, DatasourceRow, TableSchema
from services.file_table_curation import (
    _normalize_column_type,
    add_file_table_column,
    find_file_table_schema,
)
from services.managed_file_data_service import build_row_key, canonical_row_hash
from services.structure_normalization import (
    ONTOLOGY_BINDING_SHEET_NAME,
    PRESERVED_SHEET_PREFIX,
    RELATIONSHIP_SHEET_NAME,
    ROW_EVIDENCE_SHEET_NAME,
    TEMPLATE_LAYOUT_DECLARATION,
)

logger = logging.getLogger(__name__)

# 单次导入的护栏：避免把异常大文件灌进托管表。
MAX_IMPORT_ROWS = 200000

#: 模板类型行里允许出现的治理类型词（用于"整行像类型行"的确定性识别）
_GOVERNANCE_TYPE_TOKENS = frozenset({
    "int", "bigint", "integer", "double", "decimal", "numeric", "float", "real",
    "varchar", "char", "text", "string", "nvarchar",
    "date", "datetime", "timestamp", "time", "boolean", "bool",
})
CHUNK_SIZE = 1000


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _read_csv_rows(file_path: str | Path) -> list[list[Any]]:
    """读 CSV/TSV（含 BOM、引号、空行），返回与 Excel 同形状的行列表。"""

    import csv

    from services.text_encoding import detect_text_encoding

    suffix = Path(str(file_path)).suffix.lower()
    delimiter = "\t" if suffix in {".tsv", ".tab"} else ","
    rows: list[list[Any]] = []
    # 编码按内容探测（GBK/GB18030 现场文件很常见），不要一律 utf-8 硬读
    with open(
        file_path, "r", encoding=detect_text_encoding(file_path), newline=""
    ) as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        for row in reader:
            rows.append(list(row))
    return rows


def read_template_workbook_tables(
    file_path: str | Path,
    *,
    declaration: Mapping[str, Any] | None = None,
    table_name: str | None = None,
) -> list[Dict[str, Any]]:
    """按模板声明把工作簿读成 [{table_name, columns, rows}]（跳过说明类 Sheet 与关系 Sheet）。

    支持 `.xlsx` / `.xls`（每个数据 Sheet = 一张表）与 `.csv` / `.tsv`（**一个文件 = 一张表**，
    表名取文件名，可用 `table_name` 覆盖）。CSV 沿用同一套表头约定：第 1 行字段名、
    第 2 行中文名、第 3 行类型、第 4 行起数据——脚本产物（真机上就是 CSV）可以直接导入，
    不需要先转成 Excel。
    """

    suffix = Path(str(file_path)).suffix.lower()
    layout = dict(TEMPLATE_LAYOUT_DECLARATION)
    if isinstance(declaration, Mapping) and declaration:
        declared_keys = {
            key
            for key in ("header_row", "display_row", "type_row", "data_start_row")
            if key in declaration
        }
        if declared_keys:
            # 调用方给了布局声明：**只认声明里出现的键**。没出现的可选用途行（中文名行/类型行）
            # 一律当"未声明"，交给 `_looks_like_type_row` 做确定性识别兜底，
            # **不要**套用模板默认值 3。
            # 踩坑（2026-10-15 真机验证者实测）：声明里省略 `type_row` 键时，原来的合并逻辑把默认 3 填进去，
            # 于是 `if not type_row` 不成立 → 兜底根本不执行 → 第 2 行中文名被当成类型行，
            # 声明为 `decimal` 的金额列落成 `string`（三组对照：键缺失 {false,3} / 显式 null {true,2} / 显式声明 2 {false,2}）。
            for optional_key in ("display_row", "type_row"):
                layout[optional_key] = None
        for key in ("header_row", "display_row", "type_row", "data_start_row"):
            if key not in declaration:
                continue
            value = declaration.get(key)
            if value is None:
                layout[key] = None
                continue
            if value not in (None, ""):
                try:
                    layout[key] = int(value)
                except (TypeError, ValueError):
                    continue
    header_row = max(1, int(layout["header_row"]))
    data_start_row = max(header_row + 1, int(layout["data_start_row"]))
    display_row = layout.get("display_row")
    type_row = layout.get("type_row")

    if suffix in {".csv", ".tsv", ".tab"}:
        raw_rows = _read_csv_rows(file_path)
        single = _table_from_rows(
            table_name=str(table_name or Path(str(file_path)).stem).strip(),
            rows=raw_rows,
            header_row=header_row,
            display_row=int(display_row) if display_row else None,
            type_row=int(type_row) if type_row else None,
            data_start_row=data_start_row,
        )
        return [single] if single else []

    if suffix == ".xls":
        # Legacy binary Excel cannot go through openpyxl; share the pandas+xlrd path with file ingestion and template layout
        # and read each sheet into the same row matrix as xlsx before applying the same layout/header logic.
        try:
            import pandas as pd
        except Exception as exc:  # pragma: no cover - dependency is available in runtime
            raise ValueError("缺少 pandas/xlrd，无法读取旧版 Excel 文件") from exc
        excel_file = pd.ExcelFile(str(file_path))
        try:
            sheets: list[tuple[str, list[list[Any]]]] = []
            for sheet_name in excel_file.sheet_names:
                frame = pd.read_excel(str(file_path), sheet_name=sheet_name, header=None)
                rows = [
                    [
                        _json_safe_cell(None if value is None or pd.isna(value) else value)
                        for value in row
                    ]
                    for row in frame.values.tolist()
                ]
                sheets.append((str(sheet_name), rows))
        finally:
            close = getattr(excel_file, "close", None)
            if callable(close):
                close()
        directory_names = _directory_names_from_sheet_rows(sheets)
        tables: list[Dict[str, Any]] = []
        for sheet_name, rows in sheets:
            sheet_name = str(sheet_name or "").strip()
            if not sheet_name or sheet_name in {
                RELATIONSHIP_SHEET_NAME,
                ROW_EVIDENCE_SHEET_NAME,
                ONTOLOGY_BINDING_SHEET_NAME,
            }:
                continue
            if sheet_name.startswith(PRESERVED_SHEET_PREFIX):
                continue
            if _is_document_like_sheet(sheet_name, rows):
                continue
            table = _table_from_rows(
                table_name=sheet_name,
                rows=rows,
                header_row=header_row,
                display_row=int(display_row) if display_row else None,
                type_row=int(type_row) if type_row else None,
                data_start_row=data_start_row,
                source_file_path=file_path,
            )
            if table:
                directory_name = directory_names.get(sheet_name.casefold())
                if directory_name:
                    table["table_comment"] = directory_name
                tables.append(table)
        return tables

    from openpyxl import load_workbook

    tables: list[Dict[str, Any]] = []
    workbook = load_workbook(filename=str(file_path), read_only=True, data_only=True)
    try:
        directory_names = _read_workbook_directory_names(workbook)
        for sheet in workbook.worksheets:
            sheet_name = str(sheet.title or "").strip()
            if not sheet_name or sheet_name in {
                RELATIONSHIP_SHEET_NAME,
                ROW_EVIDENCE_SHEET_NAME,
                ONTOLOGY_BINDING_SHEET_NAME,
            }:
                continue
            if sheet_name.startswith(PRESERVED_SHEET_PREFIX):
                continue
            rows: list[list[Any]] = []
            for row in sheet.iter_rows(values_only=True):
                rows.append([_json_safe_cell(cell) for cell in row])
            # 说明/报告类 Sheet **不建表**：必须与模板校验（`_document_sheet_reason`）同一口径。
            # 2026-10-15 真机：`数据质量检查`/`README`/`字段口径` 这类 Sheet 原先会被建表，
            # 于是"重导修复"反而多出 2 张表、多算若干行（19→21 表 / 3327→3354 行）。
            if _is_document_like_sheet(sheet_name, rows):
                continue
            table = _table_from_rows(
                table_name=sheet_name,
                rows=rows,
                header_row=header_row,
                display_row=int(display_row) if display_row else None,
                type_row=int(type_row) if type_row else None,
                data_start_row=data_start_row,
                source_file_path=file_path,
            )
            if table:
                # 归一化工作簿的 `_目录` Sheet 记录了「技术 Sheet 名 → 中文业务名」。
                # 这里把它落到表注释，避免 AI 生成的数据源在 UI/建模证据里只有英文表名。
                directory_name = directory_names.get(sheet_name.casefold())
                if directory_name:
                    table["table_comment"] = directory_name
                tables.append(table)
    finally:
        try:
            workbook.close()
        except Exception:  # pragma: no cover - 关闭失败不影响结果
            pass
    return tables


def _json_safe_cell(value: Any) -> Any:
    """把单元格值转成**可 JSON 序列化**的形态（xlsx 的日期/时间/Decima/字节等）。

    2026-10-15 真机 ds 33：存储的 xlsx 里有 `datetime` 单元格，托管导入原样写进
    `datasource_rows.row_data`（JSON 列）→ `TypeError: Object of type datetime is not JSON serializable`，
    **整次重导直接失败**（33/41/61/81 这类真实业务台账都有日期列）。
    另一条导入路径（`data_access_schema_refresh`）一直用 `json.dumps(..., default=str)`，
    所以这个坑只在托管路径出现。
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


def _is_document_like_sheet(sheet_name: str, rows: Sequence[Sequence[Any]]) -> bool:
    """说明/报告类 Sheet 判定（复用模板校验的同一口径）。

    2026-10-15 真机：`数据质量检查`/`README`/`字段口径` 这类 Sheet 在托管导入里会被**建表**，
    于是"重导修复"反而多出 2 张表、多算若干行（19→21 表 / 3327→3354 行），
    与模板校验（`services.template_excel._document_sheet_reason` 会跳过它们）口径不一致。
    """
    try:
        from services.template_excel import _document_sheet_reason

        preview = [list(row) for row in list(rows)[:5]]
        return bool(_document_sheet_reason({"sheet_name": sheet_name, "preview_rows": preview}))
    except Exception:  # pragma: no cover - 判定失败时不拦业务表
        return False


def _directory_names_from_sheet_rows(
    sheets: Sequence[tuple[str, Sequence[Sequence[Any]]]],
) -> dict[str, str]:
    """从已读出的 Sheet 行矩阵解析「技术 Sheet 名 → 中文业务名」目录。"""
    result: dict[str, str] = {}
    for _sheet_name, raw_rows in sheets:
        rows = [
            [_cell_text(cell) for cell in row]
            for row in list(raw_rows)[:30]
        ]
        header_index = None
        sheet_col = name_col = None
        for index, row in enumerate(rows):
            row_sheet_col = row_name_col = None
            for col, value in enumerate(row):
                normalized = str(value or "").strip().casefold()
                if normalized in {"维度sheet", "sheet", "sheetname", "sheet_name", "技术sheet"}:
                    row_sheet_col = col
                elif normalized in {"中文名", "中文名称", "业务名", "业务名称", "display_name"}:
                    row_name_col = col
            if row_sheet_col is not None and row_name_col is not None:
                header_index = index
                sheet_col = row_sheet_col
                name_col = row_name_col
                break
        if header_index is None:
            continue
        for row in rows[header_index + 1 :]:
            if sheet_col >= len(row) or name_col >= len(row):
                continue
            technical = str(row[sheet_col] or "").strip()
            display = str(row[name_col] or "").strip()
            if technical and display and display.casefold() != technical.casefold():
                result[technical.casefold()] = display
        if result:
            break
    return result


def _read_workbook_directory_names(workbook: Any) -> dict[str, str]:
    """读取归一化工作簿的目录 Sheet：技术 Sheet 名 → 中文业务名。

    AI 生成的 `.ingest.xlsx` 通常带 `_目录`：
    `维度Sheet | 中文名 | 字段数 | 行数 | 所属层`。平台导入时如果只读数据 Sheet，
    表的 `table_comment` 会默认成英文 sheet 名，UI 和建模证据里就看不到中文业务名。
    """

    result: dict[str, str] = {}
    for sheet in getattr(workbook, "worksheets", []) or []:
        try:
            rows = [
                [_cell_text(cell) for cell in row]
                for row in sheet.iter_rows(min_row=1, max_row=30, values_only=True)
            ]
        except Exception:
            continue
        header_index = None
        sheet_col = name_col = None
        for index, row in enumerate(rows):
            row_sheet_col = row_name_col = None
            for col, value in enumerate(row):
                normalized = str(value or "").strip().casefold()
                if normalized in {"维度sheet", "sheet", "sheetname", "sheet_name", "技术sheet"}:
                    row_sheet_col = col
                elif normalized in {"中文名", "中文名称", "业务名", "业务名称", "display_name"}:
                    row_name_col = col
            if row_sheet_col is not None and row_name_col is not None:
                header_index = index
                sheet_col = row_sheet_col
                name_col = row_name_col
                break
        if header_index is None:
            continue
        for row in rows[header_index + 1 :]:
            if sheet_col >= len(row) or name_col >= len(row):
                continue
            technical = str(row[sheet_col] or "").strip()
            display = str(row[name_col] or "").strip()
            if technical and display and display.casefold() != technical.casefold():
                result[technical.casefold()] = display
        if result:
            break
    return result


def _looks_like_type_row(cells: Sequence[Any]) -> bool:
    """整行是否"像模板的类型行"（2026-10-15 真机：模板写了类型行但没声明 `type_row`）。

    真机场景：AI 造数的模板把类型放第 2 行、中文名放第 3 行，`template_layout` 里没给
    `type_row` → 平台读不到声明，只能按值域推断，把声明为 `decimal` 的金额列落成 `int`。
    这里做**确定性识别**（只在非空单元格 ≥80% 都是已知治理类型时才认），不猜业务语义。
    """
    values = [_cell_text(cell).strip().lower() for cell in cells]
    non_empty = [value for value in values if value]
    if not non_empty:
        return False
    matched = 0
    for value in non_empty:
        if value in _GOVERNANCE_TYPE_TOKENS or value.startswith(
            ("varchar(", "decimal(", "numeric(", "char(", "nvarchar(")
        ):
            matched += 1
    return matched >= max(1, int(len(non_empty) * 0.8))


def _contains_cjk(value: Any) -> bool:
    """值里是否含中文（判断"中文名行"用）。"""

    return any("\u4e00" <= ch <= "\u9fff" for ch in str(value or ""))


def _is_technical_name_like(value: str) -> bool:
    """是否像英文技术名：只含 ASCII 字母/数字/下划线/点/空格/连字符。"""

    text = str(value or "").strip()
    if not text:
        return True
    return all(ch.isascii() and (ch.isalnum() or ch in "_ .-") for ch in text)


def _table_from_rows(
    *,
    table_name: str,
    rows: Sequence[Sequence[Any]],
    header_row: int,
    display_row: int | None,
    type_row: int | None,
    data_start_row: int,
    source_file_path: str | Path | None = None,
) -> Dict[str, Any] | None:
    """把「表头三行 + 数据行」的行列表转成 {table_name, columns, rows}；没表头返回 None。"""

    if len(rows) < data_start_row:
        return None
    # 声明里没给类型行时，在表头行与数据区之间找一行"整行都像治理类型"的当类型行
    type_row_detected = False
    if not type_row:
        for candidate in range(1, max(1, int(data_start_row))):
            if candidate == int(header_row):
                continue
            if candidate <= len(rows) and _looks_like_type_row(rows[candidate - 1]):
                type_row = candidate
                type_row_detected = True
                break
    header_cells = rows[header_row - 1] if len(rows) >= header_row else []
    display_cells = rows[display_row - 1] if display_row and len(rows) >= display_row else []
    type_cells = rows[type_row - 1] if type_row and len(rows) >= type_row else []
    columns: list[Dict[str, Any]] = []
    column_indices: list[int] = []
    for index, raw_name in enumerate(header_cells):
        name = _cell_text(raw_name)
        if not name:
            continue
        display = _cell_text(display_cells[index]) if index < len(display_cells) else ""
        raw_type = _cell_text(type_cells[index]) if index < len(type_cells) else ""
        try:
            data_type = _normalize_column_type(raw_type) if raw_type else "string"
        except ValueError:
            data_type = "string"
        column: Dict[str, Any] = {
            "name": name,
            "type": data_type,
            "data_type": data_type,
            "nullable": True,
        }
        if display:
            column["display_name"] = display
        if source_file_path is not None:
            from services.file_source_contract import build_excel_source_ref
            column["source_ref"] = {
                **build_excel_source_ref(
                    sheet_name=table_name, header_row=header_row, data_start_row=data_start_row,
                    column_index=index + 1, original_name=raw_name,
                    physical_column_count=len(header_cells),
                ),
                "file_path": str(source_file_path),
            }
        columns.append(column)
        column_indices.append(index)
    if not columns:
        return None
    # ── 中文名/英文名行写反的防线（2026-11-01）──────────────────────────
    # 平台口径：header_row=英文字段名、display_row=中文业务名、type_row=类型。
    # 历史 TOOL.md 示例把 display_row 写成第 2 行、type_row 第 3 行（与实现相反），
    # AI 照文档传反时：类型行被当"中文名"写进 display_name、中文名被当类型解析失败
    # 退化成 string，而健康检查只判"有没有中文名"→ 静默通过。
    # 这里只拦**高度可疑的写反**：header 行是中文、且 display 行全是英文技术名。
    if display_row:
        header_texts = [_cell_text(cell) for cell in header_cells]
        display_texts = [_cell_text(cell) for cell in display_cells]
        header_has_cjk = any(_contains_cjk(value) for value in header_texts)
        display_has_cjk = any(_contains_cjk(value) for value in display_texts)
        display_technical = bool(display_texts) and all(
            (not value) or _is_technical_name_like(value) for value in display_texts
        )
        if header_has_cjk and not display_has_cjk and display_technical:
            raise ValueError(
                f"表 {table_name} 的表头结构与文件内容像是**写反了**："
                f"header_row={header_row} 行是中文（如 {header_texts[0]!r}），"
                f"display_row={display_row} 行反而是英文技术名（如 {display_texts[0]!r}）。"
                "平台口径是 header_row=英文字段名行、display_row=中文业务名行；"
                "请把两行号对调后重试（否则中文名不会写入、类型也会解析错）。"
            )
    names = [column["name"] for column in columns]
    if len(set(names)) != len(names):
        raise ValueError(f"表 {table_name} 包含重复字段名")
    table_rows: list[Dict[str, Any]] = []
    for raw in rows[data_start_row - 1 :]:
        values = {
            name: raw[index] if index < len(raw) else None
            for name, index in zip(names, column_indices)
        }
        if all(_cell_text(value) == "" for value in values.values()):
            continue
        table_rows.append(values)
    return {
        "table_name": table_name,
        "columns": columns,
        "rows": table_rows,
        # 类型行是"自动认出来"的（声明里没给 type_row）→ 让调用方/报告能如实说明
        "type_row_detected": type_row_detected,
        "effective_type_row": int(type_row) if type_row else None,
    }


async def _clear_table_rows(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    schema: TableSchema,
) -> list[DatasourceRow]:
    """软删该表的活动行，返回本次换版需要登记修订的行。"""

    rows = (
        await db.execute(
            select(DatasourceRow).where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == str(table_name),
                DatasourceRow.row_state != "deleted",
            )
        )
    ).scalars().all()
    from app.time_utils import utc_now

    now = utc_now()
    for row in rows:
        row.row_state = "deleted"
        row.deleted_at = now
        row.row_version = int(row.row_version or 1) + 1
    await db.flush()
    schema.row_count = 0
    await db.flush()
    return list(rows)


async def import_template_workbook_into_managed_source(
    db: AsyncSession,
    *,
    project_id: int,
    datasource: DataSource,
    file_path: str | Path,
    declaration: Mapping[str, Any] | None = None,
    mode: str = "append",
    table_name: str | None = None,
    user_id: int | None = None,
    expected_data_revision: int | None = None,
    idempotency_key: str | None = None,
) -> Dict[str, Any]:
    """按工作簿声明把结构与行写进托管数据源；返回确定性摘要。"""

    normalized_mode = str(mode or "append").strip().lower()
    if normalized_mode not in {"append", "replace"}:
        raise ValueError("mode 只能是 append（追加）或 replace（先清空该表再写入）")

    from services.source_change_lock import acquire_source_change_lock
    from services.file_import_admission import file_import_formal_data_block_reason

    if int(datasource.project_id) != int(project_id):
        raise ValueError("数据源不属于当前项目")
    await acquire_source_change_lock(db, int(datasource.id))
    await db.refresh(datasource)
    from app.models import AuditLog
    from services.datasource_catalog import _content_sha256

    request_digest = None
    if idempotency_key is not None:
        if not 1 <= len(idempotency_key.strip()) <= 128:
            raise ValueError('幂等键必须为 1 至 128 个字符')
        key_hash = canonical_row_hash({'user': user_id, 'key': idempotency_key.strip()})
        request_digest = canonical_row_hash({
            'content': _content_sha256(Path(file_path)), 'mode': normalized_mode,
            'table': table_name, 'layout': declaration, 'expected_revision': expected_data_revision,
        })
        prior = await db.scalar(select(AuditLog).where(
            AuditLog.action == 'managed_data.workbook_import', AuditLog.resource_type == 'datasource',
            AuditLog.resource_id == int(datasource.id), AuditLog.new_value['idempotency_key_hash'].as_string() == key_hash,
        ).order_by(AuditLog.id.desc()).limit(1))
        if prior is not None:
            if prior.new_value.get('request_digest') != request_digest:
                raise ValueError('幂等键已用于不同的工作簿导入请求')
            return {**prior.new_value['summary'], 'replayed': True}
    if expected_data_revision is not None and expected_data_revision != int(datasource.current_data_revision_id or 0):
        raise ValueError('来源修订已变化，请重新预览导入范围后提交')
    # 显式重导（含"修复历史少行源"）必须先**作废上一轮的导入决策与处理态**，与
    # `structure_normalization.import_normalized_workbook` 同口径（那边一直在锁内先调它）。
    # 否则上一轮留下的 `row_import_interrupted` 会让 `reconcile_persisted_file_row_state`
    # 判 `recovery_blocked=True`，于是本函数收尾那段"重写 `file_import_report` + 刷新
    # `excel_processing`/准入计数"整块被跳过 —— 真机实测（ds 442）：300 行确实写进去了，
    # 但报告仍是 NULL、stage 仍停在中断态，**陈旧状态把自愈入口自己锁住**。
    from services.file_import_admission_service import FileImportAdmissionService

    await FileImportAdmissionService(db).prepare_reimport(datasource)
    block_reason = file_import_formal_data_block_reason(datasource.config)
    if block_reason:
        raise ValueError(block_reason)

    if Path(file_path).suffix.lower() not in {".csv", ".tsv", ".tab"}:
        from services.template_excel import validate_template_format
        validation = validate_template_format(str(file_path), header_layout=declaration)
        if not validation.get("valid"):
            raise ValueError("模板格式校验未通过：" + str(validation.get("errors") or validation.get("issues") or "无有效数据表"))
    tables = read_template_workbook_tables(
        file_path, declaration=declaration, table_name=table_name
    )
    if not tables:
        raise ValueError("工作簿里没有可导入的数据 Sheet（说明类 Sheet 与 _relationships 不建表）")

    total_rows = sum(len(table["rows"]) for table in tables)
    if total_rows > MAX_IMPORT_ROWS:
        raise ValueError(f"单次导入最多 {MAX_IMPORT_ROWS} 行，当前 {total_rows} 行；请拆分工作簿")

    from services.ontology_modeling_scope import OntologyModelingScopeService
    scope_service = OntologyModelingScopeService(db)
    await scope_service.get_state(project_id, for_update=True)
    previous_scope = await scope_service.resolve_project(project_id)

    datasource_id = int(datasource.id)
    summary: Dict[str, Any] = {
        "target_kind": "managed_source",
        "datasource_id": datasource_id,
        "datasource_type": str(datasource.type or ""),
        "mode": normalized_mode,
        "tables_created": 0,
        "tables_updated": 0,
        "columns_added": 0,
        "rows_cleared": 0,
        "rows_written": 0,
        "rows_skipped_duplicate": 0,
        "tables": [],
    }
    written_rows: list[DatasourceRow] = []
    new_profile_tables: list[str] = []
    invalidated_profile_tables: list[str] = []

    for table in tables:
        table_name = table["table_name"]
        columns: Sequence[Dict[str, Any]] = table["columns"]
        rows: list[Dict[str, Any]] = table["rows"]
        schema = await find_file_table_schema(db, datasource=datasource, table_name=table_name)
        if schema is None:
            schema = TableSchema(
                data_source_id=datasource_id,
                table_name=table_name,
                table_ref=table_name,
                table_comment=str(table.get("table_comment") or table_name),
                columns=[dict(column) for column in columns],
                primary_key=[],
                row_count=0,
            )
            db.add(schema)
            await db.flush()
            summary["tables_created"] += 1
            new_profile_tables.append(table_name)
        else:
            directory_comment = str(table.get("table_comment") or "").strip()
            if directory_comment and str(schema.table_comment or "").strip() in {
                "",
                table_name,
            }:
                schema.table_comment = directory_comment
            existing = {
                str(column.get("name") or column.get("field_name") or "").strip().casefold()
                for column in (schema.columns or [])
                if isinstance(column, dict)
            }
            for column in columns:
                if column["name"].strip().casefold() in existing:
                    continue
                await add_file_table_column(
                    db,
                    datasource=datasource,
                    schema=schema,
                    column_name=column["name"],
                    data_type=column.get("type") or "string",
                    display_name=column.get("display_name"),
                    nullable=True,
                )
                if column.get("source_ref"):
                    schema.columns = [
                        {**current, "source_ref": column["source_ref"]}
                        if current.get("name") == column["name"] else current
                        for current in schema.columns or []
                    ]
                summary["columns_added"] += 1
            summary["tables_updated"] += 1

        # ⚠️ 清行/写行/去重必须用**已持久化的表身份**（`schema.table_name`），不能用工作簿里的 Sheet 名。
        # `find_file_table_schema` 会按 `columns[].source_ref.sheet_name` 命中外表——真机 ds 485
        # （2026-10-15）：Sheet 名是「主动线索」、持久化名是 `table_307fd9b5`，于是
        # `_clear_table_rows("主动线索")` 清了 **0** 行、新 323 行写到第二个 `table_name` 下，
        # live 从 322 变 **645**，收尾 `reconcile` 判不完整 ⇒ report/处理态都没回写、health 变 unknown。
        persisted_table_name = str(getattr(schema, "table_name", "") or table_name)
        if persisted_table_name != table_name:
            summary.setdefault("table_name_remapped", []).append(
                {"sheet_name": table_name, "table_name": persisted_table_name}
            )
        table_name = persisted_table_name

        # 2026-10-15（真机数据源 476）：按表托管写入原先只重建类型依据、**没有身份定稿**，于是
        # CSV/AI 造数导入的表 `primary_key=[]`（AI 自己都点破"item_code 未被确认为业务主键"）。
        # 定稿必须放在**写完行之后**：唯一性只有全量行才算得出来（写行前扫不到候选）。
        # 因此去重不能依赖行键口径（定稿会把它从"内容哈希"换成"主键哈希"）——见下面的
        # `existing_hashes`：**按行内容哈希去重**，与身份是否已定稿无关。

        cleared = 0
        if normalized_mode == "replace":
            removed_rows = await _clear_table_rows(
                db, datasource_id=datasource_id, table_name=table_name, schema=schema
            )
            written_rows.extend(removed_rows)
            cleared = len(removed_rows)
            summary["rows_cleared"] += cleared

        key_fields = [str(field) for field in (schema.primary_key or []) if str(field).strip()]
        active_rows = (
            await db.execute(
                select(DatasourceRow.row_key, DatasourceRow.row_hash).where(
                    DatasourceRow.datasource_id == datasource_id,
                    DatasourceRow.table_name == table_name,
                    DatasourceRow.row_state != "deleted",
                )
            )
        ).all()
        existing_keys = {str(key) for key, _hash in active_rows if key}
        # 按**行内容哈希**去重：身份定稿会改行键口径（内容哈希 → 主键哈希），只比行键的话，
        # 同一份文件在"定稿前导一次、定稿后再导一次"会被判成新行而重复堆积。
        existing_hashes = {str(value) for _key, value in active_rows if value}
        maximum_index = await db.scalar(
            select(func.coalesce(func.max(DatasourceRow.row_index), -1)).where(
                DatasourceRow.datasource_id == datasource_id,
                DatasourceRow.table_name == table_name,
            )
        )
        next_index = int(maximum_index if maximum_index is not None else -1) + 1
        written = 0
        skipped = 0
        seen: set[str] = set()
        for values in rows:
            if key_fields and all(values.get(field) not in (None, "") for field in key_fields):
                row_key = build_row_key(values, key_fields=key_fields)
            else:
                row_key = build_row_key(
                    values,
                    source_row_ref={"physical_key": f"{table_name}:{canonical_row_hash(values)}"},
                )
            content_hash = canonical_row_hash(values)
            if (
                row_key in existing_keys
                or row_key in seen
                or content_hash in existing_hashes
            ):
                skipped += 1
                continue
            seen.add(row_key)
            existing_hashes.add(content_hash)
            imported_row = DatasourceRow(
                datasource_id=datasource_id,
                table_name=table_name,
                row_key=row_key,
                row_index=next_index,
                row_data=values,
                row_hash=content_hash,
                row_version=1,
                row_state="active",
                source_row_ref={"workbook_import": str(Path(str(file_path)).name)},
            )
            db.add(imported_row)
            written_rows.append(imported_row)
            written += 1
            next_index += 1
            if written % CHUNK_SIZE == 0:
                await db.flush()
        await db.flush()
        active_count = int(
            await db.scalar(
                select(func.count(DatasourceRow.id)).where(
                    DatasourceRow.datasource_id == datasource_id,
                    DatasourceRow.table_name == table_name,
                    DatasourceRow.row_state != "deleted",
                )
            )
            or 0
        )
        schema.row_count = active_count
        await db.flush()
        # 身份定稿（2026-10-15，真机数据源 476）：行已全量落库，此时才能按"全量唯一性"定稿主键；
        # 与物化收尾同口径（已进入建模的表只报警不自动改）。行去重已改为按内容哈希，不受影响。
        try:
            from services.source_identity_readiness import (
                auto_confirm_identity_candidates,
                build_identity_readiness,
            )

            readiness = await build_identity_readiness(
                db,
                project_id=int(project_id),
                datasource_id=datasource_id,
                scan=True,
            )
            await auto_confirm_identity_candidates(
                db,
                datasource=datasource,
                schema=schema,
                readiness=readiness,
            )
        except Exception:  # noqa: BLE001 —— 身份定稿失败不影响导入结果
            logger.warning(
                "[IdentityAdjudication] 托管写入身份定稿失败 table=%s",
                table_name,
                exc_info=True,
            )
        if table_name not in new_profile_tables and (written or cleared):
            invalidated_profile_tables.append(schema.table_name)
        summary["rows_written"] += written
        summary["rows_skipped_duplicate"] += skipped
        summary["tables"].append({
            "table_name": table_name,
            "rows_in_workbook": len(rows),
            "rows_written": written,
            "rows_skipped_duplicate": skipped,
            "rows_cleared": cleared,
            "active_row_count": active_count,
            "column_count": len(schema.columns or []),
            # 类型行是自动认出来的（声明里没给 type_row）→ 如实告知，别让用户以为"没声明就按值域推断"
            "type_row_detected": bool(table.get("type_row_detected")),
            "effective_type_row": table.get("effective_type_row"),
        })
        logger.info(
            "workbook imported into managed source datasource=%s table=%s mode=%s written=%s skipped=%s cleared=%s",
            datasource_id,
            table_name,
            normalized_mode,
            written,
            skipped,
            cleared,
        )
    # 新表保留原有的初次类型确认；现有表只标记值域画像失效，不重定列类型。
    from services.file_table_curation import rebuild_local_structured_type_evidence
    from services.source_type_profile_refresh import invalidate_local_source_type_profiles
    if new_profile_tables:
        await rebuild_local_structured_type_evidence(db, datasource_id=datasource_id, table_names=new_profile_tables)
    await invalidate_local_source_type_profiles(db, datasource_id=datasource_id, table_names=invalidated_profile_tables)
    from services.data_access_schema_refresh import _sync_confirmed_logical_tables
    imported_schemas = list((await db.execute(select(TableSchema).where(
        TableSchema.data_source_id == datasource_id,
        TableSchema.table_name.in_([table["table_name"] for table in summary["tables"]]),
    ))).scalars().all())
    await _sync_confirmed_logical_tables(db, datasource_id, int(project_id), imported_schemas)
    if summary["rows_written"] or summary["rows_cleared"]:
        import hashlib
        import json
        from app.models import AuditLog, SourceDataRevision
        from services.datasource_catalog import _content_sha256

        total_active_rows = int(await db.scalar(select(func.count(DatasourceRow.id)).where(
            DatasourceRow.datasource_id == datasource_id, DatasourceRow.row_state != "deleted",
        )) or 0)
        parent_id = datasource.current_data_revision_id
        revision = SourceDataRevision(
            project_id=int(project_id), datasource_id=datasource_id, parent_revision_id=parent_id,
            schema_snapshot_id=datasource.current_schema_snapshot_id,
            content_fingerprint=hashlib.sha256(json.dumps(
                {"parent": parent_id, "content_sha256": _content_sha256(Path(file_path)), "import": summary},
                sort_keys=True, default=str,
            ).encode()).hexdigest(), row_count=total_active_rows,
            origin="managed_workbook_import", status="accepted", created_by=user_id,
        )
        db.add(revision)
        await db.flush()
        datasource.current_data_revision_id = revision.id
        for row in written_rows:
            row.data_revision_id = revision.id
        summary['data_revision_id'] = revision.id
    else:
        parent_id = datasource.current_data_revision_id
        summary['data_revision_id'] = parent_id
    if str(datasource.type).lower() != "staging":
        from services.datasource_row_materialization import reconcile_persisted_file_row_state
        reconciled = await reconcile_persisted_file_row_state(db, datasource, repair=True)
        if reconciled["complete"]:
            from services.data_access_schema_cache import mark_datasource_schema_recognized, update_schema_recognition_state
            from services.data_access_schema_refresh import _schema_recognition_layout_fingerprint
            from services.schema_field_semantics import schema_field_semantics_breakdown
            schemas = list((await db.execute(select(TableSchema).where(
                TableSchema.data_source_id == datasource_id,
            ))).scalars().all())
            breakdown = schema_field_semantics_breakdown(schemas)
            fields_total, semantic_fields_complete = (
                breakdown["business_fields"],
                breakdown["with_both"],
            )
            mark_datasource_schema_recognized(datasource, table_count=len(schemas))
            update_schema_recognition_state(
                datasource, layout_status="complete", data_status="complete",
                layout_fingerprint=_schema_recognition_layout_fingerprint(schemas),
                fields_total=fields_total, semantic_fields_complete=semantic_fields_complete,
                # 中文名与业务说明分开落库：否则"名字齐、说明缺"会被读成 0/116
                fields_with_display_name=breakdown["with_display_name"],
                fields_with_description=breakdown["with_description"],
            )
            # 2026-10-15 真机：这条路径以前**既不写 `file_import_report`、也不刷新
            # `file_import_admission` / `excel_processing` 的旧计数** —— "重导补齐旧源"之后，
            # `file_import_report` 仍是 NULL、`excel_processing.total_rows` 与
            # `file_import_admission.skipped_problem_row_count` 还停在修复前的值，
            # 界面/AI 会据此**误报"排除了 13.3 万行"**。这里按本次导入的最终事实重写。
            active_rows = int(await db.scalar(select(func.count(DatasourceRow.id)).where(
                DatasourceRow.datasource_id == datasource_id,
                DatasourceRow.row_state != "deleted",
            )) or 0)
            import_report = {
                "status": "managed_workbook_import",
                # `source_row_count` = **本次输入（归一化工作簿）里的数据行数**，与落库行数分开记：
                # 2026-10-15 终审发现，如果把 `total_row_count` 也写成活跃落库行数，
                # 导入体检的"来源 vs 落库"就变成拿同一个数互相印证（又回到自证）。
                "source_row_count": int(total_rows or 0),
                "total_row_count": int(total_rows or 0),
                "accepted_row_count": active_rows,
                "excluded_row_count": 0,
                "problem_row_count": 0,
                "skipped_problem_row_count": 0,
                "exclusion_reason": "托管工作簿导入：按模板整表写入，无问题行排除",
                "mode": normalized_mode,
            }
            previous_processing = dict((datasource.config or {}).get("excel_processing") or {})
            previous_processing.update({
                "stage": "completed",
                "processed_rows": active_rows,
                "total_rows": active_rows,
                "rows_ready": True,
                "error": None,
            })
            datasource.config = {
                **dict(datasource.config or {}),
                "file_import_report": import_report,
                # 旧计数已被本次导入改写事实 → 用同一份事实覆盖，避免"排除了 13.3 万行"的误读
                "file_import_admission": {
                    "status": "auto_accepted",
                    "admission_id": None,
                    "auto_resolved": False,
                    "total_row_count": active_rows,
                    "problem_row_count": 0,
                    "skipped_problem_row_count": 0,
                },
                "excel_processing": previous_processing,
            }
    current_scope = await scope_service.resolve_project(project_id)
    if current_scope.scope_hash != previous_scope.scope_hash:
        summary["modeling_scope"] = await scope_service.record_inventory_change(
            project_id=int(project_id), previous_scope_hash=previous_scope.scope_hash,
            reason="datasource_workbook_imported", user_id=user_id,
            details={"datasource_id": datasource_id, "mode": normalized_mode,
                     "tables": [table["table_name"] for table in summary["tables"]]},
        )
    # 行级溯源 / 引文契约（P1-B，2026-10-15）：托管导入是文件型源的**主路径**，
    # 以前它只"跳过" `_row_evidence` 保留 Sheet，却从不抽证据、从不写引文校验率——
    # 于是文档抽取那条承诺（"在导入结果里给出引文校验率"）在主路径上根本不成立。
    # 现在与新建数据源路径共用同一份实现（`services/row_evidence_contract.py`）。
    try:
        from services.row_evidence_contract import apply_row_evidence_contract

        evidence_summary = await apply_row_evidence_contract(
            db,
            project_id=int(project_id),
            datasource=datasource,
            file_path=str(file_path),
            result=summary,
        )
        if evidence_summary:
            summary["file_import_evidence"] = evidence_summary
    except Exception as exc:  # noqa: BLE001 - 附加价值，失败不影响已完成的导入
        logger.exception("managed workbook row evidence failed datasource=%s: %s", datasource_id, exc)

    summary["business_refresh_events"] = ["refresh_datasources", "ontology_modeling_scope_updated"]
    if written_rows or request_digest:
        receipt = {"data_revision_id": summary['data_revision_id'], "file_name": Path(file_path).name,
                   "summary": dict(summary)}
        if request_digest:
            receipt.update(idempotency_key_hash=key_hash, request_digest=request_digest)
        db.add(AuditLog(user_id=user_id, action="managed_data.workbook_import", module="data_access",
                        resource_type="datasource", resource_id=datasource_id,
                        old_value={"data_revision_id": parent_id}, new_value=receipt))
    return summary


__all__ = [
    "MAX_IMPORT_ROWS",
    "import_template_workbook_into_managed_source",
    "read_template_workbook_tables",
]
